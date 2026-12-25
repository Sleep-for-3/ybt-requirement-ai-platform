from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from app.core.database import get_db
from app.main import app
from app.models import (
    Institution,
    InstitutionMembership,
    ProductScenario,
    Project,
    ProjectMembership,
    ScenarioBusinessMapping,
    ScenarioTechnicalLineage,
    TargetField,
    TargetTable,
    User,
)
from app.services.auth.jwt import create_token
from app.services.governance.scenario_review import get_or_create_review_package
from app.services.governance.workflow import start_workflow


def _auth_header(user_id: int) -> dict[str, str]:
    token, _ = create_token(user_id, "access", timedelta(hours=1))
    return {"Authorization": f"Bearer {token}"}


def test_calibration_queue_pagination_filtering_rbac_and_enriched_me_tasks(db_session) -> None:
    db = db_session
    inst = Institution(institution_code="UI1-TST", institution_name="UI1测试银行", institution_type="bank", status="active")
    db.add(inst)
    db.flush()

    u_biz = User(username="ui1_test_biz", display_name="测试业务", email="ui1_test_biz@test.local", status="active")
    u_rev = User(username="ui1_test_rev", display_name="测试复核", email="ui1_test_rev@test.local", status="active")
    u_other = User(username="ui1_test_other", display_name="无权成员", email="ui1_test_other@test.local", status="active")
    db.add_all([u_biz, u_rev, u_other])
    db.flush()

    for u in (u_biz, u_rev, u_other):
        db.add(InstitutionMembership(institution_id=inst.id, user_id=u.id, role="member", status="active"))

    proj = Project(institution_id=inst.id, name="UI1测试项目", bank_name="UI1测试银行", project_status="active")
    db.add(proj)
    db.flush()

    db.add_all([
        ProjectMembership(project_id=proj.id, user_id=u_biz.id, project_role="business_analyst", status="active"),
        ProjectMembership(project_id=proj.id, user_id=u_rev.id, project_role="business_reviewer", status="active"),
    ])

    tbl = TargetTable(project_id=proj.id, table_code="T_UI1", table_name="测试客户表")
    db.add(tbl)
    db.flush()

    sc = ProductScenario(project_id=proj.id, scenario_code="SC_DEBIT", scenario_name="借记卡", enabled=True, sort_order=1)
    db.add(sc)
    db.flush()

    f1 = TargetField(project_id=proj.id, target_table_id=tbl.id, field_code="F_PENDING", field_name="待校核字段", report_name="测试客户表")
    f2 = TargetField(project_id=proj.id, target_table_id=tbl.id, field_code="F_GAP", field_name="待补件字段", report_name="测试客户表")
    f3 = TargetField(project_id=proj.id, target_table_id=tbl.id, field_code="F_CONFIRMED", field_name="已确认字段", report_name="测试客户表")
    f4 = TargetField(project_id=proj.id, target_table_id=tbl.id, field_code="F_REVIEW", field_name="审核中字段", report_name="测试客户表")
    db.add_all([f1, f2, f3, f4])
    db.flush()

    db.add_all([
        ScenarioBusinessMapping(project_id=proj.id, target_field_id=f1.id, scenario_id=sc.id, business_confirm_status="draft", final_content="草稿"),
        ScenarioBusinessMapping(project_id=proj.id, target_field_id=f2.id, scenario_id=sc.id, business_confirm_status="draft", open_questions="缺少材料"),
        ScenarioBusinessMapping(project_id=proj.id, target_field_id=f3.id, scenario_id=sc.id, business_confirm_status="confirmed", final_content="已确认"),
        ScenarioTechnicalLineage(project_id=proj.id, target_field_id=f3.id, scenario_id=sc.id, tech_confirm_status="confirmed", final_content="已确认"),
        ScenarioBusinessMapping(project_id=proj.id, target_field_id=f4.id, scenario_id=sc.id, business_confirm_status="draft", final_content="待审"),
        ScenarioTechnicalLineage(project_id=proj.id, target_field_id=f4.id, scenario_id=sc.id, tech_confirm_status="draft", final_content="待审"),
    ])
    db.flush()

    pkg = get_or_create_review_package(db, project_id=proj.id, target_field_id=f4.id, scenario_id=sc.id, created_by=u_biz.id)
    start_workflow(
        db,
        project_id=proj.id,
        workflow_key="scenario_mapping_review",
        target_type="scenario_review_package",
        target_id=pkg.id,
        created_by=u_biz.id,
        assignments={"business_review": u_rev.id},
        due_at=datetime.now(UTC) + timedelta(days=1),
    )
    db.commit()

    app.dependency_overrides[get_db] = lambda: db
    try:
        client = TestClient(app)
        biz_headers = _auth_header(u_biz.id)
        rev_headers = _auth_header(u_rev.id)
        other_headers = _auth_header(u_other.id)

        # 1. Non-member denied
        denied = client.get(f"/api/fields/calibration-queue?project_id={proj.id}", headers=other_headers)
        assert denied.status_code in (403, 404)

        # 2. Full queue counts & pagination
        page1 = client.get(f"/api/fields/calibration-queue?project_id={proj.id}&scenario_id={sc.id}&page=1&page_size=2", headers=biz_headers)
        assert page1.status_code == 200, page1.text
        body = page1.json()
        assert body["total"] == 4
        assert body["has_more"] is True
        assert len(body["items"]) == 2
        assert body["counts"] == {"all": 4, "pending": 1, "gap": 1, "in_review": 1, "confirmed": 1}

        # 3. Status filter & search
        gap_only = client.get(f"/api/fields/calibration-queue?project_id={proj.id}&scenario_id={sc.id}&status=gap", headers=biz_headers)
        assert gap_only.status_code == 200
        assert [row["field_code"] for row in gap_only.json()["items"]] == ["F_GAP"]
        assert "缺少材料" in (gap_only.json()["items"][0]["gap_reason"] or "")

        # 4. Enriched /me/tasks includes scenario field context while preserving review-only semantics
        tasks_resp = client.get("/api/me/tasks", headers=rev_headers)
        assert tasks_resp.status_code == 200, tasks_resp.text
        matched = [t for t in tasks_resp.json() if t.get("target_type") == "scenario_review_package" and t.get("project_id") == proj.id]
        assert len(matched) == 1
        assert matched[0]["target_context"]["target_field_id"] == f4.id
        assert matched[0]["target_context"]["field_code"] == "F_REVIEW"
        assert matched[0]["target_context"]["scenario_name"] == "借记卡"
    finally:
        app.dependency_overrides.pop(get_db, None)
