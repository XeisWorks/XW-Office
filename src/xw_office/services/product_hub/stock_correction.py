"""Confirmed physical corrections to MAIN, with optimistic checks and replay protection."""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass

from sqlalchemy.orm import Session, sessionmaker

from xw_office.models.product_hub import ProductVariant
from xw_office.models.product_hub_inventory import InventoryLocation, InventoryMovement, InventoryStock
from xw_office.repositories.product_hub_inventory import InventoryRepository
from xw_office.repositories.settings_kv import SettingKvRepository
from xw_office.services.product_hub.inventory_policy import RECOUNT_KEY, START_LOCK, opening_blocks, require_clear_variant
from xw_office.services.product_hub.inventory import InventoryV2Service, MovementResult
from xw_office.services.product_hub.invoice_inventory import InvoiceInventoryBookingService, InvoiceInventoryLine
from xw_office.services.product_hub.print_rules import Rule
from xw_office.services.product_hub.replenishment import receive_delivery, reverse_delivery


@dataclass(frozen=True)
class Correction:
    action: str
    quantity: int
    reference: str
    operation: uuid.UUID

    def delta(self, balance: int) -> int:
        minimum = 0 if self.action == "recount" else 1
        if self.quantity < minimum:
            raise ValueError("Menge prüfen")
        if self.action == "recount":
            return self.quantity - balance
        direction = {"damage": -1, "sample": -1, "receipt": 1, "return": 1}.get(self.action)
        if direction is None:
            raise ValueError("Korrekturgrund prüfen")
        return direction * self.quantity


def _lock_main(session: Session, repo: InventoryRepository, *, create: bool) -> InventoryLocation:
    location = repo.get_location_by_code("MAIN")
    if location is None and create:
        location = repo.get_or_create_location(code="MAIN", name="Hauptlager")
    if location is None:
        raise ValueError("Lagerausgabe prüfen")
    return session.get_one(InventoryLocation, location.id, with_for_update=True)


def correct(factory: sessionmaker[Session], row: Rule, action: Correction) -> int:
    if row.review or row.kind not in {"pod", "external_print"}:
        raise ValueError("Artikelart oder Bestand prüfen")
    delta = action.delta(row.balance)
    if action.action == "return":
        with SettingKvRepository(factory).advisory_lock(START_LOCK):
            return _return(factory, row, action)
    service = InventoryV2Service(factory)
    key = f"manual-stock:{action.operation}"
    with factory.begin() as session, SettingKvRepository(session).advisory_lock(START_LOCK):
        repo = InventoryRepository(session)
        location = _lock_main(session, repo, create=True)
        existing = repo.get_movement_by_idempotency_key(key)
        if existing:
            _check_replay(existing, row, action, delta)
            return existing.on_hand_after
        settings = SettingKvRepository(session)
        _check_current(session, settings, location.id, row)
        _record_recount(settings, row, action)
        if not delta:
            return row.balance
        reason = {"damage": "damage", "recount": "recount"}.get(action.action, "manual_adjustment")
        note = receive_delivery(settings, row.variant_id, delta) if action.action == "receipt" else ""
        result = service.record_movement(
            session=session, variant_id=row.variant_id, delta=delta, reason=reason,
            source=f"inventory.manual.{action.action}", idempotency_key=key,
            external_reference=action.reference.strip(), actor="Office-Bediener", note=note,
        )
        balance = _capture(session, result)
    return _finish(service, row, result, balance)


def _record_recount(settings: SettingKvRepository, row: Rule, action: Correction) -> None:
    if action.action == "recount":
        settings.mutate_value_json(RECOUNT_KEY, lambda raw: json.dumps({
            **json.loads(raw or "{}"), str(row.variant_id): str(action.operation),
        }))


def recent_movements(factory: sessionmaker[Session], row: Rule) -> list[InventoryMovement]:
    with factory() as session:
        repo = InventoryRepository(session)
        location = repo.get_location_by_code("MAIN")
        return repo.list_movements(row.variant_id, location.id, limit=20) if location else []


def undo(factory: sessionmaker[Session], row: Rule, movement_id: uuid.UUID) -> int:
    """Reverse a free correction once. Document bookings retain their own lifecycle."""
    service = InventoryV2Service(factory)
    key = f"manual-stock-reversal:{movement_id}"
    with factory.begin() as session, SettingKvRepository(session).advisory_lock(START_LOCK):
        repo = InventoryRepository(session)
        if row.review:
            raise ValueError("Lagerausgabe prüfen")
        location = _lock_main(session, repo, create=False)
        original = session.get_one(InventoryMovement, movement_id)
        _validate_reversal(original, row.variant_id, location.id)
        existing = repo.get_movement_by_idempotency_key(key)
        if existing:
            return existing.on_hand_after
        _check_current(session, SettingKvRepository(session), location.id, row)
        if original.source == "inventory.manual.receipt":
            reverse_delivery(SettingKvRepository(session), row.variant_id, original.note or "")
        result = service.record_movement(
            session=session, variant_id=row.variant_id, delta=-original.delta,
            reason="manual_adjustment", source="inventory.manual.reversal",
            idempotency_key=key, external_reference=str(movement_id), actor="Office-Bediener",
        )
        balance = _capture(session, result)
    return _finish(service, row, result, balance)


def _validate_reversal(original: InventoryMovement, variant_id: uuid.UUID, location_id: uuid.UUID) -> None:
    if (original.variant_id, original.location_id) != (variant_id, location_id):
        raise ValueError("Bewegung gehört zu einer anderen Ausgabe")
    if original.source not in {"inventory.manual.receipt", "inventory.manual.damage", "inventory.manual.sample"}:
        raise ValueError("Nur freie Korrekturen können zurückgenommen werden")


def _capture(session: Session, result: MovementResult) -> int:
    if result.alert_opened is not None:
        session.expunge(result.alert_opened)
    return result.movement.on_hand_after


def _finish(service: InventoryV2Service, row: Rule, result: MovementResult, balance: int) -> int:
    if result.alert_opened is not None:
        service._emit_flow_task_intent(result.alert_opened, row.variant_id)
    return balance


def _check_replay(existing: InventoryMovement, row: Rule, action: Correction, delta: int) -> None:
    expected = (row.variant_id, delta, f"inventory.manual.{action.action}", action.reference.strip() or None)
    if (existing.variant_id, existing.delta, existing.source, existing.external_reference) != expected:
        raise ValueError("Buchungsschlüssel bereits vergeben")


def _check_current(session: Session, settings: SettingKvRepository, location_id: uuid.UUID, row: Rule) -> None:
    variant = session.get_one(ProductVariant, row.variant_id, with_for_update=True)
    require_clear_variant(row.variant_id, opening_blocks(settings))
    stock = session.get(InventoryStock, (row.variant_id, location_id))
    balance = stock.on_hand if stock else 0
    if (variant.row_version, balance) != (row.version, row.balance):
        raise ValueError("Bestand oder Ausgabe geändert. Bitte neu laden.")
    if (variant.active, variant.stock_enabled, variant.sku) != (True, True, row.sku):
        raise ValueError("Ausgabe geändert. Bitte neu laden.")


def _return(factory: sessionmaker[Session], row: Rule, action: Correction) -> int:
    parts = action.reference.split("/")
    if len(parts) != 4 or not all(part.strip() for part in parts):
        raise ValueError("Retoure benötigt Rechnung/Position/Gutschrift/Position")
    invoice, position, credit, credit_line = (part.strip() for part in parts)
    booking = InvoiceInventoryBookingService(factory)
    booking.apply_credit_line(InvoiceInventoryLine(
        credit, credit_line, row.variant_id, action.quantity, movement_kind="return",
        original_document_id=invoice, original_position_key=position,
    ), source="inventory.manual.return")
    return InventoryV2Service(factory).variant_on_hand(row.variant_id)
