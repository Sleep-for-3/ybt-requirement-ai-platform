import json
import logging
import os
from pathlib import Path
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
                try:
                    response = await call_next(request)
                except Exception as exc:  # noqa: BLE001
                    route = request.scope.get("route")
                    route_path = getattr(route, "path", request.url.path)
                    logger.exception(
                        json.dumps(
                            build_log_event(
                                "unhandled_exception",
                                level="ERROR",
                                request_id=request_id,
                                user_id=getattr(request.state, "user_id", None),
                                institution_id=getattr(request.state, "institution_id", None),
                                project_id=request.path_params.get("project_id"),
                                route=route_path,
                                method=request.method,
                                status_code=500,
                                error_type=type(exc).__name__,
                            ),
                            ensure_ascii=False,
                        )
                    )
                    response = JSONResponse(
                        status_code=500,
                        content={
                            "detail": "服务器处理失败",
                            "error_code": "internal_error",
                            "user_message": "服务器处理失败",
                            "technical_message": None,
                            "trace_id": request_id,
                            "retryable": False,
                            "suggested_actions": ["携带追踪编号联系平台管理员"],
                        },
                    )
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
                _flush_multiproc_snapshot_locked()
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
        _flush_multiproc_snapshot_locked()


def record_llm_call(provider: str, model: str, outcome: str, duration_ms: float = 0.0) -> None:
    """Record LLM invocation outcome (ok/degraded/error) and duration for degradation alerting."""
    prov = str(provider or "unknown")
    mdl = str(model or "unknown")
    out = str(outcome or "unknown")
    sec = max(0.0, float(duration_ms) / 1000.0)
    with _lock:
        _llm_call_counts[(prov, mdl, out)] += 1
        _llm_call_duration_sum[(prov, out)] += sec
        _flush_multiproc_snapshot_locked()


def record_rag_answer(answer_status: str, verification_status: str = "not_run") -> None:
    """Record grounded/needs_confirmation/degraded/failed answer outcomes."""
    with _lock:
        _rag_answer_counts[(str(answer_status or "unknown"), str(verification_status or "not_run"))] += 1
        _flush_multiproc_snapshot_locked()


def _metrics_multiproc_dir() -> Path | None:
    raw = (os.getenv("YBT_METRICS_DIR") or os.getenv("PROMETHEUS_MULTIPROC_DIR") or "").strip()
    return Path(raw) if raw else None


def _flush_multiproc_snapshot_locked() -> None:
    """Persist per-PID counter/histogram snapshots when multi-worker aggregation is enabled."""
    target_dir = _metrics_multiproc_dir()
    if target_dir is None:
        return
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "pid": os.getpid(),
            "request_counts": [[m, r, s, c] for (m, r, s), c in _request_counts.items()],
            "request_duration_ms": [[m, r, d] for (m, r), d in _request_duration_ms.items()],
            "http_hist_buckets": [[m, r, u, c] for (m, r, u), c in _http_hist_buckets.items()],
            "http_hist_sum": [[m, r, v] for (m, r), v in _http_hist_sum.items()],
            "http_hist_count": [[m, r, c] for (m, r), c in _http_hist_count.items()],
            "rag_stage_buckets": [[s, u, c] for (s, u), c in _rag_stage_buckets.items()],
            "rag_stage_sum": [[s, v] for s, v in _rag_stage_sum.items()],
            "rag_stage_count": [[s, c] for s, c in _rag_stage_count.items()],
            "llm_call_counts": [[p, m, o, c] for (p, m, o), c in _llm_call_counts.items()],
            "llm_call_duration_sum": [[p, o, v] for (p, o), v in _llm_call_duration_sum.items()],
            "rag_answer_counts": [[a, v, c] for (a, v), c in _rag_answer_counts.items()],
        }
        tmp_path = target_dir / f".worker-{os.getpid()}-{threading.get_ident()}.tmp"
        final_path = target_dir / f"worker-{os.getpid()}.json"
        tmp_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp_path.replace(final_path)
    except OSError:
        logger.debug("Failed to flush multiprocess metrics snapshot", exc_info=True)


def _aggregate_metrics_locked():
    req_counts: dict[tuple[str, str, int], int] = defaultdict(int, _request_counts)
    req_dur_ms: dict[tuple[str, str], float] = defaultdict(float, _request_duration_ms)
    http_buckets: dict[tuple[str, str, float], int] = defaultdict(int, _http_hist_buckets)
    http_sum: dict[tuple[str, str], float] = defaultdict(float, _http_hist_sum)
    http_count: dict[tuple[str, str], int] = defaultdict(int, _http_hist_count)
    rag_buckets: dict[tuple[str, float], int] = defaultdict(int, _rag_stage_buckets)
    rag_sum: dict[str, float] = defaultdict(float, _rag_stage_sum)
    rag_count: dict[str, int] = defaultdict(int, _rag_stage_count)
    llm_counts: dict[tuple[str, str, str], int] = defaultdict(int, _llm_call_counts)
    llm_dur: dict[tuple[str, str], float] = defaultdict(float, _llm_call_duration_sum)
    rag_ans: dict[tuple[str, str], int] = defaultdict(int, _rag_answer_counts)

    target_dir = _metrics_multiproc_dir()
    if target_dir is not None and target_dir.is_dir():
        my_pid = os.getpid()
        for snap_file in sorted(target_dir.glob("worker-*.json")):
            try:
                snap = json.loads(snap_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if snap.get("pid") == my_pid:
                continue
            for m, r, s, c in snap.get("request_counts", []):
                req_counts[(m, r, int(s))] += int(c)
            for m, r, d in snap.get("request_duration_ms", []):
                req_dur_ms[(m, r)] += float(d)
            for m, r, u, c in snap.get("http_hist_buckets", []):
                http_buckets[(m, r, float(u))] += int(c)
            for m, r, v in snap.get("http_hist_sum", []):
                http_sum[(m, r)] += float(v)
            for m, r, c in snap.get("http_hist_count", []):
                http_count[(m, r)] += int(c)
            for s, u, c in snap.get("rag_stage_buckets", []):
                rag_buckets[(s, float(u))] += int(c)
            for s, v in snap.get("rag_stage_sum", []):
                rag_sum[s] += float(v)
            for s, c in snap.get("rag_stage_count", []):
                rag_count[s] += int(c)
            for p, m, o, c in snap.get("llm_call_counts", []):
                llm_counts[(p, m, o)] += int(c)
            for p, o, v in snap.get("llm_call_duration_sum", []):
                llm_dur[(p, o)] += float(v)
            for a, v, c in snap.get("rag_answer_counts", []):
                rag_ans[(a, v)] += int(c)

    return (
        req_counts,
        req_dur_ms,
        http_buckets,
        http_sum,
        http_count,
        rag_buckets,
        rag_sum,
        rag_count,
        llm_counts,
        llm_dur,
        rag_ans,
    )


def render_metrics() -> str:
    lines = ["# HELP ybt_http_requests_total Total HTTP requests", "# TYPE ybt_http_requests_total counter"]
    with _lock:
        (
            req_counts,
            req_dur_ms,
            http_buckets,
            http_sum,
            http_count,
            rag_buckets,
            rag_sum,
            rag_count,
            llm_counts,
            llm_dur,
            rag_ans,
        ) = _aggregate_metrics_locked()
        for (method, route, status), count in sorted(req_counts.items()):
            lines.append(f'ybt_http_requests_total{{method="{_escape(method)}",route="{_escape(route)}",status="{status}"}} {count}')
        lines += ["# HELP ybt_http_request_duration_ms_total Total HTTP request duration", "# TYPE ybt_http_request_duration_ms_total counter"]
        for (method, route), duration in sorted(req_dur_ms.items()):
            lines.append(f'ybt_http_request_duration_ms_total{{method="{_escape(method)}",route="{_escape(route)}"}} {duration:.3f}')
        lines += [
            "# HELP ybt_http_request_duration_seconds HTTP request latency histogram",
            "# TYPE ybt_http_request_duration_seconds histogram",
        ]
        for (method, route), count in sorted(http_count.items()):
            m_esc, r_esc = _escape(method), _escape(route)
            for upper in _HTTP_LATENCY_BUCKETS_SEC:
                bucket_count = http_buckets.get((method, route, upper), 0)
                lines.append(f'ybt_http_request_duration_seconds_bucket{{method="{m_esc}",route="{r_esc}",le="{upper}"}} {bucket_count}')
            lines.append(f'ybt_http_request_duration_seconds_bucket{{method="{m_esc}",route="{r_esc}",le="+Inf"}} {count}')
            lines.append(f'ybt_http_request_duration_seconds_sum{{method="{m_esc}",route="{r_esc}"}} {http_sum[(method, route)]:.6f}')
            lines.append(f'ybt_http_request_duration_seconds_count{{method="{m_esc}",route="{r_esc}"}} {count}')

        lines += [
            "# HELP ybt_rag_stage_duration_seconds RAG pipeline stage latency histogram",
            "# TYPE ybt_rag_stage_duration_seconds histogram",
        ]
        for stage, count in sorted(rag_count.items()):
            s_esc = _escape(stage)
            for upper in _RAG_STAGE_BUCKETS_SEC:
                bucket_count = rag_buckets.get((stage, upper), 0)
                lines.append(f'ybt_rag_stage_duration_seconds_bucket{{stage="{s_esc}",le="{upper}"}} {bucket_count}')
            lines.append(f'ybt_rag_stage_duration_seconds_bucket{{stage="{s_esc}",le="+Inf"}} {count}')
            lines.append(f'ybt_rag_stage_duration_seconds_sum{{stage="{s_esc}"}} {rag_sum[stage]:.6f}')
            lines.append(f'ybt_rag_stage_duration_seconds_count{{stage="{s_esc}"}} {count}')

        lines += [
            "# HELP ybt_llm_calls_total Total LLM invocations by provider, model, and outcome",
            "# TYPE ybt_llm_calls_total counter",
        ]
        for (provider, model, outcome), count in sorted(llm_counts.items()):
            lines.append(
                f'ybt_llm_calls_total{{provider="{_escape(provider)}",model="{_escape(model)}",outcome="{_escape(outcome)}"}} {count}'
            )
        lines += [
            "# HELP ybt_llm_call_duration_seconds_total Total LLM call latency in seconds",
            "# TYPE ybt_llm_call_duration_seconds_total counter",
        ]
        for (provider, outcome), total_sec in sorted(llm_dur.items()):
            lines.append(
                f'ybt_llm_call_duration_seconds_total{{provider="{_escape(provider)}",outcome="{_escape(outcome)}"}} {total_sec:.6f}'
            )

        lines += [
            "# HELP ybt_rag_answers_total Grounded Q&A answers by status and verification",
            "# TYPE ybt_rag_answers_total counter",
        ]
        for (ans_status, verification), count in sorted(rag_ans.items()):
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
