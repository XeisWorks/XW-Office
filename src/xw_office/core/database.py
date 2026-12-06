"""PostgreSQL / SQLAlchemy session factory (Phase 5)."""
from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from typing import cast

from sqlalchemy import Table, create_engine, inspect
from sqlalchemy.engine import Engine
from sqlalchemy.engine.url import make_url
from sqlalchemy.orm import Session, sessionmaker

from xw_office.core.config import AppConfig
from xw_office.models import (
    ApiSecret,
    Base,
    CustomerAftercareCase,
    CustomerAftercareItem,
    ExpenseIgnoreRule,
    ExpenseDocumentLink,
    ExpenseDocumentScan,
    ExpenseImportRun,
    ExpenseMatchRule,
    ExpensePurposeRule,
    ExpenseProfileAssignment,
    ExpensePosition,
    ExpensePositionAssignment,
    ExpensePositionRule,
    ExpenseReviewDecision,
    ExpenseShiftEntry,
    ExpenseSupplierLink,
    ExpenseTransactionSnapshot,
    InvoiceSearchIndex,
    PcRegistry,
    PlcShipment,
    PlcParcelManifest,
    PlcTrackingEvent,
    SettingKV,
    TaxFollowupDispatch,
)

_CORE_TABLES = cast(
    tuple[Table, ...],
    (
        ApiSecret.__table__,
        CustomerAftercareCase.__table__,
        CustomerAftercareItem.__table__,
        ExpenseIgnoreRule.__table__,
        ExpenseDocumentLink.__table__,
        ExpenseDocumentScan.__table__,
        ExpenseImportRun.__table__,
        ExpenseMatchRule.__table__,
        ExpensePurposeRule.__table__,
        ExpenseProfileAssignment.__table__,
        ExpensePosition.__table__,
        ExpensePositionAssignment.__table__,
        ExpensePositionRule.__table__,
        ExpenseReviewDecision.__table__,
        ExpenseShiftEntry.__table__,
        ExpenseSupplierLink.__table__,
        ExpenseTransactionSnapshot.__table__,
        InvoiceSearchIndex.__table__,
        PcRegistry.__table__,
        PlcShipment.__table__,
        PlcParcelManifest.__table__,
        PlcTrackingEvent.__table__,
        SettingKV.__table__,
        TaxFollowupDispatch.__table__,
    ),
)


def _validate_database_url(database_url: str) -> str:
    """Return a normalized database URL or raise a clear ValueError."""
    normalized = database_url.strip()
    if not normalized:
        raise ValueError("DATABASE_URL is not set")
    try:
        make_url(normalized)
    except Exception as exc:
        raise ValueError(f"DATABASE_URL is invalid: {exc}") from exc
    return normalized


def create_engine_from_config(config: AppConfig) -> Engine:
    """Create a SQLAlchemy engine from ``DATABASE_URL``."""
    database_url = _validate_database_url(config.database_url or "")
    # A disconnected workstation must not keep startup/shutdown waiting for
    # the driver's unbounded TCP connect default. Preserve explicit URL options.
    url = make_url(database_url)
    options = {}
    if url.get_backend_name() == "postgresql" and "connect_timeout" not in url.query:
        options["connect_timeout"] = 5
    return create_engine(database_url, pool_pre_ping=True, future=True, connect_args=options)


def ensure_core_tables(engine: Engine) -> tuple[str, ...]:
    """Create core persistence tables when they are missing."""
    existing_tables = set(inspect(engine).get_table_names())
    missing_tables = tuple(table.name for table in _CORE_TABLES if table.name not in existing_tables)
    if missing_tables:
        tables_to_create = [table for table in _CORE_TABLES if table.name in missing_tables]
        Base.metadata.create_all(engine, tables=tables_to_create, checkfirst=True)
    return missing_tables


def create_session_factory(config: AppConfig) -> sessionmaker[Session]:
    """Return a session factory bound to a new engine."""
    engine = create_engine_from_config(config)
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)


@contextmanager
def session_scope(factory: sessionmaker[Session]) -> Generator[Session, None, None]:
    """Provide a transactional scope around a series of operations."""
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
