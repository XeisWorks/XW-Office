"""Application service for scan, decision, dry-run and audited apply."""

from __future__ import annotations

import datetime
import uuid
from typing import Any, TypedDict
from collections.abc import Callable

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, sessionmaker

from xw_office.core.database import session_scope
from xw_office.models.product_hub import AuditLog, ChannelMapping, Product, ProductVariant
from xw_office.models.product_hub_conflicts import (
    ConflictAction,
    ConflictCase,
    ConflictField,
    ConflictObservation,
    WixReconciliationDisposition,
)
from xw_office.models.product_hub_sync import OutboxEvent, SyncConflict
from xw_office.repositories.product_hub import ProductFilter, ProductHubRepository
from xw_office.repositories.product_hub_conflicts import (
    ConflictOptimisticLockError,
    ConflictRepository,
)
from xw_office.repositories.product_hub_sync import append_outbox_event
from xw_office.repositories.settings_kv import SettingKvRepository
from xw_office.services.product_hub.wix_catalog_edit import WixEditPreview, SHOP_FIELDS, _same, EVENT_TYPE as WIX_EVENT
from xw_office.services.product_hub.conflicts.classifier import classify
from xw_office.services.product_hub.conflicts.normalizer import equivalent, normalize_value
from xw_office.services.wix.identifiers import canonical_wix_id, matches_wix_mapping, ambiguous_wix_variant_mapping

_TERMINAL_INTENTIONAL = {"INTENTIONAL_DIFFERENCE", "IGNORE"}
_PRODUCT_FIELDS = {
    "name",
    "short_description",
    "description",
    "category",
    "brand_name",
    "status",
    "active",
}
_WIX_TO_HUB = {"name": "name", "description": "description", "visible": "active"}


class FieldBundle(TypedDict):
    field: ConflictField
    observations: list[ConflictObservation]


class DetailBundle(TypedDict):
    case: ConflictCase
    product: Product
    fields: list[FieldBundle]
    actions: list[ConflictAction]


class UnsupportedConflictAction(RuntimeError):
    pass


class StaleConflictError(RuntimeError):
    pass


class ConflictWizardService:
    def __init__(self, factory: sessionmaker[Session], *, wix_preview: Callable[[uuid.UUID], WixEditPreview] | None = None) -> None:
        self._wix_preview = wix_preview
        self._factory = factory
        self._repo = ConflictRepository(factory)
        self._products = ProductHubRepository(factory)

    @property
    def repository(self) -> ConflictRepository:
        return self._repo

    def scan_low_level_conflicts(self, *, product_id: uuid.UUID | None = None) -> dict[str, object]:
        scan = self._repo.start_scan(
            scan_type="single_product" if product_id else "full",
            source_scope=["sync_conflict"],
            product_scope={"product_id": str(product_id)} if product_id else {},
        )
        created = updated = differences = 0
        seen: set[uuid.UUID] = set()
        with session_scope(self._factory) as session:
            conflicts = list(
                session.scalars(
                    select(SyncConflict).where(SyncConflict.resolved_at.is_(None))
                ).all()
            )
            for low in conflicts:
                product, variant = _resolve_owner(session, low)
                if product is None or (product_id is not None and product.id != product_id):
                    continue
                if _not_relevant(product, low, self._products):
                    continue
                hub_field = _WIX_TO_HUB.get(low.field_name, low.field_name)
                if (low.hub_value == low.external_value if low.channel == "sevdesk" else equivalent(hub_field, low.hub_value, low.external_value)):
                    continue
                differences += 1
                seen.add(low.id)
                ctype, severity, score = classify(hub_field, low.channel)
                dedupe = "|".join(
                    (
                        str(product.id),
                        str(variant.id) if variant else "-",
                        ctype,
                        hub_field,
                        low.channel,
                    )
                )
                case = self._repo.get_active_case(dedupe)
                if case is None:
                    latest = self._repo.latest_case(dedupe)
                    if latest is not None and latest.resolution_type == "INTENTIONAL_DIFFERENCE":
                        continue
                    case = self._repo.create_case(
                        product_id=product.id,
                        variant_id=variant.id if variant else None,
                        origin_sync_conflict_id=low.id,
                        conflict_type=ctype,
                        severity=severity,
                        status="OPEN",
                        priority_score=score,
                        title=f"{variant.sku if variant is not None else product.sku} · {hub_field}",
                        summary=_conflict_summary(low.field_name, low.channel, low.external_value),
                        detected_at=low.detected_at,
                        last_seen_at=_now(),
                        source_scan_id=scan.id,
                        dedupe_key=dedupe,
                        hub_row_version=product.row_version,
                    )
                    created += 1
                else:
                    self._repo.touch_case(
                        case.id,
                        scan_id=scan.id,
                        severity=severity,
                        priority_score=score,
                        hub_row_version=product.row_version,
                        summary=_conflict_summary(low.field_name, low.channel, low.external_value),
                    )
                    updated += 1
                field = self._repo.get_or_create_field(case.id, hub_field)
                self._repo.add_observation(
                    field.id,
                    source="wix" if low.channel == "sevdesk" else "hub",
                    raw_value=low.hub_value,
                    normalized_value=normalize_value(hub_field, low.hub_value),
                )
                self._repo.add_observation(
                    field.id,
                    source=low.channel,
                    raw_value=low.external_value,
                    normalized_value=normalize_value(hub_field, low.external_value),
                    source_revision=_revision(low),
                )
        obsolete = (
            0 if product_id else self._repo.obsolete_unseen(scan_id=scan.id, source_sync_ids=seen)
        )
        finished = self._repo.finish_scan(
            scan.id,
            products_scanned=len({str(c.internal_entity_id) for c in conflicts}),
            differences_found=differences,
            cases_created=created,
            cases_updated=updated,
        )
        return {
            "id": finished.id,
            "differences_found": differences,
            "cases_created": created,
            "cases_updated": updated,
            "cases_obsoleted": obsolete,
        }

    def detail(self, case_id: uuid.UUID) -> DetailBundle:
        case = self._repo.get_case(case_id)
        if case is None:
            raise KeyError(f"Conflict case {case_id} not found")
        with session_scope(self._factory) as session:
            product = session.get(Product, case.product_id)
            if product is None:
                raise KeyError(f"Product {case.product_id} not found")
        return DetailBundle(
            case=case,
            product=product,
            fields=[
                {"field": field, "observations": self._repo.observations(field.id)}
                for field in self._repo.fields(case_id)
            ],
            actions=self._repo.actions(case_id),
        )

    def wix_creation_price(self, product_id: uuid.UUID) -> str | None:
        """Return the current retail gross price required by Wix Catalog v3."""
        variant = self._products.get_default_variant(product_id)
        price_list = self._products.get_price_list_by_code("RETAIL_EUR")
        if variant is None or price_list is None:
            return None
        current = next(
            (
                price
                for price in self._products.list_prices(variant.id)
                if price.price_list_id == price_list.id and price.valid_until is None
            ),
            None,
        )
        return str(current.gross_amount) if current is not None and current.gross_amount is not None else None

    def decide(
        self,
        case_id: uuid.UUID,
        *,
        expected_row_version: int,
        resolution_type: str,
        selected_source: str | None = None,
        custom_value: object = None,
        note: str | None = None,
    ) -> ConflictCase:
        allowed = {
            "USE_HUB",
            "USE_WIX",
            "USE_SEVDESK",
            "USE_AMAZON",
            "CUSTOM_VALUE",
            "INTENTIONAL_DIFFERENCE",
            "IGNORE",
        }
        if resolution_type not in allowed:
            raise ValueError(f"Unsupported resolution_type {resolution_type}")
        if any(action.status in {"QUEUED", "RUNNING"} for action in self._repo.actions(case_id)):
            raise ValueError("Wait for the reviewed Wix operation before deciding again")
        field = self._repo.fields(case_id)[0]
        observations = self._repo.observations(field.id)
        if any(o.source == "sevdesk" for o in observations) and resolution_type not in _TERMINAL_INTENTIONAL:
            raise ValueError("sevDesk master data must be corrected through the reviewed projection")
        source = selected_source or (
            {
                "USE_HUB": "hub",
                "USE_WIX": "wix",
                "USE_SEVDESK": "sevdesk",
                "USE_AMAZON": "amazon",
            }.get(resolution_type)
        )
        if resolution_type == "CUSTOM_VALUE":
            selected = custom_value
        elif source is not None:
            matches = [row for row in observations if row.source == source]
            if not matches:
                raise ValueError(f"No {source} observation exists for this case")
            selected = matches[-1].raw_value
        else:
            selected = None
        if resolution_type not in _TERMINAL_INTENTIONAL:
            selected = _coerce_selected_value(field.field_path, selected)
        case = self._repo.save_decision(
            case_id,
            expected_row_version=expected_row_version,
            resolution_type=resolution_type,
            selected_source=source,
            selected_value=selected,
            note=note,
        )
        if resolution_type in _TERMINAL_INTENTIONAL:
            case = self._repo.transition(
                case_id,
                expected_row_version=case.row_version,
                status="RESOLVED" if resolution_type == "INTENTIONAL_DIFFERENCE" else "IGNORED",
                resolution_type=resolution_type,
            )
        return case

    def remap_wix_mapping(
        self,
        case_id: uuid.UUID,
        *,
        expected_row_version: int,
        external_id: str,
        variant_external_id: str | None = None,
        note: str | None = None,
        actor: str = "conflict-wizard",
    ) -> ConflictCase:
        """Replace one broken Wix mapping after an explicit human selection.

        This is intentionally narrower than a generic edit: only mapping conflicts
        may use it, and the caller must have verified the candidate through Wix first.
        The old scanner conflict is closed so the next scan starts from the new ID.
        """
        selected_id = canonical_wix_id(external_id)
        if not selected_id:
            raise ValueError("Wix-Produkt-ID fehlt oder enthält mehrere IDs")
        selected_variant_id = canonical_wix_id(variant_external_id)
        if variant_external_id and not selected_variant_id:
            raise ValueError("Wix-Varianten-ID fehlt oder enthält mehrere IDs")
        with session_scope(self._factory) as session:
            case = session.get(ConflictCase, case_id)
            if case is None:
                raise KeyError(f"Conflict case {case_id} not found")
            if case.row_version != expected_row_version:
                raise ConflictOptimisticLockError(
                    f"Expected case row_version {expected_row_version}, found {case.row_version}"
                )
            if case.conflict_type != "WRONG_PRODUCT_MAPPING":
                raise ValueError("Nur Wix-Mapping-Konflikte koennen neu verknuepft werden")
            product = session.get(Product, case.product_id)
            if product is None:
                raise KeyError("Hub-Produkt fuer dieses Mapping nicht gefunden")
            mapping = session.scalar(
                select(ChannelMapping).where(
                    ChannelMapping.channel == "wix",
                    ChannelMapping.entity_type == "product",
                    ChannelMapping.internal_entity_id == case.product_id,
                )
            )
            created_mapping = mapping is None
            if mapping is None:
                mapping = ChannelMapping(
                    id=uuid.uuid4(),
                    channel="wix",
                    entity_type="product",
                    internal_entity_id=case.product_id,
                    external_id=f"pending:{uuid.uuid4()}",
                    sync_status="never",
                )
                session.add(mapping)
            target_variant: ProductVariant | None = None
            if selected_variant_id:
                target_variant = next(
                    (
                        row
                        for row in session.scalars(
                            select(ProductVariant)
                            .where(ProductVariant.product_id == case.product_id)
                            .order_by(ProductVariant.is_default.desc(), ProductVariant.sku)
                        ).all()
                        if row.sku.casefold() == product.sku.casefold()
                    ),
                    None,
                )
                if target_variant is None:
                    raise ValueError("Zur Hub-SKU wurde keine passende Hub-Variante gefunden")
            duplicate = next(
                (
                    row
                    for row in session.scalars(
                        select(ChannelMapping).where(
                            ChannelMapping.channel == "wix",
                            ChannelMapping.id != mapping.id,
                        )
                    ).all()
                    if matches_wix_mapping(row.entity_type, row.external_id, row.external_parent_id,
                                           parent_id=selected_id, variant_id=selected_variant_id)
                    or ambiguous_wix_variant_mapping(row.entity_type, row.external_id, row.external_parent_id,
                                                     variant_id=selected_variant_id)
                ),
                None,
            )
            if duplicate is not None:
                raise ValueError(
                    "Diese Wix-ID ist bereits einem anderen Hub-Produkt oder einer Variante zugeordnet"
                )
            before_data = (
                None
                if created_mapping
                else {
                    "entity_type": mapping.entity_type,
                    "internal_entity_id": str(mapping.internal_entity_id),
                    "external_id": mapping.external_id,
                    "external_parent_id": mapping.external_parent_id,
                }
            )
            mapping.external_id = selected_variant_id or selected_id
            mapping.external_parent_id = selected_id if selected_variant_id else None
            if target_variant is not None:
                mapping.entity_type = "variant"
                mapping.internal_entity_id = target_variant.id
            mapping.sync_status = "never"
            mapping.external_revision = None
            mapping.last_pulled_at = None
            mapping.last_external_updated_at = None
            mapping.last_success_at = None
            mapping.source_payload_hash = None
            mapping.last_error = None
            if case.origin_sync_conflict_id is not None:
                low = session.get(SyncConflict, case.origin_sync_conflict_id)
                if low is not None and low.resolved_at is None:
                    low.resolution = "mapping_reassigned"
                    low.resolved_by = actor
                    low.resolved_at = _now()
            session.add(
                AuditLog(
                    id=uuid.uuid4(),
                    actor_type="user",
                    actor_id=actor,
                    source="conflict_wizard",
                    action="conflict.remap_wix",
                    entity_type="variant" if target_variant is not None else "product",
                    entity_id=target_variant.id if target_variant is not None else case.product_id,
                    changed_fields=[
                        "wix_mapping.external_id",
                        "wix_mapping.external_parent_id",
                        "wix_mapping.entity_type",
                    ],
                    before_data=before_data,
                    after_data={
                        "entity_type": mapping.entity_type,
                        "internal_entity_id": str(mapping.internal_entity_id),
                        "external_id": mapping.external_id,
                        "external_parent_id": mapping.external_parent_id,
                        "note": note or "",
                    },
                    correlation_id=case.id,
                )
            )
            case.resolution_type = "REMAP_WIX"
            case.resolution_note = note
            case.status = "RESOLVED"
            case.resolved_at = _now()
            case.row_version += 1
            session.flush()
            return case

    def map_new_wix_product(
        self,
        case_id: uuid.UUID,
        *,
        expected_row_version: int,
        external_id: str,
        actor: str = "conflict-wizard",
    ) -> ConflictCase:
        """Attach a Wix product just created for this mapping conflict."""
        selected_id = canonical_wix_id(external_id)
        if not selected_id:
            raise ValueError("Wix-Produkt-ID fehlt oder enthält mehrere IDs")
        with session_scope(self._factory) as session:
            case = session.get(ConflictCase, case_id)
            if case is None:
                raise KeyError(f"Conflict case {case_id} not found")
            if case.row_version != expected_row_version:
                raise ConflictOptimisticLockError(
                    f"Expected case row_version {expected_row_version}, found {case.row_version}"
                )
            if case.conflict_type != "WRONG_PRODUCT_MAPPING":
                raise ValueError("Nur Wix-Mapping-Konflikte koennen ein Wix-Produkt anlegen")
            mapping = session.scalar(
                select(ChannelMapping).where(
                    ChannelMapping.channel == "wix",
                    ChannelMapping.entity_type == "product",
                    ChannelMapping.internal_entity_id == case.product_id,
                )
            )
            created_mapping = mapping is None
            if mapping is None:
                mapping = ChannelMapping(
                    id=uuid.uuid4(),
                    channel="wix",
                    entity_type="product",
                    internal_entity_id=case.product_id,
                    external_id=f"pending:{uuid.uuid4()}",
                    sync_status="never",
                )
                session.add(mapping)
            duplicate = next(
                (
                    row
                    for row in session.scalars(
                        select(ChannelMapping).where(
                            ChannelMapping.channel == "wix",
                            ChannelMapping.id != mapping.id,
                        )
                    ).all()
                    if matches_wix_mapping(row.entity_type, row.external_id, row.external_parent_id, parent_id=selected_id)
                ),
                None,
            )
            if duplicate is not None:
                raise ValueError(
                    "Diese Wix-ID ist bereits einem anderen Hub-Produkt oder einer Variante zugeordnet"
                )
            previous_id = None if created_mapping else mapping.external_id
            mapping.external_id = selected_id
            mapping.sync_status = "never"
            mapping.external_revision = None
            mapping.last_pulled_at = None
            mapping.last_external_updated_at = None
            mapping.last_success_at = None
            mapping.source_payload_hash = None
            mapping.last_error = None
            if case.origin_sync_conflict_id is not None:
                low = session.get(SyncConflict, case.origin_sync_conflict_id)
                if low is not None and low.resolved_at is None:
                    low.resolution = "wix_product_created"
                    low.resolved_by = actor
                    low.resolved_at = _now()
            session.add(
                AuditLog(
                    id=uuid.uuid4(), actor_type="user", actor_id=actor, source="conflict_wizard",
                    action="conflict.create_wix_product", entity_type="product", entity_id=case.product_id,
                    changed_fields=["wix_mapping.external_id"], before_data={"external_id": previous_id} if previous_id else None,
                    after_data={"external_id": selected_id}, correlation_id=case.id,
                )
            )
            case.resolution_type = "CREATE_WIX_PRODUCT"
            case.status = "RESOLVED"
            case.resolved_at = _now()
            case.row_version += 1
            session.flush()
            return case

    def wix_mapping_owner(
        self, *, external_id: str, variant_external_id: str | None = None
    ) -> dict[str, object] | None:
        """Return the Hub owner of a selected Wix product or variant ID.

        Parent IDs and variant IDs have separate namespaces. A variant owner
        must match both parent and variant; legacy parentless rows are not owners.
        """
        selected_id = canonical_wix_id(external_id)
        selected_variant_id = canonical_wix_id(variant_external_id)
        if not selected_id or (variant_external_id and not selected_variant_id):
            raise ValueError("Wix-Produkt-ID fehlt oder enthält mehrere IDs")
        with session_scope(self._factory) as session:
            matches = [
                row for row in session.scalars(
                    select(ChannelMapping).where(ChannelMapping.channel == "wix")
                ).all()
                if matches_wix_mapping(row.entity_type, row.external_id, row.external_parent_id,
                                       parent_id=selected_id, variant_id=selected_variant_id)
            ]
            if len(matches) > 1:
                raise ValueError("Mehrdeutige historische Wix-Zuordnungen; zuerst abgleichen.")
            mapping = matches[0] if matches else None
            if mapping is None:
                return None
            variant = (
                session.get(ProductVariant, mapping.internal_entity_id)
                if mapping.entity_type == "variant"
                else None
            )
            product = (
                session.get(Product, variant.product_id)
                if variant is not None
                else session.get(Product, mapping.internal_entity_id)
            )
            if product is None:
                return None
            return {
                "mapping_id": str(mapping.id),
                "external_id": canonical_wix_id(mapping.external_id),
                "external_parent_id": canonical_wix_id(mapping.external_parent_id),
                "entity_type": mapping.entity_type,
                "product_id": str(product.id),
                "product_name": product.name,
                "product_sku": product.sku,
                "variant_id": str(variant.id) if variant is not None else "",
                "variant_sku": variant.sku if variant is not None else "",
            }

    def wix_reconciliation_context(self) -> tuple[list[Product], list[ChannelMapping]]:
        """Return the local, read-only side of the Wix-only reconciliation view."""
        return (
            self._products.list_products(ProductFilter(active=True)),
            [
                *self._products.list_channel_mappings_by_channel(channel="wix", entity_type="product"),
                *self._products.list_channel_mappings_by_channel(channel="wix", entity_type="variant"),
            ],
        )

    def wix_reconciliation_dispositions(self) -> list[WixReconciliationDisposition]:
        """Return durable decisions for Wix-only catalog positions."""
        with session_scope(self._factory) as session:
            return list(session.scalars(select(WixReconciliationDisposition)).all())

    def wix_extension_context(self, product_id: uuid.UUID) -> tuple[Product | None, list[ProductVariant]]:
        """Include hidden parents and all local variants for reconciliation preflight."""
        return self._products.get_product(product_id), self._products.list_variants(product_id)

    def wix_import_occupied_skus(self, skus: list[str]) -> set[str]:
        """Include variant SKUs and historical aliases, not only active parents."""
        occupied: set[str] = set()
        for offset in range(0, len(skus), 500):
            occupied.update(sku.casefold() for sku in self._products.resolve_skus(skus[offset:offset + 500]))
        return occupied

    def set_wix_reconciliation_disposition(
        self,
        *,
        external_id: str,
        variant_external_id: str | None = None,
        disposition: str,
        deferred_until: datetime.datetime | None = None,
        note: str | None = None,
        actor: str = "conflict-wizard",
    ) -> WixReconciliationDisposition:
        """Persist an explicit ignore/defer/reopen decision without touching Wix."""
        parent_id = canonical_wix_id(external_id)
        variant_id = canonical_wix_id(variant_external_id)
        if not parent_id or (variant_external_id and not variant_id):
            raise ValueError("Wix-Produkt- oder Varianten-ID ist ungÃ¼ltig")
        if disposition not in {"ignored", "deferred", "active"}:
            raise ValueError("UngÃ¼ltige Wiedervorlage-Entscheidung")
        if disposition == "deferred" and deferred_until is None:
            raise ValueError("FÃ¼r â€šSpÃ¤ter prÃ¼fenâ€˜ fehlt ein Wiedervorlagedatum")
        if disposition != "deferred":
            deferred_until = None
        if deferred_until is not None and deferred_until.tzinfo is None:
            raise ValueError("Das Wiedervorlagedatum muss eine Zeitzone enthalten")
        key_parent, key_variant = parent_id.casefold(), variant_id.casefold()
        with session_scope(self._factory) as session:
            row = session.scalar(
                select(WixReconciliationDisposition).where(
                    WixReconciliationDisposition.external_id == key_parent,
                    WixReconciliationDisposition.variant_external_id == key_variant,
                )
            )
            before = None
            if row is None:
                row = WixReconciliationDisposition(
                    id=uuid.uuid4(), external_id=key_parent, variant_external_id=key_variant,
                    disposition=disposition, deferred_until=deferred_until, note=note,
                )
                session.add(row)
            else:
                before = {
                    "disposition": row.disposition,
                    "deferred_until": row.deferred_until.isoformat() if row.deferred_until else None,
                    "note": row.note,
                }
                row.disposition = disposition
                row.deferred_until = deferred_until
                row.note = note
            session.flush()
            session.add(
                AuditLog(
                    id=uuid.uuid4(), actor_type="user", actor_id=actor, source="wix_reconciliation",
                    action="wix_reconciliation.set_disposition", entity_type="wix_reconciliation",
                    entity_id=row.id, changed_fields=["disposition", "deferred_until", "note"],
                    before_data=before,
                    after_data={
                        "external_id": parent_id, "variant_external_id": variant_id,
                        "disposition": disposition,
                        "deferred_until": deferred_until.isoformat() if deferred_until else None,
                        "note": note,
                        "wix_changed": False,
                    },
                )
            )
            return row

    def link_wix_reconciliation_item(
        self, *, product_id: uuid.UUID, external_id: str, variant_external_id: str | None = None
    ) -> ChannelMapping:
        """Attach an explicitly selected, verified Wix-only item to a Hub product."""
        selected_parent = canonical_wix_id(external_id)
        selected_variant = canonical_wix_id(variant_external_id)
        if not selected_parent or (variant_external_id and not selected_variant):
            raise ValueError("Wix-Produkt- oder Varianten-ID ist ungültig")
        product = self._products.get_product(product_id)
        if product is None:
            raise KeyError("Hub-Produkt wurde nicht gefunden")
        _products, mappings = self.wix_reconciliation_context()
        if any(
            matches_wix_mapping(row.entity_type, row.external_id, row.external_parent_id,
                                parent_id=selected_parent, variant_id=selected_variant)
            or ambiguous_wix_variant_mapping(row.entity_type, row.external_id, row.external_parent_id,
                                             variant_id=selected_variant)
            for row in mappings
        ):
            raise ValueError("Diese Wix-ID ist bereits im Hub verknüpft")
        if selected_variant:
            variants = self._products.list_variants(product_id)
            target = next((row for row in variants if row.sku.casefold() == product.sku.casefold()), None)
            if target is None:
                raise ValueError("Zur Hub-SKU wurde keine passende Hub-Variante gefunden")
            return self._products.create_channel_mapping(
                channel="wix", entity_type="variant", internal_entity_id=target.id,
                external_id=selected_variant, external_parent_id=selected_parent, sync_status="never",
            )
        return self._products.create_channel_mapping(
            channel="wix", entity_type="product", internal_entity_id=product_id,
            external_id=selected_parent, sync_status="never",
        )

    def import_wix_reconciliation_item(
        self, *, sku: str, name: str, external_id: str, variant_external_id: str | None = None
    ) -> Product:
        """Create a draft Hub product for a verified Wix-only SKU and map it."""
        if self._products.get_product_by_sku(sku) is not None:
            raise ValueError("Diese SKU ist im Hub bereits vorhanden; bitte stattdessen verknüpfen")
        product, _variant = self._products.create_product(
            sku=sku, name=name or sku, status="draft", product_type="physical", stock_enabled=True
        )
        self.link_wix_reconciliation_item(
            product_id=product.id, external_id=external_id, variant_external_id=variant_external_id
        )
        return product

    def transfer_wix_mapping(
        self,
        case_id: uuid.UUID,
        *,
        expected_row_version: int,
        external_id: str,
        variant_external_id: str | None = None,
        note: str | None = None,
        actor: str = "conflict-wizard",
    ) -> ConflictCase:
        """Move an explicitly confirmed Wix mapping to this conflict's Hub owner.

        No Wix record is touched.  The former Hub owner becomes deliberately
        unmapped and will be surfaced by the next reconciliation scan instead
        of retaining a hidden duplicate reference.
        """
        selected_id = canonical_wix_id(external_id)
        selected_variant_id = canonical_wix_id(variant_external_id)
        selected_mapping_id = selected_variant_id or selected_id
        if not selected_id or (variant_external_id and not selected_variant_id):
            raise ValueError("Wix-Produkt- oder Varianten-ID fehlt oder enthält mehrere IDs")
        with session_scope(self._factory) as session:
            case = session.get(ConflictCase, case_id)
            if case is None:
                raise KeyError(f"Conflict case {case_id} not found")
            if case.row_version != expected_row_version:
                raise ConflictOptimisticLockError(
                    f"Expected case row_version {expected_row_version}, found {case.row_version}"
                )
            if case.conflict_type != "WRONG_PRODUCT_MAPPING":
                raise ValueError("Nur Wix-Mapping-Konflikte können übertragen werden")
            product = session.get(Product, case.product_id)
            if product is None:
                raise KeyError("Hub-Produkt fuer dieses Mapping nicht gefunden")
            target_variant: ProductVariant | None = None
            if selected_variant_id:
                target_variant = next(
                    (
                        row
                        for row in session.scalars(
                            select(ProductVariant)
                            .where(ProductVariant.product_id == case.product_id)
                            .order_by(ProductVariant.is_default.desc(), ProductVariant.sku)
                        ).all()
                        if row.sku.casefold() == product.sku.casefold()
                    ),
                    None,
                )
                if target_variant is None:
                    raise ValueError("Zur Hub-SKU wurde keine passende Hub-Variante gefunden")
            matches = [
                row for row in session.scalars(
                    select(ChannelMapping).where(ChannelMapping.channel == "wix")
                ).all()
                if matches_wix_mapping(row.entity_type, row.external_id, row.external_parent_id,
                                       parent_id=selected_id, variant_id=selected_variant_id)
            ]
            if len(matches) > 1:
                raise ValueError("Mehrdeutige historische Wix-Zuordnungen; zuerst abgleichen.")
            source_mapping = matches[0] if matches else None
            if source_mapping is None:
                raise ValueError("Diese Wix-Zuordnung ist nicht mehr belegt; bitte den Konflikt neu laden")
            target_entity_type = "variant" if target_variant is not None else "product"
            target_entity_id = target_variant.id if target_variant is not None else case.product_id
            current_mappings = [
                row
                for row in session.scalars(
                    select(ChannelMapping).where(ChannelMapping.channel == "wix")
                ).all()
                if row.id != source_mapping.id
                and row.entity_type == target_entity_type
                and row.internal_entity_id == target_entity_id
            ]
            source_before = {
                "entity_type": source_mapping.entity_type,
                "internal_entity_id": str(source_mapping.internal_entity_id),
                "external_id": source_mapping.external_id,
                "external_parent_id": source_mapping.external_parent_id,
            }
            replaced_before = [
                {
                    "entity_type": row.entity_type,
                    "internal_entity_id": str(row.internal_entity_id),
                    "external_id": row.external_id,
                    "external_parent_id": row.external_parent_id,
                }
                for row in current_mappings
            ]
            for row in current_mappings:
                session.delete(row)
            session.flush()
            source_mapping.entity_type = target_entity_type
            source_mapping.internal_entity_id = target_entity_id
            source_mapping.external_id = selected_mapping_id
            source_mapping.external_parent_id = selected_id if selected_variant_id else None
            source_mapping.sync_status = "never"
            source_mapping.external_revision = None
            source_mapping.last_pulled_at = None
            source_mapping.last_external_updated_at = None
            source_mapping.last_success_at = None
            source_mapping.source_payload_hash = None
            source_mapping.last_error = None
            if case.origin_sync_conflict_id is not None:
                low = session.get(SyncConflict, case.origin_sync_conflict_id)
                if low is not None and low.resolved_at is None:
                    low.resolution = "mapping_transferred"
                    low.resolved_by = actor
                    low.resolved_at = _now()
            session.add(
                AuditLog(
                    id=uuid.uuid4(),
                    actor_type="user",
                    actor_id=actor,
                    source="conflict_wizard",
                    action="conflict.transfer_wix_mapping",
                    entity_type=target_entity_type,
                    entity_id=target_entity_id,
                    changed_fields=["wix_mapping.owner", "wix_mapping.external_id"],
                    before_data={"previous_owner": source_before, "replaced_target_mapping": replaced_before},
                    after_data={
                        "entity_type": target_entity_type,
                        "internal_entity_id": str(target_entity_id),
                        "external_id": selected_mapping_id,
                        "external_parent_id": selected_id if selected_variant_id else None,
                        "note": note or "",
                    },
                    correlation_id=case.id,
                )
            )
            case.resolution_type = "TRANSFER_WIX_MAPPING"
            case.resolution_note = note
            case.status = "RESOLVED"
            case.resolved_at = _now()
            case.row_version += 1
            session.flush()
            return case

    def archive_hub_product(
        self,
        case_id: uuid.UUID,
        *,
        expected_row_version: int,
        actor: str = "conflict-wizard",
    ) -> ConflictCase:
        """Archive the Hub product and close the current conflict safely."""
        with session_scope(self._factory) as session:
            case = session.get(ConflictCase, case_id)
            if case is None:
                raise KeyError(f"Conflict case {case_id} not found")
            if case.row_version != expected_row_version:
                raise ConflictOptimisticLockError(
                    f"Expected case row_version {expected_row_version}, found {case.row_version}"
                )
            product = session.get(Product, case.product_id)
            if product is None:
                raise KeyError(f"Product {case.product_id} not found")
            now = _now()
            variants = session.scalars(
                select(ProductVariant).where(ProductVariant.product_id == product.id)
            ).all()
            active_variants = [variant for variant in variants if variant.active]
            mapping_count = session.scalar(
                select(func.count())
                .select_from(ChannelMapping)
                .where(
                    ChannelMapping.channel == "wix",
                    or_(
                        (ChannelMapping.entity_type == "product")
                        & (ChannelMapping.internal_entity_id == product.id),
                        (ChannelMapping.entity_type == "variant")
                        & (ChannelMapping.internal_entity_id.in_([variant.id for variant in variants] or [uuid.uuid4()])),
                    ),
                )
            ) or 0
            product.active = False
            product.archived_at = now
            attributes = dict(product.attributes or {})
            attributes["wix_publish_eligible"] = False
            product.attributes = attributes
            product.row_version += 1
            for variant in active_variants:
                variant.active = False
                variant.row_version += 1
            if case.origin_sync_conflict_id is not None:
                low = session.get(SyncConflict, case.origin_sync_conflict_id)
                if low is not None and low.resolved_at is None:
                    low.resolution = "hub_product_archived"
                    low.resolved_by = actor
                    low.resolved_at = now
            session.add(
                AuditLog(
                    id=uuid.uuid4(), actor_type="user", actor_id=actor, source="conflict_wizard",
                    action="conflict.archive_hub_product", entity_type="product", entity_id=product.id,
                    changed_fields=["active", "archived_at", "attributes.wix_publish_eligible", "variants.active"],
                    before_data={"active": True, "wix_publish_eligible": True, "active_variants": len(active_variants)},
                    after_data={
                        "active": False, "wix_publish_eligible": False,
                        "archived_variants": len(active_variants), "wix_mappings_retained": mapping_count,
                        "wix_changed": False,
                    }, correlation_id=case.id,
                )
            )
            case.resolution_type = "ARCHIVE_HUB_PRODUCT"
            case.resolution_note = (
                f"Hub-Produkt und {len(active_variants)} aktive Variante(n) archiviert; "
                f"{mapping_count} Wix-VerknÃ¼pfung(en) als Historie erhalten; Wix unverÃ¤ndert."
            )
            case.status = "RESOLVED"
            case.resolved_at = now
            case.row_version += 1
            session.flush()
            return case

    def preview(
        self, case_id: uuid.UUID, *, channels: list[str] | None = None
    ) -> list[ConflictAction]:
        detail = self.detail(case_id)
        case = detail["case"]
        if any(action.status in {"QUEUED", "RUNNING"} for action in detail["actions"]):
            raise ValueError("Wait for the reviewed Wix operation")
        if case.resolution_type is None or case.resolution_type in _TERMINAL_INTENTIONAL:
            raise ValueError("The case has no actionable decision")
        field_bundle = detail["fields"][0]
        field = field_bundle["field"]
        observations = field_bundle["observations"]
        if any(isinstance(o, ConflictObservation) and o.source == "sevdesk" for o in observations):
            raise ValueError("sevDesk master data must be corrected through the reviewed projection")
        hub = next(
            (
                o.raw_value
                for o in reversed(observations)
                if isinstance(o, ConflictObservation) and o.source == "hub"
            ),
            None,
        )
        desired = field.selected_value
        selected_channels = set(
            channels
            or [
                o.source
                for o in observations
                if isinstance(o, ConflictObservation) and o.source != "hub"
            ]
        )
        actions: list[dict[str, Any]] = []
        hub_field = field.field_path
        if not equivalent(hub_field, hub, desired):
            supported = hub_field in _PRODUCT_FIELDS and case.variant_id is None
            actions.append(
                {
                    "channel": "hub",
                    "action_type": "UPDATE_FIELD" if supported else "UNSUPPORTED",
                    "field_path": hub_field,
                    "before_value": hub,
                    "after_value": desired,
                    "selected": supported,
                    "status": "PLANNED" if supported else "SKIPPED",
                    "error": None
                    if supported
                    else "Dieses Hub-Feld hat noch keinen sicheren Schreibadapter.",
                }
            )
        latest = {observation.source: observation for observation in observations}
        for observation in latest.values():
            if (
                not isinstance(observation, ConflictObservation)
                or observation.source == "hub"
                or observation.source not in selected_channels
                or equivalent(hub_field, observation.raw_value, desired)
            ):
                continue
            supported = (observation.source == "wix" and case.origin_sync_conflict_id is not None
                         and case.variant_id is None and ("visible" if hub_field == "active" else hub_field) in SHOP_FIELDS)
            actions.append(
                {
                    "channel": observation.source,
                    "action_type": "SYNC_FIELD" if supported else "UNSUPPORTED",
                    "field_path": hub_field,
                    "before_value": observation.raw_value,
                    "after_value": desired,
                    "selected": supported,
                    "status": "PLANNED" if supported else "SKIPPED",
                    "error": None
                    if supported
                    else f"Für {observation.source} ist kein verifizierter Write-/Readback-Adapter vorhanden.",
                }
            )
        return self._repo.replace_plan(case_id, actions)

    def apply(
        self,
        case_id: uuid.UUID,
        *,
        expected_row_version: int,
        channel_apply_enabled: bool,
        actor: str = "conflict-wizard",
    ) -> ConflictCase:
        case = self._repo.get_case(case_id)
        if case is None:
            raise KeyError("Conflict case not found")
        with SettingKvRepository(self._factory).advisory_lock(f"product-onboarding:{case.product_id}"):
            return self._apply_locked(case_id, expected_row_version=expected_row_version,
                                      channel_apply_enabled=channel_apply_enabled, actor=actor)

    def _apply_locked(self, case_id: uuid.UUID, *, expected_row_version: int,
                      channel_apply_enabled: bool, actor: str) -> ConflictCase:
        if any(o.source == "sevdesk" for field in self._repo.fields(case_id) for o in self._repo.observations(field.id)):
            raise ValueError("sevDesk master data must be corrected through the reviewed projection")
        with session_scope(self._factory) as session:
            case = session.scalar(select(ConflictCase).where(ConflictCase.id == case_id).with_for_update())
            if case is None:
                raise KeyError(f"Conflict case {case_id} not found")
            if case.row_version != expected_row_version:
                raise ConflictOptimisticLockError("Conflict case changed after preview")
            product = session.scalar(select(Product).where(Product.id == case.product_id).with_for_update())
            if product is None:
                raise KeyError(f"Product {case.product_id} not found")
            if product.row_version != case.hub_row_version:
                raise StaleConflictError(
                    "Product changed after the conflict snapshot; refresh and decide again"
                )
            actions = list(
                session.scalars(
                    select(ConflictAction).where(
                        ConflictAction.conflict_case_id == case_id,
                        ConflictAction.status == "PLANNED",
                        ConflictAction.selected.is_(True),
                    )
                ).all()
            )
            if not actions:
                raise ValueError("No selected dry-run actions exist")
            low = session.get(SyncConflict, case.origin_sync_conflict_id) if case.origin_sync_conflict_id else None
            source: WixEditPreview | None = None
            if low is not None and low.channel == "wix":
                if low.resolved_at is not None:
                    raise StaleConflictError("Conflict already resolved; refresh the case")
                if case.variant_id is not None or low.entity_type != "product" or low.field_name not in SHOP_FIELDS:
                    raise UnsupportedConflictAction("Use the dedicated reviewed Wix editor for this field")
                if self._wix_preview is None:
                    raise StaleConflictError("Fresh Wix readback required")
                try:
                    source = self._wix_preview(product.id)
                except (ValueError, KeyError, RuntimeError) as exc:
                    raise StaleConflictError("Fresh Wix readback unavailable; refresh the case") from exc
                if (source.row_version != product.row_version or low.field_name not in source.values
                        or source.pending and source.pending.get("state") in {"queued", "dispatching", "needs_review"}):
                    raise StaleConflictError("Wix or Hub changed; review again")
                actual = source.values[low.field_name]
                expected = _coerce_selected_value("active" if low.field_name == "visible" else low.field_name, low.external_value)
                if not _same(low.field_name, expected, actual):
                    raise StaleConflictError("Wix changed since conflict review; refresh and decide again")
                for action in actions:
                    if action.channel == "wix" and not _same(low.field_name,
                            _coerce_selected_value("active" if low.field_name == "visible" else low.field_name, action.before_value), actual):
                        raise StaleConflictError("Wix changed since conflict preview")
                    if action.channel == "hub" and not any(a.channel == "wix" for a in actions):
                        if not _same(low.field_name, action.after_value, actual):
                            raise UnsupportedConflictAction("Accept only the confirmed Wix value; use the Wix editor for other values")
            queued = False
            wix_fields = {a.field_path for a in actions if a.channel == "wix"}
            for action in actions:
                action.attempted_at = _now()
                if action.channel == "hub":
                    if action.field_path in wix_fields:
                        # Confirm local shop field only with the Wix readback.
                        action.status = "QUEUED"
                        continue
                    if action.field_path not in _PRODUCT_FIELDS:
                        raise UnsupportedConflictAction(str(action.field_path))
                    before = getattr(product, str(action.field_path))
                    setattr(product, str(action.field_path), action.after_value)
                    product.row_version += 1
                    case.hub_row_version = product.row_version
                    action.status = "VERIFIED"
                    action.verified_at = _now()
                    session.add(
                        AuditLog(
                            id=uuid.uuid4(),
                            actor_type="user",
                            actor_id=actor,
                            source="conflict_wizard",
                            action="conflict.apply_hub",
                            entity_type="product",
                            entity_id=product.id,
                            changed_fields=[str(action.field_path)],
                            before_data={str(action.field_path): before},
                            after_data={str(action.field_path): action.after_value},
                            correlation_id=case.id,
                        )
                    )
                elif action.channel == "wix":
                    if not channel_apply_enabled or source is None or not source.can_write:
                        raise UnsupportedConflictAction("Channel apply is disabled")
                    if source is None or low is None or queued:
                        raise UnsupportedConflictAction("One exact reviewed Wix field is required")
                    field_name = low.field_name
                    desired = action.after_value
                    if (field_name == "visible" and not isinstance(desired, bool)
                         or field_name != "visible" and not isinstance(desired, str)
                         or field_name == "name" and not str(desired).strip()):
                        raise ValueError("Invalid reviewed Wix value")
                    event = append_outbox_event(
                        session, aggregate_type="product", aggregate_id=product.id, event_type=WIX_EVENT,
                        payload={"external_id": source.external_id, "base_token": source.base_token,
                            "base_values": source.values, "changes": {field_name: desired}, "dispatch_started": False,
                            "bullet_points": None, "conflict_case_id": str(case.id), "conflict_action_id": str(action.id),
                            "sync_conflict_id": str(low.id)},
                    )
                    product.attributes = {**product.attributes, "wix_edit": {
                        "event_id": str(event.id), "state": "queued", "changes": {field_name: desired},
                    }}
                    product.row_version += 1
                    case.hub_row_version = product.row_version
                    action.outbox_event_id = event.id
                    action.status = "QUEUED"
                    queued = True
                else:
                    raise UnsupportedConflictAction(f"Channel {action.channel} is not supported")
            if not queued and low is not None and low.channel == "wix":
                low.resolution = "accept_external"
                low.resolved_by = actor
                low.resolved_at = _now()
            case.status = "PARTIALLY_RESOLVED" if queued else "RESOLVED"
            case.resolved_at = None if queued else _now()
            case.row_version += 1
            session.flush()
            return case

    def finish_wix_action(self, event: OutboxEvent) -> None:
        action_id = uuid.UUID(str(event.payload["action_id"]))
        sync_id = uuid.UUID(str(event.payload["sync_conflict_id"]))
        with session_scope(self._factory) as session:
            action = session.get(ConflictAction, action_id)
            if action is None:
                return
            action.status = "VERIFIED"
            action.verified_at = _now()
            for sibling in session.scalars(select(ConflictAction).where(
                ConflictAction.conflict_case_id == action.conflict_case_id,
                ConflictAction.status == "QUEUED", ConflictAction.channel == "hub",
                ConflictAction.field_path == action.field_path,
            )):
                sibling.status = "VERIFIED"
                sibling.verified_at = _now()
            low = session.get(SyncConflict, sync_id)
            if low is not None and low.resolved_at is None:
                low.resolution = "keep_hub_and_push"
                low.resolved_by = "conflict-wizard"
                low.resolved_at = _now()
            case = session.get(ConflictCase, action.conflict_case_id)
            if case is not None:
                session.flush()
                pending = session.scalar(
                    select(ConflictAction.id)
                    .where(
                        ConflictAction.conflict_case_id == case.id,
                        ConflictAction.status.in_(("PLANNED", "QUEUED", "RUNNING", "FAILED")),
                    )
                    .limit(1)
                )
                if pending is None:
                    case.status = "RESOLVED"
                    case.resolved_at = _now()
                    case.row_version += 1

    def fail_wix_action(self, event: OutboxEvent, error: str) -> None:
        """Mirror worker failure into the durable case without closing it."""
        action_id = uuid.UUID(str(event.payload["action_id"]))
        with session_scope(self._factory) as session:
            action = session.get(ConflictAction, action_id)
            if action is None:
                return
            action.status = "FAILED"
            action.error = error[:4000]
            case = session.get(ConflictCase, action.conflict_case_id)
            if case is not None:
                case.status = "PARTIALLY_RESOLVED"
                case.resolved_at = None
                case.row_version += 1


def _resolve_owner(
    session: Session, low: SyncConflict
) -> tuple[Product | None, ProductVariant | None]:
    if low.entity_type == "product":
        return session.get(Product, low.internal_entity_id), None
    variant = session.get(ProductVariant, low.internal_entity_id)
    return (
        (session.get(Product, variant.product_id), variant) if variant is not None else (None, None)
    )


def _not_relevant(product: Product, low: SyncConflict, products: ProductHubRepository) -> bool:
    if product.archived_at is not None:
        return True
    if low.field_name in {"mapping", "channel_mapping"} and low.channel == "wix":
        publishable = product.attributes.get("wix_publish_eligible")
        return publishable is False or str(publishable).casefold() == "false"
    if low.field_name == "sku" and isinstance(low.external_value, str):
        resolved = products.resolve_sku(low.external_value)
        return resolved is not None and resolved.product.id == product.id
    return False


def _revision(low: SyncConflict) -> str | None:
    return low.external_updated_at.isoformat() if low.external_updated_at else None


def _coerce_selected_value(field_path: str, value: object) -> object:
    """Convert a user/source value to the Hub column's real type before planning."""
    if field_path != "active":
        return value
    if isinstance(value, bool):
        return value
    normalized = str(value or "").strip().casefold()
    if normalized in {"true", "1", "yes", "ja", "on"}:
        return True
    if normalized in {"false", "0", "no", "nein", "off"}:
        return False
    raise ValueError("Aktiv/Sichtbar erwartet Ja oder Nein")


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _conflict_summary(field_name: str, channel: str, external_value: object) -> str:
    """Create a useful queue summary without exposing raw JSON implementation details."""
    if field_name in {"mapping", "channel_mapping"} and channel == "wix":
        state = ""
        if isinstance(external_value, dict):
            state = str(external_value.get("state") or "").strip()
        messages = {
            "not_found": "Wix-Produkt unter der gespeicherten ID nicht gefunden; mögliche Ersatz-ID suchen.",
            "permission_denied": "Wix-Zugriff verweigert; zuerst Berechtigung prüfen.",
            "temporary_error": "Wix vorübergehend nicht erreichbar; später erneut prüfen.",
            "configuration_error": "Wix-Zugangsdaten fehlen; Dienstkonfiguration prüfen.",
            "invalid_mapping": "Gespeicherte Wix-ID ist ungültig; Mapping korrigieren.",
            "unmapped": "Für dieses Hub-Produkt besteht noch keine Wix-Verknüpfung.",
            "invalid_response": "Wix-Antwort ist unlesbar; Verbindung und Produkt prüfen.",
        }
        return messages.get(state, "Wix-Verknüpfung konnte nicht bestätigt werden; Details prüfen.")
    return f"{channel}: Product Hub und Channel enthalten unterschiedliche Werte."
