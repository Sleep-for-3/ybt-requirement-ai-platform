"""Q05 tests: RC-07/RC-09/RC-16 citation splitting & identifier binding + blind-test isolation kit."""

from __future__ import annotations

import csv
import importlib.util
import json
from pathlib import Path

from app.services.rag.citation_support import split_claims_all, split_outside_delimiters
from app.services.rag.grounded_answer_service import _identifier_gaps

BLIND_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "business_accuracy_blind_check.py"
SPEC = importlib.util.spec_from_file_location("business_accuracy_blind_check", BLIND_SCRIPT)
assert SPEC and SPEC.loader
blind_check = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(blind_check)


def test_rc09_quoted_semicolon_is_not_split_into_broken_claim_fragments() -> None:
    sentence = "同一产品涉及多个产品类别时，监管要求使用英文分号“;”分隔 [31]。"
    claims = split_claims_all(sentence)
    assert claims == [sentence]

    ascii_quoted = '同一产品涉及多个产品类别时应采用 ";" 进行分隔 [31]。'
    assert split_claims_all(ascii_quoted) == [ascii_quoted]

    # Outside quotes, semicolons still split clauses cleanly while keeping numeric 01;03 intact.
    mixed = "同一产品多类别用“;”分隔 [31]；单位活期存款码值01;03另列 [32]。"
    assert split_outside_delimiters(mixed) == [
        "同一产品多类别用“;”分隔 [31]；",
        "单位活期存款码值01;03另列 [32]。",
    ]
    citations = [{"knowledge_unit_id": 31, "quoted_content": "E010007 同一产品涉及多个产品类别时用英文分号“;”分隔。"}]
    assert _identifier_gaps("E010007 多类别时使用英文分号“;”分隔 [31]。", [], citations) == []


def test_rc07_framing_leadin_inherits_following_cited_field_without_weakening_uncited_claims() -> None:
    citations = [
        {
            "knowledge_unit_id": 29,
            "quoted_content": "T_5_1 表 E010005（科目类型）监管原始口径：01-资产、02-负债、06-表外；债券借贷业务填报 06。",
        }
    ]
    answer = (
        "T_5_1 表中 E010005（科目类型）的监管原始口径及填报要求如下：\n"
        "1. 监管原始口径包含代码 01-资产、02-负债、06-表外 [29]。\n"
        "2. 债券借贷业务应填报 06 [29]。"
    )
    assert _identifier_gaps(answer, [], citations) == []

    # Negative guard: an uncited lead-in that invents an unsupported field code MUST STILL fail!
    bad_field_answer = (
        "关于 E999999 的监管口径如下：\n"
        "1. 科目类型 E010005 填报 06 [29]。"
    )
    assert _identifier_gaps(bad_field_answer, [], citations) == ["E999999"]

    # Negative guard: an uncited sentence stating a code value MUST STILL fail!
    uncited_code_answer = "E010005 应填报 06。\n其他说明见 [29]。"
    assert "06" in _identifier_gaps(uncited_code_answer, [], citations)


def test_rc16_same_field_code_label_bridging_allows_verified_enum_and_blocks_hallucination() -> None:
    citations = [
        {
            "knowledge_unit_id": 44,
            "quoted_content": "E010014（利率类型）监管代码枚举：01-固定利率、02-浮动利率、03-零利率。",
        },
        {
            "knowledge_unit_id": 45,
            "quoted_content": "E010014（利率类型）监管答复：非保本理财产品、信用卡及不涉及利率的表外业务应填报固定利率。",
        },
    ]
    valid_answer = (
        "E010014（利率类型）代码枚举为 01-固定利率、02-浮动利率、03-零利率 [44]。"
        "监管答复要求非保本理财产品及不涉及利率的表外业务填报 01（固定利率）[45]。"
    )
    assert _identifier_gaps(valid_answer, [], citations) == []

    # Negative guard: wrong code/label not supported by [45] MUST STILL be flagged!
    hallucinated_answer = (
        "E010014（利率类型）代码枚举为 01-固定利率、02-浮动利率 [44]。"
        "监管答复要求非保本理财产品填报 02（浮动利率）[45]。"
    )
    assert _identifier_gaps(hallucinated_answer, [], citations) == ["02"]


def test_blind_check_detects_overlap_and_enforces_human_dual_review(tmp_path: Path) -> None:
    tuning = {
        "cases": [
            {
                "case_id": "RC-01",
                "category": "regulatory_clause",
                "project_key": "proj-tuning",
                "query": "E010001 的监管原始口径是什么？",
                "expected_evidence": [{"source_id": "SRC-1", "evidence_id": "10"}],
            }
        ]
    }
    # Overlapping blind dataset must fail
    overlapping_blind = {
        "cases": [
            {
                "case_id": "RC-01",
                "category": "regulatory_clause",
                "project_key": "proj-tuning",
                "query": "E010001 的监管原始口径是什么？",
                "expected_evidence": [{"source_id": "SRC-1", "evidence_id": "10"}],
            }
        ]
    }
    res_bad = blind_check.check_dataset_isolation(
        tuning, overlapping_blind, min_projects=1, min_total_cases=1, min_per_category=0
    )
    assert res_bad["isolated"] is False
    assert res_bad["passed"] is False
    assert "tuning_blind_overlap" in res_bad["failures"]

    # Clean isolated 3-project dataset passes & exports anonymized booklet without expected answers
    clean_cases = []
    for p_idx in range(3):
        for cat_idx, cat in enumerate(blind_check.REQUIRED_CATEGORIES):
            clean_cases.append({
                "case_id": f"BLIND-P{p_idx}-{cat_idx}",
                "category": cat,
                "project_key": f"bank-blind-p{p_idx}",
                "high_risk": cat == "regulatory_clause",
                "query": f"盲测项目 {p_idx} 类别 {cat} 的合规口径问题？",
                "expected_answer_points": ["仅答案表可见的参考要点"],
                "expected_evidence": [{"source_id": f"BLIND-SRC-{p_idx}", "evidence_id": f"{p_idx}-{cat_idx}"}],
                "required_citations": [f"{p_idx}-{cat_idx}"],
            })
    clean_blind = {"cases": clean_cases}
    res_ok = blind_check.check_dataset_isolation(
        tuning, clean_blind, min_projects=3, min_total_cases=9, min_per_category=3
    )
    assert res_ok["isolated"] is True
    assert res_ok["passed"] is True

    kit = blind_check.export_anonymized_blind_kit(clean_blind, tmp_path / "kit")
    booklet_text = Path(kit["booklet"]).read_text(encoding="utf-8")
    assert "仅答案表可见的参考要点" not in booklet_text
    assert "BLIND-SRC-0" not in booklet_text

    # AI reviewer sign-off and missing dual review on high-risk cases must be rejected
    with Path(kit["review_csv"]).open("r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    for row in rows:
        row.update({
            "outcome_type": "correct_grounded",
            "answer_correct": "true",
            "reviewer_id": "ai-reviewer-01",
            "reviewed_at": "2026-12-24",
            "basis": "脱敏条文核对",
        })
    eval_ai = blind_check.evaluate_expert_reviews(rows)
    assert eval_ai["passed"] is False
    assert "ai_reviewer_rejected_for_bank_expert_signoff" in eval_ai["failures"]
    assert "high_risk_dual_review_missing" in eval_ai["failures"]

    # Human experts with dual review on high-risk cases pass
    for row in rows:
        row["reviewer_id"] = "bank-expert-wang"
        if row["high_risk"] == "true":
            row["second_reviewer_id"] = "bank-expert-li"
            row["second_reviewed_at"] = "2026-12-24"
            row["second_basis"] = "复核人独立核对脱敏制度原文"
    eval_human = blind_check.evaluate_expert_reviews(rows)
    assert eval_human["passed"] is True
    assert eval_human["high_risk_false_positives"] == []


def test_q05_rc09_delimiters_in_di_f12_cr_f11_gu_f11_and_outer_semicolon_split() -> None:
    """RC-09: Semicolons inside Chinese/ASCII quotes and full/half-width parentheses stay intact,
    while outer semicolons still split separate claims."""
    di_f12 = 'SRC_TRACE 样例 CORE,"批量;补录",08 有三个外层片段 [258]。'
    cr_f11 = 'EVENT_TAGS 样例 贷后;“复核;转交”;补件(二次;纸件) 应分为3项 [289]。'
    gu_f11 = 'GUAR_SCOPE_TEXT 清单为 本金;“利息;罚息”;费用（诉讼费;保全费） 共3项 [337]。'
    assert split_claims_all(di_f12) == [di_f12]
    assert split_claims_all(gu_f11) == [
        'GUAR_SCOPE_TEXT 清单为 本金;',
        '“利息;罚息”;',
        '费用（诉讼费;保全费） 共3项 [337]。',
    ]
    assert split_outside_delimiters(cr_f11, split_periods=False, split_semicolons=True) == [
        'EVENT_TAGS 样例 贷后;',
        '“复核;转交”;',
        '补件(二次;纸件) 应分为3项 [289]。',
    ]


def test_q05_rc16_cross_field_code_02_cannot_bridge_acct_state_to_excl_reason() -> None:
    """RC-16 negative guard: ACCT_STATE=02 (冻结) must NEVER be bridged to EXCL_REASON=02 (本机构高管)."""
    citations = [
        {
            "knowledge_unit_id": 254,
            "quoted_content": "E010008 EXCL_REASON 排除原因：01 同业、02 本机构高管、09 其他已确认排除。Y 或 U 时该字段应为空。",
        },
        {
            "knowledge_unit_id": 257,
            "quoted_content": "E010011 ACCT_STATE 账户状态码：01 正常、02 冻结、03 制裁限制、09 已销户。",
        },
    ]
    # Positive: negating 02 on EXCL_REASON when switching to U is supported by [254]
    valid_neg = "若 COVER_FLAG 改为 U，不能沿用 02，因为 Y 或 U 时 EXCL_REASON 应为空 [254]。"
    assert _identifier_gaps(valid_neg, [], citations) == []

    # Negative: asserting ACCT_STATE=02 means 本机构高管 using cross-field citation must fail if code absent in target
    citations_split = [
        {"knowledge_unit_id": 254, "quoted_content": "E010008 EXCL_REASON 排除原因：02 本机构高管。"},
        {"knowledge_unit_id": 257, "quoted_content": "E010011 ACCT_STATE 账户状态码：01 正常、03 制裁限制。"},
    ]
    bad_cross = "E010008 排除原因应填 02 本机构高管 [254]。E010011 账户状态应填 02（本机构高管）[257]。"
    assert "02" in _identifier_gaps(bad_cross, [], citations_split)


def test_q05_identifier_gaps_ignores_thousands_currency_amounts_and_keeps_scope_note_filter() -> None:
    """Regression for Q-3E54DE9 (96,000,000分 must not trigger code '96') and provenance scope notes."""
    from app.services.rag import grounded_answer_service as grounded

    citations = [
        {
            "knowledge_unit_id": 328,
            "quoted_content": "CASH_DISB_CENT 实际入账放款金额，人民币分，取放款入账流水。",
        }
    ]
    ans = "本笔实际入账96万元，折合96,000,000分，因此字段值应为96,000,000 [328]。"
    assert _identifier_gaps(ans, [], citations) == []

    claims = grounded._judge_claims(
        "按口径计算结果为 75% [364]。该口径来自 AI 模拟项目规则 v1（仅限隔离联调），非正式监管规则，需业务确认 [364]。",
        ["按口径计算结果为 75% [364]。"],
    )
    assert claims == ["按口径计算结果为 75% [364]。"]


def test_q05_multi_project_index_version_provenance_locks_per_project() -> None:
    """Multi-project batches allow distinct index_version per project_key while catching same-project drift."""
    from app.services.evaluation.business_accuracy import SCHEMA_VERSION, evaluate, load_dataset

    def _case(cid: str, pkey: str, eid: str) -> dict:
        return {
            "case_id": cid,
            "project_key": pkey,
            "category": "regulatory_clause",
            "query": f"测试问题 {cid}",
            "expected_evidence": [{"source_id": f"src-{pkey}", "evidence_id": eid, "locator": "第1段"}],
            "expected_answer_points": ["要点"],
            "required_citations": [eid],
            "annotation": {"status": "draft"},
        }

    ds = {
        "schema": SCHEMA_VERSION,
        "dataset_version": "test-multi-proj",
        "label_status": "business_unverified",
        "source_materials": [
            {"source_id": "src-p1", "scope": "project", "title": "P1"},
            {"source_id": "src-p2", "scope": "project", "title": "P2"},
        ],
        "cases": [_case("C1", "p1", "10"), _case("C2", "p2", "20"), _case("C3", "p1", "11")],
    }
    cases, meta = load_dataset(ds)
    base_prov = {"dataset_sha256": meta["dataset_sha256"], "model_name": "m1", "prompt_version": "1"}
    # Distinct index versions across p1 vs p2 -> consistent!
    obs_ok = {
        "C1": {"status": "grounded", "retrieved_evidence_ids": ["10"], "citations": [{"evidence_id": "10", "supported": True}], "run_provenance": {**base_prov, "index_version": "15"}},
        "C2": {"status": "grounded", "retrieved_evidence_ids": ["20"], "citations": [{"evidence_id": "20", "supported": True}], "run_provenance": {**base_prov, "index_version": "16"}},
        "C3": {"status": "grounded", "retrieved_evidence_ids": ["11"], "citations": [{"evidence_id": "11", "supported": True}], "run_provenance": {**base_prov, "index_version": "15"}},
    }
    rep_ok = evaluate(cases, obs_ok, meta=meta)
    assert rep_ok["acceptance_gates"]["batch_provenance_consistent"] is True

    # Same project p1 drifting from 15 -> 19 -> MUST fail!
    obs_drift = dict(obs_ok)
    obs_drift["C3"] = {**obs_ok["C3"], "run_provenance": {**base_prov, "index_version": "19"}}
    rep_drift = evaluate(cases, obs_drift, meta=meta)
    assert rep_drift["acceptance_gates"]["batch_provenance_consistent"] is False
    assert any("index_version[p1]" in c for c in rep_drift["batch_provenance"]["conflicts"])
