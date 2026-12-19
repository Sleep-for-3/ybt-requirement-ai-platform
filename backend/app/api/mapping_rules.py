from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.settings import get_settings
from app.models import MappingEvidenceReference, MappingVersion, MartField, MartToYbtMapping, Project, SourceToMartMapping, TargetField
from app.schemas import (
    MappingReviewRequest,
    MappingVersionCreate,
    MappingVersionRead,
    MartToYbtMappingCreate,
    MartToYbtMappingRead,
    MartToYbtMappingUpdate,
    SourceToMartMappingCreate,
    SourceToMartMappingRead,
    SourceToMartMappingUpdate,
)
from app.services.auth.dependencies import CurrentPrincipal
from app.schemas.mapping_adoption import MappingDraftAdoption
from app.services.llm.execution_metadata import stable_hash
from app.services.auth.permission_service import PermissionService
from app.services.governance.double_layer_review import (
    MappingGenerationNotEditable,
    ensure_double_layer_mapping_editable,
    ensure_double_layer_mapping_writable,
)
from app.services.mapping.generator_context import (
    GenerationActorError,
    GenerationBlockedError,
    GenerationStaleError,
    validate_generation_actor,
)
from app.services.mapping.mart_to_ybt_generator import generate_mart_to_ybt_draft
from app.services.mapping.source_to_mart_generator import generate_source_to_mart_draft
from app.services.task_queue.draft_generation_jobs import (
    JOB_TYPE_MART_TO_YBT,
    JOB_TYPE_SOURCE_TO_MART,
    enqueue_draft_generation_job,
    mart_to_ybt_draft_job_handler,
    should_enqueue_draft_generation,
    source_to_mart_draft_job_handler,
)

router = APIRouter(tags=["mapping rules"])

VALID_STATUSES = {"draft", "reviewed", "approved", "rejected"}


def _generation_actor_http_error(exc: GenerationActorError) -> HTTPException:
    return HTTPException(
        status_code=403,
        detail={
            "code": "generation-actor-invalid",
            "reason": str(exc),
        },
    )


def _generation_context_http_error() -> HTTPException:
    """Return a bounded failure without reflecting Context/model input text."""

    return HTTPException(
        status_code=409,
        detail={"code": "generation-context-failed"},
    )


def _generation_governance_http_error(exc: MappingGenerationNotEditable) -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={
            "code": "generation-governance-blocked",
            "reason_code": exc.reason_code,
        },
    )


def _guard_double_layer_write(db: Session, mapping_type: str, mapping, updates: dict) -> bool:
    """Shared lifecycle guard for every double-layer content write (B03 / BA01).

    Returns True when the caller explicitly re-opened a new draft revision, so the approval
    fields must be invalidated before the new content is written.
    """

    try:
        return ensure_double_layer_mapping_writable(db, mapping_type, mapping, updates=updates)
    except MappingGenerationNotEditable as exc:
        raise _generation_governance_http_error(exc) from exc


def _guard_double_layer_delete(db: Session, mapping_type: str, mapping) -> None:
    try:
        ensure_double_layer_mapping_writable(db, mapping_type, mapping, deleting=True)
    except MappingGenerationNotEditable as exc:
        raise _generation_governance_http_error(exc) from exc


def _invalidate_approval(mapping) -> None:
    """Opening a new revision clears the previous approval; the approved snapshot stays in
    mapping_versions so the old approved content remains readable."""

    mapping.reviewed_by = None
    mapping.reviewed_at = None


@router.post("/mart-fields/{mart_field_id}/source-to-mart-mappings", response_model=SourceToMartMappingRead)
def create_source_to_mart_mapping(mart_field_id: int, payload: SourceToMartMappingCreate, db: Session = Depends(get_db)) -> SourceToMartMapping:
    mart_field = _get_mart_field_or_404(db, mart_field_id)
    mapping = SourceToMartMapping(project_id=mart_field.project_id, mart_field_id=mart_field.id, **payload.model_dump())
    db.add(mapping)
    db.commit()
    db.refresh(mapping)
    return mapping


@router.get("/mart-fields/{mart_field_id}/source-to-mart-mappings", response_model=list[SourceToMartMappingRead])
def list_source_to_mart_mappings(mart_field_id: int, db: Session = Depends(get_db)) -> list[SourceToMartMapping]:
    _get_mart_field_or_404(db, mart_field_id)
    return list(db.scalars(select(SourceToMartMapping).where(SourceToMartMapping.mart_field_id == mart_field_id).order_by(SourceToMartMapping.id)).all())


@router.get("/source-to-mart-mappings/{mapping_id}", response_model=SourceToMartMappingRead)
def get_source_to_mart_mapping(mapping_id: int, db: Session = Depends(get_db)) -> SourceToMartMapping:
    return _get_source_to_mart_or_404(db, mapping_id)


@router.put("/source-to-mart-mappings/{mapping_id}", response_model=SourceToMartMappingRead)
def update_source_to_mart_mapping(mapping_id: int, payload: SourceToMartMappingUpdate, db: Session = Depends(get_db)) -> SourceToMartMapping:
    mapping = _get_source_to_mart_or_404(db, mapping_id, for_update=True)
    updates = payload.model_dump(exclude_unset=True)
    if updates.get("mapping_status") in {"approved", "rejected"}:
        _reject_legacy_review(db, mapping.project_id)
    _validate_status(updates.get("mapping_status"))
    if _guard_double_layer_write(db, "source_to_mart", mapping, updates):
        _invalidate_approval(mapping)
    _apply_updates(mapping, updates)
    db.commit()
    db.refresh(mapping)
    return mapping


@router.delete("/source-to-mart-mappings/{mapping_id}")
def delete_source_to_mart_mapping(mapping_id: int, db: Session = Depends(get_db)) -> dict[str, str]:
    mapping = _get_source_to_mart_or_404(db, mapping_id, for_update=True)
    _guard_double_layer_delete(db, "source_to_mart", mapping)
    _delete_mapping_dependencies(db, "source_to_mart", mapping_id)
    db.delete(mapping)
    db.commit()
    return {"status": "deleted"}


@router.post("/source-to-mart-mappings/{mapping_id}/generate-draft", response_model=SourceToMartMappingRead)
async def generate_source_to_mart_mapping_draft(
    mapping_id: int,
    principal: CurrentPrincipal,
    as_of: date | None = Query(default=None),
    async_mode: bool = Query(default=False),
    db: Session = Depends(get_db),
) -> SourceToMartMapping:
    mapping = _get_source_to_mart_or_404(db, mapping_id)
    try:
        validate_generation_actor(db, principal)
        authorized_project = PermissionService(
            db,
            principal,
        ).require_project_permission(mapping.project_id, "technical.edit")
        if should_enqueue_draft_generation(async_mode):
            ensure_double_layer_mapping_editable(db, "source_to_mart", mapping)
            return enqueue_draft_generation_job(
                db,
                authorized_project,
                principal,
                job_type=JOB_TYPE_SOURCE_TO_MART,
                mapping_id=mapping_id,
                as_of=as_of,
                handler=source_to_mart_draft_job_handler,
            )
        return await generate_source_to_mart_draft(
            db,
            mapping_id,
            authorized_project=authorized_project,
            actor=principal,
            as_of=as_of,
        )
    except GenerationActorError as exc:
        raise _generation_actor_http_error(exc) from exc
    except MappingGenerationNotEditable as exc:
        raise _generation_governance_http_error(exc) from exc
    except GenerationBlockedError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "generation-blocked",
                "reasons": list(exc.reasons),
                "context_budget": exc.context_budget or None,
                "context_gaps": list(exc.context_gaps),
            },
        ) from exc
    except GenerationStaleError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "stale-task",
                "changed_fields": list(exc.changed_fields),
            },
        ) from exc
    except ValueError as exc:
        raise _generation_context_http_error() from exc


@router.post("/source-to-mart-mappings/{mapping_id}/adopt-ai-draft", response_model=SourceToMartMappingRead)
def adopt_source_to_mart_draft(mapping_id: int, principal: CurrentPrincipal, payload: MappingDraftAdoption | None = None, db: Session = Depends(get_db)) -> SourceToMartMapping:
    mapping = _get_source_to_mart_or_404(db, mapping_id)
    _guard_adoption(db, principal, "source_to_mart", mapping)
    if not _has_text(mapping.ai_generated_content):
        raise HTTPException(status_code=400, detail="AI 草稿内容为空")
    _guard_confirmed_draft(mapping, payload)
    mapping.final_content = mapping.ai_generated_content
    mapping.mapping_status = "draft"
    db.commit()
    db.refresh(mapping)
    return mapping


@router.post("/source-to-mart-mappings/{mapping_id}/approve", response_model=SourceToMartMappingRead)
def approve_source_to_mart_mapping(mapping_id: int, payload: MappingReviewRequest | None = None, db: Session = Depends(get_db)) -> SourceToMartMapping:
    mapping = _get_source_to_mart_or_404(db, mapping_id)
    _reject_legacy_review(db, mapping.project_id)
    _approve_mapping(db, "source_to_mart", mapping, payload or MappingReviewRequest())
    db.commit()
    db.refresh(mapping)
    return mapping


@router.post("/source-to-mart-mappings/{mapping_id}/reject", response_model=SourceToMartMappingRead)
def reject_source_to_mart_mapping(mapping_id: int, payload: MappingReviewRequest | None = None, db: Session = Depends(get_db)) -> SourceToMartMapping:
    mapping = _get_source_to_mart_or_404(db, mapping_id)
    _reject_legacy_review(db, mapping.project_id)
    _reject_mapping(mapping, payload or MappingReviewRequest())
    db.commit()
    db.refresh(mapping)
    return mapping


@router.post("/source-to-mart-mappings/{mapping_id}/save-version", response_model=MappingVersionRead)
def save_source_to_mart_version(mapping_id: int, payload: MappingVersionCreate | None = None, db: Session = Depends(get_db)) -> MappingVersion:
    mapping = _get_source_to_mart_or_404(db, mapping_id)
    version = _create_version(db, "source_to_mart", mapping, payload or MappingVersionCreate())
    db.commit()
    db.refresh(version)
    return version


@router.post("/target-fields/{field_id}/mart-to-ybt-mappings", response_model=MartToYbtMappingRead)
def create_mart_to_ybt_mapping(field_id: int, payload: MartToYbtMappingCreate, db: Session = Depends(get_db)) -> MartToYbtMapping:
    target_field = _get_target_field_or_404(db, field_id)
    if payload.mart_field_id is not None:
        mart_field = _get_mart_field_or_404(db, payload.mart_field_id)
        if mart_field.project_id != target_field.project_id:
            raise HTTPException(status_code=400, detail="监管集市字段属于其他项目")
    mapping = MartToYbtMapping(project_id=target_field.project_id, target_field_id=target_field.id, **payload.model_dump())
    db.add(mapping)
    db.commit()
    db.refresh(mapping)
    return mapping


@router.get("/target-fields/{field_id}/mart-to-ybt-mappings", response_model=list[MartToYbtMappingRead])
def list_mart_to_ybt_mappings(field_id: int, db: Session = Depends(get_db)) -> list[MartToYbtMapping]:
    _get_target_field_or_404(db, field_id)
    return list(db.scalars(select(MartToYbtMapping).where(MartToYbtMapping.target_field_id == field_id).order_by(MartToYbtMapping.id)).all())


@router.get("/mart-to-ybt-mappings/{mapping_id}", response_model=MartToYbtMappingRead)
def get_mart_to_ybt_mapping(mapping_id: int, db: Session = Depends(get_db)) -> MartToYbtMapping:
    return _get_mart_to_ybt_or_404(db, mapping_id)


@router.put("/mart-to-ybt-mappings/{mapping_id}", response_model=MartToYbtMappingRead)
def update_mart_to_ybt_mapping(mapping_id: int, payload: MartToYbtMappingUpdate, db: Session = Depends(get_db)) -> MartToYbtMapping:
    mapping = _get_mart_to_ybt_or_404(db, mapping_id, for_update=True)
    updates = payload.model_dump(exclude_unset=True)
    if updates.get("mapping_status") in {"approved", "rejected"}:
        _reject_legacy_review(db, mapping.project_id)
    _validate_status(updates.get("mapping_status"))
    if updates.get("mart_field_id") is not None:
        mart_field = _get_mart_field_or_404(db, updates["mart_field_id"])
        if mart_field.project_id != mapping.project_id:
            raise HTTPException(status_code=400, detail="监管集市字段属于其他项目")
    if _guard_double_layer_write(db, "mart_to_ybt", mapping, updates):
        _invalidate_approval(mapping)
    _apply_updates(mapping, updates)
    db.commit()
    db.refresh(mapping)
    return mapping


@router.delete("/mart-to-ybt-mappings/{mapping_id}")
def delete_mart_to_ybt_mapping(mapping_id: int, db: Session = Depends(get_db)) -> dict[str, str]:
    mapping = _get_mart_to_ybt_or_404(db, mapping_id, for_update=True)
    _guard_double_layer_delete(db, "mart_to_ybt", mapping)
    _delete_mapping_dependencies(db, "mart_to_ybt", mapping_id)
    db.delete(mapping)
    db.commit()
    return {"status": "deleted"}


@router.post("/mart-to-ybt-mappings/{mapping_id}/generate-draft", response_model=MartToYbtMappingRead)
async def generate_mart_to_ybt_mapping_draft(
    mapping_id: int,
    principal: CurrentPrincipal,
    as_of: date | None = Query(default=None),
    async_mode: bool = Query(default=False),
    db: Session = Depends(get_db),
) -> MartToYbtMapping:
    mapping = _get_mart_to_ybt_or_404(db, mapping_id)
    try:
        validate_generation_actor(db, principal)
        authorized_project = PermissionService(
            db,
            principal,
        ).require_project_permission(mapping.project_id, "technical.edit")
        if should_enqueue_draft_generation(async_mode):
            ensure_double_layer_mapping_editable(db, "mart_to_ybt", mapping)
            return enqueue_draft_generation_job(
                db,
                authorized_project,
                principal,
                job_type=JOB_TYPE_MART_TO_YBT,
                mapping_id=mapping_id,
                as_of=as_of,
                handler=mart_to_ybt_draft_job_handler,
            )
        return await generate_mart_to_ybt_draft(
            db,
            mapping_id,
            authorized_project=authorized_project,
            actor=principal,
            as_of=as_of,
        )
    except GenerationActorError as exc:
        raise _generation_actor_http_error(exc) from exc
    except MappingGenerationNotEditable as exc:
        raise _generation_governance_http_error(exc) from exc
    except GenerationBlockedError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "generation-blocked",
                "reasons": list(exc.reasons),
                "context_budget": exc.context_budget or None,
                "context_gaps": list(exc.context_gaps),
            },
        ) from exc
    except GenerationStaleError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "stale-task",
                "changed_fields": list(exc.changed_fields),
            },
        ) from exc
    except ValueError as exc:
        raise _generation_context_http_error() from exc


@router.post("/mart-to-ybt-mappings/{mapping_id}/adopt-ai-draft", response_model=MartToYbtMappingRead)
def adopt_mart_to_ybt_draft(mapping_id: int, principal: CurrentPrincipal, payload: MappingDraftAdoption | None = None, db: Session = Depends(get_db)) -> MartToYbtMapping:
    mapping = _get_mart_to_ybt_or_404(db, mapping_id)
    _guard_adoption(db, principal, "mart_to_ybt", mapping)
    if not _has_text(mapping.ai_generated_content):
        raise HTTPException(status_code=400, detail="AI 草稿内容为空")
    _guard_confirmed_draft(mapping, payload)
    mapping.final_content = mapping.ai_generated_content
    mapping.mapping_status = "draft"
    db.commit()
    db.refresh(mapping)
    return mapping


@router.post("/mart-to-ybt-mappings/{mapping_id}/approve", response_model=MartToYbtMappingRead)
def approve_mart_to_ybt_mapping(mapping_id: int, payload: MappingReviewRequest | None = None, db: Session = Depends(get_db)) -> MartToYbtMapping:
    mapping = _get_mart_to_ybt_or_404(db, mapping_id)
    _reject_legacy_review(db, mapping.project_id)
    _approve_mapping(db, "mart_to_ybt", mapping, payload or MappingReviewRequest())
    db.commit()
    db.refresh(mapping)
    return mapping


@router.post("/mart-to-ybt-mappings/{mapping_id}/reject", response_model=MartToYbtMappingRead)
def reject_mart_to_ybt_mapping(mapping_id: int, payload: MappingReviewRequest | None = None, db: Session = Depends(get_db)) -> MartToYbtMapping:
    mapping = _get_mart_to_ybt_or_404(db, mapping_id)
    _reject_legacy_review(db, mapping.project_id)
    _reject_mapping(mapping, payload or MappingReviewRequest())
    db.commit()
    db.refresh(mapping)
    return mapping


@router.post("/mart-to-ybt-mappings/{mapping_id}/save-version", response_model=MappingVersionRead)
def save_mart_to_ybt_version(mapping_id: int, payload: MappingVersionCreate | None = None, db: Session = Depends(get_db)) -> MappingVersion:
    mapping = _get_mart_to_ybt_or_404(db, mapping_id)
    version = _create_version(db, "mart_to_ybt", mapping, payload or MappingVersionCreate())
    db.commit()
    db.refresh(version)
    return version


def _get_mart_field_or_404(db: Session, field_id: int) -> MartField:
    field = db.get(MartField, field_id)
    if field is None:
        raise HTTPException(status_code=404, detail="监管集市字段不存在")
    return field


def _get_target_field_or_404(db: Session, field_id: int) -> TargetField:
    field = db.get(TargetField, field_id)
    if field is None:
        raise HTTPException(status_code=404, detail="目标字段不存在")
    return field


def _get_source_to_mart_or_404(db: Session, mapping_id: int, *, for_update: bool = False) -> SourceToMartMapping:
    # W03: write paths take a row lock so the lifecycle guard reads a stable state and a concurrent
    # edit/submit cannot both pass on the same pre-state (SQLite ignores FOR UPDATE).
    statement = select(SourceToMartMapping).where(SourceToMartMapping.id == mapping_id)
    if for_update:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    mapping = db.scalar(statement)
    if mapping is None:
        raise HTTPException(status_code=404, detail="业务系统到监管集市映射不存在")
    return mapping


def _get_mart_to_ybt_or_404(db: Session, mapping_id: int, *, for_update: bool = False) -> MartToYbtMapping:
    statement = select(MartToYbtMapping).where(MartToYbtMapping.id == mapping_id)
    if for_update:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    mapping = db.scalar(statement)
    if mapping is None:
        raise HTTPException(status_code=404, detail="监管集市到一表通映射不存在")
    return mapping


def _apply_updates(model: object, values: dict) -> None:
    for key, value in values.items():
        setattr(model, key, value)


def _validate_status(status: str | None) -> None:
    if status is not None and status not in VALID_STATUSES:
        raise HTTPException(status_code=400, detail="mapping_status 取值不合法")


def _approve_mapping(db: Session, mapping_type: str, mapping: SourceToMartMapping | MartToYbtMapping, payload: MappingReviewRequest) -> None:
    if payload.final_content is not None:
        mapping.final_content = payload.final_content
    if not _has_text(mapping.final_content):
        raise HTTPException(status_code=400, detail="审批前必须填写 final_content")
    evidence_id = db.scalar(
        select(MappingEvidenceReference.id).where(
            MappingEvidenceReference.mapping_type == mapping_type,
            MappingEvidenceReference.mapping_id == mapping.id,
        ).limit(1)
    )
    if evidence_id is None:
        raise HTTPException(status_code=400, detail="审批前至少需要一条证据引用")
    mapping.mapping_status = "approved"
    mapping.reviewed_by = payload.reviewed_by
    mapping.reviewed_at = datetime.now(UTC)
    _create_version(
        db,
        mapping_type,
        mapping,
        MappingVersionCreate(
            # Bind the approval to the content actually approved, not to the optional request
            # value (B03): recording payload.final_content=None would leave the approval with no
            # content to verify against.
            content_snapshot=mapping.final_content,
            change_note=payload.change_note or "审核通过自动保存版本",
            created_by=payload.reviewed_by,
        ),
    )


def _reject_mapping(mapping: SourceToMartMapping | MartToYbtMapping, payload: MappingReviewRequest) -> None:
    if payload.final_content is not None:
        mapping.final_content = payload.final_content
    mapping.mapping_status = "rejected"
    mapping.reviewed_by = payload.reviewed_by
    mapping.reviewed_at = datetime.now(UTC)


def _create_version(
    db: Session,
    mapping_type: str,
    mapping: SourceToMartMapping | MartToYbtMapping,
    payload: MappingVersionCreate,
) -> MappingVersion:
    snapshot = payload.content_snapshot or mapping.final_content or mapping.ai_generated_content or "暂无口径内容。"
    current_no = db.scalar(
        select(func.max(MappingVersion.version_no)).where(
            MappingVersion.mapping_type == mapping_type,
            MappingVersion.mapping_id == mapping.id,
        )
    )
    version = MappingVersion(
        project_id=mapping.project_id,
        mapping_type=mapping_type,
        mapping_id=mapping.id,
        version_no=(current_no or 0) + 1,
        content_snapshot=snapshot,
        change_note=payload.change_note,
        created_by=payload.created_by,
    )
    db.add(version)
    db.flush()
    return version


def _delete_mapping_dependencies(db: Session, mapping_type: str, mapping_id: int) -> None:
    for model in (MappingEvidenceReference, MappingVersion):
        rows = db.scalars(select(model).where(model.mapping_type == mapping_type, model.mapping_id == mapping_id)).all()
        for row in rows:
            db.delete(row)


def _guard_adoption(db, principal, mapping_type, mapping):
    PermissionService(db, principal).require_project_permission(mapping.project_id, "technical.edit")
    model = type(mapping)
    db.execute(update(model).where(model.id == mapping.id, model.project_id == mapping.project_id)
        .values(updated_at=model.updated_at).execution_options(synchronize_session=False))
    db.refresh(mapping)
    try:
        ensure_double_layer_mapping_editable(db, mapping_type, mapping)
    except MappingGenerationNotEditable as exc:
        raise _generation_governance_http_error(exc) from exc


def _guard_confirmed_draft(mapping, payload: MappingDraftAdoption | None) -> None:
    if payload is None or payload.expected_draft_hash != stable_hash(mapping.ai_generated_content):
        raise HTTPException(status_code=409, detail={"error_code": "mapping_draft_changed"})


def _has_text(value: str | None) -> bool:
    return bool(value and value.strip())


def _reject_legacy_review(db: Session, project_id: int) -> None:
    project = db.get(Project, project_id)
    if get_settings().auth_mode == "required" or bool(project and project.governance_workflow_enabled):
        raise HTTPException(status_code=409, detail="映射审核必须通过当前审核任务完成")
