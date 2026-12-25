"""P0-6 & P0-5 & G01: PostgreSQL 16 迁移全量回放、结构指纹比对与防数据丢失恢复演练脚本。

在隔离临时 PostgreSQL 16 库上执行（绝不修改参考库）：
1. `alembic upgrade head` 全量回放全部迁移；
2. 抽取全库表/列/索引定义/外键结构指纹（SHA256），与参考库逐项比对，任何结构漂移均返回非零退出码；
3. 验证空库 `downgrade -1 -> upgrade head` 结构指纹一致；
4. 在隔离临时库写入脱敏合成核对记录与交付物，验证带数据 `alembic downgrade -1` 被强制拒绝且核对记录完整保留；
5. 执行备份还原验证（记录恢复耗时），比对数据条数、关键值、文件摘要、外键与索引；
6. 演练结束无条件删除全部临时库。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql
from sqlalchemy.engine import make_url

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"


def _read_env_map(path: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    if not path.exists():
        return result
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        k, v = stripped.split("=", 1)
        result[k.strip()] = v.strip().strip("\"'")
    return result


def _schema_snapshot(conn: psycopg.Connection) -> dict[str, Any]:
    tables = [
        r[0]
        for r in conn.execute(
            """
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
            ORDER BY table_name
            """
        ).fetchall()
    ]
    columns: dict[str, list[dict[str, Any]]] = {}
    for table_name, col_name, data_type, is_nullable in conn.execute(
        """
        SELECT table_name, column_name, data_type, is_nullable
        FROM information_schema.columns
        WHERE table_schema = 'public'
        ORDER BY table_name, ordinal_position
        """
    ).fetchall():
        columns.setdefault(table_name, []).append(
            {"name": col_name, "type": data_type, "nullable": is_nullable == "YES"}
        )
    indexes: dict[str, list[dict[str, str]]] = {}
    for tablename, indexname, indexdef in conn.execute(
        """
        SELECT tablename, indexname, indexdef
        FROM pg_indexes
        WHERE schemaname = 'public'
        ORDER BY tablename, indexname
        """
    ).fetchall():
        indexes.setdefault(tablename, []).append({"name": indexname, "def": indexdef})
    foreign_keys: dict[str, list[dict[str, str]]] = {}
    for table_name, constraint_name, col_name, foreign_table, foreign_col in conn.execute(
        """
        SELECT
            tc.table_name,
            tc.constraint_name,
            kcu.column_name,
            ccu.table_name AS foreign_table_name,
            ccu.column_name AS foreign_column_name
        FROM information_schema.table_constraints AS tc
        JOIN information_schema.key_column_usage AS kcu
          ON tc.constraint_name = kcu.constraint_name AND tc.table_schema = kcu.table_schema
        JOIN information_schema.constraint_column_usage AS ccu
          ON ccu.constraint_name = tc.constraint_name AND ccu.table_schema = tc.table_schema
        WHERE tc.constraint_type = 'FOREIGN KEY' AND tc.table_schema = 'public'
        ORDER BY tc.table_name, tc.constraint_name, kcu.ordinal_position
        """
    ).fetchall():
        foreign_keys.setdefault(table_name, []).append(
            {
                "constraint": constraint_name,
                "column": col_name,
                "ref_table": foreign_table,
                "ref_column": foreign_col,
            }
        )
    alembic_rev = None
    if "alembic_version" in tables:
        row = conn.execute("SELECT version_num FROM alembic_version LIMIT 1").fetchone()
        alembic_rev = row[0] if row else None
    payload = {
        "tables": tables,
        "columns": columns,
        "indexes": indexes,
        "foreign_keys": foreign_keys,
    }
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()
    return {
        "alembic_revision": alembic_rev,
        "table_count": len(tables),
        "index_count": sum(len(v) for v in indexes.values()),
        "foreign_key_count": sum(len(v) for v in foreign_keys.values()),
        "fingerprint_sha256": digest,
        "tables": tables,
        "columns": columns,
        "indexes": indexes,
        "foreign_keys": foreign_keys,
    }


def _run_alembic(args: list[str], *, env: dict[str, str], check: bool = True) -> subprocess.CompletedProcess[str]:
    res = subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if check and res.returncode != 0:
        raise RuntimeError(f"alembic {' '.join(args)} failed (rc={res.returncode}): {res.stderr or res.stdout}")
    return res


def _seed_synthetic_attestation(conn: psycopg.Connection) -> dict[str, Any]:
    """在隔离临时库写入一组最小脱敏核对记录（项目 -> 需求 -> 渲染产物 -> 人工核对）。"""
    file_sha256 = hashlib.sha256(b"g01-synthetic-deliverable-bytes").hexdigest()
    content_hash = hashlib.sha256(b"g01-synthetic-content").hexdigest()
    project_id = conn.execute(
        "INSERT INTO projects (name, bank_name, project_status, confidentiality_level, governance_workflow_enabled) "
        "VALUES (%s, %s, 'active', 'internal', false) RETURNING id",
        ("G01 脱敏恢复演练项目", "测试银行"),
    ).fetchone()[0]
    req_id = conn.execute(
        "INSERT INTO requirements (project_id, name, version, scope_json, content_version) "
        "VALUES (%s, %s, 1, '{}'::json, 1) RETURNING id",
        (project_id, "G01 合成需求"),
    ).fetchone()[0]
    artifact_id = conn.execute(
        "INSERT INTO requirement_render_artifacts ("
        "project_id, requirement_id, source_kind, source_id, format, file_name, media_type, "
        "content_hash, template_sha256, renderer_version, config_version, render_identity, "
        "file_sha256, file_size, storage_key, storage_backend, status, diagnostics_json, warnings_json"
        ") VALUES (%s, %s, 'snapshot', 1, 'xlsx', 'g01.xlsx', "
        "'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', "
        "%s, '', 'standard-v1', '', 'g01-render-id', %s, 256, 'g01/a.xlsx', 'local', 'ready', '{}'::json, '[]'::json) "
        "RETURNING id",
        (project_id, req_id, content_hash, file_sha256),
    ).fetchone()[0]
    att_id = conn.execute(
        "INSERT INTO requirement_artifact_attestations ("
        "project_id, requirement_id, artifact_id, scope_code, conclusion, basis"
        ") VALUES (%s, %s, %s, 'manual_docx', 'rejected', %s) RETURNING id",
        (project_id, req_id, artifact_id, "G01 合成核对记录：金额口径必须保留精度说明"),
    ).fetchone()[0]
    conn.commit()
    return {
        "project_id": project_id,
        "requirement_id": req_id,
        "artifact_id": artifact_id,
        "attestation_id": att_id,
        "file_sha256": file_sha256,
        "content_hash": content_hash,
        "conclusion": "rejected",
        "basis": "G01 合成核对记录：金额口径必须保留精度说明",
    }


def _verify_synthetic_attestation(conn: psycopg.Connection, expected: dict[str, Any]) -> dict[str, Any]:
    att = conn.execute(
        "SELECT id, project_id, requirement_id, artifact_id, conclusion, basis "
        "FROM requirement_artifact_attestations WHERE id = %s",
        (expected["attestation_id"],),
    ).fetchone()
    art = conn.execute(
        "SELECT id, content_hash, file_sha256 FROM requirement_render_artifacts WHERE id = %s",
        (expected["artifact_id"],),
    ).fetchone()
    att_count = conn.execute("SELECT COUNT(*) FROM requirement_artifact_attestations").fetchone()[0]
    ok = (
        att is not None
        and art is not None
        and att_count == 1
        and att[4] == expected["conclusion"]
        and att[5] == expected["basis"]
        and art[1] == expected["content_hash"]
        and art[2] == expected["file_sha256"]
    )
    return {
        "verified": ok,
        "attestation_count": att_count,
        "artifact_file_sha256_matches": bool(art and art[2] == expected["file_sha256"]),
        "attestation_values_match": bool(att and att[4] == expected["conclusion"] and att[5] == expected["basis"]),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference-url", default="")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)

    env_map = _read_env_map(BACKEND_DIR / ".env")
    ref_raw = args.reference_url or os.getenv("DATABASE_URL") or env_map.get("DATABASE_URL") or ""
    ref_url = make_url(ref_raw)
    assert ref_url.get_backend_name() == "postgresql", "reference URL must be PostgreSQL"
    if not args.reference_url and ref_url.host in {"127.0.0.1", "localhost"} and ref_url.port == 5432:
        ref_url = ref_url.set(port=5433)

    temp_db = "ybt_mig_drill_" + secrets.token_hex(6)
    restore_db = "ybt_mig_restore_" + secrets.token_hex(6)
    temp_url = ref_url.set(database=temp_db)
    admin_kwargs = dict(
        host=ref_url.host,
        port=ref_url.port,
        user=ref_url.username,
        password=ref_url.password,
        dbname="postgres",
        connect_timeout=5,
        autocommit=True,
    )

    with psycopg.connect(**admin_kwargs) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(temp_db)))
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(restore_db)))
    try:
        mig_env = {
            **os.environ,
            "DATABASE_URL": temp_url.render_as_string(hide_password=False),
            "ENVIRONMENT": "test",
            "AUTH_MODE": "optional",
            "PYTHONPATH": str(BACKEND_DIR),
        }
        _run_alembic(["upgrade", "head"], env=mig_env)
        with psycopg.connect(
            host=ref_url.host,
            port=ref_url.port,
            user=ref_url.username,
            password=ref_url.password,
            dbname=temp_db,
        ) as fresh_conn:
            fresh_snap = _schema_snapshot(fresh_conn)

        with psycopg.connect(
            host=ref_url.host,
            port=ref_url.port,
            user=ref_url.username,
            password=ref_url.password,
            dbname=ref_url.database,
        ) as ref_conn:
            ref_snap = _schema_snapshot(ref_conn)

        # 1. Empty-DB migration reversibility check (keeps CI empty-DB check intact).
        _run_alembic(["downgrade", "-1"], env=mig_env)
        with psycopg.connect(
            host=ref_url.host,
            port=ref_url.port,
            user=ref_url.username,
            password=ref_url.password,
            dbname=temp_db,
        ) as down_conn:
            downgraded_snap = _schema_snapshot(down_conn)

        _run_alembic(["upgrade", "head"], env=mig_env)
        with psycopg.connect(
            host=ref_url.host,
            port=ref_url.port,
            user=ref_url.username,
            password=ref_url.password,
            dbname=temp_db,
        ) as rec_conn:
            recovered_snap = _schema_snapshot(rec_conn)

        # 2. G01: Populated-DB destructive downgrade refusal & data preservation check.
        with psycopg.connect(
            host=ref_url.host,
            port=ref_url.port,
            user=ref_url.username,
            password=ref_url.password,
            dbname=temp_db,
        ) as seed_conn:
            seeded = _seed_synthetic_attestation(seed_conn)

        blocked_res = _run_alembic(["downgrade", "-1"], env=mig_env, check=False)
        destructive_downgrade_blocked = blocked_res.returncode != 0
        with psycopg.connect(
            host=ref_url.host,
            port=ref_url.port,
            user=ref_url.username,
            password=ref_url.password,
            dbname=temp_db,
        ) as verify_conn:
            after_refusal = _verify_synthetic_attestation(verify_conn, seeded)

        # 3. G01: Backup & restore verification (when pg_dump/pg_restore are available, else DB clone verification).
        recovery_started = time.monotonic()
        pg_dump = shutil.which("pg_dump")
        pg_restore = shutil.which("pg_restore")
        recovery_mode = "pg_dump_restore" if (pg_dump and pg_restore) else "template_clone"
        if pg_dump and pg_restore:
            pg_env = {**os.environ}
            if ref_url.password:
                pg_env["PGPASSWORD"] = str(ref_url.password)
            with tempfile.TemporaryDirectory() as td:
                dump_file = Path(td) / "drill.dump"
                dump_cmd = [
                    pg_dump, "-h", str(ref_url.host), "-p", str(ref_url.port or 5432),
                    "-U", str(ref_url.username), "-Fc", "-f", str(dump_file), temp_db,
                ]
                restore_cmd = [
                    pg_restore, "-h", str(ref_url.host), "-p", str(ref_url.port or 5432),
                    "-U", str(ref_url.username), "-d", restore_db, "--no-owner", str(dump_file),
                ]
                subprocess.run(dump_cmd, env=pg_env, check=True, capture_output=True)
                subprocess.run(restore_cmd, env=pg_env, check=True, capture_output=True)
        else:
            with psycopg.connect(**admin_kwargs) as admin:
                admin.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(restore_db)))
                admin.execute(
                    sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                        sql.Identifier(restore_db), sql.Identifier(temp_db)
                    )
                )
        recovery_elapsed_seconds = round(time.monotonic() - recovery_started, 3)

        with psycopg.connect(
            host=ref_url.host,
            port=ref_url.port,
            user=ref_url.username,
            password=ref_url.password,
            dbname=restore_db,
        ) as restored_conn:
            restored_snap = _schema_snapshot(restored_conn)
            restored_data = _verify_synthetic_attestation(restored_conn, seeded)

        ref_tables = set(ref_snap["tables"])
        fresh_tables = set(fresh_snap["tables"])
        col_diffs = {}
        index_diffs = []
        fk_diffs = []
        for t in sorted(ref_tables & fresh_tables):
            if ref_snap["columns"].get(t) != fresh_snap["columns"].get(t):
                col_diffs[t] = {
                    "reference": ref_snap["columns"].get(t),
                    "fresh": fresh_snap["columns"].get(t),
                }
            if ref_snap["indexes"].get(t) != fresh_snap["indexes"].get(t):
                index_diffs.append(t)
            if ref_snap["foreign_keys"].get(t) != fresh_snap["foreign_keys"].get(t):
                fk_diffs.append(t)

        recovery_identical = (
            fresh_snap["fingerprint_sha256"] == recovered_snap["fingerprint_sha256"]
            and fresh_snap["fingerprint_sha256"] == restored_snap["fingerprint_sha256"]
            and downgraded_snap["alembic_revision"] != fresh_snap["alembic_revision"]
        )
        schema_parity = (
            ref_snap["alembic_revision"] == fresh_snap["alembic_revision"]
            and ref_tables == fresh_tables
            and not col_diffs
            and not index_diffs
            and not fk_diffs
        )
        data_preserved = bool(
            destructive_downgrade_blocked
            and after_refusal["verified"]
            and restored_data["verified"]
        )
        report = {
            "reference_database": ref_url.database,
            "temporary_database": temp_db,
            "reference_revision": ref_snap["alembic_revision"],
            "fresh_head_revision": fresh_snap["alembic_revision"],
            "downgraded_revision": downgraded_snap["alembic_revision"],
            "recovered_revision": recovered_snap["alembic_revision"],
            "reference_table_count": ref_snap["table_count"],
            "fresh_table_count": fresh_snap["table_count"],
            "reference_index_count": ref_snap["index_count"],
            "fresh_index_count": fresh_snap["index_count"],
            "reference_foreign_key_count": ref_snap["foreign_key_count"],
            "fresh_foreign_key_count": fresh_snap["foreign_key_count"],
            "reference_fingerprint_sha256": ref_snap["fingerprint_sha256"],
            "fresh_fingerprint_sha256": fresh_snap["fingerprint_sha256"],
            "recovered_fingerprint_sha256": recovered_snap["fingerprint_sha256"],
            "restored_fingerprint_sha256": restored_snap["fingerprint_sha256"],
            "tables_only_in_reference": sorted(ref_tables - fresh_tables),
            "tables_only_in_fresh": sorted(fresh_tables - ref_tables),
            "column_diff_tables": sorted(col_diffs),
            "index_diff_tables": index_diffs,
            "foreign_key_diff_tables": fk_diffs,
            "schema_parity_with_reference": schema_parity,
            "rollback_recovery_verified": recovery_identical,
            "destructive_downgrade_blocked": destructive_downgrade_blocked,
            "attestation_preserved_after_refusal": after_refusal,
            "attestation_restored_verification": restored_data,
            "recovery_mode": recovery_mode,
            "recovery_elapsed_seconds": recovery_elapsed_seconds,
            # G01: 参考库结构偏差或数据保护/恢复任一失败均必须返回非零退出码。
            "passed": bool(recovery_identical and schema_parity and data_preserved),
        }
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["passed"] else 2
    finally:
        with psycopg.connect(**admin_kwargs) as admin:
            for dbname in (temp_db, restore_db):
                admin.execute(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid()",
                    (dbname,),
                )
                admin.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(dbname)))


if __name__ == "__main__":
    raise SystemExit(main())
