"""面向脱敏业务材料的 RAG 准确率评测契约与计分。

该模块只处理两类输入：

* ``dataset`` 保存问题、预期证据、答案要点和独立标注信息；
* ``observations`` 保存一次检索/回答回放的实际结果。

检索指标可以在回答降级时继续计算。回答正确率必须有人工判定，
并且降级、失败、待确认结果不计为正确。没有有效分母的指标返回 ``None``。
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from collections import Counter
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

SCHEMA_VERSION = "business-accuracy-v1"
MIN_CASES = 60
MIN_CASES_PER_CATEGORY = 20
CATEGORIES = (
    "regulatory_clause",
    "field_definition",
    "metric_definition",
)
OBSERVATION_STATUSES = (
    "grounded",
    "needs_confirmation",
    "degraded",
    "failed",
    "retrieval_only",
)
ANNOTATION_STATUSES = (
    "draft",
    "in_review",
    "accepted",
    "disputed",
    "rejected",
)
NON_ANSWER_STATUSES = {"needs_confirmation", "degraded", "failed"}


class BusinessAccuracyError(ValueError):
    """业务准确率数据不符合契约。"""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise BusinessAccuracyError(message)


def _text(value: Any, field: str, *, required: bool = False) -> str:
    _require(value is None or isinstance(value, str), f"{field} 必须是字符串")
    result = (value or "").strip()
    if required:
        _require(bool(result), f"{field} 不能为空")
    return result


def _string_list(value: Any, field: str, *, required: bool = False) -> list[str]:
    _require(isinstance(value, list), f"{field} 必须是数组")
    result = [_text(item, f"{field}[]", required=True) for item in value]
    if required:
        _require(bool(result), f"{field} 不能为空")
    _require(len(result) == len(set(result)), f"{field} 不能有重复项")
    return result


def _iso_date(value: Any, field: str, *, required: bool = False) -> str:
    result = _text(value, field, required=required)
    if not result:
        return result
    try:
        date.fromisoformat(result)
    except ValueError as exc:
        raise BusinessAccuracyError(f"{field} 必须是 YYYY-MM-DD") from exc
    return result


def _ratio(numerator: int, denominator: int, name: str) -> dict[str, Any]:
    if denominator <= 0:
        return {
            "metric": name,
            "numerator": numerator,
            "denominator": 0,
            "ratio": None,
        }
    _require(0 <= numerator <= denominator, f"{name} 分子必须位于 0 和分母之间")
    return {
        "metric": name,
        "numerator": numerator,
        "denominator": denominator,
        "ratio": round(numerator / denominator, 4),
    }


def _dataset_hash(cases: Sequence[Mapping[str, Any]]) -> str:
    payload = json.dumps(list(cases), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class EvidenceLabel:
    evidence_id: str
    source_id: str = ""
    locator: str = ""


@dataclass(frozen=True)
class BusinessCase:
    case_id: str
    project_key: str
    category: str
    query: str
    expected_evidence: tuple[EvidenceLabel, ...]
    expected_answer_points: tuple[str, ...]
    required_citations: tuple[str, ...]
    annotation: Mapping[str, Any]

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any], index: int) -> "BusinessCase":
        case_id = _text(raw.get("case_id"), f"cases[{index}].case_id", required=True)
        project_key = _text(raw.get("project_key"), f"case {case_id}.project_key", required=True)
        category = _text(raw.get("category"), f"case {case_id}.category", required=True)
        _require(category in CATEGORIES, f"case {case_id}.category 不支持: {category!r}")
        query = _text(raw.get("query"), f"case {case_id}.query", required=True)

        raw_evidence = raw.get("expected_evidence")
        _require(isinstance(raw_evidence, list) and raw_evidence, f"case {case_id} 必须有 expected_evidence")
        evidence: list[EvidenceLabel] = []
        evidence_ids: set[str] = set()
        for evidence_index, item in enumerate(raw_evidence):
            _require(isinstance(item, Mapping), f"case {case_id}.expected_evidence[{evidence_index}] 必须是对象")
            evidence_id = _text(
                item.get("evidence_id"),
                f"case {case_id}.expected_evidence[{evidence_index}].evidence_id",
                required=True,
            )
            _require(evidence_id not in evidence_ids, f"case {case_id} expected_evidence 有重复 evidence_id")
            evidence_ids.add(evidence_id)
            evidence.append(EvidenceLabel(
                evidence_id=evidence_id,
                source_id=_text(item.get("source_id"), f"case {case_id} evidence.source_id", required=True),
                locator=_text(item.get("locator"), f"case {case_id} evidence.locator", required=True),
            ))

        expected_answer_points = tuple(_string_list(
            raw.get("expected_answer_points"),
            f"case {case_id}.expected_answer_points",
            required=True,
        ))
        required_citations = tuple(_string_list(
            raw.get("required_citations"),
            f"case {case_id}.required_citations",
            required=True,
        ))
        _require(
            set(required_citations).issubset(evidence_ids),
            f"case {case_id}.required_citations 必须来自 expected_evidence",
        )
        annotation = raw.get("annotation")
        _require(isinstance(annotation, Mapping), f"case {case_id}.annotation 必须是对象")
        return cls(
            case_id=case_id,
            project_key=project_key,
            category=category,
            query=query,
            expected_evidence=tuple(evidence),
            expected_answer_points=expected_answer_points,
            required_citations=required_citations,
            annotation=dict(annotation),
        )


def _validate_annotation(case: BusinessCase, *, dataset_label_status: str) -> None:
    annotation = case.annotation
    status = _text(annotation.get("status"), f"case {case.case_id}.annotation.status", required=True)
    _require(status in ANNOTATION_STATUSES, f"case {case.case_id}.annotation.status 不支持: {status!r}")
    if status == "disputed":
        _require(
            _text(annotation.get("dispute_note"), f"case {case.case_id}.annotation.dispute_note"),
            f"case {case.case_id} disputed 必须填写 dispute_note",
        )
    if dataset_label_status != "business_verified":
        return
    for field in ("case_author", "expected_author", "reviewer_id", "basis"):
        _text(annotation.get(field), f"case {case.case_id}.annotation.{field}", required=True)
    _iso_date(annotation.get("reviewed_at"), f"case {case.case_id}.annotation.reviewed_at", required=True)
    _require(
        annotation["reviewer_id"] not in {annotation["case_author"], annotation["expected_author"]},
        f"case {case.case_id} reviewer_id 必须独立于作者和预期答案作者",
    )
    _require(status == "accepted", f"case {case.case_id} business_verified 必须使用 accepted 标注")


def load_dataset(payload: Mapping[str, Any]) -> tuple[list[BusinessCase], dict[str, Any]]:
    """校验并加载业务准确率数据集。"""

    _require(isinstance(payload, Mapping), "数据集顶层必须是对象")
    _require(payload.get("schema") == SCHEMA_VERSION, "业务准确率 schema 版本不匹配")
    dataset_version = _text(payload.get("dataset_version"), "dataset_version", required=True)
    label_status = _text(payload.get("label_status"), "label_status", required=True)
    _require(
        label_status in {"business_unverified", "business_verified"},
        "label_status 必须是 business_unverified 或 business_verified",
    )
    raw_cases = payload.get("cases")
    _require(isinstance(raw_cases, list), "cases 必须是数组")
    cases = [BusinessCase.from_mapping(raw, index) for index, raw in enumerate(raw_cases)]
    ids = [case.case_id for case in cases]
    _require(len(ids) == len(set(ids)), "case_id 不能重复")

    raw_sources = payload.get("source_materials")
    _require(isinstance(raw_sources, list) and raw_sources, "source_materials 必须是非空数组")
    source_ids: set[str] = set()
    for index, raw_source in enumerate(raw_sources):
        _require(isinstance(raw_source, Mapping), f"source_materials[{index}] 必须是对象")
        source_id = _text(raw_source.get("source_id"), f"source_materials[{index}].source_id", required=True)
        _require(source_id not in source_ids, f"source_materials source_id 重复: {source_id}")
        allowed_scopes = {"project", "institution", "global"}
        scope = _text(raw_source.get("scope"), f"source_materials[{index}].scope", required=True)
        _require(scope in allowed_scopes, f"source_materials[{index}].scope 不支持: {scope!r}")
        _text(raw_source.get("title"), f"source_materials[{index}].title", required=True)
        source_ids.add(source_id)
    for case in cases:
        _validate_annotation(case, dataset_label_status=label_status)
        for evidence in case.expected_evidence:
            _require(
                evidence.source_id in source_ids,
                f"case {case.case_id} evidence {evidence.evidence_id} 引用了未登记 source_id",
            )

    category_counts = Counter(case.category for case in cases)
    if label_status == "business_verified":
        _require(len(cases) >= MIN_CASES, f"business_verified 至少需要 {MIN_CASES} 道题")
        for category in CATEGORIES:
            _require(
                category_counts[category] >= MIN_CASES_PER_CATEGORY,
                f"business_verified 的 {category} 至少需要 {MIN_CASES_PER_CATEGORY} 道题",
            )
    meta = {
        "schema": SCHEMA_VERSION,
        "dataset_version": dataset_version,
        "label_status": label_status,
        "case_count": len(cases),
        "dataset_sha256": _dataset_hash(raw_cases),
        "source_materials": [dict(item) for item in raw_sources],
        "category_counts": dict(sorted(category_counts.items())),
    }
    return cases, meta


def _observation_status(raw: Mapping[str, Any], case_id: str) -> str:
    status = _text(raw.get("status"), f"observation {case_id}.status", required=True)
    _require(status in OBSERVATION_STATUSES, f"observation {case_id}.status 不支持: {status!r}")
    return status


def _retrieved_ids(raw: Mapping[str, Any], case_id: str) -> list[str]:
    values = _string_list(raw.get("retrieved_evidence_ids"), f"observation {case_id}.retrieved_evidence_ids")
    return values


def _citation_results(raw: Mapping[str, Any], case_id: str) -> dict[str, bool]:
    values = raw.get("citations")
    _require(isinstance(values, list), f"observation {case_id}.citations 必须是数组")
    result: dict[str, bool] = {}
    for index, item in enumerate(values):
        _require(isinstance(item, Mapping), f"observation {case_id}.citations[{index}] 必须是对象")
        evidence_id = _text(item.get("evidence_id"), f"observation {case_id}.citations[{index}].evidence_id", required=True)
        _require(evidence_id not in result, f"observation {case_id}.citations 有重复 evidence_id")
        _require(isinstance(item.get("supported"), bool), f"observation {case_id}.citations[{index}].supported 必须是布尔值")
        result[evidence_id] = item["supported"]
    return result


def _answer_correct(raw: Mapping[str, Any], case_id: str) -> bool | None:
    value = raw.get("answer_correct")
    if value is None:
        return None
    _require(isinstance(value, bool), f"observation {case_id}.answer_correct 必须是布尔值")
    review = raw.get("answer_review")
    _require(isinstance(review, Mapping), f"observation {case_id}.answer_review 必须是对象")
    for field in ("reviewer_id", "reviewed_at", "basis"):
        _text(review.get(field), f"observation {case_id}.answer_review.{field}", required=True)
    _iso_date(review.get("reviewed_at"), f"observation {case_id}.answer_review.reviewed_at", required=True)
    return value


def evaluate(
    cases: Sequence[BusinessCase],
    observations: Mapping[str, Mapping[str, Any]],
    *,
    meta: Mapping[str, Any] | None = None,
    thresholds: Mapping[str, float] | None = None,
) -> dict[str, Any]:
    """计算首轮四项指标，并明确样本状态和未执行用例。"""

    meta = dict(meta or {})
    thresholds = {
        "top5_recall": 0.90,
        "top1_hit_rate": 0.70,
        "citation_support_rate": 0.90,
        "answer_correctness": 0.85,
        **dict(thresholds or {}),
    }
    case_ids = {case.case_id for case in cases}
    unknown_observation_ids = sorted(set(observations) - case_ids)
    _require(
        not unknown_observation_ids,
        "observations 包含数据集外 case_id: " + ", ".join(unknown_observation_ids),
    )
    details: list[dict[str, Any]] = []

    for case in cases:
        raw = observations.get(case.case_id)
        if raw is None:
            details.append({
                "case_id": case.case_id,
                "category": case.category,
                "project_key": case.project_key,
                "status": "not_run",
            })
            continue
        _require(isinstance(raw, Mapping), f"observation {case.case_id} 必须是对象")
        status = _observation_status(raw, case.case_id)
        retrieved = _retrieved_ids(raw, case.case_id)
        expected_ids = {item.evidence_id for item in case.expected_evidence}
        retrieved_top5 = set(retrieved[:5])
        recall_hits = len(retrieved_top5 & expected_ids)

        citations = _citation_results(raw, case.case_id)
        citation_hits = sum(1 for citation_id in case.required_citations if citations.get(citation_id) is True)

        answer_correct = _answer_correct(raw, case.case_id)
        answer_label_available = answer_correct is not None
        answer_attempted = status != "retrieval_only"
        answer_scored = status in NON_ANSWER_STATUSES or (
            status == "grounded" and answer_label_available
        )
        answer_score = int(
            status not in NON_ANSWER_STATUSES
            and answer_correct is True
        )

        details.append({
            "case_id": case.case_id,
            "category": case.category,
            "project_key": case.project_key,
            "status": status,
            "retrieved_evidence_ids": retrieved,
            "expected_evidence_ids": sorted(expected_ids),
            "expected_evidence_count": len(expected_ids),
            "top5_recall_hits": recall_hits,
            "top5_recall": round(recall_hits / len(expected_ids), 4),
            "top1_hit": bool(retrieved and retrieved[0] in expected_ids),
            "required_citation_count": len(case.required_citations),
            "citation_support_hits": citation_hits,
            "citation_support": _ratio(
                citation_hits,
                len(case.required_citations),
                "case_citation_support",
            ),
            "answer_label_available": answer_label_available,
            "answer_attempted": answer_attempted,
            "answer_scored": answer_scored,
            "answer_correct": bool(answer_score),
        })

    def summarize(subset: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        observed = [item for item in subset if item["status"] != "not_run"]
        recall_hits = sum(int(item["top5_recall_hits"]) for item in observed)
        recall_total = sum(int(item["expected_evidence_count"]) for item in observed)
        top1_hits = sum(1 for item in observed if item["top1_hit"])
        answer_attempted_items = [item for item in observed if item["answer_attempted"]]
        citation_hits = sum(int(item["citation_support_hits"]) for item in answer_attempted_items)
        citation_total = sum(int(item["required_citation_count"]) for item in answer_attempted_items)
        answer_items = [item for item in observed if item["answer_scored"]]
        answer_hits = sum(1 for item in answer_items if item["answer_correct"])
        needs_confirmation_hits = sum(
            1 for item in answer_attempted_items if item["status"] == "needs_confirmation"
        )
        status_counts = Counter(item["status"] for item in subset)
        return {
            "case_count": len(subset),
            "observed_case_count": len(observed),
            "answer_attempted_count": len(answer_attempted_items),
            "answer_scored_count": len(answer_items),
            "retrieval_only_count": status_counts.get("retrieval_only", 0),
            "unscored_grounded_count": sum(
                1 for item in observed if item["status"] == "grounded" and not item["answer_scored"]
            ),
            "status_counts": dict(sorted(status_counts.items())),
            "metrics": {
                "top5_recall": _ratio(recall_hits, recall_total, "top5_recall"),
                "top1_hit_rate": _ratio(top1_hits, len(observed), "top1_hit_rate"),
                "citation_support_rate": _ratio(citation_hits, citation_total, "citation_support_rate"),
                "answer_correctness": _ratio(answer_hits, len(answer_items), "answer_correctness"),
            },
            "needs_confirmation_rate": _ratio(
                needs_confirmation_hits, len(answer_attempted_items), "needs_confirmation_rate"
            ),
            "answer_execution_coverage": _ratio(
                len(answer_attempted_items), len(subset), "answer_execution_coverage"
            ),
            "answer_scoring_coverage": _ratio(
                len(answer_items), len(answer_attempted_items), "answer_scoring_coverage"
            ),
        }

    # G02: 校验同一批次的模型、提示词、数据集与索引版本一致性，防止续跑串批。
    # 多项目评测集中，index_version 属于项目级属性，应按 project_key 分别校验一致性，
    # 既允许多项目各自持有独立索引版本，又严防同一项目在批次中途漂移。
    global_provenance_keys = ("dataset_sha256", "model_name", "prompt_version")
    observed_provenance: dict[str, set[str]] = {
        **{key: set() for key in global_provenance_keys},
        "index_version": set(),
    }
    index_versions_by_project: dict[str, set[str]] = {}
    for case in cases:
        raw = observations.get(case.case_id)
        if not isinstance(raw, Mapping):
            continue
        prov = raw.get("run_provenance")
        if isinstance(prov, Mapping):
            for key in global_provenance_keys:
                val = prov.get(key)
                if val is not None and str(val).strip():
                    observed_provenance[key].add(str(val).strip())
            idx_val = prov.get("index_version")
            if idx_val is not None and str(idx_val).strip():
                idx_str = str(idx_val).strip()
                observed_provenance["index_version"].add(idx_str)
                index_versions_by_project.setdefault(case.project_key, set()).add(idx_str)
    batch_provenance_conflicts: list[str] = []
    for key in global_provenance_keys:
        values = observed_provenance[key]
        if len(values) > 1:
            batch_provenance_conflicts.append(f"{key} 不一致: {sorted(values)}")
    for project_key, idx_values in sorted(index_versions_by_project.items()):
        if len(idx_values) > 1:
            batch_provenance_conflicts.append(
                f"index_version[{project_key}] 不一致: {sorted(idx_values)}"
            )
    if (
        meta.get("dataset_sha256")
        and observed_provenance["dataset_sha256"]
        and observed_provenance["dataset_sha256"] != {str(meta["dataset_sha256"])}
    ):
        batch_provenance_conflicts.append("dataset_sha256 与当前数据集不匹配")
    batch_provenance_consistent = len(batch_provenance_conflicts) == 0

    summary = summarize(details)
    by_category = {
        category: summarize([item for item in details if item["category"] == category])
        for category in CATEGORIES
        if any(item["category"] == category for item in details)
    }
    threshold_results = {
        name: {
            "threshold": threshold,
            "ratio": summary["metrics"][name]["ratio"],
            "passed": summary["metrics"][name]["ratio"] is not None
            and summary["metrics"][name]["ratio"] >= threshold,
        }
        for name, threshold in thresholds.items()
    }
    complete_run = len(cases) > 0 and summary["observed_case_count"] == len(cases)
    all_cases_answered = (
        len(cases) > 0
        and summary["answer_execution_coverage"]["ratio"] == 1.0
        and summary["retrieval_only_count"] == 0
    )
    scored_answers = summary["answer_scoring_coverage"]["ratio"] == 1.0
    retrieval_thresholds_passed = all(
        threshold_results[name]["passed"]
        for name in ("top5_recall", "top1_hit_rate")
        if name in threshold_results
    )
    qa_thresholds_passed = all(
        threshold_results[name]["passed"]
        for name in ("citation_support_rate", "answer_correctness")
        if name in threshold_results
    )
    acceptance_gates = {
        "business_verified_labels": meta.get("label_status") == "business_verified",
        "all_cases_executed": complete_run,
        "all_cases_answered": all_cases_answered,
        "all_answers_scored": scored_answers,
        "batch_provenance_consistent": batch_provenance_consistent,
        "all_metric_thresholds_passed": all(
            item["passed"] for item in threshold_results.values()
        ),
    }
    retrieval_evaluation = {
        "observed_case_count": summary["observed_case_count"],
        "case_count": len(cases),
        "all_cases_executed": complete_run,
        "metrics": {
            "top5_recall": summary["metrics"]["top5_recall"],
            "top1_hit_rate": summary["metrics"]["top1_hit_rate"],
        },
        "thresholds_passed": bool(complete_run and retrieval_thresholds_passed),
    }
    qa_evaluation = {
        "case_count": len(cases),
        "answer_attempted_count": summary["answer_attempted_count"],
        "answer_scored_count": summary["answer_scored_count"],
        "retrieval_only_count": summary["retrieval_only_count"],
        "unscored_grounded_count": summary["unscored_grounded_count"],
        "answer_execution_coverage": summary["answer_execution_coverage"],
        "answer_scoring_coverage": summary["answer_scoring_coverage"],
        "needs_confirmation_rate": summary["needs_confirmation_rate"],
        "metrics": {
            "citation_support_rate": summary["metrics"]["citation_support_rate"],
            "answer_correctness": summary["metrics"]["answer_correctness"],
        },
        "thresholds_passed": bool(
            all_cases_answered
            and scored_answers
            and batch_provenance_consistent
            and qa_thresholds_passed
        ),
    }
    return {
        "schema": SCHEMA_VERSION,
        "dataset_version": meta.get("dataset_version"),
        "dataset_sha256": meta.get("dataset_sha256"),
        "label_status": meta.get("label_status", "business_unverified"),
        "truth_level": "VERIFIED" if meta.get("label_status") == "business_verified" else "UNVERIFIED",
        "case_count": len(cases),
        "observed_case_count": summary["observed_case_count"],
        "not_run_case_ids": [case.case_id for case in cases if case.case_id not in observations],
        "category_counts": dict(sorted(Counter(case.category for case in cases).items())),
        "project_counts": dict(sorted(Counter(case.project_key for case in cases).items())),
        "status_counts": summary["status_counts"],
        "metrics": summary["metrics"],
        "category_metrics": by_category,
        "needs_confirmation_rate": summary["needs_confirmation_rate"],
        "answer_execution_coverage": summary["answer_execution_coverage"],
        "answer_scoring_coverage": summary["answer_scoring_coverage"],
        "retrieval_evaluation": retrieval_evaluation,
        "qa_evaluation": qa_evaluation,
        "batch_provenance": {
            "consistent": batch_provenance_consistent,
            "conflicts": batch_provenance_conflicts,
            "observed": {k: sorted(v) for k, v in observed_provenance.items()},
        },
        "thresholds": thresholds,
        "threshold_results": threshold_results,
        "acceptance_gates": acceptance_gates,
        "all_thresholds_passed": all(acceptance_gates.values()),
        "details": details,
    }
