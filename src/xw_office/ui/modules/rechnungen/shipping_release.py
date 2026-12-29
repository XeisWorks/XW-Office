"""Recheck the invoice source before approving or using a replacement draft."""
from dataclasses import asdict
from typing import TYPE_CHECKING

from xw_office.repositories.plc_shipment import PlcShipmentRepository
from xw_office.repositories.shipping_adjustments import history
from xw_office.services.plc import reconciliation, shipment_documents
from xw_office.services.plc.packing_list import PackingListContext
from xw_office.ui.modules.rechnungen.shipping_context import DialogContext, load_context

if TYPE_CHECKING:
    from xw_office.ui.modules.rechnungen.plc_label_dialog import PlcLabelPrintDialog


def _identity(context: DialogContext) -> tuple[str, str, list[tuple[str, int, str]]]:
    return context.order_id, context.order_number, [
        (item.line_item_id, item.qty, item.sku) for item in context.items if not item.is_digital
    ]


def current_source(dialog: "PlcLabelPrintDialog") -> DialogContext:
    current = load_context(dialog._container, dialog._summary)
    if _identity(current) != _identity(dialog._context):
        raise ValueError("Auftragsherkunft oder Bestellmenge geändert · Rechnung neu öffnen")
    return current


def check_source(dialog: "PlcLabelPrintDialog") -> PlcShipmentRepository:
    current = current_source(dialog)
    if not current.can_release:
        raise ValueError("Auftragsherkunft unklar · Belege prüfen")
    store = dialog._context.partial_fulfillment_store
    if store is None:
        raise ValueError("Versandstand fehlt")
    store.check_history(current.order_number, current.order_id)
    repo = dialog._container.resolve(PlcShipmentRepository)
    summary = dialog._summary
    repo.check_identity(summary.id, summary.invoice_number, current.order_number)
    shipment_documents.check_archive(
        repo.ledger, repo.scope(summary.id), dialog._label_archive, current.order_number, summary.invoice_number
    )
    return repo


def check_draft(dialog: "PlcLabelPrintDialog", contexts: tuple[PackingListContext, ...]) -> None:
    if not dialog._release_id:
        return
    repo = check_source(dialog)
    scope = repo.scope(dialog._summary.id)
    packages = [[asdict(item) for item in context.items] for context in contexts]
    with repo.ledger.transaction(f"plc-invoice:{scope.tenant}:{scope.invoice_id}") as session:
        rows = history(session, scope, include_pending=True)
        reconciliation.check_release(session, scope, packages, rows)
