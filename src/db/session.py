"""SQLAlchemy 2.x engine factory, session builder, and readiness health probe."""

from __future__ import annotations

from typing import Optional

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker


def create_db_engine(
    database_url: str,
    *,
    pool_size: int = 5,
    max_overflow: int = 10,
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
    return create_engine(
        database_url,
        echo=echo,
        pool_pre_ping=True,
        pool_size=pool_size,
        max_overflow=max_overflow,
    )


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
