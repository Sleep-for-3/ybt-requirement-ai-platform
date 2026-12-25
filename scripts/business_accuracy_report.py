"""复算脱敏业务材料的四项 RAG 准确率指标。

用法::

    python scripts/business_accuracy_report.py \
      --dataset path/to/dataset.json \
      --observations path/to/observations.json \
      --output path/to/report.json

报告不会把合成或未独立标注数据标为业务通过。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services.evaluation.business_accuracy import (  # noqa: E402
    BusinessAccuracyError,
    evaluate,
    load_dataset,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", required=True, type=Path)
    parser.add_argument("--observations", required=True, type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)

    try:
        dataset_payload = json.loads(args.dataset.read_text(encoding="utf-8"))
        observations = json.loads(args.observations.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"读取评测输入失败：{exc}", file=sys.stderr)
        return 1
    if not isinstance(observations, dict):
        print("observations 顶层必须是对象", file=sys.stderr)
        return 1
    try:
        cases, meta = load_dataset(dataset_payload)
        report = evaluate(cases, observations, meta=meta)
    except BusinessAccuracyError as exc:
        print(f"评测输入不符合契约：{exc}", file=sys.stderr)
        return 1
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")

    print(f"dataset={report['dataset_version']} truth={report['truth_level']}")
    for name, metric in report["metrics"].items():
        value = "—" if metric["ratio"] is None else f"{metric['ratio']:.2%}"
        threshold = report["thresholds"][name]
        print(f"{name}: {value} (threshold {threshold:.0%})")
    scoring = report["answer_scoring_coverage"]
    scoring_value = "—" if scoring["ratio"] is None else f"{scoring['ratio']:.2%}"
    exec_cov = report["answer_execution_coverage"]
    exec_value = "—" if exec_cov["ratio"] is None else f"{exec_cov['ratio']:.2%}"
    print(
        f"answer_execution_coverage: {exec_value} "
        f"({exec_cov['numerator']}/{exec_cov['denominator']})"
    )
    print(f"answer_scoring_coverage: {scoring_value}")
    print(
        f"retrieval_passed={report['retrieval_evaluation']['thresholds_passed']} "
        f"qa_passed={report['qa_evaluation']['thresholds_passed']}"
    )
    for category, cat_data in report.get("category_metrics", {}).items():
        acc = cat_data["metrics"]["answer_correctness"]
        nc = cat_data["needs_confirmation_rate"]
        acc_str = "—" if acc["ratio"] is None else f"{acc['ratio']:.2%} ({acc['numerator']}/{acc['denominator']})"
        nc_str = "—" if nc["ratio"] is None else f"{nc['ratio']:.2%} ({nc['numerator']}/{nc['denominator']})"
        print(f"category[{category}]: answer_correctness={acc_str} needs_confirmation_rate={nc_str}")
    print(
        f"cases={report['case_count']} observed={report['observed_case_count']} "
        f"not_run={len(report['not_run_case_ids'])}"
    )
    failed_gates = [name for name, passed in report["acceptance_gates"].items() if not passed]
    if failed_gates:
        print("acceptance_gates_failed=" + ",".join(failed_gates))
    print(f"all_thresholds_passed={report['all_thresholds_passed']}")
    if args.output:
        print(f"written {args.output}")
    return 0 if report["all_thresholds_passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
