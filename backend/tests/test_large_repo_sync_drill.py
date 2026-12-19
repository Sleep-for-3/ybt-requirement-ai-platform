"""P0-1 大规模仓库批量同步演练（≥1,000 个脱敏脚本文件）：单 revision、幂等性与失败保留上一版本。"""

from __future__ import annotations

from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from app.models import Institution, LineageEdge, LineageNode, Project, ScriptFile, ScriptFileVersion, StoredFile, User
from app.services.lineage.archive_ingestion import read_safe_script_archive
from app.services.lineage.revisions import LineageRevisionService


def _build_1050_sql_zip() -> bytes:
    buf = BytesIO()
    with ZipFile(buf, "w", compression=ZIP_DEFLATED) as zf:
        for index in range(1, 1051):
            domain = f"d{index % 10:02d}"
            path = f"sql/{domain}/ybt_job_{index:04d}.sql"
            sql = (
                f"-- synthetic desensitized ETL script {index}\n"
                f"INSERT INTO mart_t_{index:04d} (prd_id, amt)\n"
                f"SELECT prd_id, amt FROM src_t_{index:04d};\n"
            )
            zf.writestr(path, sql.encode("utf-8"))
    return buf.getvalue()


def test_p01_large_archive_1050_scripts_safe_extraction_and_security_guards():
    archive_bytes = _build_1050_sql_zip()
    scripts = read_safe_script_archive(archive_bytes, max_file_count=2000)
    assert len(scripts) == 1050
    assert scripts[0].relative_path == "sql/d01/ybt_job_0001.sql"
    assert scripts[-1].relative_path == "sql/d00/ybt_job_1050.sql"

    # Security guard: path traversal inside an archive must still be rejected.
    bad_buf = BytesIO()
    with ZipFile(bad_buf, "w", compression=ZIP_DEFLATED) as zf:
        zf.writestr("../escape.sql", b"SELECT 1;")
    with pytest.raises(ValueError, match="unsafe path"):
        read_safe_script_archive(bad_buf.getvalue())


def test_p01_single_revision_idempotency_and_failure_preserves_previous_revision(db_session):
    institution = Institution(institution_code="SIMBANK_P01", institution_name="模拟银行 P0-1", status="active")
    db_session.add(institution)
    db_session.flush()

    user = User(
        username="p01_sync_bot",
        display_name="P0-1 同步演练账号",
        password_hash="not-used-in-unit-test",
        status="active",
    )
    db_session.add(user)
    db_session.flush()

    project = Project(
        institution_id=institution.id,
        name="P0-1 千文件仓库同步演练",
        bank_name="模拟银行",
    )
    db_session.add(project)
    db_session.flush()

    stored_file = StoredFile(
        institution_id=institution.id,
        project_id=project.id,
        storage_key="p01/drill/archive_bundle.sql",
        original_file_name="archive_bundle.sql",
        content_type="text/plain",
        byte_size=128,
        content_hash="f" * 64,
        classification="internal",
        created_by=user.id,
        enabled=True,
    )
    db_session.add(stored_file)
    db_session.flush()

    # Seed 1050 script file versions cleanly via bulk ORM objects to verify single-revision
    # snapshot assembly, idempotency, and rollback safety at >=1000 file scale.
    file_rows = [
        ScriptFile(
            institution_id=institution.id,
            project_id=project.id,
            relative_path=f"sql/d{idx % 10:02d}/ybt_job_{idx:04d}.sql",
            file_name=f"ybt_job_{idx:04d}.sql",
            file_type="sql",
            enabled=True,
            current_version_no=1,
        )
        for idx in range(1, 1051)
    ]
    db_session.add_all(file_rows)
    db_session.flush()

    version_rows = [
        ScriptFileVersion(
            project_id=project.id,
            script_file_id=row.id,
            version_no=1,
            git_commit_sha="a" * 40,
            file_hash=f"{idx:064x}",
            normalized_hash=f"{idx:064x}",
            raw_content_storage_file_id=stored_file.id,
            dialect="gbase",
            parse_status="parsed",
            created_by=user.id,
        )
        for idx, row in enumerate(file_rows, start=1)
    ]
    db_session.add_all(version_rows)
    db_session.flush()

    src_node = LineageNode(
        project_id=project.id,
        node_type="table",
        logical_name="src.core_prd",
        table_name="CORE_PRD",
        script_file_id=file_rows[0].id,
        script_file_version_id=version_rows[0].id,
    )
    mart_node = LineageNode(
        project_id=project.id,
        node_type="table",
        logical_name="mart.hyf_pd_bic_info",
        table_name="HYF_PD_BIC_INFO",
        script_file_id=file_rows[0].id,
        script_file_version_id=version_rows[0].id,
    )
    db_session.add_all([src_node, mart_node])
    db_session.flush()
    db_session.add(
        LineageEdge(
            project_id=project.id,
            source_node_id=src_node.id,
            target_node_id=mart_node.id,
            edge_type="table_flow",
            script_file_version_id=version_rows[0].id,
            enabled=True,
        )
    )
    db_session.commit()

    service = LineageRevisionService(db_session)
    # 1) Single revision over 1,050 files.
    first = service.build(
        project.id,
        created_by=user.id,
        trigger_type="git_sync",
        source_commit_sha="a" * 40,
        publish=True,
    )
    assert first.idempotent is False
    assert first.revision.revision_no == 1
    assert first.revision.status == "published"
    assert len(first.revision.source_manifest_json) == 1050
    assert first.node_count == 2
    assert first.edge_count == 1

    # 2) Repeated sync with identical 1,050-file manifest is idempotent (no duplicate revision).
    second = service.build(
        project.id,
        created_by=user.id,
        trigger_type="git_sync",
        source_commit_sha="a" * 40,
        publish=True,
    )
    assert second.idempotent is True
    assert second.revision.id == first.revision.id

    # 3) Failed next sync attempt (e.g. invalid project/mid-transaction error) preserves v1 active revision.
    with pytest.raises(ValueError, match="Project not found"):
        service.build(999999, trigger_type="git_sync", publish=True)

    db_session.expire_all()
    after = service.build(
        project.id,
        created_by=user.id,
        trigger_type="git_sync",
        source_commit_sha="a" * 40,
        publish=True,
    )
    assert after.idempotent is True
    assert after.revision.id == first.revision.id
    assert after.revision.status == "published"
