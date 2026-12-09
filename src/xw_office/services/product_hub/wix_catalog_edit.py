"""Wix-led revision-bound editing with durable, replay-safe operation records.

The confirmed catalog copy changes only after provider readback. The outbox
carries the exact approved payload, never a generic 'sync this product' signal.
"""
from __future__ import annotations

import hashlib
import datetime
import html
import json
import uuid

import httpx
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from xw_office.core.database import session_scope
from xw_office.models.product_hub import Product, ProductVariant
from xw_office.models.product_hub_sync import OutboxEvent, SyncConflict
from xw_office.models.product_hub_conflicts import ConflictAction, ConflictCase
from xw_office.repositories.product_hub import OptimisticLockError, ProductHubRepository
from xw_office.repositories.settings_kv import SettingKvRepository
from xw_office.repositories.product_hub_sync import SyncRepository, append_outbox_event
from xw_office.services.product_hub.outbox_worker import DEFAULT_MAX_ATTEMPTS
from xw_office.services.wix.identifiers import canonical_wix_id
from xw_office.services.wix.media_edit import gallery, plan_gallery, verify_gallery
from xw_office.services.product_hub.wix_import import gallery_assets
from xw_office.services.product_hub.wix_media_upload import approved_image_witness, load_approved_image, verify_uploaded_file, sales_pdf_witness, load_sales_pdf
from xw_office.services.wix.metadata_edit import metadata_token, metadata_values, plan_metadata, verify_metadata
from xw_office.services.wix.variant_matrix import matrix, plan_edit_variant, verify_add_plan, plan_digital_file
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


def _digital_publish_guard(raw: dict[str, Any], *, expected_type: str) -> None:
    actual_type = str(raw.get("productType") or "").upper()
    if expected_type.casefold() == "digital" and actual_type != "DIGITAL":
        raise ValueError("Wix digital product type not confirmed")
    if actual_type != "DIGITAL":
        return
    info = raw.get("variantsInfo")
    rows = info.get("variants") if isinstance(info, dict) else None
    visible_rows = [row for row in rows if isinstance(row, dict) and row.get("visible") is True] if isinstance(rows, list) else []
    # For an optionless product, parent visibility also enables the default.
    if isinstance(rows, list) and len(rows) == 1 and not raw.get("options"):
        visible_rows = rows
    if not visible_rows:
        raise ValueError("Digital product has no confirmed sellable variant")
    for row in visible_rows:
        digital = row.get("digitalProperties")
        file = digital.get("digitalFile") if isinstance(digital, dict) else None
        inventory = row.get("inventoryStatus")
        if not isinstance(file, dict) or not file.get("id") or not isinstance(inventory, dict) or inventory.get("inStock") is not True:
            raise ValueError("Digital publication requires a confirmed private sales file and stock for every visible variant")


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
        if any(v.attributes.get("wix_variant_add") for v in self._repo.list_variants(product_id)):
            raise WixEditConflict("An earlier variant operation needs reconciliation")
        preview = self.preview(product_id)
        if preview.row_version != expected_row_version:
            raise OptimisticLockError("Product changed")
        if preview.base_token != base_token or not set(changes) <= set(preview.values):
            raise WixEditConflict("Wix changed or a field is unavailable; review again")
        if changes.get("visible") is True:
            _product, _external_id, _version, raw = self._source(product_id)
            if _token(_external_id, raw, _version) != base_token:
                raise WixEditConflict("Wix changed; review again")
            _digital_publish_guard(raw, expected_type=_product.product_type)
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
        if event.payload.get("media_upload"):
            with SettingKvRepository(self._factory).advisory_lock(f"product-onboarding:{product_id}"):
                self._dispatch_media_upload(event, read_only=True)
            return self.operation(product_id)
        if event.payload.get("gallery_edit"):
            with SettingKvRepository(self._factory).advisory_lock(f"product-onboarding:{product_id}"):
                self._dispatch_gallery(event, read_only=True)
            return self.operation(product_id)
        if event.payload.get("category_edit"):
            with SettingKvRepository(self._factory).advisory_lock(f"product-onboarding:{product_id}"):
                self._dispatch_category(event, read_only=True)
            return self.operation(product_id)
        if event.payload.get("metadata_edit"):
            with SettingKvRepository(self._factory).advisory_lock(f"product-onboarding:{product_id}"):
                self._dispatch_metadata(event, read_only=True)
            return self.operation(product_id)
        if event.payload.get("variant_id"):
            with SettingKvRepository(self._factory).advisory_lock(f"product-onboarding:{product_id}"):
                self._dispatch_variant(event, read_only=True)
            return self.operation(product_id)
        changes = event.payload.get("changes")
        _product, external_id, _version, raw = self._source(product_id)
        actual = catalog_values(raw)
        if external_id == event.payload.get("external_id") and isinstance(changes, dict) and all(
            key in actual and _same(key, value, actual[key]) for key, value in changes.items()
        ):
            if changes.get("visible") is True:
                try:
                    _digital_publish_guard(raw, expected_type=_product.product_type)
                except ValueError as exc:
                    self._state(event, "needs_review", str(exc))
                    return self.operation(product_id)
            self._confirm(event, external_id, raw)
        return self.operation(product_id)

    @staticmethod
    def _conflict_readback(session: Session, event: OutboxEvent, state: str, message: str = "") -> None:
        if not event.payload.get("conflict_action_id"):
            return
        action = session.get(ConflictAction, uuid.UUID(str(event.payload["conflict_action_id"])))
        case = session.get(ConflictCase, uuid.UUID(str(event.payload["conflict_case_id"])))
        if action is None or case is None or action.conflict_case_id != case.id or action.outbox_event_id != event.id:
            return
        if action.status == "VERIFIED":
            return
        if state == "confirmed":
            action.status = "VERIFIED"
            action.verified_at = datetime.datetime.now(datetime.UTC)
            action.error = None
            for sibling in session.scalars(select(ConflictAction).where(ConflictAction.conflict_case_id == case.id,
                    ConflictAction.status == "QUEUED", ConflictAction.channel == "hub", ConflictAction.field_path == action.field_path)):
                sibling.status = "VERIFIED"
                sibling.verified_at = action.verified_at
            low = session.get(SyncConflict, uuid.UUID(str(event.payload["sync_conflict_id"])))
            if low is not None and low.resolved_at is None:
                low.resolution = "keep_hub_and_push"
                low.resolved_by = "conflict-wizard"
                low.resolved_at = action.verified_at
            case.status = "RESOLVED"
            case.resolved_at = action.verified_at
        elif state in {"needs_review", "conflict"}:
            action.status = "FAILED"
            action.error = message
            case.status = "PARTIALLY_RESOLVED"
            case.resolved_at = None
        else:
            return
        case.row_version += 1

    def _state(self, event: OutboxEvent, state: str, message: str = "") -> None:
        with session_scope(self._factory) as session:
            product = session.scalar(select(Product).where(Product.id == event.aggregate_id).with_for_update())
            if product is None:
                return
            pending = product.attributes.get("wix_edit")
            if not isinstance(pending, dict) or pending.get("event_id") != str(event.id) or pending.get("state") == "confirmed":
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
            self._conflict_readback(session, event, state, message)

    def dispatch(self, event: OutboxEvent) -> None:
        with SettingKvRepository(self._factory).advisory_lock(f"product-onboarding:{event.aggregate_id}"):
            self._dispatch_locked(event)

    def _dispatch_locked(self, event: OutboxEvent) -> None:
        if event.event_type != EVENT_TYPE:
            raise ValueError("Wrong event type")
        if not self._write_enabled():
            raise RuntimeError("Wix catalog writes disabled")
        pending = self.operation(event.aggregate_id)
        if not pending or pending.get("event_id") != str(event.id) or pending.get("state") == "confirmed":
            return
        if event.payload.get("media_upload"):
            self._dispatch_media_upload(event)
            return
        if event.payload.get("gallery_edit"):
            self._dispatch_gallery(event)
            return
        if event.payload.get("category_edit"):
            self._dispatch_category(event)
            return
        if event.payload.get("metadata_edit"):
            self._dispatch_metadata(event)
            return
        if event.payload.get("variant_id"):
            self._dispatch_variant(event)
            return
        changes = event.payload.get("changes")
        if not isinstance(changes, dict) or not changes or not set(changes) <= SHOP_FIELDS:
            raise ValueError("Invalid catalog request")
        if any(v.attributes.get("wix_variant_add") for v in self._repo.list_variants(event.aggregate_id)):
            self._state(event, "conflict", "Earlier variant operation requires reconciliation")
            return
        product, external_id, version, raw = self._source(event.aggregate_id)
        if external_id != event.payload.get("external_id"):
            self._state(event, "needs_review" if event.payload.get("dispatch_started") else "conflict", "Wix mapping changed")
            return
        actual = catalog_values(raw)
        if changes.get("visible") is True:
            try:
                _digital_publish_guard(raw, expected_type=product.product_type)
            except ValueError as exc:
                self._state(event, "needs_review" if event.payload.get("dispatch_started") else "conflict", str(exc))
                return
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
            if changes.get("visible") is True:
                try:
                    _digital_publish_guard(confirmed, expected_type=product.product_type)
                except ValueError as exc:
                    self._state(event, "needs_review", str(exc))
                    return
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
            changes = event.payload.get("changes")
            if isinstance(changes, dict) and "visible" in changes and not raw.get("options") and isinstance(raw.get("variantsInfo"), dict):
                rows = raw["variantsInfo"].get("variants")
                default = repo.get_default_variant(product.id)
                if isinstance(rows, list) and len(rows) == 1 and default is not None:
                    row = rows[0]
                    mapped = [m for m in repo.list_channel_mappings(entity_type="variant", internal_entity_id=default.id) if m.channel == "wix"]
                    if (len(mapped) == 1 and canonical_wix_id(mapped[0].external_parent_id) == external_id
                            and canonical_wix_id(mapped[0].external_id) == canonical_wix_id(row.get("id"))
                            and str(row.get("sku") or "").casefold() == default.sku.casefold()
                            and row.get("visible") == raw.get("visible")):
                        repo.update_variant(default.id, expected_row_version=default.row_version, active=raw["visible"])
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
            self._conflict_readback(session, event, "confirmed")


    def _variant_source(self, product_id: uuid.UUID, variant_id: uuid.UUID) -> tuple[Product, ProductVariant, str, str, dict[str, Any], dict[str, Any], str]:
        product, parent, version, raw = self._source(product_id)
        if version != CatalogVersion.V3:
            raise ValueError("Reviewed variant matrix editing requires V3")
        variant = self._repo.get_variant(variant_id)
        if variant is None or variant.product_id != product_id:
            raise KeyError("Variant not found")
        mappings = [m for m in self._repo.list_channel_mappings(entity_type="variant", internal_entity_id=variant_id) if m.channel == "wix"]
        if len(mappings) != 1 or canonical_wix_id(mappings[0].external_parent_id) != parent:
            raise ValueError("Unique explicit Wix variant mapping required")
        remote_id = canonical_wix_id(mappings[0].external_id)
        if any(v.attributes.get("wix_variant_add") for v in self._repo.list_variants(product_id)):
            raise WixEditConflict("An earlier variant operation needs reconciliation")
        options, rows = matrix(raw)
        matched = [r for r in rows if canonical_wix_id(r["id"]) == remote_id]
        if len(matched) != 1 or str(matched[0].get("sku") or "").casefold() != variant.sku.casefold():
            raise ValueError("Wix variant identity differs")
        token = _digest({"parent": parent, "revision": raw["revision"], "options": options, "variants": rows,
                         "currency": raw.get("currency"), "product_type": raw.get("productType"), "visible": raw.get("visible"),
                         "weight_unit": raw.get("physicalProperties", {}).get("weightMeasurementUnitInfo")})
        return product, variant, parent, remote_id, raw, matched[0], token

    def variant_preview(self, product_id: uuid.UUID, variant_id: uuid.UUID) -> dict[str, Any]:
        product, variant, parent, remote_id, raw, row, token = self._variant_source(product_id, variant_id)
        values: dict[str, Any] = {"price_gross": row["price"]["actualPrice"]["amount"], "variant_visible": row["visible"]}
        weight = row.get("physicalProperties", {}).get("weight")
        unit = raw.get("physicalProperties", {}).get("weightMeasurementUnitInfo", {}).get("weightMeasurementUnit")
        if weight is not None and unit in {"KG", "LB"}:
            values["weight_grams"] = str((Decimal(str(weight)) * (Decimal(1000) if unit == "KG" else Decimal("453.59237"))).quantize(Decimal("0.001")))
        return {"external_id": parent, "external_variant_id": remote_id, "sku": variant.sku,
                "row_version": product.row_version, "variant_row_version": variant.row_version,
                "base_token": token, "revision": str(raw["revision"]), "catalog_version": "v3",
                "values": values, "can_write": self._write_enabled() and raw.get("currency") == "EUR",
                "can_edit_weight": raw.get("productType") == "PHYSICAL" and unit in {"KG", "LB"},
                "can_edit_visibility": bool(raw.get("options")),
                "pending": self.operation(product_id)}

    def submit_variant(self, product_id: uuid.UUID, variant_id: uuid.UUID, *, expected_row_version: int,
                       expected_variant_row_version: int, base_token: str, changes: dict[str, Any]) -> uuid.UUID:
        if not self._write_enabled():
            raise RuntimeError("Wix catalog writes disabled")
        product, variant, parent, remote_id, raw, _row, token = self._variant_source(product_id, variant_id)
        if product.row_version != expected_row_version or variant.row_version != expected_variant_row_version:
            raise OptimisticLockError("Product or variant changed")
        if token != base_token:
            raise WixEditConflict("Wix variant matrix changed; review again")
        clean = dict(changes)
        for key in ("price_gross", "weight_grams"):
            if key in clean:
                try:
                    value = Decimal(str(clean[key]))
                except InvalidOperation as exc:
                    raise ValueError("Invalid numeric value") from exc
                if not value.is_finite() or value < 0 or value > Decimal("99999999") or value != value.quantize(Decimal("0.01" if key == "price_gross" else "0.001")):
                    raise ValueError("Invalid numeric value")
                clean[key] = str(value)
        if "price_gross" in clean and self._repo.get_price_list_by_code("RETAIL_EUR") is None:
            raise ValueError("EUR retail price list missing")
        plan = plan_edit_variant(raw, variant_id=remote_id, sku=variant.sku, changes=clean)
        with session_scope(self._factory) as session:
            current = session.get(Product, product_id)
            current_variant = session.get(ProductVariant, variant_id)
            if current is None or current_variant is None or current.row_version != expected_row_version or current_variant.row_version != expected_variant_row_version:
                raise OptimisticLockError("Product or variant changed")
            pending = current.attributes.get("wix_edit")
            if isinstance(pending, dict) and pending.get("state") in {"queued", "dispatching", "needs_review"}:
                raise WixEditConflict("A Wix edit is already pending")
            event = append_outbox_event(session, aggregate_type="product", aggregate_id=product_id, event_type=EVENT_TYPE,
                payload={"variant_id": str(variant_id), "external_variant_id": remote_id, "external_id": parent,
                         "base_token": token, "changes": clean, "plan": plan, "dispatch_started": False})
            claimed = session.scalar(update(Product).where(Product.id == product_id, Product.row_version == expected_row_version)
                .values(attributes={**current.attributes, "wix_edit": {"event_id": str(event.id), "state": "queued",
                        "variant_id": str(variant_id), "changes": clean}}, row_version=expected_row_version + 1).returning(Product.id))
            if claimed is None:
                raise OptimisticLockError("Product changed")
            return event.id

    def _dispatch_variant(self, event: OutboxEvent, *, read_only: bool = False) -> None:
        variant_id = uuid.UUID(str(event.payload["variant_id"]))
        pending = self.operation(event.aggregate_id)
        if not pending or pending.get("event_id") != str(event.id) or pending.get("state") == "confirmed":
            return
        try:
            _product, _variant, parent, remote_id, raw, _row, token = self._variant_source(event.aggregate_id, variant_id)
        except (KeyError, ValueError, WixEditConflict):
            self._state(event, "needs_review" if event.payload.get("dispatch_started") else "conflict", "Wix variant identity or matrix changed")
            return
        if parent != event.payload["external_id"] or remote_id != event.payload["external_variant_id"]:
            self._state(event, "needs_review" if event.payload.get("dispatch_started") else "conflict", "Wix mapping changed")
            return
        plan = event.payload["plan"]
        if not isinstance(plan, dict):
            raise ValueError("Invalid matrix plan")
        try:
            verify_add_plan(raw, plan)
            if event.payload.get("digital_assign") and matrix(raw) != (plan["options"], plan["variants"]):
                raise ValueError("Exact digital matrix not confirmed")
        except ValueError:
            pass
        else:
            self._confirm_variant(event, raw)
            return
        if read_only or event.payload.get("dispatch_started"):
            self._state(event, "needs_review", "Previous Wix matrix request outcome unconfirmed")
            return
        if token != event.payload["base_token"]:
            self._state(event, "conflict", "Wix matrix changed; review again")
            return
        changes = event.payload.get("changes")
        if not isinstance(changes, dict):
            raise ValueError("Invalid reviewed variant changes")
        try:
            if event.payload.get("digital_assign"):
                witness = event.payload.get("witness")
                if not isinstance(witness, dict):
                    raise ValueError("Invalid sales witness")
                asset = self._repo.get_asset(uuid.UUID(witness["asset_id"]))
                if asset is None or sales_pdf_witness(asset, variant_id=variant_id) != witness:
                    raise ValueError("Sales file source changed")
                identity = str(event.payload["file_id"])
                if not verify_uploaded_file(self._wix.get_media_descriptor(identity), identity=identity,
                       size=witness["size"], private=True, media_type="DOCUMENT"):
                    raise ValueError("Private sales file not confirmed")
                plan_digital_file(raw, variant_id=remote_id, sku=_variant.sku, file_id=identity)
            else:
                plan_edit_variant(raw, variant_id=remote_id, sku=_variant.sku, changes=changes)
        except ValueError as exc:
            self._state(event, "conflict", str(exc))
            return
        with session_scope(self._factory) as session:
            persisted = session.scalar(select(OutboxEvent).where(OutboxEvent.id == event.id).with_for_update())
            if persisted is None:
                raise RuntimeError("Catalog request missing")
            started = bool(persisted.payload.get("dispatch_started"))
            if not started:
                persisted.payload = {**persisted.payload, "dispatch_started": True}
        if started:
            self._state(event, "needs_review", "Previous Wix matrix request outcome unconfirmed")
            return
        self._state(event, "dispatching")
        try:
            self._wix.patch_reviewed_variant_matrix(parent, revision=plan["revision"], options=plan["options"], variants=plan["variants"])
        except Exception:
            pass
        try:
            confirmed = self._wix.get_product_raw(parent)
            if not confirmed:
                raise ValueError("Missing readback")
            verify_add_plan(confirmed, plan)
            if event.payload.get("digital_assign") and matrix(confirmed) != (plan["options"], plan["variants"]):
                raise ValueError("Exact digital matrix not confirmed")
        except Exception:
            self._state(event, "needs_review", "Wix matrix readback did not confirm every row")
            return
        self._confirm_variant(event, confirmed)

    def _confirm_variant(self, event: OutboxEvent, raw: dict[str, Any]) -> None:
        variant_id = uuid.UUID(str(event.payload["variant_id"]))
        with session_scope(self._factory) as session:
            product = session.scalar(select(Product).where(Product.id == event.aggregate_id).with_for_update())
            variant = session.scalar(select(ProductVariant).where(ProductVariant.id == variant_id).with_for_update())
            if product is None or variant is None or variant.product_id != product.id:
                raise KeyError("Product or variant missing")
            pending = product.attributes.get("wix_edit")
            if not isinstance(pending, dict) or pending.get("event_id") != str(event.id) or pending.get("state") == "confirmed":
                return
            repo = ProductHubRepository(session)
            mapping = [m for m in repo.list_channel_mappings(entity_type="variant", internal_entity_id=variant.id) if m.channel == "wix"]
            if len(mapping) != 1 or canonical_wix_id(mapping[0].external_id) != event.payload["external_variant_id"] or canonical_wix_id(mapping[0].external_parent_id) != event.payload["external_id"]:
                raise WixEditConflict("Mapping changed during readback")
            plan = event.payload["plan"]
            changes = event.payload["changes"]
            if not isinstance(plan, dict) or not isinstance(changes, dict):
                raise ValueError("Invalid variant edit plan")
            verify_add_plan(raw, plan)
            local: dict[str, Any] = {}
            if event.payload.get("digital_assign"):
                witness = event.payload.get("witness")
                if not isinstance(witness, dict):
                    raise ValueError("Invalid sales witness")
                local["attributes"] = {**variant.attributes, "wix_digital_file_confirmed": True,
                                        "wix_sales_asset_id": witness["asset_id"]}
            if "variant_visible" in changes:
                local["active"] = changes["variant_visible"]
            if "weight_grams" in changes:
                row = next(r for r in raw["variantsInfo"]["variants"] if canonical_wix_id(r["id"]) == event.payload["external_variant_id"])
                unit = raw["physicalProperties"]["weightMeasurementUnitInfo"]["weightMeasurementUnit"]
                local["weight_grams"] = (Decimal(str(row["physicalProperties"]["weight"])) * (Decimal(1000) if unit == "KG" else Decimal("453.59237"))).quantize(Decimal("0.001"))
            if "price_gross" in changes:
                price_list = repo.get_price_list_by_code("RETAIL_EUR")
                if price_list is None:
                    raise ValueError("EUR retail price list missing")
                gross = Decimal(changes["price_gross"])
                current = next((price for price in repo.list_prices(variant.id) if price.price_list_id == price_list.id and price.valid_until is None), None)
                if current is None or current.gross_amount != gross:
                    tax = current.tax_rate if current else None
                    net = (gross / (1 + tax / 100)).quantize(Decimal("0.0001")) if tax is not None else None
                    repo.set_price(variant.id, price_list_id=price_list.id, gross_amount=gross, net_amount=net, tax_rate=tax, source="wix_reviewed_variant")
            repo.update_variant(variant.id, expected_row_version=variant.row_version, **local)
            repo.update_product(product.id, expected_row_version=product.row_version,
                attributes={**product.attributes, "wix_edit": {**pending, "state": "confirmed", "message": "Wix matrix readback confirmed"}})
            payload = {"product": raw}
            SyncRepository(session).archive_external_payload_if_changed(channel="wix", entity_type="product",
                external_id=str(event.payload["external_id"]), payload=payload, payload_hash=_digest(payload))
            repo.record_audit(actor_type="system", actor_id="wix-edit", entity_type="product_variant", entity_id=variant.id,
                action="wix_variant_edit.confirmed", changed_fields=list(changes), after_data={"event_id": str(event.id), **changes})

    def _metadata_choices(self, version: CatalogVersion) -> tuple[list[dict[str, Any]] | None, list[dict[str, Any]] | None]:
        if version != CatalogVersion.V3:
            return None, None
        brands = categories = None
        try:
            brands = sorted(self._wix.query_brands_strict(), key=lambda row: row["id"])
        except (httpx.HTTPError, RuntimeError, ValueError):
            pass
        try:
            categories = sorted(self._wix.query_store_categories_strict(), key=lambda row: row["id"])
        except (httpx.HTTPError, RuntimeError, ValueError):
            pass
        return brands, categories

    def metadata_preview(self, product_id: uuid.UUID) -> dict[str, Any]:
        product, external_id, version, raw = self._source(product_id)
        current = metadata_values(raw, version.value)
        brands, categories = self._metadata_choices(version)
        # Only direct categories can be primary. Never silently assign a product
        # to a previously unrelated category in the metadata editor.
        direct = set(current["direct_category_ids"] or [])
        category_choices = [row for row in categories if row["id"] in direct] if categories is not None else None
        token = _digest({"source": metadata_token(raw, version.value), "brands": brands, "categories": category_choices})
        return {"external_id": external_id, "row_version": product.row_version, "catalog_version": version.value,
                "revision": str(raw.get("revision") or ""), "base_token": token, "values": current,
                "brands": brands, "categories": category_choices,
                "can_write": self._write_enabled(), "pending": self.operation(product_id)}

    def submit_metadata(self, product_id: uuid.UUID, *, expected_row_version: int,
                        base_token: str, changes: dict[str, Any]) -> uuid.UUID:
        if not self._write_enabled():
            raise RuntimeError("Wix catalog writes disabled")
        if any(v.attributes.get("wix_variant_add") for v in self._repo.list_variants(product_id)):
            raise WixEditConflict("Earlier variant operation requires reconciliation")
        product, external_id, version, raw = self._source(product_id)
        if product.row_version != expected_row_version:
            raise OptimisticLockError("Product changed")
        current = metadata_values(raw, version.value)
        brands, categories = self._metadata_choices(version)
        direct = set(current["direct_category_ids"] or [])
        category_choices = [row for row in categories if row["id"] in direct] if categories is not None else None
        token = _digest({"source": metadata_token(raw, version.value), "brands": brands, "categories": category_choices})
        if token != base_token:
            raise WixEditConflict("Wix metadata or choices changed; review again")
        plan = plan_metadata(raw, version.value, changes, brands=brands, categories=category_choices)
        with session_scope(self._factory) as session:
            current_product = session.get(Product, product_id)
            if current_product is None or current_product.row_version != expected_row_version:
                raise OptimisticLockError("Product changed")
            pending = current_product.attributes.get("wix_edit")
            if isinstance(pending, dict) and pending.get("state") in {"queued", "dispatching", "needs_review"}:
                raise WixEditConflict("A Wix edit is already pending")
            event = append_outbox_event(session, aggregate_type="product", aggregate_id=product_id, event_type=EVENT_TYPE,
                payload={"metadata_edit": True, "external_id": external_id, "base_token": metadata_token(raw, version.value),
                         "changes": changes, "plan": plan, "dispatch_started": False})
            claimed = session.scalar(update(Product).where(Product.id == product_id, Product.row_version == expected_row_version)
                .values(attributes={**current_product.attributes, "wix_edit": {"event_id": str(event.id), "state": "queued",
                        "metadata_edit": True, "changes": changes}}, row_version=expected_row_version + 1).returning(Product.id))
            if claimed is None:
                raise OptimisticLockError("Product changed")
            return event.id

    def _dispatch_metadata(self, event: OutboxEvent, *, read_only: bool = False) -> None:
        pending = self.operation(event.aggregate_id)
        if not pending or pending.get("event_id") != str(event.id) or pending.get("state") == "confirmed":
            return
        plan = event.payload.get("plan")
        changes = event.payload.get("changes")
        if not isinstance(plan, dict) or not isinstance(changes, dict):
            raise ValueError("Invalid metadata plan")
        previous = bool(event.payload.get("dispatch_started"))
        try:
            _product, external_id, version, raw = self._source(event.aggregate_id)
            if external_id != event.payload["external_id"] or version.value != plan["version"]:
                raise ValueError("Wix metadata mapping changed")
            if any(v.attributes.get("wix_variant_add") for v in self._repo.list_variants(event.aggregate_id)):
                raise ValueError("Earlier variant operation requires reconciliation")
        except (KeyError, ValueError):
            self._state(event, "needs_review" if previous else "conflict", "Wix source identity changed")
            return
        try:
            verified = verify_metadata(raw, plan)
        except ValueError:
            pass
        else:
            self._confirm_metadata(event, raw, verified)
            return
        if read_only or previous:
            self._state(event, "needs_review", "Previous Wix metadata request outcome unconfirmed")
            return
        if metadata_token(raw, version.value) != event.payload["base_token"]:
            self._state(event, "conflict", "Wix metadata changed; review again")
            return
        brands, categories = self._metadata_choices(version)
        try:
            if plan_metadata(raw, version.value, changes, brands=brands, categories=categories) != plan:
                raise ValueError("Wix choice identity changed")
        except ValueError as exc:
            self._state(event, "conflict", str(exc))
            return
        with session_scope(self._factory) as session:
            persisted = session.scalar(select(OutboxEvent).where(OutboxEvent.id == event.id).with_for_update())
            if persisted is None:
                raise RuntimeError("Metadata request missing")
            started = bool(persisted.payload.get("dispatch_started"))
            if not started:
                persisted.payload = {**persisted.payload, "dispatch_started": True}
        if started:
            self._state(event, "needs_review", "Previous Wix metadata request outcome unconfirmed")
            return
        self._state(event, "dispatching")
        try:
            self._wix.patch_reviewed_metadata(external_id, version=version, revision=plan["revision"], fields=plan["fields"])
        except Exception:
            pass
        try:
            confirmed = self._wix.get_product_raw(external_id)
            if not confirmed:
                raise ValueError("Missing readback")
            verified = verify_metadata(confirmed, plan)
        except Exception:
            self._state(event, "needs_review", "Wix metadata readback did not confirm the reviewed changes")
            return
        self._confirm_metadata(event, confirmed, verified)

    def _confirm_metadata(self, event: OutboxEvent, raw: dict[str, Any], verified: dict[str, Any]) -> None:
        with session_scope(self._factory) as session:
            product = session.scalar(select(Product).where(Product.id == event.aggregate_id).with_for_update())
            if product is None:
                raise KeyError("Product missing")
            pending = product.attributes.get("wix_edit")
            if not isinstance(pending, dict) or pending.get("event_id") != str(event.id) or pending.get("state") == "confirmed":
                return
            repo = ProductHubRepository(session)
            mappings = [m for m in repo.list_channel_mappings(entity_type="product", internal_entity_id=product.id) if m.channel == "wix"]
            if len(mappings) != 1 or canonical_wix_id(mappings[0].external_id) != event.payload["external_id"]:
                raise WixEditConflict("Mapping changed during readback")
            plan = event.payload.get("plan")
            if not isinstance(plan, dict):
                raise ValueError("Invalid metadata plan")
            verified = verify_metadata(raw, plan)
            cached = {key: value for key, value in verified.items()}
            expected = plan["expected"]
            old_cache = product.attributes.get("wix_metadata")
            if "category_name" in expected:
                cached["main_category_name"] = expected["category_name"]
            elif isinstance(old_cache, dict) and old_cache.get("main_category_id") == cached["main_category_id"]:
                cached["main_category_name"] = old_cache.get("main_category_name")
            local: dict[str, Any] = {}
            if "brand" in expected:
                local["brand_name"] = verified["brand"]["name"]
            repo.update_product(product.id, expected_row_version=product.row_version,
                attributes={**product.attributes, "wix_metadata": cached, "wix_edit": {
                    **pending, "state": "confirmed", "message": "Wix metadata readback confirmed"}}, **local)
            payload = {"product": raw}
            SyncRepository(session).archive_external_payload_if_changed(channel="wix", entity_type="product",
                external_id=str(event.payload["external_id"]), payload=payload, payload_hash=_digest(payload))
            repo.record_audit(actor_type="system", actor_id="wix-edit", entity_type="product", entity_id=product.id,
                action="wix_metadata_edit.confirmed", changed_fields=list(plan["fields"]),
                after_data={"event_id": str(event.id)})

    def _category_source(self, product_id: uuid.UUID) -> tuple[Product, str, dict[str, Any], str, list[str], list[dict[str, Any]]]:
        product, external_id, version, raw = self._source(product_id)
        if version != CatalogVersion.V3:
            raise ValueError("Category membership editing requires Wix V3")
        system = self._wix.get_all_products_category_id()
        members = self._wix.get_direct_category_ids(external_id)
        categories = sorted(self._wix.query_store_categories_strict(), key=lambda row: row["id"])
        if system not in members or not set(members) - {system} <= {c["id"] for c in categories}:
            raise ValueError("Incomplete Wix category membership coverage")
        return product, external_id, raw, system, members, categories

    def category_preview(self, product_id: uuid.UUID) -> dict[str, Any]:
        product, external_id, raw, system, members, categories = self._category_source(product_id)
        state = {"external_id": external_id, "system_category_id": system, "direct_category_ids": members,
                 "main_category_id": canonical_wix_id(raw.get("mainCategoryId")), "categories": categories}
        return {**state, "row_version": product.row_version, "base_token": _digest(state),
                "can_write": self._write_enabled(), "pending": self.operation(product_id)}

    def submit_category(self, product_id: uuid.UUID, *, expected_row_version: int,
                        base_token: str, category_id: str, add: bool) -> uuid.UUID:
        if not self._write_enabled():
            raise RuntimeError("Wix catalog writes disabled")
        preview = self.category_preview(product_id)
        if preview["row_version"] != expected_row_version:
            raise OptimisticLockError("Product changed")
        if preview["base_token"] != base_token:
            raise WixEditConflict("Wix category membership changed; review again")
        if category_id == preview["system_category_id"] or category_id not in {c["id"] for c in preview["categories"]}:
            raise ValueError("Protected or unknown Wix category")
        if not add and category_id == preview["main_category_id"]:
            raise ValueError("Choose a different primary category before removing this membership")
        members = set(preview["direct_category_ids"])
        if add == (category_id in members):
            raise ValueError("Category membership already matches request")
        desired = sorted(members | {category_id} if add else members - {category_id})
        plan = {"external_id": preview["external_id"], "system_category_id": preview["system_category_id"],
                "before": sorted(members), "after": desired, "category_id": category_id, "add": add,
                "main_category_id": preview["main_category_id"],
                "category": next(c for c in preview["categories"] if c["id"] == category_id)}
        with session_scope(self._factory) as session:
            product = session.get(Product, product_id)
            if product is None or product.row_version != expected_row_version:
                raise OptimisticLockError("Product changed")
            pending = product.attributes.get("wix_edit")
            if isinstance(pending, dict) and pending.get("state") in {"queued", "dispatching", "needs_review"}:
                raise WixEditConflict("A Wix edit is already pending")
            event = append_outbox_event(session, aggregate_type="product", aggregate_id=product_id, event_type=EVENT_TYPE,
                payload={"category_edit": True, "external_id": preview["external_id"], "plan": plan, "dispatch_started": False})
            claimed = session.scalar(update(Product).where(Product.id == product_id, Product.row_version == expected_row_version)
                .values(attributes={**product.attributes, "wix_edit": {"event_id": str(event.id), "state": "queued",
                    "category_edit": True, "category_id": category_id, "add": add}}, row_version=expected_row_version + 1).returning(Product.id))
            if claimed is None:
                raise OptimisticLockError("Product changed")
            return event.id

    def _dispatch_category(self, event: OutboxEvent, *, read_only: bool = False) -> None:
        pending = self.operation(event.aggregate_id)
        if not pending or pending.get("event_id") != str(event.id) or pending.get("state") == "confirmed":
            return
        plan = event.payload.get("plan")
        if not isinstance(plan, dict):
            raise ValueError("Invalid category plan")
        previous = bool(event.payload.get("dispatch_started"))
        try:
            _product, external_id, raw, system, members, categories = self._category_source(event.aggregate_id)
            if external_id != plan["external_id"] or system != plan["system_category_id"]:
                raise ValueError("Wix category identity changed")
            if canonical_wix_id(raw.get("mainCategoryId")) != plan["main_category_id"]:
                raise ValueError("Wix primary category changed")
            if any(v.attributes.get("wix_variant_add") for v in self._repo.list_variants(event.aggregate_id)):
                raise ValueError("Earlier variant operation requires reconciliation")
        except (ValueError, KeyError):
            self._state(event, "needs_review" if previous else "conflict", "Wix category source changed")
            return
        if members == plan["after"]:
            self._confirm_category(event, raw, members)
            return
        if read_only or previous:
            self._state(event, "needs_review", "Previous Wix category outcome unconfirmed")
            return
        if members != plan["before"] or plan["category"] not in categories:
            self._state(event, "conflict", "Wix category membership changed; review again")
            return
        with session_scope(self._factory) as session:
            persisted = session.scalar(select(OutboxEvent).where(OutboxEvent.id == event.id).with_for_update())
            if persisted is None:
                raise RuntimeError("Category request missing")
            started = bool(persisted.payload.get("dispatch_started"))
            if not started:
                persisted.payload = {**persisted.payload, "dispatch_started": True}
        if started:
            self._state(event, "needs_review", "Previous Wix category outcome unconfirmed")
            return
        self._state(event, "dispatching")
        try:
            self._wix.patch_reviewed_category_membership(external_id, plan["category_id"], add=plan["add"], system_category_id=system)
        except Exception:
            pass
        try:
            _, parent, confirmed, protected, actual, _choices = self._category_source(event.aggregate_id)
            if parent != external_id or protected != system or actual != plan["after"] or canonical_wix_id(confirmed.get("mainCategoryId")) != plan["main_category_id"]:
                raise ValueError("Wix category readback differs")
        except Exception:
            self._state(event, "needs_review", "Wix category readback did not confirm reviewed membership")
            return
        self._confirm_category(event, confirmed, actual)

    def _confirm_category(self, event: OutboxEvent, raw: dict[str, Any], members: list[str]) -> None:
        with session_scope(self._factory) as session:
            product = session.scalar(select(Product).where(Product.id == event.aggregate_id).with_for_update())
            if product is None:
                raise KeyError("Product missing")
            pending = product.attributes.get("wix_edit")
            if not isinstance(pending, dict) or pending.get("event_id") != str(event.id) or pending.get("state") == "confirmed":
                return
            repo = ProductHubRepository(session)
            mappings = [m for m in repo.list_channel_mappings(entity_type="product", internal_entity_id=product.id) if m.channel == "wix"]
            if len(mappings) != 1 or canonical_wix_id(mappings[0].external_id) != event.payload["external_id"]:
                raise WixEditConflict("Mapping changed during readback")
            cache = metadata_values(raw, "v3")
            cache["direct_category_ids"] = members
            old = product.attributes.get("wix_metadata")
            if isinstance(old, dict) and old.get("main_category_id") == cache["main_category_id"]:
                cache["main_category_name"] = old.get("main_category_name")
            repo.update_product(product.id, expected_row_version=product.row_version,
                attributes={**product.attributes, "wix_metadata": cache, "wix_edit": {
                    **pending, "state": "confirmed", "message": "Wix category readback confirmed"}})
            repo.record_audit(actor_type="system", actor_id="wix-edit", entity_type="product", entity_id=product.id,
                action="wix_category_edit.confirmed", changed_fields=["direct_category_ids"],
                after_data={"event_id": str(event.id), "direct_category_ids": members})

    def _uploaded_choices(self, product: Product) -> list[dict[str, Any]]:
        receipts = product.attributes.get("wix_uploaded_media")
        if not isinstance(receipts, dict):
            return []
        result = []
        for identity, witness in receipts.items():
            if not isinstance(identity, str) or not isinstance(witness, dict):
                continue
            try:
                asset = self._repo.get_asset(uuid.UUID(witness["asset_id"]))
                if asset is None or asset.product_id != product.id or approved_image_witness(asset) != witness:
                    continue
                if not verify_uploaded_file(self._wix.get_media_descriptor(identity), identity=identity,
                        size=witness["size"], private=False, media_type="IMAGE"):
                    continue
            except (ValueError, KeyError, RuntimeError):
                continue
            result.append({"id": identity, "name": asset.original_filename or asset.role})
        return sorted(result, key=lambda row: row["id"])

    def gallery_preview(self, product_id: uuid.UUID) -> dict[str, Any]:
        product, external, version, raw = self._source(product_id)
        if version != CatalogVersion.V3:
            raise ValueError("Gallery editing requires Wix V3")
        items = gallery(raw)
        options, _variants = matrix(raw)
        # Expose only stable media identities and choice labels, not the complete
        # provider variant payload or private file information.
        choices = [{"option_id": option["id"], "option_name": option["name"],
                    "choice_id": choice["choiceId"], "choice_name": choice["name"],
                    "media_ids": [ref["mediaId"] for ref in choice.get("media", {}).get("items", [])]}
                   for option in options for choice in option["choicesSettings"]["choices"]]
        state = {"external_id": external, "revision": str(raw["revision"]), "items": items,
                 "uploaded": self._uploaded_choices(product)}
        display, _complete = gallery_assets(raw)
        return {**state, "choices": choices, "display": display, "row_version": product.row_version, "base_token": _digest(state),
                "can_write": self._write_enabled(), "pending": self.operation(product_id)}

    def submit_gallery(self, product_id: uuid.UUID, *, expected_row_version: int,
                       base_token: str, media_ids: list[str], choice_media: list[dict[str, Any]] | None = None) -> uuid.UUID:
        if not self._write_enabled():
            raise RuntimeError("Wix catalog writes disabled")
        product, external, version, raw = self._source(product_id)
        if version != CatalogVersion.V3:
            raise ValueError("Gallery editing requires Wix V3")
        state: dict[str, Any] = {"external_id": external, "revision": str(raw["revision"]), "items": gallery(raw),
                 "uploaded": self._uploaded_choices(product)}
        if product.row_version != expected_row_version:
            raise OptimisticLockError("Product changed")
        if base_token != _digest(state):
            raise WixEditConflict("Wix gallery changed; review again")
        plan = plan_gallery(raw, media_ids, choice_media, [row["id"] for row in state["uploaded"] if row["id"] in media_ids])
        with session_scope(self._factory) as session:
            current = session.get(Product, product_id)
            if current is None or current.row_version != expected_row_version:
                raise OptimisticLockError("Product changed")
            pending = current.attributes.get("wix_edit")
            if isinstance(pending, dict) and pending.get("state") in {"queued", "dispatching", "needs_review"}:
                raise WixEditConflict("A Wix edit is already pending")
            event = append_outbox_event(session, aggregate_type="product", aggregate_id=product_id,
                event_type=EVENT_TYPE, payload={"gallery_edit": True, "external_id": external,
                    "revision": state["revision"], "plan": plan, "dispatch_started": False})
            claimed = session.scalar(update(Product).where(Product.id == product_id, Product.row_version == expected_row_version)
                .values(attributes={**current.attributes, "wix_edit": {"event_id": str(event.id), "state": "queued",
                    "gallery_edit": True, "media_ids": media_ids}}, row_version=expected_row_version + 1).returning(Product.id))
            if claimed is None:
                raise OptimisticLockError("Product changed")
            return event.id

    def _dispatch_gallery(self, event: OutboxEvent, *, read_only: bool = False) -> None:
        plan = event.payload["plan"]
        if not isinstance(plan, dict):
            raise ValueError("Invalid gallery plan")
        previous = bool(event.payload.get("dispatch_started"))
        try:
            product, external, version, raw = self._source(event.aggregate_id)
            if version != CatalogVersion.V3 or external != event.payload["external_id"]:
                raise ValueError("Wix gallery identity changed")
            if any(v.attributes.get("wix_variant_add") for v in self._repo.list_variants(event.aggregate_id)):
                raise ValueError("Earlier variant operation requires reconciliation")
        except (ValueError, KeyError):
            self._state(event, "needs_review" if previous else "conflict", "Wix gallery source changed")
            return
        if verify_gallery(raw, plan):
            self._confirm_gallery(event, raw)
            return
        if read_only or previous:
            self._state(event, "needs_review", "Previous Wix gallery outcome unconfirmed")
            return
        try:
            if (str(raw["revision"]) != event.payload["revision"]
                    or not set(plan["uploaded"]) <= {row["id"] for row in self._uploaded_choices(product)}
                    or plan_gallery(raw, [i["id"] for i in plan["after"]], plan["choice_media"], plan["uploaded"]) != plan):
                raise ValueError("Wix gallery changed")
        except ValueError:
            self._state(event, "conflict", "Wix gallery changed; review again")
            return
        with session_scope(self._factory) as session:
            persisted = session.scalar(select(OutboxEvent).where(OutboxEvent.id == event.id).with_for_update())
            if persisted is None:
                raise RuntimeError("Gallery request missing")
            started = bool(persisted.payload.get("dispatch_started"))
            if not started:
                persisted.payload = {**persisted.payload, "dispatch_started": True}
        if started:
            self._state(event, "needs_review", "Previous Wix gallery outcome unconfirmed")
            return
        self._state(event, "dispatching")
        try:
            if plan["options"] != plan["old_options"]:
                self._wix.patch_reviewed_gallery(external, revision=str(event.payload["revision"]), items=plan["after"],
                    options=plan["options"], variants=plan["variants"])
            else:
                self._wix.patch_reviewed_gallery(external, revision=str(event.payload["revision"]), items=plan["after"])
        except Exception:
            pass
        try:
            _, parent, version, confirmed = self._source(event.aggregate_id)
            if parent != external or version != CatalogVersion.V3 or not verify_gallery(confirmed, plan):
                raise ValueError("Wix gallery differs")
        except Exception:
            self._state(event, "needs_review", "Wix gallery readback did not confirm review")
            return
        self._confirm_gallery(event, confirmed)

    def _confirm_gallery(self, event: OutboxEvent, raw: dict[str, Any]) -> None:
        images, complete = gallery_assets(raw)
        if not complete:
            self._state(event, "needs_review", "Wix gallery cache evidence incomplete")
            return
        with session_scope(self._factory) as session:
            product = session.scalar(select(Product).where(Product.id == event.aggregate_id).with_for_update())
            if product is None:
                raise KeyError("Product missing")
            pending = product.attributes.get("wix_edit")
            if not isinstance(pending, dict) or pending.get("event_id") != str(event.id) or pending.get("state") == "confirmed":
                return
            repo = ProductHubRepository(session)
            mappings = [m for m in repo.list_channel_mappings(entity_type="product", internal_entity_id=product.id) if m.channel == "wix"]
            if len(mappings) != 1 or canonical_wix_id(mappings[0].external_id) != event.payload["external_id"]:
                raise WixEditConflict("Mapping changed during readback")
            repo.sync_wix_image_assets(product.id, images=images, mark_stale=True)
            repo.update_product(product.id, expected_row_version=product.row_version,
                attributes={**product.attributes, "wix_edit": {**pending, "state": "confirmed",
                    "message": "Wix gallery readback confirmed"}})
            repo.record_audit(actor_type="system", actor_id="wix-edit", entity_type="product", entity_id=product.id,
                action="wix_gallery_edit.confirmed", changed_fields=["media"],
                after_data={"event_id": str(event.id)})

    def upload_preview(self, product_id: uuid.UUID) -> dict[str, Any]:
        product, external, version, raw = self._source(product_id)
        if version != CatalogVersion.V3:
            raise ValueError("Media upload requires Wix V3")
        candidates = []
        receipts = product.attributes.get("wix_uploaded_media", {})
        uploaded_sources = {(row.get("asset_id"), row.get("sha256"))
                            for row in receipts.values() if isinstance(row, dict)} if isinstance(receipts, dict) else set()
        for asset in self._repo.list_assets(product_id):
            try:
                witness = approved_image_witness(asset)
            except ValueError:
                continue
            if (witness["asset_id"], witness["sha256"]) in uploaded_sources:
                continue
            candidates.append({**witness, "name": asset.original_filename or asset.role})
        state = {"external_id": external, "revision": str(raw["revision"]),
                 "items": gallery(raw), "candidates": candidates}
        return {**state, "row_version": product.row_version, "base_token": _digest(state),
                "can_write": self._write_enabled(), "pending": self.operation(product_id)}

    def submit_upload(self, product_id: uuid.UUID, *, expected_row_version: int,
                      base_token: str, asset_id: uuid.UUID) -> uuid.UUID:
        if not self._write_enabled():
            raise RuntimeError("Wix catalog writes disabled")
        preview = self.upload_preview(product_id)
        if preview["row_version"] != expected_row_version:
            raise OptimisticLockError("Product changed")
        if preview["base_token"] != base_token:
            raise WixEditConflict("Wix or asset changed; review again")
        asset = self._repo.get_asset(asset_id)
        if asset is None or asset.product_id != product_id:
            raise KeyError("Product asset not found")
        witness = approved_image_witness(asset)
        if not any(row["asset_id"] == str(asset_id) and row["row_version"] == witness["row_version"] for row in preview["candidates"]):
            raise WixEditConflict("Asset changed")
        if len(preview["items"]) >= 50:
            raise ValueError("Gallery full")
        with session_scope(self._factory) as session:
            product = session.get(Product, product_id)
            if product is None or product.row_version != expected_row_version:
                raise OptimisticLockError("Product changed")
            pending = product.attributes.get("wix_edit")
            if isinstance(pending, dict) and pending.get("state") in {"queued", "dispatching", "needs_review"}:
                raise WixEditConflict("A Wix edit is already pending")
            event = append_outbox_event(session, aggregate_type="product", aggregate_id=product_id,
                event_type=EVENT_TYPE, payload={"media_upload": True, "external_id": preview["external_id"],
                    "revision": preview["revision"], "before": preview["items"], "witness": witness, "dispatch_started": False})
            claimed = session.scalar(update(Product).where(Product.id == product_id, Product.row_version == expected_row_version)
                .values(attributes={**product.attributes, "wix_edit": {"event_id": str(event.id), "state": "queued",
                    "media_upload": True, "asset_id": str(asset_id)}}, row_version=expected_row_version + 1).returning(Product.id))
            if claimed is None:
                raise OptimisticLockError("Product changed")
            return event.id

    def _dispatch_media_upload(self, event: OutboxEvent, *, read_only: bool = False) -> None:
        payload = event.payload
        witness = payload.get("witness")
        if not isinstance(witness, dict):
            raise ValueError("Invalid media witness")
        identity = payload.get("file_id")
        previous = bool(payload.get("dispatch_started"))
        try:
            _, external, version, raw = self._source(event.aggregate_id)
            if version != CatalogVersion.V3 or external != payload["external_id"]:
                raise ValueError("Wix media source changed")
            if any(v.attributes.get("wix_variant_add") for v in self._repo.list_variants(event.aggregate_id)):
                raise ValueError("Earlier variant operation requires reconciliation")
            asset = self._repo.get_asset(uuid.UUID(witness["asset_id"]))
            digital = bool(payload.get("digital_upload"))
            if digital:
                _, _, _, _, _, _, token = self._variant_source(event.aggregate_id, uuid.UUID(witness["variant_id"]))
                if token != payload["variant_token"] and not previous:
                    raise ValueError("Reviewed variant changed")
            if asset is None or asset.product_id != event.aggregate_id or (
                sales_pdf_witness(asset, variant_id=uuid.UUID(witness["variant_id"])) if digital else approved_image_witness(asset)
            ) != witness:
                raise ValueError("Asset changed")
        except (ValueError, KeyError):
            self._state(event, "needs_review" if previous else "conflict", "Reviewed media source changed")
            return
        if not isinstance(identity, str):
            if previous or read_only:
                self._state(event, "needs_review", "Upload outcome unknown; no automatic duplicate")
                return
            if str(raw["revision"]) != payload["revision"] or gallery(raw) != payload["before"]:
                self._state(event, "conflict", "Wix gallery changed before upload")
                return
            content = load_sales_pdf(asset, witness) if digital else load_approved_image(asset, witness)
            with session_scope(self._factory) as session:
                persisted = session.scalar(select(OutboxEvent).where(OutboxEvent.id == event.id).with_for_update())
                if persisted is None or persisted.payload.get("dispatch_started"):
                    raise RuntimeError("Upload already claimed")
                persisted.payload = {**persisted.payload, "dispatch_started": True}
            self._state(event, "dispatching")
            try:
                identity = self._wix.upload_reviewed_media(content=content, filename=f"xw-{asset.id}.pdf" if digital else f"xw-{asset.id}.jpg",
                    mime_type="application/pdf" if digital else "image/jpeg", private=digital, correlation_id=str(event.id))
            except Exception:
                self._state(event, "needs_review", "Upload outcome unknown; no automatic duplicate")
                return
            with session_scope(self._factory) as session:
                persisted = session.get(OutboxEvent, event.id)
                if persisted is None:
                    raise RuntimeError("Upload request missing")
                persisted.payload = {**persisted.payload, "file_id": identity}
        try:
            descriptor = self._wix.get_media_descriptor(identity)
            if not verify_uploaded_file(descriptor, identity=identity, size=witness["size"], private=digital, media_type="DOCUMENT" if digital else "IMAGE"):
                self._state(event, "needs_review", "Wix media processing or descriptor not confirmed")
                return
        except Exception:
            self._state(event, "needs_review", "Wix media descriptor not confirmed")
            return
        # Upload and assignment are deliberately separate approvals. Record the
        # exact confirmed Wix identity; gallery editing can consume this receipt.
        with session_scope(self._factory) as session:
            product = session.scalar(select(Product).where(Product.id == event.aggregate_id).with_for_update())
            if product is None:
                raise KeyError("Product missing")
            pending = product.attributes.get("wix_edit")
            if not isinstance(pending, dict) or pending.get("event_id") != str(event.id):
                return
            receipt_key = "wix_uploaded_sales_files" if digital else "wix_uploaded_media"
            receipts = product.attributes.get(receipt_key, {})
            if not isinstance(receipts, dict):
                receipts = {}
            repo = ProductHubRepository(session)
            repo.update_product(product.id, expected_row_version=product.row_version,
                attributes={**product.attributes, receipt_key: {**receipts, identity: witness},
                    "wix_edit": {**pending, "state": "confirmed", "message": "Wix private sales file confirmed" if digital else "Wix media upload confirmed; assign in gallery"}})
            repo.record_audit(actor_type="system", actor_id="wix-edit", entity_type="product", entity_id=product.id,
                action="wix_media_upload.confirmed", changed_fields=[receipt_key],
                after_data={"event_id": str(event.id), "file_id": identity})


    def digital_preview(self, product_id: uuid.UUID, variant_id: uuid.UUID) -> dict[str, Any]:
        product, variant, parent, remote_id, raw, row, token = self._variant_source(product_id, variant_id)
        if raw.get("productType") != "DIGITAL":
            raise ValueError("Digital product required")
        receipts = product.attributes.get("wix_uploaded_sales_files", {})
        receipts = receipts if isinstance(receipts, dict) else {}
        candidates, uploaded = [], []
        for asset in self._repo.list_assets(product_id):
            try:
                witness = sales_pdf_witness(asset, variant_id=variant.id)
            except ValueError:
                continue
            matching = [identity for identity, receipt in receipts.items() if receipt == witness]
            if matching:
                for identity in matching:
                    if verify_uploaded_file(self._wix.get_media_descriptor(identity), identity=identity,
                            size=witness["size"], private=True, media_type="DOCUMENT"):
                        uploaded.append({"id": identity, "name": asset.original_filename})
            else:
                candidates.append({**witness, "name": asset.original_filename})
        assigned = row.get("digitalProperties", {}).get("digitalFile", {}).get("id")
        uploaded = [item for item in uploaded if item["id"] != assigned]
        state = {"variant_token": token, "candidates": candidates, "uploaded": uploaded,
                 "has_file": bool(row.get("digitalProperties", {}).get("digitalFile", {}).get("id"))}
        return {**state, "base_token": _digest(state), "row_version": product.row_version,
                "variant_row_version": variant.row_version, "can_write": self._write_enabled() and
                not raw["visible"] and not row["visible"], "pending": self.operation(product_id)}

    def submit_digital_upload(self, product_id: uuid.UUID, variant_id: uuid.UUID, *,
                              expected_row_version: int, base_token: str, asset_id: uuid.UUID) -> uuid.UUID:
        preview = self.digital_preview(product_id, variant_id)
        if not preview["can_write"]:
            raise ValueError("Hide product and variant before uploading sales file")
        if preview["row_version"] != expected_row_version or preview["base_token"] != base_token:
            raise WixEditConflict("Reviewed digital source changed")
        asset = self._repo.get_asset(asset_id)
        if asset is None or asset.product_id != product_id:
            raise KeyError("Sales asset missing")
        witness = sales_pdf_witness(asset, variant_id=variant_id)
        if not any(row["asset_id"] == str(asset_id) and row["row_version"] == witness["row_version"]
                   and row["source_version"] == witness["source_version"] for row in preview["candidates"]):
            raise WixEditConflict("Sales file already uploaded or changed")
        _, _, parent, _, raw, _, token = self._variant_source(product_id, variant_id)
        if token != preview["variant_token"]:
            raise WixEditConflict("Reviewed Wix matrix changed")
        return self._queue_digital(product_id, expected_row_version,
            {"media_upload": True, "digital_upload": True, "external_id": parent,
             "revision": str(raw["revision"]), "before": gallery(raw), "witness": witness,
             "variant_token": token, "dispatch_started": False},
            {"media_upload": True, "digital_upload": True, "variant_id": str(variant_id), "asset_id": str(asset_id)})

    def _queue_digital(self, product_id: uuid.UUID, expected_row_version: int,
                       payload: dict[str, Any], marker: dict[str, Any]) -> uuid.UUID:
        with session_scope(self._factory) as session:
            product = session.get(Product, product_id)
            if product is None or product.row_version != expected_row_version:
                raise OptimisticLockError("Product changed")
            pending = product.attributes.get("wix_edit")
            if isinstance(pending, dict) and pending.get("state") in {"queued", "dispatching", "needs_review"}:
                raise WixEditConflict("A Wix edit is already pending")
            event = append_outbox_event(session, aggregate_type="product", aggregate_id=product_id,
                event_type=EVENT_TYPE, payload=payload)
            claimed = session.scalar(update(Product).where(Product.id == product_id, Product.row_version == expected_row_version)
                .values(attributes={**product.attributes, "wix_edit": {"event_id": str(event.id), "state": "queued", **marker}},
                        row_version=expected_row_version + 1).returning(Product.id))
            if claimed is None:
                raise OptimisticLockError("Product changed")
            return event.id


    def submit_digital_assignment(self, product_id: uuid.UUID, variant_id: uuid.UUID, *,
                                  expected_row_version: int, base_token: str, file_id: str) -> uuid.UUID:
        preview = self.digital_preview(product_id, variant_id)
        if not preview["can_write"]:
            raise ValueError("Hide product and variant before assigning sales file")
        if preview["row_version"] != expected_row_version or preview["base_token"] != base_token:
            raise WixEditConflict("Reviewed digital source changed")
        if not any(row["id"] == file_id for row in preview["uploaded"]):
            raise ValueError("Verified variant sales file required")
        product, variant, parent, remote_id, raw, _, token = self._variant_source(product_id, variant_id)
        if token != preview["variant_token"]:
            raise WixEditConflict("Reviewed Wix matrix changed")
        receipts = product.attributes.get("wix_uploaded_sales_files")
        if not isinstance(receipts, dict) or not isinstance(receipts.get(file_id), dict):
            raise WixEditConflict("Sales file receipt changed")
        witness = receipts[file_id]
        plan = plan_digital_file(raw, variant_id=remote_id, sku=variant.sku, file_id=file_id)
        changes = {"digital_file": True}
        return self._queue_digital(product_id, expected_row_version,
            {"digital_assign": True, "variant_id": str(variant_id), "external_variant_id": remote_id,
             "external_id": parent, "base_token": token, "changes": changes, "plan": plan,
             "file_id": file_id, "witness": witness, "dispatch_started": False},
            {"digital_assign": True, "variant_id": str(variant_id)})
