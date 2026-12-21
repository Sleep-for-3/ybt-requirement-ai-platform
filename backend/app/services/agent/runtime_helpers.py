"""Pure, side-effect-free helpers extracted from agent/runtime.py (Phase 2 modularization).

All symbols are re-exported by ``app.services.agent.runtime`` so existing callers and tests
remain 100% compatible without interface changes.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import HTTPException

from app.services.agent.tools.registry import ToolResult

MAX_CARRY_CHARS = 12_000
AGENT_JOB_TYPE = "agent_task_run"

_SAFE_TOKEN_COUNTERS = frozenset({
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "input_tokens",
    "output_tokens",
    "prompt_cache_hit_tokens",
    "prompt_cache_miss_tokens",
    "reasoning_tokens",
})

_DEGRADED_MODEL_GAP_CODES = frozenset({
    "skill_binding_missing",
    "model_unavailable",
    "llm_unavailable",
    "model_not_configured",
})


def bounded_payload(value: Any, limit: int = MAX_CARRY_CHARS) -> Any:
    """Tool step output is carried to later tools, but never unbounded."""
    if value is None:
        return None
    try:
        encoded = json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return None
    if len(encoded) <= limit:
        return value
    return {
        "truncated": True,
        "original_chars": len(encoded),
        "reason": "context_budget",
        "preview": encoded[: max(0, limit - 200)],
    }


def model_execution_summary(result: ToolResult) -> dict[str, Any]:
    """Did a model actually run for this step, or did it take a governed degraded path?"""
    metadata = dict(result.model_metadata or {})
    degraded = str(result.degraded_path or "") or None
    model_name = metadata.get("model_name") or metadata.get("model")
    if not model_name:
        for gap in result.gaps:
            if str(gap.get("code") or "") in _DEGRADED_MODEL_GAP_CODES:
                degraded = degraded or str(gap.get("code"))
    executed = bool(model_name) and degraded is None
    return {
        "executed": executed,
        "model_name": model_name,
        "provider": metadata.get("provider") or metadata.get("provider_type"),
        "prompt_version": metadata.get("prompt_version"),
        "degraded_path": None if executed else degraded,
        "reason": None if executed else (degraded or "deterministic_path"),
    }


def continuation_job_key(task: Any, record: Any, decision: str) -> str:
    """A stable idempotency key for the run a single human decision asks for."""
    from app.services.task_queue.idempotency import semantic_idempotency_key

    return semantic_idempotency_key(
        job_type=AGENT_JOB_TYPE,
        payload={
            "agent_task_id": task.id,
            "plan_version": task.plan_version,
            "decision_id": record.id,
            "decision": decision,
        },
    )


def http_error_code(exc: HTTPException) -> str:
    detail = exc.detail
    if isinstance(detail, dict):
        return str(detail.get("error_code") or detail.get("code") or f"http_{exc.status_code}")
    return f"http_{exc.status_code}"


def safe_token_usage(usage: dict[str, Any]) -> dict[str, Any]:
    """Keep only numeric non-negative usage counters and explicit availability flag."""
    safe: dict[str, Any] = {
        key: value
        for key, value in usage.items()
        if key in _SAFE_TOKEN_COUNTERS and type(value) is int and value >= 0
    }
    if type(usage.get("usage_available")) is bool:
        safe["usage_available"] = usage["usage_available"]
    return safe
