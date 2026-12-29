"""Load one invoice source without mixing Wix and sevDesk positions."""
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from xw_office.core.container import Container
from xw_office.repositories.settings_kv import SettingKvRepository
from xw_office.services.invoice_processing.context import InvoiceWorkContext
from xw_office.services.invoice_processing.service import InvoiceProcessingService
from xw_office.services.plc.partial_fulfillment import PartialFulfillmentStore
from xw_office.services.sevdesk.invoice_client import InvoiceSummary
from xw_office.services.wix.client import WixOrderItem, WixOrdersClient


@dataclass
class DialogContext:
    order_number: str
    address_lines: list[str]
    weight_kg: float
    items: list[WixOrderItem]
    email: str = ""
    source: str = "wix"
    open_quantities: list[int] | None = None
    blocked: str = ""
    can_release: bool = False
    order_id: str = ""
    delivery_index: int = 1
    bonus_limit: int | None = None
    partial_fulfillment_store: PartialFulfillmentStore | None = None

    def order_identity(self) -> tuple[str, str, str, list[tuple[str, int, str, str, tuple[str, ...]]]]:
        source = "wix" if self.source == "cache" else self.source
        lines = [
            (item.line_item_id, item.qty, item.sku, item.name, tuple(item.custom_piece_titles))
            for item in self.items if not item.is_digital
        ]
        return source, self.order_id, self.order_number, lines


def load_context(container: Container, summary: InvoiceSummary) -> DialogContext:
    try:
        settings = container.resolve(SettingKvRepository)
    except KeyError:
        settings = None
    store = PartialFulfillmentStore(
        Path(__file__).resolve().parents[4] / "state" / "plc_partial_fulfillments.json", settings
    )
    ref = summary.order_reference.strip()
    context = wix_context(container.resolve(WixOrdersClient), ref) if ref else sevdesk_context(container, summary)
    if ref and context.source in {"cache", "wix"}:
        expected = summary.wix_order_number() or ref
        if expected not in (context.order_number, context.order_id):
            context = DialogContext(ref, [], 0, [], source=context.source,
                                    blocked="Bestellreferenz stimmt nicht überein · Belege prüfen")
    context.partial_fulfillment_store = store
    return context


def _mapping(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def wix_context(wix: WixOrdersClient, ref: str) -> DialogContext:
    if not wix.has_credentials():
        return DialogContext("", [], 0, [], source="none")
    cache = getattr(wix, "get_cached_plc_order_context", None)
    cached = cache(ref) if callable(cache) else None
    if isinstance(cached, dict):
        meta = _mapping(cached.get("meta"))
        shipping = _mapping(cached.get("shipping"))
        items = cached.get("items")
        return _wix_result(meta, shipping, items if isinstance(items, list) else [], "cache")
    meta = _mapping(wix.resolve_order_summary(ref))
    shipping = _mapping(wix.resolve_plc_shipping_context(ref))
    context = _wix_result(meta, shipping, wix.fetch_order_line_items(ref), "wix")
    if not context.address_lines:
        context.address_lines = wix.resolve_order_address_lines(ref)
    return context


def _wix_result(meta: dict[str, Any], shipping: dict[str, Any], items: list[WixOrderItem], source: str) -> DialogContext:
    number = str(meta.get("wix_order_number") or "").strip()
    order_id = str(meta.get("wix_order_id") or "")
    status = str(meta.get("wix_fulfillment_status") or "").upper()
    blocked = ""
    can_release = status in {"NOT_FULFILLED", "UNFULFILLED", "FULFILLED", "PARTIALLY_FULFILLED"}
    if status not in {"NOT_FULFILLED", "UNFULFILLED"} or not order_id:
        blocked = "Historie lückenhaft · Wix-Status prüfen · Belege prüfen"
    if number and shipping.get("order_number") and str(shipping["order_number"]) != number:
        blocked = "Widersprüchliche Bestellnummern"
        can_release = False
    address = str(meta.get("wix_shipping_address") or "")
    return DialogContext(
        number, [line.strip() for line in address.splitlines() if line.strip()], 0,
        [item.model_copy(deep=True) for item in items],
        email=str(shipping.get("email") or "").strip(), source=source, blocked=blocked, order_id=order_id,
        can_release=can_release and bool(number and order_id),
    )


def sevdesk_context(container: Container, summary: InvoiceSummary) -> DialogContext:
    try:
        service = container.resolve(InvoiceProcessingService)
    except (KeyError, TypeError):
        return DialogContext("", [], 0, [], source="none")
    work = service.load_invoice_work_context(summary, load_positions=True)
    if not isinstance(work, InvoiceWorkContext) or work.positions_error or not work.positions_loaded:
        return DialogContext("", [], 0, [], source="none")
    number = summary.invoice_number.strip() or f"SEVDESK-{summary.id.strip()}"
    result = DialogContext(number, list(work.shipping_address_lines), 0, [], email=work.customer_email.strip(),
                           source="sevdesk", order_id=summary.id)
    for position in work.positions:
        if position.kind != "product" or position.quantity <= 0:
            continue
        if position.synthetic_source_id or not position.quantity_is_integer:
            result.blocked = "Rechnungsposition prüfen · Zeilen-ID oder Stückzahl unklar"
        result.items.append(WixOrderItem(
            line_item_id=position.source_id, sku=position.sku, name=position.name or position.description,
            qty=position.quantity_int, note=position.description, unit_price_gross=float(position.unit_value or 0),
            currency=position.currency or "EUR", unit_weight_kg=float(position.unit_weight_kg or 0), is_digital=False,
        ))
    result.can_release = not result.blocked
    return result
