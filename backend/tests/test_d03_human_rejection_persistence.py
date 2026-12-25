"""D03 regressions: preserve current-version human rejection across all three views."""

from __future__ import annotations

from sqlalchemy import select

from app.models import (
    ProductScenario,
    Project,
    ProjectMembership,
    Requirement,
    RequirementArtifactAttestation,
    RequirementRenderArtifact,
    TargetField,
    TargetTable,
)
from test_requirement_acceptance import _export
from test_requirement_delivery_status_human_rejected import _attest, _item, _status
from test_requirement_export_unified import _use_temp_storage
from test_requirement_snapshot_api import snapshot_api, snapshot_db  # noqa: F401


def _edit_definition(client, base: str, field_id: int, text: str) -> None:
    doc = client.get(f"{base}/document").json()
    cv = doc["revision"]["content_version"]
    resp = client.put(
        f"{base}/fields/{field_id}",
        json={"section": "business", "changes": {"business_definition": text}, "expected_content_version": cv},
    )
    assert resp.status_code == 200, resp.text


def _three_views(client, project_id: int, req_id: int) -> dict:
    record = _item(_status(client, project_id), req_id)
    work = client.get(f"/projects/{project_id}/requirements-worklist").json()
    follow = client.get(f"/projects/{project_id}/rejection-followup").json()
    follow_item = next((i for i in follow["items"] if i["requirement_id"] == req_id), None)
    return {
        "readiness": record["readiness"],
        "human_rejected": record["human_rejected"],
        "rejection_artifact_id": record["rejection"]["artifact_id"] if record.get("rejection") else None,
        "worklist_rejected_count": work["rejected_requirement_count"],
        "followup_state": follow_item["state"] if follow_item else None,
        "followup_artifact_id": follow_item["rejected"]["artifact_id"] if follow_item else None,
    }


def test_d03_reject_b_then_backfill_a_preserves_b_rejection_everywhere(tmp_path, monkeypatch, snapshot_api):
    client, db, project, field, req, _ = snapshot_api
    _use_temp_storage(tmp_path, monkeypatch)
    base = f"/projects/{project.id}/requirements/{req.id}"

    a = _export(client, project, req, layout="standard")
    assert client.post(f"{base}/revisions", json={"expected_version": req.version}).status_code == 201
    _edit_definition(client, base, field.id, "第二稿金额口径，待核对")
    b = _export(client, project, req, layout="standard")
    assert db.get(RequirementRenderArtifact, a).content_hash != db.get(RequirementRenderArtifact, b).content_hash

    assert _attest(client, base, b, "rejected", "第二版缺少金额精度，必须复核").status_code == 200
    assert _attest(client, base, a, "rejected", "补记第一版驳回意见，单位缺失").status_code == 200

    views = _three_views(client, project.id, req.id)
    assert views["readiness"] == "human_rejected"
    assert views["human_rejected"] is True
    assert views["rejection_artifact_id"] == b
    assert views["worklist_rejected_count"] == 1
    assert views["followup_state"] == "still_rejected"
    assert views["followup_artifact_id"] == b

    # Both historical attestations remain preserved append-only.
    history = list(db.scalars(select(RequirementArtifactAttestation).order_by(RequirementArtifactAttestation.id)))
    assert [row.artifact_id for row in history] == [b, a]


def test_d03_same_content_reexport_and_a_b_a_revert_and_valid_reconfirmation(tmp_path, monkeypatch, snapshot_api):
    client, db, project, field, req, _ = snapshot_api
    _use_temp_storage(tmp_path, monkeypatch)
    base = f"/projects/{project.id}/requirements/{req.id}"

    assert client.post(f"{base}/revisions", json={"expected_version": req.version}).status_code == 201
    _edit_definition(client, base, field.id, "口径版本 A")
    a1 = _export(client, project, req, layout="standard")
    assert _attest(client, base, a1, "rejected", "版本 A 缺少币种折算规则").status_code == 200

    # Same content re-exported under different format -> stays rejected, reexported_same_content.
    a1_docx = _export(client, project, req, fmt="docx", layout="standard")
    assert db.get(RequirementRenderArtifact, a1).content_hash == db.get(RequirementRenderArtifact, a1_docx).content_hash
    views_same = _three_views(client, project.id, req.id)
    assert views_same["readiness"] == "human_rejected"
    assert views_same["worklist_rejected_count"] == 1
    assert views_same["followup_state"] == "reexported_same_content"

    # Change content to B -> genuinely changed, unlocks to await fresh review on B.
    _edit_definition(client, base, field.id, "口径版本 B（已补充币种折算规则）")
    b1 = _export(client, project, req, layout="standard")
    assert db.get(RequirementRenderArtifact, b1).content_hash != db.get(RequirementRenderArtifact, a1).content_hash
    views_b = _three_views(client, project.id, req.id)
    assert views_b["readiness"] != "human_rejected"
    assert views_b["worklist_rejected_count"] == 0
    assert views_b["followup_state"] == "reexported_changed"

    # Revert back to A (exporting an artifact with A's exact content_hash after B) ->
    # A->B->A restores rejected content hash -> stays rejected everywhere!
    a1_row = db.get(RequirementRenderArtifact, a1)
    a2_row = RequirementRenderArtifact(
        project_id=project.id,
        requirement_id=req.id,
        source_kind=a1_row.source_kind,
        source_id=a1_row.source_id,
        format=a1_row.format,
        file_name="reverted-a.xlsx",
        media_type=a1_row.media_type,
        content_hash=a1_row.content_hash,
        snapshot_hash=a1_row.snapshot_hash,
        template_sha256=a1_row.template_sha256,
        renderer_version=a1_row.renderer_version,
        config_version=a1_row.config_version,
        render_identity="reverted-a-after-b",
        file_sha256=a1_row.file_sha256,
        file_size=a1_row.file_size,
        storage_key=a1_row.storage_key,
        storage_backend=a1_row.storage_backend,
        status="ready",
    )
    db.add(a2_row)
    db.commit()
    a2 = a2_row.id
    assert db.get(RequirementRenderArtifact, a2).content_hash == db.get(RequirementRenderArtifact, a1).content_hash
    views_aba = _three_views(client, project.id, req.id)
    assert views_aba["readiness"] == "human_rejected"
    assert views_aba["worklist_rejected_count"] == 1
    assert views_aba["followup_state"] == "reexported_same_content"

    # Appending a valid confirmed attestation on the same content hash resolves the rejection
    # while keeping all historical attestations intact.
    assert _attest(client, base, a2, "confirmed", "经业务专家二次复核确认版本 A 口径无误").status_code == 200
    views_confirmed = _three_views(client, project.id, req.id)
    assert views_confirmed["readiness"] != "human_rejected"
    assert views_confirmed["worklist_rejected_count"] == 0
    assert views_confirmed["followup_state"] is None
    history = list(db.scalars(select(RequirementArtifactAttestation).order_by(RequirementArtifactAttestation.id)))
    assert len(history) == 2


def test_d03_same_content_hash_in_different_project_is_strictly_isolated(tmp_path, monkeypatch, snapshot_api):
    client, db, project, field, req, _ = snapshot_api
    _use_temp_storage(tmp_path, monkeypatch)
    base = f"/projects/{project.id}/requirements/{req.id}"

    a = _export(client, project, req, layout="standard")
    assert _attest(client, base, a, "rejected", "项目 1 人工驳回此版本").status_code == 200
    rejected_hash = db.get(RequirementRenderArtifact, a).content_hash

    # Create Project 2 with an artifact carrying the exact same content_hash.
    p2 = Project(name="隔离测试项目 2", institution_id=project.institution_id)
    db.add(p2)
    db.flush()
    existing_memberships = list(
        db.scalars(select(ProjectMembership).where(ProjectMembership.project_id == project.id))
    )
    for m in existing_memberships:
        db.add(
            ProjectMembership(
                project_id=p2.id,
                user_id=m.user_id,
                project_role=m.project_role,
                status="active",
            )
        )
    t2 = TargetTable(project_id=p2.id, table_code="T_ISO", table_name="隔离表")
    db.add(t2)
    db.flush()
    f2 = TargetField(project_id=p2.id, target_table_id=t2.id, field_code="F_ISO", field_name="隔离字段")
    s2 = ProductScenario(project_id=p2.id, scenario_code="ISO", scenario_name="隔离场景", enabled=True)
    db.add_all([f2, s2])
    db.flush()
    r2 = Requirement(
        project_id=p2.id,
        name="项目 2 需求",
        version=1,
        scope_json={"target_table_id": t2.id, "scenario_id": s2.id, "field_ids": [f2.id]},
    )
    db.add(r2)
    db.flush()
    art2 = RequirementRenderArtifact(
        project_id=p2.id,
        requirement_id=r2.id,
        source_kind="snapshot",
        source_id=1,
        format="xlsx",
        file_name="p2.xlsx",
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        content_hash=rejected_hash,
        renderer_version="standard-v1",
        render_identity="iso-p2",
        file_sha256="0" * 64,
        file_size=128,
        storage_key="p2/a.xlsx",
        status="ready",
    )
    db.add(art2)
    db.commit()

    p2_views = _three_views(client, p2.id, r2.id)
    assert p2_views["readiness"] != "human_rejected"
    assert p2_views["worklist_rejected_count"] == 0
    assert p2_views["followup_state"] is None
