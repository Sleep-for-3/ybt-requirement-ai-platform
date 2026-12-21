"""P1-4 PostgreSQL 16 compatibility suite: catalog search, datetime/timezone, and transaction concurrency.

Runs cleanly on SQLite by default and exercises real PostgreSQL 16 dialect, timestamp handling,
and concurrent multi-session transactions whenever ``TEST_DATABASE_URL`` points to PostgreSQL.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.models import (
    BackgroundJob,
    KnowledgeDocument,
    KnowledgeDocumentVersion,
    KnowledgeUnit,
    Project,
    TargetField,
    TargetTable,
    User,
)
from app.services.auth.authentication import AuthenticationError, create_session, rotate_refresh_token
from app.services.retrieval.hybrid_retriever import HybridRetriever
from app.services.retrieval.keyword_index import index_knowledge_unit
from app.services.task_queue.idempotency import create_or_get_job
from app.services.task_queue.inline import _claim_job, _renew_lease


def test_catalog_and_knowledge_keyword_search_dialect_compatibility(db_session):
    project = Project(name="PG16 目录检索验证", bank_name="模拟银行")
    db_session.add(project)
    db_session.flush()

    table = TargetTable(project_id=project.id, table_code="T_5_1", table_name="产品基础信息表")
    db_session.add(table)
    db_session.flush()
    field = TargetField(
        project_id=project.id,
        target_table_id=table.id,
        field_code="LOAN_BAL",
        field_name="贷款余额",
        field_definition="按借据分户账逐笔汇总",
    )
    db_session.add(field)

    doc = KnowledgeDocument(
        project_id=project.id,
        file_name="pg16-regulatory.xlsx",
        file_type="xlsx",
        source_type="upload",
        storage_path="pg16-regulatory.xlsx",
        document_status="indexed",
        source_category="regulatory_formal",
    )
    db_session.add(doc)
    db_session.flush()
    version = KnowledgeDocumentVersion(
        project_id=project.id,
        document_id=doc.id,
        version_no=1,
        file_name=doc.file_name,
        storage_path=doc.storage_path,
        file_hash="1" * 64,
        lifecycle_status="active",
    )
    db_session.add(version)
    db_session.flush()
    doc.current_version_id = version.id

    unit = KnowledgeUnit(
        project_id=project.id,
        document_id=doc.id,
        document_version_id=version.id,
        knowledge_type="regulatory_policy",
        knowledge_scope="project",
        unit_type="clause",
        target_field_code="LOAN_BAL",
        target_field_name="贷款余额",
        content="字段代码：LOAN_BAL；口径说明：贷款余额按借据分户账逐笔汇总，剔除已核销部分。",
        normalized_content="字段代码：LOAN_BAL；口径说明：贷款余额按借据分户账逐笔汇总，剔除已核销部分。",
        source_file_name=doc.file_name,
        confidentiality_level="internal",
        enabled=True,
        content_hash="2" * 64,
    )
    db_session.add(unit)
    db_session.flush()
    index_knowledge_unit(db_session, unit)
    db_session.commit()

    matched_fields = list(
        db_session.scalars(
            select(TargetField).where(
                TargetField.project_id == project.id,
                TargetField.field_code.ilike("%loan_bal%"),
            )
        ).all()
    )
    assert [row.field_code for row in matched_fields] == ["LOAN_BAL"]

    log, items = HybridRetriever(db_session).search(
        project.id,
        "LOAN_BAL 贷款余额口径",
        top_k=5,
        retrieval_mode="keyword_only",
    )
    assert log.final_result_count >= 1
    assert items[0]["knowledge_unit_id"] == unit.id
    assert "LOAN_BAL" in log.filters_json["field_codes"]


def test_datetime_and_timezone_effective_window_compatibility(db_session):
    project = Project(name="PG16 时间窗口验证", bank_name="模拟银行")
    db_session.add(project)
    db_session.flush()

    doc = KnowledgeDocument(
        project_id=project.id,
        file_name="pg16-temporal.xlsx",
        file_type="xlsx",
        source_type="upload",
        storage_path="pg16-temporal.xlsx",
        document_status="indexed",
        source_category="regulatory_formal",
    )
    db_session.add(doc)
    db_session.flush()
    now = datetime.now(UTC)
    active_version = KnowledgeDocumentVersion(
        project_id=project.id,
        document_id=doc.id,
        version_no=1,
        file_name=doc.file_name,
        storage_path=doc.storage_path,
        file_hash="3" * 64,
        lifecycle_status="active",
        effective_at=now - timedelta(days=5),
        expires_at=now + timedelta(days=30),
    )
    db_session.add(active_version)
    db_session.flush()
    doc.current_version_id = active_version.id

    unit = KnowledgeUnit(
        project_id=project.id,
        document_id=doc.id,
        document_version_id=active_version.id,
        knowledge_type="field_explanation",
        knowledge_scope="project",
        unit_type="clause",
        target_field_code="E010017",
        content="E010017 采集日期采用 YYYY-MM-DD 格式。",
        normalized_content="E010017 采集日期采用 YYYY-MM-DD 格式。",
        source_file_name=doc.file_name,
        confidentiality_level="internal",
        enabled=True,
        content_hash="4" * 64,
    )
    db_session.add(unit)
    db_session.flush()
    index_knowledge_unit(db_session, unit)
    db_session.commit()

    _, active_hits = HybridRetriever(db_session).search(
        project.id,
        "E010017 采集日期",
        top_k=5,
        retrieval_mode="keyword_only",
        reference_time=now,
    )
    assert active_hits and active_hits[0]["knowledge_unit_id"] == unit.id

    _, expired_hits = HybridRetriever(db_session).search(
        project.id,
        "E010017 采集日期",
        top_k=5,
        retrieval_mode="keyword_only",
        reference_time=now + timedelta(days=60),
    )
    assert expired_hits == []


def test_transaction_concurrency_for_job_claims_and_refresh_token_rotation(db_session):
    bind = db_session.get_bind()
    factory = sessionmaker(bind=bind)

    project = Project(name="PG16 事务并发验证", bank_name="模拟银行")
    user = User(username="pg16-concurrency-user", display_name="并发用户", status="active")
    db_session.add_all([project, user])
    db_session.commit()

    # 1) 幂等入队与并发抢占：同一作业只能被一个 worker 抢占成功。
    job, dedup = create_or_get_job(
        db_session,
        job_type="pg16_concurrency_test",
        institution_id=None,
        project_id=project.id,
        created_by=user.id,
        idempotency_key="pg16-idem-key-1",
        payload_summary={"step": 1},
    )
    assert dedup is False

    job_again, dedup_again = create_or_get_job(
        db_session,
        job_type="pg16_concurrency_test",
        institution_id=None,
        project_id=project.id,
        created_by=user.id,
        idempotency_key="pg16-idem-key-1",
        payload_summary={"step": 1},
    )
    assert dedup_again is True
    assert job_again.id == job.id

    if bind.dialect.name != "sqlite":
        with factory() as s1, factory() as s2:
            j1 = s1.get(BackgroundJob, job.id)
            j2 = s2.get(BackgroundJob, job.id)
            win1 = _claim_job(s1, j1, owner="worker-a")
            win2 = _claim_job(s2, j2, owner="worker-b")
            assert (win1, win2) == (True, False)
            assert _renew_lease(s1, job.id, owner="worker-a") is True
            assert _renew_lease(s2, job.id, owner="worker-b") is False

        # 2) Refresh token 单次轮换条件 UPDATE：第二次重放同一 token 必须被拒绝。
        session_pair = create_session(db_session, user)
        refresh_token = str(session_pair["refresh_token"])
        with factory() as s1, factory() as s2:
            rotated = rotate_refresh_token(s1, refresh_token)
            assert rotated["access_token"]
            with pytest.raises(AuthenticationError):
                rotate_refresh_token(s2, refresh_token)
    else:
        # In-memory SQLite shares one connection inside db_session; verify same semantics directly.
        assert _claim_job(db_session, job, owner="worker-a") is True
        assert _claim_job(db_session, job, owner="worker-b") is False
        assert _renew_lease(db_session, job.id, owner="worker-a") is True
        assert _renew_lease(db_session, job.id, owner="worker-b") is False

        session_pair = create_session(db_session, user)
        refresh_token = str(session_pair["refresh_token"])
        rotated = rotate_refresh_token(db_session, refresh_token)
        assert rotated["access_token"]
        with pytest.raises(AuthenticationError):
            rotate_refresh_token(db_session, refresh_token)
