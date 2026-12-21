"""通过真实平台接口回放业务准确率数据集并导出观察结果。

回答正确性保持为空，需要人工按脱敏原文复核后填写。脚本不会用关键词命中冒充回答正确。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from getpass import getpass
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services.evaluation.business_accuracy import load_dataset  # noqa: E402
from app.services.evaluation.business_accuracy_replay import build_observation  # noqa: E402


class ReplayError(RuntimeError):
    pass


def _join(base_url: str, path: str) -> str:
    return base_url.rstrip("/") + "/" + path.lstrip("/")


def _request_json(
    base_url: str,
    path: str,
    *,
    payload: dict[str, Any] | None,
    token: str | None,
    timeout: float,
    retries: int,
) -> dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if body is not None else {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(_join(base_url, path), data=body, headers=headers, method="POST")
    last_error: Exception | None = None
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                value = json.loads(response.read().decode("utf-8") or "null")
                if not isinstance(value, dict):
                    raise ReplayError("接口响应不是 JSON 对象")
                return value
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:500]
            last_error = ReplayError(f"HTTP {exc.code}: {detail}")
            if exc.code not in {429, 500, 502, 503, 504} or attempt == retries:
                break
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ReplayError) as exc:
            last_error = exc
            if attempt == retries:
                break
        time.sleep(min(2 ** attempt, 5))
    raise ReplayError(str(last_error or "接口调用失败"))


def _token(args: argparse.Namespace) -> str:
    token = os.getenv("YBT_TEST_TOKEN") or ""
    if token:
        return token
    password = os.getenv("YBT_TEST_PASSWORD") or getpass("平台测试账号密码: ")
    response = _request_json(
        args.base_url,
        "/auth/login",
        payload={"username": args.username, "password": password},
        token=None,
        timeout=args.timeout,
        retries=args.retries,
    )
    token = str(response.get("access_token") or "")
    if not token:
        raise ReplayError("登录响应缺少 access_token")
    return token


def _project_map(path: Path) -> dict[str, int]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ReplayError("project map 顶层必须是对象")
    result: dict[str, int] = {}
    for key, value in raw.items():
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            raise ReplayError(f"project map {key!r} 必须是正整数")
        result[str(key)] = value
    return result


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", required=True, type=Path)
    parser.add_argument("--project-map", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--base-url", default=os.getenv("YBT_API_BASE", "http://127.0.0.1:8011/api"))
    parser.add_argument("--username", default=os.getenv("YBT_TEST_USERNAME", ""))
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--retrieval-mode", choices=("keyword_only", "vector_only", "hybrid"), default="hybrid")
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument("--retries", type=int, default=2)
    parser.add_argument("--resume", action="store_true", help="跳过已成功案例，仅重试失败或缺失案例")
    args = parser.parse_args(argv)
    if not 1 <= args.top_k <= 50:
        parser.error("--top-k 必须在 1 到 50 之间")
    if args.retries < 0:
        parser.error("--retries 不能为负")

    dataset = json.loads(args.dataset.read_text(encoding="utf-8"))
    cases, _ = load_dataset(dataset)
    mapping = _project_map(args.project_map)
    missing_keys = sorted({case.project_key for case in cases} - set(mapping))
    if missing_keys:
        raise SystemExit("project map 缺少: " + ", ".join(missing_keys))

    observations: dict[str, Any] = {}
    if args.resume and args.output.exists():
        loaded = json.loads(args.output.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise SystemExit("已有 observations 输出不是对象")
        observations = loaded

    if not args.username and not os.getenv("YBT_TEST_TOKEN"):
        raise SystemExit("请通过 --username 或 YBT_TEST_USERNAME 提供测试账号")
    token = _token(args)

    for index, case in enumerate(cases, start=1):
        previous = observations.get(case.case_id)
        if args.resume and isinstance(previous, dict) and previous.get("status") != "failed":
            print(f"[{index}/{len(cases)}] skip {case.case_id}")
            continue
        project_id = mapping[case.project_key]
        search_path = f"/projects/{project_id}/knowledge/hybrid-search"
        ask_path = f"/projects/{project_id}/knowledge/ask"
        payload = {"query": case.query, "top_k": args.top_k, "retrieval_mode": args.retrieval_mode}
        started = time.perf_counter()
        try:
            search = _request_json(
                args.base_url,
                search_path,
                payload=payload,
                token=token,
                timeout=args.timeout,
                retries=args.retries,
            )
            ask = _request_json(
                args.base_url,
                ask_path,
                payload=payload,
                token=token,
                timeout=args.timeout,
                retries=args.retries,
            )
            observation = build_observation(case, search=search, ask=ask)
        except ReplayError as exc:
            observation = build_observation(case, search=None, ask=None, error=str(exc))
        observation["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 1)
        observations[case.case_id] = observation
        _write_json(args.output, observations)
        print(f"[{index}/{len(cases)}] {case.case_id} {observation['status']} {observation['elapsed_ms']:.1f}ms")

    failed = sum(1 for value in observations.values() if value.get("status") == "failed")
    print(f"observations={len(observations)} failed={failed} output={args.output}")
    return 0 if not failed else 2


if __name__ == "__main__":
    raise SystemExit(main())
