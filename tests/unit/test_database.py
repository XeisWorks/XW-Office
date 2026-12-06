"""Tests for database helpers."""
import pytest
from sqlalchemy import create_engine, inspect

from xw_office.core.config import AppConfig
from xw_office.core.database import create_engine_from_config, ensure_core_tables


def test_create_engine_requires_database_url() -> None:
    with pytest.raises(ValueError, match="DATABASE_URL"):
        create_engine_from_config(AppConfig())


def test_create_engine_rejects_invalid_database_url() -> None:
    with pytest.raises(ValueError, match="DATABASE_URL is invalid"):
        create_engine_from_config(AppConfig(database_url="postgresql://user:pw@host:port/db"))


def test_ensure_core_tables_creates_missing_tables() -> None:
    engine = create_engine("sqlite:///:memory:", future=True)

    try:
        created_tables = ensure_core_tables(engine)
        expected = {
            "api_secret",
            "customer_aftercare_case",
            "customer_aftercare_item",
                "expense_ignore_rule",
                "expense_document_link",
                "expense_document_scan",
                "expense_import_run",
                "expense_match_rule",
                "expense_purpose_rule",
            "expense_position",
            "expense_position_assignment",
            "expense_position_rule",
            "expense_profile_assignment",
            "expense_review_decision",
            "expense_shift_entry",
            "expense_supplier_link",
            "expense_transaction_snapshot",
            "invoice_search_index",
            "pc_registry",
            "plc_shipment",
            "plc_parcel_manifest",
            "plc_tracking_event",
            "setting_kv",
            "tax_followup_dispatches",
        }
        assert set(created_tables) == expected
        assert expected.issubset(
            set(inspect(engine).get_table_names())
        )
        assert ensure_core_tables(engine) == ()
    finally:
        engine.dispose()

def test_postgresql_connection_timeout_is_bounded(monkeypatch) -> None:
    from xw_office.core import database

    calls = []
    monkeypatch.setattr(database, "create_engine", lambda *a, **kw: calls.append(kw))
    database.create_engine_from_config(AppConfig(database_url="postgresql://test@localhost/db"))
    database.create_engine_from_config(
        AppConfig(database_url="postgresql://test@localhost/db?connect_timeout=9")
    )
    database.create_engine_from_config(AppConfig(database_url="sqlite:///:memory:"))
    assert calls[0]["connect_args"] == {"connect_timeout": 5}
    assert calls[1]["connect_args"] == {}
    assert calls[2]["connect_args"] == {}
