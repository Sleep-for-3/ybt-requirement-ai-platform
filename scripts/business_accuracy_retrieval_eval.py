"""在隔离数据库上执行业务准确率检索回放，不调用生成模型。

输出 observations 中每条状态都是 ``retrieval_only``，用于复算 Top-5 召回率
与 Top-1 命中率。引用支持率和回答正确率不会计算，也不会被当成失败回答零分。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services.evaluation.business_accuracy import load_dataset  # noqa: E402


def _project_map(path: Path) -> dict[str, int]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise SystemExit("project map 顶层必须是对象")
    result: dict[str, int] = {}
    for key, value in raw.items():
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            raise SystemExit(f"project map {key!r} 必须是正整数")
        result[str(key)] = value
    return result


def build_retrieval_observation(items: list[dict[str, Any]], elapsed_ms: float, error: str | None = None) -> dict[str, Any]:
    evidence_ids = [str(item["knowledge_unit_id"]) for item in items if item.get("knowledge_unit_id") is not None]
    return {
        "status": "retrieval_only",
        "retrieved_evidence_ids": evidence_ids,
        "citations": [],
        "answer_correct": None,
        "answer_review": None,
        "elapsed_ms": round(elapsed_ms, 2),
        **({"error": error} if error else {}),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", required=True, type=Path)
    parser.add_argument("--project-map", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--retrieval-mode", choices=("keyword_only", "vector_only", "hybrid"), default="hybrid")
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--confirm-isolated-db", action="store_true", required=True)
    args = parser.parse_args(argv)
    if args.top_k < 1 or args.top_k > 50:
        parser.error("--top-k 必须在 1 到 50 之间")

    dataset = json.loads(args.dataset.read_text(encoding="utf-8"))
    cases, _ = load_dataset(dataset)
    mapping = _project_map(args.project_map)
    missing = sorted({case.project_key for case in cases} - set(mapping))
    if missing:
        raise SystemExit("project map 缺少: " + ", ".join(missing))

    from app.core.database import SessionLocal, engine
    from app.services.retrieval.hybrid_retriever import HybridRetriever

    database_name = getattr(engine.url, "database", "")
    print(f"isolated_database={database_name} mode={args.retrieval_mode} top_k={args.top_k}")
    observations: dict[str, Any] = {}
    with SessionLocal() as db:
        retriever = HybridRetriever(db)
        for index, case in enumerate(cases, start=1):
            project_id = mapping[case.project_key]
            started = time.perf_counter()
            error: str | None = None
            items: list[dict[str, Any]] = []
            try:
                _, items = retriever.search(
                    project_id,
                    case.query,
                    top_k=args.top_k,
                    created_by="business-accuracy-eval",
                    retrieval_mode=args.retrieval_mode,
                    commit=False,
                )
            except Exception as exc:  # noqa: BLE001 - preserve failed retrieval as a miss
                error = f"{type(exc).__name__}: {exc}"
            finally:
                db.rollback()
            elapsed_ms = (time.perf_counter() - started) * 1000
            observations[case.case_id] = build_retrieval_observation(items, elapsed_ms, error)
            if index % 10 == 0 or index == len(cases):
                print(f"progress {index}/{len(cases)}", flush=True)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(observations, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    failed = sum(1 for item in observations.values() if item.get("error"))
    print(f"observations={len(observations)} retrieval_errors={failed} output={args.output}")
    return 0 if failed == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
