from __future__ import annotations

from pathlib import Path
from datetime import date
import pytest

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from scripts.product_hub.check_inventory_cutover import (
    _resolve_database_url,
    assess_cutover,
    assess_internal_cutover,
    assess_runtime_configuration,
)
from xw_office.models.base import Base
from xw_office.models.product_hub import Product, ProductVariant
from xw_office.services.product_hub.inventory_opening import opening
from scripts.product_hub.initialize_inventory import run
from xw_office.models.product_hub_inventory import InventoryMovement
from xw_office.models.settings_kv import SettingKV


def test_opening_command_checks_preview_and_replays_without_new_movements() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    with factory.begin() as session:
        product = Product(sku="EXT", name="External", slug="ext", status="live", active=True,
                          product_type="physical", attributes={"article_kind": "external_print"})
        session.add(product)
        session.flush()
        session.add(ProductVariant(sku=product.sku, product_id=product.id))
    start = date(2026, 1, 1)
    preview = run(factory, start)
    assert preview["units"] == 150
    with pytest.raises(ValueError, match="Vorschau geändert"):
        run(factory, date(2026, 1, 2), str(preview["preview"]))
    with factory() as session:
        assert session.query(InventoryMovement).count() == 0
        assert session.query(SettingKV).count() == 0
    result = run(factory, start, str(preview["preview"]))
    assert result["mode"] == "applied" and result["movements"] == 1
    repeat = run(factory, start, str(preview["preview"]))
    assert repeat["mode"] == "already_applied" and repeat["movements"] == 0
    assert run(factory, start)["movements"] == 0


def test_internal_gate_requires_verified_opening_and_no_projections(tmp_path, monkeypatch) -> None:
    url = f"sqlite+pysqlite:///{(tmp_path / 'internal.db').as_posix()}"
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    with factory.begin() as session:
        product = Product(sku="POD", name="POD", slug="pod", status="live", active=True,
                          product_type="physical", attributes={"article_kind": "pod"})
        session.add(product)
        session.flush()
        session.add(ProductVariant(sku="POD", product_id=product.id))
    monkeypatch.setenv("SEVDESK_API_TOKEN", "test")
    monkeypatch.setenv("XW_INVENTORY_WORKER_ACTIVE", "true")
    monkeypatch.delenv("XW_INVENTORY_PROJECT_SEVDESK", raising=False)
    monkeypatch.delenv("XW_INVENTORY_PROJECT_WIX", raising=False)
    assert not assess_internal_cutover(url)["eligible"]
    opening(factory, apply=True, first_eligible_date=date(2026, 1, 1))
    payload = assess_internal_cutover(url)
    assert payload["eligible"]
    assert payload["opening_report"]["balances"] == {"POD": 0}
    monkeypatch.setenv("XW_INVENTORY_PROJECT_WIX", "true")
    assert not assess_internal_cutover(url)["eligible"]


def test_assess_cutover_is_read_only_and_fails_closed(tmp_path: Path, monkeypatch) -> None:
    for key in ("SEVDESK_API_TOKEN", "MS_GRAPH_TENANT_ID", "MS_GRAPH_CLIENT_ID", "MS_GRAPH_MAILBOX", "WIX_API_KEY", "WIX_SITE_ID"):
        monkeypatch.delenv(key, raising=False)
    database_path = tmp_path / "cutover.db"
    database_url = f"sqlite+pysqlite:///{database_path.as_posix()}"
    engine = create_engine(database_url, future=True)
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine, class_=Session, future=True)() as session:
        before = {table.name: session.query(table).count() for table in Base.metadata.sorted_tables}

    payload = assess_cutover(database_url, shadow_enabled=False, master_enabled=False)

    assert payload["eligible"] is False
    assert payload["master_enabled"] is False
    assert any(check["code"] == "shadow_mode" and check["state"] == "blocked" for check in payload["checks"])
    config_check = next(check for check in payload["checks"] if check["code"] == "provider_credentials")
    assert config_check["state"] == "blocked"
    assert "SEVDESK_API_TOKEN" in config_check["detail"]
    assert any(check["code"] == "inventory_worker_service" and check["state"] == "manual" for check in payload["checks"])
    with sessionmaker(bind=engine, class_=Session, future=True)() as session:
        after = {table.name: session.query(table).count() for table in Base.metadata.sorted_tables}
    assert after == before


def test_cutover_cli_accepts_explicit_worker_activation_marker(monkeypatch) -> None:
    monkeypatch.setenv("XW_INVENTORY_WORKER_ACTIVE", "true")

    from scripts.product_hub.check_inventory_cutover import _runtime_configuration_checks

    worker_check = next(
        check for check in _runtime_configuration_checks() if check["code"] == "inventory_worker_service"
    )

    assert worker_check["state"] == "ready"
    assert "als aktiv konfiguriert" in worker_check["detail"]


def test_assess_cutover_can_skip_runtime_checks_for_database_service(tmp_path: Path) -> None:
    database_path = tmp_path / "database-only.db"
    database_url = f"sqlite+pysqlite:///{database_path.as_posix()}"
    engine = create_engine(database_url, future=True)
    Base.metadata.create_all(engine)

    payload = assess_cutover(database_url, include_runtime_configuration=False)

    assert not any(check["code"] == "provider_credentials" for check in payload["checks"])
    assert not any(check["code"] == "inventory_worker_service" for check in payload["checks"])


def test_assess_runtime_configuration_needs_no_database(monkeypatch) -> None:
    for key in ("SEVDESK_API_TOKEN", "MS_GRAPH_TENANT_ID", "MS_GRAPH_CLIENT_ID", "MS_GRAPH_MAILBOX", "WIX_API_KEY", "WIX_SITE_ID"):
        monkeypatch.setenv(key, "configured")
    monkeypatch.setenv("XW_INVENTORY_WORKER_ACTIVE", "true")

    payload = assess_runtime_configuration()

    assert payload["eligible"] is True
    assert {check["state"] for check in payload["checks"]} == {"ready"}


def test_cutover_cli_resolves_public_database_url_without_argument(monkeypatch) -> None:
    monkeypatch.delenv("XW_INVENTORY_DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("DATABASE_PUBLIC_URL", "postgresql://public.example/inventory")

    assert _resolve_database_url() == "postgresql://public.example/inventory"
    assert _resolve_database_url("postgresql://explicit.example/inventory") == (
        "postgresql://explicit.example/inventory"
    )
