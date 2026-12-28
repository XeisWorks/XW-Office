from __future__ import annotations

from types import SimpleNamespace
import json

import pytest

from xw_office.services.product_hub import forecast_cli, inventory_sync_cli
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from xw_office.models.base import Base
from xw_office.models.settings_kv import SettingKV
from xw_office.models.product_hub_inventory import InventoryStock
from xw_office.repositories.settings_kv import SettingKvRepository
from xw_office.services.product_hub.inventory_policy import OPENING_KEY


@pytest.mark.parametrize("module", [forecast_cli, inventory_sync_cli])
def test_inventory_cli_fails_fast_without_sevdesk_token(monkeypatch, module) -> None:
    monkeypatch.setattr(
        module,
        "load_config",
        lambda: SimpleNamespace(database_url="postgresql://example", sevdesk=SimpleNamespace(api_token="")),
    )

    with pytest.raises(SystemExit) as exc_info:
        module.main([])

    assert exc_info.value.code == 2


def test_read_only_worker_summary_does_not_store_or_expose_sku_data(monkeypatch, capsys) -> None:
    from xw_office.models.product_hub import Product, ProductVariant
    from xw_office.services.product_hub import inventory_worker_cli

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    with factory.begin() as session:
        product = Product(sku="PRIVATE", name="Test", slug="test", status="live", active=True,
                          product_type="physical", attributes={"article_kind": "pod"})
        session.add(product)
        session.flush()
        session.add(ProductVariant(sku=product.sku, product_id=product.id))
    config = SimpleNamespace(database_url="sqlite:///:memory:", sevdesk=SimpleNamespace(api_token="test"))
    provider = SimpleNamespace(list_invoices_for_year=lambda year: [], list_credit_notes_for_year=lambda year: [])
    monkeypatch.setattr(forecast_cli, "load_config", lambda: config)
    monkeypatch.setattr(forecast_cli, "create_session_factory", lambda _: factory)
    monkeypatch.setattr(forecast_cli, "build_sevdesk_connection", lambda _: object())
    monkeypatch.setattr(forecast_cli, "sevdesk_history_provider_from_connection", lambda _: provider)
    assert inventory_worker_cli.main(["--dry-run"]) == 0
    output = capsys.readouterr().out
    assert "PRIVATE" not in output
    assert json.loads(output)["suggestion_status"] == {"low_data": 1}
    with factory() as session:
        assert session.query(SettingKV).count() == 0
        assert session.query(InventoryStock).count() == 0


@pytest.mark.parametrize(("opened", "message"), [(False, "Erstbelegung"), (True, "Verkaufsstichtag")])
def test_internal_import_requires_opening_before_provider_call(monkeypatch, capsys, opened, message) -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    if opened:
        SettingKvRepository(sessionmaker(engine)).set_value_json(OPENING_KEY, '{"rows":[]}')
    config = SimpleNamespace(
        database_url="sqlite:///:memory:", sevdesk=SimpleNamespace(api_token="test"),
        product_hub=SimpleNamespace(inventory_master_enabled=True),
    )
    monkeypatch.setattr(inventory_sync_cli, "load_config", lambda: config)
    monkeypatch.setattr(inventory_sync_cli, "create_session_factory", lambda _: sessionmaker(engine))
    monkeypatch.setattr(inventory_sync_cli, "build_sevdesk_connection", lambda _: pytest.fail("Provider called"))
    with pytest.raises(SystemExit) as exc:
        inventory_sync_cli.main([])
    assert exc.value.code == 2
    assert message in capsys.readouterr().err
