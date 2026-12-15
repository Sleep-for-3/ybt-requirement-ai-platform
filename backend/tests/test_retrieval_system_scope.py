"""Reporting-system recognition (nightly task, package C).

The conversion Q&A rows for EAST and 1104 share the same data item and nearly
the same wording, so a single-system question used to rank the other system's
row first. These tests pin detection and unit labelling; the ranking effect is
verified by the replay script (`stale_index_probe` and per-case ranks).
"""

from app.services.retrieval.query_expansion import (
    business_terms, detect_systems, extract_table_codes, matches_table_code, matching_business_term, unit_system,
)


def test_business_terms_respect_comparisons_and_exclusions():
    assert "累计逾期" in business_terms("历次逾期合计多少天？")
    assert "交易发生日" in business_terms("昨天消费，消费当天的日期怎么取？")
    assert "客户编号" in business_terms("不查证件号码，只问客户号")
    assert "住房按揭" not in business_terms("公积金中心委托银行办理的房贷")
    assert not business_terms("只查授信额度编号，和合同金额无关")
    assert not business_terms("收款方和付款方分别是谁？")
    assert not business_terms("公积金贷款和商业住房贷款的差异")
    assert not business_terms("交易日期与记账日分别怎么报？")
    assert not business_terms("原币金额和折人民币金额分别怎么取？")
    assert "原币金额" in business_terms("未折算前的外币金额")
    terms = business_terms("商业房贷怎么报？")
    assert matching_business_term(terms, "公积金住房贷款", "") is None
    assert matching_business_term(terms, "商业住房贷款", "") == "住房贷款"


def test_reporting_codes_in_chinese_questions_keep_identifier_boundaries():
    assert detect_systems("请比较g0902表和YBT的East转换") == {"1104", "ybt", "east"}
    assert detect_systems("FORECAST NORTHEAST 110400 G110001") == set()
    assert extract_table_codes("查G01表、g0902表和8.13的口径") == {"G01", "G0902", "8.13"}
    assert extract_table_codes("V2.0.0、A_G01、G01070、3.25%") == set()


def test_main_and_secondary_table_codes_require_an_exact_match():
    assert matches_table_code("表号（主）：G01", None, {"G01"})
    assert matches_table_code("表号(副): 8.13", None, {"8.13"})
    assert matches_table_code("贷款余额", "g0902", {"G0902"})
    assert not matches_table_code("表号（主）：G0107；表号（副）：8.13", None, {"G01", "8.1"})
    assert not matches_table_code("报送比例为8.13%", None, {"8.13"})


def test_detect_systems_recognises_single_system_questions():
    assert detect_systems("EAST 的其他自定义合作方式怎么转成一表通码值？") == {"east", "ybt"}
    assert detect_systems("1104 表里合作方式的码值怎么设置？") == {"1104"}
    assert detect_systems("一表通 F250007 的码值规则是什么？") == {"ybt"}


def test_detect_systems_recognises_cross_system_questions():
    assert detect_systems("互联网贷款合作方式在 EAST 和 1104 转换中分别有哪些码值设置问题？") == {"east", "1104"}
    assert detect_systems("EAST 与 1104 的口径差异") == {"east", "1104"}


def test_detect_systems_returns_empty_for_unscoped_questions():
    assert detect_systems("合作方式有哪些码值？") == set()
    assert detect_systems("合作机构类型有哪些？") == set()
    assert detect_systems("") == set()


def test_unit_system_prefers_sheet_then_question_id():
    assert unit_system("转EAST问答", "问题编号：EAST_2024091200044") == "east"
    assert unit_system("转1104问答", "问题编号：1104_2024051000013") == "1104"
    assert unit_system("一表通制度问答", "问题编号：YBZD_2024080900154") == "ybt"
    # Sheet missing from metadata: fall back to the question id prefix.
    assert unit_system(None, "流程状态：已办结；问题编号：EAST_2024091200044") == "east"
    assert unit_system(None, "问题编号：1104_2024051000013") == "1104"
    assert unit_system(None, "问题编号：YBZD_2024080900154") == "ybt"


def test_unit_system_returns_none_when_no_system_is_known():
    assert unit_system(None, "合作方式按 01-10 报送") is None
    assert unit_system("", "") is None
