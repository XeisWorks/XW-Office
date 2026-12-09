"""Transactional queue for reviewed product and variant onboarding requests.

Persist the exact reviewed input and inactive draft together. Delivery uses
the existing Wix-first reconciliation and creation claims, not a new provider
write implementation. An incomplete operation remains retryable after restart.
"""
from __future__ import annotations

import datetime
import uuid
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import asdict
from decimal import Decimal
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from xw_office.core.database import session_scope
from xw_office.models.product_hub import ProductVariant
from xw_office.models.product_hub_sync import OutboxEvent
from xw_office.repositories.product_hub import ProductHubRepository, normalize_sku
from xw_office.repositories.product_hub_sync import append_outbox_event
from xw_office.repositories.settings_kv import SettingKvRepository
from xw_office.services.product_hub.onboarding import ProductOnboardingService, ProductOnboardingResult, VariantOnboardingResult
from xw_office.services.product_hub.outbox_worker import DEFAULT_MAX_ATTEMPTS

EVENT_TYPE = "product.onboarding_requested"


class OnboardingQueue:
    def __init__(self, factory: sessionmaker[Session], *, service: ProductOnboardingService,
                 write_enabled: Callable[[], bool]) -> None:
        self._factory = factory
        self._service = service
        self._enabled = write_enabled

    @property
    def enabled(self) -> bool:
        return self._enabled()

    def submit(self, *, product_id: uuid.UUID | None = None, _session: Session | None = None,
               _depends_on: uuid.UUID | None = None, **values: Any) -> dict[str, object]:
        if not self._enabled():
            raise RuntimeError("Product onboarding disabled")
        values = dict(values)
        values["sku"] = normalize_sku(values["sku"])
        values["name"] = str(values["name"]).strip()
        if not values["sku"] or len(values["sku"]) > 40 or not values["name"]:
            raise ValueError("SKU and title are required")
        price, tax = values["price_gross"], values["tax_rate"]
        if not price.is_finite() or price < 0 or price != price.quantize(Decimal("0.01")) or not tax.is_finite() or not 0 <= tax <= 100:
            raise ValueError("Invalid price or tax rate")
        if not str(values.get("sevdesk_category_id") or "").strip():
            raise ValueError("sevDesk category required")
        weight = values.get("weight_grams")
        if weight is not None and (not weight.is_finite() or weight < 0):
            raise ValueError("Invalid weight")
        resume_key = "resume_variant_id" if product_id else "resume_product_id"
        resume_id = values.pop(resume_key, None)
        if not product_id:
            values["product_type"] = str(values["product_type"]).casefold()
            values["brand_name"] = str(values.get("brand_name") or "").strip()
            if len(values["name"]) > 80 or len(values["brand_name"]) > 50:
                raise ValueError("Wix title or brand exceeds supported length")
            if values["product_type"] == "digital" and weight is not None:
                raise ValueError("Digital products do not carry shipping weight")
        payload_values = {k: str(v.normalize()) if isinstance(v, Decimal) else v for k, v in values.items()}
        with (nullcontext(_session) if _session is not None else session_scope(self._factory)) as session:
            repo = ProductHubRepository(session)
            # A lost HTTP response may be retried with the same input. Never
            # adopt an unrelated existing SKU or overwrite a different request.
            resolved = repo.resolve_sku(values["sku"])
            if resolved and resolved.matched_via != "sku":
                raise ValueError("SKU is a historical alias")
            existing_variant = resolved.variant if resolved else None
            if existing_variant is not None:
                state = existing_variant.attributes.get("onboarding")
                if isinstance(state, dict):
                    event = session.get(OutboxEvent, uuid.UUID(str(state["event_id"])))
                    if event and event.payload.get("values") == payload_values and event.payload.get("parent_id") == (str(product_id) if product_id else None):
                        if resume_id and resume_id != (existing_variant.id if product_id else existing_variant.product_id):
                            raise ValueError("Resume identity changed")
                        return self._result(event, existing_variant)
                    raise ValueError("A different onboarding operation already owns this SKU")
            if product_id:
                for key in ("option_name", "option_value", "existing_default_option_value"):
                    if not str(values.get(key) or "").strip():
                        raise ValueError("Variant options required")
                product, variant, _ = self._service._ensure_hub_variant(
                    product_id=product_id, sku=values["sku"], name=values["name"],
                    option_name=values["option_name"], option_value=values["option_value"],
                    existing_default_option_value=values["existing_default_option_value"],
                    price_gross=price, tax_rate=tax, weight_grams=weight,
                    resume_variant_id=resume_id, session=session,
                )
            else:
                values["product_type"] = str(values["product_type"]).casefold()
                if values["product_type"] not in {"physical", "digital"}:
                    raise ValueError("Invalid product type")
                product, variant, _ = self._service._ensure_hub_product(
                    sku=values["sku"], name=values["name"], product_type=values["product_type"],
                    price_gross=price, tax_rate=tax, brand_name=values.get("brand_name", ""),
                    category=values.get("category", ""), weight_grams=weight,
                    resume_product_id=resume_id, session=session,
                )
            event = append_outbox_event(session, aggregate_type="product_variant", aggregate_id=variant.id,
                event_type=EVENT_TYPE, payload={"values": payload_values, "parent_id": str(product_id) if product_id else None,
                    "product_id": str(product.id), "variant_id": str(variant.id),
                    "depends_on": str(_depends_on) if _depends_on else None})
            attributes = {**variant.attributes, **({"wix_digital_file_confirmed": False} if product.product_type == "digital" else {}), "onboarding": {
                "event_id": str(event.id), "state": "queued",
                "channels": [{"channel": "wix", "state": "queued"}, {"channel": "sevdesk", "state": "blocked"}],
            }}
            claimed = session.scalar(update(ProductVariant).where(
                ProductVariant.id == variant.id, ProductVariant.row_version == variant.row_version,
            ).values(attributes=attributes, row_version=variant.row_version + 1).returning(ProductVariant.id))
            if claimed is None:
                raise ValueError("Onboarding draft changed")
            session.refresh(variant)
            return self._result(event, variant)

    @staticmethod
    def _result(event: OutboxEvent, variant: ProductVariant) -> dict[str, object]:
        stored = variant.attributes.get("onboarding")
        state = dict(stored) if isinstance(stored, dict) else {}
        if event.attempts >= DEFAULT_MAX_ATTEMPTS and state.get("state") != "complete":
            state["state"] = "needs_review"
        values = event.payload.get("values")
        title = str(values.get("name", "")) if isinstance(values, dict) else ""
        return {"event_id": str(event.id), "product_id": str(variant.product_id), "variant_id": str(variant.id),
                "sku": variant.sku, "title": title, "hub_state": state.get("state", "queued"),
                "complete": state.get("state") == "complete", "channels": state.get("channels", []),
                "digital_file_pending": variant.attributes.get("wix_digital_file_confirmed") is False}

    def status(self, event_id: uuid.UUID) -> dict[str, object]:
        with session_scope(self._factory) as session:
            event = session.get(OutboxEvent, event_id)
            if event is None or event.event_type != EVENT_TYPE:
                raise KeyError("Onboarding operation not found")
            variant = session.get(ProductVariant, event.aggregate_id)
            stored = variant.attributes.get("onboarding") if variant is not None else None
            if variant is None or not isinstance(stored, dict) or stored.get("event_id") != str(event.id):
                raise KeyError("Onboarding operation not found")
            return self._result(event, variant)

    def recent(self, limit: int = 50) -> list[dict[str, object]]:
        with session_scope(self._factory) as session:
            rows = session.execute(select(OutboxEvent, ProductVariant).join(
                ProductVariant, ProductVariant.id == OutboxEvent.aggregate_id,
            ).where(OutboxEvent.event_type == EVENT_TYPE).order_by(
                OutboxEvent.created_at.desc(), OutboxEvent.id.desc(),
            ).limit(min(max(limit, 1), 100)))
            results = []
            for event, variant in rows:
                stored = variant.attributes.get("onboarding")
                if isinstance(stored, dict) and stored.get("event_id") == str(event.id):
                    results.append(self._result(event, variant))
            return results

    def retry_reviewed(self, event_id: uuid.UUID) -> dict[str, object]:
        """Reopen only an exhausted, unclaimed job. Never clear provider claims."""
        if not self._enabled():
            raise RuntimeError("Product onboarding disabled")
        with session_scope(self._factory) as session:
            event = session.scalar(select(OutboxEvent).where(
                OutboxEvent.id == event_id, OutboxEvent.event_type == EVENT_TYPE,
            ).with_for_update())
            if event is None:
                raise KeyError("Onboarding operation not found")
            variant = session.get(ProductVariant, event.aggregate_id)
            stored = variant.attributes.get("onboarding") if variant else None
            if variant is None or not isinstance(stored, dict) or stored.get("event_id") != str(event.id):
                raise KeyError("Onboarding operation not found")
            if (event.processed_at is not None or event.claimed_at is not None
                or event.attempts < DEFAULT_MAX_ATTEMPTS or stored.get("state") == "complete"):
                raise ValueError("Operation is not awaiting review")
            previous_attempts = event.attempts
            changed = session.scalar(update(OutboxEvent).where(
                OutboxEvent.id == event.id, OutboxEvent.processed_at.is_(None),
                OutboxEvent.claimed_at.is_(None), OutboxEvent.attempts == previous_attempts,
            ).values(attempts=0, available_at=datetime.datetime.now(datetime.UTC),
                     last_error=None).returning(OutboxEvent.id))
            if changed is None:
                raise ValueError("Operation changed")
            variant.attributes = {**variant.attributes, "onboarding": {**stored, "state": "queued"}}
            variant.row_version += 1
            ProductHubRepository(session).record_audit(actor_type="user", actor_id="product-onboarding-wizard",
                source="product_hub_web", entity_type="product_variant", entity_id=variant.id,
                action="onboarding_retry_reviewed", changed_fields=["onboarding"],
                after_data={"event_id": str(event.id), "previous_attempts": previous_attempts})
            session.flush()
            session.refresh(event)
            return self._result(event, variant)

    def dispatch(self, event: OutboxEvent) -> None:
        # Serialize parent mutations across workers, including after lease expiry.
        with SettingKvRepository(self._factory).advisory_lock(f"product-onboarding:{event.payload['product_id']}"):
            self._dispatch_locked(event)

    def _dispatch_locked(self, event: OutboxEvent) -> None:
        if not self._enabled():
            raise RuntimeError("Product onboarding disabled")
        current = self.status(event.id)
        if current["complete"]:
            return
        dependency = event.payload.get("depends_on")
        if dependency:
            parent = self.status(uuid.UUID(str(dependency)))
            channels = parent.get("channels")
            if not isinstance(channels, list) or not any(
                isinstance(x, dict) and x.get("channel") == "wix"
                and x.get("state") in {"created", "reused", "synced"} for x in channels
            ):
                raise RuntimeError("Waiting for confirmed Wix parent")
        stored_values = event.payload["values"]
        if not isinstance(stored_values, dict):
            raise RuntimeError("Invalid onboarding request")
        values: dict[str, Any] = dict(stored_values)
        for field in ("price_gross", "tax_rate", "weight_grams"):
            if values.get(field) is not None:
                values[field] = Decimal(str(values[field]))
        product_id = uuid.UUID(str(event.payload["product_id"]))
        variant_id = uuid.UUID(str(event.payload["variant_id"]))
        result: ProductOnboardingResult | VariantOnboardingResult
        if event.payload["parent_id"]:
            result = self._service.onboard_variant(product_id=product_id, resume_variant_id=variant_id, **values)
        else:
            result = self._service.onboard(resume_product_id=product_id, **values)
        with session_scope(self._factory) as session:
            variant = session.get(ProductVariant, variant_id)
            stored = variant.attributes.get("onboarding") if variant is not None else None
            if variant is None or not isinstance(stored, dict) or stored.get("event_id") != str(event.id):
                raise RuntimeError("Onboarding operation changed")
            # Provider errors can contain private remote response details. Store
            # only a bounded state and generic intervention message.
            channels = [
                {**asdict(item), "review_fields": list(item.review_fields), "message": "Provider confirmation pending; review mapping and retry." if item.state in {"error", "blocked"} else ""}
                for item in result.channels
            ]
            claimed = session.scalar(update(ProductVariant).where(
                ProductVariant.id == variant_id, ProductVariant.row_version == variant.row_version,
            ).values(attributes={**variant.attributes, "onboarding": {
                "event_id": str(event.id), "state": "complete" if result.complete else "retrying", "channels": channels,
            }}, row_version=variant.row_version + 1).returning(ProductVariant.id))
            if claimed is None:
                raise RuntimeError("Onboarding operation changed")
        if not result.complete:
            raise RuntimeError("Onboarding confirmation incomplete")
