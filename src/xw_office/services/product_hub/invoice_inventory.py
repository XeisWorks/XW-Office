"""Idempotent inventory booking for finalized invoice document positions."""
from __future__ import annotations

from contextlib import nullcontext
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
import uuid
from typing import cast

from sqlalchemy import Table, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session, sessionmaker

from xw_office.core.database import session_scope
from xw_office.models.inventory_document_booking import InventoryDocumentBooking
from xw_office.models.product_hub import Product, ProductVariant
from xw_office.models.product_hub_inventory import InventoryAlert, InventoryMovement
from xw_office.repositories.product_hub import ProductHubRepository, ResolvedSku
from xw_office.repositories.product_hub_inventory import InventoryRepository
from xw_office.repositories.settings_kv import SettingKvRepository
from xw_office.services.product_hub.inventory_policy import (
    OPENING_KEY, excluded_from_stock, opening_blocks, require_clear_variant, resolve_article_kind,
)
from xw_office.services.product_hub.inventory import InventoryV2Service
from xw_office.services.invoice_processing.context import InvoiceWorkPosition


@dataclass(frozen=True)
class InvoiceInventoryLine:
    document_id: str
    position_key: str
    variant_id: uuid.UUID
    quantity: int
    movement_kind: str = "sale"
    source_revision: str = ""
    original_document_id: str = ""
    original_position_key: str = ""


@dataclass(frozen=True)
class InvoiceInventoryBookingResult:
    document_id: str
    position_key: str
    previous_quantity_applied: int
    requested_quantity_applied: int
    delta: int
    movement_id: uuid.UUID | None
    status: str


def _returned_units(session: Session, sale: InventoryDocumentBooking) -> int:
    total = session.scalar(select(func.sum(InventoryDocumentBooking.quantity_applied)).filter_by(
        original_document_id=sale.document_id, original_position_key=sale.position_key, movement_kind="return",
    ))
    return int(total or 0)


def _validate_reduction(session: Session, booking: InventoryDocumentBooking, quantity: int) -> None:
    if booking.movement_kind == "sale" and _returned_units(session, booking) > quantity:
        raise ValueError("Verkaufsmenge unterschreitet bereits gebuchte Retouren")


def _feed_variants(resolved: dict[str, ResolvedSku], internal: bool) -> dict[str, ResolvedSku | None]:
    result: dict[str, ResolvedSku | None] = {}
    for sku, match in resolved.items():
        variant, product = match.variant, match.product
        if sku == "XW-010" or match.matched_via != "sku":
            continue
        kind = resolve_article_kind(variant, product)
        if excluded_from_stock(variant, product, kind):
            result[sku] = None
        elif _bookable(match, kind, internal):
            result[sku] = match
    return result


def _bookable(match: ResolvedSku, kind: object, internal: bool) -> bool:
    if not match.variant.active or match.product.product_type != "physical":
        return False
    if not internal:
        return True
    return all((match.product.active, match.product.status == "live", kind in ("pod", "external_print")))


class InvoiceInventoryBookingService:
    """Translate final document quantities into exactly-once ledger movements."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory
        self._inventory = InventoryV2Service(session_factory)
        self._repository = InventoryRepository(session_factory)
        self._products = ProductHubRepository(session_factory)

    def apply_invoice_context(
        self,
        *,
        document_id: str,
        positions: Iterable[InvoiceWorkPosition],
        source: str = "sevdesk.invoice_release",
    ) -> list[InvoiceInventoryBookingResult]:
        """Book resolvable physical product positions from a normalized context.

        Digital, service, shipping, discount, and unknown positions are ignored by
        design.  A product-like position without an exact Hub SKU raises so a final
        invoice cannot silently disappear from inventory accounting.
        """
        results: list[InvoiceInventoryBookingResult] = []
        lines = self._resolve_invoice_lines(positions, require_identity=True)
        if len({key for _, _, key in lines}) != len(lines):
            raise ValueError("Doppelte Rechnungsposition")
        alerts: list[InventoryAlert] = []
        with session_scope(self._session_factory) as session:
            for resolved, quantity, position_key in sorted(lines, key=lambda line: line[2]):
                line = InvoiceInventoryLine(document_id, position_key, resolved.variant.id, quantity)
                results.append(self.apply_line(line, source=source, _session=session, _deferred_alerts=alerts))
        for alert in alerts:
            self._inventory._emit_flow_task_intent(alert, alert.variant_id)
        return results

    def validate_invoice_context(self, positions: Iterable[InvoiceWorkPosition]) -> None:
        """Resolve positions and reject physical undercoverage before finalization.

        External sevDesk releases are handled by the polling path and become a
        durable shortage conflict when the Legacy mirror cannot cover them.  The
        desktop path has a stronger guarantee: it must surface the shortage before
        sending the final invoice so the operator can print/replenish first.
        """
        resolved_lines = self._resolve_invoice_lines(positions)
        blocked = opening_blocks(SettingKvRepository(self._session_factory))
        location = self._repository.get_location_by_code("MAIN")
        shortages: list[str] = []
        totals: Counter[uuid.UUID] = Counter()
        variants = {}
        for resolved, quantity, _position_key in resolved_lines:
            totals[resolved.variant.id] += quantity
            variants[resolved.variant.id] = resolved.variant
        for variant_id, required in totals.items():
            require_clear_variant(variant_id, blocked)
            stock = (
                self._repository.get_stock(variant_id, location.id)
                if location is not None
                else None
            )
            available = stock.on_hand - stock.reserved if stock is not None else 0
            if required > available:
                shortages.append(
                    f"{variants[variant_id].sku}: erforderlich {required}, verfügbar {available}"
                )
        if shortages:
            raise ValueError(
                "Physischer Bestand reicht vor Rechnungsfreigabe nicht aus: "
                + "; ".join(shortages)
            )

    def resolve_physical_sku(self, sku: str) -> ResolvedSku | None:
        """Expose exact SKU resolution to conservative external feed adapters."""
        return self.resolve_feed_skus([sku]).get(sku.strip().upper())

    def filter_stock_requirements(self, requirements: dict[str, dict[str, int]]) -> dict[str, dict[str, int]]:
        """Only remove known non-stock items. Unresolved SKUs must reach preflight."""
        skus = {sku for items in requirements.values() for sku in items}
        if not skus:
            return requirements
        resolved = self.resolve_feed_skus(sorted(skus))
        excluded = {sku for sku, match in resolved.items() if match is None}
        return {
            invoice: {sku: qty for sku, qty in items.items() if sku.strip().upper() not in excluded}
            for invoice, items in requirements.items()
        }

    def resolve_feed_skus(self, skus: list[str]) -> dict[str, ResolvedSku | None]:
        """A known non-stock position is distinct from an unknown or ambiguous SKU."""
        resolved = self._products.resolve_skus(skus)
        internal = bool(SettingKvRepository(self._session_factory).get_value_json(OPENING_KEY))
        return _feed_variants(resolved, internal)

    def booked_pack_rows(self, invoice_ids: list[str]) -> list[dict[str, object]]:
        """Freeze only posted sales. A print intention cannot prove production."""
        with self._session_factory() as session:
            records = session.execute(
                select(InventoryDocumentBooking, ProductVariant, Product)
                .join(ProductVariant, ProductVariant.id == InventoryDocumentBooking.variant_id)
                .join(Product, Product.id == ProductVariant.product_id)
                .where(
                    InventoryDocumentBooking.document_id.in_(invoice_ids),
                    InventoryDocumentBooking.movement_kind == "sale",
                    InventoryDocumentBooking.quantity_applied < 0,
                )
                .order_by(ProductVariant.sku, InventoryDocumentBooking.document_id)
            )
            rows: dict[uuid.UUID, dict[str, object]] = {}
            for booking, variant, product in records:
                row = rows.setdefault(variant.id, {
                    "sku": variant.sku, "title": variant.name or product.name,
                    "shelf": str(variant.attributes.get("shelf") or ""),
                    "ordered": 0, "invoices": {},
                })
                quantity = -booking.quantity_applied
                row["ordered"] = cast(int, row["ordered"]) + quantity
                invoices = cast(dict[str, int], row["invoices"])
                invoices[booking.document_id] = invoices.get(booking.document_id, 0) + quantity
            return sorted(rows.values(), key=lambda row: (str(row["shelf"]), str(row["sku"])))

    def sku_for_variant(self, variant_id: uuid.UUID) -> str:
        """Return the canonical SKU for an already-resolved booking variant."""
        variant = self._products.get_variant(variant_id)
        return str(variant.sku if variant is not None else "").strip().upper()

    def _resolve_invoice_lines(
        self, positions: Iterable[InvoiceWorkPosition], *, require_identity: bool = False
    ) -> list[tuple[ResolvedSku, int, str]]:
        unresolved: list[str] = []
        resolved_lines: list[tuple[ResolvedSku, int, str]] = []
        products = [p for p in positions if p.kind == "product" and (p.quantity_int or not p.quantity_is_integer)]
        skus = [p.sku.strip().upper() for p in products]
        variants = self.resolve_feed_skus(skus)
        for position, sku in zip(products, skus, strict=True):
            if sku not in variants:
                unresolved.append(sku or "<ohne SKU>")
                continue
            resolved = variants[sku]
            if resolved is None:
                continue
            if not position.quantity_is_integer:
                raise ValueError("Physische Rechnungsposition enthält eine Bruchmenge")
            if require_identity and position.synthetic_source_id:
                raise ValueError("Finale Rechnung ohne stabile Positions-ID")
            resolved_lines.append((resolved, position.quantity_int, position.source_id.strip()))
        if unresolved:
            raise ValueError(
                "Physische Rechnungspositionen ohne eindeutige Product-Hub-Variante: "
                + ", ".join(sorted(set(unresolved)))
            )
        return resolved_lines

    def apply_credit_line(
        self,
        line: InvoiceInventoryLine,
        *,
        source: str = "sevdesk.credit_note",
    ) -> InvoiceInventoryBookingResult:
        """Apply an unambiguous credit against an existing sale booking."""
        if line.movement_kind != "return":
            raise ValueError("apply_credit_line benötigt movement_kind='return'")
        original_document_id = str(line.original_document_id or "").strip()
        original_position_key = str(line.original_position_key or "").strip()
        if not original_document_id or not original_position_key:
            raise ValueError("Gutschrift benötigt einen eindeutigen Ursprungsbeleg und Positionsschlüssel")
        if line.quantity < 0:
            raise ValueError("quantity must not be negative")
        deferred_alerts: list[InventoryAlert] = []
        with session_scope(self._session_factory) as session:
            self._validate_credit(session, line, original_document_id, original_position_key)
            result = self.apply_line(
                line,
                source=source,
                _session=session,
                _deferred_alerts=deferred_alerts,
            )
        for alert in deferred_alerts:
            self._inventory._emit_flow_task_intent(alert, line.variant_id)
        return result

    @staticmethod
    def _validate_credit(session: Session, line: InvoiceInventoryLine, document_id: str, position_key: str) -> None:
        sale = session.scalar(select(InventoryDocumentBooking).filter_by(
            document_id=document_id, position_key=position_key, movement_kind="sale",
        ).with_for_update())
        if sale is None or sale.quantity_applied >= 0:
            raise ValueError("No booked sale position exists for this credit")
        if sale.variant_id != line.variant_id:
            raise ValueError("Retoure gehört zu einer anderen Ausgabe")
        existing = session.scalar(select(InventoryDocumentBooking).filter_by(
            document_id=line.document_id, position_key=line.position_key, movement_kind="return",
        ).with_for_update())
        already_returned = 0
        if existing is not None:
            if (existing.original_document_id, existing.original_position_key) != (document_id, position_key):
                raise ValueError("Gutschrift gehört zu einer anderen Ursprungsposition")
            already_returned = existing.quantity_applied
        other_returned = max(0, _returned_units(session, sale) - already_returned)
        max_return = max(0, -sale.quantity_applied - other_returned)
        if line.quantity > max_return:
            raise ValueError(f"Credit quantity {line.quantity} exceeds remaining returnable quantity {max_return}")

    def apply_line(
        self,
        line: InvoiceInventoryLine,
        *,
        source: str = "sevdesk.invoice_release",
        _session: Session | None = None,
        _deferred_alerts: list[InventoryAlert] | None = None,
    ) -> InvoiceInventoryBookingResult:
        document_id = str(line.document_id or "").strip()
        position_key = str(line.position_key or "").strip()
        if not document_id or not position_key:
            raise ValueError("document_id und position_key sind erforderlich")
        if line.quantity < 0:
            raise ValueError("quantity darf nicht negativ sein")
        if line.movement_kind not in {"sale", "return"}:
            raise ValueError("movement_kind muss sale oder return sein")
        signed_target = -line.quantity if line.movement_kind == "sale" else line.quantity
        opened_alert = None
        scope = session_scope(self._session_factory) if _session is None else nullcontext(_session)
        with scope as session:
            identity = {
                "document_id": document_id,
                "position_key": position_key,
                "movement_kind": line.movement_kind,
            }
            self._ensure_booking_row(session, identity, line)
            booking = session.execute(
                select(InventoryDocumentBooking)
                .filter_by(**identity)
                .with_for_update()
            ).scalar_one()
            previous = booking.quantity_applied
            self._check_booking_identity(session, booking, line.variant_id)
            delta = signed_target - previous
            if delta > 0:
                _validate_reduction(session, booking, line.quantity)
            movement_id = None
            if delta:
                require_clear_variant(line.variant_id, opening_blocks(SettingKvRepository(session)))
                revision = self._next_transition_revision(booking.last_idempotency_key)
                key = (
                    f"invoice-line:{document_id}:{position_key}:"
                    f"{line.movement_kind}:revision:{revision}"
                )
                movement = self._inventory.record_movement(
                    variant_id=line.variant_id,
                    delta=delta,
                    reason=line.movement_kind,
                    source=source,
                    idempotency_key=key,
                    external_reference=f"{document_id}:{position_key}",
                    note="finalized document position",
                    session=session,
                )
                movement_id = movement.movement.id
                booking.variant_id = line.variant_id
                booking.quantity_applied = signed_target
                booking.source_revision = line.source_revision
                booking.last_idempotency_key = key
                booking.original_document_id = line.original_document_id
                booking.original_position_key = line.original_position_key
                opened_alert = movement.alert_opened
                status = "applied"
            else:
                status = "already_applied"
        if opened_alert is not None and _deferred_alerts is not None:
            _deferred_alerts.append(opened_alert)
        elif opened_alert is not None and _session is None:
            self._inventory._emit_flow_task_intent(opened_alert, line.variant_id)
        return InvoiceInventoryBookingResult(
            document_id=document_id,
            position_key=position_key,
            previous_quantity_applied=previous,
            requested_quantity_applied=signed_target,
            delta=delta,
            movement_id=movement_id,
            status=status,
        )

    @staticmethod
    def _check_booking_identity(
        session: Session, booking: InventoryDocumentBooking, variant_id: uuid.UUID
    ) -> None:
        if booking.variant_id != variant_id:
            raise ValueError("Variante der gebuchten Position hat sich geändert")
        if booking.movement_kind != "sale" or booking.last_idempotency_key:
            return
        legacy = session.scalar(select(InventoryMovement.id).where(
            InventoryMovement.variant_id == variant_id,
            InventoryMovement.external_reference == f"invoice:{booking.document_id}",
            InventoryMovement.source == "inventory.master.start_invoice",
        ).limit(1))
        if legacy is not None:
            raise ValueError("Historische START-Buchung vorhanden, Positionen abgleichen")

    @staticmethod
    def _next_transition_revision(last_key: str) -> int:
        marker = ":revision:"
        if marker not in last_key:
            return 1
        try:
            return int(last_key.rsplit(marker, 1)[1]) + 1
        except ValueError:
            return 1

    @staticmethod
    def _ensure_booking_row(
        session: Session, identity: dict[str, str], line: InvoiceInventoryLine
    ) -> None:
        """Create the row before locking it so first-booking races serialize."""
        table = cast(Table, InventoryDocumentBooking.__table__)
        values = {
            **identity,
            "id": uuid.uuid4(),
            "variant_id": line.variant_id,
            "quantity_applied": 0,
            "source_revision": "",
            "last_idempotency_key": "",
            "original_document_id": line.original_document_id,
            "original_position_key": line.original_position_key,
        }
        dialect = session.get_bind().dialect.name
        if dialect == "postgresql":
            session.execute(pg_insert(table).values(**values).on_conflict_do_nothing(
                constraint="uq_inventory_document_booking_position"
            ))
        elif dialect == "sqlite":
            session.execute(sqlite_insert(table).values(**values).on_conflict_do_nothing(
                index_elements=["document_id", "position_key", "movement_kind"]
            ))
        else:
            found = session.execute(select(InventoryDocumentBooking.id).filter_by(**identity)).first()
            if found is None:
                session.add(InventoryDocumentBooking(**values))
                session.flush()

__all__ = [
    "InvoiceInventoryBookingResult",
    "InvoiceInventoryBookingService",
    "InvoiceInventoryLine",
]
