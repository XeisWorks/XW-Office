"""Internal delivery notes for MAIN. A note never changes stock or places an order."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import json
import uuid

from sqlalchemy.orm import Session, sessionmaker

from xw_office.models.product_hub import Product, ProductVariant
from xw_office.models.product_hub_inventory import InventoryAlert, InventoryStock
from xw_office.repositories.settings_kv import SettingKvRepository
from xw_office.services.product_hub.inventory_policy import resolve_article_kind, START_LOCK, opening_blocks, require_clear_variant

INCOMING_KEY = "product_hub.incoming.main.v1"


@dataclass(frozen=True)
class Delivery:
    quantity: int
    expected: str


def deliveries(settings: SettingKvRepository) -> dict[str, Delivery]:
    raw = json.loads(settings.get_value_json(INCOMING_KEY) or "{}")
    return {key: Delivery(**value) for key, value in raw.items()}


def _save(settings: SettingKvRepository, current: dict[str, Delivery]) -> None:
    settings.set_value_json(INCOMING_KEY, json.dumps({key: value.__dict__ for key, value in current.items()}))


def _validate_alert(session: Session, alert_id: uuid.UUID) -> InventoryAlert:
    alert = session.get_one(InventoryAlert, alert_id, with_for_update=True)
    if alert.status != "open":
        raise ValueError("Alarm bereits erledigt")
    variant = session.get_one(ProductVariant, alert.variant_id)
    product = session.get_one(Product, variant.product_id)
    kind = resolve_article_kind(variant, product)
    if kind != "external_print" or not variant.stock_enabled:
        raise ValueError("Nur für Druckereiware")
    require_clear_variant(variant.id, opening_blocks(SettingKvRepository(session)))
    return alert


def note_delivery(
    factory: sessionmaker[Session], alert_id: uuid.UUID, delivery: Delivery, *, expected_free: int,
) -> None:
    if delivery.quantity < 1:
        raise ValueError("Bestellmenge prüfen")
    if delivery.expected:
        date.fromisoformat(delivery.expected)
    with factory.begin() as session:
        settings = SettingKvRepository(session)
        with settings.advisory_lock(START_LOCK):
            alert = _validate_alert(session, alert_id)
            stock = session.get_one(InventoryStock, (alert.variant_id, alert.location_id))
            if stock.available != expected_free:
                raise ValueError("Bestand geändert. Bitte neu laden.")
            current = deliveries(settings)
            key = str(alert.variant_id)
            if key in current:
                raise ValueError("Lieferung bereits vorgemerkt")
            current[key] = delivery
            _save(settings, current)


def receive_delivery(settings: SettingKvRepository, variant_id: uuid.UUID, quantity: int) -> str:
    """Consume only the confirmed receipt in the caller's ledger transaction."""
    current = deliveries(settings)
    key = str(variant_id)
    note = current.get(key)
    if note is None:
        return ""
    applied = min(note.quantity, quantity)
    if applied == note.quantity:
        del current[key]
    else:
        current[key] = Delivery(note.quantity - applied, note.expected)
    _save(settings, current)
    return json.dumps({"received": applied, "expected": note.expected})


def reverse_delivery(settings: SettingKvRepository, variant_id: uuid.UUID, receipt: str) -> None:
    if not receipt:
        return
    data = json.loads(receipt)
    current = deliveries(settings)
    key = str(variant_id)
    note = current.get(key, Delivery(0, data["expected"]))
    if note.expected != data["expected"]:
        raise ValueError("Neue Lieferung vorgemerkt. Wareneingang manuell abgleichen.")
    current[key] = Delivery(note.quantity + data["received"], note.expected)
    _save(settings, current)
