"""Tests for canonical Product-Hub stock projections."""
from __future__ import annotations

import uuid
from contextlib import contextmanager
from collections.abc import Iterator

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from xw_office.models.base import Base
from xw_office.models.product_hub_inventory import InventoryStock
from xw_office.repositories.product_hub import ProductHubRepository
from xw_office.repositories.product_hub_inventory import InventoryRepository
from xw_office.repositories.settings_kv import SettingKvRepository
from xw_office.repositories.product_hub_sync import SyncRepository
from xw_office.services.product_hub.inventory import InventoryV2Service
from xw_office.services.product_hub.inventory_projection import InventoryProjectionService


class _FakeSevdesk:
    def __init__(self, stocks: dict[str, int]) -> None:
        self.stocks = dict(stocks)
        self.reads: list[str] = []
        self.writes: list[tuple[str, int]] = []

    def get_part_stock(self, part_id: str, *, strict: bool = False) -> int:
        self.reads.append(part_id)
        return self.stocks[part_id]

    def set_part_stock(self, part_id: str, new_stock: int) -> None:
        self.writes.append((part_id, new_stock))
        self.stocks[part_id] = int(new_stock)


class _FakeWix:
    def __init__(self, items: dict[str, list[dict[str, object]]]) -> None:
        self.items = items
        self.writes: list[tuple[str, str, int]] = []

    def query_inventory(self, product_id: str) -> list[dict[str, object]]:
        return [dict(item) for item in self.items.get(product_id, [])]

    def update_inventory_item(
        self, inventory_item_id: str, *, revision: str, quantity: int, reason: str = "MANUAL"
    ) -> dict[str, object]:
        self.writes.append((inventory_item_id, revision, quantity))
        for items in self.items.values():
            for item in items:
                if str(item.get("id")) == inventory_item_id:
                    item["quantity"] = quantity
                    item["revision"] = str(int(revision) + 1)
                    return dict(item)
        raise KeyError(inventory_item_id)


def _factory() -> sessionmaker[Session]:
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)


def _seed(factory: sessionmaker[Session]) -> tuple[uuid.UUID, uuid.UUID]:
    repo = ProductHubRepository(factory)
    product, variant = repo.create_product(
        sku="XW-PROJ", name="Projection", status="live", product_type="physical"
    )
    repo.create_channel_mapping(
        channel="sevdesk", entity_type="product", internal_entity_id=product.id, external_id="part-1"
    )
    repo.create_channel_mapping(
        channel="wix", entity_type="product", internal_entity_id=product.id, external_id="wix-product-1"
    )
    InventoryV2Service(factory).record_movement(
        variant_id=variant.id,
        delta=12,
        reason="import_baseline",
        source="test",
        idempotency_key="projection-seed",
    )
    return product.id, variant.id


def test_dry_run_is_read_only_and_write_run_is_idempotent() -> None:
    factory = _factory()
    _product_id, _variant_id = _seed(factory)
    sevdesk = _FakeSevdesk({"part-1": 4})
    wix = _FakeWix(
        {"wix-product-1": [{"id": "wix-inv-1", "productId": "wix-product-1", "quantity": 2,
                              "trackQuantity": True, "revision": "3"}]}
    )
    service = InventoryProjectionService(
        factory, sevdesk=sevdesk, wix=wix, write_enabled=lambda: True
    )

    preview = service.run(dry_run=True)
    assert preview.would_project == 2
    assert sevdesk.writes == []
    assert wix.writes == []

    projected = service.run(dry_run=False)
    assert projected.projected == 2
    assert sevdesk.writes == [("part-1", 12)]
    assert wix.writes == [("wix-inv-1", "3", 12)]

    repeat = service.run(dry_run=False)
    assert repeat.equal == 2
    assert len(sevdesk.writes) == 1
    assert len(wix.writes) == 1


def test_external_change_after_projection_becomes_conflict() -> None:
    factory = _factory()
    _seed(factory)
    sevdesk = _FakeSevdesk({"part-1": 4})
    service = InventoryProjectionService(factory, sevdesk=sevdesk, write_enabled=lambda: True)

    assert service.run(dry_run=False).projected == 1
    sevdesk.stocks["part-1"] = 99

    result = service.run(dry_run=False)
    assert result.conflicts == 1
    assert sevdesk.writes == [("part-1", 12)]


def test_sevdesk_projection_holds_shared_part_stock_lock(monkeypatch: pytest.MonkeyPatch) -> None:
    factory = _factory()
    _seed(factory)
    lock_state = {"active": False}

    @contextmanager
    def tracked_lock(_repository: SettingKvRepository, key: str) -> Iterator[None]:
        assert key == "sevdesk-part-stock:part-1"
        assert not lock_state["active"]
        lock_state["active"] = True
        try:
            yield
        finally:
            lock_state["active"] = False

    class LockedSevdesk(_FakeSevdesk):
        def get_part_stock(self, part_id: str, *, strict: bool = False) -> int:
            assert lock_state["active"]
            return super().get_part_stock(part_id, strict=strict)

        def set_part_stock(self, part_id: str, new_stock: int) -> None:
            assert lock_state["active"]
            super().set_part_stock(part_id, new_stock)

    monkeypatch.setattr(SettingKvRepository, "advisory_lock", tracked_lock)
    sevdesk = LockedSevdesk({"part-1": 4})

    result = InventoryProjectionService(
        factory, sevdesk=sevdesk, write_enabled=lambda: True
    ).run(dry_run=False)

    assert result.projected == 1
    assert not lock_state["active"]
    assert sevdesk.writes == [("part-1", 12)]


def test_write_gate_prevents_provider_calls() -> None:
    factory = _factory()
    _seed(factory)
    sevdesk = _FakeSevdesk({"part-1": 4})
    result = InventoryProjectionService(
        factory, sevdesk=sevdesk, write_enabled=lambda: False
    ).run(dry_run=False)

    assert result.items[0].state == "disabled"
    assert sevdesk.writes == []


def test_equal_dry_run_does_not_archive_or_resolve_conflicts() -> None:
    factory = _factory()
    _product_id, variant_id = _seed(factory)
    sync = SyncRepository(factory)
    conflict = sync.create_sync_conflict(
        channel="sevdesk", entity_type="inventory_stock", internal_entity_id=variant_id,
        field_name="on_hand", hub_value=12, external_value=4,
    )
    sevdesk = _FakeSevdesk({"part-1": 12})

    result = InventoryProjectionService(factory, sevdesk=sevdesk).run(dry_run=True)

    assert result.equal == 1
    assert sync.get_latest_external_payload(
        channel="sevdesk", entity_type="inventory_stock", external_id="part-1"
    ) is None
    current_conflict = sync.get_sync_conflict(conflict.id)
    assert current_conflict is not None
    assert current_conflict.resolved_at is None


def test_conflicting_dry_run_does_not_persist_a_conflict() -> None:
    factory = _factory()
    _seed(factory)
    sevdesk = _FakeSevdesk({"part-1": 4})
    service = InventoryProjectionService(factory, sevdesk=sevdesk, write_enabled=lambda: True)

    assert service.run(dry_run=False).projected == 1
    sevdesk.stocks["part-1"] = 99

    preview = InventoryProjectionService(factory, sevdesk=sevdesk).run(dry_run=True)

    assert preview.conflicts == 1
    assert SyncRepository(factory).list_open_sync_conflicts(channel="sevdesk") == []


def test_threshold_only_zero_stock_is_not_projected_without_ledger_evidence() -> None:
    factory = _factory()
    products = ProductHubRepository(factory)
    product, variant = products.create_product(
        sku="XW-THRESHOLD", name="Threshold only", status="live", product_type="physical"
    )
    products.create_channel_mapping(
        channel="sevdesk", entity_type="product", internal_entity_id=product.id, external_id="part-zero"
    )
    products.create_channel_mapping(
        channel="wix", entity_type="product", internal_entity_id=product.id, external_id="wix-threshold"
    )
    inventory = InventoryRepository(factory)
    location = inventory.get_or_create_location(code="MAIN", name="Hauptlager")
    inventory.set_stock_thresholds(variant.id, location.id, target_stock=12)
    sevdesk = _FakeSevdesk({"part-zero": 7})
    wix = _FakeWix(
        {
            "wix-threshold": [
                {
                    "id": "wix-inv-zero",
                    "productId": "wix-threshold",
                    "quantity": 7,
                    "trackQuantity": True,
                    "revision": "1",
                }
            ]
        }
    )

    result = InventoryProjectionService(
        factory, sevdesk=sevdesk, wix=wix, write_enabled=lambda: True
    ).run(dry_run=False)

    assert result.skipped == 2
    assert all("Ledger-Bewegung" in item.detail for item in result.items)
    assert sevdesk.reads == []
    assert sevdesk.writes == []
    assert wix.writes == []


def test_materialized_stock_mismatch_with_ledger_blocks_projection() -> None:
    factory = _factory()
    _product_id, variant_id = _seed(factory)
    inventory = InventoryRepository(factory)
    location = inventory.get_location_by_code("MAIN")
    assert location is not None
    with factory() as session:
        stock = session.get(InventoryStock, (variant_id, location.id))
        assert stock is not None
        stock.on_hand = 9
        session.commit()
    sevdesk = _FakeSevdesk({"part-1": 4})

    result = InventoryProjectionService(
        factory, sevdesk=sevdesk, write_enabled=lambda: True
    ).run(dry_run=False)

    assert result.errors == 1
    assert "Ledger-Summe" in result.items[0].detail
    assert sevdesk.reads == []
    assert sevdesk.writes == []


def test_wix_inventory_mixed_parent_variant_is_never_written():
    factory = _factory()
    product_id, variant_id = _seed(factory)
    repo = ProductHubRepository(factory)
    repo.create_channel_mapping(channel="wix", entity_type="variant", internal_entity_id=variant_id,
                                external_id="shared", external_parent_id="other-parent")
    wix = _FakeWix({
        "wix-product-1": [{"id": "inv-a", "productId": "wix-product-1", "variantId": "shared", "quantity": 2,
                           "trackQuantity": True, "revision": "1"}],
        "other-parent": [{"id": "inv-b", "productId": "other-parent", "variantId": "shared", "quantity": 2,
                          "trackQuantity": True, "revision": "1"}],
    })
    report = InventoryProjectionService(factory, wix=wix, write_enabled=lambda: True).run(dry_run=False)
    assert wix.writes == []
    assert any(item.channel == "wix" and "zuordnung" in item.detail.casefold() for item in report.items)


def test_wix_explicit_variant_does_not_fallback_to_other_variant_or_parent():
    factory = _factory()
    product_id, variant_id = _seed(factory)
    repo = ProductHubRepository(factory)
    repo.create_channel_mapping(channel="wix", entity_type="variant", internal_entity_id=variant_id,
                                external_id="shared", external_parent_id="wix-product-1")
    for parent, variant in [("wix-product-1", "different"), ("other-parent", "shared")]:
        wix = _FakeWix({"wix-product-1": [
            {"id": "inv", "productId": parent, "variantId": variant, "quantity": 2,
             "trackQuantity": True, "revision": "1"}
        ]})
        InventoryProjectionService(factory, wix=wix, write_enabled=lambda: True).run(dry_run=False)
        assert wix.writes == []


def test_wix_explicit_variant_projects_confirmed_pair():
    factory = _factory()
    _, variant_id = _seed(factory)
    repo = ProductHubRepository(factory)
    repo.create_channel_mapping(channel="wix", entity_type="variant", internal_entity_id=variant_id,
                                external_id="shared", external_parent_id="wix-product-1")
    wix = _FakeWix({"wix-product-1": [
        {"id": "inv", "productId": "wix-product-1", "variantId": "shared", "quantity": 2,
         "trackQuantity": True, "revision": "1"}
    ]})
    report = InventoryProjectionService(factory, wix=wix, write_enabled=lambda: True).run(dry_run=False)
    assert report.projected == 1
    assert wix.writes == [("inv", "1", 12)]

def test_selected_subset_does_not_enable_single_variant_inventory_fallback():
    factory = _factory()
    product_id, variant_id = _seed(factory)
    ProductHubRepository(factory).create_variant(product_id=product_id, sku="XW-OTHER", name="Other", option_values={"Edition": "Other"})
    wix = _FakeWix({"wix-product-1": [
        {"id": "inv", "productId": "wix-product-1", "variantId": "other", "quantity": 2,
         "trackQuantity": True, "revision": "1"}
    ]})
    report = InventoryProjectionService(factory, wix=wix, write_enabled=lambda: True).run(
        dry_run=False, variant_ids=[variant_id])
    assert report.skipped == 1
    assert wix.writes == []


@pytest.mark.parametrize("variant_mapping", [False, True])
def test_confirmed_removed_wix_target_cannot_receive_stock_write(variant_mapping):
    factory = _factory()
    product_id, variant_id = _seed(factory)
    repo = ProductHubRepository(factory)
    mapping = repo.get_channel_mapping(channel="wix",entity_type="product",external_id="wix-product-1")
    if variant_mapping:
        repo.create_channel_mapping(channel="wix",entity_type="variant",internal_entity_id=variant_id,
                                    external_id="v1",external_parent_id="wix-product-1")
    repo.record_wix_catalog_missing(mapping.id,external_id=mapping.external_id,external_parent_id=mapping.external_parent_id, parent_absent=True)
    class NoReadWix(_FakeWix):
        def query_inventory(self, product_id):
            pytest.fail("historical Wix target must not be queried for inventory projection")
    wix = NoReadWix({})
    result = InventoryProjectionService(factory,wix=wix,write_enabled=lambda:True).run(dry_run=False)
    assert not wix.writes and any("Katalogentfall" in item.detail for item in result.items)
    assert repo.resolve_sku("XW-PROJ").variant.id == variant_id
    repo.record_channel_push(mapping.id,external_revision="old-inventory-revision",payload_hash="a"*64)
    assert repo.get_channel_mapping(channel="wix",entity_type="product",external_id="wix-product-1").sync_status == "catalog_missing"
