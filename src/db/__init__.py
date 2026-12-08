"""SQLAlchemy 2.x tenant-isolated persistence layer for WealthVault-AI."""

from src.db.models import (
    Base,
    CalculationAuditRunORM,
    ChurnStateORM,
    InputSnapshotORM,
    PortfolioSnapshotORM,
)
from src.db.repositories import (
    SqlAlchemyAuditLedgerRepository,
    SqlAlchemyChurnStateRepository,
    SqlAlchemyInputSnapshotRepository,
    SqlAlchemyPortfolioSnapshotRepository,
    SqlAlchemyUnitOfWork,
)
from src.db.session import (
    build_postgres_connect_args,
    check_database_health,
    create_db_engine,
    create_session_factory,
)

__all__ = [
    "Base",
    "CalculationAuditRunORM",
    "ChurnStateORM",
    "InputSnapshotORM",
    "PortfolioSnapshotORM",
    "SqlAlchemyAuditLedgerRepository",
    "SqlAlchemyChurnStateRepository",
    "SqlAlchemyInputSnapshotRepository",
    "SqlAlchemyPortfolioSnapshotRepository",
    "SqlAlchemyUnitOfWork",
    "build_postgres_connect_args",
    "check_database_health",
    "create_db_engine",
    "create_session_factory",
]
