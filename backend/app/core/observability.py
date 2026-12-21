import json
import logging
import threading
import time
import uuid
from collections import defaultdict, deque
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from app.core.settings import get_settings


logger = logging.getLogger("app.request")
_lock = threading.Lock()
_request_counts: dict[tuple[str, str, int], int] = defaultdict(int)
_request_duration_ms: dict[tuple[str, str], float] = defaultdict(float)
_HTTP_LATENCY_BUCKETS_SEC: tuple[float, ...] = (0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 15.0, 60.0)
_RAG_STAGE_BUCKETS_SEC: tuple[float, ...] = (0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 15.0, 60.0)
_http_hist_buckets: dict[tuple[str, str, float], int] = defaultdict(int)
_http_hist_sum: dict[tuple[str, str], float] = defaultdict(float)
_http_hist_count: dict[tuple[str, str], int] = defaultdict(int)
_rag_stage_buckets: dict[tuple[str, float], int] = defaultdict(int)
_rag_stage_sum: dict[str, float] = defaultdict(float)
_rag_stage_count: dict[str, int] = defaultdict(int)
_llm_call_counts: dict[tuple[str, str, str], int] = defaultdict(int)
_llm_call_duration_sum: dict[tuple[str, str], float] = defaultdict(float)
_rag_answer_counts: dict[tuple[str, str], int] = defaultdict(int)
_rate_windows: dict[str, deque[float]] = defaultdict(deque)
_job_counts: dict[str, int] = defaultdict(int)
_current_request_id: ContextVar[str | None] = ContextVar("current_request_id", default=None)


class RequestContextMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        started = time.perf_counter()
        request_id = _request_id(request.headers.get("X-Request-ID"))
        request.state.request_id = request_id
        token = _current_request_id.set(request_id)
        try:
            limited = _rate_limited(_client_key(request))
            if limited:
                response = JSONResponse({"detail": "Rate limit exceeded"}, status_code=429)
            else:
                response = await call_next(request)
            elapsed_ms = (time.perf_counter() - started) * 1000
            route = request.scope.get("route")
            route_path = getattr(route, "path", request.url.path)
            elapsed_sec = elapsed_ms / 1000.0
            with _lock:
                _request_counts[(request.method, route_path, response.status_code)] += 1
                _request_duration_ms[(request.method, route_path)] += elapsed_ms
                _http_hist_sum[(request.method, route_path)] += elapsed_sec
                _http_hist_count[(request.method, route_path)] += 1
                for upper in _HTTP_LATENCY_BUCKETS_SEC:
                    if elapsed_sec <= upper:
                        _http_hist_buckets[(request.method, route_path, upper)] += 1
            response.headers["X-Request-ID"] = request_id
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
            response.headers["Cache-Control"] = response.headers.get("Cache-Control", "no-store")
            event = build_log_event(
                "http_request",
                request_id=request_id,
                user_id=getattr(request.state, "user_id", None),
                institution_id=getattr(request.state, "institution_id", None),
                project_id=request.path_params.get("project_id"),
                route=route_path,
                method=request.method,
                status_code=response.status_code,
                duration_ms=round(elapsed_ms, 2),
            )
            logger.info(json.dumps(event, ensure_ascii=False))
            return response
        finally:
            _current_request_id.reset(token)


def current_request_id() -> str | None:
    return _current_request_id.get()


def build_log_event(event_type: str, *, level: str = "INFO", logger_name: str = "app", **fields: Any) -> dict[str, Any]:
    from app.services.governance.audit import redact_summary

    required: dict[str, Any] = {
        "timestamp": datetime.now(UTC).isoformat(),
        "level": level,
        "logger": logger_name,
        "request_id": None,
        "user_id": None,
        "institution_id": None,
        "project_id": None,
        "route": None,
        "method": None,
        "status_code": None,
        "duration_ms": None,
        "job_id": None,
        "event_type": event_type,
    }
    required.update(redact_summary(fields))
    return required


def observe_rag_stage(stage: str, duration_ms: float) -> None:
    """Record latency for one RAG pipeline stage (query_plan/retrieval/llm_generate/citation_judge/total)."""
    sec = max(0.0, float(duration_ms) / 1000.0)
    with _lock:
        _rag_stage_sum[stage] += sec
        _rag_stage_count[stage] += 1
        for upper in _RAG_STAGE_BUCKETS_SEC:
            if sec <= upper:
                _rag_stage_buckets[(stage, upper)] += 1


def record_llm_call(provider: str, model: str, outcome: str, duration_ms: float = 0.0) -> None:
    """Record LLM invocation outcome (ok/degraded/error) and duration for degradation alerting."""
    prov = str(provider or "unknown")
    mdl = str(model or "unknown")
    out = str(outcome or "unknown")
    sec = max(0.0, float(duration_ms) / 1000.0)
    with _lock:
        _llm_call_counts[(prov, mdl, out)] += 1
        _llm_call_duration_sum[(prov, out)] += sec


def record_rag_answer(answer_status: str, verification_status: str = "not_run") -> None:
    """Record grounded/needs_confirmation/degraded/failed answer outcomes."""
    with _lock:
        _rag_answer_counts[(str(answer_status or "unknown"), str(verification_status or "not_run"))] += 1


def render_metrics() -> str:
    lines = ["# HELP ybt_http_requests_total Total HTTP requests", "# TYPE ybt_http_requests_total counter"]
    with _lock:
        for (method, route, status), count in sorted(_request_counts.items()):
            lines.append(f'ybt_http_requests_total{{method="{_escape(method)}",route="{_escape(route)}",status="{status}"}} {count}')
        lines += ["# HELP ybt_http_request_duration_ms_total Total HTTP request duration", "# TYPE ybt_http_request_duration_ms_total counter"]
        for (method, route), duration in sorted(_request_duration_ms.items()):
            lines.append(f'ybt_http_request_duration_ms_total{{method="{_escape(method)}",route="{_escape(route)}"}} {duration:.3f}')
        lines += [
            "# HELP ybt_http_request_duration_seconds HTTP request latency histogram",
            "# TYPE ybt_http_request_duration_seconds histogram",
        ]
        for (method, route), count in sorted(_http_hist_count.items()):
            m_esc, r_esc = _escape(method), _escape(route)
            for upper in _HTTP_LATENCY_BUCKETS_SEC:
                bucket_count = _http_hist_buckets.get((method, route, upper), 0)
                lines.append(f'ybt_http_request_duration_seconds_bucket{{method="{m_esc}",route="{r_esc}",le="{upper}"}} {bucket_count}')
            lines.append(f'ybt_http_request_duration_seconds_bucket{{method="{m_esc}",route="{r_esc}",le="+Inf"}} {count}')
            lines.append(f'ybt_http_request_duration_seconds_sum{{method="{m_esc}",route="{r_esc}"}} {_http_hist_sum[(method, route)]:.6f}')
            lines.append(f'ybt_http_request_duration_seconds_count{{method="{m_esc}",route="{r_esc}"}} {count}')

        lines += [
            "# HELP ybt_rag_stage_duration_seconds RAG pipeline stage latency histogram",
            "# TYPE ybt_rag_stage_duration_seconds histogram",
        ]
        for stage, count in sorted(_rag_stage_count.items()):
            s_esc = _escape(stage)
            for upper in _RAG_STAGE_BUCKETS_SEC:
                bucket_count = _rag_stage_buckets.get((stage, upper), 0)
                lines.append(f'ybt_rag_stage_duration_seconds_bucket{{stage="{s_esc}",le="{upper}"}} {bucket_count}')
            lines.append(f'ybt_rag_stage_duration_seconds_bucket{{stage="{s_esc}",le="+Inf"}} {count}')
            lines.append(f'ybt_rag_stage_duration_seconds_sum{{stage="{s_esc}"}} {_rag_stage_sum[stage]:.6f}')
            lines.append(f'ybt_rag_stage_duration_seconds_count{{stage="{s_esc}"}} {count}')

        lines += [
            "# HELP ybt_llm_calls_total Total LLM invocations by provider, model, and outcome",
            "# TYPE ybt_llm_calls_total counter",
        ]
        for (provider, model, outcome), count in sorted(_llm_call_counts.items()):
            lines.append(
                f'ybt_llm_calls_total{{provider="{_escape(provider)}",model="{_escape(model)}",outcome="{_escape(outcome)}"}} {count}'
            )
        lines += [
            "# HELP ybt_llm_call_duration_seconds_total Total LLM call latency in seconds",
            "# TYPE ybt_llm_call_duration_seconds_total counter",
        ]
        for (provider, outcome), total_sec in sorted(_llm_call_duration_sum.items()):
            lines.append(
                f'ybt_llm_call_duration_seconds_total{{provider="{_escape(provider)}",outcome="{_escape(outcome)}"}} {total_sec:.6f}'
            )

        lines += [
            "# HELP ybt_rag_answers_total Grounded Q&A answers by status and verification",
            "# TYPE ybt_rag_answers_total counter",
        ]
        for (ans_status, verification), count in sorted(_rag_answer_counts.items()):
            lines.append(
                f'ybt_rag_answers_total{{status="{_escape(ans_status)}",verification="{_escape(verification)}"}} {count}'
            )

        lines += ["# HELP ybt_background_jobs_total Background jobs by status", "# TYPE ybt_background_jobs_total gauge"]
        for status, count in sorted(_job_counts.items()):
            lines.append(f'ybt_background_jobs_total{{status="{_escape(status)}"}} {count}')
        queue_depth = int(_job_counts.get("queued", 0)) + int(_job_counts.get("running", 0))
        lines += [
            "# HELP ybt_background_jobs_queue_depth Active queued and running background jobs",
            "# TYPE ybt_background_jobs_queue_depth gauge",
            f"ybt_background_jobs_queue_depth {queue_depth}",
        ]
    return "\n".join(lines) + "\n"


def set_job_metrics(values: dict[str, int]) -> None:
    with _lock:
        _job_counts.clear(); _job_counts.update(values)


def _request_id(value: str | None) -> str:
    if value and 8 <= len(value) <= 64 and all(char.isalnum() or char in "-_" for char in value):
        return value
    return uuid.uuid4().hex


def _client_key(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _rate_limited(key: str) -> bool:
    limit = get_settings().request_rate_limit_per_minute
    now = time.monotonic(); window = _rate_windows[key]
    while window and window[0] < now - 60: window.popleft()
    if len(window) >= limit: return True
    window.append(now); return False


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
