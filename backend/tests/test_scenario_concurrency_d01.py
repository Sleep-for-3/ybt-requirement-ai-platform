"""D01 regressions: protect manual drafts, optimistic locking, and candidate digest verification."""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app.core.database import get_db
from app.main import app
from app.models import ProjectMembership, ScenarioBusinessMapping, ScenarioTechnicalLineage, User
from app.services.auth.jwt import create_token
from test_draft_generation_async_jobs import _isolated_session, _seed_all_four


def _client_and_rows(tmp_path):
    engine, db = _isolated_session(tmp_path)
    project, _, _, biz, tech = _seed_all_four(db)
    biz.ai_generated_content = "候选 A"
    biz.final_content = "人工初稿"
    biz.remarks = "初始备注"
    tech.ai_generated_content = "技术候选 A"
    tech.final_content = "技术人工初稿"
    tech.remarks = "技术初始备注"
    user = User(username="d01-reviewer", display_name="并发测试经理", status="active")
    db.add(user)
    db.flush()
    db.add(
        ProjectMembership(
            project_id=project.id,
            user_id=user.id,
            project_role="project_manager",
            status="active",
        )
    )
    db.commit()
    token, _ = create_token(user.id, "access", timedelta(hours=1))
    headers = {"Authorization": f"Bearer {token}"}
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app, headers=headers)
    return engine, db, client, biz, tech


@pytest.mark.parametrize("kind", ["scenario-business-mappings", "scenario-technical-lineages"])
def test_d01_stale_save_and_blind_overwrite_are_rejected_with_conflict_diff(tmp_path, kind):
    engine, db, client, biz, tech = _client_and_rows(tmp_path)
    try:
        row = biz if kind == "scenario-business-mappings" else tech
        url = f"/api/{kind}/{row.id}"

        window_a = client.get(url).json()
        window_b = client.get(url).json()
        assert window_a["record_version"] == window_b["record_version"]
        assert window_a["ai_draft_hash"]

        # Window B updates final_content using current record_version -> succeeds.
        saved_b = client.put(
            url,
            json={
                "final_content": "窗口 B 保存的人工新稿",
                "expected_record_version": window_b["record_version"],
            },
        )
        assert saved_b.status_code == 200, saved_b.text
        latest = saved_b.json()
        assert latest["final_content"] == "窗口 B 保存的人工新稿"
        assert latest["record_version"] != window_a["record_version"]

        # Window A tries to save remarks with stale record_version -> 409 conflict with diff snapshot.
        stale_a = client.put(
            url,
            json={
                "remarks": "窗口 A 仅改备注",
                "expected_record_version": window_a["record_version"],
            },
        )
        assert stale_a.status_code == 409
        detail = stale_a.json()["detail"]
        assert detail["error_code"] == "mapping_version_conflict"
        assert detail["current_record_version"] == latest["record_version"]
        assert detail["current_final_content"] == "窗口 B 保存的人工新稿"

        # Blind overwrite without expected_record_version is also rejected.
        blind = client.put(
            url,
            json={
                "final_content": window_a["final_content"],
                "remarks": "无版本覆盖尝试",
            },
        )
        assert blind.status_code == 409
        assert blind.json()["detail"]["error_code"] == "mapping_version_required"

        # Attempting to mutate read-only ai_generated_content via PUT is rejected.
        mutating_ai = client.put(
            url,
            json={
                "ai_generated_content": "被伪造的候选",
                "expected_record_version": latest["record_version"],
            },
        )
        assert mutating_ai.status_code == 409
        assert mutating_ai.json()["detail"]["error_code"] == "ai_draft_readonly"

        # Window A reviews diff and retries remarks-only update against latest version -> both preserved!
        merged = client.put(
            url,
            json={
                "remarks": "窗口 A 仅改备注",
                "expected_record_version": latest["record_version"],
            },
        )
        assert merged.status_code == 200, merged.text
        final_row = client.get(url).json()
        assert final_row["final_content"] == "窗口 B 保存的人工新稿"
        assert final_row["remarks"] == "窗口 A 仅改备注"
        assert final_row["ai_generated_content"] == window_a["ai_generated_content"]
    finally:
        app.dependency_overrides.pop(get_db, None)
        db.close()
        engine.dispose()


@pytest.mark.parametrize("kind", ["scenario-business-mappings", "scenario-technical-lineages"])
def test_d01_stale_candidate_adoption_returns_conflict_without_mutating_final_or_status(tmp_path, kind):
    engine, db, client, biz, tech = _client_and_rows(tmp_path)
    try:
        is_biz = kind == "scenario-business-mappings"
        row = biz if is_biz else tech
        model_cls = ScenarioBusinessMapping if is_biz else ScenarioTechnicalLineage
        status_key = "business_confirm_status" if is_biz else "tech_confirm_status"
        url = f"/api/{kind}/{row.id}"

        window_a = client.get(url).json()

        # Simulate background draft generation updating candidate to B while manual final_content is updated.
        db_row = db.get(model_cls, row.id)
        db_row.ai_generated_content = "新候选 B"
        db_row.final_content = "窗口 B 人工新稿"
        db.commit()

        # 1. Missing payload -> 409
        missing = client.post(f"{url}/adopt-ai-draft", json={})
        assert missing.status_code in (409, 422)

        # 2. Stale draft hash (Window A saw candidate A) -> 409 with current B & manual content diff
        stale_adopt = client.post(
            f"{url}/adopt-ai-draft",
            json={
                "expected_draft_hash": window_a["ai_draft_hash"],
                "expected_record_version": window_a["record_version"],
            },
        )
        assert stale_adopt.status_code == 409
        detail = stale_adopt.json()["detail"]
        assert detail["error_code"] == "mapping_draft_changed"
        assert detail["current_ai_generated_content"] == "新候选 B"
        assert detail["current_final_content"] == "窗口 B 人工新稿"

        after_stale = client.get(url).json()
        assert after_stale["ai_generated_content"] == "新候选 B"
        assert after_stale["final_content"] == "窗口 B 人工新稿"
        assert after_stale[status_key] == "draft"

        # 3. Matching draft hash but stale record_version (manual content changed) -> 409
        stale_ver = client.post(
            f"{url}/adopt-ai-draft",
            json={
                "expected_draft_hash": after_stale["ai_draft_hash"],
                "expected_record_version": window_a["record_version"],
            },
        )
        assert stale_ver.status_code == 409
        assert stale_ver.json()["detail"]["error_code"] == "mapping_version_conflict"
        assert client.get(url).json()["final_content"] == "窗口 B 人工新稿"

        # 4. Matching draft hash AND current record_version -> succeeds and keeps draft status
        ok = client.post(
            f"{url}/adopt-ai-draft",
            json={
                "expected_draft_hash": after_stale["ai_draft_hash"],
                "expected_record_version": after_stale["record_version"],
            },
        )
        assert ok.status_code == 200, ok.text
        adopted = ok.json()
        assert adopted["final_content"] == "新候选 B"
        assert adopted[status_key] == "draft"
    finally:
        app.dependency_overrides.pop(get_db, None)
        db.close()
        engine.dispose()


def test_d01_cross_column_edits_between_business_and_technical_never_overwrite(tmp_path):
    engine, db, client, biz, tech = _client_and_rows(tmp_path)
    try:
        biz_url = f"/api/scenario-business-mappings/{biz.id}"
        tech_url = f"/api/scenario-technical-lineages/{tech.id}"

        biz_a = client.get(biz_url).json()
        tech_a = client.get(tech_url).json()

        # Window B updates business final_content
        res_b = client.put(
            biz_url,
            json={"final_content": "窗口 B 业务新口径", "expected_record_version": biz_a["record_version"]},
        )
        assert res_b.status_code == 200

        # Window A only edited technical final_content and only sends technical PUT -> 200, business untouched!
        res_a = client.put(
            tech_url,
            json={"final_content": "窗口 A 技术新溯源", "expected_record_version": tech_a["record_version"]},
        )
        assert res_a.status_code == 200

        assert client.get(biz_url).json()["final_content"] == "窗口 B 业务新口径"
        assert client.get(tech_url).json()["final_content"] == "窗口 A 技术新溯源"
    finally:
        app.dependency_overrides.pop(get_db, None)
        db.close()
        engine.dispose()
