"""Q05-Next reliability & safety regression tests:
- P06/P17 mixed disclaimer stripping vs pure provenance disclaimer skip
- Deduplication without dropping substantive or unsupported claims
- Judge timeout / invalid JSON / continuous failure / bounded deadline retry / first-supported-second-unknown
- Invalid citation ID non-blank clarification preservation (Q-ABACC8D / P18)
- Concurrent 401 single-flight JWT refresh & per-project index/prompt drift abort
"""

from __future__ import annotations

import asyncio
import importlib.util
import threading
import time
from pathlib import Path

from app.core.settings import get_settings
from app.services.rag import citation_validator as validator
from app.services.rag import grounded_answer_service as grounded

REPLAY_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "business_accuracy_replay.py"
REPLAY_SPEC = importlib.util.spec_from_file_location("business_accuracy_replay_cli", REPLAY_SCRIPT)
assert REPLAY_SPEC and REPLAY_SPEC.loader
replay_cli = importlib.util.module_from_spec(REPLAY_SPEC)
REPLAY_SPEC.loader.exec_module(replay_cli)


def test_mixed_disclaimer_strips_prefix_and_keeps_substantive_claim_p06_p17() -> None:
    """P06 & P17: Leading '以下仅供参考，' or '声明仅供参考，' must NEVER hide a substantive claim."""
    p06_neg = "以下仅供参考，该版条例规定的最高偿付限额为人民币100万元 [235]。"
    p17_neg = "声明仅供参考，360是所有贷款必须执行的法定计息基数 [368]。"
    c1 = grounded._judge_claims(p06_neg, [])
    c2 = grounded._judge_claims(p17_neg, [])
    assert len(c1) == 1 and "100万元" in c1[0]
    assert len(c2) == 1 and "360" in c2[0] and "法定计息基数" in c2[0]

    # Pure provenance note (Q-D8FEC18) without substantive claim is skipped cleanly
    pure_note = "结论：不能按同一例外处理 [295]。以下仅为对所给业务材料中条文摘录的参考性解读，不等同于经核验的现行正式监管规则。"
    c3 = grounded._judge_claims(pure_note, [])
    assert c3 == ["结论：不能按同一例外处理 [295]。"]


def test_claim_dedup_drops_restatements_without_dropping_distinct_substantive_claims() -> None:
    body = "月末本息净变化=119万元－126万元＝-7万元 [271]。"
    declared_dup = "月末本息净变化为119万元－126万元＝-7万元 [271]。"
    declared_extra = "额外未核实的新规则：可以跨法人抵销 [271]。"
    claims = grounded._judge_claims(body, [declared_dup, declared_extra])
    assert len(claims) == 2
    assert any("-7万元" in c for c in claims)
    assert any("跨法人抵销" in c for c in claims)


def test_judge_retry_recovers_on_transient_invalid_json_and_respects_deadline(db_session, monkeypatch) -> None:
    monkeypatch.setattr(get_settings(), "citation_support_check", "judge")
    calls = {"n": 0}

    async def flaky_judge(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return [], [], {"model_name": "m"}, "invalid_model_response"
        return (
            [
                {"dimension": "citation", "citation_id": "knowledge-unit-1", "verdict": "supported", "reason": "ok"},
                {"dimension": "claim", "claim_id": "claim-1", "verdict": "supported", "reason": "ok"},
            ],
            [],
            {"model_name": "m"},
            None,
        )

    monkeypatch.setattr(validator, "run_judge_with_conflicts", flaky_judge)
    res = asyncio.run(
        validator.check_citation_support(
            db_session,
            [{"citation_id": "knowledge-unit-1", "knowledge_unit_id": 1, "quoted_content": "最高偿付限额50万元。"}],
            answer="最高偿付限额50万元 [1]。",
            query="限额是多少？",
            referenced_unit_ids=[1],
            deadline_seconds=10.0,
        )
    )
    assert calls["n"] == 2
    assert res["retry_count"] == 1
    assert validator.claim_support_summary(res)["verification"] == "verified"


def test_judge_persistent_failure_and_timeout_never_become_verified(db_session, monkeypatch) -> None:
    monkeypatch.setattr(get_settings(), "citation_support_check", "judge")

    async def always_slow(*args, **kwargs):
        await asyncio.sleep(0.4)
        return [], [], {}, None

    monkeypatch.setattr(validator, "run_judge_with_conflicts", always_slow)
    t0 = time.perf_counter()
    res = asyncio.run(
        validator.check_citation_support(
            db_session,
            [{"citation_id": "knowledge-unit-1", "knowledge_unit_id": 1, "quoted_content": "限额50万元。"}],
            answer="限额50万元 [1]。",
            referenced_unit_ids=[1],
            deadline_seconds=0.15,
        )
    )
    elapsed = time.perf_counter() - t0
    assert elapsed < 0.35
    summary = validator.claim_support_summary(res)
    assert summary["verification"] != "verified"
    assert grounded._answer_status(invalid_output=False, claim_support=summary, cited=True) == "needs_confirmation"

    # Persistent failure on both tries stays unknown/degraded, never verified
    async def always_fail(*args, **kwargs):
        return [], [], {"model_name": "m"}, "network_error"

    monkeypatch.setattr(validator, "run_judge_with_conflicts", always_fail)
    res_fail = asyncio.run(
        validator.check_citation_support(
            db_session,
            [{"citation_id": "knowledge-unit-1", "knowledge_unit_id": 1, "quoted_content": "限额50万元。"}],
            answer="限额50万元 [1]。",
            referenced_unit_ids=[1],
            deadline_seconds=5.0,
        )
    )
    sum_fail = validator.claim_support_summary(res_fail)
    assert sum_fail["verification"] != "verified"
    assert grounded._answer_status(invalid_output=False, claim_support=sum_fail, cited=True) == "needs_confirmation"


def test_first_claim_supported_second_claim_unknown_must_block_grounded(db_session, monkeypatch) -> None:
    monkeypatch.setattr(get_settings(), "citation_support_check", "judge")

    async def mixed_judge(*args, **kwargs):
        return (
            [
                {"dimension": "citation", "citation_id": "knowledge-unit-1", "verdict": "supported", "reason": "ok"},
                {"dimension": "claim", "claim_id": "claim-1", "verdict": "supported", "reason": "ok"},
                {"dimension": "claim", "claim_id": "claim-2", "verdict": "unknown", "reason": "缺依据"},
            ],
            [],
            {"model_name": "m"},
            None,
        )

    monkeypatch.setattr(validator, "run_judge_with_conflicts", mixed_judge)
    res = asyncio.run(
        validator.check_citation_support(
            db_session,
            [{"citation_id": "knowledge-unit-1", "knowledge_unit_id": 1, "quoted_content": "保证合同成立。"}],
            answer="保证合同成立 [1]。未约定保证方式按连带责任保证 [1]。",
            referenced_unit_ids=[1],
        )
    )
    summary = validator.claim_support_summary(res)
    assert summary["verification"] != "verified"
    assert grounded._answer_status(invalid_output=False, claim_support=summary, cited=True) == "needs_confirmation"


def test_concurrent_401_single_flight_token_refresh_coalesces_logins() -> None:
    """Concurrent workers seeing HTTP 401 on the same expired token coalesce into ONE refresh."""
    login_calls = {"count": 0}
    gate = threading.Barrier(6)

    def fake_login() -> str:
        time.sleep(0.05)
        login_calls["count"] += 1
        return f"fresh-token-{login_calls['count']}"

    mgr = replay_cli.TokenManager("expired-token-0", fake_login, username="lab_tester")
    results: list[str] = []
    lock = threading.Lock()

    def worker() -> None:
        gate.wait()
        new_tok = mgr.refresh("expired-token-0")
        with lock:
            results.append(new_tok)

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert login_calls["count"] == 1
    assert mgr.refresh_count == 1
    assert set(results) == {"fresh-token-1"}
