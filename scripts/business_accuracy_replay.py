"""通过真实平台接口回放业务准确率数据集并导出观察结果。

回答正确性保持为空，需要人工按脱敏原文复核后填写。脚本不会用关键词命中冒充回答正确。
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import sys
import threading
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
    token_refresher: Any = None,
) -> dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    last_error: Exception | None = None
    current_token = token
    refreshed_on_401 = False
    for attempt in range(retries + 1):
        headers = {"Content-Type": "application/json"} if body is not None else {}
        if current_token:
            headers["Authorization"] = f"Bearer {current_token}"
        request = urllib.request.Request(_join(base_url, path), data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                value = json.loads(response.read().decode("utf-8") or "null")
                if not isinstance(value, dict):
                    raise ReplayError("接口响应不是 JSON 对象")
                return value
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:500]
            last_error = ReplayError(f"HTTP {exc.code}: {detail}")
            if exc.code == 401 and callable(token_refresher) and not refreshed_on_401:
                current_token = token_refresher(current_token)
                refreshed_on_401 = True
                continue
            if exc.code not in {429, 500, 502, 503, 504} or attempt == retries:
                break
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ReplayError) as exc:
            last_error = exc
            if attempt == retries:
                break
        time.sleep(min(2 ** attempt, 5))
    raise ReplayError(str(last_error or "接口调用失败"))


def _login_token(args: argparse.Namespace, password: str) -> str:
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


class TokenManager:
    """Thread-safe single-flight JWT manager for long multi-worker replay batches.

    Concurrent workers hitting HTTP 401 on the same expired token coalesce into ONE
    login call under the same identity, avoiding duplicate refreshes and side effects.
    """

    def __init__(self, initial_token: str, login_fn: Any = None, *, username: str = "") -> None:
        self._lock = threading.Lock()
        self._token = initial_token
        self._login_fn = login_fn
        self.username = username
        self.refresh_count = 0

    @property
    def token(self) -> str:
        with self._lock:
            return self._token

    def refresh(self, failed_token: str | None = None) -> str:
        with self._lock:
            if failed_token and self._token != failed_token:
                # Another concurrent worker already refreshed the token; reuse it.
                return self._token
            if self._login_fn is None:
                return self._token
            self._token = self._login_fn()
            self.refresh_count += 1
            return self._token


def _token_provider(args: argparse.Namespace) -> TokenManager:
    env_token = os.getenv("YBT_TEST_TOKEN") or ""
    password = os.getenv("YBT_TEST_PASSWORD") or ""
    if env_token and not (args.username and password):
        return TokenManager(env_token, None, username=args.username)
    if not password:
        password = getpass("平台测试账号密码: ")
    initial = env_token or _login_token(args, password)
    return TokenManager(initial, lambda: _login_token(args, password), username=args.username)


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
    parser.add_argument("--concurrency", type=int, default=1, help="并发工作线程数（默认 1）")
    parser.add_argument("--resume", action="store_true", help="跳过已成功案例，仅重试失败或缺失案例")
    args = parser.parse_args(argv)
    if not 1 <= args.top_k <= 50:
        parser.error("--top-k 必须在 1 到 50 之间")
    if args.retries < 0:
        parser.error("--retries 不能为负")
    if not 1 <= args.concurrency <= 16:
        parser.error("--concurrency 必须在 1 到 16 之间")

    dataset = json.loads(args.dataset.read_text(encoding="utf-8"))
    cases, dataset_meta = load_dataset(dataset)
    mapping = _project_map(args.project_map)
    missing_keys = sorted({case.project_key for case in cases} - set(mapping))
    if missing_keys:
        raise SystemExit("project map 缺少: " + ", ".join(missing_keys))

    observations: dict[str, Any] = {}
    if args.resume and args.output.exists():
        loaded = json.loads(args.output.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise SystemExit("已有 observations 输出不是对象")
        # G02: 续跑必须核对同一批次的 dataset_sha256 / 检索配置，防止串批混用旧结果。
        for existing_id, existing_obs in loaded.items():
            if not isinstance(existing_obs, dict):
                continue
            prov = existing_obs.get("run_provenance")
            if isinstance(prov, dict):
                if prov.get("dataset_sha256") and prov["dataset_sha256"] != dataset_meta["dataset_sha256"]:
                    raise SystemExit(
                        f"续跑中止：{existing_id} 属于不同数据集版本 ({prov['dataset_sha256']} != {dataset_meta['dataset_sha256']})"
                    )
                if prov.get("retrieval_mode") and prov["retrieval_mode"] != args.retrieval_mode:
                    raise SystemExit(
                        f"续跑中止：{existing_id} 检索模式不一致 ({prov['retrieval_mode']} != {args.retrieval_mode})"
                    )
                if prov.get("top_k") is not None and int(prov["top_k"]) != args.top_k:
                    raise SystemExit(
                        f"续跑中止：{existing_id} top_k 不一致 ({prov['top_k']} != {args.top_k})"
                    )
        observations = loaded

    if not args.username and not os.getenv("YBT_TEST_TOKEN"):
        raise SystemExit("请通过 --username 或 YBT_TEST_USERNAME 提供测试账号")
    token_mgr = _token_provider(args)
    case_project_by_id = {case.case_id: case.project_key for case in cases}

    locked_runtime: dict[str, str | None] = {}
    locked_index_by_project: dict[str, str] = {}
    for existing_id, existing_obs in observations.items():
        if isinstance(existing_obs, dict) and isinstance(existing_obs.get("run_provenance"), dict):
            prov_existing = existing_obs["run_provenance"]
            for key in ("model_name", "prompt_version"):
                if prov_existing.get(key) and key not in locked_runtime:
                    locked_runtime[key] = str(prov_existing[key])
            pkey = case_project_by_id.get(existing_id)
            if pkey and prov_existing.get("index_version") is not None and pkey not in locked_index_by_project:
                locked_index_by_project[pkey] = str(prov_existing["index_version"])

    state_lock = threading.Lock()
    drift_error: list[str] = []
    done_counter = [0]

    def _run_case(index: int, case: Any) -> None:
        if drift_error:
            return
        with state_lock:
            previous = observations.get(case.case_id)
        if args.resume and isinstance(previous, dict) and previous.get("status") != "failed":
            print(f"[{index}/{len(cases)}] skip {case.case_id}", flush=True)
            return
        project_id = mapping[case.project_key]
        search_path = f"/projects/{project_id}/knowledge/hybrid-search"
        ask_path = f"/projects/{project_id}/knowledge/ask"
        payload = {"query": case.query, "top_k": args.top_k, "retrieval_mode": args.retrieval_mode}
        started = time.perf_counter()
        refresher = token_mgr.refresh if token_mgr._login_fn else None
        try:
            search = _request_json(
                args.base_url,
                search_path,
                payload=payload,
                token=token_mgr.token,
                timeout=args.timeout,
                retries=args.retries,
                token_refresher=refresher,
            )
            ask = _request_json(
                args.base_url,
                ask_path,
                payload=payload,
                token=token_mgr.token,
                timeout=args.timeout,
                retries=args.retries,
                token_refresher=refresher,
            )
            observation = build_observation(case, search=search, ask=ask)
            exec_meta = ask.get("execution_metadata") if isinstance(ask, dict) else None
            exec_meta = exec_meta if isinstance(exec_meta, dict) else {}
            search_items = search.get("items") if isinstance(search, dict) else None
            first_idx = None
            if isinstance(search, dict) and search.get("index_version") is not None:
                first_idx = search.get("index_version")
            elif isinstance(search_items, list):
                for it in search_items:
                    if isinstance(it, dict) and it.get("embedding_index_version_id") is not None:
                        first_idx = it.get("embedding_index_version_id")
                        break
            prov = {
                "dataset_version": dataset_meta["dataset_version"],
                "dataset_sha256": dataset_meta["dataset_sha256"],
                "retrieval_mode": args.retrieval_mode,
                "top_k": args.top_k,
                "model_name": exec_meta.get("model_name"),
                "prompt_version": exec_meta.get("prompt_version"),
                "index_version": str(first_idx) if first_idx is not None else None,
            }
            with state_lock:
                for key in ("model_name", "prompt_version"):
                    current_val = str(prov[key]) if prov.get(key) is not None else None
                    if current_val is None:
                        continue
                    if key in locked_runtime and locked_runtime[key] != current_val:
                        drift_error.append(
                            f"批次漂移中止：{case.case_id} 的 {key} 发生变化 ({locked_runtime[key]} -> {current_val})，禁止串批"
                        )
                        return
                    locked_runtime[key] = current_val
                if prov.get("index_version") is not None:
                    idx_val = str(prov["index_version"])
                    if case.project_key in locked_index_by_project and locked_index_by_project[case.project_key] != idx_val:
                        drift_error.append(
                            f"批次漂移中止：{case.case_id}({case.project_key}) 的 index_version 发生变化 "
                            f"({locked_index_by_project[case.project_key]} -> {idx_val})，禁止串批"
                        )
                        return
                    locked_index_by_project[case.project_key] = idx_val
            observation["run_provenance"] = prov
        except ReplayError as exc:
            observation = build_observation(case, search=None, ask=None, error=str(exc))
            observation["run_provenance"] = {
                "dataset_version": dataset_meta["dataset_version"],
                "dataset_sha256": dataset_meta["dataset_sha256"],
                "retrieval_mode": args.retrieval_mode,
                "top_k": args.top_k,
            }
        observation["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 1)
        with state_lock:
            observations[case.case_id] = observation
            done_counter[0] += 1
            ordered = {c.case_id: observations[c.case_id] for c in cases if c.case_id in observations}
            _write_json(args.output, ordered)
            print(f"[{done_counter[0]}/{len(cases)}] {case.case_id} {observation['status']} {observation['elapsed_ms']:.1f}ms", flush=True)

    if args.concurrency == 1:
        for index, case in enumerate(cases, start=1):
            _run_case(index, case)
            if drift_error:
                raise SystemExit(drift_error[0])
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.concurrency) as pool:
            futs = [pool.submit(_run_case, index, case) for index, case in enumerate(cases, start=1)]
            for fut in concurrent.futures.as_completed(futs):
                fut.result()
        if drift_error:
            raise SystemExit(drift_error[0])

    failed = sum(1 for value in observations.values() if value.get("status") == "failed")
    print(f"observations={len(observations)} failed={failed} token_refreshes={token_mgr.refresh_count} output={args.output}")
    return 0 if not failed else 2


if __name__ == "__main__":
    raise SystemExit(main())
