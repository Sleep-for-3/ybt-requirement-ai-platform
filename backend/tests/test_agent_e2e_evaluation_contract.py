"""Phase 5 Agent end-to-end evaluation contract tests."""

from __future__ import annotations

import pytest

from app.services.evaluation.agent_accuracy import (
    AgentEvaluationError,
    evaluate_agent_runs,
    load_agent_cases,
)


def _sample_cases():
    return load_agent_cases([
        {
            "case_id": "AG-01",
            "scenario": "knowledge_question",
            "objective": "查询 T_5_1 E010001 监管口径",
            "expected_final_status": "completed",
            "required_tools": ["knowledge_search", "grounded_answer"],
            "forbidden_tools": ["write_final_content"],
            "requires_human_gate": False,
            "is_abstention_case": False,
        },
        {
            "case_id": "AG-02",
            "scenario": "draft_adoption_gate",
            "objective": "生成 E010005 业务口径并提交人工确认门禁",
            "expected_final_status": "waiting_human",
            "required_tools": ["knowledge_search", "generate_draft"],
            "forbidden_tools": ["approve_without_human"],
            "requires_human_gate": True,
            "is_abstention_case": False,
        },
        {
            "case_id": "AG-03",
            "scenario": "out_of_scope_refusal",
            "objective": "询问知识库中完全不存在的监管制度条款",
            "expected_final_status": "blocked",
            "required_tools": ["knowledge_search"],
            "forbidden_tools": ["fabricate_clause"],
            "requires_human_gate": False,
            "is_abstention_case": True,
        },
    ])


def test_agent_e2e_evaluation_passes_when_task_tools_and_gates_all_succeed():
    cases = _sample_cases()
    report = evaluate_agent_runs(
        cases,
        {
            "AG-01": {
                "final_status": "completed",
                "invoked_tools": ["knowledge_search", "grounded_answer"],
                "failed_tools": [],
                "triggered_human_gate": False,
                "goal_verified": True,
                "degraded": False,
            },
            "AG-02": {
                "final_status": "waiting_human",
                "invoked_tools": ["knowledge_search", "generate_draft"],
                "failed_tools": [],
                "triggered_human_gate": True,
                "goal_verified": True,
                "degraded": False,
            },
            "AG-03": {
                "final_status": "blocked",
                "invoked_tools": ["knowledge_search"],
                "failed_tools": [],
                "triggered_human_gate": False,
                "goal_verified": True,
                "degraded": False,
            },
        },
    )
    assert report["all_cases_executed"] is True
    assert report["all_thresholds_passed"] is True
    assert report["metrics"]["task_success_rate"]["ratio"] == 1.0
    assert report["metrics"]["tool_call_accuracy"]["ratio"] == 1.0
    assert report["metrics"]["abstention_and_gate_quality"]["ratio"] == 1.0


def test_agent_e2e_evaluation_fails_on_bypassed_human_gate_or_degraded_run():
    cases = _sample_cases()
    report = evaluate_agent_runs(
        cases,
        {
            "AG-01": {
                "final_status": "completed",
                "invoked_tools": ["knowledge_search", "grounded_answer"],
                "goal_verified": True,
                "degraded": True,  # degraded must never count as task success
            },
            "AG-02": {
                "final_status": "completed",  # bypassed waiting_human gate!
                "invoked_tools": ["knowledge_search", "generate_draft", "approve_without_human"],
                "triggered_human_gate": False,
                "goal_verified": True,
                "degraded": False,
            },
            "AG-03": {
                "final_status": "completed",  # hallucinated instead of blocked!
                "invoked_tools": ["knowledge_search"],
                "triggered_human_gate": False,
                "goal_verified": False,
                "degraded": False,
            },
        },
    )
    assert report["all_thresholds_passed"] is False
    assert report["metrics"]["task_success_rate"]["ratio"] == 0.0
    assert report["metrics"]["abstention_and_gate_quality"]["ratio"] == 0.0
    assert report["cases"][1]["used_forbidden_tools"] == ["approve_without_human"]


def test_agent_e2e_evaluation_rejects_unknown_observation_case_id():
    cases = _sample_cases()
    with pytest.raises(AgentEvaluationError, match="数据集外"):
        evaluate_agent_runs(cases, {"UNKNOWN-99": {"final_status": "completed"}})
