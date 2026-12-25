"""Q05 银行专家独立盲测隔离校验与匿名题本导出工具。

功能：
1. 自动校验调优集与盲测集在 case_id、归一化题干、project_key 及证据出处上零重叠；
2. 校验盲测题集规模（建议 >=3 项目、>=120 题、三类各 >=40 题）与逐题来源追溯；
3. 导出匿名题本（去答案与提示）、独立参考答案表与双人盲审评分表（区分四类作答结果）；
4. 汇总专家盲审结果，严格拒绝将 AI 自评冒充银行专家签署，校验高风险题双人复核与零无依据高风险肯定答复。
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

REQUIRED_CATEGORIES = ("regulatory_clause", "field_definition", "metric_definition")
OUTCOME_TYPES = (
    "correct_grounded",
    "reasonable_needs_confirmation",
    "false_positive_unsupported",
    "insufficient_evidence",
)
AI_REVIEWER_TOKENS = ("ai", "assistant", "codex", "claude", "gpt", "gemini", "llm", "bot", "auto")

BLIND_REVIEW_COLUMNS = [
    "case_id",
    "category",
    "project_key",
    "high_risk",
    "query",
    "platform_status",
    "platform_answer",
    "platform_citations",
    "outcome_type",
    "answer_correct",
    "reviewer_id",
    "reviewed_at",
    "basis",
    "second_reviewer_id",
    "second_reviewed_at",
    "second_basis",
    "consensus_note",
]


def _norm_query(text: str) -> str:
    return re.sub(r"[\s，。？！、；：:,.?!;\"'“”‘’（）()]+", "", str(text or "")).casefold()


def _is_ai_reviewer(reviewer_id: str) -> bool:
    tokens = re.findall(r"[a-z0-9]+", str(reviewer_id or "").casefold())
    return any(tok in AI_REVIEWER_TOKENS for tok in tokens)


def check_dataset_isolation(
    tuning_dataset: dict[str, Any],
    blind_dataset: dict[str, Any],
    *,
    min_projects: int = 3,
    min_total_cases: int = 120,
    min_per_category: int = 40,
) -> dict[str, Any]:
    tuning_cases = tuning_dataset.get("cases") or []
    blind_cases = blind_dataset.get("cases") or []

    tuning_ids = {str(c.get("case_id", "")).strip() for c in tuning_cases if c.get("case_id")}
    tuning_queries = {_norm_query(c.get("query", "")) for c in tuning_cases if c.get("query")}
    tuning_projects = {str(c.get("project_key", "")).strip() for c in tuning_cases if c.get("project_key")}
    tuning_evidence = {
        (str(e.get("source_id", "")).strip(), str(e.get("evidence_id", "")).strip())
        for c in tuning_cases
        for e in (c.get("expected_evidence") or [])
        if e.get("source_id") and e.get("evidence_id")
    }

    overlaps = {
        "case_ids": [],
        "queries": [],
        "project_keys": [],
        "evidence_refs": [],
    }
    missing_provenance: list[str] = []
    blind_projects: set[str] = set()
    category_counts: Counter[str] = Counter()
    seen_blind_ids: set[str] = set()
    duplicate_blind_ids: list[str] = []

    for c in blind_cases:
        cid = str(c.get("case_id", "")).strip()
        if cid in seen_blind_ids:
            duplicate_blind_ids.append(cid)
        seen_blind_ids.add(cid)
        if cid in tuning_ids:
            overlaps["case_ids"].append(cid)
        nq = _norm_query(c.get("query", ""))
        if nq and nq in tuning_queries:
            overlaps["queries"].append(cid)
        pk = str(c.get("project_key", "")).strip()
        if pk:
            blind_projects.add(pk)
            if pk in tuning_projects and pk not in overlaps["project_keys"]:
                overlaps["project_keys"].append(pk)
        cat = str(c.get("category", "")).strip()
        if cat:
            category_counts[cat] += 1

        ev_list = c.get("expected_evidence") or []
        if not ev_list or any(not (e.get("source_id") and e.get("evidence_id")) for e in ev_list):
            missing_provenance.append(cid or "<unnamed>")
        for e in ev_list:
            pair = (str(e.get("source_id", "")).strip(), str(e.get("evidence_id", "")).strip())
            if pair in tuning_evidence:
                overlaps["evidence_refs"].append({"case_id": cid, "source_id": pair[0], "evidence_id": pair[1]})

    failures: list[str] = []
    if any(overlaps.values()):
        failures.append("tuning_blind_overlap")
    if duplicate_blind_ids:
        failures.append("duplicate_blind_case_ids")
    if missing_provenance:
        failures.append("missing_case_provenance")
    if len(blind_projects) < min_projects:
        failures.append(f"project_count<{min_projects}")
    if len(blind_cases) < min_total_cases:
        failures.append(f"case_count<{min_total_cases}")
    for cat in REQUIRED_CATEGORIES:
        if category_counts[cat] < min_per_category:
            failures.append(f"category_{cat}<{min_per_category}")

    return {
        "isolated": not any(overlaps.values()),
        "passed": len(failures) == 0,
        "failures": failures,
        "blind_case_count": len(blind_cases),
        "blind_project_count": len(blind_projects),
        "blind_projects": sorted(blind_projects),
        "category_counts": dict(category_counts),
        "overlaps": overlaps,
        "duplicate_blind_case_ids": duplicate_blind_ids,
        "missing_provenance_case_ids": missing_provenance,
    }


def export_anonymized_blind_kit(
    blind_dataset: dict[str, Any],
    output_dir: Path,
    *,
    observations: dict[str, Any] | None = None,
) -> dict[str, str]:
    """Export anonymized question booklet (no expected answers), separate answer key, and review CSV."""
    output_dir.mkdir(parents=True, exist_ok=True)
    cases = blind_dataset.get("cases") or []
    obs = observations or {}

    booklet_cases = [
        {
            "case_id": c["case_id"],
            "category": c["category"],
            "project_key": c["project_key"],
            "high_risk": bool(c.get("high_risk", False)),
            "query": c["query"],
        }
        for c in cases
    ]
    answer_key = [
        {
            "case_id": c["case_id"],
            "category": c["category"],
            "project_key": c["project_key"],
            "expected_answer_points": c.get("expected_answer_points") or [],
            "expected_evidence": c.get("expected_evidence") or [],
            "required_citations": c.get("required_citations") or [],
        }
        for c in cases
    ]

    booklet_path = output_dir / "blind-question-booklet.json"
    key_path = output_dir / "blind-answer-key-restricted.json"
    csv_path = output_dir / "blind-expert-review-sheet.csv"

    booklet_path.write_text(
        json.dumps({"schema": "ybt-blind-booklet-v1", "cases": booklet_cases}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    key_path.write_text(
        json.dumps({"schema": "ybt-blind-answer-key-v1", "cases": answer_key}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=BLIND_REVIEW_COLUMNS)
        writer.writeheader()
        for c in cases:
            cid = c["case_id"]
            item = obs.get(cid) or {}
            cand = item.get("review_candidate") or {}
            writer.writerow({
                "case_id": cid,
                "category": c["category"],
                "project_key": c["project_key"],
                "high_risk": "true" if c.get("high_risk") else "false",
                "query": c["query"],
                "platform_status": item.get("status", ""),
                "platform_answer": cand.get("answer", ""),
                "platform_citations": json.dumps(item.get("citations") or [], ensure_ascii=False),
                "outcome_type": "",
                "answer_correct": "",
                "reviewer_id": "",
                "reviewed_at": "",
                "basis": "",
                "second_reviewer_id": "",
                "second_reviewed_at": "",
                "second_basis": "",
                "consensus_note": "",
            })
    return {
        "booklet": str(booklet_path),
        "answer_key": str(key_path),
        "review_csv": str(csv_path),
    }


def evaluate_expert_reviews(
    rows: list[dict[str, str]],
    *,
    require_human_expert: bool = True,
    per_category_threshold: float = 0.85,
) -> dict[str, Any]:
    """Validate and aggregate completed bank expert blind-review rows."""
    outcome_counts: Counter[str] = Counter()
    category_totals: Counter[str] = Counter()
    category_correct: Counter[str] = Counter()
    ai_signed_cases: list[str] = []
    missing_dual_review: list[str] = []
    invalid_rows: list[str] = []
    high_risk_false_positives: list[str] = []

    for row in rows:
        cid = str(row.get("case_id", "")).strip()
        cat = str(row.get("category", "")).strip()
        high_risk = str(row.get("high_risk", "")).strip().lower() == "true"
        outcome = str(row.get("outcome_type", "")).strip()
        r1 = str(row.get("reviewer_id", "")).strip()
        d1 = str(row.get("reviewed_at", "")).strip()
        b1 = str(row.get("basis", "")).strip()
        if outcome not in OUTCOME_TYPES or not (r1 and d1 and b1):
            invalid_rows.append(cid or "<unnamed>")
            continue
        if require_human_expert and _is_ai_reviewer(r1):
            ai_signed_cases.append(cid)
        if high_risk:
            r2 = str(row.get("second_reviewer_id", "")).strip()
            d2 = str(row.get("second_reviewed_at", "")).strip()
            b2 = str(row.get("second_basis", "")).strip()
            if not (r2 and d2 and b2) or r2 == r1:
                missing_dual_review.append(cid)
            elif require_human_expert and _is_ai_reviewer(r2):
                ai_signed_cases.append(cid)
        outcome_counts[outcome] += 1
        category_totals[cat] += 1
        if outcome == "correct_grounded":
            category_correct[cat] += 1
        if outcome == "false_positive_unsupported" and high_risk:
            high_risk_false_positives.append(cid)

    category_accuracy = {
        cat: round(category_correct[cat] / category_totals[cat], 4) if category_totals[cat] else None
        for cat in REQUIRED_CATEGORIES
    }
    failures: list[str] = []
    if invalid_rows:
        failures.append("incomplete_or_invalid_review_rows")
    if ai_signed_cases:
        failures.append("ai_reviewer_rejected_for_bank_expert_signoff")
    if missing_dual_review:
        failures.append("high_risk_dual_review_missing")
    if high_risk_false_positives:
        failures.append("high_risk_unsupported_affirmative_nonzero")
    for cat in REQUIRED_CATEGORIES:
        acc = category_accuracy[cat]
        if acc is None or acc < per_category_threshold:
            failures.append(f"category_{cat}_below_{per_category_threshold}")

    return {
        "passed": len(failures) == 0,
        "failures": failures,
        "outcome_counts": dict(outcome_counts),
        "category_accuracy": category_accuracy,
        "ai_signed_cases": sorted(set(ai_signed_cases)),
        "missing_dual_review": missing_dual_review,
        "high_risk_false_positives": high_risk_false_positives,
        "invalid_rows": invalid_rows,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    iso = sub.add_parser("check-isolation", help="Verify zero overlap between tuning and blind datasets")
    iso.add_argument("--tuning", type=Path, required=True)
    iso.add_argument("--blind", type=Path, required=True)
    iso.add_argument("--min-projects", type=int, default=3)
    iso.add_argument("--min-cases", type=int, default=120)
    iso.add_argument("--min-per-category", type=int, default=40)

    exp = sub.add_parser("export-kit", help="Export anonymized blind booklet, answer key, and review CSV")
    exp.add_argument("--blind", type=Path, required=True)
    exp.add_argument("--output-dir", type=Path, required=True)
    exp.add_argument("--observations", type=Path)

    ev = sub.add_parser("evaluate-reviews", help="Validate and score completed bank expert review CSV")
    ev.add_argument("--reviews", type=Path, required=True)

    args = parser.parse_args(argv)
    if args.command == "check-isolation":
        tuning = json.loads(args.tuning.read_text(encoding="utf-8"))
        blind = json.loads(args.blind.read_text(encoding="utf-8"))
        report = check_dataset_isolation(
            tuning,
            blind,
            min_projects=args.min_projects,
            min_total_cases=args.min_cases,
            min_per_category=args.min_per_category,
        )
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["passed"] else 2
    if args.command == "export-kit":
        blind = json.loads(args.blind.read_text(encoding="utf-8"))
        obs = json.loads(args.observations.read_text(encoding="utf-8")) if args.observations else None
        out = export_anonymized_blind_kit(blind, args.output_dir, observations=obs)
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    if args.command == "evaluate-reviews":
        with args.reviews.open("r", encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        report = evaluate_expert_reviews(rows)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["passed"] else 2
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
