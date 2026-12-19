"""Tests for P1-6: async 202 + job_id execution of the 4 generate-draft endpoints."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.database import Base, get_db
from app.main import app
from app.models import (
    BackgroundJob,
    MartField,
    MartTable,
    MartToYbtMapping,
    ProductScenario,
    Project,
    ProjectMembership,
    ScenarioBusinessMapping,
    ScenarioTechnicalLineage,
    SourceToMartMapping,
    TargetField,
    TargetTable,
    User,
)
from app.services.auth.jwt import create_token
from app.services.mapping.generator_context import GenerationBlockedError
from app.services.task_queue.draft_generation_jobs import (
    JOB_TYPE_MART_TO_YBT,
    JOB_TYPE_SCENARIO_BUSINESS,
    JOB_TYPE_SCENARIO_TECHNICAL,
    JOB_TYPE_SOURCE_TO_MART,
    should_enqueue_draft_generation,
)
from app.services.task_queue.handlers import resolve_job_handler
from app.services.task_queue.idempotency import create_or_get_job


def _seed_all_four(db):
    project = Project(name="P1-6 异步草稿测试", bank_name="测试银行")
    db.add(project)
    db.flush()
    target_table = TargetTable(project_id=project.id, table_code="T_5_1", table_name="产品基础表")
    db.add(target_table)
    db.flush()
    target_field = TargetField(
        project_id=project.id,
        target_table_id=target_table.id,
        field_code="E010001",
        field_name="产品ID",
    )
    db.add(target_field)
    db.flush()
    mart_table = MartTable(project_id=project.id, table_code="HYF_PD_BIC_INFO", table_name="产品基本信息")
    db.add(mart_table)
    db.flush()
    mart_field = MartField(
        project_id=project.id,
        mart_table_id=mart_table.id,
        field_code="PRD_ID",
        field_name="产品ID",
    )
    db.add(mart_field)
    db.flush()
    scenario = ProductScenario(project_id=project.id, scenario_code="DEBIT", scenario_name="借记卡", enabled=True)
    db.add(scenario)
    db.flush()

    s2m = SourceToMartMapping(
        project_id=project.id,
        mart_field_id=mart_field.id,
        mapping_name="源到集市产品ID",
        mapping_status="draft",
    )
    m2y = MartToYbtMapping(
        project_id=project.id,
        target_field_id=target_field.id,
        mart_field_id=mart_field.id,
        mapping_name="集市到一表通产品ID",
        mapping_status="draft",
    )
    biz = ScenarioBusinessMapping(
        project_id=project.id,
        target_field_id=target_field.id,
        scenario_id=scenario.id,
        business_confirm_status="draft",
    )
    tech = ScenarioTechnicalLineage(
        project_id=project.id,
        target_field_id=target_field.id,
        scenario_id=scenario.id,
        tech_confirm_status="draft",
    )
    db.add_all([s2m, m2y, biz, tech])
    db.commit()
    return project, s2m, m2y, biz, tech


def test_all_four_draft_job_handlers_are_registered():
    for job_type in (
        JOB_TYPE_SOURCE_TO_MART,
        JOB_TYPE_MART_TO_YBT,
        JOB_TYPE_SCENARIO_BUSINESS,
        JOB_TYPE_SCENARIO_TECHNICAL,
    ):
        assert resolve_job_handler(job_type) is not None


def test_should_enqueue_uses_celery_automatically_and_inline_opt_in(monkeypatch):
    monkeypatch.setattr(
        "app.services.task_queue.draft_generation_jobs.get_settings",
        lambda: SimpleNamespace(task_queue_provider="inline"),
    )
    assert should_enqueue_draft_generation(False) is False
    assert should_enqueue_draft_generation(True) is True

    monkeypatch.setattr(
        "app.services.task_queue.draft_generation_jobs.get_settings",
        lambda: SimpleNamespace(task_queue_provider="celery"),
    )
    assert should_enqueue_draft_generation(False) is True


def _isolated_session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'draft_jobs.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    return engine, session


def test_four_generate_draft_endpoints_return_202_with_job_id_in_async_mode(tmp_path, monkeypatch):
    engine, db_session = _isolated_session(tmp_path)
    _project, s2m, m2y, biz, tech = _seed_all_four(db_session)

    async def fake_s2m(db, mapping_id, **_kwargs):
        row = db.get(SourceToMartMapping, mapping_id)
        row.ai_generated_content = "AI 源到集市草稿"
        db.commit()
        return row

    async def fake_m2y(db, mapping_id, **_kwargs):
        row = db.get(MartToYbtMapping, mapping_id)
        row.ai_generated_content = "AI 集市到一表通草稿"
        db.commit()
        return row

    async def fake_biz(db, mapping_id, **_kwargs):
        row = db.get(ScenarioBusinessMapping, mapping_id)
        row.ai_generated_content = "AI 场景业务草稿"
        db.commit()
        return row

    async def fake_tech(db, lineage_id, **_kwargs):
        row = db.get(ScenarioTechnicalLineage, lineage_id)
        row.ai_generated_content = "AI 场景技术草稿"
        db.commit()
        return row

    monkeypatch.setattr("app.services.task_queue.draft_generation_jobs.generate_source_to_mart_draft", fake_s2m)
    monkeypatch.setattr("app.services.task_queue.draft_generation_jobs.generate_mart_to_ybt_draft", fake_m2y)
    monkeypatch.setattr("app.services.task_queue.draft_generation_jobs.generate_business_draft", fake_biz)
    monkeypatch.setattr("app.services.task_queue.draft_generation_jobs.generate_technical_draft", fake_tech)

    app.dependency_overrides[get_db] = lambda: db_session
    try:
        user = User(username="p16-pm", display_name="P1-6 项目经理", status="active")
        db_session.add(user)
        db_session.flush()
        db_session.add(
            ProjectMembership(
                project_id=_project.id,
                user_id=user.id,
                project_role="project_manager",
                status="active",
            )
        )
        db_session.commit()
        token, _ = create_token(user.id, "access", timedelta(hours=1))
        headers = {"Authorization": f"Bearer {token}"}

        client = TestClient(app)
        endpoints = [
            (f"/api/source-to-mart-mappings/{s2m.id}/generate-draft?async_mode=true", JOB_TYPE_SOURCE_TO_MART),
            (f"/api/mart-to-ybt-mappings/{m2y.id}/generate-draft?async_mode=true", JOB_TYPE_MART_TO_YBT),
            (f"/api/scenario-business-mappings/{biz.id}/generate-draft?async_mode=true", JOB_TYPE_SCENARIO_BUSINESS),
            (f"/api/scenario-technical-lineages/{tech.id}/generate-draft?async_mode=true", JOB_TYPE_SCENARIO_TECHNICAL),
        ]
        for path, expected_type in endpoints:
            resp = client.post(path, json={}, headers=headers)
            assert resp.status_code == 202, resp.text
            body = resp.json()
            assert body["job_id"] > 0
            assert body["job_type"] == expected_type
            assert body["status"] == "completed"
            assert body["status_url"] == f"/api/jobs/{body['job_id']}"
            status_resp = client.get(body["status_url"], headers=headers)
            assert status_resp.status_code == 200
            assert status_resp.json()["status"] == "completed"
    finally:
        app.dependency_overrides.clear()

    db_session.expire_all()
    assert db_session.get(SourceToMartMapping, s2m.id).ai_generated_content == "AI 源到集市草稿"
    assert db_session.get(MartToYbtMapping, m2y.id).ai_generated_content == "AI 集市到一表通草稿"
    assert db_session.get(ScenarioBusinessMapping, biz.id).ai_generated_content == "AI 场景业务草稿"
    assert db_session.get(ScenarioTechnicalLineage, tech.id).ai_generated_content == "AI 场景技术草稿"
    db_session.close()
    engine.dispose()


def test_celery_queue_mode_returns_202_queued_without_blocking(tmp_path, monkeypatch):
    engine, db_session = _isolated_session(tmp_path)
    _project, s2m, _m2y, _biz, _tech = _seed_all_four(db_session)

    class _FakeDeferredQueue:
        def enqueue(self, db, *, job_type, institution_id, project_id, created_by, idempotency_key, payload_summary, handler=None):
            job, _ = create_or_get_job(
                db,
                job_type=job_type,
                institution_id=institution_id,
                project_id=project_id,
                created_by=created_by,
                idempotency_key=idempotency_key,
                payload_summary=payload_summary,
            )
            return job

    monkeypatch.setattr(
        "app.services.task_queue.draft_generation_jobs.get_settings",
        lambda: SimpleNamespace(task_queue_provider="celery", auth_mode="optional"),
    )
    monkeypatch.setattr("app.services.task_queue.submission.get_task_queue", lambda: _FakeDeferredQueue())

    app.dependency_overrides[get_db] = lambda: db_session
    try:
        client = TestClient(app)
        resp = client.post(f"/api/source-to-mart-mappings/{s2m.id}/generate-draft", json={})
        assert resp.status_code == 202, resp.text
        body = resp.json()
        assert body["status"] == "queued"
        assert body["job_type"] == JOB_TYPE_SOURCE_TO_MART
        assert body["job_id"] > 0
    finally:
        app.dependency_overrides.clear()
        db_session.close()
        engine.dispose()


def test_async_draft_job_records_chinese_failure_message_when_blocked(tmp_path, monkeypatch):
    engine, db_session = _isolated_session(tmp_path)
    _project, s2m, _m2y, _biz, _tech = _seed_all_four(db_session)

    async def fake_blocked(*_args, **_kwargs):
        raise GenerationBlockedError(["缺少监管口径证据"])

    monkeypatch.setattr("app.services.task_queue.draft_generation_jobs.generate_source_to_mart_draft", fake_blocked)

    app.dependency_overrides[get_db] = lambda: db_session
    try:
        client = TestClient(app)
        resp = client.post(f"/api/source-to-mart-mappings/{s2m.id}/generate-draft?async_mode=true", json={})
        assert resp.status_code == 202
        body = resp.json()
        job = db_session.get(BackgroundJob, body["job_id"])
        assert job is not None
        assert job.status == "failed"
        assert "缺少监管口径证据" in (job.error_message or "")
    finally:
        app.dependency_overrides.clear()
        db_session.close()
        engine.dispose()
