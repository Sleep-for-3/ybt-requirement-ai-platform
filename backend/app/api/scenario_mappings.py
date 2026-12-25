from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.settings import get_settings
from app.models import MappingEvidenceReference, ProductScenario, Project, ScenarioBusinessMapping, ScenarioTechnicalLineage, TargetField
from app.schemas import (
    ConfirmMappingRequest,
    ScenarioBusinessMappingCreate,
    ScenarioBusinessMappingRead,
    ScenarioBusinessMappingUpdate,
    ScenarioTechnicalLineageCreate,
    ScenarioTechnicalLineageRead,
    ScenarioTechnicalLineageUpdate,
)
from app.schemas.mapping_adoption import ScenarioDraftAdoption
from app.services.mapping.scenario_draft_generator import generate_business_draft, generate_technical_draft
from app.services.mapping.scenario_versioning import (
    normalize_utc_timestamp,
    scenario_ai_draft_hash,
    scenario_conflict_snapshot,
    scenario_record_version,
)
from app.services.task_queue.draft_generation_jobs import (
    JOB_TYPE_SCENARIO_BUSINESS,
    JOB_TYPE_SCENARIO_TECHNICAL,
    enqueue_draft_generation_job,
    scenario_business_draft_job_handler,
    scenario_technical_draft_job_handler,
    should_enqueue_draft_generation,
)
from app.services.auth.dependencies import CurrentPrincipal
from app.services.auth.permission_service import PermissionService
from app.services.governance.scenario_review import ensure_scenario_mapping_editable
from app.services.mapping.generator_context import (
    GenerationActorError,
    GenerationBlockedError,
    GenerationStaleError,
    validate_generation_actor,
)

router = APIRouter(tags=["scenario mappings"])

PROCESSING_LOGIC_TYPES = {
    "direct", "default_value", "code_mapping", "concatenate", "calculate", "conditional",
    "manual_supplement", "external_data", "pending_confirmation",
}
CONFIRM_STATUSES = {"draft", "pending", "confirmed", "rejected"}


def _generation_actor_http_error(exc: GenerationActorError) -> HTTPException:
    return HTTPException(
        status_code=403,
        detail={
            "code": "generation-actor-invalid",
            "reason": str(exc),
        },
    )


def _generation_context_http_error() -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={"code": "generation-context-failed"},
    )


@router.post("/target-fields/{field_id}/scenarios/{scenario_id}/business-mapping", response_model=ScenarioBusinessMappingRead)
def create_business_mapping(field_id: int, scenario_id: int, payload: ScenarioBusinessMappingCreate, principal: CurrentPrincipal, db: Session = Depends(get_db)) -> ScenarioBusinessMapping:
    field, scenario = _field_and_scenario(db, field_id, scenario_id)
    values = payload.model_dump()
    if principal.user_id is not None: values["created_by"] = principal.username
    mapping = ScenarioBusinessMapping(project_id=field.project_id, target_field_id=field.id, scenario_id=scenario.id, **values)
    db.add(mapping)
    _commit_unique(db, "Business mapping already exists for this field and scenario")
    db.refresh(mapping)
    return mapping


@router.get("/target-fields/{field_id}/scenario-business-mappings", response_model=list[ScenarioBusinessMappingRead])
def list_business_mappings(field_id: int, db: Session = Depends(get_db)) -> list[ScenarioBusinessMapping]:
    _field_or_404(db, field_id)
    return list(db.scalars(select(ScenarioBusinessMapping).where(ScenarioBusinessMapping.target_field_id == field_id).order_by(ScenarioBusinessMapping.scenario_id)).all())


@router.get("/scenario-business-mappings/{mapping_id}", response_model=ScenarioBusinessMappingRead)
def get_business_mapping(mapping_id: int, db: Session = Depends(get_db)) -> ScenarioBusinessMapping:
    return _business_or_404(db, mapping_id)


@router.put("/scenario-business-mappings/{mapping_id}", response_model=ScenarioBusinessMappingRead)
def update_business_mapping(mapping_id: int, payload: ScenarioBusinessMappingUpdate, db: Session = Depends(get_db)) -> ScenarioBusinessMapping:
    mapping = _business_or_404(db, mapping_id)
    _lock_scenario_row(db, mapping)
    ensure_scenario_mapping_editable(db, "scenario_business", mapping.id)
    updates = payload.model_dump(exclude_unset=True)
    _guard_scenario_update(mapping, updates)
    _apply(mapping, updates)
    db.commit()
    db.refresh(mapping)
    return mapping


@router.delete("/scenario-business-mappings/{mapping_id}")
def delete_business_mapping(mapping_id: int, db: Session = Depends(get_db)) -> dict[str, str]:
    mapping = _business_or_404(db, mapping_id)
    ensure_scenario_mapping_editable(db, "scenario_business", mapping.id)
    db.delete(mapping)
    db.commit()
    return {"status": "deleted"}


@router.post("/scenario-business-mappings/{mapping_id}/adopt-ai-draft", response_model=ScenarioBusinessMappingRead)
def adopt_business_draft(
    mapping_id: int,
    payload: ScenarioDraftAdoption | None = None,
    db: Session = Depends(get_db),
) -> ScenarioBusinessMapping:
    mapping = _business_or_404(db, mapping_id)
    _lock_scenario_row(db, mapping)
    ensure_scenario_mapping_editable(db, "scenario_business", mapping.id)
    if not _has_text(mapping.ai_generated_content):
        raise HTTPException(status_code=400, detail="AI 草稿内容为空")
    _guard_scenario_draft_adoption(mapping, payload, status_field="business_confirm_status")
    mapping.final_content = mapping.ai_generated_content
    mapping.business_confirm_status = "draft"
    db.commit()
    db.refresh(mapping)
    return mapping


@router.post("/scenario-business-mappings/{mapping_id}/generate-draft", response_model=ScenarioBusinessMappingRead)
async def generate_scenario_business_draft(
    mapping_id: int,
    principal: CurrentPrincipal,
    as_of: date | None = Query(default=None),
    async_mode: bool = Query(default=False),
    db: Session = Depends(get_db),
) -> ScenarioBusinessMapping:
    mapping = _business_or_404(db, mapping_id)
    try:
        validate_generation_actor(db, principal)
        authorized_project = PermissionService(
            db,
            principal,
        ).require_project_permission(mapping.project_id, "business.edit")
        ensure_scenario_mapping_editable(db, "scenario_business", mapping.id)
        if should_enqueue_draft_generation(async_mode):
            return enqueue_draft_generation_job(
                db,
                authorized_project,
                principal,
                job_type=JOB_TYPE_SCENARIO_BUSINESS,
                mapping_id=mapping_id,
                as_of=as_of,
                handler=scenario_business_draft_job_handler,
            )
        return await generate_business_draft(
            db,
            mapping_id,
            authorized_project=authorized_project,
            actor=principal,
            as_of=as_of,
        )
    except GenerationActorError as exc:
        raise _generation_actor_http_error(exc) from exc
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


@router.post("/scenario-business-mappings/{mapping_id}/confirm", response_model=ScenarioBusinessMappingRead)
def confirm_business_mapping(mapping_id: int, principal: CurrentPrincipal, payload: ConfirmMappingRequest | None = None, db: Session = Depends(get_db)) -> ScenarioBusinessMapping:
    mapping = _business_or_404(db, mapping_id)
    _reject_legacy_confirmation(db, mapping.project_id)
    if principal.user_id is not None and mapping.created_by in {principal.username, str(principal.user_id)}:
        raise HTTPException(status_code=409, detail="业务口径编写人不能确认自己编写的内容")
    if not (_has_text(mapping.business_definition) or _has_text(mapping.final_content)):
        raise HTTPException(status_code=400, detail="确认前必须填写业务定义或最终内容")
    _require_evidence(db, "scenario_business", mapping.id)
    mapping.business_confirm_status = "confirmed"
    mapping.business_confirm_at = datetime.now(UTC)
    if payload and payload.confirmed_by:
        mapping.business_owner = payload.confirmed_by
    db.commit()
    db.refresh(mapping)
    return mapping


@router.post("/scenario-business-mappings/{mapping_id}/reject", response_model=ScenarioBusinessMappingRead)
def reject_business_mapping(mapping_id: int, db: Session = Depends(get_db)) -> ScenarioBusinessMapping:
    mapping = _business_or_404(db, mapping_id)
    _reject_legacy_confirmation(db, mapping.project_id)
    mapping.business_confirm_status = "rejected"
    mapping.business_confirm_at = datetime.now(UTC)
    db.commit()
    db.refresh(mapping)
    return mapping


@router.post("/target-fields/{field_id}/scenarios/{scenario_id}/technical-lineage", response_model=ScenarioTechnicalLineageRead)
def create_technical_lineage(field_id: int, scenario_id: int, payload: ScenarioTechnicalLineageCreate, principal: CurrentPrincipal, db: Session = Depends(get_db)) -> ScenarioTechnicalLineage:
    field, scenario = _field_and_scenario(db, field_id, scenario_id)
    _validate_logic_type(payload.processing_logic_type)
    if payload.business_mapping_id is not None:
        business = _business_or_404(db, payload.business_mapping_id)
        if business.target_field_id != field.id or business.scenario_id != scenario.id:
            raise HTTPException(status_code=400, detail="业务口径属于其他字段或场景")
    values = payload.model_dump()
    if principal.user_id is not None: values["created_by"] = principal.username
    lineage = ScenarioTechnicalLineage(project_id=field.project_id, target_field_id=field.id, scenario_id=scenario.id, **values)
    db.add(lineage)
    _commit_unique(db, "Technical lineage already exists for this field and scenario")
    db.refresh(lineage)
    return lineage


@router.get("/target-fields/{field_id}/scenario-technical-lineages", response_model=list[ScenarioTechnicalLineageRead])
def list_technical_lineages(field_id: int, db: Session = Depends(get_db)) -> list[ScenarioTechnicalLineage]:
    _field_or_404(db, field_id)
    return list(db.scalars(select(ScenarioTechnicalLineage).where(ScenarioTechnicalLineage.target_field_id == field_id).order_by(ScenarioTechnicalLineage.scenario_id)).all())


@router.get("/scenario-technical-lineages/{lineage_id}", response_model=ScenarioTechnicalLineageRead)
def get_technical_lineage(lineage_id: int, db: Session = Depends(get_db)) -> ScenarioTechnicalLineage:
    return _lineage_or_404(db, lineage_id)


@router.put("/scenario-technical-lineages/{lineage_id}", response_model=ScenarioTechnicalLineageRead)
def update_technical_lineage(lineage_id: int, payload: ScenarioTechnicalLineageUpdate, db: Session = Depends(get_db)) -> ScenarioTechnicalLineage:
    lineage = _lineage_or_404(db, lineage_id)
    _lock_scenario_row(db, lineage)
    ensure_scenario_mapping_editable(db, "scenario_technical", lineage.id)
    _validate_logic_type(payload.processing_logic_type)
    updates = payload.model_dump(exclude_unset=True)
    _guard_scenario_update(lineage, updates)
    _apply(lineage, updates)
    db.commit()
    db.refresh(lineage)
    return lineage


@router.delete("/scenario-technical-lineages/{lineage_id}")
def delete_technical_lineage(lineage_id: int, db: Session = Depends(get_db)) -> dict[str, str]:
    lineage = _lineage_or_404(db, lineage_id)
    ensure_scenario_mapping_editable(db, "scenario_technical", lineage.id)
    db.delete(lineage)
    db.commit()
    return {"status": "deleted"}


@router.post("/scenario-technical-lineages/{lineage_id}/adopt-ai-draft", response_model=ScenarioTechnicalLineageRead)
def adopt_technical_draft(
    lineage_id: int,
    payload: ScenarioDraftAdoption | None = None,
    db: Session = Depends(get_db),
) -> ScenarioTechnicalLineage:
    lineage = _lineage_or_404(db, lineage_id)
    _lock_scenario_row(db, lineage)
    ensure_scenario_mapping_editable(db, "scenario_technical", lineage.id)
    if not _has_text(lineage.ai_generated_content):
        raise HTTPException(status_code=400, detail="AI 草稿内容为空")
    _guard_scenario_draft_adoption(lineage, payload, status_field="tech_confirm_status")
    lineage.final_content = lineage.ai_generated_content
    lineage.tech_confirm_status = "draft"
    db.commit()
    db.refresh(lineage)
    return lineage


@router.post("/scenario-technical-lineages/{lineage_id}/generate-draft", response_model=ScenarioTechnicalLineageRead)
async def generate_scenario_technical_draft(
    lineage_id: int,
    principal: CurrentPrincipal,
    as_of: date | None = Query(default=None),
    async_mode: bool = Query(default=False),
    db: Session = Depends(get_db),
) -> ScenarioTechnicalLineage:
    lineage = _lineage_or_404(db, lineage_id)
    try:
        validate_generation_actor(db, principal)
        authorized_project = PermissionService(
            db,
            principal,
        ).require_project_permission(lineage.project_id, "technical.edit")
        ensure_scenario_mapping_editable(db, "scenario_technical", lineage.id)
        if should_enqueue_draft_generation(async_mode):
            return enqueue_draft_generation_job(
                db,
                authorized_project,
                principal,
                job_type=JOB_TYPE_SCENARIO_TECHNICAL,
                mapping_id=lineage_id,
                as_of=as_of,
                handler=scenario_technical_draft_job_handler,
            )
        return await generate_technical_draft(
            db,
            lineage_id,
            authorized_project=authorized_project,
            actor=principal,
            as_of=as_of,
        )
    except GenerationActorError as exc:
        raise _generation_actor_http_error(exc) from exc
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


@router.post("/scenario-technical-lineages/{lineage_id}/confirm", response_model=ScenarioTechnicalLineageRead)
def confirm_technical_lineage(lineage_id: int, principal: CurrentPrincipal, payload: ConfirmMappingRequest | None = None, db: Session = Depends(get_db)) -> ScenarioTechnicalLineage:
    lineage = _lineage_or_404(db, lineage_id)
    _reject_legacy_confirmation(db, lineage.project_id)
    if principal.user_id is not None and lineage.created_by in {principal.username, str(principal.user_id)}:
        raise HTTPException(status_code=409, detail="技术溯源编写人不能确认自己编写的内容")
    missing = []
    if not _has_text(lineage.source_system_name):
        missing.append("source_system_name")
    if not _has_text(lineage.processing_logic_type):
        missing.append("processing_logic_type")
    if not (_has_text(lineage.final_content) or _has_text(lineage.processing_logic)):
        missing.append("final_content_or_processing_logic")
    if missing:
        raise HTTPException(status_code=400, detail=f"确认前缺少必填字段：{', '.join(missing)}")
    _require_evidence(db, "scenario_technical", lineage.id)
    lineage.tech_confirm_status = "confirmed"
    lineage.tech_confirm_at = datetime.now(UTC)
    if payload and payload.confirmed_by:
        lineage.tech_owner = payload.confirmed_by
    db.commit()
    db.refresh(lineage)
    return lineage


@router.post("/scenario-technical-lineages/{lineage_id}/reject", response_model=ScenarioTechnicalLineageRead)
def reject_technical_lineage(lineage_id: int, db: Session = Depends(get_db)) -> ScenarioTechnicalLineage:
    lineage = _lineage_or_404(db, lineage_id)
    _reject_legacy_confirmation(db, lineage.project_id)
    lineage.tech_confirm_status = "rejected"
    lineage.tech_confirm_at = datetime.now(UTC)
    db.commit()
    db.refresh(lineage)
    return lineage


def _field_and_scenario(db: Session, field_id: int, scenario_id: int) -> tuple[TargetField, ProductScenario]:
    field = _field_or_404(db, field_id)
    scenario = db.get(ProductScenario, scenario_id)
    if scenario is None:
        raise HTTPException(status_code=404, detail="场景不存在")
    if scenario.project_id != field.project_id:
        raise HTTPException(status_code=400, detail="场景属于其他项目")
    return field, scenario


def _field_or_404(db: Session, field_id: int) -> TargetField:
    field = db.get(TargetField, field_id)
    if field is None:
        raise HTTPException(status_code=404, detail="目标字段不存在")
    return field


def _business_or_404(db: Session, mapping_id: int) -> ScenarioBusinessMapping:
    mapping = db.get(ScenarioBusinessMapping, mapping_id)
    if mapping is None:
        raise HTTPException(status_code=404, detail="场景业务口径不存在")
    return mapping


def _lineage_or_404(db: Session, lineage_id: int) -> ScenarioTechnicalLineage:
    lineage = db.get(ScenarioTechnicalLineage, lineage_id)
    if lineage is None:
        raise HTTPException(status_code=404, detail="场景技术溯源不存在")
    return lineage


def _validate_logic_type(value: str | None) -> None:
    if value is not None and value not in PROCESSING_LOGIC_TYPES:
        raise HTTPException(status_code=400, detail="processing_logic_type 取值不合法")


def _reject_legacy_confirmation(db: Session, project_id: int) -> None:
    project = db.get(Project, project_id)
    if get_settings().auth_mode == "required" or bool(project and project.governance_workflow_enabled):
        raise HTTPException(status_code=409, detail="确认必须通过当前审核任务完成")


def _lock_scenario_row(db: Session, row: ScenarioBusinessMapping | ScenarioTechnicalLineage) -> None:
    model = type(row)
    db.execute(
        update(model)
        .where(model.id == row.id, model.project_id == row.project_id)
        .values(updated_at=model.updated_at)
        .execution_options(synchronize_session=False)
    )
    db.refresh(row)


def _conflict_detail(
    row: ScenarioBusinessMapping | ScenarioTechnicalLineage,
    *,
    error_code: str,
    message: str,
    expected_record_version: str | None = None,
    expected_draft_hash: str | None = None,
) -> dict[str, object]:
    current = scenario_conflict_snapshot(row)
    return {
        "error_code": error_code,
        "msg": message,
        "message": message,
        "expected_record_version": expected_record_version,
        "current_record_version": current["record_version"],
        "expected_draft_hash": expected_draft_hash,
        "current_draft_hash": current["ai_draft_hash"],
        "current_ai_generated_content": row.ai_generated_content,
        "current_final_content": row.final_content,
        "current_confirm_status": getattr(
            row,
            "business_confirm_status",
            getattr(row, "tech_confirm_status", None),
        ),
        "current": current,
    }


def _guard_scenario_update(
    row: ScenarioBusinessMapping | ScenarioTechnicalLineage,
    updates: dict,
) -> None:
    expected_record_version = updates.pop("expected_record_version", None)
    expected_updated_at = updates.pop("expected_updated_at", None)

    # D01: ordinary save must never mutate or overwrite read-only AI candidate drafts.
    if "ai_generated_content" in updates:
        incoming_ai = updates.pop("ai_generated_content")
        if incoming_ai != row.ai_generated_content:
            raise HTTPException(
                status_code=409,
                detail=_conflict_detail(
                    row,
                    error_code="ai_draft_readonly",
                    message="系统候选为只读内容，普通保存不能修改 AI 草稿。",
                    expected_record_version=expected_record_version,
                ),
            )

    current_version = scenario_record_version(row)
    if expected_record_version is not None and expected_record_version != current_version:
        raise HTTPException(
            status_code=409,
            detail=_conflict_detail(
                row,
                error_code="mapping_version_conflict",
                message="该记录已被其他窗口或任务更新，本地输入已保留，请先比对差异后再保存。",
                expected_record_version=expected_record_version,
            ),
        )
    if expected_updated_at is not None:
        if normalize_utc_timestamp(expected_updated_at) != normalize_utc_timestamp(row.updated_at):
            raise HTTPException(
                status_code=409,
                detail=_conflict_detail(
                    row,
                    error_code="mapping_version_conflict",
                    message="该记录已被其他窗口或任务更新，本地输入已保留，请先比对差异后再保存。",
                    expected_record_version=expected_record_version,
                ),
            )
    if expected_record_version is None and expected_updated_at is None:
        # Guard against stale callers that omit optimistic version preconditions and attempt
        # to overwrite already-populated human fields.
        for key, new_value in updates.items():
            current_value = getattr(row, key, None)
            if isinstance(current_value, str) and current_value.strip() and new_value != current_value:
                raise HTTPException(
                    status_code=409,
                    detail=_conflict_detail(
                        row,
                        error_code="mapping_version_required",
                        message="修改已有人工内容时必须提供当前记录版本，请刷新核对后再保存。",
                    ),
                )


def _guard_scenario_draft_adoption(
    row: ScenarioBusinessMapping | ScenarioTechnicalLineage,
    payload: ScenarioDraftAdoption | None,
    *,
    status_field: str,
) -> None:
    current_draft_hash = scenario_ai_draft_hash(row.ai_generated_content)
    current_version = scenario_record_version(row)
    if payload is None or payload.expected_draft_hash != current_draft_hash:
        raise HTTPException(
            status_code=409,
            detail=_conflict_detail(
                row,
                error_code="mapping_draft_changed",
                message="系统候选草稿已变化，请先比对最新候选与当前人工内容后再采用。",
                expected_record_version=payload.expected_record_version if payload else None,
                expected_draft_hash=payload.expected_draft_hash if payload else None,
            ),
        )
    if payload.expected_record_version is not None and payload.expected_record_version != current_version:
        raise HTTPException(
            status_code=409,
            detail=_conflict_detail(
                row,
                error_code="mapping_version_conflict",
                message="记录版本已更新（人工内容可能已变化），请核对最新差异后再决定是否采用。",
                expected_record_version=payload.expected_record_version,
                expected_draft_hash=payload.expected_draft_hash,
            ),
        )
    if payload.expected_record_version is None and _has_text(row.final_content):
        raise HTTPException(
            status_code=409,
            detail=_conflict_detail(
                row,
                error_code="mapping_version_required",
                message="当前已存在人工最终内容，采用候选前必须核对当前记录版本。",
                expected_draft_hash=payload.expected_draft_hash,
            ),
        )


def _apply(model: object, values: dict) -> None:
    for key, value in values.items():
        setattr(model, key, value)


def _has_text(value: str | None) -> bool:
    return bool(value and value.strip())


def _require_evidence(db: Session, mapping_type: str, mapping_id: int) -> None:
    evidence_id = db.scalar(select(MappingEvidenceReference.id).where(
        MappingEvidenceReference.mapping_type == mapping_type,
        MappingEvidenceReference.mapping_id == mapping_id,
    ).limit(1))
    if evidence_id is None:
        raise HTTPException(status_code=400, detail="确认前至少需要一条证据引用")


def _commit_unique(db: Session, detail: str) -> None:
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=detail) from exc
