"""Durable async job handlers and submission helpers for the 4 draft-generation endpoints (P1-6)."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date
from typing import Any, Awaitable, Callable

from fastapi import status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.core.settings import get_settings
from app.models import BackgroundJob, Project
from app.services.auth.dependencies import Principal
from app.services.auth.permission_service import PermissionService
from app.services.governance.double_layer_review import MappingGenerationNotEditable
from app.services.mapping.generator_context import (
    GenerationActorError,
    GenerationBlockedError,
    GenerationStaleError,
    recover_queued_actor,
)
from app.services.mapping.mart_to_ybt_generator import generate_mart_to_ybt_draft
from app.services.mapping.scenario_draft_generator import generate_business_draft, generate_technical_draft
from app.services.mapping.source_to_mart_generator import generate_source_to_mart_draft
from app.services.task_queue.attempt import AttemptLeaseLost, bind_attempt, current_attempt
from app.services.task_queue.presentation import job_submission_response
from app.services.task_queue.submission import submit_project_job


JOB_TYPE_SOURCE_TO_MART = "source_to_mart_draft_generation"
JOB_TYPE_MART_TO_YBT = "mart_to_ybt_draft_generation"
JOB_TYPE_SCENARIO_BUSINESS = "scenario_business_draft_generation"
JOB_TYPE_SCENARIO_TECHNICAL = "scenario_technical_draft_generation"


def should_enqueue_draft_generation(async_mode: Any) -> bool:
    """Return True when a generate-draft request must return 202 + job_id instead of blocking.

    Production/staging queues (non-inline, e.g. Celery) always enqueue asynchronously so HTTP
    workers never block on multi-minute LLM calls. Inline mode stays synchronous by default for
    existing unit/API callers unless ``async_mode=true`` is explicitly requested.
    """
    if async_mode is True:
        return True
    return str(get_settings().task_queue_provider or "inline").strip().lower() != "inline"


def _run_coroutine(coro: Awaitable[Any]) -> Any:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def _parse_as_of(value: Any) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def _resolve_job_actor(db: Session, job: BackgroundJob) -> Principal:
    payload = dict(job.payload_summary_json or {})
    if payload.get("legacy_optional_actor") is True and get_settings().auth_mode == "optional":
        return Principal(None, "legacy-system", "Legacy development mode", True)
    if job.created_by and int(job.created_by) > 0:
        return recover_queued_actor(db, job.created_by)
    if get_settings().auth_mode == "optional":
        return Principal(None, "legacy-system", "Legacy development mode", True)
    return recover_queued_actor(db, job.created_by)


def _format_draft_failure(exc: Exception) -> str:
    if isinstance(exc, GenerationBlockedError):
        reasons = "；".join(str(r) for r in (exc.reasons or [])) or "上下文或前置条件未满足"
        return f"草稿生成被拦截（generation-blocked）：{reasons}"
    if isinstance(exc, GenerationStaleError):
        fields = "、".join(str(f) for f in (exc.changed_fields or [])) or "关联数据"
        return f"草稿生成期间数据已变更（stale-task）：{fields}"
    if isinstance(exc, MappingGenerationNotEditable):
        return f"当前映射状态不允许生成草稿：{exc}"
    if isinstance(exc, GenerationActorError):
        return f"草稿生成执行人校验失败：{exc}"
    if hasattr(exc, "status_code") and hasattr(exc, "detail"):
        return f"草稿生成被拒绝（HTTP {exc.status_code}）：{exc.detail}"
    return f"草稿生成失败：{type(exc).__name__}"


def _run_single_draft_job(
    db: Session,
    job: BackgroundJob,
    *,
    mapping_type: str,
    permission: str,
    generator: Callable[..., Awaitable[Any]],
) -> dict[str, Any]:
    payload = dict(job.payload_summary_json or {})
    mapping_id = int(payload["mapping_id"])
    as_of = _parse_as_of(payload.get("as_of"))
    summary = {
        "mapping_type": mapping_type,
        "mapping_id": mapping_id,
        "status": "completed",
    }
    previous_attempt = current_attempt(db)
    if previous_attempt is not None:
        bind_attempt(db, replace(previous_attempt, atomic_terminal_summary=summary))
    try:
        actor = _resolve_job_actor(db, job)
        if not isinstance(job.project_id, int) or job.project_id <= 0:
            raise GenerationStaleError(["job.project_id"])
        authorized_project = PermissionService(db, actor).require_project_permission(
            job.project_id,
            permission,
        )
        _run_coroutine(
            generator(
                db,
                mapping_id,
                authorized_project=authorized_project,
                actor=actor,
                as_of=as_of,
            )
        )
    except AttemptLeaseLost:
        raise
    except Exception as exc:  # noqa: BLE001 - durable job must record safe Chinese failure message
        raise RuntimeError(_format_draft_failure(exc)) from exc
    finally:
        if previous_attempt is not None:
            bind_attempt(db, previous_attempt)
    return summary


def source_to_mart_draft_job_handler(db: Session, job: BackgroundJob) -> dict[str, Any]:
    return _run_single_draft_job(
        db,
        job,
        mapping_type="source_to_mart",
        permission="technical.edit",
        generator=generate_source_to_mart_draft,
    )


def mart_to_ybt_draft_job_handler(db: Session, job: BackgroundJob) -> dict[str, Any]:
    return _run_single_draft_job(
        db,
        job,
        mapping_type="mart_to_ybt",
        permission="technical.edit",
        generator=generate_mart_to_ybt_draft,
    )


def scenario_business_draft_job_handler(db: Session, job: BackgroundJob) -> dict[str, Any]:
    return _run_single_draft_job(
        db,
        job,
        mapping_type="scenario_business",
        permission="business.edit",
        generator=generate_business_draft,
    )


def scenario_technical_draft_job_handler(db: Session, job: BackgroundJob) -> dict[str, Any]:
    return _run_single_draft_job(
        db,
        job,
        mapping_type="scenario_technical",
        permission="technical.edit",
        generator=generate_technical_draft,
    )


def enqueue_draft_generation_job(
    db: Session,
    project: Project,
    principal: Principal,
    *,
    job_type: str,
    mapping_id: int,
    as_of: date | None,
    handler: Callable[[Session, BackgroundJob], dict[str, Any]],
) -> JSONResponse:
    payload: dict[str, Any] = {"mapping_id": int(mapping_id)}
    if as_of is not None:
        payload["as_of"] = as_of.isoformat()
    if principal.is_legacy_system and get_settings().auth_mode == "optional":
        payload["legacy_optional_actor"] = True
    job = submit_project_job(
        db,
        project,
        principal,
        job_type=job_type,
        payload=payload,
        handler=handler,
    )
    return JSONResponse(
        status_code=status.HTTP_202_ACCEPTED,
        content=jsonable_encoder(job_submission_response(job)),
    )
