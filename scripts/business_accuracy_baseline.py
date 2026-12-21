"""从现有开发库只读生成一个明确标为 UNVERIFIED 的 60 题业务准确率基线。

题目仅根据已导入的项目资料中的字段编号、字段名称和既有字段分类生成；
不会根据检索排序反推答案。输出用于验证检索 Top-5/Top-1 链路，不能用于
声明真实业务准确率达标。
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any, Mapping

PROJECT_ID = 9
TARGET_CASES_PER_CATEGORY = 20


def _query_for(category: str, field_code: str, field_name: str, table_code: str, scenario: str = "") -> str:
    if category == "regulatory_clause":
        scoped = f"{table_code} 表中 " if table_code else ""
        return f"{scoped}{field_code}（{field_name}）的监管口径是什么？"
    if category == "field_definition":
        scoped = f"{table_code} 表中 " if table_code else ""
        return f"{scoped}{field_code}（{field_name}）的字段定义是什么？"
    return f"{scenario}场景下 {field_code}（{field_name}）的业务口径是什么？"


def build_dataset(rows: list[Mapping[str, Any]], *, project_id: int = PROJECT_ID) -> dict[str, Any]:
    by_field: dict[tuple[str, str], list[Mapping[str, Any]]] = {}
    regulatory_order: list[str] = []
    definition_order: list[str] = []
    scenario_order: list[tuple[str, str]] = []
    for row in rows:
        code = str(row.get("field_code") or "").strip().upper()
        name = str(row.get("field_name") or "").strip()
        table_code = str(row.get("table_code") or "").strip().upper()
        if not code or not name:
            continue
        if not re.fullmatch(r"[A-Z0-9_]+", code):
            continue
        if table_code and not re.fullmatch(r"[A-Z0-9_]+", table_code):
            continue
        kind = str(row.get("knowledge_type") or "").strip()
        sheet = str(row.get("sheet_name") or "").strip()
        metadata = row.get("metadata_json") if isinstance(row.get("metadata_json"), Mapping) else {}
        scenario = str(metadata.get("scenario_name") or "").strip()
        if kind == "regulatory_policy":
            by_field.setdefault(("regulatory_clause", code), []).append(row)
            if code not in regulatory_order:
                regulatory_order.append(code)
            by_field.setdefault(("field_definition", code), []).append(row)
            if code not in definition_order:
                definition_order.append(code)
        elif kind == "field_explanation" and "监管口径" in sheet:
            by_field.setdefault(("regulatory_clause", code), []).append(row)
            if code not in regulatory_order:
                regulatory_order.append(code)
        elif kind == "field_explanation" and "字段画像" in sheet:
            by_field.setdefault(("field_definition", code), []).append(row)
            if code not in definition_order:
                definition_order.append(code)
        elif kind == "business_research" and scenario:
            key = (code, scenario)
            by_field.setdefault(("metric_definition", key), []).append(row)
            if key not in scenario_order:
                scenario_order.append(key)

    cases: list[dict[str, Any]] = []

    def append_group(category: str, key: str, case_suffix: str, scenario: str = "") -> None:
        group = by_field.get((category, key)) or []
        if not group:
            return
        first = group[0]
        code = str(first["field_code"]).strip().upper()
        name = str(first["field_name"]).strip()
        table_code = str(first.get("table_code") or "").strip().upper()
        evidence = []
        for row in sorted(group, key=lambda item: int(item["unit_id"])):
            evidence.append({
                "evidence_id": str(row["unit_id"]),
                "source_id": f"document-{row.get('document_id')}",
                "locator": str(row.get("sheet_name") or "已导入字段资料"),
            })
        cases.append({
            "case_id": f"{category}-{code}-{case_suffix}",
            "project_key": f"project-{project_id}",
            "category": category,
            "query": _query_for(category, code, name, table_code, scenario),
            "expected_evidence": evidence,
            "expected_answer_points": [name],
            "required_citations": [evidence[0]["evidence_id"]],
            "annotation": {
                "status": "draft",
                "case_author": "baseline-generator",
                "expected_author": "field-metadata",
                "reviewer_id": "",
                "reviewed_at": "",
                "basis": "开发库字段元数据自动生成，待独立业务复核",
            },
        })

    for code in regulatory_order:
        if len(cases) >= TARGET_CASES_PER_CATEGORY:
            break
        append_group("regulatory_clause", code, "01")

    definition_cases = 0
    for code in definition_order:
        if definition_cases >= TARGET_CASES_PER_CATEGORY:
            break
        before = len(cases)
        append_group("field_definition", code, "01")
        definition_cases += len(cases) - before

    metric_cases = 0
    scenario_groups: dict[str, list[str]] = {}
    for code, scenario in scenario_order:
        scenario_groups.setdefault(scenario, []).append(code)
    for scenario in sorted(scenario_groups):
        for code in scenario_groups[scenario]:
            if metric_cases >= TARGET_CASES_PER_CATEGORY:
                break
            before = len(cases)
            append_group("metric_definition", (code, scenario), str(len(scenario_groups) * 1000 + metric_cases + 1).zfill(4), scenario)
            metric_cases += len(cases) - before

    counts = {name: sum(1 for case in cases if case["category"] == name) for name in ("regulatory_clause", "field_definition", "metric_definition")}
    if len(cases) != 60 or any(count != 20 for count in counts.values()):
        raise ValueError(f"基线必须为 60 题且三类各 20 题，当前 {len(cases)}: {counts}")
    duplicate_cases = [case_id for case_id, count in Counter(case["case_id"] for case in cases).items() if count > 1]
    if duplicate_cases:
        raise ValueError(f"基线 case_id 重复: {duplicate_cases}")
    source_ids = sorted({case["expected_evidence"][0]["source_id"] for case in cases})
    sources_by_id = {
        f"document-{row.get('document_id')}": {
            "source_id": f"document-{row.get('document_id')}",
            "title": f"项目 {project_id} 已导入资料 {row.get('sheet_name') or ''}".strip(),
            "scope": "project",
        }
        for row in rows
    }
    return {
        "schema": "business-accuracy-v1",
        "dataset_version": f"business-accuracy-baseline-{project_id}-60-v1",
        "label_status": "business_unverified",
        "source_materials": [sources_by_id[source_id] for source_id in source_ids],
        "cases": cases,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    backend = Path(__file__).resolve().parents[1] / "backend"
    import sys

    if str(backend) not in sys.path:
        sys.path.insert(0, str(backend))
    from sqlalchemy import text
    from app.core.database import SessionLocal

    query = text("""
        select ku.id as unit_id, ku.document_id, ku.knowledge_type,
               ku.target_field_code as field_code, ku.target_field_name as field_name,
               ku.target_table_code as table_code, ku.source_sheet_name as sheet_name,
               ku.metadata_json
        from knowledge_units ku
        where ku.project_id = :project_id and ku.enabled is true
          and ku.knowledge_type in ('regulatory_policy', 'field_explanation', 'business_research', 'technical_research')
          and nullif(trim(coalesce(ku.target_field_code, '')), '') is not null
          and nullif(trim(coalesce(ku.target_field_name, '')), '') is not null
        order by ku.knowledge_type, ku.id
    """)
    with SessionLocal() as db:
        rows = [dict(row) for row in db.execute(query, {"project_id": PROJECT_ID}).mappings()]
    dataset = build_dataset(rows)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(dataset, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"cases={len(dataset['cases'])} output={args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
