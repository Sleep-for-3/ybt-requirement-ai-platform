"""Unit tests for pure helpers extracted from agent/runtime.py into runtime_helpers.py."""

from __future__ import annotations

from types import SimpleNamespace

from fastapi import HTTPException

from app.services.agent import runtime
from app.services.agent.runtime_helpers import (
    bounded_payload,
    continuation_job_key,
    http_error_code,
    model_execution_summary,
    safe_token_usage,
)
from app.services.agent.tools.registry import ToolResult


def test_runtime_reexports_helpers_for_backward_compatibility():
    assert runtime._bounded_payload is bounded_payload
    assert runtime._model_execution is model_execution_summary
    assert runtime._continuation_job_key is continuation_job_key
    assert runtime._http_error_code is http_error_code
    assert runtime._safe_token_usage is safe_token_usage


def test_bounded_payload_keeps_small_values_and_truncates_large_ones():
    assert bounded_payload(None) is None
    assert bounded_payload({"ok": True}, limit=100) == {"ok": True}
    truncated = bounded_payload({"blob": "x" * 500}, limit=250)
    assert truncated["truncated"] is True
    assert truncated["reason"] == "context_budget"
    assert truncated["original_chars"] > 500
    assert len(truncated["preview"]) <= 50


def test_model_execution_summary_distinguishes_real_and_degraded_paths():
    real = ToolResult(status="completed", output={}, model_metadata={"model_name": "deepseek-v4.1-flash", "provider": "cloud"})
    assert model_execution_summary(real)["executed"] is True

    degraded = ToolResult(status="completed", output={}, gaps=[{"code": "model_unavailable", "message": "timeout"}])
    summary = model_execution_summary(degraded)
    assert summary["executed"] is False
    assert summary["degraded_path"] == "model_unavailable"


def test_safe_token_usage_strips_secret_shaped_and_negative_values():
    cleaned = safe_token_usage({
        "prompt_tokens": 120,
        "completion_tokens": 45,
        "total_tokens": 165,
        "access_token": "sk-secret-must-not-leak",
        "reasoning_tokens": -5,
        "usage_available": True,
    })
    assert cleaned == {
        "prompt_tokens": 120,
        "completion_tokens": 45,
        "total_tokens": 165,
        "usage_available": True,
    }


def test_continuation_job_key_and_http_error_code():
    task = SimpleNamespace(id=7, plan_version=2)
    d1 = SimpleNamespace(id=101)
    d2 = SimpleNamespace(id=102)
    assert continuation_job_key(task, d1, "approve") == continuation_job_key(task, d1, "approve")
    assert continuation_job_key(task, d1, "approve") != continuation_job_key(task, d2, "approve")

    assert http_error_code(HTTPException(status_code=409, detail={"code": "stale-task"})) == "stale-task"
    assert http_error_code(HTTPException(status_code=403, detail="forbidden")) == "http_403"
