"""D02 regressions: atomic cancel fencing & single-transaction commit across all 4 draft types."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.core.database import Base
from app.models import (
    AuditLog,
    BackgroundJob,
    MartToYbtMapping,
    ScenarioBusinessMapping,
    ScenarioTechnicalLineage,
    SourceToMartMapping,
)
from app.services.mapping import (
    mart_to_ybt_generator,
    scenario_draft_generator,
    source_to_mart_generator,
)
from app.services.task_queue.draft_generation_jobs import (
    JOB_TYPE_MART_TO_YBT,
    JOB_TYPE_SCENARIO_BUSINESS,
    JOB_TYPE_SCENARIO_TECHNICAL,
    JOB_TYPE_SOURCE_TO_MART,
    mart_to_ybt_draft_job_handler,
    scenario_business_draft_job_handler,
    scenario_technical_draft_job_handler,
    source_to_mart_draft_job_handler,
)
from app.services.task_queue.idempotency import create_or_get_job
from app.services.task_queue.inline import InlineTaskQueue
from test_double_layer_mapping import (
    _mart_context_envelope,
    _seed_mart_to_ybt_mapping,
    _seed_source_mapping,
    _source_context_envelope,
)
from test_scenario_traceability import (
    _business_context_envelope,
    _seed_business_mapping,
    _technical_context_envelope,
)


def _pg_or_sqlite_factory(tmp_path):
    url = f"sqlite:///{(tmp_path / 'd02.db').as_posix()}"
    engine = create_engine(url, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    return engine, sessionmaker(bind=engine, expire_on_commit=False)


def _setup_case(db, kind: str, monkeypatch, gate_ready: threading.Event, gate_go: threading.Event):
    if kind == "source_to_mart":
        f = _seed_source_mapping(db, "d02-s2m")
        f["membership"].project_role = "project_manager"
        row = f["mapping"]
        row.ai_generated_content = "旧源到集市候选"
        row.business_rule = "旧源到集市规则"
        row.final_content = None
        db.commit()
        monkeypatch.setattr(
            source_to_mart_generator,
            "build_generation_context",
            lambda *a, **k: _source_context_envelope(can_generate=True, snapshot=k["snapshot"]),
        )

        async def model(*_a, **_k):
            gate_ready.set()
            assert gate_go.wait(timeout=15)
            return {
                "source_system_summary": "AI 来源",
                "business_rule": "AI 新规则",
                "open_questions": ["待确认"],
                "confidence_level": "high",
                "final_content_draft": "AI 新候选",
            }

        monkeypatch.setattr(source_to_mart_generator, "execute_runtime_chat", model)
        return (
            f["project"],
            f["user"],
            SourceToMartMapping,
            row.id,
            JOB_TYPE_SOURCE_TO_MART,
            source_to_mart_draft_job_handler,
            "business_rule",
            "generate_source_to_mart",
        )

    if kind == "mart_to_ybt":
        src = _seed_source_mapping(db, "d02-m2y")
        src["membership"].project_role = "project_manager"
        row = _seed_mart_to_ybt_mapping(db, src, "d02-m2y")
        row.ai_generated_content = "旧集市到一表通候选"
        row.business_rule = "旧集市规则"
        row.final_content = None
        db.commit()
        monkeypatch.setattr(
            mart_to_ybt_generator,
            "build_generation_context",
            lambda *a, **k: _mart_context_envelope(can_generate=True, snapshot=k["snapshot"]),
        )

        async def model(*_a, **_k):
            gate_ready.set()
            assert gate_go.wait(timeout=15)
            return {
                "mart_table_summary": "AI 集市表",
                "mart_field_summary": "AI 集市字段",
                "business_rule": "AI 新集市规则",
                "open_questions": ["待确认"],
                "confidence_level": "high",
                "final_content_draft": "AI 新集市候选",
            }

        monkeypatch.setattr(mart_to_ybt_generator, "execute_runtime_chat", model)
        return (
            src["project"],
            src["user"],
            MartToYbtMapping,
            row.id,
            JOB_TYPE_MART_TO_YBT,
            mart_to_ybt_draft_job_handler,
            "business_rule",
            "generate_mart_to_ybt",
        )

    if kind == "scenario_business":
        f = _seed_business_mapping(db, "d02-biz")
        f["membership"].project_role = "project_manager"
        row = f["mapping"]
        row.ai_generated_content = "旧业务候选"
        row.business_definition = "旧业务定义"
        row.final_content = None
        db.commit()
        monkeypatch.setattr(
            scenario_draft_generator,
            "build_generation_context",
            lambda *a, **k: _business_context_envelope(can_generate=True, snapshot=k["snapshot"]),
        )

        async def model(*_a, **_k):
            gate_ready.set()
            assert gate_go.wait(timeout=15)
            return {
                "business_definition": "AI 新业务定义",
                "open_questions": ["待确认"],
                "confidence_level": "high",
                "final_content_draft": "AI 新业务候选",
            }

        monkeypatch.setattr(scenario_draft_generator, "execute_runtime_chat", model)
        return (
            f["project"],
            f["user"],
            ScenarioBusinessMapping,
            row.id,
            JOB_TYPE_SCENARIO_BUSINESS,
            scenario_business_draft_job_handler,
            "business_definition",
            "generate_business_draft",
        )

    f = _seed_business_mapping(db, "d02-tech")
    f["membership"].project_role = "project_manager"
    row = f["lineage"]
    row.ai_generated_content = "旧技术候选"
    row.processing_logic = "旧处理逻辑"
    row.final_content = None
    db.commit()
    monkeypatch.setattr(
        scenario_draft_generator,
        "build_generation_context",
        lambda *a, **k: _technical_context_envelope(can_generate=True, snapshot=k["snapshot"]),
    )

    async def model(*_a, **_k):
        gate_ready.set()
        assert gate_go.wait(timeout=15)
        return {
            "processing_logic": "AI 新处理逻辑",
            "open_questions": ["待确认"],
            "confidence_level": "high",
            "final_content_draft": "AI 新技术候选",
        }

    monkeypatch.setattr(scenario_draft_generator, "execute_runtime_chat", model)
    return (
        f["project"],
        f["user"],
        ScenarioTechnicalLineage,
        row.id,
        JOB_TYPE_SCENARIO_TECHNICAL,
        scenario_technical_draft_job_handler,
        "processing_logic",
        "generate_technical_draft",
    )


@pytest.mark.parametrize(
    "kind",
    ["source_to_mart", "mart_to_ybt", "scenario_business", "scenario_technical"],
)
@pytest.mark.parametrize("order", ["cancel_first", "complete_first", "takeover", "human_edit"])
def test_d02_all_four_draft_types_and_four_races(tmp_path, monkeypatch, kind, order):
    engine, factory = _pg_or_sqlite_factory(tmp_path)
    queue = InlineTaskQueue()
    ready = threading.Event()
    go = threading.Event()
    try:
        with factory() as seed_db:
            project, user, model_cls, row_id, job_type, handler, rule_attr, audit_action = _setup_case(
                seed_db, kind, monkeypatch, ready, go
            )
            orig_row = seed_db.get(model_cls, row_id)
            orig_ai = orig_row.ai_generated_content
            orig_rule = getattr(orig_row, rule_attr)
            job, _ = create_or_get_job(
                seed_db,
                job_type=job_type,
                institution_id=project.institution_id,
                project_id=project.id,
                created_by=user.id,
                idempotency_key=f"d02:{kind}:{order}:{row_id}",
                payload_summary={"mapping_id": row_id},
            )
            job_id = job.id

        worker_errors: list[Exception] = []

        def run_worker():
            try:
                with factory() as wdb:
                    wjob = wdb.get(BackgroundJob, job_id)
                    queue.execute_existing(wdb, wjob, handler=handler)
            except Exception as exc:  # pragma: no cover
                worker_errors.append(exc)

        thread = threading.Thread(target=run_worker, daemon=True)
        thread.start()
        assert ready.wait(timeout=15), f"model did not start for {kind}/{order}"

        if order == "cancel_first":
            with factory() as cdb:
                cjob = cdb.get(BackgroundJob, job_id)
                cancelled = queue.cancel(cdb, cjob)
                assert cancelled.status == "cancelled"
            go.set()
            thread.join(timeout=20)
            assert not worker_errors
            with factory() as vdb:
                vjob = vdb.get(BackgroundJob, job_id)
                vrow = vdb.get(model_cls, row_id)
                audits = list(
                    vdb.scalars(
                        select(AuditLog).where(
                            AuditLog.action == audit_action,
                            AuditLog.resource_id == row_id,
                        )
                    )
                )
                assert vjob.status == "cancelled"
                assert not vjob.result_summary_json
                assert vrow.ai_generated_content == orig_ai
                assert getattr(vrow, rule_attr) == orig_rule
                assert vrow.final_content is None
                assert audits == []

        elif order == "complete_first":
            go.set()
            thread.join(timeout=20)
            assert not worker_errors
            with factory() as cdb:
                cjob = cdb.get(BackgroundJob, job_id)
                assert cjob.status == "completed"
                with pytest.raises(ValueError, match="completed"):
                    queue.cancel(cdb, cjob)
                vrow = cdb.get(model_cls, row_id)
                assert vrow.ai_generated_content != orig_ai
                assert vrow.final_content is None

        elif order == "takeover":
            with factory() as tdb:
                tjob = tdb.get(BackgroundJob, job_id)
                tjob.lease_owner = "successor-worker:999:abcdef123456"
                tjob.lease_expires_at = datetime.now(UTC) + timedelta(minutes=15)
                tdb.commit()
            go.set()
            thread.join(timeout=20)
            assert not worker_errors
            with factory() as vdb:
                vjob = vdb.get(BackgroundJob, job_id)
                vrow = vdb.get(model_cls, row_id)
                assert vjob.status == "running"
                assert vjob.lease_owner == "successor-worker:999:abcdef123456"
                assert vrow.ai_generated_content == orig_ai
                assert getattr(vrow, rule_attr) == orig_rule

        elif order == "human_edit":
            with factory() as edb:
                erow = edb.get(model_cls, row_id)
                setattr(erow, rule_attr, "人工并改规则")
                edb.commit()
            go.set()
            thread.join(timeout=20)
            assert not worker_errors
            with factory() as vdb:
                vjob = vdb.get(BackgroundJob, job_id)
                vrow = vdb.get(model_cls, row_id)
                assert vjob.status == "failed"
                assert "stale-task" in (vjob.error_message or "")
                assert getattr(vrow, rule_attr) == "人工并改规则"
                assert vrow.ai_generated_content == orig_ai
    finally:
        go.set()
        engine.dispose()
