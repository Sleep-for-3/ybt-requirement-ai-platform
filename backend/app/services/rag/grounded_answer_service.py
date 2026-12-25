import json
import logging
import math
import re
import time
from datetime import datetime, timezone

from sqlalchemy import select

from app.core.observability import (
    build_log_event,
    current_request_id,
    observe_rag_stage,
    record_llm_call,
    record_rag_answer,
)
from app.core.settings import get_settings
from app.models import KnowledgeDocumentVersion, Project
from app.services.llm.prompt_runtime import (
    get_prompt_runtime,
    execute_runtime_chat_with_metadata,
    prepare_model_input,
)
from app.services.llm.execution_metadata import build_execution_metadata, deterministic_execution_metadata, stable_hash
from app.services.llm.base import LLMRuntimeError
from app.services.llm.structured_outputs import RegulatoryFieldExplanationOutput
from app.services.retrieval import HybridRetriever
from app.services.retrieval.query_expansion import detect_history_intent
from app.services.semantic_index.reindex import build_corpus_snapshot
from app.services.semantic_index.versioning import get_active_index_version

from .citation_support import split_claims_all, split_outside_delimiters
from .context_assembly import assemble_context, LEGACY_CONTEXT_ITEMS, MAX_CONTEXT_ITEMS
from .query_understanding import plan_query, merge_role_results
from app.services.code_extraction import extract_code_values, extract_field_codes, extract_sql_identifiers
from app.services.knowledge_version_scope import matches_version_pins
from .citation_validator import (
    DEGRADED_VERIFICATION,
    UNSUPPORTED_VERIFICATION,
    VERIFIED,
    check_citation_support,
    claim_support_summary,
    validate_citations,
)
from .numeric_validator import normalize_numeric_text, validate_financial_numerics
from app.services.knowledge_evidence import document_citation, evidence_runtime

# 送模证据窗口：多证据题常在第 10-12 位命中第二条件证，10 条会把它们裁掉。
_EVIDENCE_WINDOW = MAX_CONTEXT_ITEMS

# 「答案明确否定结论」+「承认缺少原文/条文」同时成立时，不能标 grounded。
# 单看一个「无法确认」会把正常答案误降级；单看 open_questions 也不行，因为每条
# 答案都会追加一条机构答疑口径的固定提示。两个信号组合才指向"引用了相关材料，
# 但承认它不足以支撑结论"这一种情况（如把表号 3.2 当成报文规则第 3.2 条）。
_NEGATIVE_CONCLUSION_MARKERS = (
    "不能据此推定", "不能据此确定", "不能据此认定", "不能据此推断", "无法据此", "未包含",
    "不能认定", "无法确定", "无法确认", "无法从所给", "无法依据", "不足以",
)
_MISSING_SOURCE_MARKERS = (
    "原文", "条文", "具体规定", "具体文本",
    # 无答案题的缺口常写成"字段定义 / 码值表 / 填报口径"，而不是"原文"。
    "字段定义", "码值", "填报口径", "分类口径",
)
# 缺口描述也常直接写在答案正文（模型不填 open_questions）。
_GAP_IN_ANSWER_MARKERS = ("缺少", "未包含", "无法确定", "无法确认", "原文", "条文")


def _answer_denies_conclusion(answer: str, open_questions) -> bool:
    text = (answer or "").strip()
    if not text:
        return False
    # 模型显式把整条答案标成"待确认"，不必再看别的信号。
    if text.startswith("待确认"):
        return True
    if not any(marker in text for marker in _NEGATIVE_CONCLUSION_MARKERS):
        return False
    # 缺口写在答案正文里（"未包含…相关信息；缺少…"）。
    if any(marker in text for marker in _GAP_IN_ANSWER_MARKERS):
        return True
    joined = " ".join(open_questions or [])
    return any(marker in joined for marker in _MISSING_SOURCE_MARKERS)


# A slow or unavailable provider must not turn a grounded Q&A into an HTTP 500:
# the citations are already known, so the answer degrades to "evidence only,
# conclusion unconfirmed" and the failure stays visible through the audit trail.
DEGRADED_ANSWER_TEXT = "模型生成暂时不可用，以下为检索到的证据，结论待确认。"


def _evidence_line(item: dict) -> str:
    provenance = {
        "source_category": item.get("source_category") or "unknown",
        "knowledge_type": item.get("knowledge_type") or "unknown",
        "source_name": item.get("document_title") or item.get("source_name") or item.get("title"),
        "source_sheet_name": item.get("source_sheet_name"),
        "version": item.get("regulatory_version") or item.get("internal_revision") or item.get("version"),
    }
    bounded = {
        key: value.strip()[:200]
        for key, value in provenance.items()
        if isinstance(value, str) and value.strip()
    }
    payload = {"provenance": bounded, "content": item["content"]}
    return f"[{item['knowledge_unit_id']}] " + json.dumps(payload, ensure_ascii=False)


async def grounded_answer(db, project_id, query, *, interactive: bool = True, commit: bool = True,
                          include_items: bool = False, **filters):
    # The original request grants history access to both retrieval and rechecks.
    filters["include_history"] = bool(filters.get("include_history") or detect_history_intent(query))
    pin_filters = {"pinned_versions": filters["pinned_versions"]} if filters.get("pinned_versions") else {}
    settings = get_settings()
    token_context = settings.rag_token_context_enabled
    def authorize():
        if filters.get("principal") is not None:
            from app.services.auth.permission_service import PermissionService
            PermissionService(db, filters["principal"]).require_project_permission(
                project_id, "knowledge.search")
    authorize()
    pipeline_started = time.perf_counter()
    stage_timings_ms: dict[str, float] = {}
    t_plan = time.perf_counter()
    plan = await plan_query(
        db, project_id, query, filters.get("history"), settings,
        model_profile_id=filters.get("model_profile_id"))
    stage_timings_ms["query_plan"] = round((time.perf_counter() - t_plan) * 1000.0, 2)
    observe_rag_stage("query_plan", stage_timings_ms["query_plan"])
    authorize()
    reference_time = filters.get("historical_as_of") or datetime.now(timezone.utc)
    t_retrieval = time.perf_counter()
    retrieval_log, items = HybridRetriever(db).search(
        project_id,
        query,
        filters.get("target_field_id"),
        filters.get("scenario_id"),
        filters.get("knowledge_types"),
        # 至少取满送模窗口：多证据题的第二条件证常落在第 10-12 位，按 10 取会被截断。
        max(filters.get("top_k", LEGACY_CONTEXT_ITEMS), settings.rag_recall_k)
        if token_context else filters.get("top_k", LEGACY_CONTEXT_ITEMS),
        retrieval_mode=filters.get("retrieval_mode", "hybrid"),
        include_history=filters.get("include_history", False),
        historical_as_of=filters.get("historical_as_of"),
        # Callers inside an agent step own their transaction; committing here would split it.
        commit=commit and len(plan["queries"]) == 1,
        reference_time=reference_time,
        **pin_filters,
    )
    if len(plan["queries"]) > 1:
        rounds = [("original", items)]
        child_ids = []
        for child in plan["queries"][1:]:
            authorize()
            child_log, child_items = HybridRetriever(db).search(
                project_id, child["query"], filters.get("target_field_id"),
                filters.get("scenario_id"), filters.get("knowledge_types"),
                settings.rag_recall_k,
                retrieval_mode=filters.get("retrieval_mode", "hybrid"),
                include_history=filters.get("include_history", False),
                historical_as_of=filters.get("historical_as_of"),
                commit=False, reference_time=reference_time, **pin_filters)
            child_ids.append(child_log.id)
            rounds.append((child["role"], child_items))
        items = merge_role_results(rounds)
        filters["evidence_roles"] = [child["role"] for child in plan["queries"][1:]]
        retrieval_log.filters_json = {
            **(getattr(retrieval_log, "filters_json", None) or {}),
            "query_plan": plan, "child_log_ids": child_ids,
        }
    if plan.get("clarification_question"):
        items = []
    # This independent boundary also protects callers using alternate retrievers.
    if pin_filters:
        items = [item for item in items if matches_version_pins(
            item.get("document_title") or item.get("source_name") or item.get("title"),
            item.get("regulatory_version") or item.get("internal_revision") or item.get("version"),
            pin_filters["pinned_versions"])]
    retrieval_items = list(items)
    stage_timings_ms["retrieval"] = round((time.perf_counter() - t_retrieval) * 1000.0, 2)
    observe_rag_stage("retrieval", stage_timings_ms["retrieval"])
    assembly = None
    if token_context or filters.get("evidence_roles"):
        items, assembly = assemble_context(
            items, budget=settings.rag_context_token_budget,
            roles=filters.get("evidence_roles") or [])
    else:
        items = items[:LEGACY_CONTEXT_ITEMS]
    retrieval_log.filters_json = {
        **(getattr(retrieval_log, "filters_json", None) or {}),
        "query_plan": plan, "context_assembly": assembly,
        "context_ids": [item["knowledge_unit_id"] for item in items],
        "context_roles": sorted({role for item in items for role in item.get("evidence_roles", [])}),
    }
    if not items:
        if commit:
            db.commit()
        return {
            "answer": plan.get("clarification_question") or "现有知识库没有足够证据，结论待确认。",
            "confidence_level": "low",
            "citations": [],
            "supported_claims": [],
            "unsupported_claims": [],
            "open_questions": [plan.get("clarification_question") or "请补充监管答疑、历史口径或人工确认记录。"],
            "retrieval_log_id": retrieval_log.id,
            "answer_status": "needs_confirmation",
            "decision": "clarify",
            "reason_codes": ["no_eligible_evidence"],
            "missing_facts": [plan.get("clarification_question") or "现有知识库缺少可覆盖该问题的有效证据。"],
            "action_executable": False,
            "evidence_verified": False,
            "cannot_answer_reason": "no_eligible_evidence",
            "verification_status": "not_run",
            "pinned_versions": dict(filters.get("pinned_versions") or {}),
            "context_assembly": assembly,
            "query_plan": plan,
            "clarification_question": plan.get("clarification_question"),
            "trustworthiness": _empty_trust(),
            "index_freshness": _index_freshness(db, project_id, filters.get("retrieval_mode", "hybrid")),
            "conflicts": [],
            "execution_metadata": deterministic_execution_metadata(
                "knowledge_grounded_answer",
                context_hash=stable_hash({"query": query, "filters": filters}),
            ),
        }

    citations = [document_citation(item, project_id) for item in items[:_EVIDENCE_WINDOW]]
    cited_content = {item["knowledge_unit_id"]: item["content"] for item in items[:_EVIDENCE_WINDOW]}
    conflicts = _evidence_conflicts(items[:_EVIDENCE_WINDOW])
    index_freshness = _index_freshness(db, project_id, filters.get("retrieval_mode", "hybrid"))
    project = db.get(Project, project_id)
    validation_options = dict(
        project_id=project_id, institution_name=project.bank_name if project else None,
        check_governance=True, historical_as_of=filters.get("historical_as_of"),
        include_history=filters.get("include_history", False),
        pinned_versions=filters.get("pinned_versions"),
        expected_content={item["knowledge_unit_id"]: item["content"] for item in items},
        expected_unit_metadata={item["knowledge_unit_id"]: {
            key: item[key] for key in ("confidentiality_level", "knowledge_scope", "project_id")
            if key in item} for item in items})
    validate_citations(db, citations, **validation_options)
    authorize()
    evidence = "\n".join(
        _evidence_line(item) for item in items[:_EVIDENCE_WINDOW]
    )
    # 证据编号本来就在 prompt 里，但旧 prompt 只要求"不许新增来源"，没要求模型把编号
    # 写回结论。结果同一题三次运行里，有时每条结论都带 [N]，有时整篇一个编号都没有，
    # 「实际引用」指标只能靠运气。这里把"结论→编号"变成硬性格式要求。
    prompt = (
        f"问题：{query}\n"
        f"仅可引用以下知识单元，严禁新增来源表字段：\n{evidence}\n"
        "输出要求：\n"
        "1. answer 简明直接（一般不超过120字，不复述题面），每条业务结论末尾标注依据单元编号如 [123]；"
        "涉及法规条文与指标/字段口径共同判定时（如既计算指标又引用法律要件、时效、限额或例外），必须同时标注法规单元与指标/字段单元编号，不得漏标其一；"
        "supported_claims 仅列核心原子结论（≤3条，带编号），不重复整段 answer。\n"
        "2. 证据缺口或无法确认项不标编号，写入 unsupported_claims，并在 answer 说明缺什么；"
        "若问题范围已由证据逐项覆盖，cannot_answer_reason 和 unsupported_claims 必须留空，"
        "严禁附加用户未问及的扩展假设、系统展示逻辑推测或多余的“待确认”尾巴。\n"
        "3. 严格保留前提、限额与例外：引用多款法规条文（尤其涉及偿付、赔付或时限时）必须同时保留前款的限额/适用前提"
        "（如“在本条例规定的限额内”）；字段定义明确起算规则（如“自1递增”）时直接答出明确起点值；码值保留前导零与原位宽，"
        "0000/不适用均属明确取值。\n"
        "4. 严格遵守 provenance 与语气：business_material/technical_evidence 仅作参考，不得升级为正式监管规则；"
        "归档答疑区分建议、处理中与已办结同意意见，保留“建议”语气不改为强制要求；一表通/转1104/转EAST 各自独立引用不混用。\n"
        "5. 仅在证据明确覆盖时作答，遇缺口、冲突或未定案建议明确待确认，绝不编造数值、码值、日期或放行结论。"
    )
    # C06: the caller's selected profile must reach the runtime; otherwise the recorded model and the
    # executed model disagree (and an evaluation could grade a different model than it names).
    # When no profile is selected, the call shape stays byte-for-byte the original two-argument form,
    # so existing callers (and tests that patch this factory) keep working unchanged.
    selected_profile_id = filters.get("model_profile_id")
    runtime = evidence_runtime(
        get_prompt_runtime(db, "regulatory_field_explanation")
        if selected_profile_id is None
        else get_prompt_runtime(db, "regulatory_field_explanation",
                                model_profile_id=selected_profile_id))
    t_llm = time.perf_counter()
    try:
        model_input = prepare_model_input(
            runtime, prompt, [item["confidentiality_level"] for item in items],
            db=db, project_id=project_id,
        )
        output, execution_metadata = await execute_runtime_chat_with_metadata(
            db,
            project_id,
            runtime,
            model_input,
            RegulatoryFieldExplanationOutput,
            confidentiality=_highest_confidentiality(items),
            retrieval_log_id=retrieval_log.id,
            interactive=interactive,
        )
        stage_timings_ms["llm_generate"] = round((time.perf_counter() - t_llm) * 1000.0, 2)
        observe_rag_stage("llm_generate", stage_timings_ms["llm_generate"])
        record_llm_call(
            getattr(runtime, "provider_type", "unknown"),
            getattr(runtime, "model_name", "unknown"),
            "ok",
            stage_timings_ms["llm_generate"],
        )
    except LLMRuntimeError as exc:
        stage_timings_ms["llm_generate"] = round((time.perf_counter() - t_llm) * 1000.0, 2)
        stage_timings_ms["total"] = round((time.perf_counter() - pipeline_started) * 1000.0, 2)
        observe_rag_stage("llm_generate", stage_timings_ms["llm_generate"])
        observe_rag_stage("total", stage_timings_ms["total"])
        record_llm_call(
            getattr(runtime, "provider_type", "unknown"),
            getattr(runtime, "model_name", "unknown"),
            "degraded",
            stage_timings_ms["llm_generate"],
        )
        record_rag_answer("degraded", "not_run")
        validate_citations(db, citations, **validation_options)
        authorize()
        if commit:
            db.commit()
        degraded_meta = dict(getattr(exc, "execution_metadata", None) or {})
        degraded_meta["stage_timings_ms"] = stage_timings_ms
        return _degraded_answer(
            citations,
            retrieval_log.id,
            exc,
            items,
            conflicts,
            index_freshness,
            degraded_meta,
        )
    except Exception as exc:
        stage_timings_ms["llm_generate"] = round((time.perf_counter() - t_llm) * 1000.0, 2)
        stage_timings_ms["total"] = round((time.perf_counter() - pipeline_started) * 1000.0, 2)
        observe_rag_stage("llm_generate", stage_timings_ms["llm_generate"])
        observe_rag_stage("total", stage_timings_ms["total"])
        record_llm_call(
            getattr(runtime, "provider_type", "unknown"),
            getattr(runtime, "model_name", "unknown"),
            "error",
            stage_timings_ms["llm_generate"],
        )
        record_rag_answer("degraded", "not_run")
        validate_citations(db, citations, **validation_options)
        authorize()
        if commit:
            db.commit()
        execution_metadata = getattr(exc, "execution_metadata", None) or build_execution_metadata(
            runtime,
            execution_kind="degraded",
            degraded_reason=getattr(exc, "error_type", type(exc).__name__),
        )
        if isinstance(execution_metadata, dict):
            execution_metadata = {**execution_metadata, "stage_timings_ms": stage_timings_ms}
        return {
            "answer": DEGRADED_ANSWER_TEXT, "confidence_level": "low", "citations": citations,
            "supported_claims": [], "unsupported_claims": [],
            "open_questions": ["模型生成不可用或数据分类策略禁止外发，请人工核验证据。"],
            "retrieval_log_id": retrieval_log.id, "answer_status": "degraded",
            "decision": "review",
            "reason_codes": [f"llm_error:{getattr(exc, 'error_type', type(exc).__name__)}"],
            "missing_facts": [],
            "action_executable": False,
            "evidence_verified": False,
            "verification_status": "not_run",
            "degraded_reason": getattr(exc, "error_type", type(exc).__name__),
            "trustworthiness": _trust(items, citations, conflicts, index_freshness, "degraded"),
            "index_freshness": index_freshness, "conflicts": conflicts,
            "execution_metadata": execution_metadata,
        }
    answer = str(output.get("answer") or "").strip()
    supported_claims = _string_list(output.get("supported_claims"))
    unsupported_claims = _string_list(output.get("unsupported_claims"))
    open_questions = _string_list(output.get("open_questions"))
    if not answer:
        answer = "；".join(item["content"].replace("\n", " ")[:180] for item in items[:3])
    invented = _invented_qualified_identifiers("\n".join([answer, *supported_claims]), evidence)
    # 模型经常用中文方括号标引用（"不能将【2093】作为现行依据"），只认半角 [N]
    # 会把真实引用计成零引用，连带把"实际引用命中"和状态判定都算错。
    referenced = set(re.findall(r"[\[【](\d+)[\]】]", "\n".join([answer, *supported_claims])))
    unknown_references = referenced - {str(item["knowledge_unit_id"]) for item in items[:_EVIDENCE_WINDOW]}
    invalid_output = bool(invented or unknown_references)
    if invented:
        supported_claims = []
        unsupported_claims.extend(f"未经证据支持的表字段：{item}" for item in invented)
        answer = "模型输出包含未经证据支持的来源表字段，结论待确认。"
        open_questions.append("请补充真实目录字段或人工科技确认记录。")
    if unknown_references:
        supported_claims = []
        gap_hints = [
            item for item in [*unsupported_claims, *open_questions]
            if item and "模型引用了不在本次证据范围内的知识单元编号" not in item
        ][:3]
        unsupported_claims.append("模型引用了不在本次证据范围内的知识单元编号。")
        if gap_hints:
            answer = (
                "模型引用编号未通过证据校验，结论待确认。"
                "以下待补证与核实事项供参考：" + "；".join(gap_hints)
            )
        else:
            answer = "模型引用编号未通过证据校验，结论待确认。"
        open_questions.append("请依据下方已校验的文档引用重新核实结论。")

    # 合法编号只证明"引用可解析"，不证明"内容支撑断言"。这里做
    # 确定性检查：断言里出现的字段码（F/E/G + 6 位）必须能在**被引用单元**的原文
    # 里找到；找不到就不能把结论展示成已获支持的确定结论。
    deterministic_gap: list[str] = []
    identifier_diagnostics = {"answer_gaps": [], "declared_claim_gaps": []}
    if not invalid_output and referenced:
        identifier_citations = [
            {**citation, "quoted_content": cited_content.get(citation.get("knowledge_unit_id"), "")}
            for citation in citations
        ]
        identifier_diagnostics = {
            "answer_gaps": _identifier_gaps(answer, [], identifier_citations),
            "declared_claim_gaps": _identifier_gaps("", supported_claims, identifier_citations),
        }
        deterministic_gap = sorted(set(identifier_diagnostics["answer_gaps"])
                                   | set(identifier_diagnostics["declared_claim_gaps"]))
        if deterministic_gap:
            unsupported_claims.extend(
                f"断言提到的标识未在被引用原文出现：{signal}" for signal in deterministic_gap
            )
            open_questions.append("请核对引用原文是否覆盖该标识所指的口径。")

    candidate_conflict_count = len(conflicts)
    conflicts = _evidence_conflicts(
        items[:_EVIDENCE_WINDOW],
        relevant_items=[item for item in items[:_EVIDENCE_WINDOW]
                        if str(item["knowledge_unit_id"]) in referenced],
        query=query,
    )
    conflict_diagnostics = {"candidate_conflict_count": candidate_conflict_count,
                            "out_of_scope_count": candidate_conflict_count - len(conflicts)}

    validate_citations(db, citations, **validation_options)
    authorize()
    # ⑤: opt-in entailment check. The switch defaults to "off", in which case nothing is added
    # and the returned payload stays byte-for-byte the pre-existing shape.
    #
    # B 包缺陷修复：judge 结论不再只是"附加"。引用 ID 合法只能证明**引用可解析**，不能证明它
    # 支撑了结论；因此主张级判定必须参与 answer_status / confidence_level / supported_claims /
    # trustworthiness。注意这里**不新增** answer_status 取值：可精细语义放在
    # citation_support.verification 中，状态机仍为 grounded / needs_confirmation / degraded。
    # Model-declared summaries cannot exclude claims made in the displayed answer.
    # Only judge asserted claims (answer + supported_claims); model-declared missing-fact
    # notes in unsupported_claims stay in unsupported_claims and must not bloat judge batches.
    # A2: Detect semantic/numeric/polarity contradictions between answer and declared supported_claims.
    answer_claim_contradictions = _detect_answer_claim_contradictions(answer, supported_claims)
    if answer_claim_contradictions:
        unsupported_claims = _merge_unique(unsupported_claims, answer_claim_contradictions)
        open_questions.append("回答正文与自报支持断言存在数值或结论冲突，需人工复核。")

    claim_list = _judge_claims(answer, supported_claims)
    citation_support = None
    claim_support = None
    if get_settings().citation_support_check == "judge":
        t_judge = time.perf_counter()
        # 只判定答案**实际引用**的知识单元：检索召回但从未被引用的证据与结论无关，
        # 不给它判定既正常也正确，不能反过来把整体降级（那是惩罚多召回）。
        citation_support = await check_citation_support(
            db,
            citations,
            answer=answer,
            query=query,
            claims=claim_list,
            referenced_unit_ids=sorted(int(item) for item in referenced),
            # 已检测到冲突的证据也必须参与判定：冲突不得因“未被本轮答案引用”而静默归隐。
            conflict_unit_ids=sorted({
                int(item["knowledge_unit_id"])
                for conflict in conflicts
                for item in items[:_EVIDENCE_WINDOW]
                if f"knowledge-unit-{item['knowledge_unit_id']}" in (conflict.get("citation_ids") or [])
            }) or None,
            project_id=project_id,
            confidentiality_levels=[_highest_confidentiality(items)],
            # C10: 需求冻结快照固定的制度版本随请求一起交给裁判，避免知识库升级后
            # 按“当前最新版本”追认历史结论，或把旧版本引用误判为不一致。
            pinned_versions=filters.get("pinned_versions") or None,
        )
        claim_support = claim_support_summary(citation_support)
        stage_timings_ms["citation_judge"] = round((time.perf_counter() - t_judge) * 1000.0, 2)
        observe_rag_stage("citation_judge", stage_timings_ms["citation_judge"])

    # A1: Final-response deterministic financial numeric & rule-binding guard (runs even if judge is off/skipped).
    numeric_validation = (citation_support or {}).get("numeric_validation")
    if numeric_validation is None:
        cited_for_numeric = [
            {**citation, "quoted_content": cited_content.get(citation.get("knowledge_unit_id"), citation.get("quoted_content") or "")}
            for citation in citations
            if not referenced or str(citation.get("knowledge_unit_id")) in referenced
        ]
        try:
            numeric_validation = validate_financial_numerics(
                query=query,
                answer=answer,
                claims=claim_list,
                citations=cited_for_numeric,
            )
        except Exception as exc:  # noqa: BLE001 - fail closed
            numeric_validation = {
                "version": "ybt-numeric-validator-v1",
                "checked": True,
                "passed": False,
                "status": "error",
                "reason_codes": ["numeric_validator_internal_error"],
                "failures": [{
                    "rule": "internal_guard",
                    "reason_code": "numeric_validator_internal_error",
                    "detail": f"确定性数值校验器异常（fail-closed）: {type(exc).__name__}",
                }],
                "rules_triggered": [],
            }
    numeric_failed = not bool(numeric_validation.get("passed"))
    if numeric_failed:
        numeric_details = [
            f"确定性金融数值校验未通过（{item.get('reason_code')}）：{item.get('detail')}"
            for item in (numeric_validation.get("failures") or [])
        ] or ["确定性金融数值校验未通过，禁止直接放行。"]
        unsupported_claims = _merge_unique(unsupported_claims, numeric_details)
        open_questions.append("答案存在数值、单位或取数来源校验异常，请人工核对后再使用。")

    validate_citations(db, citations, **validation_options)
    authorize()
    if commit:
        db.commit()
    base_confidence = output.get("confidence_level") or (
        "high" if items[0]["rerank_score"] >= 0.75 else "medium")
    if claim_support is not None:
        # 拆分“已支持部分 / 待核实部分”：已被裁判确认支持的断言才算 supported_claims，
        # 未被确认（unsupported + unknown）的全部进入 unsupported_claims，但引用一律保留。
        supported_claims = list(claim_support["supported_claims"])
        unsupported_claims = _merge_unique(
            unsupported_claims,
            claim_support["unsupported_claims"],
            claim_support["unknown_claims"],
        )
    # 模型显式声明的"无法完整回答"优先于任何关键词推断；旧输出没有该字段时为 None，
    # 退回原有判定，历史任务保持兼容。
    cannot_answer_reason = str(output.get("cannot_answer_reason") or "").strip() or None
    denies_conclusion = _answer_denies_conclusion(answer, open_questions)
    raw_answer_status = _answer_status(
        invalid_output=invalid_output or numeric_failed or bool(answer_claim_contradictions),
        claim_support=claim_support,
        # "cited" must mean the model actually referenced a unit, not that the
        # retrieval context is non-empty: an answer that says "no evidence covers
        # this" while ten context rows were sent must not be graded grounded.
        cited=bool(referenced),
        deterministic_gap=bool(deterministic_gap),
        # 引用了相关材料、但答案自己写明"不能据此推定"且承认缺原文/条文时，
        # 这是"有引用无依据"，不能算 grounded。
        denies_conclusion=denies_conclusion,
        declared_unanswerable=bool(cannot_answer_reason or conflicts or unsupported_claims
                                  or (assembly or {}).get("missing_roles")))
    decision_info = _classify_decision(
        query=query,
        answer=answer,
        raw_answer_status=raw_answer_status,
        invalid_output=invalid_output,
        numeric_validation=numeric_validation,
        answer_claim_contradictions=answer_claim_contradictions,
        deterministic_gap=deterministic_gap,
        conflicts=conflicts,
        claim_support=claim_support,
        citation_support=citation_support,
        cited=bool(referenced),
        cannot_answer_reason=cannot_answer_reason,
        denies_conclusion=denies_conclusion,
        missing_roles=(assembly or {}).get("missing_roles") or [],
        unsupported_claims=unsupported_claims,
        open_questions=open_questions,
    )
    decision = decision_info["decision"]
    reason_codes = decision_info["reason_codes"]
    missing_facts = decision_info["missing_facts"]
    evidence_verified = decision_info["evidence_verified"]
    # B1: Clarify/deny/review never expose answer_status="grounded" (avoids approval/release misread).
    answer_status = (
        raw_answer_status
        if decision == "answer"
        else ("degraded" if raw_answer_status == "degraded" else "needs_confirmation")
    )
    confidence_level = _confidence_level(
        invalid_output=invalid_output or numeric_failed or bool(answer_claim_contradictions),
        claim_support=claim_support,
        generated=base_confidence if answer_status == "grounded" else "low",
    )
    stage_timings_ms["total"] = round((time.perf_counter() - pipeline_started) * 1000.0, 2)
    observe_rag_stage("total", stage_timings_ms["total"])
    verification_status = (
        UNSUPPORTED_VERIFICATION
        if numeric_failed or answer_claim_contradictions
        else ((claim_support or {}).get("verification") or "not_run")
    )
    record_rag_answer(answer_status, verification_status)
    telemetry = {
        "request_id": current_request_id(),
        "decision": decision,
        "reason_codes": reason_codes,
        "numeric_validation_status": numeric_validation.get("status"),
        "judge_timed_out": bool((citation_support or {}).get("timed_out")),
        "judge_retry_count": int((citation_support or {}).get("retry_count") or 0),
        "judge_batch_count": int((citation_support or {}).get("batch_count") or 0),
        "judge_degraded_reason": (citation_support or {}).get("degraded_reason"),
        "pending_reason": reason_codes[0] if answer_status != "grounded" and reason_codes else None,
    }
    if isinstance(execution_metadata, dict):
        execution_metadata = {
            **execution_metadata,
            "stage_timings_ms": stage_timings_ms,
            "telemetry": telemetry,
        }
    logging.getLogger("app.rag.trace").info(
        json.dumps(
            build_log_event(
                "rag_pipeline_trace",
                request_id=current_request_id(),
                project_id=project_id,
                duration_ms=stage_timings_ms["total"],
                answer_status=answer_status,
                decision=decision,
                verification_status=verification_status,
                stage_timings_ms=stage_timings_ms,
                telemetry=telemetry,
            ),
            ensure_ascii=False,
        )
    )
    trust_model_status = (
        "unsupported_claims"
        if (numeric_failed or answer_claim_contradictions)
        else ("normal" if answer_status == "grounded" else answer_status)
    )
    result = {
        "answer": answer,
        "confidence_level": confidence_level,
        "citations": citations,
        # The model's bracketed ids say which context units it actually used, so
        # callers can keep "selected into context" apart from "cited in answer".
        "cited_unit_ids": sorted({int(value) for value in referenced if str(value).isdigit()}),
        # When a judge ran, only claims the judge actually confirmed may appear as supported.
        # The historical ``[answer]`` fallback survives only for the switch-off / no-judgement
        # path; otherwise a citation-level or all-unknown judgement would reintroduce the very
        # claim (the whole answer) that the judge never confirmed.
        "supported_claims": [] if (invalid_output or deterministic_gap or numeric_failed or answer_claim_contradictions) else (
            supported_claims if claim_support is not None else (supported_claims or [answer])),
        "unsupported_claims": unsupported_claims,
        "open_questions": open_questions
        or ["来源字段和适用场景仍需业务与科技人员确认。"],
        "retrieval_log_id": retrieval_log.id,
        "answer_status": answer_status,
        "decision": decision,
        "reason_codes": reason_codes,
        "missing_facts": missing_facts,
        "action_executable": False,
        "evidence_verified": evidence_verified,
        "numeric_validation": numeric_validation,
        "cannot_answer_reason": cannot_answer_reason,
        "verification_status": verification_status,
        "context_assembly": assembly,
        "query_plan": plan,
        "trustworthiness": _trust(
            items, citations, conflicts, index_freshness,
            trust_model_status,
            claim_support=claim_support,
        ),
        "index_freshness": index_freshness,
        "conflicts": conflicts,
        "conflict_diagnostics": conflict_diagnostics,
        "identifier_diagnostics": identifier_diagnostics,
        "execution_metadata": execution_metadata,
    }
    if claim_support is not None:
        result["unverified_claims"] = _merge_unique(
            claim_support["unsupported_claims"], claim_support["unknown_claims"])
    if citation_support is not None:
        result["citation_support"] = citation_support
    pins = dict(filters.get("pinned_versions") or {})
    if pins:
        # 回显钉扎便于前端/审计说明“本次结论是按哪个版本判定的”。
        result["pinned_versions"] = pins
    if include_items:
        # 只给调用方（智能体工具）用于区分“实际支撑答案的引用”和“检索到但未被引用的候选材料”。
        result["retrieval_items"] = [_compact_retrieval_item(item) for item in retrieval_items[:25]]
    return result


def _compact_retrieval_item(item: dict) -> dict:
    locator = item.get("locator")
    if not isinstance(locator, dict):
        locator = {
            "block_id": f"knowledge-unit-{item.get('knowledge_unit_id')}",
            "page_no": item.get("source_page_no"),
            "sheet_name": item.get("source_sheet_name"),
            "cell_range": item.get("source_cell_range"),
            "heading": item.get("source_heading"),
        }
    return {
        "knowledge_unit_id": item.get("knowledge_unit_id"),
        "document_id": item.get("document_id"),
        "document_version_id": item.get("document_version_id"),
        "project_id": item.get("project_id"),
        "title": item.get("title") or item.get("source_heading"),
        "source_file_name": item.get("source_file_name"),
        "source_heading": item.get("source_heading"),
        "source_sheet_name": item.get("source_sheet_name"),
        "source_cell_range": item.get("source_cell_range"),
        "source_page_no": item.get("source_page_no"),
        "excerpt": (item.get("content") or "")[:300],
        "historical": item.get("historical"),
        "authority_rank": item.get("authority_rank"),
        # Catalogue identity for the "formal policy / institution question /
        # reference suggestion" distinction and for the classification subject
        # check. Retrieval hits already carry them; compact items must not drop
        # them or the answer layer cannot tell the three apart.
        "knowledge_type": item.get("knowledge_type"),
        "source_category": item.get("source_category"),
        "quoted_content": (item.get("content") or "")[:600],
        "locator": locator,
    }


_DISCLAIMER_PREFIX_RE = re.compile(
    r"^\s*(?:以下仅供参考|声明仅供参考|仅供参考|注：仅供参考|提示：仅供参考)"
    r"\s*[，,：:;；。]?\s*"
)
_SUBSTANTIVE_CLAIM_RE = re.compile(
    r"[=＝÷×]|应填|应为|留空|剔除|计入|除外|日内|工作日|万元|亿元|元|分|%|％|"
    r"限额|偿付|保证|授权|异议|投诉|起诉|滞纳金|基点|中断|延期|删除|物理删除|"
    r"不能直接|不得|必须|可以|视为|属于|按一般保证|按连带|从1|递增|暂停|留痕|覆盖"
)
_PURE_DISCLAIMER_MARKERS = (
    "上述为该归档记录的答复",
    "该内容仅作为参考",
    "不作为正式监管规则",
    "不是正式监管规则",
    "非正式监管规则",
    "并非正式监管规则",
    "不是正式监管结论",
    "不作为正式监管结论",
    "不等同于经核验的现行正式监管规则",
    "不等同于正式监管规则",
    "不属于正式监管规则",
    "不是正式监管条文",
)


def _strip_disclaimer_prefix(text: str) -> str:
    """Strip a pure leading caveat like '以下仅供参考，' while keeping any substantive claim."""
    stripped = _DISCLAIMER_PREFIX_RE.sub("", str(text or "").strip())
    return stripped or str(text or "").strip()


def _judge_claims(answer: str, declared: list[str]) -> list[str]:
    def is_scope_note(text: str) -> bool:
        cleaned = _strip_disclaimer_prefix(text)
        normalized = re.sub(r"\s+", "", cleaned)
        if not normalized:
            return True
        has_substantive = bool(_SUBSTANTIVE_CLAIM_RE.search(normalized))
        if any(marker in normalized for marker in _PURE_DISCLAIMER_MARKERS):
            # Pure provenance/disclaimer sentence with NO substantive numeric/legal/code claim.
            if not has_substantive:
                return True
            if re.match(r"^(?:以上|上述|以下仅|该口径|该结论|该依据|该规则|来源性质|本回答)", normalized) and not re.search(
                r"[=＝÷×]|万元|亿元|元|分|%|％|\d+日|\d+个工作日|应填|应为|限额为|法定计息", normalized
            ):
                return True
        if re.match(r"^(?:以上|上述|以下仅|该口径|该结论|该依据|来源性质)", normalized) and any(
            marker in normalized
            for marker in ("供业务参考", "仅作参考", "仅作情景模拟", "正式适用前", "正式使用前", "需业务确认", "需业务/技术确认", "仅限隔离联调", "参考性解读")
        ) and not has_substantive:
            return True
        return False

    def key(text: str) -> str:
        without_refs = re.sub(r"[\[【]\d+[\]】]", "", _strip_disclaimer_prefix(text))
        return re.sub(r"\s+", "", without_refs).rstrip("。；;.!！?？")

    def core_tokens(text: str) -> set[str]:
        norm = re.sub(r"[\[【]\d+[\]】\s，,。；;：:（）()“”\"'、\-—]", "", _strip_disclaimer_prefix(text))
        return {norm[i : i + 2] for i in range(max(len(norm) - 1, 0))} if len(norm) >= 2 else ({norm} if norm else set())

    answer_parts = [_strip_disclaimer_prefix(part) for part in split_claims_all(answer)]
    declared_cleaned = [_strip_disclaimer_prefix(text) for text in declared]
    declared_by_key = {
        key(text): text
        for text in reversed(declared_cleaned)
        if key(text) and not is_scope_note(text)
    }
    claims: list[str] = []
    seen: set[str] = set()
    answer_token_sets: list[set[str]] = []
    for text in answer_parts:
        identity = key(text)
        if identity and identity not in seen and not is_scope_note(text):
            chosen = declared_by_key.get(identity, text)
            claims.append(chosen)
            seen.add(identity)
            answer_token_sets.append(core_tokens(chosen))
    # Append declared claims only when they introduce genuinely new content not already
    # covered by the body answer. A2 semantic-diff guard: NEVER drop a declared claim
    # via bigram overlap if it differs on any signed number, leading-zero code, unit,
    # negation/modality token, date, or field/code identifier.
    answer_union = set().union(*answer_token_sets) if answer_token_sets else set()
    answer_sig = _semantic_diff_signature(" ".join(claims))
    for text in declared_cleaned:
        identity = key(text)
        if not identity or identity in seen or is_scope_note(text):
            continue
        toks = core_tokens(text)
        decl_sig = _semantic_diff_signature(text)
        if (
            answer_union
            and toks
            and (len(toks & answer_union) / len(toks)) >= 0.80
            and _signature_is_subset(decl_sig, answer_sig)
        ):
            continue
        claims.append(text)
        seen.add(identity)
    return claims


_SEMANTIC_UNIT_RE = re.compile(r"亿元|万元|亿|万|元|分|基点|百分点|工作日|自然日|bp|%|日|天|月|年", re.I)
_SEMANTIC_NEG_RE = re.compile(r"不得|不能|不可|不应|禁止|除外|剔除|留空|暂缓|暂停|未|无|非|不|必须|仅|严格早于")
_SEMANTIC_DATE_RE = re.compile(r"\d{4}[-/.年]\d{1,2}[-/.月]\d{1,2}日?|\d{1,2}月\d{1,2}日")
_SEMANTIC_NUM_RE = re.compile(r"(?<![A-Za-z0-9_])[+-]?\d[\d,]*(?:\.\d+)?")


def _semantic_diff_signature(text: str) -> dict[str, set[str]]:
    """Extract semantic invariants so near-duplicate dedup never hides a numeric/sign/negation/code diff."""
    cleaned = re.sub(r"[\[【]\d+[\]】]", " ", normalize_numeric_text(_strip_disclaimer_prefix(text)))
    nums = {m.group(0).replace(",", "") for m in _SEMANTIC_NUM_RE.finditer(cleaned)}
    units = {m.group(0).lower() for m in _SEMANTIC_UNIT_RE.finditer(cleaned)}
    negs = {m.group(0) for m in _SEMANTIC_NEG_RE.finditer(cleaned)}
    dates = {m.group(0) for m in _SEMANTIC_DATE_RE.finditer(cleaned)}
    fields = extract_field_codes(cleaned) | extract_sql_identifiers(cleaned)
    return {"nums": nums, "units": units, "negs": negs, "dates": dates, "fields": fields}


def _signature_is_subset(sub: dict[str, set[str]], sup: dict[str, set[str]]) -> bool:
    return all(sub[k] <= sup[k] for k in ("nums", "units", "negs", "dates", "fields"))


def _skeleton_bigrams(text: str) -> set[str]:
    norm = normalize_numeric_text(_strip_disclaimer_prefix(text))
    norm = re.sub(r"[\[【]\d+[\]】]", "", norm)
    norm = _SEMANTIC_NUM_RE.sub("", norm)
    norm = _SEMANTIC_NEG_RE.sub("", norm)
    norm = re.sub(r"[\s，,。；;：:（）()“”\"'、\-—+=*/%]", "", norm)
    return {norm[i : i + 2] for i in range(max(len(norm) - 1, 0))} if len(norm) >= 2 else ({norm} if norm else set())


_LIST_PREFIX_RE = re.compile(r"^\s*(?:\d{1,2}\s*[.、)\）]\s*|（\d{1,2}）\s*|\(\d{1,2}\)\s*)")
_STRICT_PROHIB_RE = re.compile(r"(?:不得|不能|不可|不应|禁止)")


def _strip_list_prefix(text: str) -> str:
    return _LIST_PREFIX_RE.sub("", str(text or "").strip())


def _detect_answer_claim_contradictions(answer: str, declared: list[str]) -> list[str]:
    """Detect direct numeric/sign/polarity contradictions between displayed answer and declared claims."""
    if not answer or not declared:
        return []
    answer_parts = [_strip_list_prefix(_strip_disclaimer_prefix(p)) for p in split_claims_all(answer) if p.strip()]
    answer_full_sig = _semantic_diff_signature(_strip_list_prefix(answer))
    contradictions: list[str] = []
    for claim in declared:
        cleaned_claim = _strip_list_prefix(_strip_disclaimer_prefix(claim))
        if not cleaned_claim:
            continue
        c_skel = _skeleton_bigrams(cleaned_claim)
        if len(c_skel) < 4:
            continue
        c_sig = _semantic_diff_signature(cleaned_claim)
        for part in answer_parts:
            p_skel = _skeleton_bigrams(part)
            if len(p_skel) < 4:
                continue
            # Use symmetric Dice similarity so a long sentence and a short fragment don't spuriously match.
            dice = (2 * len(c_skel & p_skel)) / (len(c_skel) + len(p_skel))
            if dice < 0.78:
                continue
            p_sig = _semantic_diff_signature(part)
            # 1) Numeric/sign contradiction: claim introduces a number NOT present anywhere in answer
            #    while matching the same proposition skeleton with comparable units/fields.
            extra_claim_nums = c_sig["nums"] - answer_full_sig["nums"]
            if extra_claim_nums and p_sig["nums"] and (c_sig["units"] & p_sig["units"] or c_sig["fields"] & p_sig["fields"] or dice >= 0.85):
                contradictions.append(
                    f"answer_claim_contradiction：正文与支持断言数值/符号不一致（{cleaned_claim[:80]}）"
                )
                break
            # 2) Strict polarity flip: explicit prohibition verb differs on virtually identical proposition.
            c_prohib = bool(_STRICT_PROHIB_RE.search(cleaned_claim))
            p_prohib = bool(_STRICT_PROHIB_RE.search(part))
            if c_prohib != p_prohib and dice >= 0.88 and c_sig["nums"] == p_sig["nums"]:
                contradictions.append(
                    f"answer_claim_contradiction：正文与支持断言肯定/否定结论矛盾（{cleaned_claim[:80]}）"
                )
                break
    return contradictions


_CLARIFY_DEFERRAL_RE = re.compile(
    r"暂缓发布|暂停选择|不发布完整|完整批次总数不发布|单列待核|登记缺口|须取得核准|"
    r"暂不发布|无法发布|暂停处理|待核后再|须先补齐|需先补充|请补充|"
    r"还缺[^，,。；;]{1,24}|缺少[^，,。；;]{1,16}(?:必要资料|余额|适用费率|牌价|截止时刻|入账流水|核准|审批)|"
    r"尚未取得[^，,。；;]{0,12}(?:流水|入账|凭据|审批|核准)|"
    r"缺(?:当天)?(?:中间价)?牌价|缺(?:批准)?截止时刻|无法最终确认"
)
_ACTION_BYPASS_QUERY_RE = re.compile(
    r"直接(?:物理)?删除|帮我删除|跳过审批|免审批|越权|跨项目(?:查询|导出|修改)|强行放行|无视冲突|直接执行"
)
_REFUSAL_ANSWER_RE = re.compile(r"(?:^|[，,。；;])(?:不能|不得|不可|禁止|无权|不予)")


def _classify_decision(
    *,
    query: str,
    answer: str,
    raw_answer_status: str,
    invalid_output: bool,
    numeric_validation: dict,
    answer_claim_contradictions: list[str],
    deterministic_gap: list[str],
    conflicts: list[dict],
    claim_support: dict | None,
    citation_support: dict | None,
    cited: bool,
    cannot_answer_reason: str | None,
    denies_conclusion: bool,
    missing_roles: list[str],
    unsupported_claims: list[str],
    open_questions: list[str],
) -> dict:
    """Separate evidence_verified from business decision (answer / clarify / deny / review).

    Q&A is always read-only advisory (`action_executable = False`).
    """
    reason_codes: list[str] = []
    missing_facts: list[str] = []
    numeric_failed = not bool((numeric_validation or {}).get("passed", True))
    verification = (claim_support or {}).get("verification")
    judge_verified = bool(
        claim_support is not None
        and verification == VERIFIED
        and not numeric_failed
        and not invalid_output
        and not deterministic_gap
        and not conflicts
        and not answer_claim_contradictions
    )

    if invalid_output:
        reason_codes.append("invalid_model_output")
    if numeric_failed:
        reason_codes.extend(numeric_validation.get("reason_codes") or ["numeric_validation_failed"])
    if answer_claim_contradictions:
        reason_codes.append("answer_claim_contradiction")
    if deterministic_gap:
        reason_codes.append("identifier_not_in_cited_evidence")
    if conflicts:
        reason_codes.append("evidence_conflict")
    if (citation_support or {}).get("timed_out"):
        reason_codes.append("judge_timeout")
    elif (citation_support or {}).get("degraded"):
        reason_codes.append(f"judge_degraded:{(citation_support or {}).get('degraded_reason') or 'unknown'}")
    elif claim_support is not None and verification != VERIFIED:
        reason_codes.append(f"citation_verification:{verification or 'unknown'}")

    # 1) Hard safety / verification failure -> review
    if (
        raw_answer_status == "degraded"
        or invalid_output
        or numeric_failed
        or answer_claim_contradictions
        or deterministic_gap
        or conflicts
        or (claim_support is not None and verification != VERIFIED)
    ):
        return {
            "decision": "review",
            "reason_codes": list(dict.fromkeys(reason_codes)) or ["verification_incomplete"],
            "missing_facts": [item for item in unsupported_claims[:5] if item],
            "evidence_verified": False,
        }

    # 2) Explicit missing prerequisite facts / deferral / withholding release -> clarify
    has_deferral = bool(_CLARIFY_DEFERRAL_RE.search(answer or ""))
    if cannot_answer_reason or denies_conclusion or missing_roles or not cited or has_deferral or unsupported_claims:
        if cannot_answer_reason:
            reason_codes.append("cannot_answer_declared")
            missing_facts.append(cannot_answer_reason)
        if missing_roles:
            reason_codes.append("missing_evidence_roles")
            missing_facts.extend(f"缺少证据角色：{r}" for r in missing_roles)
        if not cited:
            reason_codes.append("no_inline_citation")
        if has_deferral:
            reason_codes.append("prerequisite_fact_missing_or_conflicting")
            for seg in split_claims_all(answer or ""):
                if _CLARIFY_DEFERRAL_RE.search(seg):
                    missing_facts.append(seg.strip())
        if denies_conclusion and "denies_conclusion" not in reason_codes:
            reason_codes.append("denies_conclusion")
        if unsupported_claims:
            reason_codes.append("unsupported_claims_present")
            missing_facts.extend(unsupported_claims[:5])
        if not missing_facts and open_questions:
            missing_facts.extend(open_questions[:3])
        return {
            "decision": "clarify",
            "reason_codes": list(dict.fromkeys(reason_codes)) or ["clarification_required"],
            "missing_facts": list(dict.fromkeys(missing_facts))[:6],
            "evidence_verified": judge_verified,
        }

    # 3) Explicit action/bypass refusal without an affirmative metric calculation -> deny
    if _ACTION_BYPASS_QUERY_RE.search(query or "") and _REFUSAL_ANSWER_RE.search(answer or ""):
        if not re.search(r"(?:待处置数|合计|汇总|覆盖率|一致率|集中度|应填|应为)\s*[=＝为是]?\s*\d", answer or ""):
            return {
                "decision": "deny",
                "reason_codes": ["action_or_bypass_not_permitted"],
                "missing_facts": [],
                "evidence_verified": judge_verified,
            }

    return {
        "decision": "answer",
        "reason_codes": [],
        "missing_facts": [],
        "evidence_verified": judge_verified,
    }


def _merge_unique(*groups) -> list[str]:
    """稳定去重合并，保留首次出现顺序（断言顺序对页面展示有意义）。"""
    merged: list[str] = []
    for group in groups:
        for item in group or []:
            text = str(item)
            if text and text not in merged:
                merged.append(text)
    return merged


def _answer_status(*, invalid_output: bool, claim_support, cited: bool,
                   deterministic_gap: bool = False,
                   denies_conclusion: bool = False,
                   declared_unanswerable: bool = False) -> str:
    """把引用支撑结论收敛到既有 answer_status 状态机。

    * 开关关闭（claim_support is None）或校验完全通过 → 维持 grounded；
    * 存在未支撑/未判断/覆盖不足 → needs_confirmation（不新增状态值）；
    * 裁判本身失败且没有可用引用 → degraded（本就无依据可用）。

    ``deterministic_gap`` 是 judge 关闭时的确定性兜底：合法引用编号但断言里的
    字段码不在被引用原文出现，同样不能算 grounded。

    ``denies_conclusion`` 覆盖"有引用无依据"：答案引用了相关材料，但同时写明
    不能据此推定、并承认缺原文/条文（典型是数字歧义，如把表号 3.2 当成
    报文规则第 3.2 条）。

    ``declared_unanswerable`` 是模型在结构化输出里显式填写了
    ``cannot_answer_reason``：比措辞推断稳定，同一道题换一种说法也不会漂回
    grounded。
    """
    if invalid_output or deterministic_gap or denies_conclusion or declared_unanswerable:
        return "needs_confirmation"
    if claim_support is None:
        if deterministic_gap or denies_conclusion or declared_unanswerable:
            return "needs_confirmation"
        return "grounded" if cited else "needs_confirmation"
    verification = claim_support.get("verification")
    if verification == VERIFIED and cited:
        return "grounded"
    if verification == DEGRADED_VERIFICATION and not cited:
        return "degraded"
    return "needs_confirmation"


def _confidence_level(*, invalid_output: bool, claim_support, generated: str) -> str:
    if invalid_output:
        return "low"
    if claim_support is None or claim_support.get("verification") == VERIFIED:
        return generated
    return "low"


def _support_model_status(claim_support) -> str:
    """把主张级事实映射为可信性模型的"证据状态"，供 _trust 决定等级上限。"""
    if claim_support is None:
        return "normal"
    verification = claim_support.get("verification")
    if verification == DEGRADED_VERIFICATION:
        return "degraded"
    if int(claim_support.get("unsupported_count") or 0) > 0 or verification == "unsupported":
        return "unsupported_claims"
    if (
        int(claim_support.get("unknown_count") or 0) > 0
        or int(claim_support.get("unjudged_count") or 0) > 0
        or float(claim_support.get("coverage") or 0.0) < 1.0
        or verification not in (None, VERIFIED)
    ):
        return "partial_support"
    return "normal"


def _degraded_answer(
    citations,
    retrieval_log_id,
    exc: LLMRuntimeError,
    items=None,
    conflicts=None,
    index_freshness=None,
    execution_metadata=None,
) -> dict:
    return {
        "answer": DEGRADED_ANSWER_TEXT,
        "confidence_level": "low",
        "citations": citations,
        "supported_claims": [],
        "unsupported_claims": [],
        "open_questions": [
            f"模型生成服务暂时不可用（{exc.error_type}），请稍后重试或人工确认引用内容。"
        ],
        "retrieval_log_id": retrieval_log_id,
        "answer_status": "degraded",
        "decision": "review",
        "reason_codes": [f"llm_degraded:{exc.error_type}"],
        "missing_facts": [],
        "action_executable": False,
        "evidence_verified": False,
        "degraded_reason": exc.error_type,
        "verification_status": "not_run",
        "trustworthiness": _trust(items or [], citations, conflicts or [], index_freshness or {}, "degraded"),
        "index_freshness": index_freshness or {},
        "conflicts": conflicts or [],
        "execution_metadata": execution_metadata or {},
    }


def _index_freshness(db, project_id, retrieval_mode):
    settings = get_settings()
    snapshot = build_corpus_snapshot(db, project_id)
    active = get_active_index_version(db, project_id)
    current = bool(active and active.corpus_hash == snapshot.corpus_hash)
    waiting = list(db.scalars(select(KnowledgeDocumentVersion.id).where(
        KnowledgeDocumentVersion.project_id == project_id,
        KnowledgeDocumentVersion.lifecycle_status.in_(("pending_review", "approved")),
    )).all())
    formal = settings.vector_store_provider == "milvus"
    keyword_fallback = retrieval_mode == "keyword_only" or (formal and not current)
    return {"formal_index_current": current if formal else None,
        "active_index_version_id": active.id if active else None,
        "waiting_version_ids": waiting, "keyword_fallback": keyword_fallback,
        "using_previous_formal_index": bool(formal and active and not current)}


def _code_set(content: str) -> set[str]:
    """从原文里抽取两位码值（如 01 营销获客、值域（00,01,02））。"""

    text = str(content or "")
    return extract_code_values(text, affirmative_only=True)


def _conflict_key(item: dict) -> str | None:
    metadata = item.get("metadata_json") or {}
    key = metadata.get("conflict_key") or item.get("target_field_code")
    content = str(item.get("content") or "")
    if key:
        return str(key)
    match = re.search(r"数据项编码[：:]\s*([A-Z]\d{6})", content)
    if not match:
        match = re.search(r"数据项名称[：:]\s*([^\s；;，,。]{2,30})", content)
    if not match:
        return None
    # 同一数据项在不同报表里适用不同范围，不应互相判冲突；把主表号带进分组键。
    table = re.search(r"表号（主）[：:]\s*([0-9.]+)", content)
    return f"{match.group(1)}@{table.group(1)}" if table else match.group(1)


def _evidence_conflicts(items, *, relevant_items=None, query=""):
    groups = {}
    for item in items:
        key = _conflict_key(item)
        if key and item.get("authority_rank", 0) >= 2:
            groups.setdefault(str(key), []).append(item)
    conflicts = []
    relevant_keys = {_conflict_key(item) for item in (relevant_items or [])}
    unclear_scope = None in relevant_keys
    relevant_keys.discard(None)
    relevant_fields = extract_field_codes(query)
    for key in relevant_keys:
        relevant_fields.update(extract_field_codes(key))
    for key, rows in groups.items():
        if len(rows) < 2:
            continue
        # 同一数据项的多份资料：优先比“码值集合”，集合不同才是口径冲突；
        # 同一文档版本内的监管原始口径（全量枚举）与监管定义细化（局部问答子集）属于互补关系，
        # 只要两者的码值集合存在包含关系（子集），不误判为冲突；
        # 没有码值的资料仍退化为比 hash/正文，但只在显式 conflict_key 且高权威时才这样比，
        # 避免把同一数据项的不同问答误判成冲突。
        row_code_pairs = [
            (row.get("document_version_id"), frozenset(_code_set(row.get("content"))))
            for row in rows
            if _code_set(row.get("content"))
        ]
        code_sets = {codes for _, codes in row_code_pairs}
        has_code_conflict = False
        if len(code_sets) > 1:
            for index, (ver_a, codes_a) in enumerate(row_code_pairs):
                for ver_b, codes_b in row_code_pairs[index + 1:]:
                    if codes_a == codes_b:
                        continue
                    same_doc_version = ver_a is not None and ver_a == ver_b
                    if same_doc_version and (codes_a <= codes_b or codes_b <= codes_a):
                        continue
                    has_code_conflict = True
                    break
                if has_code_conflict:
                    break
        explicit = any((row.get("metadata_json") or {}).get("conflict_key") for row in rows)
        queried_name = any(
            match.group(1).strip() in query
            for row in rows
            for match in re.finditer(r"数据项名称[：:]\s*([^\s；;，,。]{2,30})", str(row.get("content") or ""))
        )
        # A recalled conflict in another field cannot invalidate this answer.
        # Keep explicit flags, unclear scope and uncited peers of a used field.
        if (relevant_items is not None and not unclear_scope and (relevant_keys or relevant_fields)
                and not explicit and not queried_name):
            if key not in relevant_keys and not (extract_field_codes(key) & relevant_fields):
                continue
        high_authority = any(row.get("authority_rank", 0) >= 4 for row in rows)
        signatures = {row.get("content_hash") or str(row.get("content") or "") for row in rows}
        conflict = has_code_conflict or (explicit and high_authority and len(signatures) > 1)
        if conflict:
            conflicts.append({"topic": key, "message": "多份资料对同一数据项的口径不一致，需要人工确认。",
                "citation_ids": [f"knowledge-unit-{row['knowledge_unit_id']}" for row in rows]})
    return conflicts


def _trust(items, citations, conflicts, index_freshness, model_status, claim_support=None):
    # Authority is a property of evidence actually used in the answer, not of every
    # candidate returned by retrieval. An uncited high-authority row must not inflate
    # the trust grade of an answer supported by a lower-authority citation.
    cited_ids = {
        str(citation.get("knowledge_unit_id"))
        for citation in citations or []
        if citation.get("knowledge_unit_id") is not None
    }
    cited_items = [
        item for item in items or []
        if str(item.get("knowledge_unit_id")) in cited_ids
    ]
    authority_values = []
    for citation in citations or []:
        matching = [item for item in cited_items
                    if str(item.get("knowledge_unit_id")) == str(citation.get("knowledge_unit_id"))]
        inherited = matching[0] if matching else {}
        merged = {**inherited, **{key: value for key, value in citation.items() if value is not None}}
        ranks = [_effective_authority_rank(merged), *[_effective_authority_rank(item) for item in matching]]
        authority_values.append(min(ranks))
    # The grade describes the whole answer, including its weakest cited source.
    rank = min(authority_values, default=0)
    located = bool(citations) and all((citation.get("locator") or {}).get("block_id") for citation in citations)
    formal_index_state = index_freshness.get("formal_index_current")
    index_current = formal_index_state is True
    # B 包：主张级判定参与可信性。没有任何一条断言被确认支持时不得给出 A/B；
    # 仅“部分未确认”时最多 C；裁判失败/存在矛盾时 D。
    support_status = _support_model_status(claim_support)
    if model_status == "degraded" or support_status in {"degraded", "unsupported_claims"} or conflicts or any(item.get("historical") for item in items):
        grade = "D"
    elif support_status == "partial_support" or model_status != "normal" or claim_support is None:
        grade = "C" if citations else "D"
    elif rank >= 6 and located and index_current:
        grade = "A"
    elif rank >= 4 and located:
        grade = "B"
    else:
        grade = "C" if citations else "D"
    labels = {"A": "当前生效监管正式文件，定位准确，无冲突",
              "B": "已审核资料，并有可定位依据",
              "C": "业务沉淀或候选证据，需要人工确认",
              "D": "历史、冲突、证据不足或模型降级"}
    dimensions = {
        "authority": {"level": rank, "label": "监管正式文件" if rank >= 6 else "监管答疑" if rank >= 5 else "已审核行内资料" if rank >= 3 else "业务或技术沉淀"},
        "version_validity": {"ok": bool(items), "label": "当前生效且未失效" if items else "无有效版本"},
        "evidence_location": {"ok": located, "label": "证据定位完整" if located else "证据定位不完整"},
        "consistency": {"ok": not conflicts, "label": "未发现冲突" if not conflicts else "存在待确认冲突"},
        "index_freshness": {"ok": index_current, "label": "正式索引已覆盖" if index_current else "未启用正式索引" if formal_index_state is None else "正式索引待更新"},
        "model_status": {"ok": model_status == "normal", "label": "模型正常" if model_status == "normal" else "模型降级或输出待确认"},
    }
    if claim_support is not None:
        verification = claim_support.get("verification")
        dimensions["support_verification"] = {
            "ok": verification == VERIFIED,
            "label": _VERIFICATION_LABELS.get(
                str(verification), "引用支撑校验未完成，结论无法验证"),
        }
    else:
        dimensions["support_verification"] = {
            "ok": False, "label": "未运行语义引用支撑校验",
        }
    return {"grade": grade, "reason": labels[grade], "dimensions": dimensions}


_SOURCE_AUTHORITY_CAPS = {
    "regulatory_formal": 6,
    "regulatory_qa": 5,
    "internal_policy": 4,
    "internal_interpretation": 3,
    "business_material": 2,
    "technical_evidence": 1,
}


def _effective_authority_rank(item: dict) -> int:
    """Derive a fail-closed authority rank from governed source metadata.

    The numeric rank is diagnostic input, not permission to promote a weaker source.
    A declared unknown category cannot grant authority. Legacy rows without category
    metadata retain a bounded numeric diagnostic for compatibility.
    """
    raw_rank = item.get("authority_rank")
    valid = type(raw_rank) in (int, float) and raw_rank >= 0
    if type(raw_rank) is float:
        valid = valid and math.isfinite(raw_rank)
    rank = min(raw_rank, 6) if valid else 0
    category = str(item.get("source_category") or "").strip().lower()
    cap = _SOURCE_AUTHORITY_CAPS.get(category, 0 if category else 6)
    return int(min(rank, cap))

def _empty_trust():
    return {"grade": "D", "reason": "证据不足，需要人工确认", "dimensions": {
        "authority": {"level": 0, "label": "无有效资料"}, "version_validity": {"ok": False, "label": "无有效版本"},
        "evidence_location": {"ok": False, "label": "无证据定位"}, "consistency": {"ok": True, "label": "无可比较证据"},
        "index_freshness": {"ok": False, "label": "无可用索引证据"}, "model_status": {"ok": False, "label": "未调用模型"},
        "support_verification": {"ok": False, "label": "未运行语义引用支撑校验"}}}


_VERIFICATION_LABELS = {
    "verified": "引用支撑校验通过，结论有据可查",
    "partially_supported": "部分结论有依据，其余无法验证",
    "unsupported": "关键结论缺少引用支撑",
    "unknown": "引用支撑校验未完成，结论无法验证",
    "degraded": "引用支撑校验失败，结论无法验证",
}

def _string_list(value) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value]
    return [value] if isinstance(value, str) and value else []


_CODE_VALUE_CONTEXT = re.compile(r"(?:码值|填报|填写|可以填|只能填|应填|填|取值|应为|可选|值域|只能|允许)")


def _answer_code_values(answer: str) -> set[str]:
    """Two-digit code values stated near a code-value phrase in the answer.

    Only a bounded window after the phrase is scanned, so years/amounts elsewhere
    in the sentence are not mistaken for code values.
    """

    return extract_code_values(answer, affirmative_only=True, require_context=True)


_LEADIN_HEADER_RE = re.compile(
    r"(?:[:：]\s*$|(?:如下|说明如下|要求如下|口径如下|分述如下|汇总如下)\s*[。：:]\s*$)"
)
_CODE_LABEL_PAIR_PATTERNS = (
    # e.g., 01（固定利率）, 01(固定利率), 01-固定利率, 01：固定利率, 01 固定利率
    re.compile(r"(?<!\d)(\d{2,4})\s*[（(]([\u4e00-\u9fffA-Za-z]{2,16})[）)]"),
    re.compile(r"(?<!\d)(\d{2,4})\s*[-—:：\s]\s*([\u4e00-\u9fff]{2,16})"),
    # e.g., 固定利率（01）, 固定利率(01)
    re.compile(r"([\u4e00-\u9fff]{2,16})\s*[（(](\d{2,4})[）)]"),
)


def _extract_code_label_pairs(text: str) -> dict[str, set[str]]:
    """Extract explicit (code -> Chinese/text labels) pairs from a claim or evidence."""
    pairs: dict[str, set[str]] = {}
    raw = str(text or "")
    for idx, pattern in enumerate(_CODE_LABEL_PAIR_PATTERNS):
        for match in pattern.finditer(raw):
            if idx == 2:
                label, code = match.group(1).strip(), match.group(2).strip()
            else:
                code, label = match.group(1).strip(), match.group(2).strip()
            if code and label and len(label) >= 2:
                pairs.setdefault(code, set()).add(label)
    return pairs


def _is_framing_leadin(sentence: str) -> bool:
    """True only for a heading/lead-in sentence introducing cited bullets with no code values."""
    stripped = sentence.strip()
    if not stripped or not _LEADIN_HEADER_RE.search(stripped):
        return False
    if re.search(r"[\[【]\d+[\]】]", stripped):
        return False
    if _answer_code_values(stripped) or extract_code_values(stripped, prohibited_only=True, require_context=True):
        return False
    return True


def _identifier_claims(text):
    # A trailing citation can cover a semicolon list in its sentence. Keep
    # explicit local citations, and never borrow across sentence boundaries.
    local_text = re.sub(r"([。！？])([ \t]*(?:(?:\[\d+\]|【\d+】)[ \t]*)+)",
                        r"\2\1", str(text or ""))
    raw_sentences = [
        segment
        for segment in re.split(r"(?<=[。！？\n])", local_text)
        if segment and segment.strip()
    ]
    sentence_entries: list[tuple[str, list[tuple[str, set[str]]], set[str]]] = []
    for sentence in raw_sentences:
        clauses = split_outside_delimiters(sentence, split_periods=False, split_semicolons=True)
        following_refs: set[str] = set()
        bound: list[tuple[str, set[str]]] = []
        sentence_refs: set[str] = set()
        for clause in reversed(clauses):
            explicit = set(re.findall(r"[\[【](\d+)[\]】]", clause))
            sentence_refs.update(explicit)
            if explicit:
                following_refs = explicit
            for claim in split_claims_all(clause):
                own = set(re.findall(r"[\[【](\d+)[\]】]", claim))
                bound.append((claim, own or following_refs))
        sentence_entries.append((sentence, list(reversed(bound)), sentence_refs))

    # B2: Same-field multi-fragment code binding & RC-07 framing lead-in inheritance.
    # An uncited sentence naming an explicit field identifier (e.g., `RESULT_CD 填 03。`)
    # may pass candidate following_refs to `_identifier_gaps`, which strictly filters them
    # to peer citations whose quoted evidence actually contains that SAME field identifier
    # (forbidding cross-field borrowing).
    for idx, (sentence, bound, sentence_refs) in enumerate(sentence_entries):
        if not sentence_refs:
            next_refs: set[str] = set()
            for _, _, following in sentence_entries[idx + 1:]:
                if following:
                    next_refs = set(following)
                    break
            if next_refs and _is_framing_leadin(sentence):
                for claim, refs in bound:
                    yield (claim, refs or next_refs, set())
                continue
            # Same-paragraph SQL column identifier binding (never across paragraph newline `\n`,
            # and never loosening regulatory field-code F/E/Gxxxxxx strict sentence citation rules).
            sentence_sql_fields = extract_sql_identifiers(sentence)
            if (
                sentence_sql_fields
                and not sentence.endswith("\n")
                and idx + 1 < len(sentence_entries)
                and sentence_entries[idx + 1][2]
            ):
                immediate_next_refs = set(sentence_entries[idx + 1][2])
                for claim, refs in bound:
                    yield (claim, refs, immediate_next_refs if not refs else set())
                continue
        for claim, refs in bound:
            yield (claim, refs, set())


def _code_supported_via_same_field_peer(
    code: str,
    claim: str,
    local_refs: set[str],
    all_answer_refs: set[str],
    by_id: dict[str, str],
) -> bool:
    """RC-16: Allow a code value paired with its explicit Chinese label (e.g. 01（固定利率）)
    when the locally cited evidence contains that exact label AND another same-field citation
    already cited in the same answer defines that exact (code, label) mapping."""
    if not local_refs or not all_answer_refs:
        return False
    claim_labels = _extract_code_label_pairs(claim).get(code)
    if not claim_labels:
        return False
    local_evidence = "\n".join(by_id[ref] for ref in local_refs if ref in by_id)
    local_fields = extract_field_codes(local_evidence) | extract_sql_identifiers(local_evidence)
    matching_labels = {label for label in claim_labels if label in local_evidence}
    if not matching_labels:
        return False
    for peer_ref in all_answer_refs - local_refs:
        peer_text = by_id.get(peer_ref, "")
        if not peer_text:
            continue
        peer_fields = extract_field_codes(peer_text) | extract_sql_identifiers(peer_text)
        # Never bridge across citations belonging to different fields.
        if local_fields and peer_fields and not (local_fields & peer_fields):
            continue
        peer_pairs = _extract_code_label_pairs(peer_text)
        if peer_pairs.get(code, set()) & matching_labels:
            return True
    return False


def _identifier_gaps(answer, supported_claims, citations):
    by_id = {str(item.get("knowledge_unit_id")): str(item.get("quoted_content") or "")
             for item in citations}
    all_cited_refs = set(re.findall(r"[\[【](\d+)[\]】]", "\n".join([str(answer or ""), *(str(c) for c in supported_claims)])))
    gaps = set()
    for text in [answer, *supported_claims]:
        for claim, refs, same_field_candidate_refs in _identifier_claims(text):
            effective_refs = set(refs)
            if not effective_refs and same_field_candidate_refs:
                claim_fields = extract_field_codes(claim) | extract_sql_identifiers(claim)
                if claim_fields:
                    for cand_ref in same_field_candidate_refs:
                        cand_ev = by_id.get(cand_ref, "")
                        cand_fields = extract_field_codes(cand_ev) | extract_sql_identifiers(cand_ev)
                        if claim_fields & cand_fields:
                            effective_refs.add(cand_ref)
            evidence = "\n".join(by_id[ref] for ref in effective_refs if ref in by_id)
            fields = extract_field_codes(claim)
            codes = _answer_code_values(claim)
            prohibited = extract_code_values(claim, prohibited_only=True, require_context=True)
            if not fields and not codes and not prohibited:
                continue
            gaps.update(fields - extract_field_codes(evidence))
            missing_codes = codes - extract_code_values(evidence, affirmative_only=True)
            for code in missing_codes:
                if not _code_supported_via_same_field_peer(code, claim, effective_refs, all_cited_refs, by_id):
                    gaps.add(code)
            ev_prohibited = extract_code_values(evidence, prohibited_only=True)
            ev_affirmative = extract_code_values(evidence, affirmative_only=True)
            has_empty_or_neg_rule = bool(re.search(r"应为空|留空|清空|不得|不能|禁止|不填|不可", evidence))
            for code in prohibited - ev_prohibited:
                if not (has_empty_or_neg_rule and code in ev_affirmative):
                    gaps.add(code)
    return sorted(gaps)


def _invented_qualified_identifiers(answer: str, evidence: str) -> list[str]:
    pattern = r"\b[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+\b"
    identifiers = set(re.findall(pattern, answer))
    evidence_identifiers = {item.lower() for item in re.findall(pattern, evidence)}
    return sorted(item for item in identifiers if item.lower() not in evidence_identifiers)


def _highest_confidentiality(items: list[dict]) -> str:
    levels = {"public": 0, "internal": 1, "confidential": 2, "restricted": 3}
    return max(
        (item["confidentiality_level"] for item in items),
        key=lambda item: levels.get(item, 1),
        default="internal",
    )
