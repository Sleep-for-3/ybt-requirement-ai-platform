from __future__ import annotations

import pytest

from app.services.evaluation.business_accuracy import (
    BusinessAccuracyError,
    evaluate,
    load_dataset,
)


def _case(case_id: str, category: str, project_key: str = "project-a") -> dict:
    number = int("".join(character for character in case_id if character.isdigit()))
    evidence_id = f"u-{number}"
    return {
        "case_id": case_id,
        "project_key": project_key,
        "category": category,
        "query": f"问题 {case_id}",
        "expected_evidence": [
            {"evidence_id": evidence_id, "source_id": f"doc-{number}", "locator": "第1条"}
        ],
        "expected_answer_points": ["人工标注答案要点"],
        "required_citations": [evidence_id],
        "annotation": {"status": "draft"},
    }


def _dataset(label_status: str = "business_unverified", cases: list[dict] | None = None) -> dict:
    annotation = {
        "status": "accepted",
        "case_author": "analyst-a",
        "expected_author": "analyst-b",
        "reviewer_id": "expert-c",
        "reviewed_at": "2026-12-17",
        "basis": "脱敏制度原文与字段字典",
    }
    if label_status != "business_verified":
        annotation = {"status": "draft"}
    if cases is None:
        cases = [
            {
                **_case("C-001", "regulatory_clause"),
                "expected_evidence": [
                    {"evidence_id": "u-1", "source_id": "doc-1", "locator": "第4.2条"},
                    {"evidence_id": "u-2", "source_id": "doc-1", "locator": "第4.3条"},
                ],
                "expected_answer_points": ["不含已核销", "按借据余额汇总"],
                "required_citations": ["u-1"],
            },
            {
                **_case("C-002", "field_definition"),
                "expected_evidence": [
                    {"evidence_id": "u-3", "source_id": "doc-2", "locator": "第2.1条"},
                ],
                "required_citations": ["u-3"],
            },
        ]
    for case in cases:
        case["annotation"] = dict(annotation)
    return {
        "schema": "business-accuracy-v1",
        "dataset_version": "test-v1",
        "label_status": label_status,
        "source_materials": [
            {"source_id": f"doc-{index}", "title": f"脱敏材料 {index}", "scope": "project"}
            for index in range(1, 61)
        ],
        "cases": cases,
    }


def _verified_dataset() -> dict:
    cases = []
    for index in range(1, 61):
        category = (
            "regulatory_clause" if index <= 20
            else "field_definition" if index <= 40
            else "metric_definition"
        )
        project_key = "project-a" if index % 2 else "project-b"
        cases.append(_case(f"V-{index:03d}", category, project_key))
    return _dataset("business_verified", cases)


def test_business_metrics_use_expected_evidence_and_manual_answer_labels():
    cases, meta = load_dataset(_dataset())
    report = evaluate(
        cases,
        {
            "C-001": {
                "status": "grounded",
                "retrieved_evidence_ids": ["x-other", "u-2", "u-1"],
                "citations": [{"evidence_id": "u-1", "supported": True}],
                "answer_correct": True,
                "answer_review": {
                    "reviewer_id": "expert-c",
                    "reviewed_at": "2026-12-17",
                    "basis": "逐条对照原文",
                },
            },
            "C-002": {
                "status": "grounded",
                "retrieved_evidence_ids": ["u-3"],
                "citations": [{"evidence_id": "u-3", "supported": True}],
                "answer_correct": True,
                "answer_review": {
                    "reviewer_id": "expert-c",
                    "reviewed_at": "2026-12-17",
                    "basis": "逐条对照原文",
                },
            },
        },
        meta=meta,
    )
    assert report["metrics"]["top5_recall"]["ratio"] == 1.0
    assert report["metrics"]["top1_hit_rate"]["ratio"] == 0.5
    assert report["metrics"]["citation_support_rate"]["ratio"] == 1.0
    assert report["metrics"]["answer_correctness"]["ratio"] == 1.0
    assert report["all_thresholds_passed"] is False


def test_degraded_and_needs_confirmation_are_zero_for_answer_correctness():
    cases, meta = load_dataset(_dataset())
    report = evaluate(
        cases,
        {
            "C-001": {
                "status": "degraded",
                "retrieved_evidence_ids": ["u-1"],
                "citations": [{"evidence_id": "u-1", "supported": True}],
                "answer_correct": True,
                "answer_review": {
                    "reviewer_id": "expert-c",
                    "reviewed_at": "2026-12-17",
                    "basis": "不应因降级正文通过",
                },
            },
            "C-002": {
                "status": "needs_confirmation",
                "retrieved_evidence_ids": ["u-3"],
                "citations": [{"evidence_id": "u-3", "supported": True}],
                "answer_correct": True,
                "answer_review": {
                    "reviewer_id": "expert-c",
                    "reviewed_at": "2026-12-17",
                    "basis": "不应因待确认正文通过",
                },
            },
        },
        meta=meta,
    )
    assert report["metrics"]["top5_recall"]["ratio"] == 0.6667
    assert report["metrics"]["answer_correctness"]["ratio"] == 0.0
    assert report["status_counts"] == {"degraded": 1, "needs_confirmation": 1}


def test_unverified_labels_cannot_pass_thresholds():
    cases, meta = load_dataset(_dataset("business_unverified"))
    report = evaluate(
        cases,
        {
            "C-001": {
                "status": "grounded",
                "retrieved_evidence_ids": ["u-1"],
                "citations": [{"evidence_id": "u-1", "supported": True}],
                "answer_correct": True,
                "answer_review": {
                    "reviewer_id": "expert-c",
                    "reviewed_at": "2026-12-17",
                    "basis": "测试",
                },
            },
        },
        meta=meta,
    )
    assert report["truth_level"] == "UNVERIFIED"
    assert report["all_thresholds_passed"] is False


def test_business_verified_requires_independent_annotation():
    payload = _verified_dataset()
    payload["cases"][0]["annotation"]["reviewer_id"] = "analyst-a"
    with pytest.raises(BusinessAccuracyError, match="必须独立"):
        load_dataset(payload)


def test_business_verified_requires_minimum_60_cases_and_20_per_category():
    payload = _dataset("business_verified")
    with pytest.raises(BusinessAccuracyError, match="至少需要 60"):
        load_dataset(payload)


def test_evidence_source_must_be_registered():
    payload = _dataset()
    payload["cases"][0]["expected_evidence"][0]["source_id"] = "unregistered-doc"
    with pytest.raises(BusinessAccuracyError, match="未登记 source_id"):
        load_dataset(payload)


def test_unknown_observation_case_is_rejected():
    cases, meta = load_dataset(_dataset())
    with pytest.raises(BusinessAccuracyError, match="数据集外 case_id"):
        evaluate(
            cases,
            {"NOT-IN-DATASET": {"status": "grounded", "retrieved_evidence_ids": [], "citations": []}},
            meta=meta,
        )


def test_category_metrics_keep_projects_and_types_separate():
    payload = _dataset()
    payload["cases"][1]["project_key"] = "project-b"
    cases, meta = load_dataset(payload)
    report = evaluate(
        cases,
        {
            "C-001": {
                "status": "grounded",
                "retrieved_evidence_ids": ["u-1", "u-2"],
                "citations": [{"evidence_id": "u-1", "supported": True}],
                "answer_correct": True,
                "answer_review": {"reviewer_id": "expert-c", "reviewed_at": "2026-12-17", "basis": "原文"},
            },
            "C-002": {
                "status": "failed",
                "retrieved_evidence_ids": [],
                "citations": [],
            },
        },
        meta=meta,
    )
    assert report["project_counts"] == {"project-a": 1, "project-b": 1}
    assert report["category_metrics"]["regulatory_clause"]["metrics"]["answer_correctness"]["ratio"] == 1.0
    assert report["category_metrics"]["field_definition"]["metrics"]["answer_correctness"]["ratio"] == 0.0
    assert report["status_counts"] == {"failed": 1, "grounded": 1}
    assert report["answer_scoring_coverage"]["ratio"] == 1.0
    assert report["all_thresholds_passed"] is False


def test_no_observed_samples_produce_dash_not_zero_or_full_score():
    cases, meta = load_dataset(_dataset())
    report = evaluate(cases, {}, meta=meta)
    for metric in report["metrics"].values():
        assert metric["ratio"] is None
    assert report["answer_scoring_coverage"]["ratio"] is None
    assert report["all_thresholds_passed"] is False


def test_retrieval_only_baseline_scores_recall_not_answers():
    cases, meta = load_dataset(_dataset())
    report = evaluate(
        cases,
        {
            "C-001": {
                "status": "retrieval_only",
                "retrieved_evidence_ids": ["u-1", "u-2"],
                "citations": [],
            },
            "C-002": {
                "status": "retrieval_only",
                "retrieved_evidence_ids": ["u-3"],
                "citations": [],
            },
        },
        meta=meta,
    )
    assert report["metrics"]["top5_recall"]["ratio"] == 1.0
    assert report["metrics"]["top1_hit_rate"]["ratio"] == 1.0
    assert report["metrics"]["citation_support_rate"]["ratio"] is None
    assert report["metrics"]["answer_correctness"]["ratio"] is None
    assert report["answer_scoring_coverage"]["ratio"] is None
    assert report["status_counts"] == {"retrieval_only": 2}
    assert report["all_thresholds_passed"] is False


def test_verified_full_run_can_pass_all_four_thresholds():
    cases, meta = load_dataset(_verified_dataset())
    observations = {}
    for case in cases:
        evidence_id = case.expected_evidence[0].evidence_id
        observations[case.case_id] = {
            "status": "grounded",
            "retrieved_evidence_ids": [evidence_id],
            "citations": [{"evidence_id": evidence_id, "supported": True}],
            "answer_correct": True,
            "answer_review": {
                "reviewer_id": "expert-c",
                "reviewed_at": "2026-12-17",
                "basis": "逐条对照脱敏原文",
            },
        }
    report = evaluate(cases, observations, meta=meta)
    assert report["truth_level"] == "VERIFIED"
    assert report["answer_scoring_coverage"]["ratio"] == 1.0
    assert all(metric["ratio"] == 1.0 for metric in report["metrics"].values())
    assert report["all_thresholds_passed"] is True


def test_frozen_business_verified_dataset_and_report_snapshot_contract():
    import json
    from pathlib import Path

    repo_root = Path(__file__).resolve().parents[2]
    dataset_path = repo_root / "docs" / "upgrade" / "business-accuracy-dataset.json"
    report_path = repo_root / "docs" / "upgrade" / "business-accuracy-report-20261217.json"

    dataset_payload = json.loads(dataset_path.read_text(encoding="utf-8"))
    cases, meta = load_dataset(dataset_payload)
    assert meta["label_status"] == "business_verified"
    assert len(cases) >= 60
    for category in ("regulatory_clause", "field_definition", "metric_definition"):
        assert sum(1 for case in cases if case.category == category) >= 20

    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["dataset_version"] == meta["dataset_version"]
    assert report["dataset_sha256"] == meta["dataset_sha256"]
    assert report["truth_level"] == "VERIFIED"
    assert report["case_count"] == len(cases)
    assert report["observed_case_count"] == len(cases)
    assert report["all_thresholds_passed"] is True
    assert all(report["acceptance_gates"].values())


@pytest.mark.parametrize("answered_count", [0, 1, 59])
def test_g02_partial_retrieval_only_mix_never_passes_qa_acceptance(answered_count):
    """G02: 0, 1, or 59 answered out of 60 (rest retrieval_only) MUST fail Q&A acceptance."""
    cases, meta = load_dataset(_verified_dataset())
    observations = {}
    for index, case in enumerate(cases):
        evidence_id = case.expected_evidence[0].evidence_id
        answered = index < answered_count
        observations[case.case_id] = {
            "status": "grounded" if answered else "retrieval_only",
            "retrieved_evidence_ids": [evidence_id],
            "citations": [{"evidence_id": evidence_id, "supported": True}] if answered else [],
            "answer_correct": True if answered else None,
            "answer_review": (
                {"reviewer_id": "expert-c", "reviewed_at": "2026-12-21", "basis": "合成回归"}
                if answered
                else None
            ),
        }
    report = evaluate(cases, observations, meta=meta)
    # Retrieval evaluation still visible and passing.
    assert report["retrieval_evaluation"]["thresholds_passed"] is True
    assert report["metrics"]["top5_recall"]["ratio"] == 1.0
    # Q&A acceptance MUST fail whenever any case is retrieval_only.
    assert report["acceptance_gates"]["all_cases_answered"] is False
    assert report["qa_evaluation"]["thresholds_passed"] is False
    assert report["all_thresholds_passed"] is False
    assert report["answer_execution_coverage"]["numerator"] == answered_count
    assert report["answer_execution_coverage"]["denominator"] == 60


def test_g02_mixed_batch_provenance_and_unscored_grounded_are_blocked():
    cases, meta = load_dataset(_verified_dataset())
    observations = {}
    for index, case in enumerate(cases):
        evidence_id = case.expected_evidence[0].evidence_id
        observations[case.case_id] = {
            "status": "grounded",
            "retrieved_evidence_ids": [evidence_id],
            "citations": [{"evidence_id": evidence_id, "supported": True}],
            "answer_correct": True,
            "answer_review": {"reviewer_id": "expert-c", "reviewed_at": "2026-12-21", "basis": "合成回归"},
            "run_provenance": {
                "dataset_sha256": meta["dataset_sha256"],
                "model_name": "model-A" if index < 59 else "model-B",
                "prompt_version": "v1",
                "index_version": "idx-1",
            },
        }
    mixed = evaluate(cases, observations, meta=meta)
    assert mixed["acceptance_gates"]["batch_provenance_consistent"] is False
    assert mixed["all_thresholds_passed"] is False

    # Fix provenance, but leave 1 grounded case unscored -> must also block.
    observations[cases[-1].case_id]["run_provenance"]["model_name"] = "model-A"
    observations[cases[-1].case_id]["answer_correct"] = None
    observations[cases[-1].case_id]["answer_review"] = None
    unscored = evaluate(cases, observations, meta=meta)
    assert unscored["acceptance_gates"]["all_answers_scored"] is False
    assert unscored["all_thresholds_passed"] is False


def test_g02_recompute_frozen_60_case_snapshot_preserves_52_of_60_and_category_breakdown():
    import json
    from pathlib import Path

    repo_root = Path(__file__).resolve().parents[2]
    dataset_payload = json.loads((repo_root / "docs/upgrade/business-accuracy-dataset.json").read_text(encoding="utf-8"))
    snapshot = json.loads((repo_root / "docs/upgrade/business-accuracy-report-20261217.json").read_text(encoding="utf-8"))
    cases, meta = load_dataset(dataset_payload)

    # Reconstruct observations from frozen snapshot details to verify recomputation matches 52/60.
    obs = {}
    for detail in snapshot["details"]:
        case = next(c for c in cases if c.case_id == detail["case_id"])
        status = detail["status"]
        obs[detail["case_id"]] = {
            "status": status,
            "retrieved_evidence_ids": list(detail["retrieved_evidence_ids"]),
            "citations": [{"evidence_id": cid, "supported": True} for cid in case.required_citations]
            if detail["citation_support_hits"] == len(case.required_citations)
            else [],
            "answer_correct": bool(detail["answer_correct"]) if status == "grounded" else None,
            "answer_review": {"reviewer_id": "snapshot-replay", "reviewed_at": "2026-12-17", "basis": "冻结快照复算"}
            if status == "grounded"
            else None,
        }
    recomputed = evaluate(cases, obs, meta=meta)
    assert recomputed["metrics"]["answer_correctness"]["numerator"] == 52
    assert recomputed["metrics"]["answer_correctness"]["denominator"] == 60
    assert recomputed["status_counts"] == {"grounded": 52, "needs_confirmation": 8}
    assert recomputed["all_thresholds_passed"] is True
    for cat in ("regulatory_clause", "field_definition", "metric_definition"):
        assert "needs_confirmation_rate" in recomputed["category_metrics"][cat]
        assert "answer_correctness" in recomputed["category_metrics"][cat]["metrics"]
