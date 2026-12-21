"""导出和回填业务回答正确性的人工复核表。"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any

REVIEW_COLUMNS = (
    "case_id",
    "category",
    "project_key",
    "status",
    "query",
    "answer",
    "expected_answer_points",
    "citations",
    "answer_correct",
    "reviewer_id",
    "reviewed_at",
    "basis",
)


def export_reviews(dataset_path: Path, observations_path: Path, output: Path) -> int:
    dataset = json.loads(dataset_path.read_text(encoding="utf-8"))
    observations = json.loads(observations_path.read_text(encoding="utf-8"))
    cases = {case["case_id"]: case for case in dataset.get("cases") or []}
    rows: list[dict[str, str]] = []
    for case_id, observation in observations.items():
        case = cases.get(case_id)
        if case is None:
            raise SystemExit(f"observations 包含数据集外 case_id: {case_id}")
        candidate = observation.get("review_candidate") or {}
        review = observation.get("answer_review") or {}
        answer_correct = observation.get("answer_correct")
        rows.append({
            "case_id": case_id,
            "category": case.get("category") or "",
            "project_key": case.get("project_key") or "",
            "status": observation.get("status") or "",
            "query": case.get("query") or "",
            "answer": str(candidate.get("answer") or ""),
            "expected_answer_points": json.dumps(case.get("expected_answer_points") or [], ensure_ascii=False),
            "citations": json.dumps(observation.get("citations") or [], ensure_ascii=False),
            "answer_correct": "" if answer_correct is None else str(answer_correct).lower(),
            "reviewer_id": str(review.get("reviewer_id") or ""),
            "reviewed_at": str(review.get("reviewed_at") or ""),
            "basis": str(review.get("basis") or ""),
        })
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=REVIEW_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    print(f"review_rows={len(rows)} output={output}")
    return 0


def _parse_bool(value: str, case_id: str) -> bool:
    normalized = value.strip().lower()
    if normalized not in {"true", "false"}:
        raise SystemExit(f"{case_id} answer_correct 必须填写 true 或 false")
    return normalized == "true"


def apply_reviews(observations_path: Path, review_path: Path, output: Path) -> int:
    observations = json.loads(observations_path.read_text(encoding="utf-8"))
    if not isinstance(observations, dict):
        raise SystemExit("observations 顶层必须是对象")
    seen: set[str] = set()
    applied = 0
    with review_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        missing_columns = set(REVIEW_COLUMNS) - set(reader.fieldnames or [])
        if missing_columns:
            raise SystemExit("复核表缺少列: " + ", ".join(sorted(missing_columns)))
        for row in reader:
            case_id = str(row.get("case_id") or "").strip()
            if not case_id:
                raise SystemExit("复核表存在空 case_id")
            if case_id in seen:
                raise SystemExit(f"复核表 case_id 重复: {case_id}")
            seen.add(case_id)
            observation = observations.get(case_id)
            if not isinstance(observation, dict):
                raise SystemExit(f"复核表包含 observations 外 case_id: {case_id}")
            raw_result = str(row.get("answer_correct") or "").strip()
            if not raw_result:
                continue
            reviewer_id = str(row.get("reviewer_id") or "").strip()
            reviewed_at = str(row.get("reviewed_at") or "").strip()
            basis = str(row.get("basis") or "").strip()
            if not reviewer_id or not reviewed_at or not basis:
                raise SystemExit(f"{case_id} 已填写 result，但 reviewer_id/reviewed_at/basis 不完整")
            observation["answer_correct"] = _parse_bool(raw_result, case_id)
            observation["answer_review"] = {
                "reviewer_id": reviewer_id,
                "reviewed_at": reviewed_at,
                "basis": basis,
            }
            applied += 1
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(output.suffix + ".tmp")
    temporary.write_text(json.dumps(observations, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(output)
    print(f"reviewed={applied} pending={len(observations) - applied} output={output}")
    return 0 if applied == len(observations) else 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    export = subparsers.add_parser("export", help="从 observations 导出人工复核 CSV")
    export.add_argument("--dataset", required=True, type=Path)
    export.add_argument("--observations", required=True, type=Path)
    export.add_argument("--output", required=True, type=Path)
    apply = subparsers.add_parser("apply", help="把复核 CSV 回填到 observations")
    apply.add_argument("--observations", required=True, type=Path)
    apply.add_argument("--reviews", required=True, type=Path)
    apply.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    if args.command == "export":
        return export_reviews(args.dataset, args.observations, args.output)
    return apply_reviews(args.observations, args.reviews, args.output)


if __name__ == "__main__":
    raise SystemExit(main())
