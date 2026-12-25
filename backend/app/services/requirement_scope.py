"""Project-scoped requirements, deterministic gaps, and frozen exports."""
from datetime import date
from io import BytesIO
from typing import Any
import copy
import hashlib
import json

from fastapi import HTTPException
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from app.services.office_determinism import normalize_office_bytes
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.models import (
    Requirement, TargetField, TargetTable, ProductScenario, KnowledgeDocument,
    SourceTable, MartTable, ScenarioBusinessMapping, ScenarioTechnicalLineage,
    CatalogTable, CatalogColumn, MartToYbtMapping,
    SqlStatement,
)
from app.services.requirement_workspace_projection import RequirementWorkspaceProjectionService


class ScopeInput(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    target_table_id: int
    field_ids: list[int] = Field(min_length=1, max_length=500)
    scenario_id: int
    objective: str = Field(default="", max_length=10000)
    background: str = Field(default="", max_length=20000)
    effective_date: date | None = None
    inclusion: str = Field(default="", max_length=10000)
    exclusion: str = Field(default="", max_length=10000)
    document_ids: list[int] = Field(default_factory=list, max_length=200)
    source_table_ids: list[int] = Field(default_factory=list, max_length=200)
    mart_table_ids: list[int] = Field(default_factory=list, max_length=200)
    expected_version: int | None = None
    expected_content_version: int | None = None


def validate_scope(db, project_id, payload):
    for model, ids in (
        (TargetTable, [payload.target_table_id]),
        (ProductScenario, [payload.scenario_id]),
        (TargetField, payload.field_ids),
        (KnowledgeDocument, payload.document_ids),
        (SourceTable, payload.source_table_ids),
        (MartTable, payload.mart_table_ids),
    ):
        query = select(model.id).where(model.project_id == project_id, model.id.in_(ids))
        if model is TargetField:
            query = query.where(TargetField.target_table_id == payload.target_table_id)
        if model is KnowledgeDocument:
            query = query.where(KnowledgeDocument.document_status != "archived")
        if set(db.scalars(query)) != set(ids):
            raise HTTPException(422, "所选范围包含不属于当前项目或目标表的对象")
    if not payload.name.strip():
        raise HTTPException(422, "请输入需求名称")


def requirement_dict(row):
    return {"id": row.id, "project_id": row.project_id, "version": row.version,
            "content_version": row.content_version or 0,
            **row.scope_json, "name": row.name}


def load_requirement(db, project_id, requirement_id):
    row = db.scalar(select(Requirement).where(
        Requirement.id == requirement_id, Requirement.project_id == project_id))
    if not row:
        raise HTTPException(404, "需求不存在或不可见")
    return row


#: 表级口径（调研表“表级口径”sheet）：属于引用元数据，不进需求正文审核，
#: 但导出文档第 3-8 行要用它；冻结内容里没有时按当前模板事实补齐。
_TABLE_META_KEYS = ("theme", "filing_note", "reporting_domain_code", "reporting_domain_name")


def _with_table_meta(db, content):
    """把表级口径补进 target_table——只补空缺，绝不覆盖已有值。"""

    target = content.get("target_table")
    if not isinstance(target, dict):
        return content
    table_id = target.get("id")
    if not table_id:
        return content
    table = db.get(TargetTable, table_id)
    if table is None:
        return content
    filled = False
    for key in _TABLE_META_KEYS:
        if target.get(key):
            continue
        value = getattr(table, key, None)
        if value:
            target[key] = value
            filled = True
    return content


def caliber_digest(content):
    """口径身份：剔除表级引用元数据后再算 hash。

    为什么需要第二份身份：把调研表“表级口径”（主题 / 报送数据域）补进 `target_table`
    之后，已冻结需求的 `content_hash` 全部变化，项目看板把它们显示成“有未冻结改动”——
    用户并没有改任何正文。这里给“正文口径”单独一个身份，让看板能说清“变的是引用元数据，
    还是需求本身”。

    它**不替代** `content_hash`：冻结去重、产物身份、正式交付哈希仍然用 `content_hash`。
    """

    data = copy.deepcopy(content) if isinstance(content, dict) else content
    target = data.get("target_table") if isinstance(data, dict) else None
    if isinstance(target, dict):
        for key in _TABLE_META_KEYS:
            target.pop(key, None)
    return content_digest(data)


#: 场景分组在冻结内容里的键：导出文档按场景分列时只认这一份读时补全的事实。
_SCENARIO_GROUP_KEY = "scenario_groups"

_SCENARIO_BUSINESS_FIELDS = (
    "business_definition",
    "final_content",
    "ai_generated_content",
    "source_system_screenshot_required",
    "source_system_change_required",
    "external_data_required",
    "manual_supplement_required",
    "business_owner",
    "business_confirm_status",
    "business_confirm_at",
    "remarks",
    "confidence_level",
    "open_questions",
    "created_by",
)

_SCENARIO_LINEAGE_FIELDS = (
    "business_mapping_id",
    "source_system_name",
    "source_database_name",
    "source_schema_name",
    "source_table_english_name",
    "source_table_chinese_name",
    "source_field_english_name",
    "source_field_chinese_name",
    "processing_logic",
    "processing_logic_type",
    "tech_owner",
    "tech_confirm_status",
    "tech_confirm_at",
    "remarks",
    "ai_generated_content",
    "final_content",
    "confidence_level",
    "open_questions",
    "created_by",
    "lineage_status",
)


def _scenario_payload(row, keys):
    payload = {
        "id": row.id,
        "scenario_id": row.scenario_id,
        "target_field_id": row.target_field_id,
    }
    for key in keys:
        payload[key] = getattr(row, key, None)
    return payload


def _with_scenario_groups(db, content):
    """把场景级业务口径与技术血缘补进冻结内容——只加新键，不覆盖任何已有键。

    导出文档的客户版式是"按场景重复列组"（业务口径 6 列 + 溯源 9 列），而需求正文里
    只有字段级的 business / mart_mappings。场景行存在时按 scenario 汇总成
    ``content["scenario_groups"]``，随冻结内容一起存盘；重放与产物身份因此有据可依。

    没有任何场景行时不加这个键：历史内容及其 content_hash 完全不受影响。
    顺序按 scenario.sort_order、scenario.id 固定，保证同一份数据每次得到同一份内容。
    """

    if content.get(_SCENARIO_GROUP_KEY):
        return content
    requirement = content.get("requirement") or {}
    project_id = requirement.get("project_id")
    field_ids = [
        int((record.get("field") or {})["id"])
        for record in content.get("fields") or []
        if (record.get("field") or {}).get("id") is not None
    ]
    if not project_id or not field_ids:
        return content
    business_rows = list(
        db.scalars(
            select(ScenarioBusinessMapping)
            .where(
                ScenarioBusinessMapping.project_id == project_id,
                ScenarioBusinessMapping.target_field_id.in_(field_ids),
            )
            .order_by(ScenarioBusinessMapping.id)
        )
    )
    lineage_rows = list(
        db.scalars(
            select(ScenarioTechnicalLineage)
            .where(
                ScenarioTechnicalLineage.project_id == project_id,
                ScenarioTechnicalLineage.target_field_id.in_(field_ids),
            )
            .order_by(ScenarioTechnicalLineage.id)
        )
    )
    if not business_rows and not lineage_rows:
        return content
    scenario_ids = sorted({row.scenario_id for row in business_rows + lineage_rows})
    scenarios = list(
        db.scalars(
            select(ProductScenario)
            .where(
                ProductScenario.project_id == project_id,
                ProductScenario.id.in_(scenario_ids),
            )
            .order_by(ProductScenario.sort_order, ProductScenario.id)
        )
    )
    groups = []
    for scenario in scenarios:
        groups.append(
            {
                "scenario_id": scenario.id,
                "scenario_code": scenario.scenario_code,
                "scenario_name": scenario.scenario_name,
                "sort_order": scenario.sort_order,
                "business": [
                    _scenario_payload(row, _SCENARIO_BUSINESS_FIELDS)
                    for row in business_rows
                    if row.scenario_id == scenario.id
                ],
                "technical": [
                    _scenario_payload(row, _SCENARIO_LINEAGE_FIELDS)
                    for row in lineage_rows
                    if row.scenario_id == scenario.id
                ],
            }
        )
    if not groups:
        return content
    content[_SCENARIO_GROUP_KEY] = groups
    return content


def document_content(db, row):
    if row.content_version:
        from app.services.requirement_revisions import revision_document, load_revision
        content = revision_document(load_revision(db, row.project_id, row.id, row.content_version))
    else:
        content = live_document_content(db, row)
    content = _with_live_mart_mappings(db, row.project_id, content)
    content = _with_script_structure(db, row.project_id, content)
    content = _with_script_source_names(db, row.project_id, content)
    content = _with_mapping_source_names(content)
    content = _with_readable_lineage(content)
    return _with_scenario_groups(db, _with_table_meta(db, content))


def batch_document_contents(db, project_id: int, requirements: list[Any]) -> dict[int, dict]:
    """Batch-load document_content() for many requirements in one project with O(1) SQL queries.

    Produces byte-for-byte equivalent JSON and content_digest/caliber_digest to calling
    ``document_content(db, row)`` per requirement, while eliminating N+1 queries across shared
    project tables, fields, scenarios, mappings, evidence, revisions, and questions.
    """
    if not requirements:
        return {}

    from collections import defaultdict
    from app.models import (
        MappingEvidenceReference,
        MartField,
        PendingQuestion,
        RequirementRevision,
        SourceToMartMapping,
    )
    from app.services.requirement_gaps import field_gaps
    from app.services.requirement_revisions import revision_document
    from app.services.requirement_workspace_projection import _question_summary, _row

    # 1. Preload revisions for requirements with content_version > 0
    rev_req_ids = [row.id for row in requirements if row.content_version]
    revisions_by_key: dict[tuple[int, int], Any] = {}
    if rev_req_ids:
        for rev in db.scalars(
            select(RequirementRevision).where(
                RequirementRevision.project_id == project_id,
                RequirementRevision.requirement_id.in_(rev_req_ids),
            )
        ):
            revisions_by_key[(int(rev.requirement_id), int(rev.content_version))] = rev

    # Collect IDs needed across all live requirements
    live_rows = [row for row in requirements if not row.content_version]
    live_doc_ids: set[int] = set()
    live_source_table_ids: set[int] = set()
    live_mart_table_ids_scope: set[int] = set()
    live_table_ids: set[int] = set()
    all_field_ids: set[int] = set()
    for row in live_rows:
        scope = row.scope_json or {}
        live_doc_ids.update(scope.get("document_ids") or [])
        live_source_table_ids.update(scope.get("source_table_ids") or [])
        live_mart_table_ids_scope.update(scope.get("mart_table_ids") or [])
        if scope.get("target_table_id"):
            live_table_ids.add(int(scope["target_table_id"]))
        for fid in scope.get("field_ids") or []:
            if isinstance(fid, int):
                all_field_ids.add(fid)

    # Also build base revision docs first so we know every field_id & table_id needed for enrichments
    base_contents: dict[int, dict] = {}
    all_table_ids: set[int] = set(live_table_ids)
    for row in requirements:
        if not row.content_version:
            continue
        rev = revisions_by_key.get((int(row.id), int(row.content_version)))
        if rev is None:
            raise HTTPException(404, "需求内容版本不存在或不可见")
        if content_digest(rev.content_json) != rev.content_hash:
            raise HTTPException(409, "内容版本完整性检查失败")
        doc = revision_document(rev)
        base_contents[row.id] = doc
        t_id = (doc.get("target_table") or {}).get("id")
        if t_id:
            all_table_ids.add(int(t_id))
        for rec in doc.get("fields") or []:
            fid = (rec.get("field") or {}).get("id")
            if isinstance(fid, int):
                all_field_ids.add(fid)

    # 2. Project-level TargetTables & ProductScenarios (2 queries total)
    project_tables = list(
        db.scalars(select(TargetTable).where(TargetTable.project_id == project_id).order_by(TargetTable.id))
    )
    tables_by_id = {t.id: t for t in project_tables}
    table_dicts_by_id = {t.id: _row(t) for t in project_tables}

    project_scenarios = list(
        db.scalars(
            select(ProductScenario)
            .where(ProductScenario.project_id == project_id)
            .order_by(ProductScenario.sort_order, ProductScenario.id)
        )
    )
    scenarios_by_id = {s.id: s for s in project_scenarios}
    enabled_scenarios = [s for s in project_scenarios if s.enabled]
    enabled_scenario_dicts_by_id = {s.id: _row(s) for s in enabled_scenarios}

    # 3. TargetFields for all referenced tables / fields (1 query total)
    fields_by_id: dict[int, Any] = {}
    field_dicts_by_id: dict[int, dict] = {}
    fields_by_table: dict[int, list[Any]] = defaultdict(list)
    if live_table_ids or all_field_ids:
        from sqlalchemy import or_

        conds = []
        if live_table_ids:
            conds.append(TargetField.target_table_id.in_(live_table_ids))
        if all_field_ids:
            conds.append(TargetField.id.in_(all_field_ids))
        for f in db.scalars(
            select(TargetField)
            .where(TargetField.project_id == project_id, or_(*conds))
            .order_by(TargetField.id)
        ):
            fields_by_id[f.id] = f
            field_dicts_by_id[f.id] = _row(f)
            fields_by_table[f.target_table_id].append(f)
            all_field_ids.add(f.id)

    # 4. Shared mappings across all referenced fields (3 queries total)
    business_by_field: dict[int, list[Any]] = defaultdict(list)
    business_by_field_scenario: dict[tuple[int, int], Any] = {}
    lineage_by_field: dict[int, list[Any]] = defaultdict(list)
    lineage_by_field_scenario: dict[tuple[int, int], Any] = {}
    mart_by_field: dict[int, list[Any]] = defaultdict(list)
    if all_field_ids:
        for b in db.scalars(
            select(ScenarioBusinessMapping)
            .where(
                ScenarioBusinessMapping.project_id == project_id,
                ScenarioBusinessMapping.target_field_id.in_(all_field_ids),
            )
            .order_by(ScenarioBusinessMapping.id)
        ):
            business_by_field[b.target_field_id].append(b)
            business_by_field_scenario.setdefault((b.target_field_id, b.scenario_id), b)
        for l_row in db.scalars(
            select(ScenarioTechnicalLineage)
            .where(
                ScenarioTechnicalLineage.project_id == project_id,
                ScenarioTechnicalLineage.target_field_id.in_(all_field_ids),
            )
            .order_by(ScenarioTechnicalLineage.id)
        ):
            lineage_by_field[l_row.target_field_id].append(l_row)
            lineage_by_field_scenario.setdefault((l_row.target_field_id, l_row.scenario_id), l_row)
        for m in db.scalars(
            select(MartToYbtMapping)
            .where(
                MartToYbtMapping.project_id == project_id,
                MartToYbtMapping.target_field_id.in_(all_field_ids),
            )
            .order_by(MartToYbtMapping.id)
        ):
            mart_by_field[m.target_field_id].append(m)

    # 5. Live-only shared tables (SourceToMartMapping, MartField, MartTable, Evidence, PendingQuestion, Resources)
    all_mart_field_ids = {
        m.mart_field_id
        for rows in mart_by_field.values()
        for m in rows
        if m.mart_field_id
    }
    source_by_mart_field: dict[int, list[Any]] = defaultdict(list)
    mart_fields_by_id: dict[int, Any] = {}
    mart_tables_by_id: dict[int, Any] = {}
    evidence_by_pair: dict[tuple[str, int], list[dict]] = defaultdict(list)
    questions_by_table: dict[int, list[Any]] = defaultdict(list)
    visible_docs: dict[int, Any] = {}
    visible_source_tables: dict[int, Any] = {}
    visible_mart_tables_scope: dict[int, Any] = {}

    if live_rows:
        if all_mart_field_ids:
            for s in db.scalars(
                select(SourceToMartMapping)
                .where(
                    SourceToMartMapping.project_id == project_id,
                    SourceToMartMapping.mart_field_id.in_(all_mart_field_ids),
                )
                .order_by(SourceToMartMapping.id)
            ):
                source_by_mart_field[s.mart_field_id].append(s)
            for mf in db.scalars(
                select(MartField)
                .where(MartField.project_id == project_id, MartField.id.in_(all_mart_field_ids))
                .order_by(MartField.id)
            ):
                mart_fields_by_id[mf.id] = mf

        needed_mart_table_ids = {mf.mart_table_id for mf in mart_fields_by_id.values()} | live_mart_table_ids_scope
        if needed_mart_table_ids:
            for mt in db.scalars(
                select(MartTable)
                .where(MartTable.project_id == project_id, MartTable.id.in_(needed_mart_table_ids))
                .order_by(MartTable.id)
            ):
                mart_tables_by_id[mt.id] = mt
                if mt.id in live_mart_table_ids_scope:
                    visible_mart_tables_scope[mt.id] = mt

        if live_doc_ids:
            for item in db.execute(
                select(
                    KnowledgeDocument.id,
                    KnowledgeDocument.file_name.label("name"),
                    KnowledgeDocument.file_name.label("code"),
                ).where(
                    KnowledgeDocument.project_id == project_id,
                    KnowledgeDocument.id.in_(live_doc_ids),
                    KnowledgeDocument.document_status != "archived",
                )
            ):
                visible_docs[item.id] = item
        if live_source_table_ids:
            for item in db.execute(
                select(
                    SourceTable.id,
                    SourceTable.table_name.label("name"),
                    SourceTable.table_code.label("code"),
                ).where(
                    SourceTable.project_id == project_id,
                    SourceTable.id.in_(live_source_table_ids),
                )
            ):
                visible_source_tables[item.id] = item

        # Collect all evidence pairs referenced by live rows
        all_pairs: set[tuple[str, int]] = set()
        for rows in business_by_field.values():
            for b in rows:
                all_pairs.add(("scenario_business", b.id))
        for rows in lineage_by_field.values():
            for l_row in rows:
                all_pairs.add(("scenario_technical", l_row.id))
        for rows in mart_by_field.values():
            for m in rows:
                all_pairs.add(("mart_to_ybt", m.id))
        for rows in source_by_mart_field.values():
            for s in rows:
                all_pairs.add(("source_to_mart", s.id))
        if all_pairs:
            mtypes = {pair[0] for pair in all_pairs}
            mids = {pair[1] for pair in all_pairs}
            for ev in db.scalars(
                select(MappingEvidenceReference)
                .where(
                    MappingEvidenceReference.project_id == project_id,
                    MappingEvidenceReference.mapping_type.in_(mtypes),
                    MappingEvidenceReference.mapping_id.in_(mids),
                )
                .order_by(MappingEvidenceReference.id)
            ):
                key = (ev.mapping_type, ev.mapping_id)
                if key in all_pairs:
                    evidence_by_pair[key].append(_row(ev))

        if live_table_ids:
            for q in db.scalars(
                select(PendingQuestion)
                .where(
                    PendingQuestion.project_id == project_id,
                    PendingQuestion.target_table_id.in_(live_table_ids),
                )
                .order_by(PendingQuestion.id.desc())
            ):
                if q.target_table_id is not None:
                    questions_by_table[q.target_table_id].append(q)

    # Pre-serialize reusable row dicts for live rows
    business_row_cache: dict[int, dict] = {}
    lineage_row_cache: dict[int, dict] = {}
    mart_row_cache: dict[int, dict] = {}
    source_row_cache: dict[int, dict] = {}
    mart_field_row_cache: dict[int, dict] = {mf_id: _row(mf) for mf_id, mf in mart_fields_by_id.items()}
    mart_table_row_cache: dict[int, dict] = {mt_id: _row(mt) for mt_id, mt in mart_tables_by_id.items()}

    def _cached_row(cache: dict[int, dict], obj: Any) -> dict:
        existing = cache.get(obj.id)
        if existing is None:
            existing = _row(obj)
            cache[obj.id] = existing
        return existing

    # Precompute live mart_mappings dicts for _with_live_mart_mappings
    live_mart_enrichment: dict[int, list[dict]] = {}
    for fid, mrows in mart_by_field.items():
        live_mart_enrichment[fid] = [
            {
                "id": row.id,
                "project_id": row.project_id,
                "target_field_id": row.target_field_id,
                "mart_field_id": row.mart_field_id,
                "mapping_name": row.mapping_name,
                "mapping_status": row.mapping_status,
                "mart_table_summary": row.mart_table_summary,
                "mart_field_summary": row.mart_field_summary,
                "business_rule": row.business_rule,
                "filter_condition": row.filter_condition,
                "join_condition": row.join_condition,
                "code_mapping_rule": row.code_mapping_rule,
                "null_handling_rule": row.null_handling_rule,
                "reporting_condition": row.reporting_condition,
                "validation_rule": row.validation_rule,
                "open_questions": row.open_questions,
                "final_content": row.final_content,
                "confidence_level": row.confidence_level,
            }
            for row in mrows
        ]

    # Cache immutable field records + gaps per (field_id, scenario_id) for live requirements
    live_field_record_cache: dict[tuple[int, int | None], tuple[dict, list[dict]]] = {}

    def _live_field_record(field_id: int, scenario_id: int | None) -> tuple[dict, list[dict]]:
        key = (field_id, scenario_id)
        cached = live_field_record_cache.get(key)
        if cached is not None:
            return cached
        field_obj = fields_by_id.get(field_id)
        if field_obj is None:
            raise LookupError("Target field not found")
        scenario_obj = (
            scenarios_by_id.get(scenario_id)
            if scenario_id is not None
            else (enabled_scenarios[0] if enabled_scenarios else None)
        )
        if scenario_id is not None and scenario_obj is None:
            raise LookupError("场景不属于当前项目")
        b_obj = business_by_field_scenario.get((field_id, scenario_obj.id)) if scenario_obj else None
        l_obj = lineage_by_field_scenario.get((field_id, scenario_obj.id)) if scenario_obj else None
        m_objs = mart_by_field.get(field_id, [])
        mf_ids = {m.mart_field_id for m in m_objs if m.mart_field_id}
        sources_dict: dict[str, list[dict]] = {}
        for mf_id in sorted(mf_ids):
            s_rows = source_by_mart_field.get(mf_id)
            if s_rows:
                sources_dict[str(mf_id)] = [_cached_row(source_row_cache, s) for s in s_rows]

        pairs: set[tuple[str, int]] = set()
        if b_obj is not None:
            pairs.add(("scenario_business", b_obj.id))
        if l_obj is not None:
            pairs.add(("scenario_technical", l_obj.id))
        for m in m_objs:
            pairs.add(("mart_to_ybt", m.id))
        for mf_id in mf_ids:
            for s in source_by_mart_field.get(mf_id, []):
                pairs.add(("source_to_mart", s.id))
        ev_items: list[dict] = []
        for pair in pairs:
            ev_items.extend(evidence_by_pair.get(pair, ()))
        ev_items.sort(key=lambda item: item["id"])

        record = {
            "field": field_dicts_by_id[field_id],
            "business": _cached_row(business_row_cache, b_obj) if b_obj else None,
            "lineage": _cached_row(lineage_row_cache, l_obj) if l_obj else None,
            "mart_mappings": [_cached_row(mart_row_cache, m) for m in m_objs],
            "source_mappings": sources_dict,
            "evidence": ev_items,
        }
        computed_gaps = field_gaps(record)
        live_field_record_cache[key] = (record, computed_gaps)
        return record, computed_gaps

    # Cache per-(table_id, scenario_id) projection parts
    table_projection_cache: dict[tuple[int, int | None], dict] = {}

    def _table_projection(table_id: int, scenario_id: int | None) -> dict:
        key = (table_id, scenario_id)
        cached = table_projection_cache.get(key)
        if cached is not None:
            return cached
        if table_id not in tables_by_id:
            raise LookupError("目标表不属于当前项目")
        if scenario_id is not None and scenario_id not in enabled_scenario_dicts_by_id:
            raise LookupError("场景不属于当前项目")
        selected_scenario_id = scenario_id if scenario_id is not None else (enabled_scenarios[0].id if enabled_scenarios else None)
        table_fids = [f.id for f in fields_by_table.get(table_id, [])]
        table_mf_ids = sorted(
            {
                m.mart_field_id
                for fid in table_fids
                for m in mart_by_field.get(fid, [])
                if m.mart_field_id
            }
        )
        m_fields = [mart_field_row_cache[mf_id] for mf_id in table_mf_ids if mf_id in mart_field_row_cache]
        mt_ids = sorted({mart_fields_by_id[mf_id].mart_table_id for mf_id in table_mf_ids if mf_id in mart_fields_by_id})
        m_tables = [mart_table_row_cache[mt_id] for mt_id in mt_ids if mt_id in mart_table_row_cache]
        qs = [
            _question_summary(q)
            for q in questions_by_table.get(table_id, [])
            if (
                q.scenario_id is None
                or (selected_scenario_id is not None and q.scenario_id == selected_scenario_id)
            )
        ][:20]
        cached = {
            "target_table": table_dicts_by_id.get(table_id),
            "scenario": enabled_scenario_dicts_by_id.get(selected_scenario_id) if selected_scenario_id else None,
            "mart_tables": m_tables,
            "mart_fields": m_fields,
            "question_summaries": qs,
        }
        table_projection_cache[key] = cached
        return cached

    # Assemble live contents
    for row in live_rows:
        scope = row.scope_json
        fields_out: list[dict] = []
        gaps_out: list[dict] = []
        resources_out: list[dict] = []
        for key, label, lookup in (
            ("document_ids", "知识资料", visible_docs),
            ("source_table_ids", "来源表", visible_source_tables),
            ("mart_table_ids", "集市表", visible_mart_tables_scope),
        ):
            ids = list(dict.fromkeys(scope.get(key, [])))
            for resource_id in ids:
                item = lookup.get(resource_id)
                if item is not None:
                    r_name = getattr(item, "table_name", None) if key == "mart_table_ids" else item.name
                    r_code = getattr(item, "table_code", None) if key == "mart_table_ids" else item.code
                else:
                    r_name = "已失效或不可用的选择"
                    r_code = ""
                resources_out.append({
                    "kind": label,
                    "id": resource_id,
                    "name": r_name,
                    "code": r_code,
                    "status": "selected" if item else "unavailable",
                })
                if item is None:
                    gaps_out.append({
                        "id": f"scope:{key}:{resource_id}",
                        "field_id": None,
                        "origin": "analysis",
                        "status": "open",
                        "message": f"所选{label}已失效或不可用，请重新选择并核对依据",
                    })
        proj = _table_projection(scope["target_table_id"], scope["scenario_id"])
        for field_id in dict.fromkeys(scope["field_ids"]):
            rec_template, rec_gaps = _live_field_record(field_id, scope["scenario_id"])
            fields_out.append(copy.deepcopy(rec_template))
            gaps_out.extend(copy.deepcopy(rec_gaps))
        for question in proj["question_summaries"]:
            if question.get("target_field_id") in scope["field_ids"] or (
                not question.get("target_field_id") and question.get("target_table_id") == scope["target_table_id"]
            ):
                resolved = question.get("question_status") in {"resolved", "closed", "rejected"}
                if not resolved or not (question.get("resolution_text") or "").strip():
                    gaps_out.append({
                        "id": f"manual:{question['id']}",
                        "field_id": question.get("target_field_id"),
                        "origin": "manual",
                        "status": question.get("question_status"),
                        "message": ("问题已标记处理，但缺少解决依据：" if resolved else "")
                        + (question.get("question_text") or question.get("question_title") or "人工待确认问题"),
                    })
        approved = bool(fields_out) and all(
            (f.get("business") or {}).get("business_confirm_status") in {"confirmed", "approved"}
            and (f.get("lineage") or {}).get("tech_confirm_status") in {"confirmed", "approved"}
            and bool(f.get("mart_mappings"))
            and all(m.get("mapping_status") in {"confirmed", "approved"} for m in f["mart_mappings"])
            and all(
                bool(f.get("source_mappings", {}).get(str(m.get("mart_field_id"))))
                and all(
                    s.get("mapping_status") in {"confirmed", "approved"}
                    for s in f["source_mappings"][str(m.get("mart_field_id"))]
                )
                for m in f["mart_mappings"]
            )
            for f in fields_out
        )
        base_contents[row.id] = {
            "requirement": requirement_dict(row),
            "fields": fields_out,
            "gaps": gaps_out,
            "resources": resources_out,
            "target_table": copy.deepcopy(proj["target_table"]),
            "scenario": copy.deepcopy(proj["scenario"]),
            "mart_tables": copy.deepcopy(proj["mart_tables"]),
            "mart_fields": copy.deepcopy(proj["mart_fields"]),
            "assessment": "unassessed" if not fields_out else "gaps" if gaps_out else "clear",
            "status": "deliverable" if not gaps_out and approved else "draft",
        }

    # 6. Apply enrichments in memory (0 per-row SQL for mart_mappings, table_meta, scenario_groups)
    results: dict[int, dict] = {}
    for row in requirements:
        content = base_contents[row.id]
        # _with_live_mart_mappings (in-memory)
        for rec in content.get("fields") or []:
            fid = (rec.get("field") or {}).get("id")
            if isinstance(fid, int) and fid in live_mart_enrichment:
                merged = {item.get("id"): item for item in rec.get("mart_mappings") or [] if item.get("id")}
                for item in live_mart_enrichment[fid]:
                    merged[item["id"]] = dict(item)
                rec["mart_mappings"] = list(merged.values())
        # Script enrichments (only touch DB if script_basis is present)
        if content.get("script_basis"):
            content = _with_script_structure(db, project_id, content)
            content = _with_script_source_names(db, project_id, content)
        content = _with_mapping_source_names(content)
        content = _with_readable_lineage(content)
        # _with_table_meta (in-memory)
        target = content.get("target_table")
        if isinstance(target, dict) and target.get("id"):
            table_obj = tables_by_id.get(target["id"])
            if table_obj is not None:
                for key in _TABLE_META_KEYS:
                    if target.get(key):
                        continue
                    val = getattr(table_obj, key, None)
                    if val:
                        target[key] = val
        # _with_scenario_groups (in-memory)
        if not content.get(_SCENARIO_GROUP_KEY):
            req_meta = content.get("requirement") or {}
            if req_meta.get("project_id"):
                rec_fids = [
                    int((rec.get("field") or {})["id"])
                    for rec in content.get("fields") or []
                    if (rec.get("field") or {}).get("id") is not None
                ]
                if rec_fids:
                    fid_set = set(rec_fids)
                    b_rows = sorted(
                        (b for fid in fid_set for b in business_by_field.get(fid, [])),
                        key=lambda r: r.id,
                    )
                    l_rows = sorted(
                        (l_row for fid in fid_set for l_row in lineage_by_field.get(fid, [])),
                        key=lambda r: r.id,
                    )
                    if b_rows or l_rows:
                        sc_ids = {r.scenario_id for r in b_rows} | {r.scenario_id for r in l_rows}
                        groups = []
                        for sc in project_scenarios:
                            if sc.id not in sc_ids:
                                continue
                            groups.append({
                                "scenario_id": sc.id,
                                "scenario_code": sc.scenario_code,
                                "scenario_name": sc.scenario_name,
                                "sort_order": sc.sort_order,
                                "business": [
                                    _scenario_payload(r, _SCENARIO_BUSINESS_FIELDS)
                                    for r in b_rows
                                    if r.scenario_id == sc.id
                                ],
                                "technical": [
                                    _scenario_payload(r, _SCENARIO_LINEAGE_FIELDS)
                                    for r in l_rows
                                    if r.scenario_id == sc.id
                                ],
                            })
                        if groups:
                            content[_SCENARIO_GROUP_KEY] = groups
        results[row.id] = content
    return results


def _with_readable_lineage(content):
    """把正文里残留的脚本别名/SQL 片段清成中文表述（展示层，不改冻结事实）。"""
    import re

    def readable(text: str) -> str:
        text = re.sub(r"P\d+\.", "", text or "")
        text = re.sub(r"AS\s+(F\d{6})", r"写入\1", text, flags=re.I)
        text = re.sub(r"COALESCE\(([^,()]+),\s*''\)", r"\1（空值转为空字符串）", text, flags=re.I)
        text = re.sub(r"COALESCE\(([^,()]+),\s*\"\"\)", r"\1（空值转为空字符串）", text, flags=re.I)
        return text
    for record in content.get("fields") or []:
        lineage = record.get("lineage") or {}
        for key in ("processing_logic", "final_content"):
            if (lineage.get(key) or "").strip():
                lineage[key] = readable(lineage[key])
        for section in ("business", "lineage"):
            block = record.get(section) or {}
            for key in ("business_definition", "processing_logic", "final_content"):
                if (block.get(key) or "").strip():
                    block[key] = readable(block[key])
    return content


def _with_mapping_source_names(content):
    """模板+映射建需（无脚本）时，用集市映射摘要补来源表/字段中文名与处理逻辑。"""
    import re
    def split_label(label: str) -> tuple[str, str]:
        matched = re.match(r"^(.*?)[（(]([^（）()]*)[）)]\s*$", str(label or "").strip())
        return (matched.group(1).strip(), matched.group(2).strip()) if matched else (str(label or "").strip(), "")
    for record in content.get("fields") or []:
        mappings = record.get("mart_mappings") or []
        if not mappings:
            continue
        first = mappings[0]
        table_cn, table_code = split_label(first.get("mart_table_summary"))
        field_cn, field_code = split_label(first.get("mart_field_summary"))
        has_cjk = lambda text: any("\u4e00" <= ch <= "\u9fff" for ch in text or "")
        if not has_cjk(table_cn) and not table_code:
            table_code, table_cn = table_cn, ""
        if not has_cjk(field_cn) and not field_code:
            field_code, field_cn = field_cn, ""
        if not any((table_code, table_cn, field_code, field_cn)):
            continue
        lineage = record.setdefault("lineage", {}) or {}
        record["lineage"] = lineage
        if not (lineage.get("source_table_english_name") or "").strip() and table_code:
            lineage["source_table_english_name"] = table_code
        if not (lineage.get("source_table_chinese_name") or "").strip() and table_cn:
            lineage["source_table_chinese_name"] = table_cn
        if not (lineage.get("source_field_english_name") or "").strip() and field_code:
            lineage["source_field_english_name"] = field_code
        if not (lineage.get("source_field_chinese_name") or "").strip() and field_cn:
            lineage["source_field_chinese_name"] = field_cn
        if not (lineage.get("source_system_name") or "").strip():
            lineage["source_system_name"] = "监管集市"
        if not (lineage.get("processing_logic") or "").strip():
            lineage["processing_logic"] = (first.get("final_content") or first.get("business_rule")
                                           or lineage.get("final_content") or "")
    return content


def _with_live_mart_mappings(db, project_id, content):
    """把当前已登记/已确认的集市→一表通映射补进读取视图，不覆盖冻结内容里已有的。

    需求冻结后用户在映射页新确认的映射，过去不会进入需求工作台和导出统计，导致
    "确认了映射，导出仍显示 15 个字段无集市映射"。这里按 target_field_id 读取当前
    映射事实；冻结内容已有的映射保持不变。
    """
    records = content.get("fields") or []
    field_ids = [record.get("field", {}).get("id") for record in records]
    field_ids = [field_id for field_id in field_ids if isinstance(field_id, int)]
    if not field_ids:
        return content
    rows = list(db.scalars(select(MartToYbtMapping).where(
        MartToYbtMapping.project_id == project_id,
        MartToYbtMapping.target_field_id.in_(field_ids),
    ).order_by(MartToYbtMapping.id)))
    by_field: dict[int, list[dict]] = {}
    for row in rows:
        by_field.setdefault(row.target_field_id, []).append({
            "id": row.id, "project_id": row.project_id, "target_field_id": row.target_field_id,
            "mart_field_id": row.mart_field_id, "mapping_name": row.mapping_name,
            "mapping_status": row.mapping_status,
            "mart_table_summary": row.mart_table_summary, "mart_field_summary": row.mart_field_summary,
            "business_rule": row.business_rule, "filter_condition": row.filter_condition,
            "join_condition": row.join_condition, "code_mapping_rule": row.code_mapping_rule,
            "null_handling_rule": row.null_handling_rule, "reporting_condition": row.reporting_condition,
            "validation_rule": row.validation_rule, "open_questions": row.open_questions,
            "final_content": row.final_content, "confidence_level": row.confidence_level,
        })
    for record in records:
        field_id = record.get("field", {}).get("id")
        if field_id not in by_field:
            continue
        merged = {item.get("id"): item for item in record.get("mart_mappings") or [] if item.get("id")}
        for item in by_field[field_id]:
            # 同一 mapping id 以数据库当前值为准：映射页补中文名/改口径后，
            # 需求工作台和导出应立即生效，而不是一直用冻结时的旧摘要。
            merged[item["id"]] = item
        record["mart_mappings"] = list(merged.values())
    return content


def _with_script_structure(db, project_id, content):
    """为脚本依据补上语句结构（别名/投影/关联/过滤）与表/字段中文名。

    旧需求冻结时没有 structure；这里按 statement_id 读取 sql_statements 懒解析，
    保证已有需求不重新生成也能导出可读的处理逻辑。
    """
    basis = content.get("script_basis") or {}
    if not basis or basis.get("structure"):
        return content
    import re
    statement_ids = [int(item["id"]) for item in basis.get("statements") or [] if item.get("id")]
    if not statement_ids:
        return content
    from app.services.requirement_logic_text import parse_script_structure
    rows = list(db.scalars(select(SqlStatement).where(
        SqlStatement.project_id == project_id, SqlStatement.id.in_(statement_ids))))
    structure = {str(row.id): parse_script_structure(row.normalized_sql, row.dialect) for row in rows}
    basis["structure"] = structure
    table_names: set[str] = set()
    for item in structure.values():
        for alias in (item.get("aliases") or {}).values():
            if alias.get("table"):
                table_names.add(str(alias["table"]).split(".")[-1].upper())
        for projection in item.get("projections") or []:
            if projection.get("expression"):
                for alias in re.findall(r"\b[A-Za-z]\w*\.", projection["expression"]):
                    table_names.add(alias.rstrip(".").upper())
    for rule in basis.get("rules") or []:
        table = str((rule.get("source") or {}).get("table_name") or "")
        if table:
            table_names.add(table.split(".")[-1].upper())
    names: dict[str, dict] = {}
    if table_names:
        catalog_rows = list(db.scalars(select(CatalogTable).where(
            CatalogTable.project_id == project_id,
            func.upper(CatalogTable.table_name).in_(table_names))))
        for table in catalog_rows:
            columns = list(db.scalars(select(CatalogColumn).where(
                CatalogColumn.project_id == project_id,
                CatalogColumn.catalog_table_id == table.id)))
            names[table.table_name.upper()] = {
                "cn": table.table_comment or "",
                "columns": {column.column_name.upper(): column.column_comment or ""
                            for column in columns},
            }
    basis["names"] = names
    return content


def _with_script_source_names(db, project_id, content):
    """按固定脚本事实补全来源表/字段的中英文名，不覆盖人工已填内容。

    需求正文只存"加工逻辑"，来源表/字段名过去一直没写进冻结内容，导出文档只能显示
    "来源系统：待核验"或英文表名。这里在读取时按 field_bindings + 已确认规则回填：
    - 英文名来自规则 source.table_name / source.column_name；
    - 中文名来自目录资产 catalog_tables.table_comment / catalog_columns.column_comment；
    - processing_logic 为空时用技术正文兜底，避免文档写"详见脚本事实"。
    只补空值、按规则编号排序取第一条，保证同一冻结内容每次得到同一结果。
    """
    basis = content.get("script_basis") or {}
    rules = basis.get("rules") or []
    bindings = (basis.get("confirmation") or {}).get("field_bindings") or {}
    if not rules or not bindings:
        return content
    columns_by_field: dict[int, set[str]] = {}
    for column, field_id in bindings.items():
        columns_by_field.setdefault(int(field_id), set()).add(str(column))
    for record in content.get("fields") or []:
        field = record.get("field") or {}
        field_id = field.get("id")
        if field_id not in columns_by_field:
            continue
        candidates = [rule for rule in rules
                      if str((rule.get("target") or {}).get("column_name") or "") in columns_by_field[field_id]
                      and (rule.get("source") or {}).get("column_name")]
        if not candidates:
            continue
        # 优先选已解析到目录资产的来源（才有中文名），再按规则编号稳定排序。
        rule = sorted(candidates, key=lambda item: (
            0 if (item.get("source") or {}).get("catalog_table_id") else 1,
            str(item.get("rule_id")),
        ))[0]
        source = rule.get("source") or {}
        table_name = str(source.get("table_name") or "")
        column_name = str(source.get("column_name") or "")
        if not table_name or not column_name:
            continue
        table = db.scalar(select(CatalogTable).where(
            CatalogTable.project_id == project_id,
            CatalogTable.enabled.is_(True),
            func.upper(CatalogTable.table_name) == table_name.upper(),
        ).order_by(CatalogTable.id))
        column = None
        if table is not None:
            column = db.scalar(select(CatalogColumn).where(
                CatalogColumn.project_id == project_id,
                CatalogColumn.catalog_table_id == table.id,
                CatalogColumn.enabled.is_(True),
                func.upper(CatalogColumn.column_name) == column_name.upper(),
            ).order_by(CatalogColumn.id))
        lineage = record.setdefault("lineage", {}) or {}
        record["lineage"] = lineage
        if not (lineage.get("source_table_english_name") or "").strip():
            lineage["source_table_english_name"] = table_name
        if not (lineage.get("source_table_chinese_name") or "").strip() and table is not None:
            lineage["source_table_chinese_name"] = table.table_comment
        if not (lineage.get("source_field_english_name") or "").strip():
            lineage["source_field_english_name"] = column_name
        if not (lineage.get("source_field_chinese_name") or "").strip() and column is not None:
            lineage["source_field_chinese_name"] = column.column_comment
        if not (lineage.get("processing_logic") or "").strip() and (lineage.get("final_content") or "").strip():
            lineage["processing_logic"] = lineage["final_content"]
    return content


def live_document_content(db, row):
    scope = row.scope_json
    service = RequirementWorkspaceProjectionService(db)
    fields, gaps = [], []
    resources = []
    for key, model, label, name, code in (
        ("document_ids", KnowledgeDocument, "知识资料", KnowledgeDocument.file_name, KnowledgeDocument.file_name),
        ("source_table_ids", SourceTable, "来源表", SourceTable.table_name, SourceTable.table_code),
        ("mart_table_ids", MartTable, "集市表", MartTable.table_name, MartTable.table_code),
    ):
        ids = list(dict.fromkeys(scope.get(key, [])))
        query = select(model.id, name.label("name"), code.label("code")).where(
            model.project_id == row.project_id, model.id.in_(ids))
        if model is KnowledgeDocument:
            query = query.where(KnowledgeDocument.document_status != "archived")
        visible = {item.id: item for item in db.execute(query)}
        for resource_id in ids:
            item = visible.get(resource_id)
            resources.append({"kind": label, "id": resource_id,
                "name": item.name if item else "已失效或不可用的选择",
                "code": item.code if item else "", "status": "selected" if item else "unavailable"})
            if item is None:
                gaps.append({"id": f"scope:{key}:{resource_id}", "field_id": None, "origin": "analysis",
                    "status": "open", "message": f"所选{label}已失效或不可用，请重新选择并核对依据"})
    projection = service.projection(row.project_id, scope["target_table_id"], scope["scenario_id"])
    for field_id in dict.fromkeys(scope["field_ids"]):
        record = service.field_detail(row.project_id, field_id, scope["scenario_id"])
        evidence = service.field_evidence(row.project_id, field_id, scope["scenario_id"])
        from app.services.requirement_gaps import field_gaps
        gaps.extend(field_gaps({**record, "evidence": evidence}))
        fields.append({**record, "evidence": evidence})
    for question in projection.get("question_summaries", []):
        if question.get("target_field_id") in scope["field_ids"] or (
            not question.get("target_field_id") and question.get("target_table_id") == scope["target_table_id"]
        ):
            resolved = question.get("question_status") in {"resolved", "closed", "rejected"}
            if not resolved or not (question.get("resolution_text") or "").strip():
                gaps.append({"id": f"manual:{question['id']}", "field_id": question.get("target_field_id"),
                             "origin": "manual", "status": question.get("question_status"),
                             "message": ("问题已标记处理，但缺少解决依据：" if resolved else "") + (question.get("question_text") or question.get("question_title") or "人工待确认问题")})
    approved = bool(fields) and all(
        (f.get("business") or {}).get("business_confirm_status") in {"confirmed", "approved"}
        and (f.get("lineage") or {}).get("tech_confirm_status") in {"confirmed", "approved"}
        and bool(f.get("mart_mappings"))
        and all(m.get("mapping_status") in {"confirmed", "approved"} for m in f["mart_mappings"])
        and all(
            bool(f.get("source_mappings", {}).get(str(m.get("mart_field_id"))))
            and all(s.get("mapping_status") in {"confirmed", "approved"}
                    for s in f["source_mappings"][str(m.get("mart_field_id"))])
            for m in f["mart_mappings"]
        )
        for f in fields
    )
    return {"requirement": requirement_dict(row), "fields": fields, "gaps": gaps, "resources": resources,
            "target_table": next((t for t in projection.get("tables", []) if t["id"] == scope["target_table_id"]), None),
            "scenario": next((s for s in projection.get("scenarios", []) if s["id"] == scope["scenario_id"]), None),
            "mart_tables": projection.get("mart_tables", []), "mart_fields": projection.get("mart_fields", []),
            "assessment": "unassessed" if not fields else "gaps" if gaps else "clear",
            "status": "deliverable" if not gaps and approved else "draft"}


def content_digest(content):
    return hashlib.sha256(json.dumps(content, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def export_document(content):
    workbook = Workbook()
    overview = workbook.active
    overview.title = "需求范围"
    req = content["requirement"]
    formal = content.get("formal_delivery")
    overview.append(["需求名称", req["name"]])
    overview.append(["交付状态", "正式交付（已审核）" if formal else "草稿（待审核交付）"])
    overview.append(["内容版本", formal.get("content_version") if formal else req.get("content_version") or "尚未建立独立内容"])
    if formal:
        overview.append(["正式交付版本", formal["version_no"]])
        overview.append(["审核通过时间", formal["approved_at"]])
    for key, label in (("version", "需求版本"), ("objective", "业务目标"), ("background", "业务背景"),
                       ("effective_date", "口径生效日期"), ("inclusion", "纳入范围"), ("exclusion", "排除条件")):
        overview.append([label, req.get(key) or "待确认"])
    overview.append(["固定内容标识", content_digest(content)])
    resource_sheet = workbook.create_sheet("资料与数据范围")
    resource_sheet.append(["类别", "资料或业务表名", "技术名称", "选择状态"])
    for resource in content.get("resources", []):
        resource_sheet.append([resource["kind"], resource["name"], resource["code"],
                               "已选（不代表已核验）" if resource["status"] == "selected" else "不可用，待重新选择"])
    if not content.get("resources"):
        resource_sheet.append(["待确认", "未指定资料范围，不代表允许使用全部资料", "", "待指定"])
    if formal:
        review_sheet = workbook.create_sheet("审核与交付")
        review_sheet.append(["审核步骤", "决定", "审核人", "时间", "意见"])
        for record in formal.get("review_record", []):
            review_sheet.append([
                record.get("step"),
                record.get("decision"),
                record.get("reviewer"),
                record.get("decided_at"),
                record.get("comment") or "未填写意见",
            ])
    sheet = workbook.create_sheet("字段口径")
    sheet.append(["字段", "名称", "业务定义", "业务口径", "来源系统", "来源表中文名", "来源表英文名",
                  "来源字段中文名", "来源字段英文名", "加工规则", "技术口径", "证据"])
    for record in content["fields"]:
        f, b, t = record["field"], record.get("business") or {}, record.get("lineage") or {}
        sheet.append([f["field_code"], f["field_name"], b.get("business_definition"),
                      b.get("final_content") or b.get("ai_generated_content") or "待确认",
                      t.get("source_system_name"), t.get("source_table_chinese_name"), t.get("source_table_english_name"),
                      t.get("source_field_chinese_name"), t.get("source_field_english_name"),
                      t.get("processing_logic"), t.get("final_content") or t.get("ai_generated_content") or "待确认",
                      "\n".join(str(e.get("source_name") or e.get("quoted_content") or "已绑定依据") for e in record["evidence"])])
    rules = workbook.create_sheet("双层映射规则")
    rules.append(["目标字段", "加工层级", "映射名称", "来源表", "来源字段", "业务规则",
                  "关联条件", "过滤条件", "码值映射", "空值处理", "优先级", "合并规则",
                  "异常处理", "质量与校验", "报送条件", "待确认事项"])
    evidence_sheet = workbook.create_sheet("证据出处")
    evidence_sheet.append(["目标字段", "出处", "位置", "原文", "证据说明"])
    for record in content["fields"]:
        code = record["field"]["field_code"]
        mappings = [("集市 → 监管", m) for m in record.get("mart_mappings", [])]
        seen = set()
        for rows in record.get("source_mappings", {}).values():
            for mapping in rows:
                if mapping["id"] not in seen:
                    seen.add(mapping["id"])
                    mappings.append(("来源 → 集市", mapping))
        for layer, mapping in mappings:
            rules.append([code, layer, mapping.get("mapping_name"),
                mapping.get("source_tables_summary") or mapping.get("mart_table_summary"),
                mapping.get("source_fields_summary") or mapping.get("mart_field_summary"),
                mapping.get("business_rule"), mapping.get("join_condition"), mapping.get("filter_condition"),
                mapping.get("code_mapping_rule"), mapping.get("null_handling_rule"),
                mapping.get("priority_rule"), mapping.get("merge_rule"), mapping.get("exception_rule"),
                mapping.get("quality_check_rule") or mapping.get("validation_rule"),
                mapping.get("reporting_condition"), mapping.get("open_questions")])
        for evidence in record.get("evidence", []):
            evidence_sheet.append([code, evidence.get("source_name"), evidence.get("location_text"),
                                   evidence.get("quoted_content"), evidence.get("evidence_summary")])
    basis = content.get("script_basis")
    if basis:
        path_sheet = workbook.create_sheet("已确认字段路径")
        path_sheet.append(["目标字段", "确认状态", "规则编号", "确认人", "确认时间", "核验依据"])
        from app.services.requirement_paths import path_issues
        blocked = {i["field_id"] for i in path_issues(content)}
        for record in content["fields"]:
            path = record.get("confirmed_path") or {}
            path_sheet.append([record["field"]["field_code"], "待核验" if record["field"]["id"] in blocked else "已确认",
                "、".join(path.get("rule_ids", [])), path.get("confirmed_by"), path.get("confirmed_at"), path.get("rationale")])
        script_sheet = workbook.create_sheet("固定脚本事实")
        script_sheet.append(["规则编号", "脚本版本", "语句编号", "起始行", "结束行", "来源", "目标",
            "加工表达式", "关联条件", "过滤条件", "聚合", "码值转换"])
        for rule in basis.get("rules", []):
            labels = [".".join(str(rule[side].get(key) or "") for key in
                ("database_name", "schema_name", "table_name", "column_name")) for side in ("source", "target")]
            script_sheet.append([rule["rule_id"], rule["script_version_id"], rule["statement_id"],
                rule["source_line_start"], rule["source_line_end"], *labels, rule["transformation_expression"],
                rule["join_condition"], rule["filter_condition"], rule["aggregation_rule"], rule["code_mapping_rule"]])
        policy_sheet = workbook.create_sheet("固定制度依据")
        policy_sheet.append(["条款编号", "资料版本", "监管版本", "条款", "来源类别", "对照状态"])
        for unit in basis.get("policy_snapshot", {}).get("evidence", []):
            policy_sheet.append([unit["unit_id"], unit["document_version_id"], unit.get("regulatory_version"),
                unit["content"], unit.get("source_category"), "核验结果见制度逐条对照，不代表已经正式审核"])
        if policy_sheet.max_row == 1:
            policy_sheet.append([None, None, None, "缺少依据", None, "脚本现状不是制度要求"])
        comparisons = workbook.create_sheet("制度逐条对照")
        comparisons.append(["条款编号", "资料版本", "关联规则", "人工判断", "核验理由", "差异", "确认人", "确认时间"])
        decisions = content.get("policy_comparisons", {}).get("decisions", {})
        labels = {"matched": "匹配", "conflict": "存在冲突", "missing_implementation": "缺少实现",
                  "pending": "待确认", "not_compared": "未对照"}
        for unit in basis.get("policy_snapshot", {}).get("evidence", []):
            row = decisions.get(str(unit["unit_id"])) or {}
            comparisons.append([unit["unit_id"], unit["document_version_id"], "、".join(row.get("rule_ids", [])),
                labels.get(row.get("status"), "未确认"), row.get("rationale"), row.get("difference"),
                row.get("confirmed_by"), row.get("confirmed_at")])
        manifest = workbook.create_sheet("脚本版本清单")
        manifest.append(["脚本", "版本编号", "版本号", "文件哈希", "解析状态"])
        for version in basis["versions"]:
            manifest.append([version["path"], version["id"], version["version_no"], version["file_hash"], version["parse_status"]])
    gap_sheet = workbook.create_sheet("待确认事项")
    gap_sheet.append(["字段", "发现来源", "事项", "状态"])
    field_labels = {record["field"].get("id"): f'{record["field"]["field_name"]} ({record["field"]["field_code"]})'
                    for record in content["fields"] if record["field"].get("id") is not None}
    for gap in content["gaps"]:
        gap_sheet.append([field_labels.get(gap["field_id"], "需求范围"), "分析" if gap["origin"] == "analysis" else "人工", gap["message"], "待确认"])
    for ws in workbook:
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        for col in ws.columns:
            ws.column_dimensions[col[0].column_letter].width = 34
        for cell in ws[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="245B51")
        for row in ws:
            for cell in row:
                if isinstance(cell.value, str) and cell.value.startswith(("=", "+", "-", "@")):
                    cell.value = "'" + cell.value
                cell.alignment = Alignment(wrap_text=True, vertical="top")
    stream = BytesIO()
    workbook.save(stream)
    # openpyxl 会把当前时间写进 docProps/core.xml，导致同内容跨秒导出字节不同。
    return normalize_office_bytes(stream.getvalue())
