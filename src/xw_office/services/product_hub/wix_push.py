"""Legacy Wix event comparison and reviewed conflict resolution.

Generic Hub events are never authorized catalog writes. Explicit conflict
actions use the revision-bound catalog edit service and verified readback.
"""
from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from sqlalchemy.orm import Session, sessionmaker

from xw_office.models.product_hub import ChannelMapping, Product
from xw_office.models.product_hub_sync import OutboxEvent
from xw_office.repositories.product_hub import ProductHubRepository
from xw_office.repositories.product_hub_sync import SyncRepository
from xw_office.services.product_hub.outbox_worker import OutboxHandler, OutboxWorker
from xw_office.services.product_hub.wix_catalog_edit import EVENT_TYPE, WixCatalogEditService, SHOP_FIELDS, _same
from xw_office.services.product_hub.conflicts.normalizer import equivalent
from xw_office.services.wix.product_details_client import WixProductDetailsClient, WixProductDetail

#: Wix-facing field name -> Hub's ``Product`` column name, for "accept_external"
#: conflict resolution. ``price`` isn't here â€” it goes through
#: :meth:`~xw_office.repositories.product_hub.ProductHubRepository.set_price`
#: (a new effective-dated row), not a plain column assignment.
_HUB_FIELD_FOR = {"name": "name", "description": "description", "visible": "active"}

RESOLUTIONS = ("keep_hub_and_push", "accept_external", "ignore_once")


@dataclass(frozen=True)
class FieldConflict:
    field: str
    hub_value: str
    external_value: str


@dataclass
class PushOutcome:
    """Result of one :meth:`WixPushService.push_product` call."""

    status: str  # pushed | skipped_disabled | skipped_not_mapped | no_changes | conflict | error
    pushed_fields: list[str] = field(default_factory=list)
    conflicts: list[FieldConflict] = field(default_factory=list)
    error: str | None = None


def _format_price(amount: Decimal | float | str | None) -> str | None:
    if amount is None:
        return None
    try:
        return f"{Decimal(str(amount)):.2f}"
    except InvalidOperation:
        return None


class WixPushService:
    """Compatibility facade for comparison and reviewed conflict resolution."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        wix_client: WixProductDetailsClient,
        push_enabled: Callable[[], bool],
    ) -> None:
        self._factory = session_factory
        self._product_repo = ProductHubRepository(session_factory)
        self._sync_repo = SyncRepository(session_factory)
        self._wix = wix_client
        self._push_enabled = push_enabled

    def _hub_values(self, product: Product) -> dict[str, str]:
        values: dict[str, str] = {
            "name": product.name,
            "description": product.description or "",
            "visible": "true" if product.active else "false",
        }
        variant = self._product_repo.get_default_variant(product.id)
        if variant is not None:
            price_list = self._product_repo.get_price_list_by_code("RETAIL_EUR")
            if price_list is not None:
                current_price = next(
                    (
                        p
                        for p in self._product_repo.list_prices(variant.id)
                        if p.price_list_id == price_list.id and p.valid_until is None
                    ),
                    None,
                )
                if current_price is not None:
                    formatted = _format_price(current_price.gross_amount)
                    if formatted is not None:
                        values["price"] = formatted
        return values

    @staticmethod
    def _external_values(detail: WixProductDetail) -> dict[str, str]:
        values: dict[str, str] = {
            "name": detail.name,
            "description": detail.description,
            "visible": "true" if detail.visible else "false",
        }
        if detail.price is not None:
            formatted = _format_price(detail.price)
            if formatted is not None:
                values["price"] = formatted
        return values

    def push_product(self, product_id: uuid.UUID) -> PushOutcome:
        """Legacy generic event: compare only. It has no approved Wix base."""
        if not self._push_enabled():
            return PushOutcome(status="skipped_disabled")
        product = self._product_repo.get_product(product_id)
        if product is None:
            return PushOutcome(status="error", error=f"Product {product_id} not found")
        mapping = self._wix_mapping_for(product_id)
        if mapping is None:
            return PushOutcome(status="skipped_not_mapped")
        try:
            preview = WixCatalogEditService(
                self._factory, wix=self._wix, write_enabled=self._push_enabled
            ).preview(product_id)
        except (RuntimeError, ValueError, KeyError):
            return PushOutcome(status="error", error="Wix review could not read product")
        hub_values = self._hub_values(product)
        external = {key: str(value).lower() if isinstance(value, bool) else value
                    for key, value in preview.values.items()}
        conflicts: list[FieldConflict] = []
        for key in SHOP_FIELDS:
            if key in hub_values and key in external and not equivalent(key, hub_values[key], external[key]):
                conflicts.append(FieldConflict(key, hub_values[key], external[key]))
                self._sync_repo.upsert_scanned_conflict(
                    channel="wix", entity_type="product", internal_entity_id=product_id,
                    field_name=key, hub_value=hub_values[key], external_value=external[key],
                )
        return PushOutcome(status="conflict" if conflicts else "no_changes", conflicts=conflicts)

    def _wix_mapping_for(self, product_id: uuid.UUID) -> ChannelMapping | None:
        return next(
            (
                m
                for m in self._product_repo.list_channel_mappings(
                    entity_type="product", internal_entity_id=product_id
                )
                if m.channel == "wix"
            ),
            None,
        )

    def resolve_conflict(
        self, conflict_id: uuid.UUID, *, resolution: str, resolved_by: str = "",
        approved_before: object | None = None, approved_after: object | None = None,
    ) -> None:
        """Apply a human's decision on an open :class:`SyncConflict` â€” the build plan's
        ``keep_hub_and_push`` / ``accept_external`` / ``ignore_once`` actions."""
        if resolution not in RESOLUTIONS:
            raise ValueError(f"Unknown resolution: {resolution}")
        if resolution == "keep_hub_and_push" and not self._push_enabled():
            raise RuntimeError("Wix push is disabled â€” cannot force-push while disabled")
        conflict = self._sync_repo.get_sync_conflict(conflict_id)
        if conflict is None:
            raise KeyError(f"Sync conflict {conflict_id} not found")
        if conflict.channel == "sevdesk" and resolution != "ignore_once":
            raise ValueError("sevDesk master data must be corrected through the reviewed projection")

        product_id = conflict.internal_entity_id
        field_name = conflict.field_name

        if resolution == "keep_hub_and_push":
            if conflict.channel != "wix" or conflict.entity_type != "product" or field_name not in SHOP_FIELDS:
                raise RuntimeError("Field requires a dedicated reviewed Wix editor")
            catalog = WixCatalogEditService(self._factory, wix=self._wix, write_enabled=self._push_enabled)
            preview = catalog.preview(product_id)
            if field_name not in preview.values:
                raise RuntimeError("Wix field unavailable")
            actual = preview.values[field_name]
            desired = _coerce_for_wix(field_name, str(approved_after if approved_after is not None else conflict.hub_value))
            before = _coerce_for_wix(field_name, str(approved_before if approved_before is not None else conflict.external_value))
            if not _same(field_name, actual, before) and not _same(field_name, actual, desired):
                raise RuntimeError("Wix changed since conflict review")
            pending = catalog.operation(product_id)
            if pending and pending.get("state") in {"queued", "dispatching", "needs_review"}:
                if pending.get("changes") != {field_name: desired}:
                    raise RuntimeError("Another Wix change is pending review")
                if pending.get("state") == "needs_review":
                    catalog.recheck(product_id)
                    result = catalog.operation(product_id)
                    if not result or result.get("state") != "confirmed":
                        raise RuntimeError("Wix change needs review")
                    self._sync_repo.resolve_sync_conflict(conflict_id, resolution=resolution, resolved_by=resolved_by)
                    return
                event_id = uuid.UUID(str(pending["event_id"]))
            else:
                event_id = catalog.submit(
                    product_id, expected_row_version=preview.row_version, base_token=preview.base_token,
                    changes={field_name: desired},
                )
            worker = OutboxWorker(self._factory)
            worker.register_handler(EVENT_TYPE, catalog.dispatch)
            worker.process_once(event_id=event_id, limit=1)
            result = catalog.operation(product_id)
            if not result or result.get("state") != "confirmed":
                raise RuntimeError("Wix change not confirmed by readback")

        elif resolution == "accept_external":
            external_value = conflict.external_value
            if external_value is not None:
                mapping = self._wix_mapping_for(product_id)
                if mapping is None:
                    raise RuntimeError("Wix mapping unavailable")
                detail = self._wix.get_product(mapping.external_id)
                if detail is None or field_name not in self._external_values(detail) or not equivalent(
                    field_name, self._external_values(detail)[field_name], external_value
                ):
                    raise RuntimeError("Wix changed since conflict review")
                if field_name == "price":
                    variant = self._product_repo.get_default_variant(product_id)
                    price_list = self._product_repo.get_price_list_by_code("RETAIL_EUR")
                    if variant is not None and price_list is not None:
                        self._product_repo.set_price(
                            variant.id,
                            price_list_id=price_list.id,
                            gross_amount=Decimal(str(external_value)),
                        )
                else:
                    hub_field = _HUB_FIELD_FOR.get(field_name)
                    product = self._product_repo.get_product(product_id)
                    if hub_field is not None and product is not None:
                        value: object = (
                            str(external_value) == "true"
                            if hub_field == "active"
                            else external_value
                        )
                        self._product_repo.update_product(
                            product_id,
                            expected_row_version=product.row_version,
                            **{hub_field: value},
                        )

        # ignore_once: resolve the record without touching Hub or Wix state â€” the
        # divergence stays and will be re-detected on the next push attempt.

        self._sync_repo.resolve_sync_conflict(conflict_id, resolution=resolution, resolved_by=resolved_by)


def _coerce_for_wix(field_name: str, value: str) -> object:
    if field_name == "price":
        return float(value)
    if field_name == "visible":
        return value.casefold() == "true"
    return value


def wix_push_handler(push_service: WixPushService, product_repo: ProductHubRepository) -> OutboxHandler:
    """Outbox handler for ``product.updated``/``price.changed`` events.

    Resolves the aggregate to a product id (events may carry either a product id or a
    variant id â€” see the mapping in ``editing.py``) and re-syncs it. ``error`` outcomes
    raise so :class:`~xw_office.services.product_hub.outbox_worker.OutboxWorker`
    applies its normal backoff/retry; every other outcome (pushed, no changes,
    conflict recorded, disabled, not yet mapped to Wix) is a legitimate terminal state
    for this event, not a failure to retry.
    """

    def handler(event: OutboxEvent) -> None:
        if event.aggregate_type == "product":
            product_id = event.aggregate_id
        elif event.aggregate_type == "product_variant":
            variant = product_repo.get_variant(event.aggregate_id)
            if variant is None:
                return
            product_id = variant.product_id
        else:
            return

        outcome = push_service.push_product(product_id)
        if outcome.status == "error":
            raise RuntimeError(outcome.error or "Wix review failed")
        if product_repo.get_product(product_id) is not None:
            product_repo.record_audit(
                actor_type="system", actor_id="legacy-wix-review", entity_type="product",
                entity_id=product_id, action="legacy_wix_event_reviewed",
                correlation_id=event.id, after_data={
                    "event_type": event.event_type, "outcome": outcome.status, "wix_written": False,
                },
            )

    return handler
