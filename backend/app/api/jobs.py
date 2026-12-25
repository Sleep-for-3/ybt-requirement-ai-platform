import asyncio
from time import perf_counter
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.performance import response_payload_bytes
from app.models import AgentStep, AgentTask, AgentToolCall, BackgroundJob, BackgroundJobItem, Project, ScenarioBusinessMapping, ScenarioTechnicalLineage, StoredFile, TargetField
from app.schemas.governance import BatchOperationRequest, BatchReviewJobRequest
from app.services.auth.dependencies import RealPrincipal
from app.services.auth.permission_service import PermissionService
from app.services.governance.audit import record_audit
from app.services.governance.notifications import notify_user
from app.services.mapping.scenario_draft_generator import generate_business_draft, generate_technical_draft
from app.services.mapping.generator_context import (
    GenerationActorError,
    GenerationBlockedError,
    GenerationStaleError,
    recover_queued_actor,
)
from app.services.governance.workflow import start_workflow
from app.services.governance.scenario_review import get_or_create_review_package
from app.services.export import export_traceability_workbook
from app.services.storage import get_storage_service
from app.services.task_queue import get_task_queue
from app.services.task_queue.domain_handlers import project_manifest_export_handler
from app.services.task_queue.idempotency import semantic_idempotency_key
from app.services.task_queue.presentation import job_submission_response


router = APIRouter(tags=["background jobs"])


@router.get("/jobs")
def list_jobs(principal: RealPrincipal, project_id: int | None = None, db: Session = Depends(get_db)) -> list[dict]:
    statement = select(BackgroundJob).order_by(BackgroundJob.id.desc()).limit(200)
    if project_id is not None:
        PermissionService(db, principal).require_project_permission(project_id, "project.view")
        statement = statement.where(BackgroundJob.project_id == project_id)
    elif not PermissionService(db, principal).is_platform_admin():
        visible = PermissionService(db, principal).visible_project_ids() or []
        statement = statement.where(BackgroundJob.project_id.in_(visible))
    return [_job_dict(job) for job in db.scalars(statement).all()]


@router.get("/projects/{project_id}/jobs/summary")
def project_jobs_summary(
    project_id: int,
    principal: RealPrincipal,
    response: Response,
    db: Session = Depends(get_db),
) -> dict[str, int]:
    """Return the header's active-job counters without loading job rows."""
    PermissionService(db, principal).require_project_permission(project_id, "project.view")
    started = perf_counter()
    counts = dict(db.execute(select(
        BackgroundJob.status,
        func.count(BackgroundJob.id),
    ).where(
        BackgroundJob.project_id == project_id,
        BackgroundJob.status.in_(("queued", "running")),
    ).group_by(BackgroundJob.status)).all())
    queued = int(counts.get("queued", 0))
    running = int(counts.get("running", 0))
    result = {"queued_count": queued, "running_count": running, "active_count": queued + running}
    response.headers["Server-Timing"] = f"jobs_summary;dur={(perf_counter() - started) * 1000:.2f}"
    response.headers["X-Response-Payload-Bytes"] = str(response_payload_bytes(result))
    return result


@router.get("/jobs/{job_id}")
def get_job(job_id: int, principal: RealPrincipal, db: Session = Depends(get_db)) -> dict:
    job = _job_or_404(db, job_id)
    if job.project_id is not None:
        PermissionService(db, principal).require_project_permission(job.project_id, "project.view")
    items = db.scalars(select(BackgroundJobItem).where(BackgroundJobItem.background_job_id == job.id).order_by(BackgroundJobItem.id)).all()
    result = _job_dict(job)
    result["items"] = [{column.key: getattr(item, column.key) for column in item.__table__.columns} for item in items]
    if job.job_type == "agent_task_run" and job.project_id is not None:
        task_id = (job.payload_summary_json or {}).get("agent_task_id")
        task = db.scalar(select(AgentTask).where(
            AgentTask.project_id == job.project_id,
            AgentTask.id == task_id if isinstance(task_id, int) else AgentTask.background_job_id == job.id,
        ))
        if task is not None:
            result["agent_task_id"] = task.id
            calls = db.execute(select(AgentToolCall, AgentStep).join(
                AgentStep, AgentStep.id == AgentToolCall.step_id,
            ).where(AgentToolCall.task_id == task.id, AgentStep.task_id == task.id).order_by(AgentToolCall.id)).all()
            result["execution_attempts"] = [
                {"id": call.id, "tool_key": call.tool_key, "step_key": step.step_key,
                 "attempt": call.attempt, "batch": run["batch"], "status": call.status,
                 "started_at": call.created_at, "updated_at": call.updated_at,
                 "duration_ms": call.duration_ms, "evidence_count": call.evidence_count,
                 "failure_code": call.failure_reason if call.status == "failed" else None}
                for call, step in calls
                if (run := (call.execution_metadata_json or {}).get("background_run"))
                and isinstance(run, dict) and run.get("job_id") == job.id and isinstance(run.get("batch"), int)
            ]
    return result


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: int, principal: RealPrincipal, db: Session = Depends(get_db)) -> dict:
    job = _job_or_404(db, job_id)
    if job.project_id is not None: PermissionService(db, principal).require_project_permission(job.project_id, "task.manage")
    try: return _job_dict(get_task_queue().cancel(db, job))
    except ValueError as exc: raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/jobs/{job_id}/retry")
def retry_job(job_id: int, principal: RealPrincipal, db: Session = Depends(get_db)) -> dict:
    job = _job_or_404(db, job_id)
    if job.project_id is not None: PermissionService(db, principal).require_project_permission(job.project_id, "task.manage")
    try: return _job_dict(get_task_queue().retry(db, job))
    except ValueError as exc: raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/jobs/{job_id}/rerun", status_code=status.HTTP_202_ACCEPTED)
def rerun_completed_job(job_id: int, principal: RealPrincipal, db: Session = Depends(get_db)) -> dict:
    original = _job_or_404(db, job_id)
    if original.project_id is not None:
        PermissionService(db, principal).require_project_permission(original.project_id, "task.manage")
    if original.status not in {"completed", "partially_completed"}:
        raise HTTPException(status_code=409, detail="只有已完成的作业才能手动重跑")
    rerun = get_task_queue().enqueue(
        db,
        job_type=original.job_type,
        institution_id=original.institution_id,
        project_id=original.project_id,
        created_by=principal.user_id,
        idempotency_key=f"rerun-of:{original.id}",
        payload_summary={**(original.payload_summary_json or {}), "rerun_of_job_id": original.id},
        handler=None,
    )
    if not getattr(rerun, "submission_deduplicated", False):
        record_audit(
            db,
            action="rerun",
            resource_type="background_job",
            resource_id=rerun.id,
            actor_user_id=principal.user_id,
            institution_id=original.institution_id,
            project_id=original.project_id,
            after={"job_type": rerun.job_type, "rerun_of_job_id": original.id, "status": rerun.status},
        )
        db.commit()
    return job_submission_response(rerun)


@router.post("/projects/{project_id}/batch/generate-business-drafts", status_code=status.HTTP_202_ACCEPTED)
def batch_business(project_id: int, payload: BatchOperationRequest, principal: RealPrincipal, db: Session = Depends(get_db), idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")) -> dict:
    return _enqueue(db, project_id, principal, "batch_ai_generation_business", payload.model_dump(mode="json"), idempotency_key, _business_handler)


@router.post("/projects/{project_id}/batch/generate-technical-drafts", status_code=status.HTTP_202_ACCEPTED)
def batch_technical(project_id: int, payload: BatchOperationRequest, principal: RealPrincipal, db: Session = Depends(get_db), idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")) -> dict:
    return _enqueue(db, project_id, principal, "batch_ai_generation_technical", payload.model_dump(mode="json"), idempotency_key, _technical_handler)


@router.post("/projects/{project_id}/batch/create-review-tasks", status_code=status.HTTP_202_ACCEPTED)
def batch_review_tasks(project_id: int, payload: BatchReviewJobRequest, principal: RealPrincipal, db: Session = Depends(get_db), idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")) -> dict:
    return _enqueue(db, project_id, principal, "batch_review_tasks", payload.model_dump(mode="json"), idempotency_key, _review_task_handler)


@router.post("/projects/{project_id}/batch/export-traceability-workbook", status_code=status.HTTP_202_ACCEPTED)
def batch_export(project_id: int, payload: BatchOperationRequest, principal: RealPrincipal, db: Session = Depends(get_db), idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")) -> dict:
    PermissionService(db, principal).require_project_permission(project_id, "export")
    return _enqueue(db, project_id, principal, "excel_export", payload.model_dump(mode="json"), idempotency_key, _export_handler)


@router.post("/projects/{project_id}/manifest-export", status_code=status.HTTP_202_ACCEPTED)
def project_manifest_export(project_id: int, principal: RealPrincipal, db: Session = Depends(get_db), idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")) -> dict:
    """W09: export the project metadata manifest (explicitly not a backup)."""

    return _enqueue(db, project_id, principal, "project_manifest_export", {}, idempotency_key, project_manifest_export_handler)


@router.post("/projects/{project_id}/backup", status_code=status.HTTP_202_ACCEPTED, deprecated=True)
def project_backup(project_id: int, principal: RealPrincipal, db: Session = Depends(get_db), idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")) -> dict:
    """Deprecated alias kept for existing clients; it produces the metadata manifest, not a backup."""

    return _enqueue(db, project_id, principal, "project_manifest_export", {}, idempotency_key, project_manifest_export_handler)


def _enqueue(db, project_id, principal, job_type, payload, idempotency_key, handler):
    project = PermissionService(db, principal).require_project_permission(project_id, "task.manage")
    server_key = semantic_idempotency_key(job_type=job_type, payload=payload)
    job = get_task_queue().enqueue(db, job_type=job_type, institution_id=project.institution_id, project_id=project.id, created_by=principal.user_id, idempotency_key=server_key, payload_summary=payload, handler=handler)
    if not getattr(job, "submission_deduplicated", False):
        record_audit(db, action="create", resource_type="background_job", resource_id=job.id, actor_user_id=principal.user_id, institution_id=project.institution_id, project_id=project.id, after={"job_type": job_type, "status": job.status})
        db.commit()
    return _job_submission_dict(job)


def _business_handler(db: Session, job: BackgroundJob) -> dict:
    return _draft_handler(
        db,
        job,
        ScenarioBusinessMapping,
        generate_business_draft,
        permission="business.edit",
    )


def _technical_handler(db: Session, job: BackgroundJob) -> dict:
    return _draft_handler(
        db,
        job,
        ScenarioTechnicalLineage,
        generate_technical_draft,
        permission="technical.edit",
    )


def _review_task_handler(db: Session, job: BackgroundJob) -> dict:
    payload=job.payload_summary_json;success=0;failed=0
    for target in payload.get("targets",[]):
        if _job_cancelled(db, job): break
        key=f"{target.get('target_field_id') or target.get('target_type')}:{target.get('scenario_id') or target.get('target_id')}"
        try:
            if payload["workflow_key"] == "scenario_mapping_review":
                package=get_or_create_review_package(db,project_id=job.project_id,target_field_id=int(target["target_field_id"]),scenario_id=int(target["scenario_id"]),created_by=job.created_by)
                target_type,target_id="scenario_review_package",package.id
            else:
                target_type,target_id=target["target_type"],int(target["target_id"])
            instance=start_workflow(db,project_id=job.project_id,workflow_key=payload["workflow_key"],target_type=target_type,target_id=target_id,created_by=job.created_by,assignments={key:int(value) for key,value in payload.get("assignments",{}).items()},due_at=payload.get("due_at"));success+=1
            db.add(BackgroundJobItem(background_job_id=job.id,item_key=key,status="completed",result_summary_json={"workflow_instance_id":instance.id}));db.commit()
        except Exception as exc:
            db.rollback();job=db.get(BackgroundJob,job.id);failed+=1;db.add(BackgroundJobItem(background_job_id=job.id,item_key=key,status="failed",result_summary_json={},error_message=str(exc)[:1000]));db.commit()
    notify_user(db,job.created_by,"batch_generation_completed","批量审核任务已创建",f"成功 {success}，失败 {failed}",project_id=job.project_id,resource_type="background_job",resource_id=job.id);db.commit()
    return {"success_count":success,"failed_count":failed,"total_count":success+failed}


def _export_handler(db: Session, job: BackgroundJob) -> dict:
    project=db.get(Project,job.project_id);content=export_traceability_workbook(db,job.project_id,job.payload_summary_json.get("target_table_id"));file_name=f"{project.name}-业务口径及技术溯源表.xlsx";saved=get_storage_service().save(content,file_name=file_name,project_id=project.id)
    row=StoredFile(institution_id=project.institution_id,project_id=project.id,storage_key=saved.storage_key,original_file_name=file_name,content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",byte_size=saved.byte_size,content_hash=saved.content_hash,classification=project.confidentiality_level,created_by=job.created_by,enabled=True);db.add(row);db.flush();db.add(BackgroundJobItem(background_job_id=job.id,item_key="workbook",status="completed",result_summary_json={"file_id":row.id,"byte_size":row.byte_size}));record_audit(db,action="export",resource_type="traceability_workbook",resource_id=row.id,actor_user_id=job.created_by,institution_id=project.institution_id,project_id=project.id,after={"file_name":file_name,"background_job_id":job.id});notify_user(db,job.created_by,"export_completed","Excel 导出完成",file_name,project_id=project.id,resource_type="stored_file",resource_id=row.id);db.commit();return {"success_count":1,"failed_count":0,"file_id":row.id,"byte_size":row.byte_size}


def _draft_handler(db, job, model, generator, *, permission: str | None = None):
    field_ids = list(job.payload_summary_json.get("field_ids") or [])
    statement = select(model).where(model.project_id == job.project_id)
    if field_ids:
        statement = statement.where(model.target_field_id.in_(field_ids))
    if job.payload_summary_json.get("scenario_id"):
        statement = statement.where(
            model.scenario_id == int(job.payload_summary_json["scenario_id"])
        )
    rows = list(db.scalars(statement).all())
    success = failed = blocked = cancelled = 0
    blocked_guidance: dict[str, Any] | None = None
    permission = permission or (
        "business.edit"
        if model is ScenarioBusinessMapping
        else "technical.edit"
    )
    prior_items = {
        item.item_key: item
        for item in db.scalars(select(BackgroundJobItem).where(
            BackgroundJobItem.background_job_id == job.id,
        )).all()
    }

    try:
        actor = recover_queued_actor(db, job.created_by)
        if not isinstance(job.project_id, int) or job.project_id <= 0:
            raise GenerationStaleError(["job.project_id"])
        authorized_project = PermissionService(
            db,
            actor,
        ).require_project_permission(job.project_id, permission)
        if (
            authorized_project.id != job.project_id
            or authorized_project.institution_id != job.institution_id
        ):
            raise GenerationStaleError(["job.project_scope"])
    except Exception as exc:
        reason_code = _queued_generation_block_code(exc)
        item_status = "blocked" if reason_code is not None else "failed"
        reason_code = reason_code or "queued_scope_failed"
        for row in rows:
            _record_draft_job_item(
                db,
                job.id,
                str(row.id),
                status=item_status,
                mapping_id=row.id,
                reason_code=reason_code,
            )
            if item_status == "blocked":
                blocked += 1
            else:
                failed += 1
        db.commit()
        return {
            "success_count": success,
            "failed_count": failed,
            "blocked_count": blocked,
            "total_count": len(rows),
        }

    for idx, row in enumerate(rows):
        row_id = row.id
        prior = prior_items.get(str(row_id))
        if prior is not None and prior.status == "completed":
            success += 1
            continue
        if _job_cancelled(db, job):
            for remaining in rows[idx:]:
                _record_draft_job_item(
                    db,
                    job.id,
                    str(remaining.id),
                    status="cancelled",
                    mapping_id=remaining.id,
                    reason_code="job_cancelled",
                )
                cancelled += 1
            db.commit()
            break
        try:
            asyncio.run(generator(
                db,
                row_id,
                authorized_project=authorized_project,
                actor=actor,
                as_of=None,
            ))
            success += 1
            _record_draft_job_item(
                db,
                job.id,
                str(row_id),
                status="completed",
                mapping_id=row_id,
            )
            db.commit()
        except Exception as exc:
            db.rollback()
            job = db.get(BackgroundJob, job.id)
            reason_code = _queued_generation_block_code(exc)
            item_status = "blocked" if reason_code is not None else "failed"
            reason_code = reason_code or "generation_failed"
            extra_summary: dict[str, Any] | None = None
            if isinstance(exc, GenerationBlockedError):
                from app.services.mapping.context_adapters import format_context_budget_guidance

                guidance = format_context_budget_guidance(exc.context_budget, exc.reasons)
                if blocked_guidance is None:
                    blocked_guidance = guidance
                extra_summary = {
                    "blocked_reason": guidance["blocked_reason"],
                    "context_budget": guidance,
                }
            if item_status == "blocked":
                blocked += 1
            else:
                failed += 1
            _record_draft_job_item(
                db,
                job.id,
                str(row_id),
                status=item_status,
                mapping_id=row_id,
                reason_code=reason_code,
                extra_summary=extra_summary,
            )
            db.commit()
    notify_user(
        db,
        job.created_by,
        "batch_generation_completed",
        "批量草稿生成已拦截" if blocked and not success and not failed else "批量草稿生成完成",
        f"成功 {success}，阻断 {blocked}，失败 {failed}" + (f"，取消 {cancelled}" if cancelled else ""),
        project_id=job.project_id,
        resource_type="background_job",
        resource_id=job.id,
    )
    db.commit()
    summary: dict[str, Any] = {
        "success_count": success,
        "failed_count": failed,
        "blocked_count": blocked,
        "total_count": len(rows),
    }
    if cancelled:
        summary["cancelled_count"] = cancelled
    if blocked_guidance is not None:
        summary["blocked_reason"] = blocked_guidance["blocked_reason"]
        summary["context_budget"] = blocked_guidance
    return summary


def _queued_generation_block_code(exc: Exception) -> str | None:
    if isinstance(exc, GenerationActorError):
        return "queued_actor_invalid"
    if isinstance(exc, GenerationBlockedError):
        return "generation_readiness_blocked"
    if isinstance(exc, GenerationStaleError):
        return "generation_stale"
    if isinstance(exc, HTTPException):
        if exc.status_code in {401, 403}:
            return "generation_permission_denied"
        if exc.status_code == 409:
            return "generation_governance_blocked"
    return None


def _record_draft_job_item(
    db: Session,
    job_id: int,
    item_key: str,
    *,
    status: str,
    mapping_id: int,
    reason_code: str | None = None,
    extra_summary: dict[str, Any] | None = None,
) -> None:
    item = db.scalar(select(BackgroundJobItem).where(
        BackgroundJobItem.background_job_id == job_id,
        BackgroundJobItem.item_key == item_key,
    ))
    if item is None:
        item = BackgroundJobItem(
            background_job_id=job_id,
            item_key=item_key,
            result_summary_json={},
        )
        db.add(item)
    result: dict[str, Any] = {"mapping_id": mapping_id}
    if reason_code is not None:
        result["reason_code"] = reason_code
    if extra_summary:
        result.update(extra_summary)
    item.status = status
    item.result_summary_json = result
    item.error_message = reason_code


def _job_cancelled(db: Session, job: BackgroundJob) -> bool:
    db.expire(job)
    db.refresh(job)
    return job.status == "cancelled"


def _job_or_404(db, job_id):
    job=db.get(BackgroundJob,job_id)
    if job is None: raise HTTPException(status_code=404,detail="后台作业不存在")
    return job


def _job_dict(job): return {column.key:getattr(job,column.key) for column in job.__table__.columns}


def _job_submission_dict(job):
    return job_submission_response(job)
