from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.core.settings import get_settings
from app.main import app
from app.models import (
    Institution,
    InstitutionMembership,
    ModelCallLog,
    Project,
    ProjectMembership,
    PromptTemplateVersion,
    RagEvaluationCase,
    RagEvaluationRun,
    RetrievalLog,
    User,
)
from app.services.auth.dependencies import Principal, get_current_principal


@contextmanager
def _client(monkeypatch) -> Iterator[tuple[TestClient, sessionmaker, dict[str, object]]]:
    monkeypatch.setenv("AUTH_MODE", "required")
    monkeypatch.setenv("APP_SECRET_KEY", "ai-p0-test-app-secret")
    monkeypatch.setenv("JWT_SECRET_KEY", "ai-p0-test-jwt-secret-with-more-than-32-characters")
    get_settings.cache_clear()

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False)

    def override_db() -> Iterator[Session]:
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_db
    with factory() as db:
        operator = Institution(
            institution_code="P0_OPERATOR",
            institution_name="平台运营方",
            institution_type="platform_operator",
        )
        bank_a = Institution(institution_code="P0_A", institution_name="甲银行")
        bank_b = Institution(institution_code="P0_B", institution_name="乙银行")
        db.add_all([operator, bank_a, bank_b])
        db.flush()

        admin = User(username="p0_platform_admin", display_name="平台管理员", status="active")
        analyst = User(username="p0_analyst", display_name="甲银行分析员", status="active")
        outsider = User(username="p0_outsider", display_name="乙银行分析员", status="active")
        bank_admin = User(username="bank_admin", display_name="机构管理员", status="active")
        db.add_all([admin, analyst, outsider, bank_admin])
        db.flush()
        db.add_all([
            InstitutionMembership(institution_id=bank_a.id, user_id=bank_admin.id,
                                  role="institution_admin", status="active"),
            InstitutionMembership(
                institution_id=operator.id,
                user_id=admin.id,
                role="institution_admin",
                status="active",
            ),
            InstitutionMembership(
                institution_id=bank_a.id,
                user_id=analyst.id,
                role="member",
                status="active",
            ),
            InstitutionMembership(
                institution_id=bank_b.id,
                user_id=outsider.id,
                role="member",
                status="active",
            ),
        ])
        project_a = Project(name="甲银行项目", institution_id=bank_a.id, project_status="active")
        project_b = Project(name="乙银行项目", institution_id=bank_b.id, project_status="active")
        db.add_all([project_a, project_b])
        db.flush()
        model_call = ModelCallLog(
            project_id=project_a.id,
            model_profile_id=None,
            prompt_key="lineage_edge_explanation",
            prompt_version=1,
            provider="mock",
            model_name="mock-llm",
            execution_kind="mock_model",
            request_hash="a" * 64,
            context_hash="j" * 64,
            context_complete=True,
            output_hash="b" * 64,
            status="success",
            latency_ms=1,
            confidentiality_level="internal",
            created_by=analyst.username,
        )
        requirement_call = ModelCallLog(
            project_id=project_a.id,
            model_profile_id=None,
            prompt_key="requirement_field_candidate",
            prompt_version=3,
            skill_key="requirement_field_candidate",
            skill_version="v3",
            provider="mock",
            model_name="mock-llm",
            execution_kind="mock_model",
            request_hash="d" * 64,
            context_hash="e" * 64,
            context_complete=True,
            output_hash="f" * 64,
            status="success",
            latency_ms=1,
            confidentiality_level="internal",
            created_by=analyst.username,
        )
        mapping_call = ModelCallLog(
            project_id=project_a.id,
            model_profile_id=None,
            prompt_key="source_to_mart_mapping",
            prompt_version=4,
            skill_key="source_to_mart_mapping",
            skill_version="v4",
            provider="mock",
            model_name="mock-llm",
            execution_kind="mock_model",
            request_hash="g" * 64,
            context_hash="h" * 64,
            context_complete=True,
            output_hash="i" * 64,
            status="success",
            latency_ms=1,
            confidentiality_level="internal",
            created_by=analyst.username,
        )
        db.add_all([
            ProjectMembership(
                project_id=project_a.id,
                user_id=analyst.id,
                project_role="project_manager",
                status="active",
            ),
            ProjectMembership(
                project_id=project_b.id,
                user_id=outsider.id,
                project_role="project_manager",
                status="active",
            ),
            PromptTemplateVersion(
                prompt_key="lineage_edge_explanation",
                version_no=1,
                system_prompt="test system",
                user_prompt_template="目标：{target}\n证据：{evidence}",
                enabled=True,
                created_by=admin.username,
            ),
            model_call,
            requirement_call,
            mapping_call,
        ])
        run = RagEvaluationRun(
            project_id=project_a.id,
            institution_id=bank_a.id,
            run_name="权限回归样例",
            status="completed",
            created_by=analyst.username,
        )
        db.add(run)
        db.commit()
        ids = {
            "admin": admin.id,
            "bank_admin": bank_admin.id,
            "analyst": analyst.id,
            "outsider": outsider.id,
            "project_a": project_a.id,
            "project_b": project_b.id,
            "run": run.id,
            "model_call": model_call.id,
            "requirement_call": requirement_call.id,
            "mapping_call": mapping_call.id,
        }

    try:
        with TestClient(app) as client:
            yield client, factory, ids
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()
        get_settings.cache_clear()


def _as(principal: Principal) -> None:
    app.dependency_overrides[get_current_principal] = lambda: principal


def _anonymous() -> None:
    app.dependency_overrides.pop(get_current_principal, None)


def test_ai_routes_require_authentication_and_platform_admin_for_prompts(monkeypatch) -> None:
    with _client(monkeypatch) as (client, _factory, ids):
        _anonymous()
        assert client.get("/api/prompt-versions").status_code == 401

        _as(Principal(int(ids["analyst"]), "p0_analyst", "甲银行分析员"))
        assert client.get("/api/prompt-versions").status_code == 403

        _as(Principal(int(ids["admin"]), "p0_platform_admin", "平台管理员"))
        assert client.get("/api/auth/me").json()["capabilities"]["can_view_prompt_versions"] is True
        response = client.get("/api/prompt-versions")
        assert response.status_code == 200
        assert response.json()[0]["prompt_key"] == "lineage_edge_explanation"
        assert response.json()[0]["runtime_binding"] == {
            "editable": False,
            "activation": "latest_enabled_by_prompt_key",
            "system_prompt": "effective",
            "user_prompt_template": "read_only_not_rendered",
            "note": "版本记录只读。保存新草稿后可模拟试跑，发布和回滚均生成新版本。",
        }


def test_bank_admin_can_evaluate_only_own_projects_and_cannot_read_platform_settings(monkeypatch):
    with _client(monkeypatch) as (client, _, ids):
        _as(Principal(ids["bank_admin"], "bank_admin", "机构管理员"))
        auth = client.get("/api/auth/me").json()
        assert auth["capabilities"]["can_view_admin"] is True
        assert auth["capabilities"]["can_view_prompt_versions"] is False
        assert client.get("/api/prompt-versions").status_code == 403
        assert client.get("/api/model-profiles").status_code == 200
        payload = {"case_name": "合成样例", "query_text": "合成测试"}
        for project, expected in [("project_a", 200), ("project_b", 404)]:
            path = f"/api/projects/{ids[project]}/evaluations/cases"
            assert client.post(path, json=payload).status_code == expected
            assert client.get(path).status_code == expected


def test_retrieval_feedback_requires_the_original_project_user_and_hit(monkeypatch):
    with _client(monkeypatch) as (client, factory, ids):
        project_id = int(ids["project_a"])
        _as(Principal(int(ids["analyst"]), "p0_analyst", "甲银行分析员"))
        with factory() as db:
            logs = [
                RetrievalLog(project_id=pid, created_by=actor, query_text="借据号取值",
                             query_type="hybrid", retrieval_strategy="hybrid",
                             filters_json={"knowledge_types": ["regulatory_qa"]}, result_ids_json=[12])
                for pid, actor in ((project_id, "p0_analyst"), (project_id, "other"),
                                   (int(ids["project_b"]), "p0_analyst"))
            ]
            db.add_all(logs)
            db.commit()
            own, other_user, other_project = [log.id for log in logs]
        url = f"/api/projects/{project_id}/feedback"
        payload = dict(feedback_type="retrieval", target_type="knowledge_unit", target_id=12,
                       rating="correct", retrieval_log_id=own, comment="备注")
        for log_id in (other_user, other_project):
            assert client.post(url, json={**payload, "retrieval_log_id": log_id}).status_code == 404
        assert client.post(url, json={**payload, "target_id": 13}).status_code == 400
        for rating in ("correct", "incorrect", "partially_correct"):
            response = client.post(url, json={**payload, "rating": rating})
            assert response.status_code == 200
            convert = f"{url}/{response.json()['id']}/evaluation-case"
            case = client.post(convert).json()
            assert case["query_text"] == "借据号取值"
            assert case["input_context_json"]["knowledge_types"] == ["regulatory_qa"]
            assert case["input_context_json"].get("rejected_unit_id") == (12 if rating == "incorrect" else None)
            assert case["expected_knowledge_unit_ids_json"] == ([12] if rating == "correct" else [])
            assert client.post(convert).json()["id"] == case["id"]


def test_evaluation_feedback_and_run_access_are_project_isolated(monkeypatch) -> None:
    with _client(monkeypatch) as (client, factory, ids):
        project_a = int(ids["project_a"])
        project_b = int(ids["project_b"])
        run_id = int(ids["run"])

        _as(Principal(int(ids["analyst"]), "p0_analyst", "甲银行分析员"))
        created_case = client.post(
            f"/api/projects/{project_a}/evaluations/cases",
            json={"case_name": "本人项目", "query_text": "贷款余额"},
        )
        assert created_case.status_code == 200, created_case.text
        assert created_case.json()["created_by"] == "p0_analyst"
        assert created_case.json()["institution_id"] is not None
        assert client.get(f"/api/projects/{project_a}/evaluations/cases").status_code == 200
        assert client.get(f"/api/projects/{project_b}/evaluations/cases").status_code in (403, 404)

        history = client.get(f"/api/projects/{project_a}/evaluations/runs")
        assert [entry["id"] for entry in history.json()] == [run_id]
        assert client.get(f"/api/projects/{project_b}/evaluations/runs").status_code == 404
        assert client.get(f"/api/evaluation-runs/{run_id}").status_code == 200
        assert client.get(f"/api/evaluation-runs/{run_id}/results").status_code == 200

        feedback = client.post(
            f"/api/projects/{project_a}/feedback",
            json={
                "feedback_type": "lineage_explanation",
                "target_type": "lineage_edge",
                "target_id": 7,
                "rating": "incorrect",
                "model_call_log_id": ids["model_call"],
                "output_hash": "c" * 64,
                "execution_kind": "real_model",
            },
        )
        assert feedback.status_code == 200, feedback.text
        assert feedback.json()["created_by"] == "p0_analyst"
        assert feedback.json()["institution_id"] is not None
        assert feedback.json()["model_call_log_id"] == ids["model_call"]
        assert feedback.json()["output_hash"] == "b" * 64
        assert feedback.json()["execution_kind"] == "mock_model"

        regression = client.post(
            f"/api/projects/{project_a}/feedback/{feedback.json()['id']}/evaluation-case",
            json={},
        )
        assert regression.status_code == 200, regression.text
        assert regression.json()["case_type"] == "feedback_regression"
        assert regression.json()["source_feedback_id"] == feedback.json()["id"]
        assert regression.json()["target_type"] == "lineage_edge"
        assert regression.json()["execution_kind"] == "mock_model"
        assert regression.json()["output_hash"] == "b" * 64
        assert regression.json()["assertions_json"][0] == {
            "assertion_type": "execution_kind_matches",
            "expected": "mock_model",
        }

        repeated = client.post(
            f"/api/projects/{project_a}/feedback/{feedback.json()['id']}/evaluation-case",
            json={},
        )
        assert repeated.status_code == 200
        assert repeated.json()["id"] == regression.json()["id"]

        cross_project_feedback = client.post(
            f"/api/projects/{project_b}/feedback",
            json={
                "feedback_type": "lineage_explanation",
                "target_type": "lineage_edge",
                "target_id": 7,
                "rating": "incorrect",
                "model_call_log_id": ids["model_call"],
            },
        )
        assert cross_project_feedback.status_code in (403, 404)
        cross_project_regression = client.post(
            f"/api/projects/{project_b}/feedback/{feedback.json()['id']}/evaluation-case",
            json={},
        )
        assert cross_project_regression.status_code in (403, 404)

        with factory() as db:
            persisted = db.query(RagEvaluationRun).filter_by(id=run_id).one()
            assert persisted.created_by == "p0_analyst"
            assert persisted.institution_id is not None
            assert db.query(RagEvaluationCase).filter_by(
                source_feedback_id=feedback.json()["id"]
            ).count() == 1


def test_feedback_regression_samples_cover_lineage_requirement_and_mapping(monkeypatch) -> None:
    samples = (
        (
            "lineage_explanation",
            "lineage_edge",
            11,
            "model_call",
            "lineage_edge_explanation",
            "b" * 64,
        ),
        (
            "requirement_candidate",
            "requirement_generation_item",
            12,
            "requirement_call",
            "requirement_field_candidate",
            "f" * 64,
        ),
        (
            "mapping_draft",
            "source_to_mart_mapping",
            13,
            "mapping_call",
            "source_to_mart_mapping",
            "i" * 64,
        ),
    )
    with _client(monkeypatch) as (client, _factory, ids):
        project_id = int(ids["project_a"])
        _as(Principal(int(ids["analyst"]), "p0_analyst", "甲银行分析员"))
        for feedback_type, target_type, target_id, log_key, skill_key, output_hash in samples:
            feedback = client.post(
                f"/api/projects/{project_id}/feedback",
                json={
                    "feedback_type": feedback_type,
                    "target_type": target_type,
                    "target_id": target_id,
                    "rating": "incorrect",
                    "model_call_log_id": ids[log_key],
                    "comment": f"回归 {skill_key}",
                },
            )
            assert feedback.status_code == 200, feedback.text
            regression = client.post(
                f"/api/projects/{project_id}/feedback/{feedback.json()['id']}/evaluation-case",
                json={},
            )
            assert regression.status_code == 200, regression.text
            payload = regression.json()
            assert payload["case_type"] == "feedback_regression"
            assert payload["target_type"] == target_type
            assertions = {
                item["assertion_type"]: item["expected"]
                for item in payload["assertions_json"]
            }
            assert assertions["skill_key_matches"] == skill_key
            assert assertions["output_hash_matches"] == output_hash
            assert assertions["execution_kind_matches"] == "mock_model"
            assert assertions["context_complete_is"] is True


def test_evaluation_run_creation_derives_creator_and_institution(monkeypatch) -> None:
    import app.api.knowledge_rag as knowledge_rag

    with _client(monkeypatch) as (client, _factory, ids):
        monkeypatch.setattr(knowledge_rag, "submit_project_job", lambda *args, **kwargs: None)
        _as(Principal(int(ids["analyst"]), "p0_analyst", "甲银行分析员"))
        response = client.post(
            f"/api/projects/{ids['project_a']}/evaluations/runs",
            json={"run_name": "权限用例"},
        )
        assert response.status_code == 200, response.text
        assert response.json()["created_by"] == "p0_analyst"
        assert response.json()["institution_id"] is not None


def test_prompt_draft_simulate_publish_and_rollback(monkeypatch):
    from app.models import AuditLog
    from app.services.llm.prompt_runtime import get_prompt_runtime

    with _client(monkeypatch) as (client, factory, ids):
        root = "/api/prompt-versions"
        key = "lineage_edge_explanation"
        payload = {"expected_active_id": None, "prompt_key": key, "system_prompt": "血缘关系业务解释，限定合成输入", "change_note": "隔离测试"}
        _as(Principal(ids["bank_admin"], "bank_admin", "机构管理员"))
        assert client.post(f"{root}/drafts", json=payload).status_code == 403
        assert client.post(f"{root}/1/publish", json={"expected_active_id": 1}).status_code == 403
        assert client.post(f"{root}/1/rollback", json={"expected_active_id": 1}).status_code == 403
        _as(Principal(ids["admin"], "p0_platform_admin", "平台管理员"))
        original = client.get(root).json()[0]
        assert client.post(f"{root}/drafts", json=dict(payload, prompt_key="ai_skill:test")).status_code == 422
        assert client.post(f"{root}/drafts", json=payload).status_code == 409
        payload["expected_active_id"] = original["id"]
        draft = client.post(f"{root}/drafts", json=payload).json()
        assert draft["enabled"] is False
        path = f"{root}/{draft['id']}"
        simulated = client.post(f"{path}/simulate", json={"input_text": "{}"}).json()
        assert simulated["provider"] == "mock" and simulated["output"]["business_summary"]
        with factory() as db:
            assert get_prompt_runtime(db, key).system_prompt == original["system_prompt"]
        expected = {"expected_active_id": original["id"]}
        published = client.post(f"{path}/publish", json=expected).json()
        assert published["enabled"] is True
        assert client.post(f"{path}/publish", json=expected).status_code == 409
        with factory() as db:
            assert get_prompt_runtime(db, key).system_prompt == payload["system_prompt"]
        restored = client.post(f"{root}/{original['id']}/rollback", json={"expected_active_id": published["id"]})
        assert restored.json()["version_no"] > published["version_no"]
        with factory() as db:
            assert get_prompt_runtime(db, key).system_prompt == original["system_prompt"]
            assert [row.action for row in db.query(AuditLog).order_by(AuditLog.id)] == [
                "prompt_draft", "prompt_publish", "prompt_rollback",
            ]


def test_first_publication_can_restore_builtin_prompt(monkeypatch):
    from app.services.llm.prompt_runtime import get_prompt_runtime

    with _client(monkeypatch) as (client, factory, ids):
        _as(Principal(ids["admin"], "p0_platform_admin", "平台管理员"))
        root = "/api/prompt-versions"
        key = "scenario_business_mapping"
        default = next(row for row in client.get(f"{root}/defaults").json() if row["key"] == key)
        draft = client.post(f"{root}/drafts", json={
            "prompt_key": key, "expected_active_id": None, "system_prompt": "合成文本", "change_note": "试用",
        }).json()
        with factory() as db:
            assert get_prompt_runtime(db, key).system_prompt == default["system_prompt"]
        published = client.post(f"{root}/{draft['id']}/publish", json={"expected_active_id": None}).json()
        baseline = next(row for row in client.get(root).json() if row["prompt_key"] == key and row["version_no"] == 1)
        restored = client.post(f"{root}/{baseline['id']}/rollback", json={"expected_active_id": published["id"]})
        assert restored.status_code == 200
        with factory() as db:
            assert get_prompt_runtime(db, key).system_prompt == default["system_prompt"]
