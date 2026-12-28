"""Generic read/poll adapter for final sevDesk invoices outside XW-Office."""
from __future__ import annotations

from dataclasses import dataclass, field
import datetime
from typing import Callable, Protocol

from xw_office.services.product_hub.invoice_inventory import InvoiceInventoryBookingService, InvoiceInventoryLine
from xw_office.repositories.product_hub_inventory import NegativeStockError
from xw_office.repositories.product_hub import ResolvedSku
from xw_office.services.product_hub.sevdesk_feed_validation import document_state, feed_quantity


class InvoiceReleaseProvider(Protocol):
    def list_final_invoices(self, *, since: datetime.date | None = None) -> list[dict[str, object]]: ...
    def list_invoice_positions(self, invoice_id: str) -> list[dict[str, object]]: ...


@dataclass
class InvoicePollResult:
    processed: int = 0
    already_applied: int = 0
    needs_review: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


class SevdeskInvoiceInventoryPoller:
    """Book only final, exact SKU/position invoice lines; never drafts."""

    def __init__(
        self,
        provider: InvoiceReleaseProvider,
        booking: InvoiceInventoryBookingService,
        on_applied: Callable[[InvoiceInventoryLine, object], object] | None = None,
        on_shortage: Callable[[InvoiceInventoryLine, Exception], object] | None = None,
    ) -> None:
        self._provider = provider
        self._booking = booking
        self._on_applied = on_applied
        self._on_shortage = on_shortage

    def poll(self, *, since: datetime.date | None = None) -> InvoicePollResult:
        result = InvoicePollResult()
        invoices = self._provider.list_final_invoices(since=since)
        bulk_positions = _bulk_positions(self._provider, invoices, "list_invoice_positions_bulk", "invoice")
        for invoice in invoices:
            if str(invoice.get("invoiceType") or "").strip().upper() == "MA":
                continue
            state = document_state(invoice)
            if state == "draft":
                continue
            invoice_id = str(invoice.get("id") or "").strip()
            if not invoice_id:
                result.needs_review.append("Rechnung ohne ID")
                continue
            if state != "final":
                result.needs_review.append(f"{invoice_id}: unbekannter oder nicht finaler Status")
                continue
            revision = str(invoice.get("updated") or invoice.get("version") or "").strip()
            positions = (
                bulk_positions.get(invoice_id, [])
                if bulk_positions is not None
                else self._provider.list_invoice_positions(invoice_id)
            )
            if not positions:
                result.needs_review.append(f"{invoice_id}: Belegpositionen fehlen")
                continue
            self._book_positions(invoice_id, revision, positions, result)
        return result

    def _book_positions(
        self, invoice_id: str, revision: str, positions: list[dict[str, object]], result: InvoicePollResult
    ) -> None:
        variants = self._booking.resolve_feed_skus([_sku(position) for position in positions])
        lines: dict[str, InvoiceInventoryLine] = {}
        for position in positions:
            try:
                line = _invoice_line(invoice_id, revision, position, variants)
            except ValueError as exc:
                result.needs_review.append(f"{invoice_id}: {exc}")
                continue
            if line is not None:
                lines[line.position_key] = line
        for line in lines.values():
            self._book(line, result)

    def _book(self, line: InvoiceInventoryLine, result: InvoicePollResult) -> None:
        try:
            applied = self._booking.apply_line(line, source="sevdesk.final_invoice_poll")
        except NegativeStockError as exc:
            self._shortage(line, exc, result)
            return
        except ValueError as exc:
            result.errors.append(f"{line.document_id}: {exc}")
            return
        if applied.status == "already_applied":
            result.already_applied += 1
        else:
            result.processed += 1
        if self._on_applied is not None:
            mirror = self._on_applied(line, applied)
            status = str(getattr(mirror, "status", ""))
            if status not in {"mirrored", "already_applied"}:
                result.needs_review.append(
                    f"{line.document_id}/{line.position_key}: Legacy-Mirror {status or 'unbekannt'} "
                    f"{getattr(mirror, 'detail', '')}".strip()
                )

    def _shortage(self, line: InvoiceInventoryLine, error: Exception, result: InvoicePollResult) -> None:
        reference = f"{line.document_id}/{line.position_key}"
        if self._on_shortage is not None:
            try:
                self._on_shortage(line, error)
            except Exception as exc:  # noqa: BLE001
                result.errors.append(f"{reference}: Unterdeckungs-Callback fehlgeschlagen: {exc}")
        result.needs_review.append(f"{reference}: Bestand reicht für externe Freigabe nicht aus: {error}")


def _invoice_line(
    invoice_id: str, revision: str, position: dict[str, object], variants: dict[str, ResolvedSku | None]
) -> InvoiceInventoryLine | None:
    if str(position.get("kind") or "product").strip().casefold() not in {"product", ""}:
        return None
    sku = _sku(position)
    if sku in variants and variants[sku] is None:
        return None
    quantity = feed_quantity(position)
    if quantity is None or quantity != quantity.to_integral_value():
        raise ValueError("ungültige/bruchteilige Positionsmenge")
    if not quantity:
        return None
    position_key = _position_key(position)
    if not sku or not position_key:
        raise ValueError("Position ohne stabile Positions-ID oder SKU")
    resolved = variants.get(sku)
    if resolved is None:
        raise ValueError(f"SKU {sku} nicht eindeutig physisch auflösbar")
    return InvoiceInventoryLine(invoice_id, position_key, resolved.variant.id, int(quantity), source_revision=revision)


def _sku(position: dict[str, object]) -> str:
    raw_part = position.get("part")
    part = raw_part if isinstance(raw_part, dict) else {}
    return str(
        position.get("sku")
        or position.get("partNumber")
        or part.get("partNumber")
        or part.get("number")
        or ""
    ).strip().upper()


def _position_key(position: dict[str, object]) -> str:
    return str(position.get("id") or "").strip()


def _bulk_positions(
    provider: object,
    documents: list[dict[str, object]],
    method_name: str,
    parent_key: str,
) -> dict[str, list[dict[str, object]]] | None:
    loader = getattr(provider, method_name, None)
    if not callable(loader):
        return None
    ids = [str(document.get("id") or "").strip() for document in documents]
    grouped: dict[str, list[dict[str, object]]] = {}
    for position in loader(ids):
        if not isinstance(position, dict):
            continue
        parent = position.get(parent_key)
        parent_id = str(parent.get("id") if isinstance(parent, dict) else parent or "").strip()
        if parent_id:
            grouped.setdefault(parent_id, []).append(dict(position))
    return grouped


__all__ = ["InvoicePollResult", "InvoiceReleaseProvider", "SevdeskInvoiceInventoryPoller"]
