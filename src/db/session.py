"""SQLAlchemy 2.x engine factory, session builder, and readiness health probe."""

from __future__ import annotations

from typing import Any, Optional

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

_LIBPQ_DRIVERS: frozenset[str] = frozenset({"psycopg", "psycopg2"})


def build_postgres_connect_args(
    database_url: str,
    *,
    connect_timeout_seconds: int = 10,
    statement_timeout_ms: int = 30_000,
) -> dict[str, Any]:
    """Build safe PostgreSQL `psycopg`/`psycopg2` `connect_args` respecting explicit URL params."""
    url_obj = make_url(database_url)
    if url_obj.get_backend_name() != "postgresql":
        return {}
    if url_obj.get_driver_name() not in _LIBPQ_DRIVERS:
        return {}

    connect_args: dict[str, Any] = {}
    if connect_timeout_seconds > 0 and "connect_timeout" not in url_obj.query:
        connect_args["connect_timeout"] = int(connect_timeout_seconds)

    if statement_timeout_ms > 0:
        raw_options = url_obj.query.get("options", "")
        existing_options = (
            raw_options if isinstance(raw_options, str) else " ".join(raw_options)
        ).strip()
        if "statement_timeout" not in existing_options:
            stmt_opt = f"-c statement_timeout={int(statement_timeout_ms)}"
            connect_args["options"] = (
                f"{existing_options} {stmt_opt}".strip() if existing_options else stmt_opt
            )
    return connect_args


def create_db_engine(
    database_url: str,
    *,
    pool_size: int = 5,
    max_overflow: int = 10,
    pool_recycle: int = 1800,
    pool_timeout: int = 30,
    connect_timeout_seconds: int = 10,
    statement_timeout_ms: int = 30_000,
    echo: bool = False,
) -> Engine:
    """Create a configured SQLAlchemy Engine (PostgreSQL 15/16 default; SQLite for tests)."""
    url_lower = database_url.strip().lower()
    if url_lower.startswith("sqlite"):
        engine = create_engine(
            database_url,
            echo=echo,
            connect_args={"check_same_thread": False},
        )

        # Official SQLAlchemy recipe so SQLite honors nested SAVEPOINT rollback identically to Postgres.
        @event.listens_for(engine, "connect")
        def _sqlite_on_connect(dbapi_connection, _connection_record) -> None:  # type: ignore[no-untyped-def]
            dbapi_connection.isolation_level = None

        @event.listens_for(engine, "begin")
        def _sqlite_on_begin(conn) -> None:  # type: ignore[no-untyped-def]
            conn.exec_driver_sql("BEGIN")

        return engine

    connect_args = build_postgres_connect_args(
        database_url,
        connect_timeout_seconds=connect_timeout_seconds,
        statement_timeout_ms=statement_timeout_ms,
    )
    engine_kwargs: dict[str, Any] = {
        "echo": echo,
        "pool_pre_ping": True,
        "pool_size": pool_size,
        "max_overflow": max_overflow,
        "pool_recycle": pool_recycle,
        "pool_timeout": pool_timeout,
    }
    if connect_args:
        engine_kwargs["connect_args"] = connect_args
    return create_engine(database_url, **engine_kwargs)


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Return a configured `sessionmaker` with `expire_on_commit=False`."""
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def check_database_health(engine: Engine) -> tuple[bool, Optional[str]]:
    """Run lightweight `SELECT 1` readiness probe against the configured database."""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True, None
    except (SQLAlchemyError, OSError) as exc:
        return False, type(exc).__name__
