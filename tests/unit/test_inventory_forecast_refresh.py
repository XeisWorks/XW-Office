from __future__ import annotations

import datetime
import uuid
import pytest

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from xw_office.models.base import Base
from xw_office.models.product_hub import Product, ProductSkuAlias, ProductVariant
from xw_office.services.product_hub.inventory_forecast_refresh import InventoryForecastRefreshService
from xw_office.services.product_hub.print_rules import list_rules, save_rules
from xw_office.services.product_hub.inventory import InventoryV2Service
from xw_office.services.product_hub.inventory_opening import opening


class _Provider:
    def list_invoices_for_year(self, year: int):
        return [{"id": "invoice-1", "status": 200, "invoiceDate": "2026-01-15"}] if year == 2026 else []

    def list_invoice_positions(self, invoice_id: str):
        return [{"id": "p1", "quantity": 10, "part": {"number": "FORECAST-1"}}]

    def list_credit_notes_for_year(self, year: int):
        return []

    def list_credit_note_positions(self, credit_note_id: str):
        return []


def test_alias_and_partial_credit_are_counted_once_per_variant() -> None:
    class History(_Provider):
        def list_invoices_for_year(self, year: int):
            if year != 2025:
                return []
            return [
                {"id": "a", "status": 200, "invoiceDate": "2025-01-03"},
                {"id": "b", "status": 100, "invoiceDate": "2025-01-04"},
            ]

        def list_invoice_positions(self, invoice_id: str):
            return [
                {"id": "1", "sku": "OLD", "quantity": 8},
                {"id": "1", "sku": "OLD", "quantity": 5},
                {"id": "2", "sku": "SOPRANO", "quantity": 2},
                {"id": "3", "sku": "ALTO", "quantity": 1},
            ]

        def list_credit_notes_for_year(self, year: int):
            if year != 2025:
                return []
            return [{"id": "a", "status": 200, "creditNoteDate": "2025-02-01", "invoiceId": "a"}]

        def list_credit_note_positions(self, credit_note_id: str):
            line = {"id": "1", "sku": "OLD", "quantity": 2, "invoicePosId": "1"}
            return [line, line, {"id": "2", "sku": "ALTO", "quantity": 0}]

    factory = sessionmaker(create_engine("sqlite:///:memory:"), expire_on_commit=False)
    Base.metadata.create_all(factory.kw["bind"])
    with factory.begin() as session:
        product = Product(sku="WORK", slug="work", name="Work", status="live", active=True,
                          product_type="physical", attributes={"article_kind": "pod"})
        session.add(product)
        session.flush()
        soprano = ProductVariant(sku="SOPRANO", product_id=product.id)
        session.add_all([soprano, ProductVariant(sku="ALTO", product_id=product.id)])
        session.flush()
        session.add(ProductSkuAlias(alias_sku="OLD", variant_id=soprano.id, product_id=product.id))
    service = InventoryForecastRefreshService(factory, History())
    result = service.refresh(as_of=datetime.date(2026, 1, 1), years=1)
    assert {row.sku: row.net_sold_units for row in result.results} == {"ALTO": 1, "SOPRANO": 5}
    assert {row.sku: row.suggestion["units"] for row in list_rules(factory)} == {"ALTO": 1, "SOPRANO": 5}


def test_incomplete_bulk_keeps_last_snapshot_and_blocks_adoption() -> None:
    class Bulk(_Provider):
        quantity = 2
        missing = False
        recovered = False

        def list_invoice_positions(self, invoice_id: str):
            return [{"id": "p", "sku": "POD", "quantity": 4}] if self.recovered else []

        def list_invoices_for_year(self, year: int):
            if year != 2025:
                return []
            return [
                {"id": "a", "status": 200, "invoiceDate": "2025-01-01"},
                {"id": "reminder", "status": 1000, "invoiceDate": "2025-01-03", "invoiceType": "MA"},
            ]

        def list_invoice_positions_bulk(self, invoice_ids: list[str]):
            if self.missing or not invoice_ids:
                return []
            return [{"id": "p", "invoice": {"id": "a"}, "sku": "POD", "quantity": self.quantity}]

    factory = sessionmaker(create_engine("sqlite:///:memory:"), expire_on_commit=False)
    Base.metadata.create_all(factory.kw["bind"])
    with factory.begin() as session:
        product = Product(sku="POD", slug="pod", name="POD", status="live", active=True,
                          product_type="physical", attributes={"article_kind": "pod"})
        session.add(product)
        session.flush()
        session.add(ProductVariant(sku="POD", product_id=product.id))
    provider = Bulk()
    service = InventoryForecastRefreshService(factory, provider)
    today = datetime.date(2026, 1, 1)
    service.refresh(as_of=today, years=1)
    original = list_rules(factory)[0]
    assert original.suggestion["units"] == 2
    provider.missing = True
    with pytest.raises(ValueError, match="unvollständig"):
        service.refresh(as_of=today, years=1)
    stale = list_rules(factory)[0]
    assert stale.stale and stale.suggestion == original.suggestion
    with pytest.raises(ValueError, match="gesperrt"):
        save_rules(factory, [stale])
    provider.recovered = True
    service.refresh(as_of=today, years=1)
    assert list_rules(factory)[0].suggestion["units"] == 4
    provider.missing = False
    provider.quantity = 5
    service.refresh(as_of=today, years=1)
    corrected = list_rules(factory)[0]
    assert not corrected.stale and corrected.suggestion["units"] == 5
    with pytest.raises(ValueError, match="Neuere Prognose"):
        service._publish("older", today, service.refresh(as_of=today, dry_run=True))
    assert list_rules(factory)[0] == corrected


@pytest.mark.parametrize("mode", ["fixed", "off", "auto"])
def test_pod_forecast_protects_manual_alarm_and_requires_known_stock(mode: str) -> None:
    factory = sessionmaker(create_engine("sqlite:///:memory:"), expire_on_commit=False)
    Base.metadata.create_all(factory.kw["bind"])
    with factory.begin() as session:
        product = Product(sku="FORECAST-1", slug="pod", name="POD", status="live", active=True,
                          product_type="physical", attributes={"article_kind": "pod"})
        session.add(product)
        session.flush()
        variant = ProductVariant(sku=product.sku, product_id=product.id)
        session.add(variant)
    hub = InventoryV2Service(factory)
    service = InventoryForecastRefreshService(factory, _Provider())
    service.refresh(as_of=datetime.date(2026, 8, 1))
    assert hub.count_open_alerts() == 0
    assert list_rules(factory)[0].automatic == 0
    opening(factory, apply=True, first_eligible_date=datetime.date(2026, 8, 1))
    hub.update_thresholds(variant_id=variant.id, reorder_point=0, reorder_mode=mode)
    result = hub.refresh_reorder_point(
        variant_id=variant.id, sales=[], as_of=datetime.date(2026, 8, 1), sellable_since=None,
    )
    row = list_rules(factory)[0]
    assert row.mode == mode and row.alarm == 0
    assert result.automatic_reorder_point == 0
    assert hub.count_open_alerts() == int(mode != "off")


def test_refresh_service_persists_auto_reorder_point() -> None:
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, class_=Session, expire_on_commit=False)
    with factory() as session:
        product = Product(id=uuid.uuid4(), sku="FORECAST-1", name="Forecast", slug="forecast-1", status="live", product_type="physical", active=True, release_date=datetime.date(2025, 1, 1), attributes={"article_kind": "external_print"})
        session.add(product)
        session.flush()
        session.add(ProductVariant(id=uuid.uuid4(), product_id=product.id, sku="FORECAST-1", name="Forecast", active=True, stock_enabled=True, attributes={}, option_values={}))
        session.commit()
    result = InventoryForecastRefreshService(factory, _Provider()).refresh(as_of=datetime.date(2026, 8, 1))
    assert result.refreshed == 1
    assert result.results[0].automatic_reorder_point == 2
