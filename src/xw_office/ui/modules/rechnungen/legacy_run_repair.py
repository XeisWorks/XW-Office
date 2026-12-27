"""Reconstruct legacy START data only from the invoices recorded in each run."""
from __future__ import annotations

from typing import Any

from xw_office.services.sevdesk.invoice_client import InvoiceSummary
from xw_office.services.wix.client import WixOrdersClient
from xw_office.ui.modules.rechnungen.open_invoice_overview import (
    OpenInvoiceOverview,
    _cached_order_customer_name,
)
from xw_office.ui.modules.rechnungen.print_run_history import print_work_payload


def history_items(value: object) -> list[Any]:
    return value if isinstance(value, list) else []


def invoice_ids(run: dict[str, Any], customers: list[Any]) -> list[str]:
    values = [row.get("invoice_id") for row in customers if isinstance(row, dict)]
    values.extend(history_items(run.get("invoice_print_ids")))
    values.extend(history_items(run.get("label_print_ids")))
    ids = (str(value).strip() for value in values if value is not None)
    return list(dict.fromkeys(filter(None, ids)))


def _customer_row(summary: InvoiceSummary, wix_client: WixOrdersClient) -> dict[str, str]:
    name = _cached_order_customer_name(wix_client, summary.order_reference)
    return {
        "invoice_id": str(summary.id),
        "date": summary.formatted_date_short,
        "name": name or summary.contact_name or "—",
        "gross": summary.formatted_brutto,
    }


def restore_customers(
    customers: list[Any], ids: list[str], summaries: list[InvoiceSummary], wix_client: WixOrdersClient
) -> list[Any]:
    rows = [row for row in customers if isinstance(row, dict)]
    by_id = {str(row["invoice_id"]): row for row in rows if row.get("invoice_id")}
    unmapped = [row for row in rows if not row.get("invoice_id")]
    if not by_id and len(unmapped) == len(ids):
        by_id = {key: {**row, "invoice_id": key} for key, row in zip(ids, unmapped)}
        unmapped = []
    for summary in summaries:
        key = str(summary.id)
        by_id[key] = {**_customer_row(summary, wix_client), **by_id.get(key, {})}
    return [*by_id.values(), *unmapped] if by_id else customers


def restore_products(run: dict[str, Any], overview: OpenInvoiceOverview) -> bool:
    if not overview.complete:
        return False
    has_saved_work = bool(history_items(run.get("print_products")))
    missing_physical_products = overview.physical and not overview.print_products
    if missing_physical_products and has_saved_work:
        return False
    snapshot = print_work_payload(overview)
    run["print_products"] = snapshot["print_products"]
    for field in ("buyer_notes", "unreleased_assignments"):
        if snapshot[field] and not history_items(run.get(field)):
            run[field] = snapshot[field]
    run["products_complete"] = True
    return True
