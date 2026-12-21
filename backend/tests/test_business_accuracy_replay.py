from __future__ import annotations

from app.services.evaluation.business_accuracy import load_dataset
from app.services.evaluation.business_accuracy_replay import build_observation


def _case():
    payload = {
        "schema": "business-accuracy-v1",
        "dataset_version": "replay-test",
        "label_status": "business_unverified",
        "source_materials": [
            {"source_id": "doc-1", "title": "脱敏制度", "scope": "project"}
        ],
        "cases": [
            {
                "case_id": "R-001",
                "project_key": "project-a",
                "category": "regulatory_clause",
                "query": "贷款余额如何统计？",
                "expected_evidence": [
                    {"evidence_id": "21", "source_id": "doc-1", "locator": "第4条"}
                ],
                "expected_answer_points": ["不含已核销"],
                "required_citations": ["21"],
                "annotation": {"status": "draft"},
            }
        ],
    }
    return load_dataset(payload)[0][0]


def test_replay_maps_ranked_units_and_supported_citation():
    case = _case()
    observation = build_observation(
        case,
        search={"items": [{"knowledge_unit_id": 21}, {"knowledge_unit_id": 22}]},
        ask={
            "answer_status": "grounded",
            "answer": "贷款余额不含已核销。",
            "retrieval_log_id": 9,
            "cited_unit_ids": [21],
            "citations": [
                {"citation_id": "c1", "knowledge_unit_id": 21, "quoted_content": "不含已核销"}
            ],
            "citation_support": {
                "verdicts": [{"citation_id": "c1", "verdict": "supported"}]
            },
        },
    )
    assert observation["retrieved_evidence_ids"] == ["21", "22"]
    assert observation["citations"][0]["evidence_id"] == "21"
    assert observation["citations"][0]["supported"] is True
    assert observation["citations"][0]["cited"] is True
    assert observation["citations"][0]["verdict"] == "supported"
    assert observation["answer_correct"] is None
    assert observation["review_candidate"]["expected_answer_points"] == ["不含已核销"]


def test_replay_never_treats_uncited_answer_as_supported():
    case = _case()
    observation = build_observation(
        case,
        search={"items": [{"knowledge_unit_id": 21}]},
        ask={
            "answer_status": "needs_confirmation",
            "answer": "待确认",
            "citations": [{"citation_id": "c1", "knowledge_unit_id": 21}],
            "citation_support": None,
        },
    )
    assert observation["status"] == "needs_confirmation"
    assert observation["citations"][0]["supported"] is False
    assert observation["citations"][0]["verdict"] == "unknown"


def test_replay_does_not_count_available_but_uncited_evidence():
    case = _case()
    observation = build_observation(
        case,
        search={"items": [{"knowledge_unit_id": 21}]},
        ask={
            "answer_status": "grounded",
            "answer": "该问题无法确认。",
            "citations": [{"citation_id": "c1", "knowledge_unit_id": 21}],
            "citation_support": {
                "verdicts": [{"citation_id": "c1", "verdict": "supported"}]
            },
        },
    )
    assert observation["citations"][0]["cited"] is False
    assert observation["citations"][0]["supported"] is False


def test_replay_error_becomes_failed_without_fake_evidence():
    observation = build_observation(
        _case(),
        search=None,
        ask=None,
        error="HTTP 504",
    )
    assert observation == {
        "status": "failed",
        "retrieved_evidence_ids": [],
        "citations": [],
        "answer_correct": None,
        "answer_review": None,
        "error": "HTTP 504",
    }
