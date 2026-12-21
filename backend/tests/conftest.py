from collections.abc import Iterator
import os

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

# A developer's ignored ``backend/.env`` may intentionally enable the real
# Product 5.1 runtime.  Unit and API tests must never inherit that runtime or
# spend external-model quota during collection.  Set the isolated defaults
# before importing application modules; individual runtime tests can still
# override them with ``monkeypatch`` or explicit ``Settings`` values.
# 需要真实模型专项验收时显式设置 VNEXT_ALLOW_REAL_RUNTIME=1（默认仍然全部隔离）。
if os.environ.get("VNEXT_ALLOW_REAL_RUNTIME") != "1":
    for _name, _value in {
        "LLM_PROVIDER": "mock",
        "LLM_BASE_URL": "",
        "LLM_MODEL": "",
        "LLM_API_KEY_ENV_NAME": "",
        "EMBEDDING_PROVIDER": "mock",
        "EMBEDDING_BASE_URL": "",
        "EMBEDDING_MODEL": "",
        "EMBEDDING_DIMENSION": "0",
        "EMBEDDING_API_KEY_ENV_NAME": "",
        "VECTOR_STORE_PROVIDER": "mock",
        "MILVUS_URI": "",
        # API fixtures create an isolated SQLite database and do not carry a
        # login token.  Keep the deployment's required-auth setting from
        # leaking into unit tests; auth-specific tests opt in explicitly.
        "AUTH_MODE": "optional",
        # API tests use the in-process queue; never inherit a developer's
        # Celery/Redis deployment endpoints from backend/.env.
        "TASK_QUEUE_PROVIDER": "inline",
        "REDIS_URL": "redis://127.0.0.1:6379/0",
        "CELERY_BROKER_URL": "redis://127.0.0.1:6379/0",
        "CELERY_RESULT_BACKEND": "redis://127.0.0.1:6379/1",
    }.items():
        os.environ[_name] = _value

from app.core.database import Base
from app.core.observability import _lock, _rate_windows


@pytest.fixture(autouse=True)
def reset_rate_limit_state() -> Iterator[None]:
    """Keep each test independent from process-global request throttling state."""
    with _lock:
        _rate_windows.clear()
    yield
    with _lock:
        _rate_windows.clear()


_PG_ENGINES: dict[str, object] = {}


@pytest.fixture()
def db_session() -> Iterator[Session]:
    """Provide an isolated database session.

    Defaults to in-memory SQLite for fast unit tests. When ``TEST_DATABASE_URL`` is set
    (for example in the CI PostgreSQL 16 compatibility job), binds directly to that
    database, creates schema once per process, and truncates tables cleanly between tests
    so PostgreSQL dialect, datetime/timezone, and transaction concurrency behavior are
    exercised fast and deterministically (P1-4).
    """
    test_url = (os.environ.get("TEST_DATABASE_URL") or "").strip()
    if test_url:
        engine = _PG_ENGINES.get(test_url)
        if engine is None:
            engine = create_engine(test_url, pool_pre_ping=True)
            Base.metadata.create_all(engine)
            _PG_ENGINES[test_url] = engine
        SessionLocal = sessionmaker(bind=engine)
        session = SessionLocal()
        try:
            yield session
        finally:
            session.rollback()
            session.close()
            table_names = [table.name for table in reversed(Base.metadata.sorted_tables)]
            if table_names:
                quoted = ", ".join(f'"{name}"' for name in table_names)
                with engine.begin() as conn:
                    conn.execute(text(f"TRUNCATE TABLE {quoted} RESTART IDENTITY CASCADE"))
        return

    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(engine)
        engine.dispose()
