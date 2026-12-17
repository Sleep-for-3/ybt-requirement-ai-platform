"""把一次真实 RAG 问答响应转换成业务准确率评测观察。"""

from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

from .business_accuracy import BusinessCase


def _unit_id(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _supported_by_citation(ask: Mapping[str, Any]) -> dict[str, str]:
    support = ask.get("citation_support")
    if not isinstance(support, Mapping):
        return {}
    result: dict[str, str] = {}
    for item in support.get("verdicts") or []:
        if not isinstance(item, Mapping):
            continue
        citation_id = str(item.get("citation_id") or "").strip()
        verdict = str(item.get("verdict") or "").strip()
        if citation_id and verdict:
            result[citation_id] = verdict
    return result


def citation_observations(ask: Mapping[str, Any]) -> list[dict[str, Any]]:
    verdicts = _supported_by_citation(ask)
    cited = {str(value) for value in ask.get("cited_unit_ids") or []}
    if not cited and isinstance(ask.get("answer"), str):
        cited = set(re.findall(r"[\[【](\d+)[\]】]", ask["answer"]))
    rows: list[dict[str, Any]] = []
    for item in ask.get("citations") or []:
        if not isinstance(item, Mapping):
            continue
        evidence_id = _unit_id(item.get("knowledge_unit_id"))
        if evidence_id is None:
            continue
        citation_id = str(item.get("citation_id") or "").strip()
        rows.append({
            "evidence_id": evidence_id,
            "supported": bool(
                evidence_id in cited and citation_id and verdicts.get(citation_id) == "supported"
            ),
            "cited": evidence_id in cited,
            "verdict": verdicts.get(citation_id) or "unknown",
            "location_text": item.get("location_text"),
        })
    return rows


def answer_status(ask: Mapping[str, Any]) -> str:
    status = str(ask.get("answer_status") or "grounded").strip()
    if status in {"failed", "error"}:
        return "failed"
    if status in {"grounded", "needs_confirmation", "degraded"}:
        return status
    return "failed"


def build_observation(
    case: BusinessCase,
    *,
    search: Mapping[str, Any] | None,
    ask: Mapping[str, Any] | None,
    error: str | None = None,
) -> dict[str, Any]:
    """保留自动可测结果，回答正确性留空交给人工复核。"""

    if error is not None or ask is None:
        return {
            "status": "failed",
            "retrieved_evidence_ids": [],
            "citations": [],
            "answer_correct": None,
            "answer_review": None,
            "error": error or "no_answer_response",
        }

    search_payload = search or {}
    items: Sequence[Any] = search_payload.get("items") or search_payload.get("results") or []
    retrieved: list[str] = []
    for item in items:
        if not isinstance(item, Mapping):
            continue
        evidence_id = _unit_id(item.get("knowledge_unit_id"))
        if evidence_id is not None:
            retrieved.append(evidence_id)
    citations = citation_observations(ask)
    return {
        "status": answer_status(ask),
        "retrieved_evidence_ids": retrieved,
        "citations": citations,
        "answer_correct": None,
        "answer_review": None,
        "retrieval_log_id": ask.get("retrieval_log_id"),
        "execution_metadata": ask.get("execution_metadata") or {},
        "review_candidate": {
            "case_id": case.case_id,
            "query": case.query,
            "answer": ask.get("answer"),
            "expected_answer_points": list(case.expected_answer_points),
            "citations": ask.get("citations") or [],
            "open_questions": ask.get("open_questions") or [],
            "unsupported_claims": ask.get("unsupported_claims") or [],
        },
    }
