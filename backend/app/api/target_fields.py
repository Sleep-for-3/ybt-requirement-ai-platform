from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from app.core.database import get_db
from app.models import (
    FieldMappingDraft,
    ProductScenario,
    ScenarioBusinessMapping,
    ScenarioReviewPackage,
    ScenarioTechnicalLineage,
    TargetField,
    TargetTable,
)
from app.schemas import FieldMappingDraftRead, GenerateMappingRequest, ReviewDraftRequest, TargetFieldCreate, TargetFieldRead
from app.services.auth.dependencies import CurrentPrincipal
from app.services.auth.permission_service import PermissionService

router = APIRouter(prefix="/fields", tags=["fields"])


def _has_nonempty_text(value: str | None) -> bool:
    return bool(value and value.strip())


def _derive_calibration_status(
    business: ScenarioBusinessMapping | None,
    lineage: ScenarioTechnicalLineage | None,
    review_pkg: ScenarioReviewPackage | None,
) -> tuple[str, str | None]:
    pkg_status = (review_pkg.status if review_pkg else "") or ""
    biz_status = (business.business_confirm_status if business else "") or ""
    tech_status = (lineage.tech_confirm_status if lineage else "") or ""

    if pkg_status == "approved" or (biz_status in {"confirmed", "approved"} and tech_status in {"confirmed", "approved"}):
        return "confirmed", None
    if pkg_status in {"in_review", "submitted", "under_review"}:
        return "in_review", None

    gap_reasons: list[str] = []
    if business and _has_nonempty_text(business.open_questions):
        gap_reasons.append(business.open_questions.strip())
    if lineage and _has_nonempty_text(lineage.open_questions) and lineage.open_questions.strip() not in gap_reasons:
        gap_reasons.append(lineage.open_questions.strip())
    if pkg_status in {"returned", "rejected"}:
        gap_reasons.append("审核已退回或驳回，需修订后重新提交")
    if biz_status == "rejected" or tech_status == "rejected":
        gap_reasons.append("存在已驳回口径，需核对后修订")
    if gap_reasons:
        return "gap", "；".join(gap_reasons)

    return "pending", None


@router.get("/calibration-queue")
def list_calibration_queue(
    project_id: int,
    principal: CurrentPrincipal,
    scenario_id: int | None = None,
    target_table_id: int | None = None,
    q: str | None = None,
    status: str = Query(default="all"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> dict:
    PermissionService(db, principal).require_project_permission(project_id, "project.view")

    scenarios = list(
        db.scalars(
            select(ProductScenario)
            .where(ProductScenario.project_id == project_id, ProductScenario.enabled.is_(True))
            .order_by(ProductScenario.sort_order, ProductScenario.id)
        ).all()
    )
    resolved_scenario_id = scenario_id
    if resolved_scenario_id is None and scenarios:
        resolved_scenario_id = scenarios[0].id

    tables = list(
        db.scalars(
            select(TargetTable)
            .where(TargetTable.project_id == project_id)
            .order_by(TargetTable.id)
        ).all()
    )
    table_map = {t.id: t for t in tables}

    stmt = select(TargetField).where(TargetField.project_id == project_id)
    if target_table_id is not None:
        stmt = stmt.where(TargetField.target_table_id == target_table_id)
    if q and q.strip():
        like_pat = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                TargetField.field_code.ilike(like_pat),
                TargetField.field_name.ilike(like_pat),
                TargetField.report_name.ilike(like_pat),
            )
        )
    all_fields = list(db.scalars(stmt.order_by(TargetField.id)).all())

    biz_by_field: dict[int, ScenarioBusinessMapping] = {}
    tech_by_field: dict[int, ScenarioTechnicalLineage] = {}
    pkg_by_field: dict[int, ScenarioReviewPackage] = {}
    if resolved_scenario_id is not None and all_fields:
        field_ids = [f.id for f in all_fields]
        for row in db.scalars(
            select(ScenarioBusinessMapping).where(
                ScenarioBusinessMapping.project_id == project_id,
                ScenarioBusinessMapping.scenario_id == resolved_scenario_id,
                ScenarioBusinessMapping.target_field_id.in_(field_ids),
            )
        ).all():
            biz_by_field[row.target_field_id] = row
        for row in db.scalars(
            select(ScenarioTechnicalLineage).where(
                ScenarioTechnicalLineage.project_id == project_id,
                ScenarioTechnicalLineage.scenario_id == resolved_scenario_id,
                ScenarioTechnicalLineage.target_field_id.in_(field_ids),
            )
        ).all():
            tech_by_field[row.target_field_id] = row
        for row in db.scalars(
            select(ScenarioReviewPackage).where(
                ScenarioReviewPackage.project_id == project_id,
                ScenarioReviewPackage.scenario_id == resolved_scenario_id,
                ScenarioReviewPackage.target_field_id.in_(field_ids),
            )
        ).all():
            pkg_by_field[row.target_field_id] = row

    counts = {"all": 0, "pending": 0, "gap": 0, "in_review": 0, "confirmed": 0}
    filtered_rows: list[dict] = []
    allowed_status = status if status in {"all", "pending", "gap", "in_review", "confirmed"} else "all"

    for f in all_fields:
        bm = biz_by_field.get(f.id)
        tl = tech_by_field.get(f.id)
        pkg = pkg_by_field.get(f.id)
        cal_status, gap_reason = _derive_calibration_status(bm, tl, pkg)
        counts["all"] += 1
        counts[cal_status] += 1
        if allowed_status != "all" and cal_status != allowed_status:
            continue
        tbl = table_map.get(f.target_table_id)
        filtered_rows.append({
            "id": f.id,
            "project_id": f.project_id,
            "target_table_id": f.target_table_id,
            "table_code": tbl.table_code if tbl else None,
            "table_name": (tbl.table_name if tbl else None) or f.report_name or "未分表",
            "field_code": f.field_code,
            "field_name": f.field_name,
            "data_format": f.data_format or f.field_type,
            "data_category": f.data_category,
            "regulatory_summary": f.regulatory_refined_definition or f.regulatory_original_definition or f.regulatory_description or f.field_definition,
            "calibration_status": cal_status,
            "gap_reason": gap_reason,
            "business_confirm_status": bm.business_confirm_status if bm else None,
            "tech_confirm_status": tl.tech_confirm_status if tl else None,
            "review_status": pkg.status if pkg else None,
            "business_owner": bm.business_owner if bm else None,
            "tech_owner": tl.tech_owner if tl else None,
            "has_ai_draft": bool((bm and _has_nonempty_text(bm.ai_generated_content)) or (tl and _has_nonempty_text(tl.ai_generated_content))),
        })

    total = len(filtered_rows)
    start = (page - 1) * page_size
    end = start + page_size
    page_items = filtered_rows[start:end]

    return {
        "project_id": project_id,
        "scenario_id": resolved_scenario_id,
        "total": total,
        "page": page,
        "page_size": page_size,
        "has_more": end < total,
        "counts": counts,
        "tables": [
            {"id": t.id, "table_code": t.table_code, "table_name": t.table_name}
            for t in tables
        ],
        "items": page_items,
    }


@router.get("", response_model=list[TargetFieldRead])
def list_fields(
    project_id: int,
    target_table_id: int | None = None,
    db: Session = Depends(get_db),
) -> list[TargetField]:
    statement = select(TargetField).where(TargetField.project_id == project_id)
    if target_table_id:
        statement = statement.where(TargetField.target_table_id == target_table_id)
    return list(db.scalars(statement.order_by(TargetField.id)).all())


@router.post("", response_model=TargetFieldRead)
def create_field(payload: TargetFieldCreate, db: Session = Depends(get_db)) -> TargetField:
    field = TargetField(**payload.model_dump())
    db.add(field)
    db.commit()
    db.refresh(field)
    return field


@router.get("/{field_id}", response_model=TargetFieldRead)
def get_field(field_id: int, db: Session = Depends(get_db)) -> TargetField:
    field = db.get(TargetField, field_id)
    if field is None:
        raise HTTPException(status_code=404, detail="目标字段不存在")
    return field


@router.post("/{field_id}/generate-mapping")
async def generate_mapping(
    field_id: int,
    principal: CurrentPrincipal,
    payload: GenerateMappingRequest | None = None,
    db: Session = Depends(get_db),
) -> None:
    field = db.get(TargetField, field_id)
    if field is None:
        raise HTTPException(status_code=404, detail="目标字段不存在")
    PermissionService(db, principal).require_project_permission(
        field.project_id,
        "technical.edit",
    )
    raise HTTPException(
        status_code=410,
        detail={
            "code": "legacy-mapping-generator-retired",
            "message": "旧版字段映射生成能力已下线",
            "replacement_routes": [
                "/api/source-to-mart-mappings/{mapping_id}/generate-draft",
                "/api/mart-to-ybt-mappings/{mapping_id}/generate-draft",
            ],
        },
    )


@router.get("/{field_id}/drafts/latest", response_model=FieldMappingDraftRead | None)
def get_latest_draft(field_id: int, db: Session = Depends(get_db)) -> FieldMappingDraft | None:
    statement = (
        select(FieldMappingDraft)
        .options(selectinload(FieldMappingDraft.evidences))
        .where(FieldMappingDraft.target_field_id == field_id)
        .order_by(FieldMappingDraft.id.desc())
        .limit(1)
    )
    return db.execute(statement).scalar_one_or_none()


@router.patch("/drafts/{draft_id}/review", response_model=FieldMappingDraftRead)
def review_draft(draft_id: int, payload: ReviewDraftRequest, db: Session = Depends(get_db)) -> FieldMappingDraft:
    draft = db.get(FieldMappingDraft, draft_id)
    if draft is None:
        raise HTTPException(status_code=404, detail="草稿不存在")
    if payload.review_status not in {"pending", "approved", "rejected", "revised"}:
        raise HTTPException(status_code=400, detail="review_status 取值不合法")
    draft.review_status = payload.review_status
    if payload.final_content is not None:
        draft.final_content = payload.final_content
    db.commit()
    statement = select(FieldMappingDraft).options(selectinload(FieldMappingDraft.evidences)).where(FieldMappingDraft.id == draft.id)
    return db.execute(statement).scalar_one()
