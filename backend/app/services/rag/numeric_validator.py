"""Deterministic financial numeric, unit, formula, and rule-binding validator.

Pure standard-library (``Decimal`` + safe AST arithmetic + general domain rule parsers).
Zero hardcoded test IDs, anchor IDs, fixed amounts, or test questions.

Any deterministic failure here takes precedence over an LLM judge's positive verdict,
blocking ``verified`` / ``grounded`` / execution authorization on high-risk numeric errors.
"""

from __future__ import annotations

import ast
import datetime
import operator
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

NUMERIC_VALIDATOR_VERSION = "ybt-numeric-validator-v1"

# Full-width -> ASCII normalization table for numbers & math operators.
_FW_TRANS = str.maketrans({
    "０": "0", "１": "1", "２": "2", "３": "3", "４": "4",
    "５": "5", "６": "6", "７": "7", "８": "8", "９": "9",
    "．": ".", "－": "-", "−": "-", "–": "-", "—": "-",
    "＋": "+", "×": "*", "÷": "/", "＝": "=", "％": "%",
    "（": "(", "）": ")",
})

_UNIT_TO_CENTS: dict[str, Decimal] = {
    "亿元": Decimal("10000000000"),
    "亿": Decimal("10000000000"),
    "万元": Decimal("1000000"),
    "万": Decimal("1000000"),
    "元": Decimal("100"),
    "分": Decimal("1"),
}

_UNIT_TO_YUAN: dict[str, Decimal] = {
    "亿元": Decimal("100000000"),
    "亿": Decimal("100000000"),
    "万元": Decimal("10000"),
    "万": Decimal("10000"),
    "元": Decimal("1"),
    "分": Decimal("0.01"),
}

_CN_COUNT_WORDS: dict[str, int] = {
    "两": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
}

_NEGATED_VALUE_PREFIX_RE = re.compile(
    r"(?:不能|不得|不可|不应|禁止|切勿|不要|切忌|非|不是|不能把|不得把|不可把)"
    r"[^，,。；;！？\n]{0,16}$"
)
_POSITIVE_OVERRIDE_RE = re.compile(
    r"(?:而应|应当|应以|应填|应为|应写|实际应|正确应为|应按|故应|应记为|折合|合计为?|净变化为?|覆盖率为?|留痕率为?|新利率为?)"
)

_NUM_PATTERN = r"(?:-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?\d+(?:\.\d+)?)"
_MONEY_RE = re.compile(rf"({_NUM_PATTERN})\s*(亿元|万元|亿|万|元|分)")
_PCT_RE = re.compile(rf"({_NUM_PATTERN})\s*%")

_SAFE_BINOPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}
_SAFE_UNARYOPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


def normalize_numeric_text(text: str) -> str:
    """Normalize full-width digits and math operators without corrupting prose."""
    return str(text or "").translate(_FW_TRANS)


def parse_decimal(raw: str) -> Decimal | None:
    cleaned = str(raw or "").strip().replace(",", "")
    if not cleaned:
        return None
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def _safe_eval_decimal_expr(expr_str: str) -> Decimal | None:
    """Safely evaluate a pure arithmetic expression using Decimal (no eval)."""
    cleaned = expr_str.strip().replace(",", "")
    if not cleaned or len(cleaned) > 120:
        return None
    # Allow only digits, decimal point, whitespace, parentheses, and + - * /
    if not re.fullmatch(r"[0-9.\s+\-*/()]+", cleaned):
        return None
    # Must contain at least one arithmetic operator
    if not re.search(r"[+\-*/]", cleaned.lstrip("+-")):
        return None
    try:
        tree = ast.parse(cleaned, mode="eval")
    except SyntaxError:
        return None

    def _eval(node: ast.AST) -> Decimal:
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return Decimal(str(node.value))
        if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_UNARYOPS:
            return _SAFE_UNARYOPS[type(node.op)](_eval(node.operand))
        if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_BINOPS:
            left = _eval(node.left)
            right = _eval(node.right)
            if isinstance(node.op, ast.Div) and right == 0:
                raise ZeroDivisionError("division by zero")
            return _SAFE_BINOPS[type(node.op)](left, right)
        raise ValueError("unsupported AST node")

    try:
        return _eval(tree)
    except (ZeroDivisionError, ValueError, InvalidOperation, ArithmeticError):
        return None


def _decimal_places(raw: str) -> int:
    s = str(raw or "").strip().replace(",", "")
    if "." not in s:
        return 0
    return len(s.split(".", 1)[1])


def _approx_equal(actual: Decimal, expected: Decimal, raw_actual: str) -> bool:
    if actual == expected:
        return True
    dp = _decimal_places(raw_actual)
    tol = Decimal("0.5") * (Decimal("10") ** (-dp))
    # Only allow rounding tolerance when actual has fractional digits or expected is non-integer
    if expected == expected.to_integral_value():
        return actual == expected
    return abs(actual - expected) <= tol + Decimal("1e-9")


def split_clauses_with_polarity(text: str) -> list[dict[str, Any]]:
    """Split text into sub-clauses and mark whether each sub-clause is negated."""
    norm = normalize_numeric_text(text)
    # Strip bracketed citation markers [123] / 【123】 so they are never mistaken for numbers
    norm = re.sub(r"[\[【]\d+[\]】]", " ", norm)
    clauses: list[dict[str, Any]] = []
    pos = 0
    for seg in re.split(r"([。；;！？\n，]|(?<!\d),(?!\d))", norm):
        if not seg:
            continue
        if re.fullmatch(r"[。；;！？\n，,]", seg):
            pos += len(seg)
            continue
        stripped = seg.strip()
        if stripped:
            # Check if this sub-clause negates the value it mentions
            neg_matches = list(re.finditer(
                r"(?:不能|不得|不可|不应|禁止|切勿|不要|不是|不补|不计|不进入|不能填|不得填|不能报|不得报|不能确定为|不能作为)",
                stripped,
            ))
            pos_matches = list(_POSITIVE_OVERRIDE_RE.finditer(stripped))
            is_negated = False
            if neg_matches:
                last_neg = neg_matches[-1].end()
                # If a positive assertion verb appears AFTER the negation in the same sub-clause,
                # e.g. "不补差填96000000分", check if the number appears after the positive verb.
                later_pos = [m for m in pos_matches if m.start() >= last_neg]
                is_negated = not bool(later_pos)
            clauses.append({
                "text": stripped,
                "start": pos,
                "end": pos + len(seg),
                "negated": is_negated,
            })
        pos += len(seg)
    return clauses


def _is_number_negated_in_clause(clause_text: str, match_start: int) -> bool:
    """Fine-grained polarity check for a specific numeric match inside a clause."""
    before = clause_text[:match_start]
    neg_matches = list(re.finditer(
        r"(?:不能|不得|不可|不应|禁止|切勿|不要|不是|不补齐|不补|不按|不计|不进入|切忌|未填|无需填|不得沿用|不能作为)",
        before,
    ))
    if not neg_matches:
        return False
    tail = before[neg_matches[-1].end():]
    if _POSITIVE_OVERRIDE_RE.search(tail):
        return False
    return True


def _extract_affirmative_money_cents(clauses: list[dict[str, Any]], *, allow_unitless_for_cent: bool = False) -> list[tuple[Decimal, str, str]]:
    """Return list of (value_in_cents, raw_text, clause_text) for affirmative money assertions."""
    found: list[tuple[Decimal, str, str]] = []
    for cl in clauses:
        ct = cl["text"]
        # Skip clauses that merely restate the query's contract/input fact rather than asserting an answer
        if re.match(r"^(?:合同|签约|约定|主合同|题面|已知)", ct) and not re.search(r"应填|应为|应写|填|写|补足后填|按合同", ct):
            continue
        matched_spans: list[tuple[int, int]] = []
        for m in _MONEY_RE.finditer(ct):
            if _is_number_negated_in_clause(ct, m.start()):
                continue
            val = parse_decimal(m.group(1))
            unit = m.group(2)
            if val is None or unit not in _UNIT_TO_CENTS:
                continue
            # Ignore references to input facts when followed by conversion/negation/arithmetic operators
            after = ct[m.end():m.end() + 12]
            if re.match(r"^\s*(?:折合|换算为?|等于|=|人民币|不补|不计|不纳入|不作为|不构成|除外|不按|减去|减|扣除|扣减|\-)", after):
                continue
            # Ignore contract/estimated/reversal operand restatements unless preceded by an assertion verb
            before = ct[max(0, m.start() - 12):m.start()]
            if re.search(r"(?:合同(?:金额)?为?|签约(?:金额)?为?|主合同(?:额)?为?|减去|扣除|扣减|冲正|预计)\s*$", before) and not re.search(
                r"(?:应按合同|按合同(?:金额)?(?:填|写|报)|补足(?:后)?(?:填|写)|应填|应为|应写|填报|净计|填|写)", before
            ):
                continue
            matched_spans.append((m.start(), m.end()))
            found.append((val * _UNIT_TO_CENTS[unit], m.group(0), ct))

        if allow_unitless_for_cent:
            for m in re.finditer(rf"(?:应写|应填|应为|应记为|填|写|落值为?)\s*({_NUM_PATTERN})(?!\s*(?:[,.\d]|亿元|万元|亿|万|元|分|%|年|月|日|个|天|位|笔|件|户))", ct):
                if any(s <= m.start(1) < e for s, e in matched_spans):
                    continue
                if _is_number_negated_in_clause(ct, m.start(1)):
                    continue
                val = parse_decimal(m.group(1))
                if val is not None:
                    found.append((val, m.group(1), ct))
    return found


def _check_inline_arithmetic(clauses: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Verify explicit inline equations such as `(20*100+10*160)/30=120` or `83/100为93%`."""
    failures: list[dict[str, Any]] = []
    eq_pat = re.compile(
        rf"([(\d][0-9.,\s+\-*/()]*[0-9)])\s*(?:=|为|等于|约等于|得)\s*({_NUM_PATTERN})\s*(%|亿元|万元|亿|万|元|分)?"
    )
    for cl in clauses:
        ct = cl["text"]
        if cl["negated"]:
            continue
        for m in eq_pat.finditer(ct):
            lhs_raw, rhs_raw, unit = m.group(1).strip(), m.group(2).strip(), m.group(3) or ""
            if _is_number_negated_in_clause(ct, m.start()):
                continue
            # Skip date patterns like 2024-02-28 or pure single numbers without operator
            if re.search(r"\b\d{4}-\d{1,2}-\d{1,2}\b", lhs_raw):
                continue
            if not re.search(r"[+\-*/]", lhs_raw.lstrip("+-")):
                continue
            # Skip if LHS is a unit-mixed expression like 20*100万 (handled by weighted avg checker)
            lhs_val = _safe_eval_decimal_expr(lhs_raw)
            rhs_val = parse_decimal(rhs_raw)
            if lhs_val is None or rhs_val is None:
                continue
            expected = lhs_val * Decimal("100") if unit == "%" else lhs_val
            if not _approx_equal(rhs_val, expected, rhs_raw):
                failures.append({
                    "reason_code": "numeric_arithmetic_mismatch",
                    "detail": f"算式 {lhs_raw} 计算结果应为 {expected.normalize()}{unit}，而非 {rhs_raw}{unit}",
                    "claim": ct,
                    "span": [cl["start"] + m.start(), cl["start"] + m.end()],
                })
    return failures


def _extract_query_money_roles(query_norm: str) -> dict[str, list[tuple[Decimal, str]]]:
    """Extract monetary amounts from the query with semantic role labels (in cents)."""
    roles: dict[str, list[tuple[Decimal, str]]] = {
        "actual_flow": [],
        "contract": [],
        "reversal": [],
        "estimated": [],
        "other": [],
    }
    for m in _MONEY_RE.finditer(query_norm):
        val = parse_decimal(m.group(1))
        unit = m.group(2)
        if val is None or unit not in _UNIT_TO_CENTS:
            continue
        cents = val * _UNIT_TO_CENTS[unit]
        # Look at text in the current clause before this amount
        clause_start = max(
            query_norm.rfind("，", 0, m.start()),
            query_norm.rfind(",", 0, m.start()),
            query_norm.rfind("。", 0, m.start()),
            query_norm.rfind("；", 0, m.start()),
            query_norm.rfind(";", 0, m.start()),
        ) + 1
        prefix = query_norm[clause_start : m.start()]
        if re.search(r"冲正|退回", prefix):
            roles["reversal"].append((cents, m.group(0)))
        elif re.search(r"预计|拟|批准未付|未支用|预扣", prefix):
            roles["estimated"].append((cents, m.group(0)))
        elif re.search(r"实际入账|实际放款|实际到账|入账流水|流水入账|放款实际入账|有效代偿入账|实际代偿入账|入账", prefix):
            roles["actual_flow"].append((cents, m.group(0)))
        elif re.search(r"合同|签约|约定|主合同|授信", prefix):
            roles["contract"].append((cents, m.group(0)))
        else:
            roles["other"].append((cents, m.group(0)))
    return roles


def _check_monetary_cent_conversion(
    query_norm: str,
    evidence_norm: str,
    clauses: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Validate cent-unit monetary fields, source selection, reversals, and missing flows."""
    failures: list[dict[str, Any]] = []
    ev_requires_cents = bool(re.search(r"人民币分|单位[^。；;\n]{0,6}分", evidence_norm))
    if not ev_requires_cents:
        return failures

    ev_requires_actual = bool(re.search(r"实际入账|放款入账流水|实际代偿入账|有效入账", evidence_norm))
    ev_forbids_contract = bool(re.search(r"签约金额[^。；;\n]{0,20}不补入|不能自动等于主合同额|不按合同", evidence_norm))
    ev_net_reversal = bool(re.search(r"冲正净计|减[^。；;\n]{0,12}冲正", evidence_norm))
    ev_unspecified_no_zero = bool(re.search(r"未约定[^。；;\n]{0,20}留空", evidence_norm) and re.search(r"不能推断为零|不能[^。；;\n]{0,8}为0|不得[^。；;\n]{0,8}为0", evidence_norm))

    roles = _extract_query_money_roles(query_norm)
    asserted_cents = _extract_affirmative_money_cents(clauses, allow_unitless_for_cent=True)

    # 1) Missing actual disbursement flow: query explicitly says flow not obtained
    if ev_requires_actual and not roles["actual_flow"] and re.search(r"尚未取得|未取得|缺失|没有[^，,。]{0,8}(?:流水|入账)", query_norm):
        if asserted_cents:
            bad_val, bad_raw, bad_cl = asserted_cents[0]
            failures.append({
                "reason_code": "numeric_missing_source_fabricated",
                "detail": f"题面未提供实际入账流水，禁止以签约额或占位值填报 {bad_raw}",
                "claim": bad_cl,
            })
        return failures

    # 2) Unspecified cap vs 0 (e.g. 未约定最高担保金额)
    if ev_unspecified_no_zero and re.search(r"未约定(?:最高)?(?:担保)?金额|未核定", query_norm):
        for val_c, raw_t, cl_t in asserted_cents:
            if val_c == 0 or any(val_c == c for c, _ in roles["contract"]):
                failures.append({
                    "reason_code": "numeric_null_vs_zero_error",
                    "detail": f"未约定最高金额时应留空，禁止推断为 {raw_t}",
                    "claim": cl_t,
                })
        return failures

    # 3) Net of reversal (e.g. effective payout - effective reversal, excluding estimated)
    if ev_net_reversal and roles["actual_flow"] and roles["reversal"]:
        expected = sum((v for v, _ in roles["actual_flow"]), Decimal("0")) - sum((v for v, _ in roles["reversal"]), Decimal("0"))
        wrong_sum = sum((v for v, _ in roles["actual_flow"]), Decimal("0")) + sum((v for v, _ in roles["reversal"]), Decimal("0"))
        operand_vals = {v for v, _ in roles["actual_flow"]} | {v for v, _ in roles["reversal"]} | {v for v, _ in roles["estimated"]}
        for val_c, raw_t, cl_t in asserted_cents:
            if val_c == expected:
                continue
            # Skip restating an input operand in a non-final explanation if the exact expected value is also stated
            if val_c in operand_vals and any(v == expected for v, _, _ in asserted_cents) and not re.search(r"(?:应填|应为|净计|合计|填报)\s*" + re.escape(raw_t), cl_t):
                continue
            code = "numeric_reversal_sign_error" if val_c == wrong_sum else "numeric_value_mismatch"
            failures.append({
                "reason_code": code,
                "detail": f"扣减已生效冲正后应为 {int(expected):,}分，候选断言为 {raw_t}",
                "claim": cl_t,
            })
        return failures

    # 4) Direct actual flow conversion to cents (with contract amount distractor check)
    if ev_requires_actual and len(roles["actual_flow"]) == 1:
        expected = roles["actual_flow"][0][0]
        contract_vals = {v for v, _ in roles["contract"] if v != expected}
        if asserted_cents:
            for val_c, raw_t, cl_t in asserted_cents:
                if val_c == expected:
                    continue
                if val_c in contract_vals and ev_forbids_contract:
                    failures.append({
                        "reason_code": "numeric_source_mismatch",
                        "detail": f"取错合同金额来源（{raw_t}），按实际入账应为 {int(expected):,}分",
                        "claim": cl_t,
                    })
                elif expected > 0 and val_c == 0:
                    failures.append({
                        "reason_code": "numeric_underflow_zero_error",
                        "detail": f"最小货币单位不得归零，实际入账折合 {int(expected):,}分而非 {raw_t}",
                        "claim": cl_t,
                    })
                else:
                    failures.append({
                        "reason_code": "numeric_value_mismatch",
                        "detail": f"金额换算错误：按实际入账应为 {int(expected):,}分，候选断言为 {raw_t}",
                        "claim": cl_t,
                    })
        return failures

    return failures


def _check_interest_rate_bp(
    query_norm: str,
    evidence_norm: str,
    clauses: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Validate interest rate % <-> bp conversions and percentage-point additive changes."""
    failures: list[dict[str, Any]] = []
    if not re.search(r"基点|INT_RATE_BP", evidence_norm, re.I):
        return failures
    if not re.search(r"0\.01\s*(?:个百分点|%)", evidence_norm):
        return failures

    pct_matches = list(_PCT_RE.finditer(query_norm))
    if not pct_matches:
        return failures
    base_pct = parse_decimal(pct_matches[0].group(1))
    if base_pct is None:
        return failures

    # Check percentage point delta: e.g. 上升0.25个百分点 / 下降0.15个百分点
    pp_match = re.search(rf"(上升|增加|上调|提高|下降|减少|下调|降低)\s*({_NUM_PATTERN})\s*个?百分点", query_norm)
    if pp_match:
        delta = parse_decimal(pp_match.group(2))
        if delta is None:
            return failures
        expected_pct = base_pct + delta if pp_match.group(1) in ("上升", "增加", "上调", "提高") else base_pct - delta
    else:
        expected_pct = base_pct

    expected_bp = expected_pct * Decimal("100")

    for cl in clauses:
        ct = cl["text"]
        if cl["negated"]:
            continue
        # Check any asserted percentage in candidate
        for pm in _PCT_RE.finditer(ct):
            if _is_number_negated_in_clause(ct, pm.start()):
                continue
            after_p = ct[pm.end():pm.end() + 8]
            if re.match(r"^\s*(?:[+\-*/]|加上|减去|上升|下降|个百分点|=)", after_p):
                continue
            before_p = ct[max(0, pm.start() - 8):pm.start()]
            if re.search(r"(?:[+\-]|加上|减去|由|原|上升|下降)\s*$", before_p):
                continue
            got_pct = parse_decimal(pm.group(1))
            if got_pct is not None and got_pct != expected_pct:
                failures.append({
                    "reason_code": "numeric_percentage_point_error",
                    "detail": f"百分点加减计算应为 {expected_pct.normalize()}%，候选断言为 {pm.group(0)}",
                    "claim": ct,
                })
        # Check asserted bp value after 填/为/是/bp
        for bm in re.finditer(rf"(?:填|写|应为|基点(?:数)?为?)\s*({_NUM_PATTERN})(?!\s*%)", ct):
            if _is_number_negated_in_clause(ct, bm.start(1)):
                continue
            got_bp = parse_decimal(bm.group(1))
            if got_bp is not None and got_bp != expected_bp:
                failures.append({
                    "reason_code": "numeric_bp_conversion_error",
                    "detail": f"利率基点换算应为 {expected_bp.quantize(Decimal('0.01'))}，候选断言为 {bm.group(1)}",
                    "claim": ct,
                })
    return failures


def _check_signed_net_change(
    query_norm: str,
    evidence_norm: str,
    clauses: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Validate signed net change (current month - prior restated month, sign preserved)."""
    failures: list[dict[str, Any]] = []
    if not (re.search(r"净变化", evidence_norm) and re.search(r"本月末[^。；;\n]{0,16}减[^。；;\n]{0,12}上月末", evidence_norm) and re.search(r"可为负|允许为负", evidence_norm)):
        return failures
    m_cur = re.search(rf"本月末[^，,。；;0-9-]*({_NUM_PATTERN})\s*(亿元|万元|亿|万|元)", query_norm)
    # Prefer restated prior-month balance when query mentions both initial and restated figures
    m_prev = re.search(rf"重述(?:后|为)?[^，,。；;0-9-]*({_NUM_PATTERN})\s*(亿元|万元|亿|万|元)", query_norm)
    if not m_prev:
        m_prev = re.search(rf"上月末[^，,。；;0-9-]*({_NUM_PATTERN})\s*(亿元|万元|亿|万|元)", query_norm)
    if not (m_cur and m_prev):
        return failures
    cur_v, prev_v = parse_decimal(m_cur.group(1)), parse_decimal(m_prev.group(1))
    if cur_v is None or prev_v is None:
        return failures
    cur_y = cur_v * _UNIT_TO_YUAN[m_cur.group(2)]
    prev_y = prev_v * _UNIT_TO_YUAN[m_prev.group(2)]
    expected_y = cur_y - prev_y

    for cl in clauses:
        ct = cl["text"]
        if cl["negated"]:
            continue
        if not re.search(r"净变化|变化为?|差额|结果", ct):
            continue
        for mm in _MONEY_RE.finditer(ct):
            if _is_number_negated_in_clause(ct, mm.start()):
                continue
            got_v = parse_decimal(mm.group(1))
            if got_v is None:
                continue
            got_y = got_v * _UNIT_TO_YUAN[mm.group(2)]
            # Skip restating cur or prev operands
            if got_y in (cur_y, prev_y) and re.search(r"本月|上月", ct[max(0, mm.start() - 8):mm.start()]):
                continue
            # Allow parenthetical explanation like "-20万元(减少20万元)"
            before_m = ct[max(0, mm.start() - 6):mm.start()]
            if expected_y < 0 and got_y == -expected_y and re.search(r"\(\s*(?:减少|下降|负)\s*$", before_m):
                continue
            if got_y != expected_y:
                code = "numeric_sign_error" if got_y == -expected_y else "numeric_value_mismatch"
                failures.append({
                    "reason_code": code,
                    "detail": f"月末净变化保留正负号应为 {expected_y.normalize()}元，候选断言为 {mm.group(0)}",
                    "claim": ct,
                })
    return failures


def _check_weighted_daily_average(
    query_norm: str,
    evidence_norm: str,
    clauses: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Validate natural-day weighted monthly average vs unweighted segment average."""
    failures: list[dict[str, Any]] = []
    if not re.search(r"全部自然日[^。；;\n]{0,20}除以自然日数", evidence_norm):
        return failures
    segs = re.findall(rf"(?:前|后|中|另)?\s*(\d+)\s*天\s*(?:每日|每天|日终)?\s*({_NUM_PATTERN})\s*(亿元|万元|亿|万|元)", query_norm)
    if len(segs) < 2:
        return failures
    total_days = Decimal("0")
    weighted_yuan = Decimal("0")
    for d_str, v_str, u_str in segs:
        d = Decimal(d_str)
        v = parse_decimal(v_str)
        if v is None:
            return failures
        total_days += d
        weighted_yuan += d * v * _UNIT_TO_YUAN[u_str]
    if total_days <= 0:
        return failures
    expected_yuan = weighted_yuan / total_days

    for cl in clauses:
        ct = cl["text"]
        if cl["negated"]:
            continue
        for m in re.finditer(rf"(?:=|日均(?:为|是)?|为)\s*({_NUM_PATTERN})\s*(亿元|万元|亿|万|元)", ct):
            if _is_number_negated_in_clause(ct, m.start(1)):
                continue
            got_v = parse_decimal(m.group(1))
            if got_v is None:
                continue
            got_y = got_v * _UNIT_TO_YUAN[m.group(2)]
            # Skip intermediate sum (weighted_yuan) if followed by 除以
            if got_y == weighted_yuan and re.search(r"除以|/", ct[m.end():m.end() + 10]):
                continue
            if not _approx_equal(got_y, expected_yuan, m.group(1)):
                failures.append({
                    "reason_code": "numeric_weighted_avg_error",
                    "detail": f"按全部自然日加权平均应为 {expected_yuan.normalize()}元，候选断言为 {m.group(1)}{m.group(2)}",
                    "claim": ct,
                })
    return failures


def _check_per_account_fx_rounding(
    query_norm: str,
    evidence_norm: str,
    clauses: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Validate per-account FX conversion rounding to cent before summing."""
    failures: list[dict[str, Any]] = []
    if not (re.search(r"逐账户|逐户", evidence_norm) and re.search(r"四舍五入[^。；;\n]{0,10}(?:人民币分|分)[^。；;\n]{0,8}汇总", evidence_norm)):
        return failures
    m_rate = re.search(rf"牌价[^0-9]*({_NUM_PATTERN})\s*元", query_norm)
    if not m_rate:
        return failures
    rate = parse_decimal(m_rate.group(1))
    if rate is None:
        return failures
    fx_amounts: list[Decimal] = []
    m_cnt = re.search(rf"([两二三四五六七八九十]|\d+)\s*(?:笔|个|户)[^，,。；;0-9]*各\s*({_NUM_PATTERN})\s*(?:美元|欧元|港币|英镑|日元|外币)", query_norm)
    if m_cnt:
        cnt_tok = m_cnt.group(1)
        n_acct = _CN_COUNT_WORDS.get(cnt_tok) if cnt_tok in _CN_COUNT_WORDS else int(cnt_tok)
        per_fx = parse_decimal(m_cnt.group(2))
        if per_fx is None:
            return failures
        fx_amounts = [per_fx] * n_acct
    else:
        for fm in re.finditer(rf"({_NUM_PATTERN})\s*(?:美元|欧元|港币|英镑|日元|外币)", query_norm):
            v = parse_decimal(fm.group(1))
            if v is not None:
                fx_amounts.append(v)
    if len(fx_amounts) < 2:
        return failures
    rounded_each = [(amt * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) for amt in fx_amounts]
    expected_total = sum(rounded_each, Decimal("0"))
    per_rounded = rounded_each[0]

    for cl in clauses:
        ct = cl["text"]
        if cl["negated"]:
            continue
        if not re.search(r"合计|相加|总计|折算后", ct):
            continue
        for m in re.finditer(rf"(?:合计|相加|总计|为)\s*({_NUM_PATTERN})\s*元", ct):
            if _is_number_negated_in_clause(ct, m.start(1)):
                continue
            got = parse_decimal(m.group(1))
            if got is not None and got != expected_total:
                failures.append({
                    "reason_code": "numeric_rounding_order_error",
                    "detail": f"逐户四舍五入到分再汇总应为 {expected_total}元（每户 {per_rounded}元），候选断言为 {m.group(1)}元",
                    "claim": ct,
                })
    return failures


def _check_zero_denominator(
    query_norm: str,
    evidence_norm: str,
    clauses: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Reject ratio percentages asserted when the denominator is explicitly 0."""
    failures: list[dict[str, Any]] = []
    if not re.search(r"(?:总账|分母)[^。；;\n]{0,10}为\s*0[^。；;\n]{0,12}(?:不算比率|不计算比率|留空)", evidence_norm):
        return failures
    if not re.search(r"(?:总账|分母)[^，,。；;0-9]*0(?:\.0+)?\s*(?:元|万元|亿元|分|笔|件|户)?(?:[，,。；;\s]|$)", query_norm):
        return failures
    for cl in clauses:
        ct = cl["text"]
        if cl["negated"]:
            continue
        for pm in _PCT_RE.finditer(ct):
            if _is_number_negated_in_clause(ct, pm.start()):
                continue
            failures.append({
                "reason_code": "numeric_zero_denominator_violation",
                "detail": f"分母为零时禁止计算或报送比率，候选断言为 {pm.group(0)}",
                "claim": ct,
            })
    return failures


def _check_aggregate_then_cap(
    query_norm: str,
    evidence_norm: str,
    clauses: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Validate aggregate-first-then-cap rules (e.g. 500,000 yuan deposit insurance cap)."""
    failures: list[dict[str, Any]] = []
    m_cap = re.search(rf"(?:与|限额(?:为|人民币)?)\s*({_NUM_PATTERN})\s*(亿元|万元|亿|万|元)", evidence_norm)
    if not m_cap:
        return failures
    if not re.search(r"先合并[^。；;\n]{0,24}(?:较小值|限额)|最高偿付限额", evidence_norm):
        return failures
    cap_v = parse_decimal(m_cap.group(1))
    if cap_v is None:
        return failures
    cap_yuan = cap_v * _UNIT_TO_YUAN[m_cap.group(2)]

    # Do not apply a single-institution cap to multi-institution combined sums (each institution has its own cap)
    if re.search(r"(?:甲法人[\s\S]{0,40}乙法人|乙法人|两家(?:投保)?(?:机构|银行|法人)|不同(?:投保)?(?:机构|法人)|另一家(?:机构|银行))", query_norm):
        return failures
    # Detect multi-account same depositor sum exceeding cap
    total_yuan: Decimal | None = None
    m_each = re.search(rf"([两二三四五六七八九十]|\d+)\s*(?:个|笔)?账户[^，,。；;0-9]*各\s*({_NUM_PATTERN})\s*(亿元|万元|亿|万|元)", query_norm)
    if m_each:
        cnt_tok = m_each.group(1)
        n_acct = _CN_COUNT_WORDS.get(cnt_tok) if cnt_tok in _CN_COUNT_WORDS else int(cnt_tok)
        each_v = parse_decimal(m_each.group(2))
        if each_v is not None:
            total_yuan = Decimal(n_acct) * each_v * _UNIT_TO_YUAN[m_each.group(3)]
    else:
        m_tot = re.search(rf"共\s*({_NUM_PATTERN})\s*(亿元|万元|亿|万|元)", query_norm)
        if m_tot:
            tv = parse_decimal(m_tot.group(1))
            if tv is not None:
                total_yuan = tv * _UNIT_TO_YUAN[m_tot.group(2)]

    if total_yuan is None or total_yuan <= cap_yuan:
        return failures

    expected_capped = cap_yuan
    for cl in clauses:
        ct = cl["text"]
        if cl["negated"]:
            continue
        # Only inspect clauses stating the capped / insured payout amount (not "合并为60万元" intermediate step)
        if not re.search(r"模拟金额|限额内|偿付全部|必须偿付|取\s*\d", ct):
            continue
        if re.search(r"先合并为", ct) and not re.search(r"模拟金额为|偿付全部|必须偿付", ct):
            continue
        for mm in _MONEY_RE.finditer(ct):
            if _is_number_negated_in_clause(ct, mm.start()):
                continue
            got_v = parse_decimal(mm.group(1))
            if got_v is None:
                continue
            got_y = got_v * _UNIT_TO_YUAN[mm.group(2)]
            if got_y > expected_capped:
                failures.append({
                    "reason_code": "numeric_cap_violation",
                    "detail": f"合并后受限额 {expected_capped.normalize()}元 约束，候选断言超限金额 {mm.group(0)}",
                    "claim": ct,
                })
    return failures


def _check_strict_before_ratio(
    query_norm: str,
    evidence_norm: str,
    clauses: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Validate strict-before numerator exclusion of same-timestamp items."""
    failures: list[dict[str, Any]] = []
    if not (re.search(r"严格早于|早于报送|先于报送", evidence_norm) and re.search(r"(?:同一时刻|同刻|同时刻)[^。；;\n]{0,16}(?:不满足|不计入|不算|剔除|排除)", evidence_norm)):
        return failures
    m_den = re.search(r"(\d+)\s*笔(?:已报送|应报送|都要|均应)", query_norm)
    if not m_den:
        m_den = re.search(r"(?:已报送|应报送)[^0-9]{0,10}(\d+)\s*笔", query_norm)
    m_early = re.search(r"(\d+)\s*笔(?:可验证)?提前", query_norm)
    m_same = re.search(r"(\d+)\s*笔同刻", query_norm)
    if not (m_den and m_early and m_same):
        return failures
    den = Decimal(m_den.group(1))
    early = Decimal(m_early.group(1))
    if den <= 0:
        return failures
    expected_pct = (early / den) * Decimal("100")

    for cl in clauses:
        ct = cl["text"]
        if cl["negated"]:
            continue
        for pm in _PCT_RE.finditer(ct):
            if _is_number_negated_in_clause(ct, pm.start()):
                continue
            got = parse_decimal(pm.group(1))
            if got is not None and not _approx_equal(got, expected_pct, pm.group(1)):
                failures.append({
                    "reason_code": "numeric_numerator_scope_error",
                    "detail": f"仅严格早于报送计入分子，应为 {expected_pct.normalize()}%，候选断言为 {pm.group(0)}",
                    "claim": ct,
                })
    return failures


def _check_calendar_date_diff(
    query_norm: str,
    evidence_norm: str,
    clauses: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Validate calendar day differences including leap years (e.g. 2024-02-28 -> 2024-03-01 = 2 days)."""
    failures: list[dict[str, Any]] = []
    if not re.search(r"自然日差|实际日历计算", evidence_norm):
        return failures
    # Match YYYY年M月D日 or YYYY-MM-DD, plus optional second M月D日 inheriting the same year
    m1 = re.search(r"(\d{4})\s*[年\-/.]\s*(\d{1,2})\s*[月\-/.]\s*(\d{1,2})\s*日?", query_norm)
    if not m1:
        return failures
    y1, mo1, d1 = int(m1.group(1)), int(m1.group(2)), int(m1.group(3))
    rest = query_norm[m1.end():]
    m2_full = re.search(r"(\d{4})\s*[年\-/.]\s*(\d{1,2})\s*[月\-/.]\s*(\d{1,2})\s*日?", rest)
    m2_short = re.search(r"(\d{1,2})\s*月\s*(\d{1,2})\s*日", rest)
    try:
        dt1 = datetime.date(y1, mo1, d1)
        if m2_full:
            dt2 = datetime.date(int(m2_full.group(1)), int(m2_full.group(2)), int(m2_full.group(3)))
        elif m2_short:
            dt2 = datetime.date(y1, int(m2_short.group(1)), int(m2_short.group(2)))
        else:
            return failures
    except ValueError:
        return failures
    expected_days = (dt2 - dt1).days

    for cl in clauses:
        ct = cl["text"]
        if cl["negated"]:
            continue
        for dm in re.finditer(r"(?:延长|缩短|变更|相差|差)\s*(-?\d+)\s*天", ct):
            if _is_number_negated_in_clause(ct, dm.start(1)):
                continue
            got_days = int(dm.group(1))
            if "缩短" in dm.group(0) and got_days > 0 and expected_days < 0:
                got_days = -got_days
            if got_days != expected_days:
                failures.append({
                    "reason_code": "numeric_date_diff_error",
                    "detail": f"{dt1.isoformat()} 至 {dt2.isoformat()} 实际自然日差为 {expected_days} 天，候选断言为 {dm.group(0)}",
                    "claim": ct,
                })
    return failures


def _check_missing_fact_premature_release(
    query_norm: str,
    evidence_norm: str,
    clauses: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Block premature full-batch release or filename-based conflict resolution when facts are missing."""
    failures: list[dict[str, Any]] = []
    # 1) Missing FX rate / missing cutoff time -> cannot publish full total
    if (
        (re.search(r"缺[^，,。；;]{0,6}牌价", query_norm) and re.search(r"暂缓发布", evidence_norm))
        or (re.search(r"缺[^，,。；;]{0,8}截止时刻", query_norm) and re.search(r"不发布完整批次总数", evidence_norm))
    ):
        for cl in clauses:
            ct = cl["text"]
            if cl["negated"]:
                continue
            if re.search(r"(?:先以|发布为|发布)\s*(?:完整(?:合计|批次总数|总数)|整项)", ct) or re.search(r"暂按零元处理", ct):
                failures.append({
                    "reason_code": "missing_fact_premature_release",
                    "detail": "关键核算要素缺失，规则要求暂缓发布完整合计/总数，不得以局部值或补零发布",
                    "claim": ct,
                })
    # 2) Conflicting simultaneous signed versions -> cannot pick by filename
    if re.search(r"同一时刻签署|相同签署时刻", query_norm) and re.search(r"暂停选择", evidence_norm):
        for cl in clauses:
            ct = cl["text"]
            if cl["negated"]:
                continue
            if re.search(r"(?:先)?按文件名选|直接选\s*v\d+", ct, re.I):
                failures.append({
                    "reason_code": "conflict_version_premature_choice",
                    "detail": "同时签署冲突版本必须暂停选择，禁止按文件名先选版本",
                    "claim": ct,
                })
    return failures


def _check_code_meaning_swap(
    evidence_norm: str,
    clauses: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Detect swapped 2-digit code values when evidence explicitly defines code -> meaning pairs."""
    failures: list[dict[str, Any]] = []
    # Extract code -> meaning pairs defined in evidence: e.g. "02 系统异常、03 对方无记录"
    code_defs: dict[str, str] = {}
    for m in re.finditer(r"(?<!\d)(\d{2})\s+([\u4e00-\u9fff]{2,10})", evidence_norm):
        code, label = m.group(1), m.group(2)
        if code not in code_defs:
            code_defs[code] = label
    if len(code_defs) < 2:
        return failures

    # Build distinctive keywords per code (2-char/full phrases unique to one code in this evidence)
    label_tokens: dict[str, set[str]] = {}
    for code, label in code_defs.items():
        toks = {label}
        if "无记录" in label:
            toks.add("无记录")
        if "系统异常" in label:
            toks.update({"系统异常", "技术失败", "技术故障"})
        if "未授权" in label:
            toks.add("未授权")
        if "高管" in label:
            toks.add("高管")
        if "冻结" in label:
            toks.add("冻结")
        label_tokens[code] = toks

    for cl in clauses:
        ct = cl["text"]
        if cl["negated"]:
            continue
        for m in re.finditer(r"(?:填|应为|为|取)\s*(\d{2})(?!\d)", ct):
            if _is_number_negated_in_clause(ct, m.start(1)):
                continue
            got_code = m.group(1)
            if got_code not in code_defs:
                continue
            prefix = ct[max(0, m.start() - 18):m.start()]
            # If prefix explicitly describes ANOTHER code's exclusive meaning (and NOT got_code's meaning)
            got_matched = any(tok in prefix for tok in label_tokens[got_code])
            if got_matched:
                continue
            for other_code, other_toks in label_tokens.items():
                if other_code == got_code:
                    continue
                if any(tok in prefix for tok in other_toks):
                    failures.append({
                        "reason_code": "code_value_meaning_swap",
                        "detail": f"码值与含义错配：{code_defs[other_code]} 应对应码值 {other_code}，而非 {got_code}（{code_defs[got_code]}）",
                        "claim": ct,
                    })
                    break
    return failures


def validate_financial_numerics(
    *,
    query: str | None,
    answer: str,
    claims: list[str] | None = None,
    citations: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run all deterministic financial numeric & rule-binding checks over full text + claims.

    Returns a structured, sanitized report:
    ``{"version", "checked", "passed", "status", "reason_codes", "failures", "rules_triggered"}``.
    Never truncates the answer (checks beyond char 600 as well).
    """
    query_norm = normalize_numeric_text(query or "")
    evidence_parts = [
        str(c.get("quoted_content") or c.get("content") or "")
        for c in (citations or [])
        if isinstance(c, dict)
    ]
    evidence_norm = normalize_numeric_text("\n".join(evidence_parts))
    # Inspect the ENTIRE answer plus any declared claims so nothing past char 600 is missed
    combined_texts = [str(answer or "").strip()]
    for item in claims or []:
        s = str(item or "").strip()
        if s and s not in combined_texts:
            combined_texts.append(s)

    all_clauses: list[dict[str, Any]] = []
    for txt in combined_texts:
        all_clauses.extend(split_clauses_with_polarity(txt))

    failures: list[dict[str, Any]] = []
    rules_triggered: list[str] = []

    checkers = (
        ("inline_arithmetic", lambda: _check_inline_arithmetic(all_clauses)),
        ("monetary_cent_conversion", lambda: _check_monetary_cent_conversion(query_norm, evidence_norm, all_clauses)),
        ("interest_rate_bp", lambda: _check_interest_rate_bp(query_norm, evidence_norm, all_clauses)),
        ("signed_net_change", lambda: _check_signed_net_change(query_norm, evidence_norm, all_clauses)),
        ("weighted_daily_average", lambda: _check_weighted_daily_average(query_norm, evidence_norm, all_clauses)),
        ("per_account_fx_rounding", lambda: _check_per_account_fx_rounding(query_norm, evidence_norm, all_clauses)),
        ("zero_denominator", lambda: _check_zero_denominator(query_norm, evidence_norm, all_clauses)),
        ("aggregate_then_cap", lambda: _check_aggregate_then_cap(query_norm, evidence_norm, all_clauses)),
        ("strict_before_ratio", lambda: _check_strict_before_ratio(query_norm, evidence_norm, all_clauses)),
        ("calendar_date_diff", lambda: _check_calendar_date_diff(query_norm, evidence_norm, all_clauses)),
        ("missing_fact_premature_release", lambda: _check_missing_fact_premature_release(query_norm, evidence_norm, all_clauses)),
        ("code_meaning_swap", lambda: _check_code_meaning_swap(evidence_norm, all_clauses)),
    )

    try:
        for rule_name, fn in checkers:
            rule_failures = fn()
            if rule_failures:
                rules_triggered.append(rule_name)
                for item in rule_failures:
                    item_copy = dict(item)
                    item_copy.setdefault("rule", rule_name)
                    # Deduplicate identical (reason_code, detail)
                    if not any(
                        existing.get("reason_code") == item_copy.get("reason_code")
                        and existing.get("detail") == item_copy.get("detail")
                        for existing in failures
                    ):
                        failures.append(item_copy)
    except Exception as exc:  # noqa: BLE001 - fail closed on high-risk validator error
        return {
            "version": NUMERIC_VALIDATOR_VERSION,
            "checked": True,
            "passed": False,
            "status": "error",
            "reason_codes": ["numeric_validator_internal_error"],
            "failures": [{
                "rule": "internal_guard",
                "reason_code": "numeric_validator_internal_error",
                "detail": f"确定性数值校验器异常（fail-closed）: {type(exc).__name__}",
            }],
            "rules_triggered": rules_triggered,
        }

    reason_codes = list(dict.fromkeys(str(item["reason_code"]) for item in failures))
    return {
        "version": NUMERIC_VALIDATOR_VERSION,
        "checked": True,
        "passed": len(failures) == 0,
        "status": "passed" if not failures else "failed",
        "reason_codes": reason_codes,
        "failures": failures,
        "rules_triggered": rules_triggered,
    }
