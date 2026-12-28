"""One-shot sevDesk invoice/credit inventory feed for external releases."""
from __future__ import annotations

import argparse
import datetime as dt
import json
from collections.abc import Callable

from sqlalchemy.orm import Session, sessionmaker

from xw_office.core.config import AppConfig, load_config
from xw_office.core.database import create_session_factory
from xw_office.repositories.settings_kv import SettingKvRepository
from xw_office.services.http_client import build_sevdesk_connection
from xw_office.services.product_hub.invoice_inventory import (
    InvoiceInventoryBookingService,
    InvoiceInventoryLine,
)
from xw_office.services.product_hub.inventory_external_mirror import InventoryExternalMirrorService
from xw_office.services.product_hub.inventory import LegacyInventoryShadowBridge
from xw_office.services.product_hub.inventory_policy import OPENING_KEY, START_LOCK
from xw_office.repositories.product_hub_inventory import InventoryRepository
from xw_office.services.product_hub.sevdesk_credit_note_inventory import SevdeskCreditNoteInventoryService
from xw_office.services.product_hub.sevdesk_history_audit import sevdesk_history_provider_from_connection
from xw_office.services.product_hub.sevdesk_invoice_inventory import SevdeskInvoiceInventoryPoller
from xw_office.services.product_hub.sevdesk_feed_checkpoint import (
    advance_invoice_feed_checkpoint,
    resolve_invoice_feed_since,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Book external finalized sevDesk inventory documents")
    parser.add_argument("--since", help="ISO date override for finalized invoice polling")
    parser.add_argument("--years", type=int, default=1, choices=range(1, 6), help="Credit-note history to rescan")
    args = parser.parse_args(argv)
    config = load_config()
    if not (config.database_url or "").strip():
        parser.error("DATABASE_URL is required")
    if not (config.sevdesk.api_token or "").strip():
        parser.error("SEVDESK_API_TOKEN is required")
    factory = create_session_factory(config)
    settings = SettingKvRepository(factory)
    with settings.advisory_lock(START_LOCK):
        _validate_mode(parser, settings, config.product_hub.inventory_master_enabled)
        return _poll(factory, args, config, dt.date.today())


def _poll(factory: sessionmaker[Session], args: argparse.Namespace, config: AppConfig, today: dt.date) -> int:
    settings = SettingKvRepository(factory)
    requested_since = dt.date.fromisoformat(args.since) if args.since else None
    since = resolve_invoice_feed_since(
        settings,
        requested_since=requested_since,
        today=today,
    )
    provider = sevdesk_history_provider_from_connection(build_sevdesk_connection(config))
    booking = InvoiceInventoryBookingService(factory)
    callback = None if config.product_hub.inventory_master_enabled else _mirror_callback(factory, booking)
    record_shortage = _shortage_callback(factory, booking)
    invoices = SevdeskInvoiceInventoryPoller(
        provider,
        booking,
        on_applied=callback,
        on_shortage=record_shortage,
    ).poll(since=since)
    completed = not (invoices.errors or invoices.needs_review)
    if completed:
        advance_invoice_feed_checkpoint(settings, completed_through=today)
    credits = SevdeskCreditNoteInventoryService(provider, booking, on_applied=callback)
    credit_result = _process_credits(credits, today, since, args.years)
    payload = {
        "invoice": invoices.__dict__,
        "credit_note": credit_result,
        "since": since.isoformat(),
        "invoice_checkpoint_advanced": completed,
    }
    print(json.dumps(payload, ensure_ascii=False, default=str))
    failed = not completed or any((credit_result["errors"], credit_result["needs_review"]))
    return int(bool(failed))


def _validate_mode(parser: argparse.ArgumentParser, settings: SettingKvRepository, master: bool) -> None:
    opened = bool(settings.get_value_json(OPENING_KEY))
    if master != opened:
        parser.error("Interner Belegimport ohne bestätigte Erstbelegung gesperrt" if master
                     else "Legacy-Import nach Erstbelegung gesperrt")
    if master and resolve_invoice_feed_since(settings, requested_since=dt.date.min) == dt.date.min:
        parser.error("Verkaufsstichtag fehlt")


def _process_credits(
    credits: SevdeskCreditNoteInventoryService, today: dt.date, since: dt.date, years: int
) -> dict[str, object]:
    processed = already_applied = 0
    needs_review: list[str] = []
    errors: list[str] = []
    for year in range(today.year - years + 1, today.year + 1):
        result = credits.process_year(year, since=since)
        processed += result.processed
        already_applied += result.already_applied
        needs_review.extend(result.needs_review)
        errors.extend(result.errors)
    return {
        "processed": processed, "already_applied": already_applied,
        "needs_review": needs_review, "errors": errors,
    }


def _mirror_callback(
    factory: sessionmaker[Session], booking: InvoiceInventoryBookingService
) -> Callable[[InvoiceInventoryLine, object], object]:
    mirror = InventoryExternalMirrorService(factory)
    shadow_bridge = LegacyInventoryShadowBridge(factory)

    def mirror_line(line: InvoiceInventoryLine, booking_result: object) -> object:
        delta = int(getattr(booking_result, "delta", 0))
        target = int(getattr(booking_result, "requested_quantity_applied", 0))
        key = f"external-feed:{line.movement_kind}:{line.document_id}:{line.position_key}:target:{target}"
        result = mirror.apply(
            sku=booking.sku_for_variant(line.variant_id), delta=delta, idempotency_key=key,
            external_reference=f"{line.document_id}:{line.position_key}",
        )
        if result.status == "shortage":
            shadow_bridge.record_external_shortage(
                sku=result.sku, requested_delta=delta, current_on_hand=result.previous_stock,
                target_on_hand=result.new_stock, detail=result.detail,
                external_reference=f"{line.document_id}:{line.position_key}",
            )
        return result

    return mirror_line


def _shortage_callback(
    factory: sessionmaker[Session], booking: InvoiceInventoryBookingService
) -> Callable[[InvoiceInventoryLine, Exception], None]:
    inventory_repository = InventoryRepository(factory)
    shadow_bridge = LegacyInventoryShadowBridge(factory)

    def record_shortage(line: InvoiceInventoryLine, error: Exception) -> None:
        location = inventory_repository.get_location_by_code("MAIN")
        stock = inventory_repository.get_stock(line.variant_id, location.id) if location else None
        balance = stock.on_hand if stock else 0
        shadow_bridge.record_external_shortage(
            sku=booking.sku_for_variant(line.variant_id), requested_delta=-int(line.quantity),
            current_on_hand=balance, target_on_hand=balance, detail=str(error),
            external_reference=f"{line.document_id}:{line.position_key}",
        )

    return record_shortage


if __name__ == "__main__":
    raise SystemExit(main())
