"""Read-only Wix source snapshots for mapped Product Hub products.

This is deliberately not an importer/matcher: only existing ``channel_mapping`` rows
are read.  It archives Wix product/variant/inventory source data, mirrors image
metadata, and feeds safe field differences into the conflict wizard's low-level
``sync_conflict`` ledger.  It never calls a Wix write endpoint and never downloads
image bytes.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import logging
import uuid
from dataclasses import dataclass, field
from collections import Counter
from decimal import Decimal
from collections.abc import Mapping, Sequence
from typing import Any, Literal, Protocol

from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.exc import IntegrityError
import httpx

from xw_office.core.database import session_scope
from sqlalchemy import select
from xw_office.repositories.product_hub import ProductHubRepository
from xw_office.repositories.product_hub import ProductFilter
from xw_office.repositories.product_hub_sync import SyncRepository
from xw_office.repositories.settings_kv import SettingKvRepository
from xw_office.models.product_hub import ChannelMapping, Product, ProductVariant
from xw_office.services.product_hub.conflicts.normalizer import equivalent
from xw_office.services.product_hub.wix_import import _inline_variants, gallery_assets, variant_sku
from xw_office.services.product_hub.wix_catalog_import import import_wix_parent, _price, _decimal
from xw_office.services.product_hub.wix_catalog_edit import catalog_values
from xw_office.services.wix.identifiers import WIX_CATALOG_MISSING, canonical_wix_id
from xw_office.services.wix.metadata_edit import cached_metadata, digital_variant_evidence

logger = logging.getLogger(__name__)


class WixSnapshotSource(Protocol):
    def get_product_raw(self, product_id: str) -> dict[str, Any] | None: ...

    def query_variants(self, product_id: str, *, strict: bool = False) -> list[dict[str, Any]]: ...

    def query_inventory(self, product_id: str, *, strict: bool = False) -> list[dict[str, Any]]: ...


class WixCatalogIndexSource(Protocol):
    """Cheap paginated catalog index used to avoid per-product detail reads."""

    def list_products(self, *, include_hidden: bool = True, strict: bool = False) -> Sequence[object]: ...


@dataclass(frozen=True)
class WixParentImportResult:
    external_id: str
    state: Literal["available", "review", "unavailable"]
    product: Product | None = None
    reason: str = ""


@dataclass
class WixSnapshotReport:
    mappings_seen: int = 0
    unmapped_hub_products: int = 0
    catalog_products_indexed: int = 0
    products_fetched: int = 0
    products_cached: int = 0
    products_missing_from_index: int = 0
    catalog_absence_confirmed: int = 0
    full_refresh: bool = False
    payloads_archived: int = 0
    payloads_unchanged: int = 0
    images_created: int = 0
    images_updated: int = 0
    images_marked_stale: int = 0
    fields_adopted: int = 0
    conflicts_created: int = 0
    conflicts_updated: int = 0
    conflicts_resolved: int = 0
    mapping_conflicts_created: int = 0
    mapping_conflicts_updated: int = 0
    mapping_conflicts_resolved: int = 0
    unmapped_mapping_conflicts_created: int = 0
    unmapped_mapping_conflicts_updated: int = 0
    unmapped_mapping_conflicts_resolved: int = 0
    duplicate_wix_skus: int = 0
    duplicate_sku_conflicts_created: int = 0
    duplicate_sku_conflicts_updated: int = 0
    duplicate_sku_conflicts_resolved: int = 0
    wix_only_catalog_products: int = 0
    wix_only_catalog_variants: int = 0
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, object]:
        return {
            "mappings_seen": self.mappings_seen,
            "unmapped_hub_products": self.unmapped_hub_products,
            "catalog_products_indexed": self.catalog_products_indexed,
            "products_fetched": self.products_fetched,
            "products_cached": self.products_cached,
            "products_missing_from_index": self.products_missing_from_index,
            "catalog_absence_confirmed": self.catalog_absence_confirmed,
            "full_refresh": self.full_refresh,
            "payloads_archived": self.payloads_archived,
            "payloads_unchanged": self.payloads_unchanged,
            "images_created": self.images_created,
            "images_updated": self.images_updated,
            "images_marked_stale": self.images_marked_stale,
            "fields_adopted": self.fields_adopted,
            "conflicts_created": self.conflicts_created,
            "conflicts_updated": self.conflicts_updated,
            "conflicts_resolved": self.conflicts_resolved,
            "mapping_conflicts_created": self.mapping_conflicts_created,
            "mapping_conflicts_updated": self.mapping_conflicts_updated,
            "mapping_conflicts_resolved": self.mapping_conflicts_resolved,
            "unmapped_mapping_conflicts_created": self.unmapped_mapping_conflicts_created,
            "unmapped_mapping_conflicts_updated": self.unmapped_mapping_conflicts_updated,
            "unmapped_mapping_conflicts_resolved": self.unmapped_mapping_conflicts_resolved,
            "duplicate_wix_skus": self.duplicate_wix_skus,
            "duplicate_sku_conflicts_created": self.duplicate_sku_conflicts_created,
            "duplicate_sku_conflicts_updated": self.duplicate_sku_conflicts_updated,
            "duplicate_sku_conflicts_resolved": self.duplicate_sku_conflicts_resolved,
            "wix_only_catalog_products": self.wix_only_catalog_products,
            "wix_only_catalog_variants": self.wix_only_catalog_variants,
            "errors": list(self.errors),
        }


class WixSnapshotService:
    """Synchronise mapped Wix read models into the Hub's source/provenance records."""

    def __init__(
        self,
        factory: sessionmaker[Session],
        *,
        wix_client: WixSnapshotSource,
        wix_catalog_client: WixCatalogIndexSource | None = None,
    ) -> None:
        self._factory = factory
        self._products = ProductHubRepository(factory)
        self._sync = SyncRepository(factory)
        self._wix = wix_client
        self._catalog = wix_catalog_client

    def import_catalog_parent(self, external_id: str) -> Product:
        """Import confirmed Wix parent + all variants in one local transaction.

        A strict catalog scan verifies cross-product SKU uniqueness, then the
        detailed read supplies source metadata; no provider write occurs.
        """
        rows, counts = self._strict_import_index()
        return self._import_indexed_parent(external_id, rows, counts)

    def _strict_import_index(self) -> tuple[Sequence[object], Counter[str]]:
        if self._catalog is None:
            raise RuntimeError("Wix catalog not configured.")
        rows = self._catalog.list_products(include_hidden=True, strict=True)
        counts = Counter(entry["sku"].casefold() for row in rows for entry in _catalog_sku_entries(row))
        return rows, counts

    def import_catalog_parents(self, external_ids: Sequence[str]) -> list[WixParentImportResult]:
        """One complete index read, explicit parent selection, one transaction per parent.

        A catalogue-read failure aborts the whole request before any local write.
        Review/transport failures of individual parents do not roll back completed
        siblings. Repeating a selection returns the same canonical product IDs.
        """
        targets = [_canonical_wix_id(value) for value in external_ids]
        if not 1 <= len(targets) <= 50 or not all(targets) or len(targets) != len({target.casefold() for target in targets}):
            raise ValueError("Select 1–50 distinct Wix parent IDs.")
        rows, counts = self._strict_import_index()
        results = []
        for target in targets:
            try:
                product = self._import_indexed_parent(target, rows, counts)
                results.append(WixParentImportResult(target, "available", product))
            except ValueError as exc:
                results.append(WixParentImportResult(target, "review", reason=str(exc)))
            except IntegrityError:
                results.append(WixParentImportResult(target, "review", reason="Concurrent mapping or SKU change; reload and review."))
            except (RuntimeError, httpx.HTTPError):
                results.append(WixParentImportResult(target, "unavailable", reason="Wix detail could not be verified; retry later."))
        return results

    def _import_indexed_parent(self, external_id: str, rows: Sequence[object], counts: Counter[str]) -> Product:
        target = _canonical_wix_id(external_id)
        candidates = [row for row in rows if _canonical_wix_id(_index_value(row, "id")) == target]
        if not target or len(candidates) != 1:
            raise ValueError("Wix parent identity missing or ambiguous.")
        target_entries = _catalog_sku_entries(candidates[0])
        skus = {entry["sku"].casefold() for entry in target_entries}
        for sku in skus:
            if counts[sku] != 1:
                raise ValueError("Wix SKU collision; review before import.")
        raw = self._wix.get_product_raw(target)
        if raw is None:
            raise RuntimeError("Wix product detail unavailable.")
        variants = _inline_variants(raw)
        if not variants and not _is_catalog_v1(self._wix):
            variants = self._wix.query_variants(target, strict=True)
            if not variants:
                raise RuntimeError("Wix V3 variant coverage incomplete.")
        indexed_variants = _sequence_values(_index_value(candidates[0], "variants"))
        if indexed_variants:
            indexed_ids = {_canonical_wix_id(_index_value(row, "id")): str(_index_value(row, "sku") or "").strip().casefold() for row in indexed_variants}
            detailed_ids = {_canonical_wix_id(row.get("variantId") or row.get("id")): variant_sku(row).casefold() for row in variants}
            if indexed_ids != detailed_ids or len(indexed_variants) != len(variants) or len(indexed_ids) != len(variants):
                raise ValueError("Wix variant index and detail disagree; reload before import.")
        detailed_skus = {variant_sku(row).casefold() for row in (variants or [raw]) if variant_sku(row)}
        if detailed_skus != skus:
            raise ValueError("Wix SKU index and detail disagree; reload before import.")
        existing = [m for m in self._products.list_channel_mappings_by_channel(channel="wix", entity_type="product")
                    if _canonical_wix_id(m.external_id) == target]
        if len(existing) == 1:
            with SettingKvRepository(self._factory).advisory_lock(f"product-onboarding:{existing[0].internal_entity_id}"):
                return import_wix_parent(self._factory, external_id=target, raw=raw, variants=variants)
        return import_wix_parent(self._factory, external_id=target, raw=raw, variants=variants)

    def run(self, *, force: bool = False) -> WixSnapshotReport:
        report = WixSnapshotReport(full_refresh=force)
        credential_check = getattr(self._wix, "has_credentials", None)
        if callable(credential_check) and not credential_check():
            report.errors.append("Wix credentials are not configured for the Product Hub service")
            return report
        mappings = [
            *self._products.list_channel_mappings_by_channel(channel="wix", entity_type="product"),
            *self._products.list_channel_mappings_by_channel(channel="wix", entity_type="variant"),
        ]
        report.mappings_seen = len(mappings)
        catalog_index = self._load_catalog_index(mappings, report, force=force)
        self._scan_unmapped_hub_products(mappings, catalog_index, report)
        self._scan_catalog_reconciliation(mappings, catalog_index, report)
        groups: dict[uuid.UUID, list[ChannelMapping]] = {}
        for mapping in mappings:
            product_id = _mapping_product_id(mapping, self._products)
            if product_id is None:
                report.errors.append(f"{mapping.external_id}: mapped Product Hub variant is missing")
                continue
            groups.setdefault(product_id, []).append(mapping)
        for product_id, group in groups.items():
            with SettingKvRepository(self._factory).advisory_lock(f"product-onboarding:{product_id}"):
                details: dict[str, tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]] = {}
                for mapping in group:
                    try:
                        external_product_id = _mapping_external_product_id(mapping)
                        if not external_product_id:
                            raise RuntimeError("Wix-Varianten-Mapping enthält keine übergeordnete Produkt-ID")
                        index_entry = (
                            catalog_index.get(_canonical_wix_id(external_product_id))
                            if catalog_index is not None
                            else None
                        )
                        if catalog_index is not None and index_entry is None:
                            report.products_missing_from_index += 1
                            # A partial index response must never turn a healthy mapping into
                            # a critical case. Confirm absence with the established detail
                            # endpoint, which is also how legacy/malformed IDs are diagnosed.
                            self._snapshot_one(
                                mapping, product_id, external_product_id, report, details, catalog_complete=True
                            )
                            continue
                        if (
                            index_entry is not None
                            and not force
                            and mapping.entity_type == "product"
                            and _mapping_is_current(mapping, index_entry)
                        ):
                            report.products_cached += 1
                            self._record_mapping_healthy(
                                mapping=mapping,
                                report=report,
                            )
                            continue
                        self._snapshot_one(
                            mapping, product_id, external_product_id, report, details,
                            catalog_complete=catalog_index is not None, index_entry=index_entry,
                        )
                    except Exception as exc:  # noqa: BLE001 - one remote object must not abort a scan
                        logger.exception("Wix snapshot failed for %s", mapping.external_id)
                        report.errors.append(f"{mapping.external_id}: {exc}")
                        self._record_mapping_failure(
                            mapping=mapping,
                            error=str(exc),
                            report=report,
                        )
        return report

    def _scan_unmapped_hub_products(
        self,
        mappings: list[Any],
        catalog_index: dict[str, object] | None,
        report: WixSnapshotReport,
    ) -> None:
        """Surface active Hub products with no Wix relation as actionable cases.

        The former mapped-only scan could only diagnose a stale relation.  It
        silently skipped products that had never received one, even where the
        current Wix catalogue was available to propose an exact SKU candidate.
        This creates no mapping and writes nothing to Wix; it only records a
        conflict for the existing wizard workflow.
        """
        if catalog_index is None:
            return
        mapped_product_ids: set[uuid.UUID] = set()
        for mapping in mappings:
            product_id = _mapping_product_id(mapping, self._products)
            if product_id is not None:
                mapped_product_ids.add(product_id)
        for product in self._products.list_products(ProductFilter(active=True)):
            if product.id in mapped_product_ids:
                continue
            publishable = (product.attributes or {}).get("wix_publish_eligible")
            if publishable is False or str(publishable).casefold() == "false":
                continue
            report.unmapped_hub_products += 1
            expected = {"state": "missing_mapping", "sku": product.sku}
            actual = {"state": "unmapped", "sku": product.sku}
            _, outcome = self._sync.upsert_scanned_conflict(
                channel="wix",
                entity_type="product",
                internal_entity_id=product.id,
                field_name="mapping",
                hub_value=expected,
                external_value=actual,
            )
            if outcome == "created":
                report.unmapped_mapping_conflicts_created += 1
            elif outcome == "updated":
                report.unmapped_mapping_conflicts_updated += 1
            elif outcome == "resolved":
                report.unmapped_mapping_conflicts_resolved += 1

    def _load_catalog_index(
        self, mappings: list[Any], report: WixSnapshotReport, *, force: bool
    ) -> dict[str, object] | None:
        """Return a current Wix index, or safely fall back to detail reads."""
        if self._catalog is None:
            return None
        try:
            rows = self._catalog.list_products(include_hidden=True, strict=True)
        except Exception as exc:  # noqa: BLE001 - source scan stays best-effort
            logger.warning("Wix catalog index unavailable; falling back to detail reads: %s", exc)
            report.errors.append("Wix catalog index unavailable; used full detail fallback")
            return None
        index = {
            _canonical_wix_id(_index_value(row, "id")): row
            for row in rows
            if _index_value(row, "id")
        }
        report.catalog_products_indexed = len(index)
        if mappings and not index:
            report.errors.append("Wix catalog index was empty; used full detail fallback")
            return None
        return index

    def _scan_catalog_reconciliation(
        self,
        mappings: list[Any],
        catalog_index: dict[str, object] | None,
        report: WixSnapshotReport,
    ) -> None:
        """Reconcile Wix-wide SKU uniqueness and mapping coverage read-only.

        A snapshot was originally centred on existing mappings.  This additional
        pass also sees the rest of the catalog: it creates durable duplicate-SKU
        cases for affected Hub products and exposes Wix-only records in the scan
        report.  Records without any Hub counterpart intentionally remain a
        report item instead of inventing a canonical Hub product.
        """
        if catalog_index is None:
            return
        rows = list(catalog_index.values())
        by_sku: dict[str, list[dict[str, str]]] = {}
        for row in rows:
            for entry in _catalog_sku_entries(row):
                key = entry["sku"].casefold()
                by_sku.setdefault(key, []).append(entry)
        duplicates = {sku: entries for sku, entries in by_sku.items() if len(entries) > 1}
        report.duplicate_wix_skus = len(duplicates)

        mapped_parents = {
            _canonical_wix_id(_mapping_external_product_id(mapping)).casefold()
            for mapping in mappings
            if _canonical_wix_id(_mapping_external_product_id(mapping))
        }
        mapped_variant_ids = {
            (_canonical_wix_id(mapping.external_parent_id).casefold(),
             _canonical_wix_id(mapping.external_id).casefold())
            for mapping in mappings
            if mapping.entity_type == "variant" and _canonical_wix_id(mapping.external_id)
        }
        report.wix_only_catalog_products = sum(
            1
            for row in rows
            if _canonical_wix_id(_index_value(row, "id")).casefold() not in mapped_parents
        )
        report.wix_only_catalog_variants = sum(
            1
            for row in rows
            for entry in _catalog_sku_entries(row)
            if entry["variant_external_id"]
            and (entry["external_id"].casefold(), entry["variant_external_id"].casefold()) not in mapped_variant_ids
        )

        for product in self._products.list_products(ProductFilter(active=True)):
            sku = str(product.sku or "").strip()
            expected: dict[str, object] = {"sku": sku}
            entries = duplicates.get(sku.casefold()) if sku else None
            actual: dict[str, object]
            if entries:
                actual = {"state": "duplicate_sku", "sku": sku, "matches": entries}
            else:
                # Same sentinel resolves a previously observed duplicate case
                # without touching normal field-drift conflicts.
                actual = expected
            _, outcome = self._sync.upsert_scanned_conflict(
                channel="wix",
                entity_type="product",
                internal_entity_id=product.id,
                field_name="wix_sku_uniqueness",
                hub_value=expected,
                external_value=actual,
            )
            if outcome == "created":
                report.duplicate_sku_conflicts_created += 1
            elif outcome == "updated":
                report.duplicate_sku_conflicts_updated += 1
            elif outcome == "resolved":
                report.duplicate_sku_conflicts_resolved += 1

    def _snapshot_one(
        self,
        mapping: ChannelMapping,
        product_id: uuid.UUID,
        external_product_id: str,
        report: WixSnapshotReport,
        details: dict[str, tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]],
        *, catalog_complete: bool = False, index_entry: object | None = None,
    ) -> None:
        key = canonical_wix_id(external_product_id)
        if key in details:
            raw, variants, inventory = details[key]
        else:
            raw_value = self._wix.get_product_raw(external_product_id)
            if raw_value is None or canonical_wix_id(raw_value.get("id")) != key:
                failure_reader = getattr(self._wix, "get_last_product_raw_failure", None)
                failure = failure_reader() if callable(failure_reader) else None
                status_codes = failure.get("status_codes") if isinstance(failure, dict) else None
                if (raw_value is None and catalog_complete and index_entry is None and isinstance(failure, dict)
                        and failure.get("state") == "not_found" and isinstance(status_codes, list)
                        and status_codes and all(code in {404, 410} for code in status_codes)):
                    self._mark_catalog_absent(mapping, report, parent_absent=True)
                    self._record_mapping_failure(mapping=mapping, error="Confirmed Wix parent absence", report=report,
                                                 failure_override={**failure, "catalog_absence_confirmed": True})
                    return
                error = str((failure or {}).get("error") or ("product detail fetch returned nothing" if raw_value is None else "product detail identity unavailable"))
                raise RuntimeError(error)
            raw = raw_value
            if _is_catalog_v1(self._wix):
                variants = _inline_variants(raw)
                inventory = []
            else:
                variants = _inline_variants(raw) or self._wix.query_variants(external_product_id, strict=True)
                inventory = self._wix.query_inventory(external_product_id, strict=True)
            details[key] = (raw, variants, inventory)
        if mapping.entity_type == "variant" and not _raw_has_variant(
            {"variants": variants}, mapping.external_id
        ):
            if catalog_complete and index_entry is not None and not _is_catalog_v1(self._wix):
                indexed = _sequence_values(_index_value(index_entry, "variants"))
                ids = [_canonical_wix_id(_index_value(row, "id")).casefold() for row in indexed]
                detailed = [_canonical_wix_id(row.get("variantId") or row.get("id")).casefold() for row in variants]
                if ids and all(ids) and all(detailed) and len(ids) == len(set(ids)) == len(detailed) == len(set(detailed)) and set(ids) == set(detailed):
                    self._mark_catalog_absent(mapping, report)
                    self._record_mapping_failure(mapping=mapping, error="Confirmed Wix variant absence", report=report,
                        failure_override={"state": "not_found", "catalog_absence_confirmed": True})
                    return
            raise RuntimeError("Wix-Variante unter der gespeicherten ID nicht gefunden")
        self._record_mapping_healthy(mapping=mapping, report=report)
        previous = self._sync.get_latest_external_payload(
            channel="wix", entity_type="product", external_id=external_product_id,
        )
        previous_raw = previous.payload.get("product") if previous else None
        baseline_values = catalog_values(previous_raw) if isinstance(previous_raw, dict) else {}
        payload: dict[str, object] = {
            "product": raw,
            "variants": variants,
            "inventory": inventory,
        }
        payload_hash = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
        ).hexdigest()
        def archive_confirmed_read() -> None:
            _, archived = self._sync.archive_external_payload_if_changed(
                channel="wix",
                entity_type="product",
                external_id=external_product_id,
                payload=payload,
                payload_hash=payload_hash,
            )
            report.payloads_archived += int(archived)
            report.payloads_unchanged += int(not archived)
            self._products.record_channel_pull(
                mapping.id,
                external_revision=str(raw.get("revision") or raw.get("_revision") or "") or None,
                payload_hash=payload_hash,
                external_updated_at=_updated_at(raw),
            )
        gallery, media_complete = gallery_assets(raw)
        all_parent_ids = {
            _mapping_external_product_id(item)
            for item in self._products.list_channel_mappings(entity_type="product", internal_entity_id=product_id)
            if item.channel == "wix"
        }
        for variant in self._products.list_variants(product_id):
            all_parent_ids.update(
                _mapping_external_product_id(item)
                for item in self._products.list_channel_mappings(
                    entity_type="variant", internal_entity_id=variant.id
                ) if item.channel == "wix"
            )
        product = self._products.get_product(product_id)
        if product is None:
            raise RuntimeError(f"mapped Product Hub product {product_id} is missing")
        pending = product.attributes.get("wix_edit")
        if not (isinstance(pending, dict) and pending.get("gallery_edit")
                and pending.get("state") in {"queued", "dispatching", "needs_review"}):
            created, updated, stale = self._products.sync_wix_image_assets(
                product_id, images=gallery,
                mark_stale=media_complete and len(all_parent_ids) <= 1,
            )
            report.images_created += created
            report.images_updated += updated
            report.images_marked_stale += stale
        if mapping.entity_type != "product":
            self._adopt_variant_readback(mapping, product_id, raw, variants, report)
            archive_confirmed_read()
            report.products_fetched += 1
            return
        if len(all_parent_ids) <= 1:
            metadata = cached_metadata(raw, "v1" if _is_catalog_v1(self._wix) else "v3")
            if metadata is not None and not (isinstance(pending, dict) and (pending.get("metadata_edit") or pending.get("category_edit"))
                    and pending.get("state") in {"queued", "dispatching", "needs_review"}):
                old = product.attributes.get("wix_metadata")
                if isinstance(old, dict) and old.get("main_category_id") == metadata["main_category_id"] and old.get("main_category_name"):
                    metadata["main_category_name"] = old["main_category_name"]
                local: dict[str, Any] = {}
                brand = metadata["brand"]
                if isinstance(brand, dict) and brand["name"] != product.brand_name:
                    local["brand_name"] = brand["name"]
                elif brand is None and isinstance(old, dict) and old.get("brand") is not None:
                    local["brand_name"] = None
                if old != metadata:
                    local["attributes"] = {**product.attributes, "wix_metadata": metadata}
                if local:
                    product = self._products.update_product(product_id, expected_row_version=product.row_version, **local)
                    self._products.record_audit(actor_type="system", actor_id="wix-snapshot", entity_type="product",
                        entity_id=product_id, action="wix_metadata_readback_adopted", changed_fields=list(local))
                    report.fields_adopted += 1
        pending_fields = (
            pending.get("changes", {}) if isinstance(pending, dict)
            and pending.get("state") in {"queued", "dispatching", "needs_review", "conflict"}
            else {}
        )
        pending_state = pending.get("state") if isinstance(pending, dict) else None
        if not isinstance(pending_fields, dict):
            pending_fields = {}
        for key, hub_value, wix_value in _comparable_fields(product, raw):
            if key in pending_fields:
                if pending_state in {"queued", "dispatching"}:
                    continue
                hub_value = str(pending_fields[key]).lower() if key == "visible" else str(pending_fields[key])
            elif key in baseline_values and len(all_parent_ids) <= 1:
                baseline = baseline_values[key]
                baseline_text = str(baseline).lower() if key == "visible" else str(baseline)
                if hub_value == baseline_text and hub_value != wix_value:
                    local_key = "active" if key == "visible" else key
                    local_value: object = wix_value == "true" if key == "visible" else wix_value
                    product = self._products.update_product(
                        product_id, expected_row_version=product.row_version, **{local_key: local_value}
                    )
                    self._products.record_audit(
                        actor_type="system", actor_id="wix-snapshot", entity_type="product",
                        entity_id=product_id, action="wix_readback_adopted", changed_fields=[local_key],
                        before_data={local_key: hub_value}, after_data={local_key: local_value},
                    )
                    report.fields_adopted += 1
                    hub_value = wix_value
            if equivalent(key, hub_value, wix_value):
                wix_value = hub_value
            _, outcome = self._sync.upsert_scanned_conflict(
                channel="wix", entity_type="product", internal_entity_id=product_id,
                field_name=key, hub_value=hub_value, external_value=wix_value,
                external_updated_at=_updated_at(raw),
            )
            if outcome == "created":
                report.conflicts_created += 1
            elif outcome == "updated":
                report.conflicts_updated += 1
            elif outcome == "resolved":
                report.conflicts_resolved += 1
        archive_confirmed_read()
        report.products_fetched += 1

    def _adopt_variant_readback(self, mapping: ChannelMapping, product_id: uuid.UUID,
                                raw: dict[str, Any], variants: list[dict[str, Any]], report: WixSnapshotReport) -> None:
        """Wix owns confirmed sales fields, not tax policy, stock or print data."""
        with session_scope(self._factory) as session:
            product = session.scalar(select(Product).where(Product.id == product_id).with_for_update())
            variant = session.scalar(select(ProductVariant).where(ProductVariant.id == mapping.internal_entity_id).with_for_update())
            if product is None or variant is None or variant.product_id != product_id:
                raise ValueError("Mapped variant unavailable")
            repo = ProductHubRepository(session)
            current_mappings = [m for m in repo.list_channel_mappings(entity_type="variant", internal_entity_id=variant.id)
                                if m.channel == "wix"]
            if (len(current_mappings) != 1 or current_mappings[0].id != mapping.id
                    or not mapping.external_parent_id
                    or current_mappings[0].external_id != mapping.external_id
                    or current_mappings[0].external_parent_id != mapping.external_parent_id
                    or canonical_wix_id(raw.get("id")) != canonical_wix_id(mapping.external_parent_id)):
                return
            pending = product.attributes.get("wix_edit")
            if (isinstance(pending, dict) and pending.get("state") in {"queued", "dispatching", "needs_review", "conflict"}
                    or variant.attributes.get("wix_variant_add")):
                return
            matched = [r for r in variants if canonical_wix_id(r.get("variantId") or r.get("id")) == canonical_wix_id(mapping.external_id)]
            if (len(matched) != 1 or not variant_sku(matched[0]) or variant_sku(matched[0]).casefold() != variant.sku.casefold()
                    or sum(variant_sku(r).casefold() == variant.sku.casefold() for r in variants) != 1):
                return
            row = matched[0]
            changes: dict[str, Any] = {}
            attrs = dict(variant.attributes)
            if str(raw.get("productType") or "").upper() == "DIGITAL":
                attrs.update(digital_variant_evidence(row))
            if isinstance(row.get("visible"), bool) and row["visible"] != variant.active:
                changes["active"] = row["visible"]
            physical = row.get("physicalProperties")
            unit_info = raw.get("physicalProperties")
            unit = unit_info.get("weightMeasurementUnitInfo") if isinstance(unit_info, dict) else None
            measure = unit.get("weightMeasurementUnit") if isinstance(unit, dict) else None
            weight = _decimal(physical.get("weight")) if isinstance(physical, dict) else None
            if raw.get("productType") == "PHYSICAL" and weight is not None and weight < Decimal("1000000") and measure in {"KG", "LB"}:
                grams = (weight * (Decimal(1000) if measure == "KG" else Decimal("453.59237"))).quantize(Decimal("0.001"))
                if grams < Decimal("1000000000") and variant.weight_grams != grams:
                    changes["weight_grams"] = grams
            price_list = repo.get_price_list_by_code("RETAIL_EUR")
            gross, currency = _price(row, raw)
            price_changed = False
            if price_list and gross is not None and currency == "EUR" and gross < Decimal("100000000") and gross == gross.quantize(Decimal("0.0001")):
                current = next((price for price in repo.list_prices(variant.id) if price.price_list_id == price_list.id
                                and price.valid_until is None), None)
                if current is None or current.currency != "EUR" or current.gross_amount != gross:
                    tax = current.tax_rate if current else None
                    net = (gross / (1 + tax / 100)).quantize(Decimal("0.0001")) if tax is not None and tax >= 0 else None
                    repo.set_price(variant.id, price_list_id=price_list.id, currency="EUR", gross_amount=gross,
                                   net_amount=net, tax_rate=tax, source="wix_snapshot")
                    price_changed = True
            if attrs != variant.attributes:
                changes["attributes"] = attrs
            if changes or price_changed:
                # Increment variant revision for price-only changes as well.
                repo.update_variant(variant.id, expected_row_version=variant.row_version, **changes)
                fields = list(changes) + (["price_gross"] if price_changed else [])
                repo.record_audit(actor_type="system", actor_id="wix-snapshot", entity_type="product_variant",
                                  entity_id=variant.id, action="wix_sales_readback_adopted", changed_fields=fields)
                report.fields_adopted += len(fields)

    def _mark_catalog_absent(self, mapping: ChannelMapping, report: WixSnapshotReport, *, parent_absent: bool = False) -> None:
        report.catalog_absence_confirmed += self._products.record_wix_catalog_missing(mapping.id,
            external_id=mapping.external_id, external_parent_id=mapping.external_parent_id, parent_absent=parent_absent)

    def _record_mapping_failure(
        self,
        *,
        mapping: ChannelMapping,
        error: str,
        report: WixSnapshotReport,
        failure_override: dict[str, object] | None = None,
    ) -> None:
        expected = _mapping_state(mapping)
        failure_reader = getattr(self._wix, "get_last_product_raw_failure", None)
        failure = failure_override if failure_override is not None else failure_reader() if callable(failure_reader) else None
        actual = {
            **expected,
            **(failure if isinstance(failure, dict) else {"state": "not_found"}),
            "error": error[:1000],
        }
        _, outcome = self._sync.upsert_scanned_conflict(
            channel="wix",
            entity_type=mapping.entity_type,
            internal_entity_id=mapping.internal_entity_id,
            field_name="mapping",
            hub_value=expected,
            external_value=actual,
        )
        if outcome == "created":
            report.mapping_conflicts_created += 1
        elif outcome == "updated":
            report.mapping_conflicts_updated += 1

    def _record_mapping_healthy(
        self, *, mapping: ChannelMapping, report: WixSnapshotReport
    ) -> None:
        expected = _mapping_state(mapping)
        _, outcome = self._sync.upsert_scanned_conflict(
            channel="wix",
            entity_type=mapping.entity_type,
            internal_entity_id=mapping.internal_entity_id,
            field_name="mapping",
            hub_value=expected,
            external_value=expected,
        )
        if outcome == "resolved":
            report.mapping_conflicts_resolved += 1


def _canonical_wix_id(value: object) -> str:
    """Normalise only for comparison; provenance retains the original external ID."""
    return canonical_wix_id(value)


def _mapping_external_product_id(mapping: ChannelMapping) -> str:
    """A variant is fetched through its Wix parent product, never as a product itself."""
    if mapping.entity_type == "variant":
        return str(mapping.external_parent_id or "").strip()
    return str(mapping.external_id or "").strip()


def _mapping_product_id(
    mapping: ChannelMapping, products: ProductHubRepository
) -> uuid.UUID | None:
    if mapping.entity_type == "product":
        return mapping.internal_entity_id
    variant = products.get_variant(mapping.internal_entity_id)
    product_id = variant.product_id if variant is not None else None
    return product_id if isinstance(product_id, uuid.UUID) else None


def _raw_has_variant(raw: dict[str, Any], external_id: str) -> bool:
    wanted = _canonical_wix_id(external_id).casefold()
    for item in raw.get("variants") or []:
        if not isinstance(item, dict):
            continue
        raw_nested = item.get("variant")
        nested = raw_nested if isinstance(raw_nested, dict) else {}
        actual = _canonical_wix_id(item.get("variantId") or item.get("id") or nested.get("id")).casefold()
        if actual == wanted:
            return True
    return False


def _index_value(row: object, key: str) -> object:
    if isinstance(row, Mapping):
        return row.get(key)
    return getattr(row, key, None)


def _sequence_values(value: object) -> list[object]:
    if isinstance(value, (list, tuple)):
        return list(value)
    return []


def _catalog_sku_entries(row: object) -> list[dict[str, str]]:
    """Flatten parent and variant SKUs from either Wix V1 or V3 index rows."""
    parent_id = _canonical_wix_id(_index_value(row, "id"))
    if not parent_id:
        return []
    parent_name = str(_index_value(row, "name") or "").strip()
    entries: list[dict[str, str]] = []
    variant_skus: set[str] = set()
    variants = _index_value(row, "variants") or []
    if isinstance(variants, (list, tuple)):
        for variant in variants:
            variant_id = _canonical_wix_id(_index_value(variant, "id"))
            sku = str(_index_value(variant, "sku") or "").strip()
            if not sku:
                continue
            variant_skus.add(sku.casefold())
            entries.append(
                {
                    "external_id": parent_id,
                    "name": parent_name,
                    "sku": sku,
                    "variant_external_id": variant_id,
                    "variant_name": str(_index_value(variant, "name") or "").strip(),
                }
            )
    candidate_skus = [
        _index_value(row, "sku"),
        *_sequence_values(_index_value(row, "skus")),
        *_sequence_values(_index_value(row, "all_skus")),
    ]
    seen = {(entry["variant_external_id"], entry["sku"].casefold()) for entry in entries}
    for value in candidate_skus:
        sku = str(value or "").strip()
        if not sku or sku.casefold() in variant_skus or ("", sku.casefold()) in seen:
            continue
        seen.add(("", sku.casefold()))
        entries.append(
            {
                "external_id": parent_id,
                "name": parent_name,
                "sku": sku,
                "variant_external_id": "",
                "variant_name": "",
            }
        )
    return entries


def _mapping_is_current(mapping: ChannelMapping, index_entry: object) -> bool:
    """Only skip a detail fetch when Wix supplied a trustworthy change marker."""
    if mapping.sync_status == WIX_CATALOG_MISSING:
        return False
    remote_revision = str(_index_value(index_entry, "revision") or "").strip()
    local_revision = str(mapping.external_revision or "").strip()
    if remote_revision and local_revision:
        return remote_revision == local_revision

    remote_updated_at = _updated_at(
        {
            "lastUpdatedDate": _index_value(index_entry, "updated_at")
            or _index_value(index_entry, "lastUpdatedDate")
            or _index_value(index_entry, "updatedDate")
            or _index_value(index_entry, "updatedAt")
            or _index_value(index_entry, "_updatedDate"),
        }
    )
    local_updated_at = mapping.last_external_updated_at
    if remote_updated_at is None or local_updated_at is None:
        return False
    if local_updated_at.tzinfo is None:
        local_updated_at = local_updated_at.replace(tzinfo=datetime.timezone.utc)
    return remote_updated_at.astimezone(datetime.timezone.utc) == local_updated_at.astimezone(
        datetime.timezone.utc
    )


def _comparable_fields(product: Any, raw: dict[str, Any]) -> list[tuple[str, str, str]]:
    local = {
        "name": str(product.name or ""), "description": str(product.description or ""),
        "visible": "true" if product.active else "false",
    }
    return [
        (key, local[key], str(value).lower() if isinstance(value, bool) else value)
        for key, value in catalog_values(raw).items()
    ]


def _updated_at(raw: dict[str, Any]) -> datetime.datetime | None:
    value = raw.get("lastUpdatedDate") or raw.get("updatedDate") or raw.get("updatedAt")
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=datetime.timezone.utc)
    except ValueError:
        return None


def _is_catalog_v1(source: WixSnapshotSource) -> bool:
    """Detect V1 without coupling test doubles to Wix's concrete client type."""
    detect_version = getattr(source, "detect_catalog_version", None)
    if not callable(detect_version):
        return False
    version = detect_version()
    return str(getattr(version, "value", version)).lower() == "v1"


def _mapping_state(mapping: ChannelMapping) -> dict[str, str]:
    state = {"external_id": str(mapping.external_id), "state": "mapped"}
    if mapping.entity_type == "variant":
        state["external_parent_id"] = str(mapping.external_parent_id or "")
        state["entity_type"] = "variant"
    return state
