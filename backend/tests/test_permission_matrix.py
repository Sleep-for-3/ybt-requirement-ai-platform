"""P0-3 权限矩阵回归门禁：机构角色 × 项目 10 类角色 × 只读/编辑/审核/管理 × 跨机构隔离。"""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.models import Institution, InstitutionMembership, Project, ProjectMembership, User
from app.services.auth.dependencies import Principal
from app.services.auth.permission_service import (
    ALL_PROJECT_PERMISSIONS,
    AUDITOR_PROJECT_PERMISSIONS,
    PROJECT_ROLE_PERMISSIONS,
    PermissionService,
)


def _seed_two_institutions(db):
    operator_inst = Institution(
        institution_code="PLATFORM_OP",
        institution_name="平台运营机构",
        institution_type="platform_operator",
        status="active",
    )
    bank_a = Institution(institution_code="BANK_A", institution_name="甲银行", institution_type="bank", status="active")
    bank_b = Institution(institution_code="BANK_B", institution_name="乙银行", institution_type="bank", status="active")
    db.add_all([operator_inst, bank_a, bank_b])
    db.flush()

    proj_a = Project(name="甲银行一表通项目", bank_name="甲银行", institution_id=bank_a.id, project_status="active")
    proj_b = Project(name="乙银行一表通项目", bank_name="乙银行", institution_id=bank_b.id, project_status="active")
    db.add_all([proj_a, proj_b])
    db.flush()
    return operator_inst, bank_a, bank_b, proj_a, proj_b


def _make_user(db, username: str) -> tuple[User, Principal]:
    user = User(username=username, display_name=username, status="active")
    db.add(user)
    db.flush()
    return user, Principal(user.id, user.username, user.display_name, is_legacy_system=False)


# 覆盖所有 10 类项目角色在只读 / 业务编辑 / 技术编辑 / 业务审核 / 技术审核 / 终审 / 知识管理 / 任务管理 / 审计读取 9 个关键动作上的权限矩阵。
ROLE_ACTION_EXPECTATIONS: list[tuple[str, dict[str, bool]]] = [
    (
        "project_manager",
        {
            "project.view": True,
            "project.manage": True,
            "business.edit": True,
            "technical.edit": True,
            "business.review": True,
            "technical.review": True,
            "final.review": True,
            "knowledge.manage": True,
            "audit.read": True,
        },
    ),
    (
        "business_analyst",
        {
            "project.view": True,
            "project.manage": False,
            "business.edit": True,
            "technical.edit": False,
            "business.review": False,
            "technical.review": False,
            "final.review": False,
            "knowledge.manage": False,
            "audit.read": False,
        },
    ),
    (
        "technical_analyst",
        {
            "project.view": True,
            "project.manage": False,
            "business.edit": False,
            "technical.edit": True,
            "business.review": False,
            "technical.review": False,
            "final.review": False,
            "knowledge.manage": False,
            "audit.read": False,
        },
    ),
    (
        "business_reviewer",
        {
            "project.view": True,
            "project.manage": False,
            "business.edit": False,
            "technical.edit": False,
            "business.review": True,
            "technical.review": False,
            "final.review": False,
            "knowledge.manage": False,
            "audit.read": False,
        },
    ),
    (
        "technical_reviewer",
        {
            "project.view": True,
            "project.manage": False,
            "business.edit": False,
            "technical.edit": False,
            "business.review": False,
            "technical.review": True,
            "final.review": False,
            "knowledge.manage": False,
            "audit.read": False,
        },
    ),
    (
        "final_reviewer",
        {
            "project.view": True,
            "project.manage": False,
            "business.edit": False,
            "technical.edit": False,
            "business.review": False,
            "technical.review": False,
            "final.review": True,
            "knowledge.manage": False,
            "audit.read": False,
        },
    ),
    (
        "knowledge_manager",
        {
            "project.view": True,
            "project.manage": False,
            "business.edit": False,
            "technical.edit": False,
            "business.review": False,
            "technical.review": False,
            "final.review": False,
            "knowledge.manage": True,
            "audit.read": False,
        },
    ),
    (
        "data_catalog_manager",
        {
            "project.view": True,
            "project.manage": False,
            "business.edit": False,
            "technical.edit": False,
            "business.review": False,
            "technical.review": False,
            "final.review": False,
            "knowledge.manage": False,
            "audit.read": False,
        },
    ),
    (
        "viewer",
        {
            "project.view": True,
            "project.manage": False,
            "business.edit": False,
            "technical.edit": False,
            "business.review": False,
            "technical.review": False,
            "final.review": False,
            "knowledge.manage": False,
            "audit.read": False,
        },
    ),
    (
        "auditor",
        {
            "project.view": True,
            "project.manage": False,
            "business.edit": False,
            "technical.edit": False,
            "business.review": False,
            "technical.review": False,
            "final.review": False,
            "knowledge.manage": False,
            "audit.read": True,
        },
    ),
]


def test_permission_matrix_covers_all_defined_project_roles():
    assert {role for role, _ in ROLE_ACTION_EXPECTATIONS} == set(PROJECT_ROLE_PERMISSIONS)


@pytest.mark.parametrize("project_role,expected_actions", ROLE_ACTION_EXPECTATIONS)
def test_project_role_matrix_and_cross_institution_isolation(db_session, project_role, expected_actions):
    _op, bank_a, _bank_b, proj_a, proj_b = _seed_two_institutions(db_session)
    user, principal = _make_user(db_session, f"user-{project_role}")
    db_session.add(
        InstitutionMembership(institution_id=bank_a.id, user_id=user.id, role="member", status="active")
    )
    db_session.add(
        ProjectMembership(project_id=proj_a.id, user_id=user.id, project_role=project_role, status="active")
    )
    db_session.commit()

    svc = PermissionService(db_session, principal)
    assert svc.visible_project_ids() == [proj_a.id]

    for perm, allowed in expected_actions.items():
        if allowed:
            assert svc.require_project_permission(proj_a.id, perm).id == proj_a.id
        else:
            with pytest.raises(HTTPException) as exc:
                svc.require_project_permission(proj_a.id, perm)
            assert exc.value.status_code == 403

    # 跨机构项目对非平台管理员必须 fail-closed 返回 404（不得泄露项目存在性）
    with pytest.raises(HTTPException) as foreign_exc:
        svc.require_project_permission(proj_b.id, "project.view")
    assert foreign_exc.value.status_code == 404


def test_institution_roles_matrix_and_deactivated_institution_fail_closed(db_session):
    op_inst, bank_a, bank_b, proj_a, proj_b = _seed_two_institutions(db_session)

    # 1) 平台运营管理员：跨机构全可见、全权限、可管理机构与提示词版本
    plat_user, plat_principal = _make_user(db_session, "platform-admin")
    db_session.add(
        InstitutionMembership(institution_id=op_inst.id, user_id=plat_user.id, role="institution_admin", status="active")
    )
    # 2) 甲银行机构管理员：对本机构项目全权限，但看不到乙银行项目
    bank_admin, bank_admin_principal = _make_user(db_session, "bank-a-admin")
    db_session.add(
        InstitutionMembership(institution_id=bank_a.id, user_id=bank_admin.id, role="institution_admin", status="active")
    )
    # 3) 甲银行机构审计员：只读 + 审计导出权限，禁止任何编辑/审核/管理
    bank_auditor, bank_auditor_principal = _make_user(db_session, "bank-a-auditor")
    db_session.add(
        InstitutionMembership(institution_id=bank_a.id, user_id=bank_auditor.id, role="auditor", status="active")
    )
    db_session.commit()

    plat_svc = PermissionService(db_session, plat_principal)
    assert plat_svc.is_platform_admin() is True
    assert plat_svc.visible_project_ids() is None
    assert plat_svc.effective_project_permissions(proj_a.id) == set(ALL_PROJECT_PERMISSIONS)
    assert plat_svc.effective_project_permissions(proj_b.id) == set(ALL_PROJECT_PERMISSIONS)
    assert plat_svc.capabilities()["can_manage_institutions"] is True

    admin_svc = PermissionService(db_session, bank_admin_principal)
    assert admin_svc.is_platform_admin() is False
    assert admin_svc.visible_project_ids() == [proj_a.id]
    assert admin_svc.effective_project_permissions(proj_a.id) == set(ALL_PROJECT_PERMISSIONS)
    assert admin_svc.capabilities()["can_manage_institutions"] is False
    assert admin_svc.capabilities()["can_manage_users"] is True
    with pytest.raises(HTTPException) as exc:
        admin_svc.require_project_permission(proj_b.id, "project.view")
    assert exc.value.status_code == 404

    auditor_svc = PermissionService(db_session, bank_auditor_principal)
    assert auditor_svc.visible_project_ids() == [proj_a.id]
    assert auditor_svc.effective_project_permissions(proj_a.id) == set(AUDITOR_PROJECT_PERMISSIONS)
    for forbidden in ("business.edit", "technical.edit", "business.review", "project.manage", "knowledge.manage"):
        with pytest.raises(HTTPException) as exc:
            auditor_svc.require_project_permission(proj_a.id, forbidden)
        assert exc.value.status_code == 403

    # 4) 机构停用后，除平台管理员外所有成员均 fail-closed（404）
    bank_a.status = "disabled"
    db_session.commit()
    assert admin_svc.visible_project_ids() == []
    assert auditor_svc.visible_project_ids() == []
    with pytest.raises(HTTPException) as exc:
        admin_svc.require_project_permission(proj_a.id, "project.view")
    assert exc.value.status_code == 404
    assert plat_svc.require_project_permission(proj_a.id, "project.view").id == proj_a.id
