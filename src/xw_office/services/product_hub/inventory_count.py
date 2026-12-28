"""Guided, idempotent physical inventory counting for the Product Hub."""
from __future__ import annotations

from dataclasses import dataclass
import datetime
import hashlib
import json
import uuid

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, sessionmaker

from xw_office.core.database import session_scope
from xw_office.models.product_hub import Product, ProductVariant
from xw_office.models.product_hub_inventory import InventoryStock, InventoryLocation, InventoryMovement
from xw_office.services.product_hub.inventory_opening import clear_recounted_conflicts
from xw_office.services.product_hub.inventory_policy import resolve_article_kind, OPENING_KEY, START_LOCK
from xw_office.models.inventory_count import InventoryCountLine, InventoryCountSession
from xw_office.repositories.product_hub_inventory import InventoryRepository
from xw_office.repositories.settings_kv import SettingKvRepository
from xw_office.services.product_hub.inventory import DEFAULT_LOCATION_CODE, InventoryV2Service
from xw_office.services.product_hub.sevdesk_feed_checkpoint import set_invoice_feed_start


@dataclass(frozen=True)
class InventoryCountLineView:
    id: uuid.UUID
    variant_id: uuid.UUID
    sku: str
    title: str
    location_code: str
    system_quantity: int
    counted_quantity: int | None
    difference: int | None
    status: str
    note: str
    movement_id: uuid.UUID | None


@dataclass(frozen=True)
class InventoryCountView:
    id: uuid.UUID
    status: str
    location_code: str
    started_at: datetime.datetime
    confirmed_at: datetime.datetime | None
    baseline_source_hash: str
    lines: list[InventoryCountLineView]


def _countable_variants(session: Session) -> list[tuple[ProductVariant, Product]]:
    candidates = session.execute(select(ProductVariant, Product).join(Product).where(
        ProductVariant.active.is_(True), ProductVariant.stock_enabled.is_(True), Product.active.is_(True),
        Product.product_type == "physical",
    ).order_by(ProductVariant.sku)).tuples()
    return [(variant, product) for variant, product in candidates if _countable(variant, product)]


def _countable(variant: ProductVariant, product: Product) -> bool:
    kind = resolve_article_kind(variant, product)
    return kind in ("pod", "external_print") and variant.sku.strip().upper() not in {"", "XW-010"}


def _check_identity(session: Session, location: InventoryLocation, line: InventoryCountLine) -> None:
    variant = session.get_one(ProductVariant, line.variant_id, with_for_update=True)
    product = session.get_one(Product, variant.product_id)
    if not all((variant.active, variant.stock_enabled, product.active, product.product_type == "physical",
                _countable(variant, product), variant.sku == line.sku, line.location_code == location.code)):
        raise ValueError(f"{line.sku}: Ausgabe geändert, bitte neu zählen")
    if line.counted_at is None:
        raise ValueError(f"{line.sku}: Zählung fehlt")


class InventoryCountService:
    """Create a frozen SKU count list and commit each confirmed difference once."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory
        self._inventory = InventoryV2Service(session_factory)
        self._repository = InventoryRepository(session_factory)
        self._settings = SettingKvRepository(session_factory)

    def start(self, *, location_code: str = DEFAULT_LOCATION_CODE) -> InventoryCountView:
        location = self._repository.get_or_create_location(code=location_code, name="Hauptlager")
        with session_scope(self._session_factory) as session:
            rows = _countable_variants(session)
            stocks = {s.variant_id: s for s in self._repository.list_stock_by_variants(
                [variant.id for variant, _ in rows], location.id
            )}
            count = InventoryCountSession(
                id=uuid.uuid4(), status="draft", location_code=location_code,
                started_at=datetime.datetime.now(datetime.timezone.utc),
            )
            session.add(count)
            session.flush()
            snapshot: list[dict[str, object]] = []
            for variant, product in rows:
                stock = stocks.get(variant.id)
                system_quantity = int(stock.on_hand if stock is not None else 0)
                title = str(variant.name or product.name or variant.sku)
                line = InventoryCountLine(
                    id=uuid.uuid4(), session_id=count.id, variant_id=variant.id,
                    location_code=location_code, sku=variant.sku, title=title,
                    system_quantity=system_quantity,
                )
                session.add(line)
                snapshot.append({"sku": variant.sku, "variant_id": str(variant.id), "system_quantity": system_quantity})
            count.baseline_source_hash = hashlib.sha256(
                json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode("utf-8")
            ).hexdigest()
            session.flush()
            count_id = count.id
        return self.get(count_id)

    def get(self, count_id: uuid.UUID) -> InventoryCountView:
        with session_scope(self._session_factory) as session:
            count = session.get(InventoryCountSession, count_id)
            if count is None:
                raise KeyError(f"Inventur {count_id} nicht gefunden")
            lines = list(
                session.scalars(
                    select(InventoryCountLine).where(InventoryCountLine.session_id == count_id).order_by(InventoryCountLine.sku)
                ).all()
            )
            return InventoryCountView(
                id=count.id, status=count.status, location_code=count.location_code,
                started_at=count.started_at, confirmed_at=count.confirmed_at,
                baseline_source_hash=count.baseline_source_hash,
                lines=[self._line_view(line) for line in lines],
            )

    def record_count(self, *, count_id: uuid.UUID, line_id: uuid.UUID, counted_quantity: int, note: str = "") -> InventoryCountLineView:
        if counted_quantity < 0:
            raise ValueError("Gezählte Menge darf nicht negativ sein")
        with session_scope(self._session_factory) as session:
            count = session.get(InventoryCountSession, count_id, with_for_update=True)
            line = session.get(InventoryCountLine, line_id, with_for_update=True)
            if count is None or line is None or line.session_id != count_id:
                raise KeyError("Inventurzeile nicht gefunden")
            if count.status != "draft":
                raise ValueError("Bestätigte Inventuren sind unveränderlich")
            line.counted_quantity = counted_quantity
            line.difference = counted_quantity - line.system_quantity
            line.status = "counted"
            line.note = note.strip()
            line.counted_at = _count_time(session)
            session.flush()
            return self._line_view(line)

    def confirm(self, *, count_id: uuid.UUID, actor: str = "") -> InventoryCountView:
        with session_scope(self._session_factory) as session:
            with SettingKvRepository(session).advisory_lock(START_LOCK):
                self._confirm(session, count_id, actor)
        return self.get(count_id)

    def _confirm(self, session: Session, count_id: uuid.UUID, actor: str) -> None:
        count = session.get_one(InventoryCountSession, count_id, with_for_update=True)
        if count.status != "draft":
            return
        lines = self._confirmed_lines(session, count_id)
        location = session.scalar(select(InventoryLocation).filter_by(code=count.location_code).with_for_update())
        if location is None:
            raise ValueError("Lager fehlt")
        for line in lines:
            self._apply_count_line(session, location, line, actor)
        confirmed_at = datetime.datetime.now(datetime.timezone.utc)
        settings = SettingKvRepository(session)
        if not settings.get_value_json(OPENING_KEY) and count.location_code == DEFAULT_LOCATION_CODE:
            set_invoice_feed_start(settings, first_eligible_date=confirmed_at.date() + datetime.timedelta(days=1))
        count.status = "confirmed"
        count.confirmed_at = confirmed_at
        count.counted_at = confirmed_at
        count.confirmed_by = actor
        session.flush()
        clear_recounted_conflicts(session, count_id)

    @staticmethod
    def _confirmed_lines(session: Session, count_id: uuid.UUID) -> list[InventoryCountLine]:
        lines = list(session.scalars(select(InventoryCountLine).filter_by(
            session_id=count_id
        ).order_by(InventoryCountLine.sku).with_for_update()))
        if not lines or any(line.counted_quantity is None for line in lines):
            raise ValueError("Alle Inventurzeilen müssen gezählt und geprüft sein")
        return lines

    def _apply_count_line(
        self, session: Session, location: InventoryLocation, db_line: InventoryCountLine, actor: str
    ) -> None:
        line = self._line_view(db_line)
        _check_identity(session, location, db_line)
        movement = session.scalar(select(InventoryMovement.id).where(
            InventoryMovement.variant_id == line.variant_id,
            InventoryMovement.location_id == location.id,
            or_(InventoryMovement.created_at >= db_line.counted_at,
                InventoryMovement.occurred_at >= db_line.counted_at),
        ).limit(1))
        if movement is not None:
            raise ValueError(f"{line.sku}: Bewegung seit Zählung, bitte neu zählen")
        stock = session.get(InventoryStock, (line.variant_id, location.id))
        delta = int(line.counted_quantity or 0) - (stock.on_hand if stock else 0)
        if delta:
            result = self._inventory.record_movement(
                session=session, variant_id=line.variant_id, delta=delta, reason="recount",
                source="guided_inventory", idempotency_key=f"inventory-count:{db_line.session_id}:{line.id}",
                location_code=location.code, external_reference=str(db_line.session_id),
                note=line.note or "Inventurabschluss", actor=actor,
            )
            db_line.movement_id = result.movement.id
        db_line.difference = delta
        db_line.status = "applied"

    @staticmethod
    def _line_view(line: InventoryCountLine) -> InventoryCountLineView:
        return InventoryCountLineView(
            id=line.id, variant_id=line.variant_id, sku=line.sku, title=line.title,
            location_code=line.location_code, system_quantity=line.system_quantity,
            counted_quantity=line.counted_quantity, difference=line.difference,
            status=line.status, note=line.note, movement_id=line.movement_id,
        )


def _count_time(session: Session) -> datetime.datetime:
    if session.get_bind().dialect.name == "postgresql":
        stamp = session.scalar(select(func.clock_timestamp()))
        if isinstance(stamp, datetime.datetime):
            return stamp
        raise ValueError("Datenbankzeit fehlt")
    return datetime.datetime.now(datetime.timezone.utc)


__all__ = ["InventoryCountLineView", "InventoryCountService", "InventoryCountView"]
