"""Conversion between persisted START runs and the invoice view's print history."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field as dataclass_field
from typing import Any

from xw_office.services.invoice_processing.run_history import retained_runs, start_run_identity
from xw_office.services.invoice_processing.service import InvoiceProcessingService
from xw_office.services.invoice_processing.shipping_plan import missing_customer_name
from xw_office.services.wix.client import WixOrdersClient
from xw_office.ui.modules.rechnungen.open_invoice_overview import (
    BuyerNote,
    OpenInvoiceOverview,
    PrintProductAggregate,
    UnreleasedAssignment,
)


logger = logging.getLogger(__name__)


@dataclass
class PrintRunSnapshot:
    print_products: list[PrintProductAggregate]
    buyer_notes: list[BuyerNote]
    unreleased_assignments: list[UnreleasedAssignment]
    customers: list[dict[str, str]]
    products_complete: bool
    saved_at: str
    invoice_print_ids: list[str]
    label_print_ids: list[str]
    run_id: str = ""
    mode_label: str = "START"
    processed: int = 0
    failures: int = 0
    blocked_mail_claims: int = 0
    deferred_outputs: int = 0
    membership_verified: bool = False
    selected_only: bool = False
    pack_revision: int = 0
    pack_rows: list[dict[str, Any]] = dataclass_field(default_factory=list)

    def to_payload(self) -> dict[str, object]:
        return {
            "run_id": self.run_id,
            "saved_at": self.saved_at,
            "mode_label": self.mode_label,
            "processed": self.processed,
            "failures": self.failures,
            "blocked_mail_claims": self.blocked_mail_claims,
            "deferred_outputs": self.deferred_outputs,
            "membership_verified": self.membership_verified,
            "selected_only": self.selected_only,
            "pack_revision": self.pack_revision,
            "pack_rows": self.pack_rows,
            "invoice_print_ids": list(self.invoice_print_ids),
            "label_print_ids": list(self.label_print_ids),
            "customers": list(self.customers),
            "products_complete": self.products_complete,
            **print_work_payload(self),
        }


def print_work_payload(data: PrintRunSnapshot | OpenInvoiceOverview) -> dict[str, object]:
    return {
        "print_products": [
            {
                "sku": item.sku,
                "title": item.title,
                "description": item.description,
                "quantity": item.quantity,
                "category_label": item.category_label,
            }
            for item in data.print_products
        ],
        "buyer_notes": [
            {
                "customer_name": item.customer_name,
                "note": item.note,
                "order_reference": item.order_reference,
                "source": item.source,
                "source_label": item.source_label,
            }
            for item in data.buyer_notes
        ],
        "unreleased_assignments": [
            {
                "title": item.title,
                "shipping_name": item.shipping_name,
                "order_reference": item.order_reference,
            }
            for item in data.unreleased_assignments
        ],
    }


def _text(value: object) -> str:
    return str(value or "").strip()


def _count(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _rows(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [row for row in value if isinstance(row, dict)]


def _print_ids(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [text for item in value if (text := _text(item))]


def _products(value: object) -> list[PrintProductAggregate]:
    products = []
    for row in _rows(value):
        sku = _text(row.get("sku"))
        title = _text(row.get("title"))
        if sku or title:
            products.append(PrintProductAggregate(
                sku=sku,
                title=title,
                description=_text(row.get("description")),
                quantity=_count(row.get("quantity")),
                category_label=_text(row.get("category_label")),
            ))
    return products


def _buyer_notes(value: object) -> list[BuyerNote]:
    notes = []
    for row in _rows(value):
        note = _text(row.get("note"))
        if note:
            notes.append(BuyerNote(
                customer_name=_text(row.get("customer_name")) or "Käufer nicht verfügbar",
                note=note,
                order_reference=_text(row.get("order_reference")),
                source=_text(row.get("source")) or "unknown",
                source_label=_text(row.get("source_label")) or "Quelle unbekannt",
            ))
    return notes


def _assignments(value: object) -> list[UnreleasedAssignment]:
    assignments = []
    for row in _rows(value):
        title = _text(row.get("title"))
        if title:
            assignments.append(UnreleasedAssignment(
                title=title,
                shipping_name=_text(row.get("shipping_name")) or "Versandname nicht verfügbar",
                order_reference=_text(row.get("order_reference")),
            ))
    return assignments


def _customers(
    value: object, shipping_dates: dict[str, dict[str, str]]
) -> list[dict[str, str]]:
    customers = []
    for row in _rows(value):
        customer = {key: _text(row.get(key)) for key in ("invoice_id", "date", "name", "gross")}
        dates = shipping_dates.get(customer["invoice_id"], {})
        for field in ("planned_date", "shipped_date"):
            customer[field] = _text(dates.get(field) or row.get(field))
        customers.append(customer)
    return customers


def _restore_run(
    raw: dict[str, Any], shipping_dates: dict[str, dict[str, str]], complete_default: bool
) -> PrintRunSnapshot:
    return PrintRunSnapshot(
        print_products=_products(raw.get("print_products")),
        buyer_notes=_buyer_notes(raw.get("buyer_notes")),
        unreleased_assignments=_assignments(raw.get("unreleased_assignments")),
        customers=_customers(raw.get("customers"), shipping_dates),
        products_complete=bool(raw.get("products_complete", complete_default)),
        saved_at=str(raw.get("saved_at") or ""),
        run_id=str(raw.get("run_id") or ""),
        invoice_print_ids=_print_ids(raw.get("invoice_print_ids")),
        label_print_ids=_print_ids(raw.get("label_print_ids")),
        mode_label=str(raw.get("mode_label") or "START"),
        processed=_count(raw.get("processed")),
        failures=_count(raw.get("failures")),
        blocked_mail_claims=_count(raw.get("blocked_mail_claims")),
        deferred_outputs=_count(raw.get("deferred_outputs")),
        membership_verified=bool(raw.get("membership_verified")),
        selected_only=bool(raw.get("selected_only")),
        pack_revision=_count(raw.get("pack_revision")),
        pack_rows=_rows(raw.get("pack_rows")),
    )


def _stored_runs(payload: dict[str, object]) -> list[dict[str, Any]]:
    raw_runs = payload.get("runs")
    if isinstance(raw_runs, list):
        return retained_runs([run for run in _rows(raw_runs) if run])
    return [payload] if _text(payload.get("saved_at")) else []


def restore_print_runs(
    payload: dict[str, object],
    shipping_dates: dict[str, dict[str, str]],
    selected_id: tuple[object, ...] | None,
) -> tuple[list[PrintRunSnapshot], int]:
    """Restore legacy or multi-run data. Tab zero is the current draft overview."""
    complete_default = _count(payload.get("schema_version")) >= 3
    restored = []
    selected_tab = 0
    for raw in _stored_runs(payload):
        restored.append(_restore_run(raw, shipping_dates, complete_default))
        if selected_id == start_run_identity(raw):
            selected_tab = len(restored)
    return restored, selected_tab


def _lookup_name(
    invoice_id: str, service: InvoiceProcessingService, wix_client: WixOrdersClient
) -> str:
    try:
        summary = service.load_invoice_summary_by_id(invoice_id)
    except Exception as exc:  # noqa: BLE001 - keep other invoices recoverable
        logger.warning("Run customer lookup failed id=%s: %s", invoice_id, exc)
        return ""
    if summary is None:
        return ""
    name = _text(summary.contact_name)
    if not missing_customer_name(name) or not summary.order_reference:
        return name
    return _wix_name(wix_client, summary.order_reference)


def _wix_name(client: WixOrdersClient, reference: str) -> str:
    try:
        order = client.resolve_order_summary(reference)
        return _text(order.get("wix_customer_company") or order.get("wix_customer_name"))
    except Exception as exc:  # noqa: BLE001 - keep other invoices recoverable
        logger.warning("Wix customer lookup failed ref=%s: %s", reference, exc)
        return ""


def _matching_print_ids(run: dict[str, Any], count: int) -> list[str]:
    for key in ("invoice_print_ids", "label_print_ids"):
        ids = run.get(key)
        if isinstance(ids, list) and ids:
            return [str(item).strip() for item in ids] if len(ids) == count else []
    return []


@dataclass(frozen=True)
class _CustomerLookup:
    service: InvoiceProcessingService
    wix_client: WixOrdersClient
    ledger: dict[str, dict[str, str]]

    def name_for(self, invoice_id: str) -> str:
        name = _text(self.ledger.get(invoice_id, {}).get("customer_name"))
        if not missing_customer_name(name):
            return name
        return _lookup_name(invoice_id, self.service, self.wix_client)

    def fill_row(self, row: dict[str, Any], fallback_id: str) -> None:
        invoice_id = _text(row.get("invoice_id"))
        if not invoice_id and fallback_id:
            invoice_id = fallback_id
            row["invoice_id"] = invoice_id
        if not invoice_id or not missing_customer_name(row.get("name")):
            return
        name = self.name_for(invoice_id)
        if not missing_customer_name(name):
            row["name"] = name

    def enrich_run(self, run: object) -> object:
        if not isinstance(run, dict) or not isinstance(run.get("customers"), list):
            return run
        customers = run["customers"]
        ids = _matching_print_ids(run, len(customers))
        rows = [dict(row) if isinstance(row, dict) else row for row in customers]
        for position, row in enumerate(rows):
            if isinstance(row, dict):
                self.fill_row(row, ids[position] if ids else "")
        if rows == customers:
            return run
        return {**run, "customers": rows}


def enrich_run_history_customer_names(
    payload: dict[str, object],
    service: InvoiceProcessingService,
    wix_client: WixOrdersClient,
    ledger: dict[str, dict[str, str]],
) -> dict[str, object]:
    """Keep the original payload unless an invoice ID or a name was recovered."""
    runs = payload.get("runs")
    if not isinstance(runs, list):
        return payload
    lookup = _CustomerLookup(service, wix_client, ledger)
    updated = [lookup.enrich_run(run) for run in runs]
    if updated == runs:
        return payload
    return {**payload, "runs": updated, "_legacy_repaired": True}
