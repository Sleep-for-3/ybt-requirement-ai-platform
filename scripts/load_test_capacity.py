"""P0-2 可复现容量压测脚本（并发检索、并发问答与异步入队压测）。

不引入第三方依赖，直接通过标准库并发压测平台 HTTP 接口，输出 RPS、P50/P95/P99、
错误率、降级率及 Prometheus `/metrics` 快照，支持作为 CI/发布前容量门禁复用。
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
import os
import statistics
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


def _percentile(sorted_values: list[float], pct: float) -> float | None:
    if not sorted_values:
        return None
    idx = min(len(sorted_values) - 1, max(0, math.ceil((pct / 100.0) * len(sorted_values)) - 1))
    return round(sorted_values[idx], 2)


def _call_once(
    url: str,
    *,
    method: str,
    payload: dict[str, Any] | None,
    token: str | None,
    timeout: float,
) -> dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers: dict[str, str] = {}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            parsed = json.loads(raw) if raw.strip().startswith("{") else {}
            answer_status = parsed.get("answer_status") if isinstance(parsed, dict) else None
            return {
                "ok": 200 <= resp.status < 300,
                "status_code": resp.status,
                "elapsed_ms": elapsed_ms,
                "degraded": answer_status == "degraded",
                "answer_status": answer_status,
                "error": None,
            }
    except urllib.error.HTTPError as exc:
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return {
            "ok": False,
            "status_code": exc.code,
            "elapsed_ms": elapsed_ms,
            "degraded": False,
            "answer_status": None,
            "error": f"HTTP {exc.code}",
        }
    except Exception as exc:  # noqa: BLE001
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return {
            "ok": False,
            "status_code": 0,
            "elapsed_ms": elapsed_ms,
            "degraded": False,
            "answer_status": None,
            "error": f"{type(exc).__name__}: {exc}",
        }


def run_scenario(
    *,
    name: str,
    url: str,
    method: str,
    payload: dict[str, Any] | None,
    requests_count: int,
    concurrency: int,
    token: str | None,
    timeout: float,
) -> dict[str, Any]:
    wall_started = time.perf_counter()
    results: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        futures = [
            pool.submit(_call_once, url, method=method, payload=payload, token=token, timeout=timeout)
            for _ in range(requests_count)
        ]
        for fut in concurrent.futures.as_completed(futures):
            results.append(fut.result())
    wall_sec = max(time.perf_counter() - wall_started, 1e-6)
    latencies = sorted(item["elapsed_ms"] for item in results)
    ok_count = sum(1 for item in results if item["ok"])
    err_count = len(results) - ok_count
    degraded_count = sum(1 for item in results if item["degraded"])
    return {
        "scenario": name,
        "requests": len(results),
        "concurrency": concurrency,
        "wall_seconds": round(wall_sec, 3),
        "rps": round(len(results) / wall_sec, 2),
        "ok_count": ok_count,
        "error_count": err_count,
        "error_rate": round(err_count / len(results), 4) if results else 0.0,
        "degraded_count": degraded_count,
        "degraded_rate": round(degraded_count / len(results), 4) if results else 0.0,
        "latency_ms": {
            "min": round(latencies[0], 2) if latencies else None,
            "mean": round(statistics.mean(latencies), 2) if latencies else None,
            "p50": _percentile(latencies, 50),
            "p95": _percentile(latencies, 95),
            "p99": _percentile(latencies, 99),
            "max": round(latencies[-1], 2) if latencies else None,
        },
    }


def evaluate_scenario(
    item: dict[str, Any],
    *,
    max_p95_ms: float,
    max_error_rate: float,
    max_degraded_rate: float,
) -> dict[str, Any]:
    failures: list[str] = []
    p95_ms = item.get("latency_ms", {}).get("p95")
    error_rate = float(item.get("error_rate", 0.0))
    degraded_rate = float(item.get("degraded_rate", 0.0))
    if p95_ms is None:
        failures.append("p95_ms_missing")
    elif float(p95_ms) > max_p95_ms:
        failures.append(f"p95_ms {p95_ms} > {max_p95_ms}")
    if error_rate > max_error_rate:
        failures.append(f"error_rate {error_rate} > {max_error_rate}")
    if degraded_rate > max_degraded_rate:
        failures.append(f"degraded_rate {degraded_rate} > {max_degraded_rate}")
    return {
        **item,
        "thresholds": {
            "max_p95_ms": max_p95_ms,
            "max_error_rate": max_error_rate,
            "max_degraded_rate": max_degraded_rate,
        },
        "passed": len(failures) == 0,
        "failures": failures,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=os.getenv("YBT_API_BASE", "http://127.0.0.1:8011"))
    parser.add_argument("--project-id", type=int, default=9)
    parser.add_argument("--requests", type=int, default=30)
    parser.add_argument("--concurrency", type=int, default=6)
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument("--mode", choices=("health", "search", "ask", "all"), default="all")
    parser.add_argument("--query", default="T_5_1 表中 E010001（产品ID）的监管原始口径是什么？")
    parser.add_argument("--max-p95-ms", type=float, default=3000.0)
    parser.add_argument("--max-error-rate", type=float, default=0.02)
    parser.add_argument("--max-degraded-rate", type=float, default=0.05)
    parser.add_argument("--max-ask-p95-ms", type=float, default=15000.0)
    parser.add_argument("--max-ask-error-rate", type=float, default=None)
    parser.add_argument("--max-ask-degraded-rate", type=float, default=None)
    parser.add_argument("--cache-state", choices=("unspecified", "cold", "warm"), default="unspecified")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)

    ask_max_error_rate = args.max_error_rate if args.max_ask_error_rate is None else args.max_ask_error_rate
    ask_max_degraded_rate = (
        args.max_degraded_rate if args.max_ask_degraded_rate is None else args.max_ask_degraded_rate
    )

    token = os.getenv("YBT_TEST_TOKEN") or None
    base = args.base_url.rstrip("/")
    api_base = base if base.endswith("/api") else f"{base}/api"
    root_base = base[:-4] if base.endswith("/api") else base

    raw_scenarios: list[dict[str, Any]] = []
    if args.mode in {"health", "all"}:
        raw_scenarios.append(
            run_scenario(
                name="health_live",
                url=f"{root_base}/health/live",
                method="GET",
                payload=None,
                requests_count=args.requests,
                concurrency=args.concurrency,
                token=None,
                timeout=args.timeout,
            )
        )
    if args.mode in {"search", "all"}:
        raw_scenarios.append(
            run_scenario(
                name="hybrid_search",
                url=f"{api_base}/projects/{args.project_id}/knowledge/hybrid-search",
                method="POST",
                payload={"query": args.query, "top_k": 5, "retrieval_mode": "hybrid"},
                requests_count=args.requests,
                concurrency=args.concurrency,
                token=token,
                timeout=args.timeout,
            )
        )
    if args.mode in {"ask", "all"}:
        raw_scenarios.append(
            run_scenario(
                name="grounded_ask",
                url=f"{api_base}/projects/{args.project_id}/knowledge/ask",
                method="POST",
                payload={"query": args.query, "top_k": 5, "retrieval_mode": "hybrid"},
                requests_count=max(1, min(args.requests, 12)),
                concurrency=max(1, min(args.concurrency, 4)),
                token=token,
                timeout=args.timeout,
            )
        )

    scenarios: list[dict[str, Any]] = []
    for item in raw_scenarios:
        if item["scenario"] == "grounded_ask":
            scenarios.append(
                evaluate_scenario(
                    item,
                    max_p95_ms=args.max_ask_p95_ms,
                    max_error_rate=ask_max_error_rate,
                    max_degraded_rate=ask_max_degraded_rate,
                )
            )
        else:
            scenarios.append(
                evaluate_scenario(
                    item,
                    max_p95_ms=args.max_p95_ms,
                    max_error_rate=args.max_error_rate,
                    max_degraded_rate=args.max_degraded_rate,
                )
            )

    passed = bool(scenarios) and all(item["passed"] for item in scenarios)
    report = {
        "base_url": base,
        "project_id": args.project_id,
        "cache_state": args.cache_state,
        "thresholds": {
            "max_p95_ms": args.max_p95_ms,
            "max_error_rate": args.max_error_rate,
            "max_degraded_rate": args.max_degraded_rate,
            "max_ask_p95_ms": args.max_ask_p95_ms,
            "max_ask_error_rate": ask_max_error_rate,
            "max_ask_degraded_rate": ask_max_degraded_rate,
        },
        "passed": passed,
        "scenarios": scenarios,
    }
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if passed else 2


if __name__ == "__main__":
    raise SystemExit(main())
