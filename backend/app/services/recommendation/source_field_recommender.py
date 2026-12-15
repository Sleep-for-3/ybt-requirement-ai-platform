from difflib import SequenceMatcher
import re

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    AIUserFeedback,
    BusinessSystem,
    CandidateSourceRecommendation,
    ColumnProfileSnapshot,
    ColumnProfileTask,
    DataSource,
    MappingEvidenceReference,
    MartToYbtMapping,
    ProductScenario,
    RegulatoryKnowledgeItem,
    ScenarioBusinessMapping,
    ScenarioTechnicalLineage,
    SourceField,
    SourceTable,
    SqlFile,
    SqlParseResult,
    TargetField,
)
from app.schemas import CatalogSearchRequest
from app.services.governance.scenario_review import ensure_scenario_mapping_editable
from app.services.metadata.catalog_service import search_catalog
from app.services.retrieval import HybridRetriever
from app.services.sql_parser import projected_source_columns


def recommend_source_fields(db: Session, target_field_id: int, scenario_id: int, top_k: int = 20) -> list[CandidateSourceRecommendation]:
    target = db.get(TargetField, target_field_id)
    scenario = db.get(ProductScenario, scenario_id)
    if target is None:
        raise ValueError("Target field not found")
    if scenario is None:
        raise ValueError("Scenario not found")
    if target.project_id != scenario.project_id:
        raise ValueError("Scenario belongs to another project")

    candidates = db.execute(
        select(SourceField, SourceTable, BusinessSystem, DataSource)
        .join(SourceTable, SourceTable.id == SourceField.source_table_id)
        .join(BusinessSystem, BusinessSystem.id == SourceTable.business_system_id)
        .outerjoin(DataSource, DataSource.id == SourceTable.datasource_id)
        .where(SourceField.project_id == target.project_id, BusinessSystem.enabled.is_(True))
    ).all()
    knowledge = list(db.scalars(select(RegulatoryKnowledgeItem).where(
        RegulatoryKnowledgeItem.project_id == target.project_id,
        (RegulatoryKnowledgeItem.target_field_code == target.field_code) |
        (RegulatoryKnowledgeItem.target_field_name == target.field_name),
    )).all())
    history = list(db.scalars(select(ScenarioTechnicalLineage).where(
        ScenarioTechnicalLineage.project_id == target.project_id,
        ScenarioTechnicalLineage.target_field_id == target.id,
    )).all())
    catalog_items = search_catalog(db, target.project_id, CatalogSearchRequest(
        query=" ".join(filter(None, [target.field_code, target.field_name, target.field_definition, target.regulatory_description])),
        target_field_id=target.id, scenario_id=scenario.id, top_k=min(max(top_k * 5, 50), 100),
    ))
    table_names = {table.physical_table_name or table.table_code for _, table, _, _ in candidates}
    table_names.update(item["table_name"] for item in catalog_items)
    sql_context = _sql_context(db, target.project_id, table_names)
    rag_log,rag_items=HybridRetriever(db).search(target.project_id," ".join(filter(None,[target.field_code,target.field_name,target.field_definition,scenario.scenario_name])),target.id,scenario.id,None,30)
    evidence_rows = db.scalars(select(MappingEvidenceReference).where(
        MappingEvidenceReference.project_id == target.project_id,
        MappingEvidenceReference.evidence_type.in_(["source_field", "catalog_column"]),
    )).all()
    relevant_mapping_ids = {
        "scenario_business": set(db.scalars(select(ScenarioBusinessMapping.id).where(
            ScenarioBusinessMapping.target_field_id == target.id,
            ScenarioBusinessMapping.scenario_id == scenario.id,
        )).all()),
        "scenario_technical": set(db.scalars(select(ScenarioTechnicalLineage.id).where(
            ScenarioTechnicalLineage.target_field_id == target.id,
            ScenarioTechnicalLineage.scenario_id == scenario.id,
        )).all()),
        "mart_to_ybt": set(db.scalars(select(MartToYbtMapping.id).where(
            MartToYbtMapping.target_field_id == target.id,
        )).all()),
    }
    bound_source_ids = {
        item.evidence_id for item in evidence_rows
        if item.evidence_type == "source_field" and item.evidence_id is not None and item.mapping_id in relevant_mapping_ids.get(item.mapping_type, set())
    }
    bound_catalog_ids = {
        item.evidence_id for item in evidence_rows
        if item.evidence_type == "catalog_column" and item.evidence_id is not None and item.mapping_id in relevant_mapping_ids.get(item.mapping_type, set())
    }

    scored = []
    for source, table, system, datasource in candidates:
        score, reasons, evidence = _score_candidate(
            target, scenario, source, table, system, knowledge, history, sql_context, source.id in bound_source_ids
        )
        if score <= 0:
            continue
        scored.append((score, source, table, system, datasource, reasons, evidence))
    scored.sort(key=lambda item: (item[0], -item[1].id), reverse=True)

    previous = db.scalars(select(CandidateSourceRecommendation).where(
        CandidateSourceRecommendation.target_field_id == target.id,
        CandidateSourceRecommendation.scenario_id == scenario.id,
        CandidateSourceRecommendation.selected_flag.is_(False),
    )).all()
    for item in previous:
        db.delete(item)
    db.flush()

    recommendations = []
    for score, source, table, system, datasource, reasons, evidence in scored[: max(top_k // 2, 1)]:
        matching = _source_matches(
            rag_items, table.physical_table_name or table.table_code, source.physical_column_name or source.field_code,
            table.schema_name,
        )
        citation_ids, citations = _citation_summary(rag_items, matching)
        recommendation = CandidateSourceRecommendation(
            project_id=target.project_id, target_field_id=target.id, scenario_id=scenario.id,
            recommended_source_system=system.system_name,
            recommended_database_name=datasource.database_name if datasource else None,
            recommended_schema_name=table.schema_name,
            recommended_table_name=table.physical_table_name or table.table_code,
            recommended_table_comment=table.table_comment or table.table_name,
            recommended_field_name=source.physical_column_name or source.field_code,
            recommended_field_comment=source.field_comment or source.field_name,
            recommended_processing_logic="源字段直接取值" if "字段代码精确匹配" in reasons else "根据历史口径和字段语义取值，具体处理逻辑待确认",
            recommend_reason="；".join(reasons), evidence_summary="；".join(evidence),
            confidence_level="high" if score >= 0.75 else "medium" if score >= 0.45 else "low",
            score=round(min(score, 1.0), 4), selected_flag=False,
            retrieval_log_id=rag_log.id,knowledge_unit_ids_json=citation_ids,citation_summary_json=citations,recommendation_basis="historical_explicit" if "历史" in "".join(reasons) else "semantic_candidate",
        )
        db.add(recommendation)
        recommendations.append(recommendation)
    for item in catalog_items:
        score,reasons,evidence=_score_catalog_candidate(item,scenario,knowledge,history,sql_context,item["catalog_column_id"] in bound_catalog_ids)
        matching_rag = _source_matches(rag_items, item["table_name"], item["column_name"], item["schema_name"])
        if matching_rag:score=min(1,score+.12);reasons.append("混合知识检索命中");evidence.append(f"{len(matching_rag)} 条知识单元引用该表字段")
        profile=db.scalar(select(ColumnProfileSnapshot).where(ColumnProfileSnapshot.catalog_column_id==item["catalog_column_id"]).order_by(ColumnProfileSnapshot.id.desc()))
        if profile and profile.total_count is not None:score=min(1,score+.05);reasons.append("数据探查支持");evidence.append(f"探查 total={profile.total_count}, null_rate={profile.null_rate}, distinct={profile.distinct_count}")
        positive=db.scalar(select(AIUserFeedback.id).where(AIUserFeedback.project_id==target.project_id,AIUserFeedback.feedback_type=="source_recommendation",AIUserFeedback.rating=="correct",AIUserFeedback.correct_table_name==item["table_name"],AIUserFeedback.correct_field_name==item["column_name"]))
        if positive:score=min(1,score+.08);reasons.append("历史正向反馈")
        item["score"]=score;item["match_reasons"]=reasons;item["catalog_evidence"]=evidence;item["matching_rag"]=matching_rag
    catalog_items.sort(key=lambda item:(item["score"],-item["catalog_column_id"]),reverse=True)
    existing_catalog_ids = {item.catalog_column_id for item in recommendations if item.catalog_column_id}
    for item in catalog_items:
        if item["catalog_column_id"] in existing_catalog_ids or len(recommendations) >= top_k:
            continue
        datasource = db.get(DataSource, item["datasource_id"])
        citation_ids, citations = _citation_summary(rag_items, item["matching_rag"])
        recommendation = CandidateSourceRecommendation(
            project_id=target.project_id, target_field_id=target.id, scenario_id=scenario.id,
            catalog_column_id=item["catalog_column_id"], datasource_id=item["datasource_id"],
            recommended_source_system=datasource.display_name or datasource.name,
            recommended_database_name=datasource.database_name,
            recommended_schema_name=item["schema_name"], recommended_table_name=item["table_name"],
            recommended_table_comment=item["table_comment"], recommended_field_name=item["column_name"],
            recommended_field_comment=item["column_comment"], data_type=item["data_type"], nullable=item["nullable"],
            profile_status="not_profiled", recommended_processing_logic="目录候选字段直接取值，处理逻辑待探查后确认",
            recommend_reason="；".join(item["match_reasons"] + ["真实数据目录候选"]),
            evidence_summary="；".join([f"来自命名数据源 {datasource.name} 的目录字段 {item['schema_name']}.{item['table_name']}.{item['column_name']}"]+item["catalog_evidence"]),
            confidence_level="high" if item["score"] >= .75 else "medium" if item["score"] >= .45 else "low",
            score=item["score"], selected_flag=False,
            retrieval_log_id=rag_log.id,knowledge_unit_ids_json=citation_ids,citation_summary_json=citations,recommendation_basis="profile_supported" if "数据探查支持" in item["match_reasons"] else "regulatory_advice" if "监管答疑匹配" in item["match_reasons"] else "semantic_candidate",
        )
        db.add(recommendation); recommendations.append(recommendation)
    recommendations.sort(key=lambda item: item.score or 0, reverse=True)
    db.commit()
    for recommendation in recommendations:
        db.refresh(recommendation)
    return recommendations


def _editable_lineage(db: Session, recommendation: CandidateSourceRecommendation) -> ScenarioTechnicalLineage:
    lineage = db.scalar(select(ScenarioTechnicalLineage).where(
        ScenarioTechnicalLineage.project_id == recommendation.project_id,
        ScenarioTechnicalLineage.target_field_id == recommendation.target_field_id,
        ScenarioTechnicalLineage.scenario_id == recommendation.scenario_id,
    ).with_for_update().execution_options(populate_existing=True))
    if lineage is None:
        lineage = ScenarioTechnicalLineage(
            project_id=recommendation.project_id, target_field_id=recommendation.target_field_id,
            scenario_id=recommendation.scenario_id,
        )
        db.add(lineage)
        db.flush()
        return lineage
    if lineage.tech_confirm_status in {"confirmed", "approved", "submitted", "under_review"}:
        raise HTTPException(status_code=409, detail="技术溯源已确认或正在审核，无法更换来源。")
    ensure_scenario_mapping_editable(db, "scenario_technical", lineage.id)
    return lineage


def select_recommendation(db: Session, recommendation_id: int) -> tuple[CandidateSourceRecommendation, ScenarioTechnicalLineage]:
    recommendation = db.get(CandidateSourceRecommendation, recommendation_id)
    if recommendation is None:
        raise ValueError("Source recommendation not found")
    from app.services.ai_skills.candidate_preparation import validate_prepared_catalog
    validate_prepared_catalog(db, recommendation)
    lineage = _editable_lineage(db, recommendation)
    if recommendation.catalog_column_id is None:
        _apply_recommendation(lineage, recommendation)
    for item in db.scalars(select(CandidateSourceRecommendation).where(
        CandidateSourceRecommendation.target_field_id == recommendation.target_field_id,
        CandidateSourceRecommendation.scenario_id == recommendation.scenario_id,
    )).all():
        item.selected_flag = item.id == recommendation.id
    if recommendation.catalog_column_id is not None:
        exists = db.scalar(select(MappingEvidenceReference.id).where(
            MappingEvidenceReference.mapping_type == "scenario_technical",
            MappingEvidenceReference.mapping_id == lineage.id,
            MappingEvidenceReference.evidence_type == "catalog_column",
            MappingEvidenceReference.evidence_id == recommendation.catalog_column_id,
        ))
        if exists is None:
            db.add(MappingEvidenceReference(
                project_id=recommendation.project_id, mapping_type="scenario_technical", mapping_id=lineage.id,
                evidence_type="catalog_column", evidence_id=recommendation.catalog_column_id,
                source_name=f"{recommendation.recommended_source_system}.{recommendation.recommended_schema_name}.{recommendation.recommended_table_name}.{recommendation.recommended_field_name}",
                location_text="metadata catalog", evidence_summary=recommendation.evidence_summary,
            ))
    db.commit()
    db.refresh(recommendation)
    db.refresh(lineage)
    return recommendation, lineage


def adopt_recommendation(db: Session, recommendation_id: int) -> tuple[CandidateSourceRecommendation, ScenarioTechnicalLineage]:
    recommendation = db.get(CandidateSourceRecommendation, recommendation_id)
    if recommendation is None:
        raise ValueError("Source recommendation not found")
    if not recommendation.selected_flag:
        raise ValueError("Source recommendation must be selected before adoption")
    from app.services.ai_skills.candidate_preparation import validate_prepared_catalog
    validate_prepared_catalog(db, recommendation)
    if recommendation.catalog_column_id is not None:
        task = db.scalar(select(ColumnProfileTask).where(
            ColumnProfileTask.source_recommendation_id == recommendation.id,
            ColumnProfileTask.project_id == recommendation.project_id,
            ColumnProfileTask.target_field_id == recommendation.target_field_id,
            ColumnProfileTask.scenario_id == recommendation.scenario_id,
            ColumnProfileTask.catalog_column_id == recommendation.catalog_column_id,
            ColumnProfileTask.datasource_id == recommendation.datasource_id).order_by(ColumnProfileTask.id.desc()))
        snapshot = db.scalar(select(ColumnProfileSnapshot).where(
            ColumnProfileSnapshot.profile_task_id == task.id,
            ColumnProfileSnapshot.project_id == recommendation.project_id,
            ColumnProfileSnapshot.catalog_column_id == recommendation.catalog_column_id,
            ColumnProfileSnapshot.datasource_id == recommendation.datasource_id)) if task else None
        if (task is None or task.status not in {"completed", "partially_completed"} or task.finished_at is None
                or snapshot is None or snapshot.total_count is None):
            raise ValueError("采用目录候选前须完成该候选的安全探查，并取得有效统计记录")
    lineage = _editable_lineage(db, recommendation)
    _apply_recommendation(lineage, recommendation)
    db.commit(); db.refresh(recommendation); db.refresh(lineage); return recommendation, lineage


def _apply_recommendation(lineage, recommendation):
    lineage.source_system_name = recommendation.recommended_source_system
    lineage.source_database_name = recommendation.recommended_database_name
    lineage.source_schema_name = recommendation.recommended_schema_name
    lineage.source_table_english_name = recommendation.recommended_table_name
    lineage.source_table_chinese_name = recommendation.recommended_table_comment
    lineage.source_field_english_name = recommendation.recommended_field_name
    lineage.source_field_chinese_name = recommendation.recommended_field_comment
    lineage.processing_logic = recommendation.recommended_processing_logic
    lineage.processing_logic_type = "direct" if recommendation.recommended_processing_logic == "源字段直接取值" else "pending_confirmation"
    lineage.tech_confirm_status = "draft"


def _score_candidate(target, scenario, source, table, system, knowledge, history, sql_context,
                     manually_bound: bool) -> tuple[float, list[str], list[str]]:
    score, reasons, evidence = 0.0, [], []
    if _norm(source.field_code) == _norm(target.field_code):
        score += 0.45
        reasons.append("字段代码精确匹配")
        evidence.append(f"目标字段与源字段代码均为 {target.field_code}")
    name_similarity = _similarity(source.field_name, target.field_name)
    if name_similarity >= 0.6:
        score += 0.2 * name_similarity
        reasons.append("字段名称匹配")
        evidence.append(f"源字段名称“{source.field_name}”与目标字段“{target.field_name}”相近")
    target_text = " ".join(filter(None, [
        target.field_definition,
        target.regulatory_description,
        target.regulatory_original_definition,
        target.regulatory_refined_definition,
        target.east_definition,
        target.internal_definition,
    ]))
    comment_similarity = _similarity(source.field_comment or source.description or "", target_text)
    if comment_similarity >= 0.25:
        score += 0.15 * comment_similarity
        reasons.append("字段注释匹配")
        evidence.append(f"源字段注释与目标口径语义相似度 {comment_similarity:.2f}")
    table_name = table.physical_table_name or table.table_code
    column_name = source.physical_column_name or source.field_code
    if any(_same_source(row, table_name, column_name, table.schema_name) for row in history):
        score += 0.1
        reasons.append("历史场景来源匹配")
        evidence.append("历史技术溯源包含该表字段")
    matching_knowledge = _matching_knowledge(knowledge, table_name, column_name, table.schema_name)
    if any(item.knowledge_type == "historical_mapping" for item in matching_knowledge):
        score += 0.08
        reasons.append("历史表字段匹配")
        evidence.append("历史技术溯源知识中出现该来源表或字段")
    if any(item.scenario_id == scenario.id for item in matching_knowledge):
        score += 0.07
        reasons.append("场景匹配")
        evidence.append(f"{scenario.scenario_name}场景的结构化知识命中该来源候选")
    if any(item.knowledge_type == "regulatory_qa" for item in matching_knowledge):
        score += 0.05
        reasons.append("监管答疑匹配")
        evidence.append("监管答疑知识中出现该来源候选")
    if any(item.knowledge_type == "east_mapping" for item in matching_knowledge):
        score += 0.05
        reasons.append("EAST 映射匹配")
        evidence.append("EAST 同源映射知识中出现该来源候选")
    if _sql_mentions(sql_context, table_name, column_name, table.schema_name):
        score += 0.05
        reasons.append("SQL 解析证据匹配")
        evidence.append("项目 SQL 解析证据中出现该表字段")
    if manually_bound:
        score += 0.1
        reasons.append("已绑定人工证据")
        evidence.append("该源字段已作为人工证据绑定")
    if not reasons:
        reasons.append("弱语义候选")
        evidence.append("仅存在低强度字段语义相似，需人工复核")
    return score, reasons, evidence


def _score_catalog_candidate(item, scenario, knowledge, history, sql_context, manually_bound: bool):
    score=float(item["score"]);reasons=list(item["match_reasons"]);evidence=[]
    table, column = item["table_name"], item["column_name"]
    matching_history = [row for row in history if _same_source(row, table, column, item["schema_name"])]
    if matching_history:
        score+=.12;reasons.append("历史技术溯源匹配");evidence.append("历史场景技术溯源中出现该目录表字段")
    if any(lineage.scenario_id==scenario.id for lineage in matching_history):
        score+=.05;reasons.append("当前场景历史匹配");evidence.append(f"{scenario.scenario_name}场景已使用该目录来源")
    matching_knowledge = _matching_knowledge(knowledge, table, column, item["schema_name"])
    if any(knowledge_item.knowledge_type=="historical_mapping" for knowledge_item in matching_knowledge):
        score+=.08;reasons.append("历史口径匹配");evidence.append("历史口径知识中出现该目录来源")
    if any(knowledge_item.knowledge_type=="regulatory_qa" for knowledge_item in matching_knowledge):
        score+=.05;reasons.append("监管答疑匹配");evidence.append("监管答疑知识中出现该目录来源")
    if any(knowledge_item.scenario_id==scenario.id for knowledge_item in matching_knowledge):
        score+=.05;reasons.append("当前场景知识匹配");evidence.append(f"{scenario.scenario_name}场景知识命中该目录来源")
    if _sql_mentions(sql_context, table, column, item["schema_name"]):
        score+=.05;reasons.append("SQL 解析证据匹配");evidence.append("项目 SQL 解析结果中出现该目录表字段")
    if item.get("imported_source_field_id"):
        score+=.08;reasons.append("已导入来源字段");evidence.append("该目录字段已导入 SourceField")
    if manually_bound:
        score+=.1;reasons.append("已绑定人工证据");evidence.append("该目录字段已绑定到当前字段口径证据")
    return round(min(score,1.0),4),list(dict.fromkeys(reasons)),evidence


def _sql_context(db: Session, project_id: int, table_names: set[str] | None = None) -> set[tuple[str, str]]:
    # 摘要仅用于排除无关脚本。别名和各层 SELECT 的对应关系仍由原文确定。
    statement = select(SqlFile.raw_sql).join(SqlParseResult).where(
        SqlFile.project_id == project_id,
        SqlParseResult.project_id == project_id,
        SqlParseResult.parsed_success.is_(True),
    )
    if table_names is not None:
        if not table_names:
            return set()
        names = {name.lower().rsplit(".", 1)[-1] for name in table_names}
        summaries = db.execute(statement.with_only_columns(SqlFile.id, SqlParseResult.source_tables_json))
        matching_ids = {
            file_id for file_id, tables in summaries
            if not tables or any(table.lower().rsplit(".", 1)[-1] in names for table in tables)
        }
        if not matching_ids:
            return set()
        statement = select(SqlFile.raw_sql).where(SqlFile.project_id == project_id, SqlFile.id.in_(matching_ids))
    pairs = set()
    for raw_sql in db.scalars(statement):
        pairs.update(projected_source_columns(raw_sql))
    return pairs


def _sql_mentions(pairs, table, column, schema):
    table, column = table.lower(), column.lower()
    return (table, column) in pairs or bool(schema and (f"{schema.lower()}.{table}", column) in pairs)


def _same_source(row, table, column, schema):
    return (
        (row.source_table_english_name or "").lower() == table.lower()
        and (row.source_field_english_name or "").lower() == column.lower()
        and (not schema or not row.source_schema_name or row.source_schema_name.lower() == schema.lower())
    )


def _matching_knowledge(knowledge, table, column, schema):
    if not knowledge:
        return []
    pattern = _source_pattern(table, column, schema)
    return [
        item for item in knowledge
        if any(_mentions_source(pattern, text) for text in (
            item.question_text, item.answer_text, item.institution_suggestion,
            item.regulatory_reply, item.business_explanation,
        ) if text)
    ]


def _norm(value: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (value or "").lower())


def _similarity(left: str, right: str) -> float:
    if not left or not right:
        return 0.0
    left_norm, right_norm = _norm(left), _norm(right)
    if left_norm and right_norm:
        return SequenceMatcher(None, left_norm, right_norm).ratio()
    left_chars, right_chars = set(left), set(right)
    return len(left_chars & right_chars) / max(len(left_chars | right_chars), 1)


def _source_pattern(table, column, schema):
    # 限定列名和成对来源标签才能把字段归到具体表。联合查询中的同名列不能交叉配对。
    table_name = re.escape(table.strip())
    field_name = re.escape(column.strip())
    schema_name = re.escape(schema.strip()) if schema else r"[A-Za-z0-9_]+"
    prefix = rf"(?:(?:[A-Za-z0-9_]+\.)?{schema_name}\.)?"
    qualified = rf"(?<![A-Za-z0-9_.]){prefix}{table_name}\.{field_name}(?![A-Za-z0-9_])"
    labelled = (
        rf"(?:来源表|源表)(?:英文名)?\s*[:：]\s*{prefix}{table_name}"
        rf"\s*[,，;；|]?\s*(?:来源字段|源字段)(?:英文名)?\s*[:：]\s*{field_name}(?![A-Za-z0-9_])"
    )
    return re.compile(rf"{qualified}|{labelled}", re.I)


def _mentions_source(pattern, text):
    if " ." in text or ". " in text:
        text = re.sub(r"\s*\.\s*", ".", text)
    return pattern.search(text)


def _source_matches(rag_items, table, column, schema=None):
    if not rag_items or not table or not column:
        return []
    pattern = _source_pattern(table, column, schema)
    return [item for item in rag_items if _mentions_source(pattern, item["content"] or "")]


def _citation_summary(rag_items, matching):
    selected = matching or rag_items[:3]
    citations = [{
        "knowledge_unit_id": item["knowledge_unit_id"],
        "source_file_name": item["source_file_name"],
        "source_sheet_name": item["source_sheet_name"],
        "source_cell_range": item["source_cell_range"],
        "citation_role": "candidate_source" if matching else "target_semantics_only",
        "supports_candidate_source": bool(matching),
    } for item in selected]
    return [item["knowledge_unit_id"] for item in selected], citations
