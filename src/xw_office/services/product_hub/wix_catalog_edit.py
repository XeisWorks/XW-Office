"""Wix-led revision-bound editing with durable, replay-safe operation records.

The confirmed catalog copy changes only after provider readback. The outbox
carries the exact approved payload, never a generic 'sync this product' signal.
"""
from __future__ import annotations

import hashlib
import html
import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from xw_office.core.database import session_scope
from xw_office.models.product_hub import Product
from xw_office.models.product_hub_sync import OutboxEvent
from xw_office.repositories.product_hub import OptimisticLockError, ProductHubRepository
from xw_office.repositories.product_hub_sync import SyncRepository, append_outbox_event
from xw_office.services.product_hub.outbox_worker import DEFAULT_MAX_ATTEMPTS
from xw_office.services.wix.identifiers import canonical_wix_id
from xw_office.services.wix.product_details_client import CatalogVersion, WixProductDetailsClient

EVENT_TYPE = "wix.catalog_edit_requested"
SHOP_FIELDS = frozenset({"name", "description", "visible"})


class WixEditConflict(RuntimeError):
    """The approved Wix source changed before application."""


class _PlainHTML(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag in {"p", "div", "li", "br"}:
            self.parts.append("\n")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "br":
            self.parts.append("\n")


def plain_description(raw: dict[str, Any]) -> str | None:
    plain = raw.get("plainDescription")
    if isinstance(plain, str):
        return plain
    value = raw.get("description")
    if isinstance(value, str):
        parser = _PlainHTML()
        parser.feed(value)
        return "".join(parser.parts).strip()
    return None


def catalog_values(raw: dict[str, Any]) -> dict[str, str | bool]:
    result: dict[str, str | bool] = {}
    if isinstance(raw.get("name"), str):
        result["name"] = raw["name"]
    description = plain_description(raw)
    if description is not None:
        result["description"] = description
    if isinstance(raw.get("visible"), bool):
        result["visible"] = raw["visible"]
    return result


def _digest(data: object) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def _token(external_id: str, raw: dict[str, Any], version: CatalogVersion) -> str:
    return _digest({
        "id": external_id, "version": version.value, "revision": raw.get("revision"),
        "name": raw.get("name"), "description": raw.get("description"),
        "plainDescription": raw.get("plainDescription"), "visible": raw.get("visible"),
    })


def _rich_text(text: str) -> dict[str, object]:
    return {
        "nodes": [
            {
                "type": "PARAGRAPH", "id": str(uuid.uuid4()),
                "nodes": [{"type": "TEXT", "textData": {"text": line}}],
                "paragraphData": {"textStyle": {"textAlignment": "AUTO"}},
            }
            for line in text.split("\n")
        ],
        "metadata": {"version": 1, "id": str(uuid.uuid4())},
    }


def _same(field: str, desired: object, actual: object) -> bool:
    # Do not case-fold product titles, remove print markers or ignore case.
    if field == "description" and isinstance(desired, str) and isinstance(actual, str):
        return desired.replace("\r\n", "\n").strip() == actual.replace("\r\n", "\n").strip()
    return desired == actual


@dataclass(frozen=True)
class WixEditPreview:
    external_id: str
    row_version: int
    base_token: str
    revision: str
    catalog_version: str
    values: dict[str, str | bool]
    can_write: bool
    pending: dict[str, object] | None


class WixCatalogEditService:
    def __init__(
        self, factory: sessionmaker[Session], *, wix: WixProductDetailsClient,
        write_enabled: Callable[[], bool],
    ) -> None:
        self._factory = factory
        self._repo = ProductHubRepository(factory)
        self._sync = SyncRepository(factory)
        self._wix = wix
        self._write_enabled = write_enabled

    def _source(self, product_id: uuid.UUID) -> tuple[Product, str, CatalogVersion, dict[str, Any]]:
        product = self._repo.get_product(product_id)
        if product is None:
            raise KeyError("Product not found")
        mappings = self._repo.list_channel_mappings(entity_type="product", internal_entity_id=product_id)
        parents = {canonical_wix_id(m.external_id) for m in mappings if m.channel == "wix"}
        if len(parents) != 1:
            raise KeyError("Product has no unique Wix parent")
        external_id = next(iter(parents))
        if not external_id:
            raise ValueError("Invalid Wix parent")
        for variant in self._repo.list_variants(product_id):
            if any(
                m.channel == "wix" and canonical_wix_id(m.external_parent_id) != external_id
                for m in self._repo.list_channel_mappings(entity_type="variant", internal_entity_id=variant.id)
            ):
                raise ValueError("Grouped Hub product contains different Wix parents; review mapping first")
        version = self._wix.detect_catalog_version()
        if version not in {CatalogVersion.V1, CatalogVersion.V3}:
            raise RuntimeError("Wix catalog version unavailable")
        raw = self._wix.get_product_raw(external_id)
        if raw is None or canonical_wix_id(raw.get("id")) != external_id:
            raise RuntimeError("Wix product readback unavailable")
        if version == CatalogVersion.V3 and not raw.get("revision"):
            raise RuntimeError("Wix revision unavailable")
        return product, external_id, version, raw

    def preview(self, product_id: uuid.UUID) -> WixEditPreview:
        product, external_id, version, raw = self._source(product_id)
        pending = self.operation(product_id)
        return WixEditPreview(
            external_id, product.row_version, _token(external_id, raw, version),
            str(raw.get("revision") or ""), version.value, catalog_values(raw),
            self._write_enabled(), pending if isinstance(pending, dict) else None,
        )

    def submit(
        self, product_id: uuid.UUID, *, expected_row_version: int, base_token: str,
        changes: dict[str, object], bullet_points: list[str] | None = None,
    ) -> uuid.UUID:
        if not self._write_enabled():
            raise RuntimeError("Wix catalog writes disabled")
        if not changes or not set(changes) <= SHOP_FIELDS:
            raise ValueError("Only reviewed catalog fields are allowed")
        for field, value in changes.items():
            if field == "visible":
                if not isinstance(value, bool):
                    raise ValueError("Visibility must be boolean")
            elif not isinstance(value, str) or (field == "name" and not value.strip()):
                raise ValueError("Invalid text field")
        if bullet_points is not None and ("description" not in changes or len(bullet_points) > 5):
            raise ValueError("Invalid reviewed bullet points")
        preview = self.preview(product_id)
        if preview.row_version != expected_row_version:
            raise OptimisticLockError("Product changed")
        if preview.base_token != base_token or not set(changes) <= set(preview.values):
            raise WixEditConflict("Wix changed or a field is unavailable; review again")
        with session_scope(self._factory) as session:
            product = session.get(Product, product_id)
            if product is None or product.row_version != expected_row_version:
                raise OptimisticLockError("Product changed")
            pending = product.attributes.get("wix_edit")
            if isinstance(pending, dict) and pending.get("state") in {"queued", "dispatching", "needs_review"}:
                raise WixEditConflict("A Wix edit is already pending")
            event = append_outbox_event(
                session, aggregate_type="product", aggregate_id=product_id, event_type=EVENT_TYPE,
                payload={
                    "external_id": preview.external_id, "base_token": base_token,
                    "base_values": preview.values, "changes": changes, "bullet_points": bullet_points,
                    "dispatch_started": False,
                },
            )
            attributes = {**product.attributes, "wix_edit": {
                "event_id": str(event.id), "state": "queued", "changes": changes,
            }}
            claimed = session.scalar(update(Product).where(
                Product.id == product_id, Product.row_version == expected_row_version,
            ).values(attributes=attributes, row_version=expected_row_version + 1).returning(Product.id))
            if claimed is None:
                raise OptimisticLockError("Product changed")
            return event.id

    def operation(self, product_id: uuid.UUID) -> dict[str, object] | None:
        product = self._repo.get_product(product_id)
        value = product.attributes.get("wix_edit") if product else None
        if not isinstance(value, dict):
            return None
        state = dict(value)
        if state.get("state") in {"queued", "dispatching"}:
            event = self._sync.get_outbox_event(uuid.UUID(str(state["event_id"])))
            if event is not None and event.attempts >= DEFAULT_MAX_ATTEMPTS:
                state["state"] = "needs_review"
                state["message"] = "Wix request exhausted retries; verify before continuing"
        return state

    def recheck(self, product_id: uuid.UUID) -> dict[str, object] | None:
        pending = self.operation(product_id)
        if not pending or pending.get("state") not in {"needs_review", "conflict", "dispatching"}:
            return pending
        event = self._sync.get_outbox_event(uuid.UUID(str(pending["event_id"])))
        if event is None:
            return pending
        if event.attempts >= DEFAULT_MAX_ATTEMPTS and not event.payload.get("dispatch_started"):
            self._state(event, "conflict", "No Wix write was dispatched; refresh and review again")
            return self.operation(product_id)
        if not event.payload.get("dispatch_started"):
            return pending
        changes = event.payload.get("changes")
        _product, external_id, _version, raw = self._source(product_id)
        actual = catalog_values(raw)
        if external_id == event.payload.get("external_id") and isinstance(changes, dict) and all(
            key in actual and _same(key, value, actual[key]) for key, value in changes.items()
        ):
            self._confirm(event, external_id, raw)
        return self.operation(product_id)

    def _state(self, event: OutboxEvent, state: str, message: str = "") -> None:
        with session_scope(self._factory) as session:
            product = session.scalar(select(Product).where(Product.id == event.aggregate_id).with_for_update())
            if product is None:
                return
            pending = product.attributes.get("wix_edit")
            if not isinstance(pending, dict) or pending.get("event_id") != str(event.id):
                return
            repo = ProductHubRepository(session)
            repo.update_product(
                product.id, expected_row_version=product.row_version,
                attributes={**product.attributes, "wix_edit": {
                    **pending, "state": state, "message": message,
                }},
            )
            repo.record_audit(
                actor_type="system", actor_id="wix-edit", entity_type="product",
                entity_id=product.id, action=f"wix_edit.{state}", changed_fields=[],
                after_data={"event_id": str(event.id), "message": message},
            )

    def dispatch(self, event: OutboxEvent) -> None:
        if event.event_type != EVENT_TYPE:
            raise ValueError("Wrong event type")
        if not self._write_enabled():
            raise RuntimeError("Wix catalog writes disabled")
        pending = self.operation(event.aggregate_id)
        if not pending or pending.get("event_id") != str(event.id) or pending.get("state") == "confirmed":
            return
        changes = event.payload.get("changes")
        if not isinstance(changes, dict) or not changes or not set(changes) <= SHOP_FIELDS:
            raise ValueError("Invalid catalog request")
        product, external_id, version, raw = self._source(event.aggregate_id)
        if external_id != event.payload.get("external_id"):
            self._state(event, "needs_review" if event.payload.get("dispatch_started") else "conflict", "Wix mapping changed")
            return
        actual = catalog_values(raw)
        if all(key in actual and _same(key, value, actual[key]) for key, value in changes.items()):
            self._confirm(event, external_id, raw)
            return
        if event.payload.get("dispatch_started"):
            self._state(event, "needs_review", "Previous Wix request outcome unconfirmed")
            return
        if _token(external_id, raw, version) != event.payload.get("base_token"):
            for key, value in changes.items():
                if key in actual and not _same(key, value, actual[key]):
                    self._sync.upsert_scanned_conflict(
                        channel="wix", entity_type="product", internal_entity_id=product.id,
                        field_name=key, hub_value=value, external_value=actual[key],
                    )
            self._state(event, "conflict", "Wix changed; review again")
            return
        # Persist dispatch intent before the request; never repeat an ambiguous
        # PATCH even if readback still matches the original base.
        with session_scope(self._factory) as session:
            persisted = session.scalar(select(OutboxEvent).where(OutboxEvent.id == event.id).with_for_update())
            if persisted is None:
                raise RuntimeError("Catalog request missing")
            started = bool(persisted.payload.get("dispatch_started"))
            if not started:
                persisted.payload = {**persisted.payload, "dispatch_started": True}
        if started:
            self._state(event, "needs_review", "Previous Wix request outcome unconfirmed")
            return
        self._state(event, "dispatching")
        fields: dict[str, Any] = dict(changes)
        if "description" in fields:
            text = str(fields["description"])
            fields["description"] = _rich_text(text) if version == CatalogVersion.V3 else html.escape(text).replace("\n", "<br>")
        try:
            self._wix.patch_reviewed_catalog_fields(
                external_id, version=version, revision=str(raw.get("revision") or ""), fields=fields,
            )
        except Exception:
            # Response loss is not proof of failure; verify independently.
            pass
        try:
            confirmed = self._wix.get_product_raw(external_id)
        except Exception:
            confirmed = None
        confirmed_values = catalog_values(confirmed) if confirmed else {}
        if confirmed and canonical_wix_id(confirmed.get("id")) == external_id and all(
            key in confirmed_values and _same(key, value, confirmed_values[key]) for key, value in changes.items()
        ):
            self._confirm(event, external_id, confirmed)
        else:
            self._state(event, "needs_review", "Wix readback did not confirm the reviewed change")

    def _confirm(self, event: OutboxEvent, external_id: str, raw: dict[str, Any]) -> None:
        with session_scope(self._factory) as session:
            product = session.scalar(select(Product).where(Product.id == event.aggregate_id).with_for_update())
            if product is None:
                raise KeyError("Product missing")
            pending = product.attributes.get("wix_edit")
            if not isinstance(pending, dict) or pending.get("event_id") != str(event.id):
                return
            repo = ProductHubRepository(session)
            mappings = repo.list_channel_mappings(entity_type="product", internal_entity_id=product.id)
            if not any(m.channel == "wix" and canonical_wix_id(m.external_id) == external_id for m in mappings):
                raise WixEditConflict("Mapping changed during readback")
            actual = catalog_values(raw)
            local: dict[str, object] = {}
            for key, value in actual.items():
                local["active" if key == "visible" else key] = value
            attributes = {**product.attributes, "wix_edit": {
                **pending, "state": "confirmed", "message": "Wix readback confirmed",
            }}
            bullets = event.payload.get("bullet_points")
            if isinstance(bullets, list):
                attributes["bullet_points"] = bullets
            repo.update_product(product.id, expected_row_version=product.row_version, attributes=attributes, **local)
            payload = {"product": raw}
            SyncRepository(session).archive_external_payload_if_changed(
                channel="wix", entity_type="product", external_id=external_id,
                payload=payload, payload_hash=_digest(payload),
            )
            repo.record_audit(
                actor_type="system", actor_id="wix-edit", entity_type="product", entity_id=product.id,
                action="wix_edit.confirmed", changed_fields=list(local),
                after_data={"event_id": str(event.id), **local},
            )
