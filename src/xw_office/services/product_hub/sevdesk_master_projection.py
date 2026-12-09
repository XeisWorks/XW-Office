"""One-way, identity-bound sevDesk master data projection from the Wix catalog.

Unmapped parts are review candidates, never deletion candidates. No inventory,
invoice, cost or internal comment mutation is performed here; accounting corrections require explicit review.
"""
from __future__ import annotations

import hashlib
import datetime
import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from xw_office.core.database import session_scope
from xw_office.models.product_hub import ProductVariant, ChannelMapping
from xw_office.models.product_hub_conflicts import ConflictCase
from xw_office.models.product_hub_sync import OutboxEvent, SyncConflict
from xw_office.repositories.product_hub import ProductHubRepository
from xw_office.repositories.product_hub_sync import SyncRepository, append_outbox_event
from xw_office.services.product_hub.outbox_worker import DEFAULT_MAX_ATTEMPTS
from xw_office.services.product_hub.onboarding import part_receipt_text
from xw_office.services.product_hub.wix_catalog_edit import plain_description
from xw_office.services.product_hub.wix_catalog_import import _decimal, _price
from xw_office.services.product_hub.wix_import import _inline_variants, variant_choices, variant_sku
from xw_office.services.sevdesk.part_client import PartClient
from xw_office.services.wix.identifiers import canonical_wix_id
from xw_office.services.wix.product_details_client import CatalogVersion, WixProductDetailsClient

EVENT_TYPE = "sevdesk.master_projection_requested"
EXPLICIT_ACCOUNTING_FIELDS = frozenset({"taxRate", "category", "unity"})
PROJECTABLE_FIELDS = frozenset({"name", "text", "priceGross"}) | EXPLICIT_ACCOUNTING_FIELDS


@dataclass(frozen=True)
class ArticlePreview:
    variant_id: uuid.UUID
    part_id: str
    sku: str
    source_token: str
    actual: dict[str, str]
    desired: dict[str, str]
    changes: dict[str, str]
    accounting_candidate: dict[str, str] | None = None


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
            if parent_ids and parent_ids != {parent_id}:
                raise ValueError("Variant parent mapping disagrees with product")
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
        contract = variant.attributes.get("sevdesk_onboarding_contract")
        verified_contract = isinstance(contract, dict) and contract.get("tenant") == self._expected_tenant and bool(self._expected_tenant) and contract.get("part_id") == part_id
        if isinstance(contract, dict) and not verified_contract:
            raise ValueError("Reviewed article contract no longer matches tenant or part")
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
        if verified_contract:
            assert isinstance(contract, dict)
            approved = contract.get("desired_fields")
            if not isinstance(approved, dict):
                raise ValueError("Incomplete reviewed article contract")
            if not self._gross_price_enabled():
                raise ValueError("Article accounting contract requires verified gross prices")
            # Category, unit and tax come only from the reviewed internal
            # accounting assignment, never inferred from another article.
            for field in ("category", "unity"):
                expected = str(contract.get(field) or "")
                if not expected.isdecimal() or field not in part:
                    raise ValueError("Article accounting identity unavailable")
                value = part[field]
                if value is not None and (not isinstance(value, dict) or not str(value.get("id") or "").isdecimal()):
                    raise ValueError("Article accounting identity malformed")
                actual[field] = str(value.get("id")) if isinstance(value, dict) else ""
                desired[field] = expected
            expected_tax = _decimal(contract.get("taxRate"))
            actual_tax = _decimal(part.get("taxRate"))
            if expected_tax is None or actual_tax is None or expected_tax > 100 or actual_tax > 100:
                raise ValueError("Article tax unavailable")
            actual["taxRate"] = format(actual_tax.normalize(), "f")
            desired["taxRate"] = format(expected_tax.normalize(), "f")
            fallback = approved.get("text")
            if not isinstance(fallback, str) or not isinstance(part.get("text"), str):
                raise ValueError("Article receipt text unavailable")
            actual["text"] = part["text"]
            desired["text"] = part_receipt_text(raw, fallback=fallback) if self._receipt_text_enabled() else fallback
        candidate = None
        if contract is None and self._expected_tenant.isdecimal() and self._gross_price_enabled():
            category, unity = part.get("category"), part.get("unity")
            tax = _decimal(part.get("taxRate"))
            if (isinstance(category, dict) and str(category.get("id", "")).isdecimal()
                    and isinstance(unity, dict) and str(unity.get("id", "")).isdecimal()
                    and tax is not None and 0 <= tax <= 100 and isinstance(part.get("text"), str)):
                candidate = {"category": str(category["id"]), "unity": str(unity["id"]),
                             "taxRate": format(tax.normalize(), "f"), "text": part["text"]}
        token = hashlib.sha256(json.dumps({
            **({"accounting_candidate": candidate} if candidate is not None else {}),
            "parent": parent_id, "version": version.value, "revision": raw.get("revision"),
            "variant": row, "title": title, "part_id": part_id, "actual": actual, "desired": desired, "sku": sku,
            "tax": part.get("taxRate") if "priceGross" in desired else None,
            "tenant": tenant,
        }, sort_keys=True, default=str).encode()).hexdigest()
        changes = {key: value for key, value in desired.items() if actual[key] != value}
        # Tax changes must preserve the reviewed gross amount even where equal.
        if "taxRate" in changes:
            changes["priceGross"] = desired["priceGross"]
        return ArticlePreview(variant_id, part_id, sku, token, actual, desired, changes, candidate)

    def approve_existing_accounting(self, variant_id: uuid.UUID, *, source_token: str,
                                    fields: dict[str, str]) -> ArticlePreview:
        """Bind a reviewed existing accounting assignment locally; never PUT a Part."""
        with session_scope(self._factory) as session:
            variant = session.scalar(select(ProductVariant).where(ProductVariant.id == variant_id).with_for_update())
            if variant is None:
                raise KeyError("Unknown Hub variant")
            pending = variant.attributes.get("sevdesk_projection")
            if isinstance(pending, dict) and pending.get("state") in {"queued", "dispatching", "needs_review"}:
                raise ValueError("Previous sevDesk operation requires verification")
            if variant.attributes.get("sevdesk_onboarding_contract") is not None:
                raise ValueError("Accounting assignment already reviewed")
            preview = self.preview(variant_id)
            if preview.source_token != source_token or not preview.accounting_candidate or fields != preview.accounting_candidate:
                raise ValueError("Accounting preview changed or incomplete; review again")
            self._parts.verify_onboarding_scope(expected_tenant=self._expected_tenant,
                                                unity_id=fields["unity"], category_id=fields["category"])
            # Verify the exact article again after the inventory lookup.
            fresh = self.preview(variant_id)
            if fresh.source_token != source_token:
                raise ValueError("Accounting preview changed; review again")
            contract: dict[str, object] = {"tenant": self._expected_tenant, "part_id": fresh.part_id,
                        **{key: fields[key] for key in EXPLICIT_ACCOUNTING_FIELDS},
                        "desired_fields": {**fresh.desired, **fields},
                        "confirmed_fields": {**fields, "partNumber": fresh.sku},
                        "review_fields": list(fresh.changes)}
            repo = ProductHubRepository(session)
            repo.update_variant(variant.id, expected_row_version=variant.row_version,
                                attributes={**variant.attributes, "sevdesk_onboarding_contract": contract})
            repo.record_audit(actor_type="user", actor_id="product-hub", entity_type="variant",
                              entity_id=variant.id, action="sevdesk_projection.accounting_approved",
                              changed_fields=["sevdesk_onboarding_contract"], after_data=contract)
        return self.preview(variant_id)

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
        if automatic and set(changes) & EXPLICIT_ACCOUNTING_FIELDS:
            raise ValueError("Accounting corrections require explicit review")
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
                                        "part_id": preview.part_id, "changes": changes, "desired": preview.desired, "dispatch_started": False,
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
        requested_changes = event.payload.get("changes")
        if event.payload.get("automatic") and isinstance(requested_changes, dict) and set(requested_changes) & EXPLICIT_ACCOUNTING_FIELDS:
            self._state(event, "conflict")
            return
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
        if not isinstance(changes, dict) or not changes or not set(changes) <= PROJECTABLE_FIELDS:
            raise ValueError("Invalid sevDesk projection payload")
        reviewed = event.payload.get("desired")
        expected = reviewed if isinstance(reviewed, dict) else changes
        if preview.part_id != event.payload.get("part_id") or any(preview.desired.get(k) != v for k, v in expected.items()):
            self._state(event, "needs_review" if event.payload.get("dispatch_started") else "conflict")
            return
        if all(preview.actual.get(k) == v for k, v in expected.items()):
            self._record_differences(preview)
            self._state(event, "confirmed")
            return
        if event.payload.get("dispatch_started"):
            self._state(event, "needs_review")
            return
        if preview.source_token != event.payload.get("source_token"):
            self._state(event, "conflict")
            return
        if set(changes) & EXPLICIT_ACCOUNTING_FIELDS:
            self._parts.verify_onboarding_scope(expected_tenant=self._expected_tenant,
                unity_id=preview.desired["unity"], category_id=preview.desired["category"])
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
            fields: dict[str, Any] = {}
            for key, value in changes.items():
                if key in {"priceGross", "taxRate"}:
                    fields[key] = float(value)
                elif key in {"category", "unity"}:
                    fields[key] = {"id": value, "objectName": "Category" if key == "category" else "Unity"}
                else:
                    fields[key] = value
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
            reviewed = event.payload.get("desired")
            expected = reviewed if isinstance(reviewed, dict) else changes
            if isinstance(expected, dict) and expected and preview.part_id == event.payload["part_id"] and all(preview.actual.get(k) == v and preview.desired.get(k) == v for k, v in expected.items()):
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
        self._refresh_confirmed_contract(preview)

    def _refresh_confirmed_contract(self, preview: ArticlePreview) -> None:
        required = {"name", "text", "priceGross", "taxRate", "category", "unity"}
        if not required <= set(preview.desired):
            return
        with session_scope(self._factory) as session:
            variant = session.scalar(select(ProductVariant).where(ProductVariant.id == preview.variant_id).with_for_update())
            if variant is None:
                return
            contract = variant.attributes.get("sevdesk_onboarding_contract")
            if not isinstance(contract, dict) or contract.get("part_id") != preview.part_id or contract.get("tenant") != self._expected_tenant:
                return
            if any(str(contract.get(field)) != preview.desired[field] for field in ("category", "unity", "taxRate")):
                return  # Assignment changed during the provider read.
            mapping = session.scalar(select(ChannelMapping).where(
                ChannelMapping.channel == "sevdesk", ChannelMapping.entity_type == "variant",
                ChannelMapping.internal_entity_id == variant.id, ChannelMapping.external_id == preview.part_id,
            ))
            if mapping is None:
                return
            differences = [key for key, value in preview.desired.items() if preview.actual.get(key) != value]
            confirmed = {key: value for key, value in preview.desired.items() if key not in differences}
            confirmed["partNumber"] = preview.sku
            refreshed = {**contract, "confirmed_fields": confirmed, "review_fields": differences}
            if refreshed != contract:
                ProductHubRepository(session).update_variant(variant.id, expected_row_version=variant.row_version,
                    attributes={**variant.attributes, "sevdesk_onboarding_contract": refreshed})
            mapping.sync_status = "conflict" if differences else "synced"
            mapping.last_pulled_at = datetime.datetime.now(datetime.UTC)
            if not differences:
                mapping.last_success_at = mapping.last_pulled_at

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
                elif set(preview.changes) & EXPLICIT_ACCOUNTING_FIELDS:
                    report["review_required"] += 1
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
