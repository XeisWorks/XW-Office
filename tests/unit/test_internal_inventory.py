from datetime import date, timedelta
import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from xw_office.models.base import Base
from xw_office.models.product_hub import PrintRule, Product, ProductSkuAlias, ProductVariant
from xw_office.models.product_hub_inventory import InventoryMovement
from xw_office.services.product_hub.inventory_forecast import FinalizedSale
from xw_office.services.product_hub.inventory_opening import opening, opening_report
from xw_office.services.product_hub.inventory_count import InventoryCountService
from xw_office.services.product_hub.opening_reconciliation import reconcile_legacy
from xw_office.repositories.product_hub_inventory import InventoryRepository
from xw_office.services.product_hub.inventory_policy import StockAvailability, build_print_plan
from xw_office.services.product_hub.invoice_inventory import InvoiceInventoryBookingService, InvoiceInventoryLine
from xw_office.services.product_hub.print_recommendation import ActiveRule, recommend
from xw_office.services.product_hub.print_rules import RECOMMENDATIONS, classify_variants, list_rules, save_rules
from xw_office.services.product_hub.inventory_forecast_refresh import InventoryForecastRefreshService
from xw_office.services.product_hub.inventory import LegacyInventoryShadowBridge
from xw_office.services.inventory import InventoryService
from xw_office.core.config import AppConfig
from xw_office.ui.modules.rechnungen.start_production import after_production, allocate_pack, defer_unavailable
from xw_office.services.inventory import StartDecision, StartPreflight
from dataclasses import replace
from unittest.mock import Mock
from uuid import uuid4
from xw_office.services.product_hub.stock_correction import Correction, correct, recent_movements, undo
from xw_office.repositories.product_hub_inventory import NegativeStockError
from xw_office.repositories.settings_kv import SettingKvRepository
from xw_office.services.product_hub.inventory import InventoryV2Service
from xw_office.services.products.catalog import Product as CatalogProduct, ProductCatalogService
from xw_office.services.products.print_decision import PieceBlock, PrintDecisionEngine
from xw_office.ui.modules.rechnungen.product_print_controller import InvoiceProductPrintController


def test_conflicting_article_kinds_block_opening_and_production() -> None:
    from xw_office.services.product_hub.inventory_policy import local_print_tracking

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    with factory.begin() as session:
        product = Product(sku="MIX", name="Test", slug="test", status="live", active=True,
                          product_type="physical", attributes={"article_kind": "external_print"})
        session.add(product)
        session.flush()
        session.add(ProductVariant(product_id=product.id, sku="MIX", attributes={"article_kind": "pod"}))
    assert opening(factory)[0].status == "review"
    resolved = InventoryV2Service(factory).resolve_variant_by_sku("MIX")
    with pytest.raises(ValueError, match="Artikelart"):
        local_print_tracking("MIX", resolved)


def test_order_note_reserves_no_stock_and_tracks_receipt_and_reversal() -> None:
    from xw_office.services.product_hub.replenishment import Delivery, note_delivery

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    with factory.begin() as session:
        product = Product(sku="EXT", name="Test", slug="test", status="live", active=True,
                          product_type="physical", attributes={"article_kind": "external_print"})
        session.add(product)
        session.flush()
        variant = ProductVariant(sku="EXT", product_id=product.id)
        session.add(variant)
    hub = InventoryV2Service(factory)
    hub.update_thresholds(variant_id=variant.id, reorder_point=2, target_stock=6, reorder_mode="fixed")
    alert = hub.list_open_alert_details()[0]
    note = Delivery(4, "2027-01-15")
    note_delivery(factory, alert.alert.id, note, expected_free=0)
    with pytest.raises(ValueError, match="bereits vorgemerkt"):
        note_delivery(factory, alert.alert.id, note, expected_free=0)
    assert hub.variant_on_hand(variant.id) == 0
    current = hub.list_open_alert_details()[0]
    assert (current.incoming, current.expected, current.suggested_order_quantity) == (4, note.expected, 2)
    receipt = Correction("receipt", 2, "delivery", uuid4())
    row = list_rules(factory)[0]
    assert correct(factory, row, receipt) == 2
    assert correct(factory, row, receipt) == 2
    current = hub.list_open_alert_details()[0]
    assert (current.incoming, current.suggested_order_quantity) == (2, 2)
    row = list_rules(factory)[0]
    movement = recent_movements(factory, row)[0]
    assert undo(factory, row, movement.id) == 0
    assert hub.list_open_alert_details()[0].incoming == 4


def test_replenishment_rechecks_alert_before_dispatch(monkeypatch) -> None:
    from xw_office.ui.modules.rechnungen import start_production as production

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    with factory.begin() as session:
        product = Product(sku="POD", name="Test", slug="test", status="live", active=True,
                          product_type="physical", attributes={"article_kind": "pod"})
        session.add(product)
        session.flush()
        variant = ProductVariant(sku="POD", product_id=product.id)
        session.add(variant)
    hub = InventoryV2Service(factory)
    hub.update_thresholds(variant_id=variant.id, reorder_point=2, target_stock=6)
    inventory = Mock(master_enabled=True)
    services = {InventoryService: inventory, InventoryV2Service: hub, SettingKvRepository: SettingKvRepository(factory)}
    container = Mock()
    container.resolve.side_effect = services.__getitem__
    dispatch = Mock()
    monkeypatch.setattr(production, "_dispatch", dispatch)
    selected = hub.list_open_alert_details()
    hub.update_thresholds(variant_id=variant.id, target_stock=5)
    with pytest.raises(ValueError, match="Menge geändert"):
        production.replenish_alerts(container, selected, "run")
    dispatch.assert_not_called()
    production.replenish_alerts(container, hub.list_open_alert_details(), "run")
    assert dispatch.call_args.args[2][0].final_print_qty == 5


def test_quick_corrections_share_return_identity_and_reject_stale_stock() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    with factory.begin() as session:
        product = Product(sku="TEST", name="Test", slug="test", status="live", active=True,
                          product_type="physical", attributes={"article_kind": "pod"})
        session.add(product)
        session.flush()
        session.add(ProductVariant(sku="TEST", product_id=product.id))
    row = list_rules(factory)[0]
    receipt = Correction("receipt", 3, "delivery", uuid4())
    assert correct(sessionmaker(engine), row, receipt) == 3
    assert correct(factory, row, receipt) == 3
    with pytest.raises(ValueError, match="geändert"):
        correct(factory, row, Correction("damage", 1, "", uuid4()))
    row = list_rules(factory)[0]
    with pytest.raises(NegativeStockError):
        correct(factory, row, Correction("sample", 4, "", uuid4()))
    assert correct(factory, row, Correction("damage", 1, "", uuid4())) == 2
    booking = InvoiceInventoryBookingService(factory)
    booking.apply_line(InvoiceInventoryLine("sale", "1", row.variant_id, 2))
    assert correct(factory, list_rules(factory)[0], Correction("return", 1, "sale/1/credit/2", uuid4())) == 1
    replay = booking.apply_credit_line(InvoiceInventoryLine(
        "credit", "2", row.variant_id, 1, movement_kind="return",
        original_document_id="sale", original_position_key="1",
    ))
    assert replay.delta == 0
    assert list_rules(factory)[0].balance == 1
    current = list_rules(factory)[0]
    movements = recent_movements(factory, current)
    damage = next(item for item in movements if item.reason == "damage")
    assert undo(sessionmaker(engine), current, damage.id) == 2
    assert undo(factory, current, damage.id) == 2
    assert len(recent_movements(factory, current)) == len(movements) + 1
    with pytest.raises(ValueError, match="freie Korrekturen"):
        undo(factory, current, next(item.id for item in movements if item.reason == "return"))


def test_pack_partial_bookings_keep_confirmed_surplus() -> None:
    plan = StartPreflight(2, [StartDecision("POD", 3, 1, 2, 3, True, "pod")], False)
    rows = allocate_pack([{"sku": "POD", "ordered": 2}], plan, {"POD": 3})
    assert rows[0]["from_stock"] == 1
    assert rows[0]["from_printer"] == 1
    assert rows[0]["store"] == 2
    assert rows[0]["open_qty"] == 1
    assert allocate_pack([], plan, {"POD": 2})[0]["store"] == 2


def test_partial_production_releases_only_covered_invoices() -> None:
    plan = StartPreflight(
        3, [StartDecision("POD", 3, 0, 3, 3, True, "pod")], False,
        invoice_requirements={"first": {"POD": 1}, "second": {"POD": 2}, "digital": {}},
    )
    partial = after_production(plan, {"POD": 2})
    assert partial.deferred_stock_ids == ("second",)
    assert list(partial.invoice_requirements) == ["first", "digital"]
    assert partial.decisions == plan.decisions
    assert after_production(plan, {"POD": 3}) == plan


def test_failed_second_print_preserves_first_booking_and_blocks_only_affected_invoices(monkeypatch) -> None:
    from xw_office.ui.modules.rechnungen import start_production as production

    plan = StartPreflight(
        3, [StartDecision(sku, 1, 0, 1, 3, True, "pod") for sku in ("A", "B", "C")], False,
        invoice_requirements={"ready": {"A": 1}, "failed": {"B": 1}, "uncertain": {"C": 1}},
    )
    dispatch = Mock(side_effect=[
        {"quantity": 3}, RuntimeError("printer"), {"quantity": 3, "stock_warning": "DB"},
    ])
    monkeypatch.setattr(production, "_produce_one", dispatch)
    inventory = Mock()
    inventory.build_start_preflight.return_value = plan
    result = production.produce_shortages(Mock(), inventory, plan, "run", True, lambda: False)
    assert result.printed == {"A": 3}
    assert result.issues == {"B": "Druck unklar · Ablage prüfen", "C": "Druck bestätigt 3 · Buchung offen"}
    pack_plan = replace(plan, review_skus=result.issues)
    released = after_production(pack_plan, result.printed)
    assert released.invoice_requirements == {"ready": {"A": 1}}
    rows = allocate_pack([{"sku": "A", "ordered": 1, "invoices": {"ready": 1}}], pack_plan, result.printed)
    assert [row["sku"] for row in rows] == ["B", "C", "A"]
    assert [row["store"] for row in rows] == [0, 0, 2]
    assert "Buchung offen" in production.pack_text(rows[1])[0]
    assert "Warteschlange bestätigt" in production.pack_text(rows[2])[1]


def test_replay_expands_winning_edge_and_keeps_manual_comparison() -> None:
    start = date(2025, 1, 1)
    sales = [FinalizedSale("POD", start + timedelta(days=day), 1) for day in range(20)]
    result = recommend(sales, start=start, end=date(2026, 1, 1), rule=ActiveRule(35))
    assert result["minimum"] == 20
    assert result["average_stock"] == round(190 / 365, 2)
    comparison = result["comparison"]
    assert isinstance(comparison, list)
    assert comparison[-1]["minimum"] == 35
    assert comparison[-1]["remaining"] == 15


def test_replay_reference() -> None:
    start = date(2025, 1, 1)
    sales = [FinalizedSale("POD", start + timedelta(days=day), 1) for day in range(0, 201, 40)]
    result = recommend(sales, start=start, end=date(2026, 1, 1))
    assert result["minimum"] == 3
    assert result["events"] == 6
    assert recommend(sales[:1], start=start, end=date(2026, 1, 1))["minimum"] == 1


@pytest.mark.parametrize(("demand", "expected"), [(1, 3), (2, 3), (3, 3), (4, 4), (5, 5)])
def test_minimum(demand: int, expected: int) -> None:
    plan = build_print_plan(article_kind="pod", demand=demand, availability=StockAvailability(2, 2), minimum_qty=3)
    assert plan.print_qty == expected


def test_legacy_reconciliation_includes_excluded_stock() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    with factory.begin() as session:
        settings = SettingKvRepository(session)
        settings.set_value_json("inventory.stock_levels", '{"UNMAPPED": 17, "ZERO": 0, "DRIFT": 1}')
        settings.set_value_json("inventory.products", '[{"sku":"DRIFT","on_hand":2},{"sku":"ONLY","on_hand":3}]')
    balances = {item.sku: item.status for item in reconcile_legacy(factory)}
    assert balances == {"UNMAPPED": "unmapped", "DRIFT": "source_conflict", "ONLY": "source_conflict"}


def test_alias_opening_requires_single_explicit_target() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    with factory.begin() as session:
        product = Product(sku="NEW", name="Test", slug="test", status="live", active=True,
                          product_type="physical", attributes={"article_kind": "external_print"})
        session.add(product)
        session.flush()
        variant = ProductVariant(sku="NEW", product_id=product.id)
        session.add(variant)
        session.flush()
        session.add(ProductSkuAlias(alias_sku="OLD", product_id=product.id, variant_id=variant.id))
        SettingKvRepository(session).set_value_json("inventory.stock_levels", '{"OLD": 17}')
    assert reconcile_legacy(factory)[0].canonical_sku == "NEW"
    assert opening(factory)[0].delta == 17
    assert opening(factory)[0].legacy_sku == "OLD"
    SettingKvRepository(factory).set_value_json("inventory.products", '[{"sku":"OLD","on_hand":18}]')
    assert opening(factory)[0].status == "review"
    inventory = InventoryService(
        AppConfig(), None, master_enabled=True, master_store=LegacyInventoryShadowBridge(factory)
    )
    plan = inventory.build_start_preflight(2, requirements={"TEST": 1}, allow_review=True)
    reviewed = defer_unavailable(replace(plan, invoice_requirements={"blocked": {"TEST": 1}, "digital": {}}), inventory)
    assert reviewed.deferred_stock_ids == ("blocked",)
    assert reviewed.invoice_requirements == {"digital": {}}
    assert allocate_pack([], reviewed, {})[0]["issue"] == "TEST: Lagerausgabe prüfen"
    SettingKvRepository(factory).set_value_json("inventory.products", '[{"sku":"OLD","on_hand":17}]')
    SettingKvRepository(factory).set_value_json("inventory.stock_levels", '{"OLD": 17, "NEW": 2}')
    assert opening(factory)[0].status == "review"
    assert opening(factory)[0].delta == 0


def test_classification_is_explicit_and_protects_existing_rules() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    with factory.begin() as session:
        product = Product(sku="TEST", name="Test", slug="test", status="live", active=True,
                          product_type="physical", attributes={})
        session.add(product)
        session.flush()
        variant = ProductVariant(sku="TEST", product_id=product.id)
        session.add(variant)
        session.flush()
        session.add(PrintRule(variant_id=variant.id, print_profile_id="local"))
        SettingKvRepository(session).set_value_json("inventory.stock_levels", '{"TEST":17}')
    assert opening(factory)[0].status == "review"
    rows = list_rules(factory)
    assert rows[0].print_configured and rows[0].legacy_evidence == "Altbestand 17 · TEST"
    with pytest.raises(ValueError, match="Bestand"):
        classify_variants(factory, rows, "digital")
    inventory = InventoryService(
        AppConfig(), None, master_enabled=True, master_store=LegacyInventoryShadowBridge(factory)
    )
    plan = inventory.build_start_preflight(1, requirements={"TEST": 1}, allow_review=True)
    assert plan.review_skus == {"TEST": "TEST: Artikelart prüfen"}
    classify_variants(factory, list_rules(factory), "pod")
    assert opening(factory)[0].status == "legacy"
    assert opening(factory)[0].delta == 17
    with pytest.raises(ValueError, match="bereits vergeben"):
        classify_variants(factory, list_rules(factory), "external_print")
    with factory() as session:
        assert session.query(InventoryMovement).count() == 0


def test_classification_after_opening_keeps_original_cohort_and_books_only_pending_variants() -> None:
    from xw_office.services.product_hub.inventory_policy import OPENING_KEY

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    with factory.begin() as session:
        for sku in ("OLD", "POD", "EXT", "DIG"):
            product = Product(sku=sku, slug=sku, name=sku, status="live", active=True,
                              product_type="physical", attributes={})
            session.add(product)
            session.flush()
            session.add(ProductVariant(sku=sku, product_id=product.id))
        SettingKvRepository(session).set_value_json("inventory.stock_levels", '{"OLD":17}')
    date_from = date(2026, 1, 1)
    opening(factory, apply=True, first_eligible_date=date_from)
    settings = SettingKvRepository(factory)
    initial = json.loads(settings.get_value_json(OPENING_KEY))
    rows = {r.sku: r for r in list_rules(factory)}
    settings.set_value_json("inventory.stock_levels", '{"OLD":18}')
    with pytest.raises(ValueError, match="Altbestand geändert"):
        classify_variants(factory, [rows["OLD"], rows["EXT"]], "external_print")
    assert all(r.review for r in list_rules(factory))
    settings.set_value_json("inventory.stock_levels", '{"OLD":17}')
    classify_variants(factory, [rows["OLD"], rows["EXT"]], "external_print")
    classify_variants(factory, [rows["POD"]], "pod")
    classify_variants(factory, [rows["DIG"]], "digital")
    assert json.loads(settings.get_value_json(OPENING_KEY))["rows"] == initial["rows"]
    assert opening(factory, apply=True, first_eligible_date=date_from) == []
    report = opening_report(factory)
    assert report is not None and report["review"] == [] and report["errors"] == []
    assert report["balances"] == {"OLD": 17, "POD": 0, "EXT": 150, "DIG": 0}
    assert list_rules(factory)[0].unverified
    with factory() as session:
        assert session.query(InventoryMovement).count() == 2
    with pytest.raises(ValueError, match="geändert"):
        classify_variants(factory, [rows["OLD"]], "external_print")


def test_new_variant_after_opening_never_receives_the_initial_150() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    with factory.begin() as session:
        product = Product(sku="FIRST", slug="first", name="First", status="live", active=True,
                          product_type="physical", attributes={"article_kind": "pod"})
        session.add(product)
        session.flush()
        session.add(ProductVariant(sku="FIRST", product_id=product.id))
    opening(factory, apply=True, first_eligible_date=date(2026, 1, 1))
    with factory.begin() as session:
        product = Product(sku="NEW", slug="new", name="New", status="live", active=True,
                          product_type="physical", attributes={})
        session.add(product)
        session.flush()
        variant = ProductVariant(sku="NEW", product_id=product.id)
        session.add(variant)
    classify_variants(factory, [row for row in list_rules(factory) if row.sku == "NEW"], "external_print")
    state = InventoryV2Service(factory).variant_policy(variant.id)
    assert state is not None and state["status"] == "new" and state["on_hand"] == 0
    report = opening_report(factory)
    assert report is not None and report["balances"] == {"FIRST": 0}
    with factory() as session:
        assert session.query(InventoryMovement).count() == 0


def test_opening_preserves_counted_zero_and_balances() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    variants = {}
    with factory.begin() as session:
        for sku in ("ZERO", "KEPT", "CONFLICT"):
            product = Product(sku=sku, slug=sku, name=sku, status="live", active=True,
                              product_type="physical", attributes={"article_kind": "external_print"})
            session.add(product)
            session.flush()
            variant = ProductVariant(sku=sku, product_id=product.id)
            session.add(variant)
            session.flush()
            variants[sku] = variant.id
    counts = InventoryCountService(factory)
    snapshot = counts.start()
    for line in snapshot.lines:
        counts.record_count(count_id=snapshot.id, line_id=line.id, counted_quantity=0 if line.sku == "ZERO" else 17)
    counts.confirm(count_id=snapshot.id)
    with factory.begin() as session:
        product = Product(sku="NEW", slug="new", name="New", status="live", active=True,
                          product_type="physical", attributes={"article_kind": "external_print"})
        session.add(product)
        session.flush()
        variant = ProductVariant(sku="NEW", product_id=product.id)
        session.add(variant)
        session.flush()
        variants["NEW"] = variant.id
        SettingKvRepository(session).set_value_json("inventory.stock_levels", '{"CONFLICT": 3}')
    repository = InventoryRepository(factory)
    location = repository.get_or_create_location(code="MAIN", name="Hauptlager")
    repository.set_stock_thresholds(variants["NEW"], location.id, reorder_point=2)
    preview = {row.sku: row for row in opening(factory)}
    assert preview["ZERO"].status == "preserved"
    assert preview["KEPT"].on_hand == 17
    assert preview["CONFLICT"].status == "review"
    assert preview["NEW"].delta == 150
    from xw_office.services.product_hub.sevdesk_feed_checkpoint import resolve_invoice_feed_since
    boundary = resolve_invoice_feed_since(SettingKvRepository(factory), requested_since=date.min)
    with pytest.raises(ValueError, match="Verkaufsstichtag"):
        opening(factory, apply=True, first_eligible_date=boundary - timedelta(days=1))
    assert opening_report(factory) is None
    opening(factory, apply=True, first_eligible_date=boundary)
    hub = InventoryV2Service(factory)
    assert [hub.variant_on_hand(variants[key]) for key in variants] == [0, 17, 17, 150]
    assert opening(factory) == []
    report = opening_report(factory)
    assert report is not None
    assert report["errors"] == []
    assert report["review"] == ["CONFLICT"]
    assert report["balances"] == {"ZERO": 0, "KEPT": 17, "CONFLICT": 17, "NEW": 150}
    rule_rows = {row.sku: row for row in list_rules(factory)}
    assert rule_rows["NEW"].unverified and rule_rows["NEW"].available == 150
    assert rule_rows["CONFLICT"].review
    assert rule_rows["NEW"].alarm == 2
    with pytest.raises(ValueError, match="Druckregel"):
        save_rules(factory, [rule_rows["NEW"]], manual=3)
    with pytest.raises(ValueError, match="Erstbestand prüfen"):
        LegacyInventoryShadowBridge(factory).print_plans({"CONFLICT": 1})
    with pytest.raises(ValueError, match="Erstbestand prüfen"):
        InvoiceInventoryBookingService(factory).apply_line(
            InvoiceInventoryLine("blocked", "1", variants["CONFLICT"], 1)
        )
    with pytest.raises(ValueError, match="Erstbestand prüfen"):
        LegacyInventoryShadowBridge(factory).book_production("CONFLICT", 1, "test", "blocked")
    assert hub.variant_on_hand(variants["CONFLICT"]) == 17
    recount = counts.start()
    for line in recount.lines:
        counts.record_count(count_id=recount.id, line_id=line.id, counted_quantity=line.system_quantity)
    counts.confirm(count_id=recount.id)
    assert LegacyInventoryShadowBridge(factory).print_plans({"CONFLICT": 1})["CONFLICT"].consume_from_stock == 1
    updated = opening_report(factory)
    assert updated is not None and updated["review"] == []
    assert not any(row.unverified or row.review for row in list_rules(factory))


def test_opening_once() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    with factory.begin() as session:
        for kind in ("pod", "external_print", "digital"):
            product = Product(sku=kind, slug=kind, name=kind, status="live", active=True,
                              product_type="physical", attributes={"article_kind": kind})
            session.add(product)
            session.flush()
            variant = ProductVariant(sku=kind, product_id=product.id)
            session.add(variant)
            session.flush()
            if kind == "external_print":
                variant_id = variant.id
    assert [row.delta for row in opening(factory)] == [150, 0]
    inventory = InventoryService(
        AppConfig(), None, master_enabled=True, master_store=LegacyInventoryShadowBridge(factory)
    )
    preflight = inventory.build_start_preflight(2, requirements={"EXTERNAL_PRINT": 1, "POD": 3})
    reviewed = defer_unavailable(replace(preflight, invoice_requirements={
        "blocked": {"EXTERNAL_PRINT": 1, "POD": 2}, "ready": {"POD": 1},
    }), inventory)
    assert reviewed.deferred_stock_ids == ("blocked",)
    assert reviewed.decisions[0].final_print_qty == 1
    with factory() as session:
        assert session.query(InventoryMovement).count() == 0
    opening(factory, apply=True, first_eligible_date=date(2026, 1, 1))
    service = InvoiceInventoryBookingService(factory)
    service.apply_line(InvoiceInventoryLine("previous", "1", variant_id, 149))
    shared = inventory.build_start_preflight(3, requirements={"EXTERNAL_PRINT": 3, "POD": 5})
    shared = replace(shared, invoice_requirements={
        "too_large": {"EXTERNAL_PRINT": 2, "POD": 4},
        "ready": {"EXTERNAL_PRINT": 1, "POD": 1},
        "digital": {},
    })
    subset = defer_unavailable(shared, inventory)
    assert subset.deferred_stock_ids == ("too_large",)
    from xw_office.ui.modules.rechnungen.print_run_history import restore_print_runs
    from xw_office.ui.modules.rechnungen.start_production import pack_text

    pack = allocate_pack([{"sku": "EXTERNAL_PRINT", "ordered": 1, "invoices": {"ready": 1}}], subset, {})
    restored, _ = restore_print_runs({"runs": [{"run_id": "test", "pack_rows": pack}]}, {}, None)
    label, details = pack_text(restored[0].pack_rows[0])
    assert "2 offen" in label
    assert "Offen · too_large · 2 Stück" in details
    assert "Gebucht · ready · 1 Stück" in details
    assert list(subset.invoice_requirements) == ["ready", "digital"]
    assert next(d for d in subset.decisions if d.sku == "POD").final_print_qty == 1
    sale = InvoiceInventoryLine("sale", "1", variant_id, 1)
    service.apply_line(sale)
    service.apply_line(sale)
    assert opening(factory, apply=True, first_eligible_date=date(2026, 1, 1)) == []
    with factory() as session:
        assert session.query(InventoryMovement).count() == 3
        assert inventory.load_stock_levels()["external_print"] == 0


def test_bulk_rules_are_atomic_and_recheck_the_worker_snapshot() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    with factory.begin() as session:
        for sku in ("FREE", "LOCKED"):
            product = Product(sku=sku, slug=sku, name=sku, status="live", active=True,
                              product_type="physical", attributes={"article_kind": "pod"})
            session.add(product)
            session.flush()
            session.add(ProductVariant(sku=sku, product_id=product.id))
    free, locked = list_rules(factory)
    save_rules(factory, [locked], manual=2)
    snapshot = {"variants": {
        str(row.variant_id): {"status": "ready", "minimum": 3} for row in (free, locked)
    }}
    settings = SettingKvRepository(factory)
    settings.set_value_json(RECOMMENDATIONS, json.dumps(snapshot))
    displayed = list_rules(factory)
    with pytest.raises(ValueError, match="gesperrt"):
        save_rules(factory, displayed)
    assert [row.minimum for row in list_rules(factory)] == [1, 2]
    settings.set_value_json(RECOMMENDATIONS, json.dumps({**snapshot, "stale": True}))
    with pytest.raises(ValueError, match="neu laden"):
        save_rules(factory, displayed[:1])
    settings.set_value_json(RECOMMENDATIONS, json.dumps(snapshot))
    save_rules(factory, displayed[:1])
    restarted = list_rules(sessionmaker(engine, expire_on_commit=False))
    assert [(row.minimum, row.locked) for row in restarted] == [(3, False), (2, True)]
    with factory() as session:
        assert session.query(InventoryMovement).count() == 0


@pytest.mark.parametrize(("tracked", "kind", "allowed"), [
    (False, "external_print", True), (True, "external_print", False), (True, "", False),
])
def test_internal_manual_print_checks_local_tracking(tracked, kind, allowed) -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    with factory.begin() as session:
        product = Product(sku="TEST", name="Test", slug="test", status="live", active=True,
                          product_type="physical", attributes={"article_kind": kind})
        session.add(product)
        session.flush()
        session.add(ProductVariant(sku="TEST", product_id=product.id, stock_enabled=tracked))
    hub = InventoryV2Service(factory, master_enabled=True)
    parts = Mock()
    printer = PrintDecisionEngine(ProductCatalogService(), parts, SettingKvRepository(factory), hub=hub)
    inventory = InventoryService(
        AppConfig(), SettingKvRepository(factory), master_enabled=True, master_store=LegacyInventoryShadowBridge(factory)
    )
    controller = InvoiceProductPrintController(printer, inventory)
    piece = PieceBlock("TEST", "Test", 1, product=CatalogProduct(id="local", sku="TEST", name="Test"))
    dispatch = Mock()
    if allowed:
        result = controller.execute(piece, 1, invoice_ref="manual", print_job=dispatch)
        assert result["stock_disabled"]
        dispatch.assert_called_once()
    else:
        from xw_office.services.products.print_decision import ProductPrintLinkageError
        with pytest.raises(ProductPrintLinkageError, match="Artikelart"):
            controller.execute(piece, 1, invoice_ref="manual", print_job=dispatch)
        dispatch.assert_not_called()
    assert parts.mock_calls == []
    with factory() as session:
        assert session.query(InventoryMovement).count() == 0


def test_worker_and_locked_rule() -> None:
    class Provider:
        def list_invoices_for_year(self, year: int) -> list[dict[str, object]]:
            if year != 2025:
                return []
            return [
                {"id": str(day), "status": 200, "invoiceDate": (date(2025, 1, 1) + timedelta(days=day)).isoformat()}
                for day in range(0, 201, 40)
            ]

        def list_invoice_positions(self, invoice_id: str) -> list[dict[str, object]]:
            line = {"id": invoice_id, "quantity": 1, "part": {"number": "POD"}}
            return [line, line]

        def list_credit_notes_for_year(self, year: int) -> list[dict[str, object]]:
            return []

        def list_credit_note_positions(self, credit_note_id: str) -> list[dict[str, object]]:
            return []

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    with factory.begin() as session:
        product = Product(sku="POD", slug="pod", name="POD", status="live", active=True,
                          product_type="physical", attributes={"article_kind": "pod"})
        session.add(product)
        session.flush()
        session.add(ProductVariant(sku="POD", product_id=product.id))
    service = InventoryForecastRefreshService(factory, Provider())
    service.refresh(as_of=date(2026, 1, 1))
    rows = list_rules(factory)
    assert rows[0].suggestion["minimum"] == 3
    assert rows[0].suggestion["units"] == 6
    save_rules(factory, rows, manual=2)
    with pytest.raises(ValueError):
        save_rules(factory, list_rules(factory))
    assert list_rules(factory)[0].minimum == 2
    inventory = InventoryService(
        AppConfig(), None, master_enabled=True, master_store=LegacyInventoryShadowBridge(factory)
    )
    preflight = inventory.build_start_preflight(1, requirements={"POD": 1})
    assert preflight.decisions[0].final_print_qty == 2
    assert preflight.decisions[0].article_kind == "pod"
    save_rules(factory, list_rules(factory), manual=3, mode="multiple")
    assert inventory.build_start_preflight(1, requirements={"POD": 4}).decisions[0].final_print_qty == 6
    assert list_rules(factory)[0].locked
    save_rules(factory, list_rules(factory), manual=3, mode="minimum")
    assert inventory.build_start_preflight(1, requirements={"POD": 4}).decisions[0].final_print_qty == 4
    save_rules(factory, list_rules(factory), manual=3, mode="exact")
    assert inventory.build_start_preflight(1, requirements={"POD": 1}).decisions[0].final_print_qty == 1
    with factory() as session:
        assert session.query(InventoryMovement).count() == 0

    hub = InventoryV2Service(factory, master_enabled=True)
    engine_print = PrintDecisionEngine(
        ProductCatalogService(), Mock(), SettingKvRepository(factory), hub=hub
    )
    piece = PieceBlock(sku="POD", name="POD", qty_needed=1, product=CatalogProduct(
        id="local", sku="POD", name="POD", stock_enabled=False, article_kind="pod",
    ))
    dispatch = Mock()
    controller = InvoiceProductPrintController(engine_print, inventory)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(inventory, "record_print_run", Mock(side_effect=RuntimeError("DB")))
        result = controller.execute(piece, 2, invoice_ref="run", print_job=dispatch)
        assert result["stock_warning"]
    blocked = engine_print.acquire_product_print_claim(piece)
    assert blocked.state == "unknown"
    with pytest.raises(ValueError, match="anderen RUN"):
        engine_print.repair_run_booking("POD", "other", inventory)
    assert inventory.load_stock_levels().get("POD", 0) == 0
    assert engine_print.repair_run_booking("POD", "run", inventory) == 2
    dispatch.assert_called_once()
    assert inventory.load_stock_levels()["POD"] == 2
