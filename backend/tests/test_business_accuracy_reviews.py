from __future__ import annotations

import csv
import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "business_accuracy_reviews.py"
SPEC = importlib.util.spec_from_file_location("business_accuracy_reviews", SCRIPT)
assert SPEC and SPEC.loader
reviews = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(reviews)


def _write(tmp_path: Path) -> tuple[Path, Path]:
    dataset = {
        "cases": [
            {
                "case_id": "C-001",
                "category": "field_definition",
                "project_key": "project-a",
                "query": "客户统一标识是什么？",
                "expected_answer_points": ["客户主键"],
            }
        ]
    }
    observations = {
        "C-001": {
            "status": "grounded",
            "citations": [{"evidence_id": "21", "supported": True}],
            "answer_correct": None,
            "answer_review": None,
            "review_candidate": {"answer": "取客户主键。"},
        }
    }
    dataset_path = tmp_path / "dataset.json"
    observations_path = tmp_path / "observations.json"
    dataset_path.write_text(json.dumps(dataset, ensure_ascii=False), encoding="utf-8")
    observations_path.write_text(json.dumps(observations, ensure_ascii=False), encoding="utf-8")
    return dataset_path, observations_path


def test_review_export_and_apply_round_trip(tmp_path):
    dataset_path, observations_path = _write(tmp_path)
    review_path = tmp_path / "reviews.csv"
    reviewed_path = tmp_path / "reviewed.json"
    assert reviews.export_reviews(dataset_path, observations_path, review_path) == 0

    with review_path.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert rows[0]["answer_correct"] == ""
    rows[0].update({
        "answer_correct": "true",
        "reviewer_id": "expert-c",
        "reviewed_at": "2026-12-17",
        "basis": "逐条对照脱敏原文",
    })
    with review_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=reviews.REVIEW_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)

    assert reviews.apply_reviews(observations_path, review_path, reviewed_path) == 0
    result = json.loads(reviewed_path.read_text(encoding="utf-8"))
    assert result["C-001"]["answer_correct"] is True
    assert result["C-001"]["answer_review"]["reviewer_id"] == "expert-c"


def test_partial_review_metadata_is_rejected(tmp_path):
    dataset_path, observations_path = _write(tmp_path)
    review_path = tmp_path / "reviews.csv"
    reviews.export_reviews(dataset_path, observations_path, review_path)
    with review_path.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    rows[0]["answer_correct"] = "false"
    rows[0]["basis"] = "原文不支持"
    with review_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=reviews.REVIEW_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)

    with pytest.raises(SystemExit) as failure:
        reviews.apply_reviews(observations_path, review_path, tmp_path / "reviewed.json")
    assert "reviewer_id/reviewed_at/basis" in str(failure.value)
