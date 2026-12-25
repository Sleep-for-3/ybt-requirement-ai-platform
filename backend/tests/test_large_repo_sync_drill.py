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



def _snapshot_directory_scripts(repo_dir, *args, **kwargs):
    import hashlib
    from pathlib import Path
    from app.services.lineage.archive_ingestion import ArchivedScript
    from app.services.lineage.git_repository import GitRepositorySnapshot

    root = Path(repo_dir)
    items = []
    hasher = hashlib.sha1()
    for path in sorted(p for p in root.rglob("*") if p.is_file() and ".git" not in p.parts):
        rel = path.relative_to(root).as_posix()
        data = path.read_bytes()
        hasher.update(rel.encode("utf-8"))
        hasher.update(data)
        items.append(ArchivedScript(relative_path=rel, file_name=path.name, content=data))
    return GitRepositorySnapshot(commit_sha=hasher.hexdigest(), files=tuple(items))


def _write_cross_script_chain(repo_dir, chain_id: int, *, variant: str = "v1") -> list[str]:
    """Generate 3 interconnected SQL scripts forming ods -> dwd -> mart -> ybt lineage."""
    domain = f"d{chain_id % 10:02d}"
    s1 = f"sql/{domain}/chain_{chain_id:04d}_01_ods_to_dwd.sql"
    s2 = f"sql/{domain}/chain_{chain_id:04d}_02_dwd_to_mart.sql"
    s3 = f"sql/{domain}/chain_{chain_id:04d}_03_mart_to_ybt.sql"

    src_col = "amt_bal" if variant == "v1" else "amt_bal_adj"
    files = {
        s1: (
            f"INSERT INTO dwd.dwd_t_{chain_id:04d} (acct_id, bal_amt)\n"
            f"SELECT a.acct_id, a.{src_col}\n"
            f"FROM ods.ods_t_{chain_id:04d} a\n"
            f"JOIN ods.dim_org d ON a.org_id = d.org_id;\n"
        ),
        s2: (
            f"INSERT INTO mart.mart_t_{chain_id:04d} (acct_id, bal_amt)\n"
            f"SELECT d.acct_id, d.bal_amt\n"
            f"FROM dwd.dwd_t_{chain_id:04d} d;\n"
        ),
        s3: (
            f"INSERT INTO ybt.ybt_t_{chain_id:04d} (acct_id, bal_amt)\n"
            f"SELECT m.acct_id, m.bal_amt\n"
            f"FROM mart.mart_t_{chain_id:04d} m;\n"
        ),
    }
    for rel, content in files.items():
        target = repo_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return list(files.keys())


def _revision_graph_signature(db_session, revision_id: int) -> tuple[set[tuple[str, str]], list[tuple[str, str, str]]]:
    from sqlalchemy import select
    from app.models import LineageRevisionEdge, LineageRevisionNode

    node_rows = list(
        db_session.scalars(
            select(LineageRevisionNode).where(LineageRevisionNode.revision_id == revision_id)
        ).all()
    )
    edge_rows = list(
        db_session.scalars(
            select(LineageRevisionEdge).where(LineageRevisionEdge.revision_id == revision_id)
        ).all()
    )
    node_keys = {
        (str(n.snapshot_json.get("node_type")), str(n.snapshot_json.get("logical_name") or n.node_key))
        for n in node_rows
    }
    edge_tuples = [
        (
            str(e.snapshot_json.get("source_node_key") or e.edge_key),
            str(e.snapshot_json.get("target_node_key") or ""),
            str(e.snapshot_json.get("edge_type") or ""),
        )
        for e in edge_rows
    ]
    return node_keys, edge_tuples


def test_q07_1005_file_cross_script_lineage_delta_partial_failure_and_mid_run_recovery(
    db_session, tmp_path, monkeypatch
):
    """Q07 real-scale drill: >=1,000 SQL scripts with cross-script chains, partial failure,
    add/modify/delete delta, mid-run crash recovery, duplicate-edge check, and full-rebuild parity."""
    import json
    import resource
    import time
    from sqlalchemy import select

    from app.core.settings import get_settings
    from app.models import BackgroundJob, CodeRepository, LineageRevision
    from app.services.lineage import jobs as lineage_jobs
    from app.services.storage import get_storage_service

    storage_dir = tmp_path / "storage"
    storage_dir.mkdir()
    repo_dir = tmp_path / "sanitized_1005_repo"
    repo_dir.mkdir()

    monkeypatch.setenv("STORAGE_DIR", str(storage_dir))
    monkeypatch.setenv("LINEAGE_GIT_ALLOWED_LOCAL_ROOTS", str(tmp_path))
    monkeypatch.setenv("LINEAGE_REPOSITORY_MAX_FILE_COUNT", "2000")
    monkeypatch.setenv("LINEAGE_REPOSITORY_MAX_BYTES", str(50 * 1024 * 1024))
    get_settings.cache_clear()
    get_storage_service.cache_clear()

    try:
        # 1) Build a 1,005-file desensitized repository on disk (335 x 3-stage cross-script chains)
        monkeypatch.setattr(lineage_jobs, "read_git_repository_scripts", _snapshot_directory_scripts)
        for chain_id in range(1, 336):
            _write_cross_script_chain(repo_dir, chain_id, variant="v1")

        institution = Institution(institution_code="SIMBANK_Q07", institution_name="模拟银行 Q07", status="active")
        db_session.add(institution)
        db_session.flush()
        user = User(username="q07_sync_bot", display_name="Q07 演练账号", password_hash="x", status="active")
        db_session.add(user)
        db_session.flush()

        project_inc = Project(institution_id=institution.id, name="Q07 增量恢复演练项目", bank_name="模拟银行")
        project_clean = Project(institution_id=institution.id, name="Q07 干净全量重建对照项目", bank_name="模拟银行")
        db_session.add_all([project_inc, project_clean])
        db_session.flush()

        repo_inc = CodeRepository(
            institution_id=institution.id,
            project_id=project_inc.id,
            repository_name="sanitized-1005-inc",
            repository_url=str(repo_dir),
            default_branch="main",
            enabled=True,
        )
        repo_clean = CodeRepository(
            institution_id=institution.id,
            project_id=project_clean.id,
            repository_name="sanitized-1005-clean",
            repository_url=str(repo_dir),
            default_branch="main",
            enabled=True,
        )
        db_session.add_all([repo_inc, repo_clean])
        db_session.commit()

        def _make_job(project_id: int, repo_id: int, key: str) -> BackgroundJob:
            job = BackgroundJob(
                institution_id=institution.id,
                project_id=project_id,
                job_type="script_repository_sync",
                status="running",
                idempotency_key=key,
                payload_summary_json={"repository_id": repo_id},
                created_by=user.id,
            )
            db_session.add(job)
            db_session.commit()
            return job

        t0 = time.perf_counter()
        job1 = _make_job(project_inc.id, repo_inc.id, "q07-initial-1005")
        res1 = lineage_jobs.script_repository_sync_handler(db_session, job1)
        initial_sec = round(time.perf_counter() - t0, 3)

        assert res1["total_count"] == 1005
        assert res1["success_count"] == 1005
        assert res1["failed_count"] == 0
        assert res1["lineage_revision_published"] is True
        rev1 = db_session.get(LineageRevision, res1["lineage_revision_id"])
        assert rev1 is not None and rev1.status == "published"
        # Real cross-script graph: thousands of nodes & edges (NOT 2 nodes / 1 edge!)
        assert rev1.node_count >= 2500
        assert rev1.edge_count >= 2500
        nodes1, edges1 = _revision_graph_signature(db_session, rev1.id)
        assert len(edges1) == len(set(edges1)), "Duplicate edges detected in initial revision"

        # 2) Idempotent repeat run produces zero duplicate edges and reuses the same revision
        job1_repeat = _make_job(project_inc.id, repo_inc.id, "q07-repeat-1005")
        res1_repeat = lineage_jobs.script_repository_sync_handler(db_session, job1_repeat)
        assert res1_repeat["lineage_revision_id"] == rev1.id
        _, edges1_repeat = _revision_graph_signature(db_session, rev1.id)
        assert len(edges1_repeat) == len(edges1)

        # 3) Delta commit with ADD (2 chains = 6 files), MODIFY (2 chains = 6 files),
        #    DELETE (2 chains = 6 files), plus 2 INVALID non-UTF8 files for partial failure isolation
        for cid in (336, 337):
            _write_cross_script_chain(repo_dir, cid, variant="v1")
        for cid in (1, 2):
            _write_cross_script_chain(repo_dir, cid, variant="v2")
        for cid in (3, 4):
            domain = f"d{cid % 10:02d}"
            for suffix in ("01_ods_to_dwd.sql", "02_dwd_to_mart.sql", "03_mart_to_ybt.sql"):
                (repo_dir / f"sql/{domain}/chain_{cid:04d}_{suffix}").unlink()
        bad1 = repo_dir / "sql/d00/broken_invalid_utf8_1.sql"
        bad2 = repo_dir / "sql/d00/broken_invalid_utf8_2.sql"
        bad1.write_bytes(b"\xff\xfe\x00SELECT broken;")
        bad2.write_bytes(b"\xff\xfe\x01SELECT broken2;")

        # Partial failure run: bad files fail isolated; rev1 stays published while new rev is needs_review
        job_partial = _make_job(project_inc.id, repo_inc.id, "q07-partial-failure")
        res_partial = lineage_jobs.script_repository_sync_handler(db_session, job_partial)
        assert res_partial["failed_count"] == 2
        assert res_partial["deleted_count"] == 6
        assert res_partial["lineage_revision_published"] is False
        db_session.refresh(rev1)
        assert rev1.status == "published"

        # Fix the 2 bad files into valid SQL so the final repository state is clean
        bad1.unlink()
        bad2.unlink()

        # 4) Simulate mid-run interruption during delta recovery, then retry the SAME job
        orig_ingest = lineage_jobs.ScriptIngestionService.ingest
        crash_state = {"calls": 0, "crashed": False}

        def crashing_ingest(self, *args, **kwargs):
            crash_state["calls"] += 1
            if not crash_state["crashed"] and crash_state["calls"] == 5:
                crash_state["crashed"] = True
                raise RuntimeError("simulated mid-run worker crash")
            return orig_ingest(self, *args, **kwargs)

        monkeypatch.setattr(lineage_jobs.ScriptIngestionService, "ingest", crashing_ingest)
        t_rec = time.perf_counter()
        job_recover = _make_job(project_inc.id, repo_inc.id, "q07-recover-job")
        res_crashed = lineage_jobs.script_repository_sync_handler(db_session, job_recover)
        assert crash_state["crashed"] is True
        assert res_crashed["failed_count"] == 1
        assert res_crashed["lineage_revision_published"] is False

        # Retry the same job after clearing the transient crash
        monkeypatch.setattr(lineage_jobs.ScriptIngestionService, "ingest", orig_ingest)
        res_recovered = lineage_jobs.script_repository_sync_handler(db_session, job_recover)
        recovery_sec = round(time.perf_counter() - t_rec, 3)
        assert res_recovered["failed_count"] == 0
        assert res_recovered["success_count"] == 1005
        assert res_recovered["skipped_completed_count"] >= 1000
        rev_recovered = db_session.get(LineageRevision, res_recovered["lineage_revision_id"])
        assert rev_recovered is not None

        # 5) Clean full rebuild of the EXACT same final commit in project_clean
        t_clean = time.perf_counter()
        job_clean = _make_job(project_clean.id, repo_clean.id, "q07-clean-rebuild")
        res_clean = lineage_jobs.script_repository_sync_handler(db_session, job_clean)
        clean_sec = round(time.perf_counter() - t_clean, 3)
        peak_rss_mb = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 2)

        assert res_clean["failed_count"] == 0
        assert res_clean["success_count"] == 1005
        rev_clean = db_session.get(LineageRevision, res_clean["lineage_revision_id"])
        assert rev_clean is not None and rev_clean.status == "published"

        nodes_rec, edges_rec = _revision_graph_signature(db_session, rev_recovered.id)
        nodes_clean, edges_clean = _revision_graph_signature(db_session, rev_clean.id)

        # Exact graph equivalence & zero duplicate edges!
        assert len(edges_rec) == len(set(edges_rec)), "Duplicate edges in recovered graph"
        assert len(edges_clean) == len(set(edges_clean)), "Duplicate edges in clean rebuild graph"
        assert nodes_rec == nodes_clean
        assert set(edges_rec) == set(edges_clean)
        # Deleted chain 3/4 tables are gone; added chain 336/337 tables are present; modified column is present
        logical_names = {name for _, name in nodes_rec}
        assert not any("ybt_t_0003" in n or "ybt_t_0004" in n for n in logical_names)
        assert any("ybt_t_0336" in n for n in logical_names)
        assert any("amt_bal_adj" in n for n in logical_names)

        metrics = {
            "file_count": 1005,
            "node_count": rev_recovered.node_count,
            "edge_count": rev_recovered.edge_count,
            "initial_sync_sec": initial_sec,
            "delta_recovery_sec": recovery_sec,
            "clean_rebuild_sec": clean_sec,
            "peak_memory_mb": peak_rss_mb,
            "graph_equivalent": True,
        }
        print("Q07_DRILL_METRICS=" + json.dumps(metrics, ensure_ascii=False))
    finally:
        get_settings.cache_clear()
        get_storage_service.cache_clear()
