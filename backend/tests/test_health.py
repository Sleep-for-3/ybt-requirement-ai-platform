from collections.abc import Iterator
from contextlib import contextmanager
from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.core.observability import build_log_event
from app.core.settings import Settings, get_settings
from app.main import _error_contract, app
from app.services.storage import get_storage_service
from app.services.health_checks import _check_task_queue
from app.services.health_checks import readiness_summary


def test_production_configuration_validation_is_structured_and_secret_safe() -> None:
    settings = Settings(
        environment="production",
        auth_mode="optional",
        app_secret_key="default",
        jwt_secret_key="short",
        cors_origins="*",
        debug=True,
        storage_provider="s3",
        s3_bucket_name="",
        task_queue_provider="celery",
        redis_url="",
        llm_provider="openai",
        llm_api_key="super-secret-value",
    )

    issues = settings.validate_configuration()

    assert any(item["severity"] == "error" and item["code"] == "auth_mode_not_required" for item in issues)
    assert any(item["code"] == "s3_configuration_missing" for item in issues)
    serialized = str(issues)
    assert "super-secret-value" not in serialized
    assert {item["severity"] for item in issues} <= {"error", "warning", "info"}


def test_health_endpoints_are_bounded_sanitized_and_revision_aware(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path / "health-storage"))
    monkeypatch.setenv("HEALTH_DETAILS_PUBLIC", "true")
    monkeypatch.setenv("AUTH_MODE", "required")
    # Health endpoint tests must be independent from a developer's ignored
    # backend/.env (which may intentionally enable Milvus for local runtime
    # bring-up).  This case exercises the isolated SQLite/mock profile.
    monkeypatch.setenv("VECTOR_STORE_PROVIDER", "mock")
    monkeypatch.setenv("EMBEDDING_PROVIDER", "mock")
    monkeypatch.setenv("EMBEDDING_DIMENSION", "0")
    get_settings.cache_clear()
    get_storage_service.cache_clear()
    try:
        with _client() as client:
            assert (tmp_path / "health-storage").is_dir()
            live = client.get("/health/live", headers={"X-Request-ID": "test-health-request"})
            assert live.status_code == 200
            assert live.json() == {"status": "healthy", "application": "YBT Requirement AI Platform"}
            assert live.headers["X-Request-ID"] == "test-health-request"

            ready = client.get("/health/ready")
            assert ready.status_code == 503
            assert ready.json()["checks"]["alembic_revision"] == "unhealthy"
            assert "database_url" not in ready.text.lower()

            details = client.get("/health/details")
            assert details.status_code == 200
            checks = details.json()["checks"]
            assert set(checks) == {"application", "database", "alembic_revision", "storage", "redis", "task_queue", "vector_store", "llm_provider", "embedding_provider", "semantic_index", "disk_space"}
            assert checks["semantic_index"]["status"] == "disabled"
            assert checks["storage"]["status"] == "healthy"
            assert checks["redis"]["status"] == "disabled"
            assert "redis://" not in details.text
            assert "token" not in details.text.lower()
    finally:
        get_settings.cache_clear()
        get_storage_service.cache_clear()


def test_not_found_response_uses_compatible_error_contract() -> None:
    with _client() as client:
        response = client.get("/not-a-real-route", headers={"X-Request-ID": "test-error-contract"})

    assert response.status_code == 404
    payload = response.json()
    assert payload["detail"] == "Not Found"
    assert payload["error_code"] == "resource_not_found"
    assert payload["user_message"] == "资源不存在或不可见"
    assert payload["technical_message"] is None
    assert payload["trace_id"] == "test-error-contract"
    assert payload["retryable"] is False
    assert payload["suggested_actions"] == ["检查链接或返回上一页"]


def test_error_contract_localizes_auth_and_server_statuses() -> None:
    request = SimpleNamespace(state=SimpleNamespace(request_id="contract-test"))

    assert _error_contract(request, 401, "Authentication required")["user_message"] == "登录状态已失效"
    assert _error_contract(request, 403, "Forbidden")["user_message"] == "当前账号无权执行此操作"
    assert _error_contract(request, 500, "internal traceback")["user_message"] == "服务器处理失败"


def test_structured_log_event_has_required_fields_and_redacts_sensitive_input() -> None:
    event = build_log_event(
        "security_test",
        request_id="request-123",
        authorization="Bearer forbidden",
        cookie="session=forbidden",
        raw_sql="select secret_column from restricted_table",
        project_id=12,
    )

    assert set(("timestamp", "level", "logger", "request_id", "user_id", "institution_id", "project_id", "route", "method", "status_code", "duration_ms", "job_id", "event_type")) <= set(event)
    serialized = str(event).lower()
    assert "bearer forbidden" not in serialized
    assert "session=forbidden" not in serialized
    assert "secret_column" not in serialized


def test_celery_health_requires_a_responding_worker(monkeypatch) -> None:
    inspector = SimpleNamespace(ping=lambda: {})
    control = SimpleNamespace(inspect=lambda timeout: inspector)
    queue = SimpleNamespace(celery_app=SimpleNamespace(control=control))
    monkeypatch.setattr("app.services.task_queue.get_task_queue", lambda: queue)

    result = _check_task_queue(Settings(task_queue_provider="celery"))

    assert result["status"] == "unhealthy"
    assert result["provider"] == "celery"


def test_readiness_allows_first_semantic_index_bootstrap_but_not_dependency_failure() -> None:
    bootstrap = readiness_summary(
        {
            "status": "degraded",
            "checks": {
                "application": {"status": "healthy"},
                "vector_store": {"status": "healthy"},
                "embedding_provider": {"status": "healthy"},
                "semantic_index": {"status": "degraded"},
            },
        }
    )
    failed_dependency = readiness_summary(
        {
            "status": "unhealthy",
            "checks": {
                "vector_store": {"status": "unhealthy"},
                "semantic_index": {"status": "degraded"},
            },
        }
    )

    assert bootstrap["status"] == "ready"
    assert failed_dependency["status"] == "not_ready"


@contextmanager
def _client() -> Iterator[TestClient]:
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False)

    def override() -> Iterator[Session]:
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    try:
        with TestClient(app) as client:
            yield client
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)



def test_middleware_records_metrics_and_request_id_for_503_and_unhandled_500() -> None:
    from fastapi import HTTPException
    from app.core.observability import render_metrics

    route_503 = "/_test_q04/expected-503"
    route_500 = "/_test_q04/unhandled-500"
    existing_paths = {getattr(r, "path", None) for r in app.routes}
    if route_503 not in existing_paths:
        @app.get(route_503)
        def _q04_expected_503():
            raise HTTPException(status_code=503, detail="synthetic dependency unavailable")
    if route_500 not in existing_paths:
        @app.get(route_500)
        def _q04_unhandled_500():
            raise ValueError("synthetic unhandled crash")

    with TestClient(app, raise_server_exceptions=False) as client:
        resp_503 = client.get(route_503, headers={"X-Request-ID": "q04-req-503"})
        resp_500 = client.get(route_500, headers={"X-Request-ID": "q04-req-500"})

    assert resp_503.status_code == 503
    assert resp_503.headers.get("X-Request-ID") == "q04-req-503"
    assert resp_500.status_code == 500
    assert resp_500.headers.get("X-Request-ID") == "q04-req-500"
    assert resp_500.json()["error_code"] == "internal_error"
    assert resp_500.json()["trace_id"] == "q04-req-500"
    assert "synthetic unhandled crash" not in resp_500.text

    metrics = render_metrics()
    assert f'ybt_http_requests_total{{method="GET",route="{route_503}",status="503"}}' in metrics
    assert f'ybt_http_requests_total{{method="GET",route="{route_500}",status="500"}}' in metrics
    assert f'ybt_http_request_duration_seconds_count{{method="GET",route="{route_500}"}}' in metrics


def test_multiprocess_metrics_aggregation_sums_peer_worker_snapshots(monkeypatch, tmp_path) -> None:
    import json
    from app.core.observability import render_metrics

    metrics_dir = tmp_path / "mp-metrics"
    metrics_dir.mkdir()
    peer_snapshot = {
        "pid": 999999,
        "request_counts": [["POST", "/api/projects/{project_id}/knowledge/ask", 500, 3]],
        "request_duration_ms": [["POST", "/api/projects/{project_id}/knowledge/ask", 4500.0]],
        "http_hist_buckets": [["POST", "/api/projects/{project_id}/knowledge/ask", 5.0, 3]],
        "http_hist_sum": [["POST", "/api/projects/{project_id}/knowledge/ask", 4.5]],
        "http_hist_count": [["POST", "/api/projects/{project_id}/knowledge/ask", 3]],
        "rag_answer_counts": [["degraded", "not_run", 2]],
    }
    (metrics_dir / "worker-999999.json").write_text(json.dumps(peer_snapshot), encoding="utf-8")
    monkeypatch.setenv("YBT_METRICS_DIR", str(metrics_dir))

    metrics = render_metrics()
    assert 'ybt_http_requests_total{method="POST",route="/api/projects/{project_id}/knowledge/ask",status="500"} 3' in metrics
    assert 'ybt_rag_answers_total{status="degraded",verification="not_run"} 2' in metrics


def test_capacity_gate_rejects_degraded_or_slow_grounded_ask_and_passes_healthy(monkeypatch) -> None:
    import contextlib
    import io
    import json
    import sys
    from pathlib import Path

    scripts_dir = str(Path(__file__).resolve().parents[2] / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import load_test_capacity as cap

    monkeypatch.setattr(
        cap,
        "_call_once",
        lambda *a, **k: {
            "ok": True,
            "status_code": 200,
            "elapsed_ms": 45000.0,
            "degraded": True,
            "answer_status": "degraded",
            "error": None,
        },
    )
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc_fail = cap.main(["--mode", "ask", "--requests", "6", "--max-p95-ms", "3000", "--base-url", "http://127.0.0.1:1"])
    report_fail = json.loads(buf.getvalue())
    assert rc_fail == 2
    assert report_fail["passed"] is False
    assert any("p95_ms" in f for f in report_fail["scenarios"][0]["failures"])
    assert any("degraded_rate" in f for f in report_fail["scenarios"][0]["failures"])

    monkeypatch.setattr(
        cap,
        "_call_once",
        lambda *a, **k: {
            "ok": True,
            "status_code": 200,
            "elapsed_ms": 180.0,
            "degraded": False,
            "answer_status": "grounded",
            "error": None,
        },
    )
    buf2 = io.StringIO()
    with contextlib.redirect_stdout(buf2):
        rc_ok = cap.main(["--mode", "all", "--cache-state", "warm", "--requests", "6", "--base-url", "http://127.0.0.1:1"])
    report_ok = json.loads(buf2.getvalue())
    assert rc_ok == 0
    assert report_ok["passed"] is True
    assert report_ok["cache_state"] == "warm"
    assert all(s["passed"] is True for s in report_ok["scenarios"])
