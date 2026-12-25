"""G01 regressions: prevent destructive downgrade when attestations exist and fail closed on drift."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy import create_engine, text

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _run_alembic(db_url: str, *args: str) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "DATABASE_URL": db_url,
        "ENVIRONMENT": "test",
        "AUTH_MODE": "optional",
        "APP_SECRET_KEY": "g01-test-app-secret-key-32-chars-minimum",
        "JWT_SECRET_KEY": "g01-test-jwt-secret-key-32-chars-minimum",
        "PYTHONPATH": str(BACKEND_DIR),
    }
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_g01_empty_db_downgrade_still_works_while_populated_attestations_block_downgrade(tmp_path):
    db_file = tmp_path / "g01_mig.db"
    db_url = f"sqlite:///{db_file.as_posix()}"

    up = _run_alembic(db_url, "upgrade", "head")
    assert up.returncode == 0, up.stderr or up.stdout

    # Empty table: downgrade -1 -> upgrade head still succeeds (CI migrations job compatibility).
    down_empty = _run_alembic(db_url, "downgrade", "-1")
    assert down_empty.returncode == 0, down_empty.stderr or down_empty.stdout
    up_again = _run_alembic(db_url, "upgrade", "head")
    assert up_again.returncode == 0, up_again.stderr or up_again.stdout

    # Populate a human attestation record -> downgrade -1 MUST be refused and data preserved!
    engine = create_engine(db_url)
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO projects (id, name, project_status, confidentiality_level, governance_workflow_enabled) "
                    "VALUES (1, 'G01项目', 'active', 'internal', 0)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO requirements (id, project_id, name, version, scope_json, content_version) "
                    "VALUES (1, 1, 'G01需求', 1, '{}', 1)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO requirement_render_artifacts ("
                    "id, project_id, requirement_id, source_kind, source_id, format, file_name, media_type, "
                    "content_hash, template_sha256, renderer_version, config_version, render_identity, "
                    "file_sha256, file_size, storage_key, storage_backend, status, diagnostics_json, warnings_json"
                    ") VALUES (1, 1, 1, 'snapshot', 1, 'xlsx', 'a.xlsx', 'application/octet-stream', "
                    "'hash1', '', 'v1', '', 'rid1', 'fsha1', 100, 'k1', 'local', 'ready', '{}', '[]')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO requirement_artifact_attestations ("
                    "id, project_id, requirement_id, artifact_id, scope_code, conclusion, basis"
                    ") VALUES (1, 1, 1, 1, 'manual_docx', 'rejected', 'G01核对记录不可丢失')"
                )
            )
    finally:
        engine.dispose()

    blocked = _run_alembic(db_url, "downgrade", "-1")
    assert blocked.returncode != 0, "downgrade with populated attestations MUST fail"
    assert "Refusing destructive downgrade" in (blocked.stderr + blocked.stdout)

    engine = create_engine(db_url)
    try:
        with engine.connect() as conn:
            rows = conn.execute(
                text("SELECT id, conclusion, basis FROM requirement_artifact_attestations")
            ).fetchall()
            assert rows == [(1, "rejected", "G01核对记录不可丢失")]
    finally:
        engine.dispose()
