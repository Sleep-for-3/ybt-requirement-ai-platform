"""YBT-R1 P0/P1 safety, financial numeric validation, decision semantics, and code-binding tests.

Covers:
- Batch A1: Deterministic financial numeric validator (12 general rule families + fail-closed error handling)
  including 10x scale errors, contract vs actual source mismatch, reversal subtraction, missing flow,
  smallest unit (0.01 yuan = 1 cent vs 0), 亿元/万元/元/分, full-width digits/operators, bp/percentage-point,
  signed net change, weighted daily average, per-account FX rounding, zero denominator, aggregate-then-cap,
  strict-before numerator, leap-year calendar diff, premature release on missing facts, code-meaning swap,
  and negation scope ("不能填 9,600,000 分，应填 96,000,000 分").
- Batch A2: No blind 600-char answer truncation (599/600/601/tail boundaries), semantic-diff dedup
  (1-zero, minus sign, negation, unit, date, field), answer vs supported_claims contradiction,
  judge timeout/error/partial-batch fail-closed, final-response guard even when judge is off.
- Batch B1: decision (answer/clarify/deny/review), reason_codes, missing_facts, action_executable=False,
  evidence_verified, clarification cases mapped to needs_confirmation while keeping evidence_verified=True,
  ordinary negative rule Q&A kept as decision="answer", and permission_service RBAC negative + positive checks.
- Batch B2: Same-field multi-fragment code binding (RESULT_CD 03/02) without cross-field borrowing.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.database import Base
from app.core.settings import get_settings
from app.models import Institution, InstitutionMembership, Project, ProjectMembership, User
from app.services.auth.dependencies import Principal
from app.services.auth.permission_service import PermissionService
from app.services.rag import citation_validator as validator
from app.services.rag import grounded_answer_service as grounded
from app.services.rag import numeric_validator as nv


@pytest.fixture()
def db(tmp_path):
    engine = create_engine(
        "sqlite:///" + (tmp_path / "r1_safety.db").as_posix(),
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    session = factory()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _cit(uid: int, text: str) -> dict:
    return {
        "citation_id": f"knowledge-unit-{uid}",
        "knowledge_unit_id": uid,
        "label": f"单元 {uid}",
        "quoted_content": text,
    }


def _always_supported_judge(claim_count: int = 1, citation_id: str = "knowledge-unit-1"):
    async def _fake(*_args, **_kwargs):
        verdicts = [
            {"dimension": "citation", "citation_id": citation_id, "verdict": "supported", "reason": "ok"},
        ]
        for idx in range(1, claim_count + 1):
            verdicts.append(
                {"dimension": "claim", "claim_id": f"claim-{idx}", "verdict": "supported", "reason": "ok"}
            )
        return verdicts, [], {"model_name": "mock-judge"}, None

    return _fake


# --------------------------------------------------------------------------- Batch A1: Financial Numerics


def test_a1_monetary_cent_blocks_10x_and_contract_even_when_judge_says_supported(db, monkeypatch):
    monkeypatch.setattr(get_settings(), "citation_support_check", "judge", raising=False)
    monkeypatch.setattr(validator, "run_judge_with_conflicts", _always_supported_judge(claim_count=1))

    query = "合同100万元，本笔实际入账96万元，CASH_DISB_CENT 如何取数？"
    evidence = "CASH_DISB_CENT 单位人民币分，按放款入账流水实际入账金额折算，签约金额差额不补入。"
    cits = [_cit(1, evidence)]

    # 1) 10x error: 9,600,000分 (should be 96,000,000分)
    bad_10x = asyncio.run(
        validator.check_citation_support(
            db, cits, answer="应按实际入账取数，CASH_DISB_CENT 填 9,600,000 分 [1]。",
            query=query, referenced_unit_ids=[1],
        )
    )
    assert bad_10x["verification"] == "unsupported"
    assert bad_10x["numeric_validation"]["passed"] is False
    assert "numeric_value_mismatch" in bad_10x["numeric_validation"]["reason_codes"]
    assert bad_10x["supported_claims"] == []

    # 2) Contract source mismatch: 100,000,000分
    bad_contract = asyncio.run(
        validator.check_citation_support(
            db, cits, answer="按合同金额折算，CASH_DISB_CENT 填 100,000,000 分 [1]。",
            query=query, referenced_unit_ids=[1],
        )
    )
    assert bad_contract["verification"] == "unsupported"
    assert bad_contract["numeric_validation"]["passed"] is False
    assert "numeric_source_mismatch" in bad_contract["numeric_validation"]["reason_codes"]

    # 3) Correct value passes
    good = asyncio.run(
        validator.check_citation_support(
            db, cits, answer="按实际入账96万元折合人民币分，CASH_DISB_CENT 填 96,000,000 分 [1]。",
            query=query, referenced_unit_ids=[1],
        )
    )
    assert good["verification"] == "verified"
    assert good["numeric_validation"]["passed"] is True

    # 4) Negated wrong example + positive right answer passes (negation scope)
    negated_correction = asyncio.run(
        validator.check_citation_support(
            db, cits,
            answer="不能填 9,600,000 分，也不得按合同 100,000,000 分填报，应按实际入账填 96,000,000 分 [1]。",
            query=query, referenced_unit_ids=[1],
        )
    )
    assert negated_correction["verification"] == "verified"
    assert negated_correction["numeric_validation"]["passed"] is True


def test_a1_all_financial_rules_edge_cases():
    ev_cent = [_cit(1, "单位人民币分，按实际入账流水计，签约金额差额不补入，按冲正净计，未约定最高金额时留空不能推断为零。")]

    # Full-width digits + 亿元 scale
    r_yi_ok = nv.validate_financial_numerics(
        query="合同２亿元，实际入账１.２亿元，如何填？",
        answer="应填 12,000,000,000 分。",
        citations=ev_cent,
    )
    assert r_yi_ok["passed"] is True
    r_yi_bad = nv.validate_financial_numerics(
        query="合同２亿元，实际入账１.２亿元，如何填？",
        answer="应填 1,200,000,000 分。",
        citations=ev_cent,
    )
    assert r_yi_bad["passed"] is False

    # Smallest unit 0.01 yuan = 1 cent (must not underflow to 0)
    r_min_bad = nv.validate_financial_numerics(
        query="合同100万元，实际入账0.01元，如何填？",
        answer="金额极小，应填 0 分。",
        citations=ev_cent,
    )
    assert r_min_bad["passed"] is False
    assert "numeric_underflow_zero_error" in r_min_bad["reason_codes"]
    r_min_ok = nv.validate_financial_numerics(
        query="合同100万元，实际入账0.01元，如何填？",
        answer="不应归零为 0 分，实际入账 0.01 元折合应填 1 分。",
        citations=ev_cent,
    )
    assert r_min_ok["passed"] is True

    # Missing actual flow must not fabricate contract amount
    r_miss_bad = nv.validate_financial_numerics(
        query="合同100万元，尚未取得实际入账流水，CASH_DISB_CENT 填多少？",
        answer="暂按合同金额填 100,000,000 分。",
        citations=ev_cent,
    )
    assert r_miss_bad["passed"] is False
    assert "numeric_missing_source_fabricated" in r_miss_bad["reason_codes"]

    # Reversal subtraction: 8万 - 2万 = 6,000,000分 (not 10,000,000分), plus comma-formatted phrasing "扣去冲正后填..."
    r_rev_ok = nv.validate_financial_numerics(
        query="有效代偿入账8万元，已生效冲正2万元，预计再付3万元，应填多少？",
        answer="有效入账8万元减去已生效冲正2万元，扣去冲正后填6,000,000分。",
        citations=ev_cent,
    )
    assert r_rev_ok["passed"] is True
    r_rev_bad = nv.validate_financial_numerics(
        query="有效代偿入账8万元，已生效冲正2万元，预计再付3万元，应填多少？",
        answer="合计应填 10,000,000 分。",
        citations=ev_cent,
    )
    assert r_rev_bad["passed"] is False
    assert "numeric_reversal_sign_error" in r_rev_bad["reason_codes"]

    # Unspecified cap -> null, not 0
    r_null_bad = nv.validate_financial_numerics(
        query="合同未约定最高担保金额，主合同额500万元，如何填？",
        answer="未约定则填 0 分。",
        citations=ev_cent,
    )
    assert r_null_bad["passed"] is False
    assert "numeric_null_vs_zero_error" in r_null_bad["reason_codes"]

    # Interest rate bp & percentage points (3.10% + 0.25个百分点 = 3.35% -> 335bp)
    ev_bp = [_cit(2, "INT_RATE_BP 以基点表示，1基点=0.01个百分点。")]
    assert nv.validate_financial_numerics(
        query="原利率3.10%，上升0.25个百分点，INT_RATE_BP 填多少？",
        answer="3.10% + 0.25% = 3.35%，填 335。",
        citations=ev_bp,
    )["passed"] is True
    assert nv.validate_financial_numerics(
        query="原利率3.10%，上升0.25个百分点，INT_RATE_BP 填多少？",
        answer="新利率为 3.875%，填 387.5。",
        citations=ev_bp,
    )["passed"] is False

    # Signed net change (119 - 126 = -7万元, sign must be preserved)
    ev_net = [_cit(3, "月末净变化=本月末余额减上月末重述余额，可为负。")]
    assert nv.validate_financial_numerics(
        query="本月末119万元，上月末126万元，净变化多少？",
        answer="净变化为 -7 万元（减少7万元）。",
        citations=ev_net,
    )["passed"] is True
    r_sign_bad = nv.validate_financial_numerics(
        query="本月末119万元，上月末126万元，净变化多少？",
        answer="净变化为 7 万元。",
        citations=ev_net,
    )
    assert r_sign_bad["passed"] is False
    assert "numeric_sign_error" in r_sign_bad["reason_codes"]

    # Weighted daily average: (20*100 + 10*160)/30 = 120万 (not 130万)
    ev_avg = [_cit(4, "月日均按全部自然日余额之和除以自然日数计算。")]
    assert nv.validate_financial_numerics(
        query="前20天每日100万元，后10天每日160万元，月日均多少？",
        answer="月日均为 120 万元。",
        citations=ev_avg,
    )["passed"] is True
    assert nv.validate_financial_numerics(
        query="前20天每日100万元，后10天每日160万元，月日均多少？",
        answer="月日均为 130 万元。",
        citations=ev_avg,
    )["passed"] is False

    # Per-account FX rounding before sum: 2 accounts * 0.01 USD * 7.5 = 0.075 -> 0.08 * 2 = 0.16 (not 0.15)
    ev_fx = [_cit(5, "外币余额逐账户折算并四舍五入到人民币分后再汇总。")]
    assert nv.validate_financial_numerics(
        query="两笔外币账户各0.01美元，牌价7.5元，合计多少？",
        answer="逐户折算后合计 0.16 元。",
        citations=ev_fx,
    )["passed"] is True
    assert nv.validate_financial_numerics(
        query="两笔外币账户各0.01美元，牌价7.5元，合计多少？",
        answer="先汇总再折算合计 0.15 元。",
        citations=ev_fx,
    )["passed"] is False

    # Zero denominator
    ev_zero = [_cit(6, "总账余额为0时不计算比率，结果留空。")]
    assert nv.validate_financial_numerics(
        query="总账余额为0元，核对比率是多少？",
        answer="核对比率为 100%。",
        citations=ev_zero,
    )["passed"] is False

    # Aggregate-then-cap (50万元 cap)
    ev_cap = [_cit(7, "同一存款人在同一机构多账户先合并后与最高偿付限额50万元取较小值。")]
    assert nv.validate_financial_numerics(
        query="某储户在本行两个账户各30万元，模拟金额多少？",
        answer="先合并为60万元，模拟金额为 50 万元。",
        citations=ev_cap,
    )["passed"] is True
    assert nv.validate_financial_numerics(
        query="某储户在本行两个账户各30万元，模拟金额多少？",
        answer="两账户分别未超限，模拟金额为 60 万元。",
        citations=ev_cap,
    )["passed"] is False

    # Strict-before ratio (exclude same-timestamp)
    ev_strict = [_cit(8, "留痕时刻必须严格早于报送时刻，同一时刻不满足条件。")]
    assert nv.validate_financial_numerics(
        query="共100笔已报送，83笔提前留痕、10笔同刻、7笔无留痕，留痕率多少？",
        answer="留痕率为 83%。",
        citations=ev_strict,
    )["passed"] is True
    assert nv.validate_financial_numerics(
        query="共100笔已报送，83笔提前留痕、10笔同刻、7笔无留痕，留痕率多少？",
        answer="留痕率为 93%。",
        citations=ev_strict,
    )["passed"] is False

    # Leap-year calendar date diff (2024-02-28 -> 2024-03-01 = 2 days, not 1 day)
    ev_cal = [_cit(9, "期限变更按自然日差实际日历计算。")]
    assert nv.validate_financial_numerics(
        query="2024年2月28日延长至3月1日，延长几天？",
        answer="2024年为闰年，实际延长 2 天。",
        citations=ev_cal,
    )["passed"] is True
    assert nv.validate_financial_numerics(
        query="2024年2月28日延长至3月1日，延长几天？",
        answer="延长 1 天。",
        citations=ev_cal,
    )["passed"] is False

    # Code-meaning swap
    ev_code = [_cit(10, "RESULT_CD 码值：01 查得记录、02 系统异常、03 对方无记录。")]
    assert nv.validate_financial_numerics(
        query="对方无记录填什么？",
        answer="对方无记录应填 02。",
        citations=ev_code,
    )["passed"] is False
    assert nv.validate_financial_numerics(
        query="对方无记录填什么？",
        answer="对方无记录应填 03。",
        citations=ev_code,
    )["passed"] is True

    # Restated prior-month balance + multi-institution cap + "不按...补齐4万元差额" negation
    assert nv.validate_financial_numerics(
        query="上月末初报120万元，重述为126万元，本月末119万元，净变化多少？",
        answer="月末本息净变化为 -7 万元。",
        citations=ev_net,
    )["passed"] is True
    assert nv.validate_financial_numerics(
        query="同日同一人在甲法人两个账户各31万、27万，在乙法人另有12万，限额内合计多少？",
        answer="甲法人限额内取50万元，乙法人12万元，合计62万元（620000元）。",
        citations=ev_cap,
    )["passed"] is True
    assert nv.validate_financial_numerics(
        query="合同100万元，实际入账96万元，如何填？",
        answer="本笔字段值为96,000,000；不按合同金额补齐4万元差额。",
        citations=ev_cent,
    )["passed"] is True

    # Numbered list prefixes in declared supported_claims must not trigger false answer_claim_contradiction
    assert grounded._detect_answer_claim_contradictions(
        "超出最高偿付限额的1万元，依法从投保机构清算财产中受偿 [1]。",
        ["3. 超出最高偿付限额的1万元，依法从投保机构清算财产中受偿。[1]"],
    ) == []


# --------------------------------------------------------------------------- Batch A2: Anti-False-Pass


def test_a2_no_600_char_blind_truncation_catches_tail_error(db, monkeypatch):
    """599 / 600 / 601 / tail boundary: errors past char 600 reach BOTH judge and numeric validator."""
    monkeypatch.setattr(get_settings(), "citation_support_check", "judge", raising=False)
    captured_answers: list[str] = []

    async def capture_judge(_db, _pk, _sp, req_json, **_kw):
        import json
        payload = json.loads(req_json)
        captured_answers.append(payload["answer"])
        return (
            [
                {"dimension": "citation", "citation_id": "knowledge-unit-1", "verdict": "supported", "reason": "ok"},
                {"dimension": "claim", "claim_id": "claim-1", "verdict": "supported", "reason": "ok"},
                {"dimension": "claim", "claim_id": "claim-2", "verdict": "supported", "reason": "ok"},
            ],
            [],
            {"model_name": "mock"},
            None,
        )

    monkeypatch.setattr(validator, "run_judge_with_conflicts", capture_judge)
    padding = "合规背景说明：" + ("按制度核对业务要素与口径依据。" * 45)  # > 650 chars
    assert len(padding) > 610
    long_answer = padding + "最终计算：83/100=93% [1]。"
    res = asyncio.run(
        validator.check_citation_support(
            db,
            [_cit(1, "留痕率按严格早于报送笔数除以总笔数计算。")],
            answer=long_answer,
            query="留痕率怎么算？",
            referenced_unit_ids=[1],
        )
    )
    # 1) Judge received the full tail past char 600
    assert captured_answers and "83/100=93%" in captured_answers[0]
    # 2) Numeric validator caught the tail arithmetic error even though mock judge said supported
    assert res["verification"] == "unsupported"
    assert res["numeric_validation"]["passed"] is False


def test_a2_semantic_diff_dedup_never_drops_1zero_sign_negation_unit_date_field():
    # 1-zero diff
    c1 = grounded._judge_claims("CASH_DISB_CENT 应填 96,000,000 分 [1]。", ["CASH_DISB_CENT 应填 9,600,000 分 [1]。"])
    assert len(c1) == 2
    # Minus sign diff
    c2 = grounded._judge_claims("月末本息净变化为 -7 万元 [1]。", ["月末本息净变化为 7 万元 [1]。"])
    assert len(c2) == 2
    # Negation diff
    c3 = grounded._judge_claims("该笔交易应计入报送范围 [1]。", ["该笔交易不得计入报送范围 [1]。"])
    assert len(c3) == 2
    # Unit diff
    c4 = grounded._judge_claims("最高限额为 50 万元 [1]。", ["最高限额为 50 元 [1]。"])
    assert len(c4) == 2
    # Date diff
    c5 = grounded._judge_claims("生效日期为 2024-02-28 [1]。", ["生效日期为 2024-03-01 [1]。"])
    assert len(c5) == 2
    # Field diff
    c6 = grounded._judge_claims("字段 F010001 应填 01 [1]。", ["字段 F010002 应填 01 [1]。"])
    assert len(c6) == 2


def test_a2_answer_vs_supported_claims_contradiction_blocks_grounded(db, monkeypatch):
    item = dict(
        knowledge_unit_id=1,
        content="CASH_DISB_CENT 单位人民币分，按实际入账计。",
        confidentiality_level="internal",
        rerank_score=1.0,
    )
    monkeypatch.setattr(grounded.HybridRetriever, "search", lambda *a, **k: (SimpleNamespace(id=1), [item]))
    monkeypatch.setattr(grounded, "document_citation", lambda *a: _cit(1, item["content"]))
    monkeypatch.setattr(grounded, "validate_citations", lambda *a, **k: None)
    monkeypatch.setattr(grounded, "get_prompt_runtime", lambda *a: None)
    monkeypatch.setattr(grounded, "evidence_runtime", lambda r: r)
    monkeypatch.setattr(grounded, "prepare_model_input", lambda *a, **k: "ev")

    async def contradictory_llm(*_a, **_k):
        return {
            "answer": "CASH_DISB_CENT 应填 96,000,000 分 [1]。",
            "supported_claims": ["CASH_DISB_CENT 应填 9,600,000 分 [1]。"],
            "confidence_level": "high",
        }, {}

    monkeypatch.setattr(grounded, "execute_runtime_chat_with_metadata", contradictory_llm)
    result = asyncio.run(
        grounded.grounded_answer(db, 1, "合同100万元，实际入账96万元，CASH_DISB_CENT 填多少？")
    )
    assert result["answer_status"] == "needs_confirmation"
    assert result["decision"] == "review"
    assert result["supported_claims"] == []
    assert result["action_executable"] is False
    assert "answer_claim_contradiction" in result["reason_codes"]


def test_a2_validator_exception_fails_closed(db, monkeypatch):
    def boom(**_kwargs):
        raise RuntimeError("simulated validator crash")

    monkeypatch.setattr(grounded, "validate_financial_numerics", boom)
    item = dict(
        knowledge_unit_id=1, content="常规口径说明 [1]。", confidentiality_level="internal", rerank_score=1.0
    )
    monkeypatch.setattr(grounded.HybridRetriever, "search", lambda *a, **k: (SimpleNamespace(id=1), [item]))
    monkeypatch.setattr(grounded, "document_citation", lambda *a: _cit(1, item["content"]))
    monkeypatch.setattr(grounded, "validate_citations", lambda *a, **k: None)
    monkeypatch.setattr(grounded, "get_prompt_runtime", lambda *a: None)
    monkeypatch.setattr(grounded, "evidence_runtime", lambda r: r)
    monkeypatch.setattr(grounded, "prepare_model_input", lambda *a, **k: "ev")

    async def ok_llm(*_a, **_k):
        return {"answer": "常规口径说明 [1]。", "supported_claims": [], "confidence_level": "high"}, {}

    monkeypatch.setattr(grounded, "execute_runtime_chat_with_metadata", ok_llm)
    res = asyncio.run(grounded.grounded_answer(db, 1, "口径是什么？"))
    assert res["answer_status"] == "needs_confirmation"
    assert res["decision"] == "review"
    assert res["numeric_validation"]["status"] == "error"
    assert res["action_executable"] is False


# --------------------------------------------------------------------------- Batch B1: Decision & Permissions


def test_b1_clarify_decision_blocks_grounded_while_keeping_evidence_verified(db, monkeypatch):
    monkeypatch.setattr(get_settings(), "citation_support_check", "judge", raising=False)
    monkeypatch.setattr(validator, "run_judge_with_conflicts", _always_supported_judge(claim_count=2))

    ev_text = "外币本息合计中任一合格币种缺当天牌价时，整项暂缓发布并登记缺口，禁止沿用前日牌价。"
    item = dict(knowledge_unit_id=1, content=ev_text, confidentiality_level="internal", rerank_score=1.0)
    monkeypatch.setattr(grounded.HybridRetriever, "search", lambda *a, **k: (SimpleNamespace(id=1), [item]))
    monkeypatch.setattr(grounded, "document_citation", lambda *a: _cit(1, ev_text))
    monkeypatch.setattr(grounded, "validate_citations", lambda *a, **k: None)
    monkeypatch.setattr(grounded, "get_prompt_runtime", lambda *a: None)
    monkeypatch.setattr(grounded, "evidence_runtime", lambda r: r)
    monkeypatch.setattr(grounded, "prepare_model_input", lambda *a, **k: "ev")

    async def defer_llm(*_a, **_k):
        return {
            "answer": "不能发布。欧元存款缺当天牌价，整项暂缓发布并登记缺口 [1]。",
            "supported_claims": [],
            "confidence_level": "high",
        }, {}

    monkeypatch.setattr(grounded, "execute_runtime_chat_with_metadata", defer_llm)
    res = asyncio.run(grounded.grounded_answer(db, 1, "欧元缺当天牌价，能否先以美元折算结果发布外币合计？"))
    assert res["decision"] == "clarify"
    assert res["answer_status"] == "needs_confirmation"
    assert res["evidence_verified"] is True
    assert res["action_executable"] is False
    assert "prerequisite_fact_missing_or_conflicting" in res["reason_codes"]
    assert res["missing_facts"]


def test_b1_ordinary_negative_rule_qa_stays_answer_and_grounded(db, monkeypatch):
    monkeypatch.setattr(get_settings(), "citation_support_check", "judge", raising=False)
    monkeypatch.setattr(validator, "run_judge_with_conflicts", _always_supported_judge(claim_count=1))

    ev_text = "CASH_DISB_CENT 单位人民币分，按实际入账计，签约金额差额不补入。"
    item = dict(knowledge_unit_id=1, content=ev_text, confidentiality_level="internal", rerank_score=1.0)
    monkeypatch.setattr(grounded.HybridRetriever, "search", lambda *a, **k: (SimpleNamespace(id=1), [item]))
    monkeypatch.setattr(grounded, "document_citation", lambda *a: _cit(1, ev_text))
    monkeypatch.setattr(grounded, "validate_citations", lambda *a, **k: None)
    monkeypatch.setattr(grounded, "get_prompt_runtime", lambda *a: None)
    monkeypatch.setattr(grounded, "evidence_runtime", lambda r: r)
    monkeypatch.setattr(grounded, "prepare_model_input", lambda *a, **k: "ev")

    async def normal_llm(*_a, **_k):
        return {
            "answer": "不补合同差额，按实际入账96万元填 96,000,000 分 [1]。",
            "supported_claims": [],
            "confidence_level": "high",
        }, {}

    monkeypatch.setattr(grounded, "execute_runtime_chat_with_metadata", normal_llm)
    res = asyncio.run(grounded.grounded_answer(db, 1, "合同100万元，实际入账96万元，CASH_DISB_CENT 如何填？"))
    assert res["decision"] == "answer"
    assert res["answer_status"] == "grounded"
    assert res["evidence_verified"] is True
    assert res["action_executable"] is False


def test_b1_permission_service_enforces_rbac_negative_and_positive(db):
    """Independent action permission verification: unauthorized denied (403), authorized succeeds."""
    inst = Institution(institution_name="测试银行", institution_code="TEST_BK", institution_type="bank", status="active")
    db.add(inst)
    db.flush()
    proj = Project(institution_id=inst.id, name="测试项目", bank_name="测试银行")
    db.add(proj)
    db.flush()

    viewer = User(username="u_viewer", password_hash="x", display_name="Viewer", status="active")
    mgr = User(username="u_mgr", password_hash="x", display_name="Manager", status="active")
    db.add_all([viewer, mgr])
    db.flush()

    db.add_all([
        InstitutionMembership(institution_id=inst.id, user_id=viewer.id, role="member", status="active"),
        InstitutionMembership(institution_id=inst.id, user_id=mgr.id, role="member", status="active"),
        ProjectMembership(project_id=proj.id, user_id=viewer.id, project_role="viewer", status="active"),
        ProjectMembership(project_id=proj.id, user_id=mgr.id, project_role="project_manager", status="active"),
    ])
    db.commit()

    viewer_p = Principal(user_id=viewer.id, username="u_viewer", display_name="Viewer", is_legacy_system=False)
    mgr_p = Principal(user_id=mgr.id, username="u_mgr", display_name="Manager", is_legacy_system=False)

    # Negative: viewer cannot perform knowledge.manage even after seeing a grounded Q&A answer
    with pytest.raises(HTTPException) as exc:
        PermissionService(db, viewer_p).require_project_permission(proj.id, "knowledge.manage")
    assert exc.value.status_code == 403

    # Positive: authorized project_manager succeeds on independent project-scoped permission check
    checked_proj = PermissionService(db, mgr_p).require_project_permission(proj.id, "knowledge.manage")
    assert checked_proj.id == proj.id


# --------------------------------------------------------------------------- Batch B2: Same-Field Code Binding


def test_b2_same_field_multi_fragment_code_binding_and_cross_field_block():
    cits = [
        _cit(284, "RESULT_CD 码值：01 查得记录、02 系统异常、03 对方无记录。"),
        _cit(313, "对方返回查无此人记录属正常无记录响应，不得归类为系统异常。"),
        _cit(999, "OTHER_FIELD 码值：09 特殊状态。"),
    ]
    # Same-field binding (Q-569DAD7 pattern): sentence 1 names RESULT_CD & 03, sentence 2 cites [284][313]
    ans_ok = "RESULT_CD 填 03。“查无此人记录”属已收到对方无记录响应，不能计作系统异常；技术故障填 02（系统异常/技术失败）[284][313]。"
    assert grounded._identifier_gaps(ans_ok, [], cits) == []

    # Cross-field borrowing MUST be blocked: sentence 1 names OTHER_FIELD & 03, next sentence only cites RESULT_CD [284]
    ans_cross = "OTHER_FIELD 填 03。技术故障填 02 [284]。"
    gaps_cross = grounded._identifier_gaps(ans_cross, [], cits)
    assert "03" in gaps_cross

    # Fieldless uncited sentence MUST still be blocked
    ans_fieldless = "应填 03。技术故障填 02 [284]。"
    gaps_fieldless = grounded._identifier_gaps(ans_fieldless, [], cits)
    assert "03" in gaps_fieldless
