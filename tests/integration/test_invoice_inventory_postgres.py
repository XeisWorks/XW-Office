"""Opt-in PostgreSQL race tests for invoice inventory bookings.

Set ``XW_TEST_POSTGRES_URL`` to an isolated, disposable PostgreSQL database.
The test creates and drops a uniquely named schema; it never touches the public
schema or the application's ``DATABASE_URL``.
"""
from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from multiprocessing import get_context
import os
from datetime import date
from xw_office.services.product_hub.inventory_opening import opening, opening_report
from xw_office.services.product_hub.inventory_policy import START_LOCK
from xw_office.services.product_hub import inventory_sync_cli
import threading
import uuid
from typing import cast
from unittest.mock import Mock

from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session, sessionmaker
import pytest

from xw_office.models.base import Base
from xw_office.models.inventory_document_booking import InventoryDocumentBooking
from xw_office.models.product_hub_inventory import InventoryMovement
from xw_office.repositories.product_hub import ProductHubRepository
from xw_office.repositories.product_hub_inventory import InventoryRepository
from xw_office.repositories.settings_kv import SettingKvRepository
from xw_office.services.xw_copilot.service import AuditEntry, XWCopilotService
from xw_office.services.sevdesk.part_client import PartClient
from xw_office.services.invoice_processing.operation_claims import (
    InvoiceOperationClaimStore,
    OperationClaim,
)
from xw_office.services.products.catalog import Product, ProductCatalogService
from xw_office.services.products.print_decision import PieceBlock, PrintDecisionEngine
from xw_office.services.product_hub.inventory import InventoryV2Service, LegacyInventoryShadowBridge
from xw_office.services.inventory import InventoryService
from xw_office.core.config import AppConfig, SevdeskSection
from xw_office.ui.modules.rechnungen.product_print_controller import InvoiceProductPrintController
from xw_office.services.product_hub.invoice_inventory import (
    InvoiceInventoryBookingService,
    InvoiceInventoryBookingResult,
    InvoiceInventoryLine,
)


@pytest.fixture
def postgres_factory() -> Iterator[sessionmaker[Session]]:
    database_url = os.environ.get("XW_TEST_POSTGRES_URL", "").strip()
    if not database_url:
        pytest.skip("XW_TEST_POSTGRES_URL must point to an isolated PostgreSQL test database")

    schema = f"invoice_booking_test_{uuid.uuid4().hex}"
    admin_engine = create_engine(database_url, future=True)
    with admin_engine.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))

    scoped_url = make_url(database_url).update_query_dict({"options": f"-csearch_path={schema}"})
    engine = create_engine(scoped_url, future=True, pool_size=5, max_overflow=5)
    try:
        Base.metadata.create_all(engine)
        yield sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
    finally:
        engine.dispose()
        with admin_engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        admin_engine.dispose()


def _seed_stock(factory: sessionmaker[Session]) -> uuid.UUID:
    _product, variant = ProductHubRepository(factory).create_product(
        sku="XW-PG-BOOKING", name="PostgreSQL booking test"
    )
    InventoryV2Service(factory).record_movement(
        variant_id=variant.id,
        delta=10,
        reason="import_baseline",
        source="postgres-test",
        idempotency_key=f"baseline:{uuid.uuid4()}",
    )
    return variant.id


def _opening_variant(postgres_factory: sessionmaker[Session]) -> uuid.UUID:
    product, variant = ProductHubRepository(postgres_factory).create_product(
        sku="XW-OPENING", name="Opening"
    )
    with postgres_factory.begin() as session:
        product = session.merge(product)
        product.status = "live"
        product.attributes = {"article_kind": "external_print"}
    return variant.id


def test_opening_rolls_back_after_checkpoint_and_movements(
    postgres_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch,
) -> None:
    variant_id = _opening_variant(postgres_factory)
    start = date(2026, 1, 1)

    def fail_opening(*args: object, **kwargs: object) -> None:
        raise RuntimeError("interrupted")

    with monkeypatch.context() as patch:
        patch.setattr("xw_office.services.product_hub.inventory_opening._initialize_zero_alerts", fail_opening)
        with pytest.raises(RuntimeError, match="interrupted"):
            opening(postgres_factory, apply=True, first_eligible_date=start)
    assert opening_report(postgres_factory) is None
    settings = SettingKvRepository(postgres_factory)
    assert settings.get_value_json("product_hub.sevdesk_invoice_feed_start.v1") is None
    with postgres_factory() as session:
        assert session.query(InventoryMovement).count() == 0
    opening(postgres_factory, apply=True, first_eligible_date=start)
    assert InventoryV2Service(postgres_factory).variant_on_hand(variant_id) == 150
    report = opening_report(postgres_factory)
    assert report is not None and report["errors"] == []


def test_parallel_print_repair_books_only_once(postgres_factory: sessionmaker[Session]) -> None:
    product, variant = ProductHubRepository(postgres_factory).create_product(sku="POD", name="POD")
    with postgres_factory.begin() as session:
        product = session.merge(product)
        product.status = "live"
        product.attributes = {"article_kind": "pod"}
    opening(postgres_factory, apply=True, first_eligible_date=date(2026, 1, 1))
    hub = InventoryV2Service(postgres_factory, master_enabled=True)
    inventory = InventoryService(
        AppConfig(), SettingKvRepository(postgres_factory), master_enabled=True,
        master_store=LegacyInventoryShadowBridge(postgres_factory),
    )
    parts = Mock()
    dispatch = Mock()

    def engine() -> PrintDecisionEngine:
        return PrintDecisionEngine(ProductCatalogService(), parts, SettingKvRepository(postgres_factory), hub=hub)

    piece = PieceBlock("POD", "POD", 1, product=Product(id="pod", sku="POD", name="POD", stock_enabled=False))
    controller = InvoiceProductPrintController(engine(), inventory)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(inventory, "record_print_run", Mock(side_effect=RuntimeError("DB")))
        assert controller.execute(piece, 3, invoice_ref="run", print_job=dispatch)["stock_warning"]
    start = threading.Barrier(2)

    def repair() -> int:
        start.wait(timeout=10)
        try:
            return engine().repair_run_booking("POD", "run", inventory)
        except ValueError:
            return 0

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert max(pool.map(lambda _: repair(), range(2))) == 3
    assert hub.variant_on_hand(variant.id) == 3
    with postgres_factory() as session:
        assert session.query(InventoryMovement).count() == 1
    dispatch.assert_called_once()
    assert parts.mock_calls == []


def test_worker_waits_for_start_before_polling(
    postgres_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = AppConfig(database_url="test", sevdesk=SevdeskSection(api_token="test"))
    monkeypatch.setattr(inventory_sync_cli, "load_config", lambda: config)
    monkeypatch.setattr(inventory_sync_cli, "create_session_factory", lambda _: postgres_factory)
    entered, polling = threading.Event(), threading.Event()

    def poll(*args: object) -> int:
        polling.set()
        return 0

    def worker() -> int:
        entered.set()
        return inventory_sync_cli.main([])

    monkeypatch.setattr(inventory_sync_cli, "_poll", poll)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with SettingKvRepository(postgres_factory).advisory_lock(START_LOCK):
            task = pool.submit(worker)
            assert entered.wait(5)
            assert not polling.wait(0.25)
        assert task.result(timeout=5) == 0
    assert polling.is_set()


def test_parallel_opening_is_once(postgres_factory: sessionmaker[Session]) -> None:
    variant_id = _opening_variant(postgres_factory)

    def apply() -> int:
        return sum(row.delta for row in opening(
            postgres_factory, apply=True, first_eligible_date=date(2026, 1, 1)
        ))

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(lambda _: apply(), range(2))) == [0, 150]
    assert InventoryV2Service(postgres_factory).variant_on_hand(variant_id) == 150


def test_copilot_audit_retains_parallel_appends(
    postgres_factory: sessionmaker[Session],
) -> None:
    start = threading.Barrier(2)

    def append(client: int) -> None:
        service = XWCopilotService(SettingKvRepository(postgres_factory))
        start.wait(timeout=10)
        for index in range(20):
            service.append_audit_entry(
                AuditEntry(service.utc_now(), "crm.lookup_contact", f"{client}-{index}", True, "dry_run")
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        writers = [pool.submit(append, client) for client in range(2)]
        for writer in writers:
            writer.result(timeout=30)

    shared = XWCopilotService(SettingKvRepository(postgres_factory))
    assert {entry.correlation_id for entry in shared.load_audit_entries()} == {
        f"{client}-{index}" for client in range(2) for index in range(20)
    }


def _postgres_process_claim(
    database_url: str,
    invoice_id: str,
    operation: str,
    barrier: object,
    result_queue: object,
) -> None:
    """Acquire one durable claim using a fresh OS process and DB connection."""
    engine = create_engine(database_url, future=True, pool_size=1, max_overflow=0)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
    try:
        barrier.wait(timeout=20)  # type: ignore[attr-defined]
        claim = InvoiceOperationClaimStore(SettingKvRepository(factory)).acquire(
            invoice_id, operation
        )
        result_queue.put((claim.acquired, claim.operation_id, claim.state))  # type: ignore[attr-defined]
    finally:
        engine.dispose()


def _postgres_process_claim_then_abort(database_url: str, invoice_id: str, operation: str) -> None:
    """Commit a running claim, then emulate a hard process loss before finish."""
    engine = create_engine(database_url, future=True, pool_size=1, max_overflow=0)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
    InvoiceOperationClaimStore(SettingKvRepository(factory)).acquire(invoice_id, operation)
    os._exit(73)  # noqa: SLF001 - intentional uncatchable process-abort simulation.


def test_parallel_first_booking_applies_one_inventory_movement(
    postgres_factory: sessionmaker[Session],
) -> None:
    factory = postgres_factory
    variant_id = _seed_stock(factory)
    line = InvoiceInventoryLine("pg-invoice-1", "position-1", variant_id, 2)
    barrier = threading.Barrier(2)

    def apply() -> InvoiceInventoryBookingResult:
        barrier.wait(timeout=10)
        return InvoiceInventoryBookingService(factory).apply_line(line)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [future.result(timeout=30) for future in [pool.submit(apply), pool.submit(apply)]]

    assert sorted(result.status for result in results) == ["already_applied", "applied"]
    location = InventoryRepository(factory).get_or_create_location(code="MAIN", name="Hauptlager")
    stock = InventoryRepository(factory).get_stock(variant_id, location.id)
    assert stock is not None and stock.on_hand == 8
    with factory() as session:
        assert session.query(InventoryDocumentBooking).filter_by(
            document_id="pg-invoice-1", position_key="position-1"
        ).count() == 1
        assert session.query(InventoryMovement).filter_by(
            external_reference="pg-invoice-1:position-1"
        ).count() == 1


def test_parallel_credits_cannot_exceed_sale_quantity(
    postgres_factory: sessionmaker[Session],
) -> None:
    factory = postgres_factory
    variant_id = _seed_stock(factory)
    booking = InvoiceInventoryBookingService(factory)
    booking.apply_line(InvoiceInventoryLine("pg-invoice-2", "position-1", variant_id, 3))
    credits = [
        InvoiceInventoryLine(
            f"pg-credit-{index}",
            "credit-position-1",
            variant_id,
            2,
            movement_kind="return",
            original_document_id="pg-invoice-2",
            original_position_key="position-1",
        )
        for index in (1, 2)
    ]
    barrier = threading.Barrier(2)

    def apply(credit: InvoiceInventoryLine) -> str:
        barrier.wait(timeout=10)
        try:
            return InvoiceInventoryBookingService(factory).apply_credit_line(credit).status
        except ValueError as exc:
            return str(exc)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(apply, credit) for credit in credits]
        results = [future.result(timeout=30) for future in futures]

    assert sum(result == "applied" for result in results) == 1
    assert sum("exceeds remaining returnable quantity" in result for result in results) == 1
    with factory() as session:
        returned = session.query(InventoryDocumentBooking).filter_by(
            original_document_id="pg-invoice-2",
            original_position_key="position-1",
            movement_kind="return",
        ).one()
        assert returned.quantity_applied == 2


def test_booking_failure_rolls_back_postgres_ledger_and_stock(
    postgres_factory: sessionmaker[Session],
) -> None:
    factory = postgres_factory
    variant_id = _seed_stock(factory)
    engine = cast(Engine, factory.kw["bind"])
    with engine.begin() as connection:
        connection.execute(text(
            "CREATE FUNCTION reject_invoice_booking_update() RETURNS trigger "
            "LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'injected booking failure'; END $$"
        ))
        connection.execute(text(
            "CREATE TRIGGER reject_invoice_booking_update BEFORE UPDATE "
            "ON inventory_document_booking FOR EACH ROW "
            "EXECUTE FUNCTION reject_invoice_booking_update()"
        ))

    with pytest.raises(DBAPIError, match="injected booking failure"):
        InvoiceInventoryBookingService(factory).apply_line(
            InvoiceInventoryLine("pg-invoice-rollback", "position-1", variant_id, 2)
        )

    location = InventoryRepository(factory).get_or_create_location(code="MAIN", name="Hauptlager")
    stock = InventoryRepository(factory).get_stock(variant_id, location.id)
    assert stock is not None and stock.on_hand == 10
    with factory() as session:
        assert session.query(InventoryDocumentBooking).filter_by(
            document_id="pg-invoice-rollback"
        ).count() == 0
        assert session.query(InventoryMovement).filter_by(
            external_reference="pg-invoice-rollback:position-1"
        ).count() == 0


def test_parallel_claim_stores_across_postgres_connections_have_one_winner(
    postgres_factory: sessionmaker[Session],
) -> None:
    factory = postgres_factory
    stores = [
        InvoiceOperationClaimStore(SettingKvRepository(factory)),
        InvoiceOperationClaimStore(SettingKvRepository(factory)),
    ]
    barrier = threading.Barrier(2)

    def acquire(store: InvoiceOperationClaimStore) -> OperationClaim:
        barrier.wait(timeout=10)
        return store.acquire("pg-invoice-claim", "invoice_mail")

    with ThreadPoolExecutor(max_workers=2) as pool:
        claims = [future.result(timeout=30) for future in [pool.submit(acquire, store) for store in stores]]

    assert sum(claim.acquired for claim in claims) == 1
    assert {claim.state for claim in claims} == {"running"}
    assert len({claim.operation_id for claim in claims}) == 1


def test_parallel_claims_from_separate_postgres_processes_have_one_winner(
    postgres_factory: sessionmaker[Session],
) -> None:
    bind = postgres_factory.kw["bind"]
    assert isinstance(bind, Engine)
    database_url = bind.url.render_as_string(hide_password=False)
    context = get_context("spawn")
    barrier = context.Barrier(2)
    results = context.Queue()
    invoice_id = f"pg-process-claim-{uuid.uuid4()}"
    processes = [
        context.Process(
            target=_postgres_process_claim,
            args=(database_url, invoice_id, "invoice_mail", barrier, results),
        )
        for _ in range(2)
    ]
    try:
        for process in processes:
            process.start()
        for process in processes:
            process.join(timeout=45)
        for process in processes:
            if process.is_alive():
                process.terminate()
                process.join(timeout=5)
        assert [process.exitcode for process in processes] == [0, 0]
        claims = [results.get(timeout=5), results.get(timeout=5)]
    finally:
        for process in processes:
            if process.is_alive():
                process.terminate()
                process.join(timeout=5)
        results.close()

    assert sum(bool(claim[0]) for claim in claims) == 1
    assert {claim[2] for claim in claims} == {"running"}
    assert len({claim[1] for claim in claims}) == 1


def test_running_claim_survives_postgres_process_abort_and_requires_reconciliation(
    postgres_factory: sessionmaker[Session],
) -> None:
    bind = postgres_factory.kw["bind"]
    assert isinstance(bind, Engine)
    database_url = bind.url.render_as_string(hide_password=False)
    context = get_context("spawn")
    invoice_id = f"pg-aborted-claim-{uuid.uuid4()}"
    operation = "invoice_finalize"
    process = context.Process(
        target=_postgres_process_claim_then_abort,
        args=(database_url, invoice_id, operation),
    )
    process.start()
    process.join(timeout=45)
    if process.is_alive():
        process.terminate()
        process.join(timeout=5)
    assert process.exitcode == 73

    store = InvoiceOperationClaimStore(SettingKvRepository(postgres_factory))
    open_claims = [claim for claim in store.list_open() if claim.invoice_id == invoice_id]
    assert len(open_claims) == 1
    orphaned = open_claims[0]
    assert orphaned.operation == operation
    assert orphaned.state == "running"
    competing = InvoiceOperationClaimStore(SettingKvRepository(postgres_factory)).acquire(
        invoice_id, operation
    )
    assert not competing.acquired
    assert competing.state == "running"

    reconciled = store.reconcile_open(
        invoice_id,
        operation,
        orphaned.operation_id,
        "failed",
        reconciled_by="postgres-process-test",
        evidence="isolated child process exited before side effect",
        expected_state="running",
        no_active_processes_confirmed=True,
    )
    assert reconciled.state == "failed"
    retried = InvoiceOperationClaimStore(SettingKvRepository(postgres_factory)).acquire(
        invoice_id, operation
    )
    assert retried.acquired
    assert retried.operation_id == orphaned.operation_id


def test_parallel_part_stock_updates_are_serialized_by_postgres_advisory_lock(
    postgres_factory: sessionmaker[Session],
) -> None:
    factory = postgres_factory
    first_read = threading.Event()
    release_first_read = threading.Event()
    second_read = threading.Event()
    guard = threading.Lock()
    state_guard = threading.Lock()
    state = {"reads": 0, "stock": 10}

    class SharedPartClient:
        def get_part_stock(self, _part_id: str) -> int:
            with guard:
                state["reads"] += 1
                read_number = state["reads"]
            if read_number == 1:
                first_read.set()
                if not release_first_read.wait(timeout=10):
                    raise TimeoutError("first stock read was not released")
            else:
                second_read.set()
            with state_guard:
                return state["stock"]

        def set_part_stock(self, _part_id: str, stock: int) -> None:
            with state_guard:
                state["stock"] = stock

        def find_part_by_sku(self, _sku: str) -> None:
            return None

    repository = SettingKvRepository(factory)
    part_client = SharedPartClient()
    engines = [
        PrintDecisionEngine(
            ProductCatalogService(), cast(PartClient, part_client), settings_repo=repository
        ),
        PrintDecisionEngine(
            ProductCatalogService(), cast(PartClient, part_client), settings_repo=repository
        ),
    ]
    piece = PieceBlock(
        sku="XW-PG-PART",
        name="PostgreSQL part stock test",
        qty_needed=1,
        product=Product(
            id="product-pg-part",
            sku="XW-PG-PART",
            name="PostgreSQL part stock test",
            sevdesk_part_id="pg-part-1",
        ),
    )
    second_started = threading.Event()

    def update(engine: PrintDecisionEngine, *, second: bool = False) -> int:
        if second:
            second_started.set()
        return engine.record_print_and_update_sevdesk(
            piece, qty_printed=1, invoice_ref="pg-part-lock"
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        first_future = pool.submit(update, engines[0])
        assert first_read.wait(timeout=5)
        second_future = pool.submit(update, engines[1], second=True)
        try:
            assert second_started.wait(timeout=5)
            assert not second_read.wait(timeout=0.2)
        finally:
            release_first_read.set()
        assert first_future.result(timeout=30) == 11
        assert second_future.result(timeout=30) == 12

    assert state["stock"] == 12
    assert state["reads"] == 2


def test_prepayment_case_and_transaction_assignment_are_atomic(postgres_factory: sessionmaker[Session]) -> None:
    from xw_office.services.b2b_credit.prepayment import PrepaymentStore

    first = PrepaymentStore(SettingKvRepository(postgres_factory))
    second = PrepaymentStore(SettingKvRepository(postgres_factory))
    first.set_policy("test-contact", "Test", True)
    for number in ("1", "2"):
        first.ensure_case(number, "test-contact", f"order-{number}", f"1234{number}", "2026-12-01", "100", "EUR")
        first.transition(number, "REVIEW_REQUIRED", "PREPARING")
        first.transition(number, "PREPARING", "AWAITING_PAYMENT", invoice_number=f"RE-{number}")
    barrier = threading.Barrier(2)

    def reserve(store: PrepaymentStore, number: str) -> bool:
        barrier.wait(timeout=10)
        try:
            store.transition(number, "AWAITING_PAYMENT", "PAYMENT_REVIEW", transaction_id=99)
            return True
        except RuntimeError:
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = [pool.submit(reserve, first, "1"), pool.submit(reserve, second, "2")]
        assert sorted(f.result(timeout=10) for f in outcomes) == [False, True]
    assert len([case for case in first.snapshot()["cases"].values() if case.get("transaction_id") == 99]) == 1
