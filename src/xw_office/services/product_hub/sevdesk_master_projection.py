"""One-way, identity-bound sevDesk master data projection from the Wix catalog.

Unmapped parts are review candidates, never deletion candidates. No inventory,
invoice, tax, cost or internal comment mutation is performed here.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from xw_office.core.database import session_scope
from xw_office.models.product_hub import ProductVariant
from xw_office.models.product_hub_conflicts import ConflictCase
from xw_office.models.product_hub_sync import OutboxEvent, SyncConflict
from xw_office.repositories.product_hub import ProductHubRepository
from xw_office.repositories.product_hub_sync import SyncRepository, append_outbox_event
from xw_office.services.product_hub.outbox_worker import DEFAULT_MAX_ATTEMPTS
from xw_office.services.product_hub.wix_catalog_edit import plain_description
from xw_office.services.product_hub.wix_catalog_import import _decimal, _price
from xw_office.services.product_hub.wix_import import _inline_variants, variant_choices, variant_sku
from xw_office.services.sevdesk.part_client import PartClient
from xw_office.services.wix.identifiers import canonical_wix_id
from xw_office.services.wix.product_details_client import CatalogVersion, WixProductDetailsClient

EVENT_TYPE = "sevdesk.master_projection_requested"


@dataclass(frozen=True)
class ArticlePreview:
    variant_id: uuid.UUID
    part_id: str
    sku: str
    source_token: str
    actual: dict[str, str]
    desired: dict[str, str]
    changes: dict[str, str]


class SevdeskMasterProjection:
    def __init__(self, factory: sessionmaker[Session], *, wix: WixProductDetailsClient, parts: PartClient,
                 write_enabled: Callable[[], bool] = lambda: False,
                 gross_price_enabled: Callable[[], bool] = lambda: False,
                 receipt_text_enabled: Callable[[], bool] = lambda: False,
                 automatic_enabled: Callable[[], bool] = lambda: False,
                 expected_tenant: str = "") -> None:
        self._factory = factory
        self._repo = ProductHubRepository(factory)
        self._sync = SyncRepository(factory)
        self._wix = wix
        self._parts = parts
        self._write_enabled = write_enabled
        self._gross_price_enabled = gross_price_enabled
        self._receipt_text_enabled = receipt_text_enabled
        self._automatic_enabled = automatic_enabled
        self._expected_tenant = expected_tenant

    @property
    def can_write(self) -> bool:
        return self._write_enabled()

    def preview(self, variant_id: uuid.UUID) -> ArticlePreview:
        variant = self._repo.get_variant(variant_id)
        if variant is None:
            raise KeyError("Unknown Hub variant")
        product = self._repo.get_product(variant.product_id)
        if product is None or product.archived_at is not None or product.status == "archived":
            raise ValueError("Archived product is not eligible for master projection")
        mappings = self._repo.list_channel_mappings(entity_type="variant", internal_entity_id=variant_id)
        part_ids = [m.external_id for m in mappings if m.channel == "sevdesk"]
        parents = self._repo.list_channel_mappings(entity_type="product", internal_entity_id=variant.product_id)
        wix_variants = [m for m in mappings if m.channel == "wix"]
        parent_ids = {canonical_wix_id(m.external_id) for m in parents if m.channel == "wix"}
        if len(part_ids) != 1 or len(wix_variants) > 1:
            raise ValueError("Explicit unique variant and article mappings required")
        if wix_variants:
            parent_id = canonical_wix_id(wix_variants[0].external_parent_id)
        elif len(parent_ids) == 1 and len(self._repo.list_variants(variant.product_id)) == 1:
            parent_id = next(iter(parent_ids))
        else:
            raise ValueError("No unique Wix source")
        if not parent_id:
            raise ValueError("No valid Wix source")
        version = self._wix.detect_catalog_version()
        raw = self._wix.get_product_raw(parent_id)
        if version not in {CatalogVersion.V1, CatalogVersion.V3} or not raw or canonical_wix_id(raw.get("id")) != parent_id:
            raise RuntimeError("Wix source unavailable")
        rows = self._wix.query_variants(parent_id, strict=True) if version == CatalogVersion.V3 else _inline_variants(raw)
        if version == CatalogVersion.V3 and not rows:
            raise RuntimeError("Wix variant coverage unavailable")
        if wix_variants:
            external = canonical_wix_id(wix_variants[0].external_id)
            matches = [row for row in rows if canonical_wix_id(row.get("variantId") or row.get("id")) == external]
            if not external or len(matches) != 1:
                raise ValueError("Wix variant identity ambiguous")
            row = matches[0]
        elif len(rows) <= 1:
            row = rows[0] if rows else raw
        else:
            raise ValueError("Missing explicit Wix variant mapping")
        sku = variant_sku(row)
        if not sku or sku.casefold() != variant.sku.casefold():
            raise ValueError("Wix SKU does not match confirmed Hub variant")
        title = raw.get("name")
        if not isinstance(title, str) or not title.strip():
            raise ValueError("Wix title unavailable")
        choices = variant_choices(row)
        if len(rows) > 1 and not choices:
            raise ValueError("Wix variant title incomplete")
        name = title + (" - " + " / ".join(choices.values()) if choices else "")
        part_id = part_ids[0]
        unique = self._parts.find_unique_part_by_sku(sku)
        if unique is None or unique.id != part_id:
            raise ValueError("sevDesk SKU and explicit mapping disagree")
        part = self._parts.get_part_raw_strict(part_id)
        tenant = part.get("sevClient")
        if self._expected_tenant and (not isinstance(tenant, dict) or str(tenant.get("id")) != self._expected_tenant):
            raise ValueError("sevDesk tenant identity does not match configured tenant")
        if str(part.get("partNumber") or "").casefold() != sku.casefold():
            raise ValueError("sevDesk article changed during lookup")
        if not isinstance(part.get("name"), str):
            raise ValueError("sevDesk title unavailable")
        actual = {"name": part["name"]}
        desired = {"name": name}
        if self._receipt_text_enabled():
            description = plain_description(raw)
            text = next((line.strip() for line in (description or "").splitlines() if line.strip()), "")
            # A short receipt line, not an arbitrary full shop description.
            if text and len(text) <= 200 and "text" in part:
                actual["text"] = str(part["text"] or "")
                desired["text"] = text
        # Enable only after the tenant's gross EUR price contract is verified.
        if self._gross_price_enabled():
            amount, currency = _price(row, raw)
            current = _decimal(part.get("priceGross"))
            tax = _decimal(part.get("taxRate"))
            if amount is None or currency.upper() != "EUR" or current is None or tax is None:
                raise ValueError("Gross EUR price or sevDesk tax unavailable")
            if amount > Decimal("99999999.99") or amount != amount.quantize(Decimal("0.01")):
                raise ValueError("Wix price has unsupported decimal precision")
            actual["priceGross"] = format(current.normalize(), "f")
            desired["priceGross"] = format(amount.normalize(), "f")
        token = hashlib.sha256(json.dumps({
            "parent": parent_id, "version": version.value, "revision": raw.get("revision"),
            "variant": row, "title": title, "part_id": part_id, "actual": actual, "sku": sku,
            "tax": part.get("taxRate") if "priceGross" in desired else None,
            "tenant": tenant,
        }, sort_keys=True, default=str).encode()).hexdigest()
        return ArticlePreview(variant_id, part_id, sku, token, actual, desired,
                              {key: value for key, value in desired.items() if actual[key] != value})

    def operation(self, variant_id: uuid.UUID) -> dict[str, Any] | None:
        variant = self._repo.get_variant(variant_id)
        value = variant.attributes.get("sevdesk_projection") if variant else None
        if not isinstance(value, dict):
            return None
        state = dict(value)
        if state.get("state") in {"queued", "dispatching"}:
            event = self._sync.get_outbox_event(uuid.UUID(str(state["event_id"])))
            if event is not None and event.attempts >= DEFAULT_MAX_ATTEMPTS:
                state["state"] = "needs_review"
        return state

    def submit(self, variant_id: uuid.UUID, *, source_token: str, changes: dict[str, str], automatic: bool = False) -> uuid.UUID:
        if not self._write_enabled() or (automatic and not self._automatic_enabled()):
            raise RuntimeError("sevDesk master projection disabled")
        preview = self.preview(variant_id)
        if preview.source_token != source_token or not changes or changes != preview.changes:
            raise ValueError("sevDesk preview changed; review again")
        with session_scope(self._factory) as session:
            variant = session.scalar(select(ProductVariant).where(ProductVariant.id == variant_id).with_for_update())
            if variant is None:
                raise KeyError("Unknown Hub variant")
            pending = variant.attributes.get("sevdesk_projection")
            if isinstance(pending, dict) and pending.get("state") in {"queued", "dispatching", "needs_review"}:
                raise ValueError("Previous sevDesk operation requires verification")
            event = append_outbox_event(session, aggregate_type="variant", aggregate_id=variant_id,
                                        event_type=EVENT_TYPE, payload={"source_token": source_token,
                                        "part_id": preview.part_id, "changes": changes, "dispatch_started": False,
                                        "automatic": automatic})
            claimed = session.scalar(update(ProductVariant).where(
                ProductVariant.id == variant_id, ProductVariant.row_version == variant.row_version,
            ).values(attributes={**variant.attributes, "sevdesk_projection": {
                "event_id": str(event.id), "state": "queued", "changes": changes,
            }}, row_version=variant.row_version + 1).returning(ProductVariant.id))
            if claimed is None:
                raise ValueError("Variant changed; review again")
            return event.id

    def _state(self, event: OutboxEvent, state: str) -> None:
        with session_scope(self._factory) as session:
            variant = session.scalar(select(ProductVariant).where(ProductVariant.id == event.aggregate_id).with_for_update())
            if variant is None:
                raise KeyError("Unknown Hub variant")
            pending = variant.attributes.get("sevdesk_projection")
            if not isinstance(pending, dict) or pending.get("event_id") != str(event.id):
                return
            repo = ProductHubRepository(session)
            repo.update_variant(variant.id, expected_row_version=variant.row_version,
                                attributes={**variant.attributes, "sevdesk_projection": {**pending, "state": state}})
            repo.record_audit(actor_type="system", actor_id="sevdesk-projection", entity_type="variant",
                              entity_id=variant.id, action=f"sevdesk_projection.{state}", changed_fields=[],
                              after_data={"event_id": str(event.id), "part_id": event.payload.get("part_id"),
                                          "changes": event.payload.get("changes")})

    def dispatch(self, event: OutboxEvent) -> None:
        if event.event_type != EVENT_TYPE or not self._write_enabled():
            raise RuntimeError("sevDesk master projection disabled or invalid")
        if event.payload.get("automatic") and not self._automatic_enabled():
            self._state(event, "conflict")
            return
        if event.payload.get("automatic") and self._has_review_hold(event.aggregate_id):
            self._state(event, "conflict")
            return
        operation = self.operation(event.aggregate_id)
        if not operation or operation.get("event_id") != str(event.id) or operation["state"] == "confirmed":
            return
        preview = self.preview(event.aggregate_id)
        changes = event.payload.get("changes")
        if not isinstance(changes, dict) or not changes or not set(changes) <= {"name", "priceGross", "text"}:
            raise ValueError("Invalid sevDesk projection payload")
        if preview.part_id != event.payload.get("part_id") or any(preview.desired.get(k) != v for k, v in changes.items()):
            self._state(event, "needs_review" if event.payload.get("dispatch_started") else "conflict")
            return
        if all(preview.actual.get(k) == v for k, v in changes.items()):
            self._record_differences(preview)
            self._state(event, "confirmed")
            return
        if event.payload.get("dispatch_started"):
            self._state(event, "needs_review")
            return
        if preview.source_token != event.payload.get("source_token"):
            self._state(event, "conflict")
            return
        with session_scope(self._factory) as session:
            persisted = session.scalar(select(OutboxEvent).where(OutboxEvent.id == event.id).with_for_update())
            if persisted is None:
                raise KeyError("Missing projection event")
            started = bool(persisted.payload.get("dispatch_started"))
            if not started:
                persisted.payload = {**persisted.payload, "dispatch_started": True}
        if started:
            self._state(event, "needs_review")
            return
        self._state(event, "dispatching")
        try:
            fields = {key: float(value) if key == "priceGross" else value for key, value in changes.items()}
            self._parts.update_reviewed_master_fields(preview.part_id, fields)
        except Exception:
            pass  # Response loss does not prove non-application.
        self.recheck(event.aggregate_id)

    def recheck(self, variant_id: uuid.UUID) -> dict[str, Any] | None:
        operation = self.operation(variant_id)
        if not operation or operation.get("state") not in {"dispatching", "needs_review"}:
            return operation
        event = self._sync.get_outbox_event(uuid.UUID(str(operation["event_id"])))
        if event is None:
            return operation
        if event.attempts >= DEFAULT_MAX_ATTEMPTS and not event.payload.get("dispatch_started"):
            self._state(event, "conflict")
            return self.operation(variant_id)
        try:
            preview = self.preview(variant_id)
        except Exception:
            self._state(event, "needs_review")
        else:
            changes = event.payload.get("changes")
            if isinstance(changes, dict) and changes and preview.part_id == event.payload["part_id"] and all(preview.actual.get(k) == v for k, v in changes.items()):
                self._record_differences(preview)
                self._state(event, "confirmed")
            else:
                self._state(event, "needs_review")
        return self.operation(variant_id)

    def review_unmapped_articles(self) -> list[dict[str, Any]]:
        """Complete read-only comparison; unlinked does NOT imply unused."""
        mapped = {m.external_id for entity in ("product", "variant") for m in
                  self._repo.list_channel_mappings_by_channel(channel="sevdesk", entity_type=entity)}
        return [{"part_id": str(row["id"]), "sku": str(row.get("partNumber") or ""),
                 "name": str(row.get("name") or ""), "status": row.get("status"),
                 "reason": "unmapped_usage_unknown"}
                for row in self._parts.fetch_parts_complete() if str(row["id"]) not in mapped]

    def scan_differences(self) -> dict[str, Any]:
        """Read current mapped variants; incomplete reads never clear a case."""
        checked = differences = 0
        errors: list[dict[str, str]] = []
        for mapping in self._repo.list_channel_mappings_by_channel(channel="sevdesk", entity_type="variant"):
            try:
                preview = self.preview(mapping.internal_entity_id)
                self._record_differences(preview)
                checked += 1
                differences += len(preview.changes)
            except (ValueError, KeyError, RuntimeError):
                errors.append({"variant_id": str(mapping.internal_entity_id), "reason": "source_or_mapping_unavailable"})
            except Exception:
                errors.append({"variant_id": str(mapping.internal_entity_id), "reason": "provider_read_failed"})
        return {"variants_checked": checked, "differences_found": differences, "errors": errors}

    def _record_differences(self, preview: ArticlePreview) -> None:
        for field, desired in preview.desired.items():
            self._sync.upsert_scanned_conflict(
                channel="sevdesk", entity_type="variant", internal_entity_id=preview.variant_id,
                field_name=field, hub_value=desired, external_value=preview.actual[field],
            )

    def enqueue_approved_differences(self) -> dict[str, int]:
        """Run only after explicit operator approval of the recurring contract.

        Existing conflicts and ambiguous attempts are never automatically
        restarted; a fresh human review is required. No remote writes here.
        """
        if not self.can_write or not self._automatic_enabled():
            raise RuntimeError("sevDesk master projection disabled")
        report = {"checked": 0, "queued": 0, "equal": 0, "review_required": 0, "errors": 0}
        for mapping in self._repo.list_channel_mappings_by_channel(channel="sevdesk", entity_type="variant"):
            variant_id = mapping.internal_entity_id
            try:
                preview = self.preview(variant_id)
                self._record_differences(preview)
                report["checked"] += 1
                state = (self.operation(variant_id) or {}).get("state")
                if state in {"needs_review", "dispatching"}:
                    state = (self.recheck(variant_id) or {}).get("state")
                if state not in {None, "confirmed"} or self._has_review_hold(variant_id):
                    report["review_required"] += 1
                elif not preview.changes:
                    report["equal"] += 1
                else:
                    self.submit(variant_id, source_token=preview.source_token, changes=preview.changes, automatic=True)
                    report["queued"] += 1
            except Exception:
                report["errors"] += 1
        return report

    def _has_review_hold(self, variant_id: uuid.UUID) -> bool:
        """Do not override explicit exceptions or deferred review decisions."""
        with session_scope(self._factory) as session:
            return session.scalar(select(ConflictCase.id).join(
                SyncConflict, ConflictCase.origin_sync_conflict_id == SyncConflict.id,
            ).where(ConflictCase.variant_id == variant_id, SyncConflict.channel == "sevdesk",
                    ConflictCase.status.in_(("WAITING", "IGNORED", "RESOLVED")),
                    ConflictCase.resolution_type.in_(("INTENTIONAL_DIFFERENCE", "IGNORE", "SNOOZE"))
                    | (ConflictCase.status == "WAITING")).limit(1)) is not None
