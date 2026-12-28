"""Tests for the Inventory V2 service: alert crossing, shadow reconcile, summary (PR13/PR14)."""
from __future__ import annotations

import uuid
import datetime

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from xw_office.models.base import Base
from xw_office.models.product_hub_sync import OutboxEvent
from xw_office.repositories.product_hub import ProductHubRepository
from xw_office.repositories.product_hub_inventory import InventoryRepository
from xw_office.repositories.product_hub_sync import SyncRepository
from xw_office.repositories.settings_kv import SettingKvRepository
from xw_office.services.product_hub.inventory import (
    InventoryV2Service,
    LegacyInventoryShadowBridge,
)
from xw_office.services.product_hub.inventory_forecast import FinalizedSale


@pytest.fixture
def session_factory() -> sessionmaker[Session]:
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)


@pytest.fixture
def product_repo(session_factory: sessionmaker[Session]) -> ProductHubRepository:
    return ProductHubRepository(session_factory)


@pytest.fixture
def inventory_repo(session_factory: sessionmaker[Session]) -> InventoryRepository:
    return InventoryRepository(session_factory)


@pytest.fixture
def service(session_factory: sessionmaker[Session]) -> InventoryV2Service:
    return InventoryV2Service(session_factory, public_base_url="https://studio.example")


@pytest.fixture
def variant_id(product_repo: ProductHubRepository) -> uuid.UUID:
    _product, variant = product_repo.create_product(sku="XW-6000", name="Alert Produkt")
    return variant.id


def _outbox_events(session_factory: sessionmaker[Session]) -> list[OutboxEvent]:
    with session_factory() as session:
        return list(session.query(OutboxEvent).all())


# -- movement recording + alert crossing --------------------------------------------


def test_record_movement_applies_delta(
    service: InventoryV2Service, inventory_repo: InventoryRepository, variant_id: uuid.UUID
) -> None:
    result = service.record_movement(
        variant_id=variant_id, delta=10, reason="import_baseline",
        source="test", idempotency_key="rm-1",
    )
    assert result.movement.on_hand_after == 10
    assert result.alert_opened is None  # no threshold set yet, nothing to cross


def test_variant_on_hand_many_batches_stock_reads(
    service: InventoryV2Service,
    inventory_repo: InventoryRepository,
    product_repo: ProductHubRepository,
    session_factory: sessionmaker[Session],
    variant_id: uuid.UUID,
) -> None:
    _product, second_variant = product_repo.create_product(
        sku="XW-6001", name="Zweites Alert Produkt"
    )
    service.record_movement(
        variant_id=variant_id,
        delta=7,
        reason="import_baseline",
        source="test",
        idempotency_key="batch-stock-1",
    )
    service.record_movement(
        variant_id=second_variant.id,
        delta=2,
        reason="import_baseline",
        source="test",
        idempotency_key="batch-stock-2",
    )
    location = inventory_repo.get_location_by_code("MAIN")
    assert location is not None

    engine = session_factory.kw["bind"]
    statements: list[str] = []

    def count_query(_conn: object, _cursor: object, statement: str, *_args: object) -> None:
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", count_query)
    try:
        actual = service.variant_on_hand_many([variant_id, second_variant.id, variant_id])
        batched_query_count = len(statements)
        statements.clear()
        individual = {
            variant_id: service.variant_on_hand(variant_id),
            second_variant.id: service.variant_on_hand(second_variant.id),
        }
        individual_query_count = len(statements)
    finally:
        event.remove(engine, "before_cursor_execute", count_query)

    assert actual == {variant_id: 7, second_variant.id: 2}
    assert individual == actual
    assert batched_query_count == 2  # location plus all requested stock rows
    assert individual_query_count == 4  # location and stock for each variant


def test_cutover_readiness_exposes_real_evidence_and_remaining_gates(
    session_factory: sessionmaker[Session], variant_id: uuid.UUID
) -> None:
    service = InventoryV2Service(session_factory, shadow_enabled=True)
    service.record_movement(
        variant_id=variant_id, delta=8, reason="import_baseline",
        source="test", idempotency_key="cutover-readiness-1",
    )

    readiness = service.cutover_readiness()
    checks = {check.code: check for check in readiness.checks}
    assert readiness.master_enabled is False
    assert readiness.shadow_enabled is True
    assert readiness.eligible is False
    assert checks["shadow_mode"].state == "ready"
    assert checks["ledger_evidence"].state == "ready"
    assert checks["sevdesk_drift"].state == "ready"
    assert checks["legacy_mutation_paths"].state == "ready"
    assert checks["channel_projections"].state == "manual"
    assert checks["operational_signoff"].state == "manual"


def test_disabling_master_flag_preserves_ledger_and_materialized_stock(
    session_factory: sessionmaker[Session], variant_id: uuid.UUID
) -> None:
    enabled = InventoryV2Service(session_factory, master_enabled=True)
    enabled.record_movement(
        variant_id=variant_id,
        delta=11,
        reason="import_baseline",
        source="rollback-probe",
        idempotency_key="rollback-flag-probe-1",
    )
    repository = InventoryRepository(session_factory)
    before_count = repository.count_movements()
    before_stock = enabled.variant_on_hand(variant_id)

    rolled_back = InventoryV2Service(session_factory, master_enabled=False)
    assert repository.count_movements() == before_count
    assert rolled_back.variant_on_hand(variant_id) == before_stock


def test_legacy_baseline_requires_shadow_mode_and_never_rebases_a_variant(
    session_factory: sessionmaker[Session],
    product_repo: ProductHubRepository,
) -> None:
    product, variant = product_repo.create_product(sku="XW-BASELINE", name="Baseline Produkt")
    del product
    settings = SettingKvRepository(session_factory)
    settings.set_value_json("inventory.stock_levels", '{"XW-BASELINE": 7, "UNKNOWN": 3}')

    disabled = InventoryV2Service(session_factory, shadow_enabled=False)
    preview = disabled.legacy_baseline_preview()
    assert [item.status for item in preview.items] == ["missing_hub_variant", "ready"]
    with pytest.raises(ValueError, match="Shadow Mode"):
        disabled.apply_legacy_baseline(expected_source_hash=preview.source_hash)

    service = InventoryV2Service(session_factory, shadow_enabled=True)
    preview = service.legacy_baseline_preview()
    applied = service.apply_legacy_baseline(expected_source_hash=preview.source_hash)
    assert applied.applied_skus == ["XW-BASELINE"]
    assert [item.sku for item in applied.blocked_items] == ["UNKNOWN"]
    location = InventoryRepository(session_factory).get_location_by_code("MAIN")
    assert location is not None
    stock = InventoryRepository(session_factory).get_stock(variant.id, location.id)
    assert stock is not None and stock.on_hand == 7
    assert settings.get_value_json("inventory.stock_levels") == '{"XW-BASELINE": 7, "UNKNOWN": 3}'
    refreshed = service.legacy_baseline_preview()
    assert next(item for item in refreshed.items if item.sku == "XW-BASELINE").status == "ledger_already_initialized"


def test_legacy_shadow_bridge_mirrors_only_baselined_active_variants(
    session_factory: sessionmaker[Session], product_repo: ProductHubRepository
) -> None:
    _product, variant = product_repo.create_product(sku="XW-MIRROR", name="Mirror Produkt")
    unseeded_product, _unseeded_variant = product_repo.create_product(
        sku="XW-UNSEEDED", name="Unseeded Produkt"
    )
    del unseeded_product
    service = InventoryV2Service(session_factory)
    service.record_movement(
        variant_id=variant.id, delta=10, reason="import_baseline",
        source="test", idempotency_key="mirror-baseline",
    )
    bridge = LegacyInventoryShadowBridge(session_factory)

    mirrored = bridge.mirror_absolute_stock(
        sku="XW-MIRROR", new_stock=6, source="desktop-test"
    )
    assert mirrored.status == "mirrored"
    location = InventoryRepository(session_factory).get_location_by_code("MAIN")
    assert location is not None
    stock = InventoryRepository(session_factory).get_stock(variant.id, location.id)
    assert stock is not None and stock.on_hand == 6
    assert bridge.mirror_absolute_stock(
        sku="XW-MIRROR", new_stock=6, source="desktop-test"
    ).status == "already_in_sync"
    printed = bridge.mirror_stock_movement(
        sku="XW-MIRROR", delta=3, reason="print_run", source="desktop-test"
    )
    sold = bridge.mirror_stock_movement(
        sku="XW-MIRROR", delta=-2, reason="sale", source="desktop-test"
    )
    assert printed.status == "mirrored"
    assert sold.status == "mirrored"
    stock = InventoryRepository(session_factory).get_stock(variant.id, location.id)
    assert stock is not None and stock.on_hand == 7
    assert bridge.mirror_absolute_stock(
        sku="XW-UNSEEDED", new_stock=2, source="desktop-test"
    ).status == "baseline_required"
    baseline_issues = SyncRepository(session_factory).list_open_sync_conflicts(
        channel="legacy_inventory"
    )
    assert len(baseline_issues) == 1
    assert baseline_issues[0].internal_entity_id == _unseeded_variant.id
    assert baseline_issues[0].external_value["status"] == "baseline_required"

    shortage = bridge.mirror_stock_movement(
        sku="XW-MIRROR", delta=-99, reason="sale", source="desktop-test"
    )
    assert shortage.status == "shortage"
    issues = InventoryV2Service(session_factory).list_legacy_shadow_conflicts()
    assert len(issues) == 2
    mirror_issue = next(issue for issue in issues if issue.variant_id == variant.id)
    assert mirror_issue.status == "shortage"

    # Only an absolute update proves convergence and closes the matching queue item.
    assert bridge.mirror_absolute_stock(
        sku="XW-MIRROR", new_stock=2, source="desktop-test"
    ).status == "mirrored"
    remaining = InventoryV2Service(session_factory).list_legacy_shadow_conflicts()
    assert [issue.variant_id for issue in remaining] == [_unseeded_variant.id]


def test_record_movement_crossing_below_threshold_opens_low_stock_alert(
    service: InventoryV2Service, inventory_repo: InventoryRepository, variant_id: uuid.UUID
) -> None:
    location = inventory_repo.get_or_create_location(code="MAIN", name="Hauptlager")
    inventory_repo.set_stock_thresholds(variant_id, location.id, reorder_point=5)

    service.record_movement(
        variant_id=variant_id, delta=10, reason="import_baseline",
        source="test", idempotency_key="rm-2a",
    )
    result = service.record_movement(
        variant_id=variant_id, delta=-6, reason="sale", source="test", idempotency_key="rm-2b",
    )  # 10 -> 4, crosses reorder_point=5

    assert result.alert_opened is not None
    assert result.alert_opened.type == "low_stock"


def test_threshold_update_reconciles_existing_stock_without_movement(
    service: InventoryV2Service, inventory_repo: InventoryRepository, variant_id: uuid.UUID
) -> None:
    service.record_movement(
        variant_id=variant_id,
        delta=4,
        reason="import_baseline",
        source="test",
        idempotency_key="threshold-refresh-baseline",
    )

    updated = service.update_thresholds(variant_id=variant_id, reorder_point=5)
    assert updated.reorder_point == 5
    alerts = inventory_repo.list_open_alerts()
    assert len(alerts) == 1
    assert alerts[0].type == "low_stock"
    assert service.count_open_alerts() == len(service.list_open_alert_details()) == 1

    service.update_thresholds(variant_id=variant_id, reorder_point=3)
    assert inventory_repo.list_open_alerts() == []
    assert service.count_open_alerts() == 0


def test_replenishment_uses_free_stock_and_requires_explicit_target(
    service: InventoryV2Service, inventory_repo: InventoryRepository, variant_id: uuid.UUID,
    session_factory: sessionmaker[Session],
) -> None:
    from xw_office.models.product_hub_inventory import InventoryStock

    service.record_movement(variant_id=variant_id, delta=3, reason="import_baseline",
                            source="test", idempotency_key="reserved-initial")
    location = inventory_repo.get_location_by_code("MAIN")
    assert location is not None
    with session_factory.begin() as session:
        session.get_one(InventoryStock, (variant_id, location.id)).reserved = 2
    service.update_thresholds(variant_id=variant_id, reorder_point=2, target_stock=0)
    detail = service.list_open_alert_details()[0]
    assert detail.available == 1 and detail.suggested_order_quantity == 0
    service.update_thresholds(variant_id=variant_id, target_stock=6)
    detail = service.list_open_alert_details()[0]
    assert detail.on_hand == 3 and detail.suggested_order_quantity == 5


def test_record_movement_crossing_to_zero_opens_out_of_stock_alert(
    service: InventoryV2Service, inventory_repo: InventoryRepository, variant_id: uuid.UUID
) -> None:
    location = inventory_repo.get_or_create_location(code="MAIN", name="Hauptlager")
    inventory_repo.set_stock_thresholds(variant_id, location.id, reorder_point=5)

    service.record_movement(
        variant_id=variant_id, delta=10, reason="import_baseline",
        source="test", idempotency_key="rm-3a",
    )
    result = service.record_movement(
        variant_id=variant_id, delta=-10, reason="sale", source="test", idempotency_key="rm-3b",
    )

    assert result.alert_opened is not None
    assert result.alert_opened.type == "out_of_stock"


def test_zero_stock_supersedes_existing_low_stock_alert(
    service: InventoryV2Service, inventory_repo: InventoryRepository, variant_id: uuid.UUID,
    session_factory: sessionmaker[Session],
) -> None:
    location = inventory_repo.get_or_create_location(code="MAIN", name="Hauptlager")
    inventory_repo.set_stock_thresholds(variant_id, location.id, reorder_point=5)

    service.record_movement(
        variant_id=variant_id, delta=10, reason="import_baseline",
        source="test", idempotency_key="rm-state-a",
    )
    low = service.record_movement(
        variant_id=variant_id, delta=-6, reason="sale", source="test", idempotency_key="rm-state-b",
    )
    empty = service.record_movement(
        variant_id=variant_id, delta=-4, reason="sale", source="test", idempotency_key="rm-state-c",
    )

    assert low.alert_opened is not None and low.alert_opened.type == "low_stock"
    assert empty.alert_opened is None
    alerts = inventory_repo.list_open_alerts()
    assert len(alerts) == 1
    assert alerts[0].type == "out_of_stock"
    assert alerts[0].id == low.alert_opened.id
    service.record_movement(
        variant_id=variant_id, delta=3, reason="print_run", source="test", idempotency_key="rm-state-d",
    )
    assert inventory_repo.list_open_alerts()[0].id == low.alert_opened.id
    service.update_thresholds(variant_id=variant_id, reorder_mode="off")
    assert inventory_repo.list_open_alerts() == []
    service.record_movement(
        variant_id=variant_id, delta=-3, reason="sale", source="test", idempotency_key="rm-state-e",
    )
    assert inventory_repo.list_open_alerts() == []
    assert len([e for e in _outbox_events(session_factory) if e.event_type == "inventory_alert.opened"]) == 1


def test_record_movement_does_not_reopen_already_open_alert(
    service: InventoryV2Service, inventory_repo: InventoryRepository, variant_id: uuid.UUID
) -> None:
    location = inventory_repo.get_or_create_location(code="MAIN", name="Hauptlager")
    inventory_repo.set_stock_thresholds(variant_id, location.id, reorder_point=5)

    service.record_movement(
        variant_id=variant_id, delta=10, reason="import_baseline",
        source="test", idempotency_key="rm-4a",
    )
    first = service.record_movement(
        variant_id=variant_id, delta=-6, reason="sale", source="test", idempotency_key="rm-4b",
    )
    second = service.record_movement(
        variant_id=variant_id, delta=-1, reason="sale", source="test", idempotency_key="rm-4c",
    )

    assert first.alert_opened is not None
    assert second.alert_opened is None  # still the same open alert, not a new one
    assert len(inventory_repo.list_open_alerts()) == 1


def test_record_movement_resolves_alert_once_back_above_threshold(
    service: InventoryV2Service, inventory_repo: InventoryRepository, variant_id: uuid.UUID
) -> None:
    location = inventory_repo.get_or_create_location(code="MAIN", name="Hauptlager")
    inventory_repo.set_stock_thresholds(variant_id, location.id, reorder_point=5)

    service.record_movement(
        variant_id=variant_id, delta=10, reason="import_baseline",
        source="test", idempotency_key="rm-5a",
    )
    service.record_movement(
        variant_id=variant_id, delta=-6, reason="sale", source="test", idempotency_key="rm-5b",
    )
    assert len(inventory_repo.list_open_alerts()) == 1

    service.record_movement(
        variant_id=variant_id, delta=10, reason="return", source="test", idempotency_key="rm-5c",
    )
    assert inventory_repo.list_open_alerts() == []


def test_alert_opening_writes_xw_flow_task_intent_outbox_event(
    service: InventoryV2Service,
    inventory_repo: InventoryRepository,
    session_factory: sessionmaker[Session],
    variant_id: uuid.UUID,
) -> None:
    location = inventory_repo.get_or_create_location(code="MAIN", name="Hauptlager")
    inventory_repo.set_stock_thresholds(variant_id, location.id, reorder_point=5)

    service.record_movement(
        variant_id=variant_id, delta=10, reason="import_baseline",
        source="test", idempotency_key="rm-6a",
    )
    result = service.record_movement(
        variant_id=variant_id, delta=-6, reason="sale", source="test", idempotency_key="rm-6b",
    )
    assert result.alert_opened is not None

    events = _outbox_events(session_factory)
    matching = [e for e in events if e.event_type == "inventory_alert.opened"]
    assert len(matching) == 1
    payload = matching[0].payload
    assert payload["title"] == "Nachdruck: XW-6000 – Alert Produkt"
    assert payload["planning_mode"] == "PIPELINE"
    assert payload["external_entity_type"] == "inventory_alert"
    assert payload["external_entity_id"] == str(result.alert_opened.id)
    assert payload["external_deep_link"].startswith("https://studio.example/app/products/")


# -- shadow reconcile -----------------------------------------------------------------


def test_reconcile_no_drift_when_equal(
    service: InventoryV2Service, variant_id: uuid.UUID
) -> None:
    service.record_movement(
        variant_id=variant_id, delta=7, reason="import_baseline",
        source="test", idempotency_key="rc-1",
    )
    drift = service.reconcile_variant_stock(variant_id, sevdesk_on_hand=7)
    assert drift is False


def test_reconcile_creates_sync_conflict_on_drift(
    service: InventoryV2Service, session_factory: sessionmaker[Session], variant_id: uuid.UUID
) -> None:
    service.record_movement(
        variant_id=variant_id, delta=7, reason="import_baseline",
        source="test", idempotency_key="rc-2",
    )
    drift = service.reconcile_variant_stock(variant_id, sevdesk_on_hand=3)
    assert drift is True

    sync_repo = SyncRepository(session_factory)
    conflicts = sync_repo.list_open_sync_conflicts(channel="sevdesk")
    assert len(conflicts) == 1
    assert conflicts[0].field_name == "on_hand"
    assert conflicts[0].hub_value == "7"
    assert conflicts[0].external_value == "3"


def test_reconcile_does_not_duplicate_open_conflict(
    service: InventoryV2Service, session_factory: sessionmaker[Session], variant_id: uuid.UUID
) -> None:
    service.record_movement(
        variant_id=variant_id, delta=7, reason="import_baseline",
        source="test", idempotency_key="rc-3",
    )
    service.reconcile_variant_stock(variant_id, sevdesk_on_hand=3)
    service.reconcile_variant_stock(variant_id, sevdesk_on_hand=2)  # still drifting

    sync_repo = SyncRepository(session_factory)
    assert len(sync_repo.list_open_sync_conflicts(channel="sevdesk")) == 1


# -- summary --------------------------------------------------------------------------


def test_compute_summary_counts_alerts_and_products(
    service: InventoryV2Service,
    inventory_repo: InventoryRepository,
    product_repo: ProductHubRepository,
) -> None:
    _product, variant = product_repo.create_product(
        sku="XW-6001", name="Physisches Produkt", status="live", product_type="physical"
    )
    location = inventory_repo.get_or_create_location(code="MAIN", name="Hauptlager")
    inventory_repo.set_stock_thresholds(variant.id, location.id, reorder_point=5)
    service.record_movement(
        variant_id=variant.id, delta=10, reason="import_baseline",
        source="test", idempotency_key="sum-1",
    )
    service.record_movement(
        variant_id=variant.id, delta=-10, reason="sale", source="test", idempotency_key="sum-2",
    )

    summary = service.compute_summary()
    assert summary.physical_products == 1
    assert summary.out_of_stock == 1
    assert summary.open_reprint_alerts == 1


def test_refresh_reorder_point_persists_forecast_and_rechecks_alert(
    service: InventoryV2Service,
    inventory_repo: InventoryRepository,
    product_repo: ProductHubRepository,
) -> None:
    _product, variant = product_repo.create_product(sku="XW-FORECAST", name="Forecast", status="live")
    location = inventory_repo.get_or_create_location(code="MAIN", name="Hauptlager")
    inventory_repo.set_stock_thresholds(variant.id, location.id, reorder_point=50)
    result = service.refresh_reorder_point(
        variant_id=variant.id,
        sales=[
            FinalizedSale("XW-FORECAST", datetime.date(2026, month, 15), 10)
            for month in range(1, 7)
        ],
        as_of=datetime.date(2026, 8, 1),
        sellable_since=datetime.date(2025, 1, 1),
    )
    assert result.active_reorder_point == 10
    stock = inventory_repo.get_stock(variant.id, location.id)
    assert stock is not None and stock.reorder_point == 10
