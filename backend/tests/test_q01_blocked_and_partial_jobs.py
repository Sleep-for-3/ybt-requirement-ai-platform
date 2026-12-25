"""Q01 regression tests: blocked, partial, failed, cancelled jobs & pre-submit context budget."""

from __future__ import annotations

from sqlalchemy import select

from app.api import jobs as jobs_api
from app.models import (
    BackgroundJob,
    BackgroundJobItem,
    Institution,
    InstitutionMembership,
    Project,
    ProjectMembership,
    ProductScenario,
    ScenarioBusinessMapping,
    TargetField,
    TargetTable,
    User,
)
from app.services.mapping.context_adapters import format_context_budget_guidance
from app.services.mapping.generator_context import GenerationBlockedError
from app.services.task_queue.inline import InlineTaskQueue, resolve_terminal_job_status


def test_resolve_terminal_job_status_distinguishes_blocked_partial_failed_cancelled_and_completed() -> None:
    status_all_blocked, err_blocked = resolve_terminal_job_status(
        {
            "success_count": 0,
            "failed_count": 0,
            "blocked_count": 1,
            "total_count": 1,
            "blocked_reason": "生成被拦截（CONTEXT_FACT_LIMIT_EXCEEDED）：事实 53 条（上限 30 条）",
        }
    )
    assert status_all_blocked == "blocked"
    assert err_blocked and "53 条" in err_blocked

    status_partial_blocked, err_pb = resolve_terminal_job_status(
        {"success_count": 2, "failed_count": 0, "blocked_count": 1, "total_count": 3}
    )
    assert status_partial_blocked == "partially_completed"
    assert err_pb is None

    status_partial_failed, err_pf = resolve_terminal_job_status(
        {"success_count": 1, "failed_count": 1, "blocked_count": 0, "total_count": 2}
    )
    assert status_partial_failed == "partially_completed"
    assert err_pf is None

    status_all_failed, err_f = resolve_terminal_job_status(
        {"success_count": 0, "failed_count": 2, "blocked_count": 0, "total_count": 2}
    )
    assert status_all_failed == "failed"
    assert err_f == "All items failed"

    status_cancelled, err_c = resolve_terminal_job_status(
        {"success_count": 0, "failed_count": 0, "blocked_count": 0, "cancelled_count": 2, "total_count": 2}
    )
    assert status_cancelled == "cancelled"
    assert err_c is None

    status_completed, err_ok = resolve_terminal_job_status(
        {"success_count": 3, "failed_count": 0, "blocked_count": 0, "total_count": 3}
    )
    assert status_completed == "completed"
    assert err_ok is None


def test_format_context_budget_guidance_reports_facts_chars_and_narrowing_hints() -> None:
    guidance = format_context_budget_guidance(
        {
            "limit": 6000,
            "used": 4038,
            "remaining": 1962,
            "complete": False,
            "facts_available": 53,
            "facts_included": 30,
            "facts_omitted": 23,
            "truncation_reason": "fact_limit_reached",
        },
        reasons=["CONTEXT_FACT_LIMIT_EXCEEDED"],
    )
    assert guidance["over_budget"] is True
    assert guidance["facts_available"] == 53
    assert guidance["facts_omitted"] == 23
    assert "53 条" in str(guidance["summary_text"])
    assert "4038 / 6000" in str(guidance["summary_text"])
    assert guidance["blocked_reason"] and "CONTEXT_FACT_LIMIT_EXCEEDED" in str(guidance["blocked_reason"])
    assert len(guidance["narrowing_suggestions"]) >= 2


def _seed_q01_mappings(db_session, count: int = 3):
    inst = Institution(institution_name="Q01 Bank", institution_code="Q01BANK", status="active")
    db_session.add(inst)
    db_session.flush()
    user = User(
        username="q01_editor",
        email="q01@example.com",
        display_name="Q01 Editor",
        password_hash="x",
        status="active",
    )
    db_session.add(user)
    db_session.flush()
    db_session.add(
        InstitutionMembership(
            institution_id=inst.id,
            user_id=user.id,
            role="member",
            status="active",
        )
    )
    project = Project(
        institution_id=inst.id,
        name="Q01 Project",
    )
    db_session.add(project)
    db_session.flush()
    db_session.add(
        ProjectMembership(
            project_id=project.id,
            user_id=user.id,
            project_role="project_manager",
            status="active",
        )
    )
    table = TargetTable(project_id=project.id, table_code="T_Q01", table_name="Q01表")
    db_session.add(table)
    db_session.flush()
    scenario = ProductScenario(project_id=project.id, scenario_code="SC_Q01", scenario_name="默认场景")
    db_session.add(scenario)
    db_session.flush()

    mappings = []
    for idx in range(count):
        field = TargetField(
            project_id=project.id,
            target_table_id=table.id,
            field_code=f"F_Q01_{idx}",
            field_name=f"字段{idx}",
        )
        db_session.add(field)
        db_session.flush()
        mapping = ScenarioBusinessMapping(
            project_id=project.id,
            target_field_id=field.id,
            scenario_id=scenario.id,
            ai_generated_content=f"历史旧稿-{idx}",
            business_confirm_status="draft",
        )
        db_session.add(mapping)
        db_session.flush()
        mappings.append(mapping)
    db_session.commit()
    return inst, user, project, mappings


def test_inline_queue_marks_all_blocked_batch_job_as_blocked_and_preserves_old_draft(
    db_session, monkeypatch
) -> None:
    inst, user, project, mappings = _seed_q01_mappings(db_session, count=1)
    monkeypatch.setattr(jobs_api, "notify_user", lambda *a, **k: None)

    async def always_blocked(db, mapping_id, **kwargs):
        raise GenerationBlockedError(
            ["CONTEXT_FACT_LIMIT_EXCEEDED"],
            context_budget={
                "limit": 6000,
                "used": 4038,
                "remaining": 1962,
                "complete": False,
                "facts_available": 53,
                "facts_included": 30,
                "facts_omitted": 23,
                "truncation_reason": "fact_limit_reached",
            },
        )

    queue = InlineTaskQueue()
    job = queue.enqueue(
        db_session,
        job_type="batch_ai_generation_business",
        institution_id=inst.id,
        project_id=project.id,
        created_by=user.id,
        idempotency_key="q01-all-blocked",
        payload_summary={"mapping_ids": [mappings[0].id]},
        handler=lambda db, j: jobs_api._draft_handler(db, j, ScenarioBusinessMapping, always_blocked),
    )

    assert job.status == "blocked"
    summary = job.result_summary_json
    assert summary["success_count"] == 0
    assert summary["failed_count"] == 0
    assert summary["blocked_count"] == 1
    assert summary["total_count"] == 1
    assert "53 条" in str(summary["blocked_reason"])
    assert summary["context_budget"]["facts_omitted"] == 23
    assert job.error_message and "CONTEXT_FACT_LIMIT_EXCEEDED" in job.error_message

    # Historical draft was NOT touched or overwritten
    db_session.refresh(mappings[0])
    assert mappings[0].ai_generated_content == "历史旧稿-0"


def test_inline_queue_counts_mixed_partial_batch_accurately(db_session, monkeypatch) -> None:
    inst, user, project, mappings = _seed_q01_mappings(db_session, count=3)
    monkeypatch.setattr(jobs_api, "notify_user", lambda *a, **k: None)

    async def mixed_generator(db, mapping_id, **kwargs):
        if mapping_id == mappings[0].id:
            row = db.get(ScenarioBusinessMapping, mapping_id)
            row.ai_generated_content = "本次新生成-0"
            db.commit()
            return row
        if mapping_id == mappings[1].id:
            raise GenerationBlockedError(
                ["CONTEXT_PROMPT_LIMIT_EXCEEDED"],
                context_budget={"limit": 6000, "used": 6000, "remaining": 0, "complete": False, "facts_available": 20, "facts_included": 20, "facts_omitted": 0, "truncation_reason": "prompt_limit_reached"},
            )
        raise RuntimeError("transient llm failure")

    queue = InlineTaskQueue()
    job = queue.enqueue(
        db_session,
        job_type="batch_ai_generation_business",
        institution_id=inst.id,
        project_id=project.id,
        created_by=user.id,
        idempotency_key="q01-mixed-partial",
        payload_summary={"mapping_ids": [m.id for m in mappings]},
        handler=lambda db, j: jobs_api._draft_handler(db, j, ScenarioBusinessMapping, mixed_generator),
    )

    assert job.status == "partially_completed"
    summary = job.result_summary_json
    assert summary["success_count"] == 1
    assert summary["blocked_count"] == 1
    assert summary["failed_count"] == 1
    assert summary["total_count"] == 3
    assert summary["success_count"] + summary["blocked_count"] + summary["failed_count"] == summary["total_count"]

    items = list(
        db_session.scalars(
            select(BackgroundJobItem).where(BackgroundJobItem.background_job_id == job.id)
        ).all()
    )
    assert {item.status for item in items} == {"completed", "blocked", "failed"}
