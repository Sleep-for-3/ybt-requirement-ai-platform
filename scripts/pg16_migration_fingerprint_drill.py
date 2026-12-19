"""P0-6 & P0-5: PostgreSQL 16 迁移全量回放、结构指纹比对与回滚恢复演练脚本。

在隔离临时 PostgreSQL 16 库上执行：
1. `alembic upgrade head` 全量回放全部迁移；
2. 抽取全库表/列/索引结构指纹（SHA256），并与参考库（脱敏生产/交接副本）逐表比对；
3. 执行 `alembic downgrade -1` → `alembic upgrade head` 回滚恢复演练，验证恢复前后结构指纹 100% 一致；
4. 演练结束无条件删除临时库，绝不修改参考库。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import subprocess
import sys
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
    indexes: dict[str, list[str]] = {}
    for tablename, indexname in conn.execute(
        """
        SELECT tablename, indexname
        FROM pg_indexes
        WHERE schemaname = 'public'
        ORDER BY tablename, indexname
        """
    ).fetchall():
        indexes.setdefault(tablename, []).append(indexname)
    alembic_rev = None
    if "alembic_version" in tables:
        row = conn.execute("SELECT version_num FROM alembic_version LIMIT 1").fetchone()
        alembic_rev = row[0] if row else None
    payload = {"tables": tables, "columns": columns, "indexes": indexes}
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()
    return {
        "alembic_revision": alembic_rev,
        "table_count": len(tables),
        "index_count": sum(len(v) for v in indexes.values()),
        "fingerprint_sha256": digest,
        "tables": tables,
        "columns": columns,
    }


def _run_alembic(args: list[str], *, env: dict[str, str]) -> str:
    res = subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        raise RuntimeError(f"alembic {' '.join(args)} failed (rc={res.returncode}): {res.stderr or res.stdout}")
    return (res.stdout or "").strip()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference-url", default="")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)

    env_map = _read_env_map(BACKEND_DIR / ".env")
    ref_raw = args.reference_url or os.getenv("DATABASE_URL") or env_map.get("DATABASE_URL") or ""
    ref_url = make_url(ref_raw)
    assert ref_url.get_backend_name() == "postgresql", "reference URL must be PostgreSQL"
    if ref_url.host in {"127.0.0.1", "localhost"} and ref_url.port == 5432:
        ref_url = ref_url.set(port=5433)

    temp_db = "ybt_mig_drill_" + secrets.token_hex(6)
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

        # Rollback & recovery drill: downgrade -1 -> verify rev moved -> upgrade head -> verify identical fingerprint.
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

        ref_tables = set(ref_snap["tables"])
        fresh_tables = set(fresh_snap["tables"])
        col_diffs = {}
        for t in sorted(ref_tables & fresh_tables):
            if ref_snap["columns"].get(t) != fresh_snap["columns"].get(t):
                col_diffs[t] = {
                    "reference": ref_snap["columns"].get(t),
                    "fresh": fresh_snap["columns"].get(t),
                }

        recovery_identical = (
            fresh_snap["fingerprint_sha256"] == recovered_snap["fingerprint_sha256"]
            and downgraded_snap["alembic_revision"] != fresh_snap["alembic_revision"]
        )
        schema_parity = (
            ref_snap["alembic_revision"] == fresh_snap["alembic_revision"]
            and ref_tables == fresh_tables
            and not col_diffs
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
            "reference_fingerprint_sha256": ref_snap["fingerprint_sha256"],
            "fresh_fingerprint_sha256": fresh_snap["fingerprint_sha256"],
            "recovered_fingerprint_sha256": recovered_snap["fingerprint_sha256"],
            "tables_only_in_reference": sorted(ref_tables - fresh_tables),
            "tables_only_in_fresh": sorted(fresh_tables - ref_tables),
            "column_diff_tables": sorted(col_diffs),
            "schema_parity_with_reference": schema_parity,
            "rollback_recovery_verified": recovery_identical,
            "passed": recovery_identical,
        }
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["passed"] else 2
    finally:
        with psycopg.connect(**admin_kwargs) as admin:
            admin.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid()",
                (temp_db,),
            )
            admin.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(temp_db)))


if __name__ == "__main__":
    raise SystemExit(main())
