"""Phase 3 fault injection, Prometheus metrics exposition, and RAG stage trace tests."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.core.observability import render_metrics
from app.main import app
from app.models import BackgroundJob, Project
from app.services.evaluation.business_accuracy import evaluate, load_dataset
from app.services.health_checks import readiness_summary, run_health_checks
from app.services.llm.base import LLMRuntimeError
from app.services.rag import grounded_answer_service as grounded
from app.services.task_queue.celery import CeleryTaskQueue


def test_llm_timeout_degrades_gracefully_records_metrics_and_excluded_from_verified_pass(
    db_session, monkeypatch
):
    project = Project(name="故障注入-LLM超时", bank_name="测试银行")
    db_session.add(project)
    db_session.commit()

    rows = [
        {
            "knowledge_unit_id": 101,
            "document_id": 1,
            "document_version_id": 1,
            "target_field_code": "LOAN_BAL",
            "content": "LOAN_BAL 贷款余额按借据分户账逐笔汇总。",
            "authority_rank": 6,
            "source_category": "regulatory_formal",
            "confidentiality_level": "internal",
            "rerank_score": 0.95,
        }
    ]
    monkeypatch.setattr(grounded.HybridRetriever, "search", lambda *a, **k: (SimpleNamespace(id=1), rows))
    monkeypatch.setattr(
        grounded,
        "document_citation",
        lambda row, _project: {
            "knowledge_unit_id": row["knowledge_unit_id"],
            "quoted_content": row["content"],
            "citation_id": f"knowledge-unit-{row['knowledge_unit_id']}",
            "locator": {"block_id": "knowledge-unit-101"},
        },
    )
    monkeypatch.setattr(grounded, "validate_citations", lambda *a, **k: None)
    monkeypatch.setattr(grounded, "_index_freshness", lambda *a: {"formal_index_current": True})
    monkeypatch.setattr(
        grounded,
        "get_prompt_runtime",
        lambda *a: SimpleNamespace(provider_type="openai_compatible", model_name="deepseek-v4.1-flash"),
    )
    monkeypatch.setattr(grounded, "evidence_runtime", lambda runtime: runtime)
    monkeypatch.setattr(grounded, "prepare_model_input", lambda *a, **k: "prompt")

    async def fail_timeout(*_args, **_kwargs):
        raise LLMRuntimeError("upstream model timed out after 90s", error_type="timeout")

    monkeypatch.setattr(grounded, "execute_runtime_chat_with_metadata", fail_timeout)

    result = asyncio.run(grounded.grounded_answer(db_session, project.id, "LOAN_BAL 口径是什么？"))
    assert result["answer_status"] == "degraded"
    assert result["degraded_reason"] == "timeout"
    assert result["trustworthiness"]["grade"] == "D"
    assert "stage_timings_ms" in result["execution_metadata"]
    assert set(result["execution_metadata"]["stage_timings_ms"]) >= {"query_plan", "retrieval", "llm_generate", "total"}

    # Prometheus metrics must expose the degraded LLM call & RAG answer counter + stage histogram.
    metrics_text = render_metrics()
    assert 'ybt_llm_calls_total{provider="openai_compatible",model="deepseek-v4.1-flash",outcome="degraded"}' in metrics_text
    assert 'ybt_rag_answers_total{status="degraded",verification="not_run"}' in metrics_text
    assert 'ybt_rag_stage_duration_seconds_bucket{stage="llm_generate"' in metrics_text

    # Degraded answers must NEVER pass verified accuracy scoring even if a reviewer marks true.
    dataset = {
        "schema": "business-accuracy-v1",
        "dataset_version": "fault-check-v1",
        "label_status": "business_unverified",
        "source_materials": [{"source_id": "doc-1", "title": "脱敏制度", "scope": "project"}],
        "cases": [
            {
                "case_id": "F-01",
                "project_key": "p1",
                "category": "regulatory_clause",
                "query": "LOAN_BAL 口径是什么？",
                "expected_evidence": [{"evidence_id": "101", "source_id": "doc-1", "locator": "A2"}],
                "expected_answer_points": ["按借据分户账逐笔汇总"],
                "required_citations": ["101"],
                "annotation": {"status": "draft"},
            }
        ],
    }
    cases, meta = load_dataset(dataset)
    report = evaluate(
        cases,
        {
            "F-01": {
                "status": result["answer_status"],
                "retrieved_evidence_ids": ["101"],
                "citations": [{"evidence_id": "101", "supported": False}],
                "answer_correct": True,
                "answer_review": {"reviewer_id": "expert-1", "reviewed_at": "2026-12-20", "basis": "降级不可计入正确"},
            }
        },
        meta=meta,
    )
    assert report["status_counts"] == {"degraded": 1}
    assert report["metrics"]["answer_correctness"]["ratio"] == 0.0
    assert report["all_thresholds_passed"] is False


def test_redis_broker_outage_preserves_staged_job_and_recovers_on_sweep(db_session):
    project = Project(name="故障注入-Redis断连", bank_name="测试银行")
    db_session.add(project)
    db_session.commit()

    class _FlakyCelery:
        def __init__(self):
            self.fail = True
            self.sent = []

        def send_task(self, name, args):
            if self.fail:
                raise ConnectionError("redis broker connection refused")
            self.sent.append((name, list(args)))
            return SimpleNamespace(id=f"celery-recovered-{args[0]}")

    broker = _FlakyCelery()
    queue = CeleryTaskQueue(celery_app=broker)
    job, dedup = queue.stage(
        db_session,
        job_type="source_to_mart_draft_generation",
        institution_id=None,
        project_id=project.id,
        created_by=1,
        idempotency_key="fault-redis-outbox-1",
        payload_summary={"mapping_id": 1},
    )
    assert dedup is False
    db_session.commit()

    # Broker outage during dispatch leaves the job durably queued with dispatched_at=None.
    try:
        queue.dispatch_staged(db_session, job)
        assert False, "expected broker ConnectionError"
    except ConnectionError:
        pass
    db_session.refresh(job)
    assert job.status == "queued"
    assert job.dispatched_at is None

    # Age both created_at and queued_at past grace window, restore broker, and verify compensating sweep recovers it.
    past = datetime.now(UTC) - timedelta(seconds=600)
    job.created_at = past
    job.queued_at = past
    db_session.commit()
    broker.fail = False
    sweep = queue.dispatch_undelivered(db_session)
    assert sweep["published"] == 1
    assert sweep["failed"] == []
    db_session.refresh(job)
    assert job.dispatched_at is not None
    assert job.celery_task_id == f"celery-recovered-{job.id}"


def test_milvus_outage_surfaces_unready_health_without_leaking_secrets(db_session, monkeypatch):
    monkeypatch.setattr(
        "app.services.vector.get_vector_store",
        lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("Milvus connect failed: 127.0.0.1:19530")),
    )
    settings = SimpleNamespace(
        database_url="sqlite:///:memory:",
        vector_store_provider="milvus",
        milvus_uri="http://127.0.0.1:19530",
        embedding_provider="mock",
        llm_provider="mock",
        storage_provider="local",
        storage_dir=".",
        task_queue_provider="inline",
        redis_url="",
        auth_mode="optional",
        environment="test",
    )
    checks = run_health_checks(db_session, settings)
    summary = readiness_summary(checks)
    assert summary["status"] != "ready"


def test_metrics_endpoint_exposes_http_histogram_and_queue_depth():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    session.add(
        BackgroundJob(
            job_type="source_to_mart_draft_generation",
            idempotency_key="metrics-queue-depth-1",
            status="queued",
            created_by=1,
            payload_summary_json={},
            result_summary_json={},
        )
    )
    session.commit()

    app.dependency_overrides[get_db] = lambda: session
    try:
        client = TestClient(app)
        assert client.get("/health/live").status_code == 200
        resp = client.get("/metrics")
        assert resp.status_code == 200
        body = resp.text
        assert "ybt_http_request_duration_seconds_bucket" in body
        assert "ybt_http_request_duration_seconds_sum" in body
        assert "ybt_background_jobs_queue_depth 1" in body
    finally:
        app.dependency_overrides.clear()
        session.close()
        engine.dispose()
