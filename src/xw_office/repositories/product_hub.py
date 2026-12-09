"""Repository layer for the XW Product Hub canonical schema (PR01).

Read/write access to ``product``, ``product_variant`` and the surrounding reference
tables (identifiers, assets, price lists...). This repository does not touch
``SettingKV["inventory.products"]`` / ``inventory.stock_levels`` — those stay owned by
``xw_office.services.inventory.service.InventoryService`` until PR16.
"""
from __future__ import annotations

import datetime
import re
import uuid
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session, sessionmaker

from xw_office.core.database import session_scope
from xw_office.models.product_hub import (
    AuditLog,
    Category,
    ChannelMapping,
    PriceList,
    PrintRule,
    Product,
    ProductAsset,
    ProductCategory,
    ProductEdition,
    ProductIdentifier,
    ProductImprovement,
    ProductPrice,
    ProductSkuAlias,
    ProductTag,
    ProductVariant,
    Tag,
)
from xw_office.models.product_hub_inventory import InventoryStock
from xw_office.models.product_hub_sync import SyncConflict
from xw_office.services.wix.identifiers import WIX_CATALOG_MISSING, canonical_wix_id, matches_wix_mapping

_SLUG_INVALID_CHARS = re.compile(r"[^a-z0-9]+")


class OptimisticLockError(RuntimeError):
    """Raised by :meth:`ProductHubRepository.update_product` on a stale ``row_version``."""


def normalize_sku(raw_sku: str) -> str:
    """Canonical SKU comparison form: trim + uppercase.

    Per docs/product_hub/XW_PRODUCT_HUB_DATA_MODEL.yaml ``constraints_global``: comparison
    uses trim+uppercase; this repository also stores SKUs in this normalized form, matching
    the existing convention in ``ProductCatalogService`` (``part.sku.strip().upper()``).
    """
    return str(raw_sku or "").strip().upper()


def slugify(value: str) -> str:
    """Return a URL-safe slug base (uniqueness is the caller's/repository's job)."""
    text = str(value or "").strip().lower()
    text = _SLUG_INVALID_CHARS.sub("-", text).strip("-")
    return text or "product"


@dataclass(frozen=True)
class ProductFilter:
    """Optional filters for :meth:`ProductHubRepository.list_products`."""

    status: str | None = None
    active: bool | None = None
    family_id: uuid.UUID | None = None
    search: str | None = None
    limit: int | None = None
    offset: int = 0
    #: Curated grouping (grouping.py) archives (soft-deletes) a child product once its
    #: variants move to the parent — it's never hard-deleted, so its history/attributes
    #: survive, but it should never resurface as its own row in a normal product list.
    #: False (the default) hides it; every existing caller wants that, so this is opt-in
    #: rather than opt-out.
    include_archived: bool = False
    catalog_scope: Literal["wix_linked", "historical", "unlinked", "internal_audit"] = "internal_audit"


@dataclass(frozen=True)
class ResolvedSku:
    """Result of :meth:`ProductHubRepository.resolve_sku`."""

    product: Product
    variant: ProductVariant
    #: "sku" when the variant's own SKU matched directly, "alias" when only a
    #: product_sku_alias row matched — the matching engine (PR05) uses this to tell
    #: match_method "exact_sku" apart from "sku_alias".
    matched_via: str = "sku"


def _valid_wix_id_sql(column: Any) -> Any:
    """SQL counterpart of canonical_wix_id for filtering without loading the table."""
    value = func.trim(column)
    return (value.is_not(None) & ~func.lower(value).in_(["", "product_", "variant_"])
            & ~value.contains("|") & ~value.contains(" ") & ~value.contains("\t")
            & ~value.contains("\n") & ~value.contains("\r"))


def _wix_linked_product(*, include_missing: bool = False) -> Any:
    parent_ids = select(ChannelMapping.internal_entity_id).where(
        ChannelMapping.channel == "wix", ChannelMapping.entity_type == "product",
        _valid_wix_id_sql(ChannelMapping.external_id),
    )
    variant_parents = select(ProductVariant.product_id).join(
        ChannelMapping, ChannelMapping.internal_entity_id == ProductVariant.id,
    ).where(ChannelMapping.channel == "wix", ChannelMapping.entity_type == "variant",
            _valid_wix_id_sql(ChannelMapping.external_id), _valid_wix_id_sql(ChannelMapping.external_parent_id))
    if not include_missing:
        parent_ids = parent_ids.where(ChannelMapping.sync_status != WIX_CATALOG_MISSING)
        variant_parents = variant_parents.where(ChannelMapping.sync_status != WIX_CATALOG_MISSING)
    return Product.id.in_(parent_ids) | Product.id.in_(variant_parents)


def _apply_product_filters(stmt: "Select[Any]", filters: ProductFilter) -> "Select[Any]":
    """Shared WHERE-clause builder for :meth:`list_products`/:meth:`count_products`."""
    if not filters.include_archived:
        stmt = stmt.where(Product.archived_at.is_(None))
    if filters.catalog_scope != "internal_audit":
        linked = _wix_linked_product()
        any_mapping = _wix_linked_product(include_missing=True)
        if filters.catalog_scope == "wix_linked":
            stmt = stmt.where(linked)
        elif filters.catalog_scope == "historical":
            stmt = stmt.where(any_mapping & ~linked)
        else:
            stmt = stmt.where(~any_mapping)
    if filters.status is not None:
        stmt = stmt.where(Product.status == filters.status)
    if filters.active is not None:
        stmt = stmt.where(Product.active == filters.active)
    if filters.family_id is not None:
        stmt = stmt.where(Product.family_id == filters.family_id)
    if filters.search:
        needle = f"%{filters.search.strip()}%"
        # Matches the parent's own name/SKU, or *any* of its variants' SKUs - so
        # searching a format-variant SKU (e.g. "XW-102.5-D") still finds its parent
        # row, not just an exact-SKU-only match.
        variant_skus = select(ProductVariant.product_id).where(ProductVariant.sku.ilike(needle))
        alias_skus = select(func.coalesce(ProductVariant.product_id, ProductSkuAlias.product_id)).select_from(
            ProductSkuAlias
        ).outerjoin(ProductVariant, ProductSkuAlias.variant_id == ProductVariant.id).where(ProductSkuAlias.alias_sku.ilike(needle))
        stmt = stmt.where(
            Product.name.ilike(needle) | Product.sku.ilike(needle) | Product.id.in_(variant_skus) | Product.id.in_(alias_skus)
        )
    return stmt


class ProductHubRepository:
    """Data access for the canonical product/variant/pricing/asset schema."""

    def __init__(self, session_or_factory: Session | sessionmaker[Session]) -> None:
        self._session_or_factory = session_or_factory

    @contextmanager
    def _scope(self) -> Generator[Session, None, None]:
        if isinstance(self._session_or_factory, Session):
            yield self._session_or_factory
        else:
            with session_scope(self._session_or_factory) as session:
                yield session

    # -- products -------------------------------------------------------------

    def get_product(self, product_id: uuid.UUID) -> Product | None:
        with self._scope() as session:
            return session.get(Product, product_id)

    def get_product_by_sku(self, sku: str) -> Product | None:
        resolved = self.resolve_sku(sku)
        return resolved.product if resolved is not None else None

    def list_products(self, filters: ProductFilter | None = None) -> list[Product]:
        filters = filters or ProductFilter()
        with self._scope() as session:
            stmt = _apply_product_filters(select(Product), filters).order_by(Product.name, Product.id)
            if filters.limit is not None:
                stmt = stmt.limit(filters.limit).offset(filters.offset)
            return list(session.scalars(stmt).all())

    def count_products(self, filters: ProductFilter | None = None) -> int:
        filters = filters or ProductFilter()
        with self._scope() as session:
            stmt = _apply_product_filters(select(func.count(Product.id)), filters)
            return int(session.scalar(stmt) or 0)

    def open_wix_mapping_conflict_ids(self, entity_ids: list[uuid.UUID]) -> set[uuid.UUID]:
        """Open mapping observations are review signals, never proof of deletion."""
        if not entity_ids:
            return set()
        with self._scope() as session:
            return set(session.scalars(select(SyncConflict.internal_entity_id).where(
                SyncConflict.channel == "wix", SyncConflict.field_name == "mapping",
                SyncConflict.resolved_at.is_(None), SyncConflict.internal_entity_id.in_(entity_ids),
            )).all())

    def create_product(
        self,
        *,
        sku: str,
        name: str,
        status: str = "draft",
        product_type: str = "physical",
        brand_name: str = "",
        category: str = "",
        short_description: str = "",
        description: str = "",
        min_stock_target: int = 5,
        reprint_batch_qty: int = 3,
        stock_enabled: bool = True,
    ) -> tuple[Product, ProductVariant]:
        """Create one canonical product with exactly one default variant.

        Implements the confirmed "safe migration rule": every known SKU is imported as
        its own product with a default variant first; curated grouping into parent
        products (e.g. MusikHeroes families) is a separate, explicit step (PR06+).
        """
        clean_sku = normalize_sku(sku)
        if not clean_sku:
            raise ValueError("sku is required")
        clean_name = str(name or "").strip() or clean_sku
        with self._scope() as session:
            product = Product(
                id=uuid.uuid4(),
                sku=clean_sku,
                name=clean_name,
                category=str(category or "").strip() or None,
                is_digital=not stock_enabled,
                min_stock_target=min_stock_target,
                reprint_batch_qty=reprint_batch_qty,
                status=status,
                brand_name=str(brand_name or "").strip() or None,
                slug=self._generate_unique_slug(session, clean_name or clean_sku),
                short_description=short_description or None,
                description=description or None,
                product_type=product_type,
                active=True,
                attributes={},
                row_version=1,
            )
            session.add(product)
            session.flush()

            variant = ProductVariant(
                id=uuid.uuid4(),
                product_id=product.id,
                sku=clean_sku,
                name=clean_name,
                is_default=True,
                active=True,
                stock_enabled=stock_enabled,
                option_values={},
                attributes={},
            )
            session.add(variant)
            session.flush()
            return product, variant

    def update_product(
        self,
        product_id: uuid.UUID,
        *,
        expected_row_version: int,
        **fields: object,
    ) -> Product:
        """Optimistic-locked partial update; raises :class:`OptimisticLockError` if stale."""
        with self._scope() as session:
            product = session.get(Product, product_id)
            if product is None:
                raise KeyError(f"Product {product_id} not found")
            if product.row_version != expected_row_version:
                raise OptimisticLockError(
                    f"Product {product_id} row_version is {product.row_version}, "
                    f"expected {expected_row_version}"
                )
            for field_name, value in fields.items():
                if not hasattr(product, field_name):
                    raise ValueError(f"Unknown product field: {field_name}")
                setattr(product, field_name, value)
            product.row_version += 1
            product.updated_at = datetime.datetime.now(datetime.timezone.utc)
            session.flush()
            return product

    # -- SKU resolution ---------------------------------------------------------

    def resolve_sku(self, raw_sku: str) -> ResolvedSku | None:
        """Resolve any known SKU (variant SKU or legacy alias) to product + variant."""
        needle = normalize_sku(raw_sku)
        if not needle:
            return None
        with self._scope() as session:
            matched_via = "sku"
            variant = session.scalar(
                select(ProductVariant).where(func.upper(ProductVariant.sku) == needle)
            )
            if variant is None:
                matched_via = "alias"
                alias = session.scalar(
                    select(ProductSkuAlias).where(func.upper(ProductSkuAlias.alias_sku) == needle)
                )
                if alias is None:
                    return None
                if alias.variant_id is not None:
                    variant = session.get(ProductVariant, alias.variant_id)
                if variant is None:
                    variant = session.scalar(
                        select(ProductVariant).where(
                            ProductVariant.product_id == alias.product_id,
                            ProductVariant.is_default.is_(True),
                        )
                    )
                if variant is None:
                    return None
            product = session.get(Product, variant.product_id)
            if product is None:
                return None
            return ResolvedSku(product=product, variant=variant, matched_via=matched_via)

    def resolve_skus(self, raw_skus: list[str]) -> dict[str, ResolvedSku]:
        """Resolve exact variant SKUs and aliases for a set of input SKUs in batches.

        Direct variant matches take precedence over aliases, matching ``resolve_sku``.
        The returned keys are normalized input SKUs; unknown values are omitted.
        """
        needles = list(dict.fromkeys(normalize_sku(sku) for sku in raw_skus))
        needles = [needle for needle in needles if needle]
        if not needles:
            return {}

        with self._scope() as session:
            variants = list(
                session.scalars(
                    select(ProductVariant).where(func.upper(ProductVariant.sku).in_(needles))
                ).all()
            )
            variants_by_sku = {normalize_sku(variant.sku): variant for variant in variants}
            matched_via = {needle: "sku" for needle in variants_by_sku}
            unresolved = [needle for needle in needles if needle not in variants_by_sku]
            if unresolved:
                aliases = list(
                    session.scalars(
                        select(ProductSkuAlias)
                        .where(func.upper(ProductSkuAlias.alias_sku).in_(unresolved))
                        .order_by(ProductSkuAlias.id)
                    ).all()
                )
                aliases_by_sku = {
                    normalize_sku(alias.alias_sku): alias
                    for alias in aliases
                    if normalize_sku(alias.alias_sku) not in variants_by_sku
                }
                linked_ids = [
                    alias.variant_id for alias in aliases_by_sku.values() if alias.variant_id is not None
                ]
                linked_variants = {
                    variant.id: variant
                    for variant in session.scalars(
                        select(ProductVariant).where(ProductVariant.id.in_(linked_ids))
                    ).all()
                } if linked_ids else {}
                default_product_ids = [
                    alias.product_id
                    for alias in aliases_by_sku.values()
                    if alias.variant_id is None or alias.variant_id not in linked_variants
                ]
                defaults = {
                    variant.product_id: variant
                    for variant in session.scalars(
                        select(ProductVariant)
                        .where(
                            ProductVariant.product_id.in_(default_product_ids),
                            ProductVariant.is_default.is_(True),
                        )
                        .order_by(ProductVariant.id)
                    ).all()
                } if default_product_ids else {}
                for needle, alias in aliases_by_sku.items():
                    variant = (
                        linked_variants.get(alias.variant_id)
                        if alias.variant_id is not None
                        else None
                    ) or defaults.get(alias.product_id)
                    if variant is not None:
                        variants_by_sku[needle] = variant
                        matched_via[needle] = "alias"

            product_ids = list({variant.product_id for variant in variants_by_sku.values()})
            products = {
                product.id: product
                for product in session.scalars(select(Product).where(Product.id.in_(product_ids))).all()
            } if product_ids else {}
            return {
                needle: ResolvedSku(
                    product=products[variant.product_id],
                    variant=variant,
                    matched_via=matched_via[needle],
                )
                for needle, variant in variants_by_sku.items()
                if variant.product_id in products
            }

    def add_sku_alias(
        self,
        product_id: uuid.UUID,
        *,
        alias_sku: str,
        variant_id: uuid.UUID | None = None,
        source: str = "manual",
    ) -> ProductSkuAlias:
        """Create a legacy/alternate SKU pointing at ``product_id`` (and, once known,
        directly at its variant — ``resolve_sku`` prefers ``variant_id`` and re-derives
        the product from the *variant's own* ``product_id`` at lookup time, so a later
        :class:`~xw_office.services.product_hub.grouping.GroupingService` re-parent never
        stales this alias out).

        Idempotent: re-adding the same ``alias_sku`` for the same target is a no-op;
        pointing an existing alias at a *different* target raises, since silently
        repointing a legacy SKU is exactly the kind of guess this repository never makes.
        """
        clean_alias = normalize_sku(alias_sku)
        if not clean_alias:
            raise ValueError("alias_sku is required")
        with self._scope() as session:
            existing = session.scalar(
                select(ProductSkuAlias).where(func.upper(ProductSkuAlias.alias_sku) == clean_alias)
            )
            if existing is not None:
                if existing.product_id != product_id or (
                    variant_id is not None and existing.variant_id not in (None, variant_id)
                ):
                    raise ValueError(
                        f"Alias {alias_sku!r} already points to a different product/variant "
                        f"({existing.product_id}/{existing.variant_id})"
                    )
                if variant_id is not None and existing.variant_id is None:
                    existing.variant_id = variant_id
                    session.flush()
                return existing
            alias = ProductSkuAlias(
                product_id=product_id,
                alias_sku=clean_alias,
                source=source,
                variant_id=variant_id,
            )
            session.add(alias)
            session.flush()
            return alias

    def list_sku_aliases(self, product_id: uuid.UUID) -> list[ProductSkuAlias]:
        with self._scope() as session:
            stmt = select(ProductSkuAlias).where(ProductSkuAlias.product_id == product_id)
            return list(session.scalars(stmt).all())

    # -- variants -----------------------------------------------------------

    def list_variants(self, product_id: uuid.UUID) -> list[ProductVariant]:
        with self._scope() as session:
            stmt = (
                select(ProductVariant)
                .where(ProductVariant.product_id == product_id)
                .order_by(ProductVariant.is_default.desc(), ProductVariant.sku)
            )
            return list(session.scalars(stmt).all())

    def create_variant(
        self,
        *,
        product_id: uuid.UUID,
        sku: str,
        name: str,
        option_values: dict[str, object],
        stock_enabled: bool = True,
        weight_grams: Decimal | None = None,
    ) -> ProductVariant:
        clean_sku = normalize_sku(sku)
        if not clean_sku:
            raise ValueError("sku is required")
        clean_options = {
            str(key).strip(): str(value).strip()
            for key, value in option_values.items()
            if str(key).strip() and str(value).strip()
        }
        if not clean_options:
            raise ValueError("option_values are required")
        with self._scope() as session:
            if session.get(Product, product_id) is None:
                raise KeyError(f"Product {product_id} not found")
            if session.scalar(
                select(ProductVariant).where(func.upper(ProductVariant.sku) == clean_sku)
            ) is not None:
                raise ValueError(f"SKU {clean_sku} already exists")
            for existing in session.scalars(
                select(ProductVariant).where(ProductVariant.product_id == product_id)
            ):
                existing_options = {
                    str(key).strip().casefold(): str(value).strip().casefold()
                    for key, value in (existing.option_values or {}).items()
                }
                candidate_options = {
                    key.casefold(): value.casefold() for key, value in clean_options.items()
                }
                if existing_options == candidate_options:
                    raise ValueError("Diese Optionskombination existiert bereits")
            variant = ProductVariant(
                id=uuid.uuid4(),
                product_id=product_id,
                sku=clean_sku,
                name=str(name or "").strip() or clean_sku,
                is_default=False,
                active=True,
                stock_enabled=stock_enabled,
                weight_grams=weight_grams,
                option_values=clean_options,
                attributes={},
            )
            session.add(variant)
            session.flush()
            return variant

    def list_variants_for_products(self, product_ids: list[uuid.UUID]) -> list[ProductVariant]:
        """Batched sibling of :meth:`list_variants` — one query for a whole page of
        parent products, not one query per product (see the parent-list read model)."""
        if not product_ids:
            return []
        with self._scope() as session:
            stmt = (
                select(ProductVariant)
                .where(ProductVariant.product_id.in_(product_ids))
                .order_by(ProductVariant.is_default.desc(), ProductVariant.sku)
            )
            return list(session.scalars(stmt).all())

    def list_products_by_skus(self, skus: list[str]) -> list[Product]:
        """Batched SKU lookup, **including archived products** — unlike
        :meth:`get_product_by_sku`/:meth:`resolve_sku`. Curated grouping never
        changes a variant's own ``sku`` and never touches an archived (grouped-away)
        child's ``Product.sku`` either, so this is how the parent-list read model
        recovers the per-row metadata (format/ensemble/scoring/title_short/...) that
        lived on each row's own ``product.attributes`` before it became a variant of
        someone else's parent — no separate backfill/migration needed."""
        if not skus:
            return []
        needles = {normalize_sku(sku) for sku in skus}
        with self._scope() as session:
            stmt = select(Product).where(func.upper(Product.sku).in_(needles))
            return list(session.scalars(stmt).all())

    def get_variant(self, variant_id: uuid.UUID) -> ProductVariant | None:
        with self._scope() as session:
            return session.get(ProductVariant, variant_id)

    def get_default_variant(self, product_id: uuid.UUID) -> ProductVariant | None:
        with self._scope() as session:
            return session.scalar(
                select(ProductVariant).where(
                    ProductVariant.product_id == product_id,
                    ProductVariant.is_default.is_(True),
                )
            )

    def set_default_variant(self, variant_id: uuid.UUID) -> ProductVariant:
        """Make *variant_id* the sole default variant of its product (transactional).

        This is the DB-portable substitute for a PostgreSQL-only partial unique index
        (see ``models/product_hub.py`` module docstring): every caller that flips
        ``is_default`` must go through here so at most one default variant ever exists
        per product, on every supported dialect including the SQLite test suite.
        """
        with self._scope() as session:
            variant = session.get(ProductVariant, variant_id)
            if variant is None:
                raise KeyError(f"Variant {variant_id} not found")
            others = session.scalars(
                select(ProductVariant).where(
                    ProductVariant.product_id == variant.product_id,
                    ProductVariant.id != variant.id,
                    ProductVariant.is_default.is_(True),
                )
            )
            for other in others:
                other.is_default = False
            variant.is_default = True
            session.flush()
            return variant

    def update_variant(
        self,
        variant_id: uuid.UUID,
        *,
        expected_row_version: int,
        **fields: object,
    ) -> ProductVariant:
        """Optimistic-locked partial update; raises :class:`OptimisticLockError` if stale."""
        with self._scope() as session:
            variant = session.get(ProductVariant, variant_id)
            if variant is None:
                raise KeyError(f"Variant {variant_id} not found")
            if variant.row_version != expected_row_version:
                raise OptimisticLockError(
                    f"Variant {variant_id} row_version is {variant.row_version}, "
                    f"expected {expected_row_version}"
                )
            for field_name, value in fields.items():
                if not hasattr(variant, field_name):
                    raise ValueError(f"Unknown variant field: {field_name}")
                setattr(variant, field_name, value)
            variant.row_version += 1
            variant.updated_at = datetime.datetime.now(datetime.timezone.utc)
            session.flush()
            return variant

    # -- identifiers --------------------------------------------------------

    def list_identifiers(
        self, *, product_id: uuid.UUID | None = None, variant_id: uuid.UUID | None = None
    ) -> list[ProductIdentifier]:
        if product_id is None and variant_id is None:
            raise ValueError("product_id or variant_id is required")
        with self._scope() as session:
            stmt = select(ProductIdentifier)
            if product_id is not None:
                stmt = stmt.where(ProductIdentifier.product_id == product_id)
            if variant_id is not None:
                stmt = stmt.where(ProductIdentifier.variant_id == variant_id)
            return list(session.scalars(stmt).all())

    def list_identifiers_for_products(self, product_ids: list[uuid.UUID]) -> list[ProductIdentifier]:
        """Batched, product-scoped sibling of :meth:`list_identifiers` for the
        parent-list read model — master-seed identifiers are always staged
        product-scoped (see ``import_commit.py``), never variant-scoped, so this
        covers every identifier that import path can create."""
        if not product_ids:
            return []
        with self._scope() as session:
            stmt = select(ProductIdentifier).where(ProductIdentifier.product_id.in_(product_ids))
            return list(session.scalars(stmt).all())

    def add_identifier(
        self,
        *,
        scheme: str,
        value: str,
        normalized_value: str,
        product_id: uuid.UUID | None = None,
        variant_id: uuid.UUID | None = None,
        market: str = "",
        is_primary: bool = False,
        source: str = "",
    ) -> ProductIdentifier:
        if (product_id is None) == (variant_id is None):
            raise ValueError("exactly one of product_id or variant_id is required")
        with self._scope() as session:
            identifier = ProductIdentifier(
                id=uuid.uuid4(),
                product_id=product_id,
                variant_id=variant_id,
                scheme=scheme,
                value=value,
                normalized_value=normalized_value,
                market=market or None,
                is_primary=is_primary,
                source=source or None,
            )
            session.add(identifier)
            session.flush()
            return identifier

    def remove_identifier(self, identifier_id: uuid.UUID) -> None:
        with self._scope() as session:
            identifier = session.get(ProductIdentifier, identifier_id)
            if identifier is None:
                raise KeyError(f"Identifier {identifier_id} not found")
            session.delete(identifier)
            session.flush()

    # -- assets -------------------------------------------------------------

    def list_assets(self, product_id: uuid.UUID) -> list[ProductAsset]:
        with self._scope() as session:
            stmt = (
                select(ProductAsset)
                .where(ProductAsset.product_id == product_id)
                .order_by(ProductAsset.role, ProductAsset.sort_order)
            )
            return list(session.scalars(stmt).all())

    def list_assets_for_products(self, product_ids: list[uuid.UUID]) -> list[ProductAsset]:
        """Return assets for multiple products with one ordered query."""
        if not product_ids:
            return []
        with self._scope() as session:
            stmt = (
                select(ProductAsset)
                .where(ProductAsset.product_id.in_(product_ids))
                .order_by(ProductAsset.product_id, ProductAsset.role, ProductAsset.sort_order)
            )
            return list(session.scalars(stmt).all())

    def get_asset(self, asset_id: uuid.UUID) -> ProductAsset | None:
        with self._scope() as session:
            return session.get(ProductAsset, asset_id)

    def update_asset(
        self,
        asset_id: uuid.UUID,
        *,
        expected_row_version: int,
        **fields: object,
    ) -> ProductAsset:
        """Optimistic-locked metadata update (role/sort_order) — never ``uri``/health
        fields, those stay system-managed (import/health-check owned)."""
        with self._scope() as session:
            asset = session.get(ProductAsset, asset_id)
            if asset is None:
                raise KeyError(f"Asset {asset_id} not found")
            if asset.row_version != expected_row_version:
                raise OptimisticLockError(
                    f"Asset {asset_id} row_version is {asset.row_version}, "
                    f"expected {expected_row_version}"
                )
            if "role" in fields and fields["role"] != asset.role:
                asset.public_share_allowed = False
            for field_name, value in fields.items():
                if not hasattr(asset, field_name):
                    raise ValueError(f"Unknown asset field: {field_name}")
                setattr(asset, field_name, value)
            asset.row_version += 1
            asset.updated_at = datetime.datetime.now(datetime.timezone.utc)
            session.flush()
            return asset

    # -- prices / print rules / improvements ---------------------------------------

    def list_prices(self, variant_id: uuid.UUID) -> list[ProductPrice]:
        with self._scope() as session:
            stmt = select(ProductPrice).where(ProductPrice.variant_id == variant_id).order_by(
                ProductPrice.valid_from.desc()
            )
            return list(session.scalars(stmt).all())

    def list_prices_for_variants(self, variant_ids: list[uuid.UUID]) -> list[ProductPrice]:
        """Batched sibling of :meth:`list_prices` for the parent-list read model."""
        if not variant_ids:
            return []
        with self._scope() as session:
            stmt = select(ProductPrice).where(ProductPrice.variant_id.in_(variant_ids))
            return list(session.scalars(stmt).all())

    def get_price_list_by_code(self, code: str) -> PriceList | None:
        with self._scope() as session:
            return session.scalar(select(PriceList).where(PriceList.code == code))

    def get_price_list(self, price_list_id: uuid.UUID) -> PriceList | None:
        with self._scope() as session:
            return session.get(PriceList, price_list_id)

    def set_price(
        self,
        variant_id: uuid.UUID,
        *,
        price_list_id: uuid.UUID,
        currency: str = "EUR",
        net_amount: Decimal | None = None,
        gross_amount: Decimal | None = None,
        tax_rate: Decimal | None = None,
        valid_from: datetime.datetime | None = None,
        source: str = "manual",
    ) -> ProductPrice:
        """Write a new effective-dated price row, closing out the previously open one.

        Prices are never mutated in place (see migration 011's docstring) — "editing" a
        price means the old value stays in history with a real ``valid_until``, and the
        new value starts a fresh row. No optimistic lock needed: each call is additive.
        """
        effective_from = valid_from or datetime.datetime.now(datetime.timezone.utc)
        with self._scope() as session:
            previous = session.scalar(
                select(ProductPrice)
                .where(
                    ProductPrice.variant_id == variant_id,
                    ProductPrice.price_list_id == price_list_id,
                    ProductPrice.valid_until.is_(None),
                )
                .order_by(ProductPrice.valid_from.desc())
            )
            if previous is not None:
                previous.valid_until = effective_from
            price = ProductPrice(
                id=uuid.uuid4(),
                variant_id=variant_id,
                price_list_id=price_list_id,
                currency=currency,
                net_amount=net_amount,
                gross_amount=gross_amount,
                tax_rate=tax_rate,
                valid_from=effective_from,
                valid_until=None,
                source=source,
            )
            session.add(price)
            session.flush()
            return price

    def get_print_rule(self, variant_id: uuid.UUID) -> PrintRule | None:
        with self._scope() as session:
            return session.scalar(select(PrintRule).where(PrintRule.variant_id == variant_id))

    def list_print_rules_for_variants(self, variant_ids: list[uuid.UUID]) -> list[PrintRule]:
        """Return print rules for multiple variants with one query."""
        if not variant_ids:
            return []
        with self._scope() as session:
            stmt = select(PrintRule).where(PrintRule.variant_id.in_(variant_ids))
            return list(session.scalars(stmt).all())

    def upsert_print_rule(
        self,
        variant_id: uuid.UUID,
        *,
        expected_row_version: int | None = None,
        **fields: object,
    ) -> PrintRule:
        """Create the variant's print rule if it doesn't exist yet, else optimistic-locked
        update. ``expected_row_version`` is required (and checked) only for the update
        path — a first-time create has nothing to conflict with."""
        with self._scope() as session:
            rule = session.scalar(select(PrintRule).where(PrintRule.variant_id == variant_id))
            if rule is None:
                rule = PrintRule(id=uuid.uuid4(), variant_id=variant_id)
                for field_name, value in fields.items():
                    if not hasattr(rule, field_name):
                        raise ValueError(f"Unknown print rule field: {field_name}")
                    setattr(rule, field_name, value)
                session.add(rule)
                session.flush()
                return rule
            if expected_row_version is None or rule.row_version != expected_row_version:
                raise OptimisticLockError(
                    f"Print rule for variant {variant_id} row_version is {rule.row_version}, "
                    f"expected {expected_row_version}"
                )
            for field_name, value in fields.items():
                if not hasattr(rule, field_name):
                    raise ValueError(f"Unknown print rule field: {field_name}")
                setattr(rule, field_name, value)
            rule.row_version += 1
            rule.updated_at = datetime.datetime.now(datetime.timezone.utc)
            session.flush()
            return rule

    def list_improvements(self, product_id: uuid.UUID) -> list[ProductImprovement]:
        with self._scope() as session:
            stmt = (
                select(ProductImprovement)
                .where(ProductImprovement.product_id == product_id)
                .order_by(ProductImprovement.created_at.desc())
            )
            return list(session.scalars(stmt).all())

    def get_improvement(self, improvement_id: uuid.UUID) -> ProductImprovement | None:
        with self._scope() as session:
            return session.get(ProductImprovement, improvement_id)

    def create_improvement(
        self,
        *,
        product_id: uuid.UUID,
        description: str,
        variant_id: uuid.UUID | None = None,
        title: str = "",
        source: str = "internal",
        source_reference: str = "",
        severity: str = "minor",
    ) -> ProductImprovement:
        with self._scope() as session:
            improvement = ProductImprovement(
                id=uuid.uuid4(),
                product_id=product_id,
                variant_id=variant_id,
                title=title or None,
                description=description,
                source=source,
                source_reference=source_reference or None,
                severity=severity,
                status="open",
            )
            session.add(improvement)
            session.flush()
            return improvement

    def update_improvement(
        self,
        improvement_id: uuid.UUID,
        *,
        expected_row_version: int,
        **fields: object,
    ) -> ProductImprovement:
        """Optimistic-locked update, e.g. ``status``/``severity``; setting ``status`` to
        ``"resolved"`` does not auto-stamp ``resolved_at`` — callers (the editing
        service) own that so it stays paired with ``resolved_in_edition_id``."""
        with self._scope() as session:
            improvement = session.get(ProductImprovement, improvement_id)
            if improvement is None:
                raise KeyError(f"Improvement {improvement_id} not found")
            if improvement.row_version != expected_row_version:
                raise OptimisticLockError(
                    f"Improvement {improvement_id} row_version is {improvement.row_version}, "
                    f"expected {expected_row_version}"
                )
            for field_name, value in fields.items():
                if not hasattr(improvement, field_name):
                    raise ValueError(f"Unknown improvement field: {field_name}")
                setattr(improvement, field_name, value)
            improvement.row_version += 1
            session.flush()
            return improvement

    # -- editions -------------------------------------------------------------------

    def create_edition(
        self,
        *,
        product_id: uuid.UUID,
        label: str,
        edition_number: int | None = None,
        notes: str = "",
    ) -> ProductEdition:
        with self._scope() as session:
            edition = ProductEdition(
                id=uuid.uuid4(),
                product_id=product_id,
                label=label,
                edition_number=edition_number,
                status="draft",
                notes=notes or None,
            )
            session.add(edition)
            session.flush()
            return edition

    def list_editions(self, product_id: uuid.UUID) -> list[ProductEdition]:
        with self._scope() as session:
            stmt = (
                select(ProductEdition)
                .where(ProductEdition.product_id == product_id)
                .order_by(ProductEdition.created_at.desc())
            )
            return list(session.scalars(stmt).all())

    def assign_improvements_to_edition(
        self, edition_id: uuid.UUID, improvement_ids: list[uuid.UUID]
    ) -> list[ProductImprovement]:
        """Mark each improvement resolved-in this edition. Silently skips ids that
        don't exist or already belong to a different edition's resolved set — the
        caller (editing service) reports exactly which ids actually changed via the
        returned list, so partial/duplicate input never raises."""
        with self._scope() as session:
            updated: list[ProductImprovement] = []
            for improvement_id in improvement_ids:
                improvement = session.get(ProductImprovement, improvement_id)
                if improvement is None:
                    continue
                improvement.status = "resolved"
                improvement.resolved_in_edition_id = edition_id
                improvement.resolved_at = datetime.datetime.now(datetime.timezone.utc)
                improvement.row_version += 1
                updated.append(improvement)
            session.flush()
            return updated

    # -- channel mappings / cross-source lookups (used by the PR05 matching engine) --

    def get_channel_mapping(
        self, *, channel: str, entity_type: str, external_id: str, external_parent_id: str | None = None
    ) -> ChannelMapping | None:
        with self._scope() as session:
            stmt = select(ChannelMapping).where(
                ChannelMapping.channel == channel,
                ChannelMapping.entity_type == entity_type,
            )
            if channel == "wix" and entity_type == "variant":
                parent = canonical_wix_id(external_parent_id)
                variant = canonical_wix_id(external_id)
                if not parent or not variant:
                    raise ValueError("Wix variant lookup requires a parent ID and variant ID.")
                matches = [
                    row for row in session.scalars(stmt)
                    if matches_wix_mapping(row.entity_type, row.external_id, row.external_parent_id,
                                           parent_id=parent, variant_id=variant)
                ]
                if len(matches) > 1:
                    raise ValueError("Ambiguous legacy Wix variant mappings require reconciliation.")
                return matches[0] if matches else None
            return session.scalar(stmt.where(ChannelMapping.external_id == external_id))

    def find_identifier(self, *, scheme: str, normalized_value: str) -> ProductIdentifier | None:
        with self._scope() as session:
            return session.scalar(
                select(ProductIdentifier).where(
                    ProductIdentifier.scheme == scheme,
                    ProductIdentifier.normalized_value == normalized_value,
                )
            )

    def create_channel_mapping(
        self,
        *,
        channel: str,
        entity_type: str,
        internal_entity_id: uuid.UUID,
        external_id: str,
        external_parent_id: str | None = None,
        sync_status: str = "synced",
    ) -> ChannelMapping:
        with self._scope() as session:
            mapping = ChannelMapping(
                id=uuid.uuid4(),
                channel=channel,
                entity_type=entity_type,
                internal_entity_id=internal_entity_id,
                external_id=external_id,
                external_parent_id=external_parent_id,
                sync_status=sync_status,
            )
            session.add(mapping)
            session.flush()
            return mapping

    def add_asset(
        self,
        *,
        product_id: uuid.UUID,
        role: str,
        storage_kind: str,
        uri: str,
        variant_id: uuid.UUID | None = None,
        sort_order: int = 0,
        source_channel: str | None = None,
        source_external_id: str | None = None,
        source_version: str | None = None,
        source_url: str | None = None,
        public_share_allowed: bool = False,
        original_filename: str | None = None,
        size_bytes: int | None = None,
    ) -> ProductAsset:
        with self._scope() as session:
            asset = ProductAsset(
                id=uuid.uuid4(),
                product_id=product_id,
                variant_id=variant_id,
                role=role,
                sort_order=sort_order,
                storage_kind=storage_kind,
                uri=uri,
                original_filename=original_filename,
                size_bytes=size_bytes,
                source_channel=source_channel,
                source_external_id=source_external_id,
                source_version=source_version,
                source_url=source_url,
                public_share_allowed=public_share_allowed,
                health_status="unknown",
            )
            session.add(asset)
            session.flush()
            return asset

    def sync_wix_image_assets(
        self, product_id: uuid.UUID, *, images: list[dict[str, object]], mark_stale: bool = True
    ) -> tuple[int, int, int]:
        """Idempotently mirror Wix gallery metadata for one mapped product.

        Bytes are deliberately not downloaded: ``uri`` and ``source_url`` remain Wix
        URLs. Removed Wix images are marked stale, not deleted, to retain provenance.
        """
        with self._scope() as session:
            existing = {
                str(asset.source_external_id): asset
                for asset in session.scalars(
                    select(ProductAsset).where(
                        ProductAsset.product_id == product_id,
                        ProductAsset.source_channel == "wix",
                        ProductAsset.storage_kind == "WIX_MEDIA",
                    )
                ).all()
                if asset.source_external_id
            }
            seen: set[str] = set()
            created = updated = stale = 0
            for image in images:
                external_id = str(image["external_id"])
                seen.add(external_id)
                role = str(image["role"])
                url = str(image["url"])
                sort_order = int(str(image["sort_order"]))
                asset = existing.get(external_id)
                if asset is None:
                    session.add(
                        ProductAsset(
                            id=uuid.uuid4(), product_id=product_id, role=role,
                            sort_order=sort_order, storage_kind="WIX_MEDIA", uri=url,
                            source_channel="wix", source_external_id=external_id,
                            source_url=url, original_filename=image.get("original_filename"),
                            public_share_allowed=False, health_status="unknown",
                        )
                    )
                    created += 1
                    continue
                if not url:
                    url = asset.uri  # a missing URL is not proof of removal
                changed = any(
                    getattr(asset, field) != value
                    for field, value in {
                        "role": role, "sort_order": sort_order, "storage_kind": "WIX_MEDIA",
                        "uri": url, "source_url": url, "health_status": "unknown",
                    }.items()
                )
                if changed:
                    if asset.role != role or asset.uri != url or asset.source_url != url or asset.health_status == "stale":
                        asset.public_share_allowed = False
                    asset.role = role
                    asset.sort_order = sort_order
                    asset.storage_kind = "WIX_MEDIA"
                    asset.uri = url
                    asset.source_url = url
                    asset.health_status = "unknown"
                    asset.row_version += 1
                    updated += 1
            for external_id, asset in existing.items():
                if mark_stale and external_id not in seen and asset.health_status != "stale":
                    asset.health_status = "stale"
                    asset.public_share_allowed = False
                    asset.row_version += 1
                    stale += 1
            session.flush()
            return created, updated, stale

    # -- categories / tags ---------------------------------------------------------

    def get_or_create_category(self, *, code: str, name: str) -> Category:
        with self._scope() as session:
            existing = session.scalar(select(Category).where(Category.code == code))
            if existing is not None:
                return existing
            category = Category(id=uuid.uuid4(), code=code, name=name)
            session.add(category)
            session.flush()
            return category

    def list_product_categories(self, product_id: uuid.UUID) -> list[ProductCategory]:
        with self._scope() as session:
            stmt = select(ProductCategory).where(ProductCategory.product_id == product_id)
            return list(session.scalars(stmt).all())

    def add_product_category(
        self, *, product_id: uuid.UUID, category_id: uuid.UUID, is_primary: bool = False
    ) -> ProductCategory:
        with self._scope() as session:
            existing = session.get(ProductCategory, (product_id, category_id))
            if existing is not None:
                return existing
            link = ProductCategory(product_id=product_id, category_id=category_id, is_primary=is_primary)
            session.add(link)
            session.flush()
            return link

    def remove_product_category(self, *, product_id: uuid.UUID, category_id: uuid.UUID) -> None:
        with self._scope() as session:
            link = session.get(ProductCategory, (product_id, category_id))
            if link is not None:
                session.delete(link)
                session.flush()

    def get_or_create_tag(self, *, code: str, label: str) -> Tag:
        with self._scope() as session:
            existing = session.scalar(select(Tag).where(Tag.code == code))
            if existing is not None:
                return existing
            tag = Tag(id=uuid.uuid4(), code=code, label=label)
            session.add(tag)
            session.flush()
            return tag

    def find_tag_by_code(self, code: str) -> Tag | None:
        with self._scope() as session:
            return session.scalar(select(Tag).where(Tag.code == code))

    def get_tag(self, tag_id: uuid.UUID) -> Tag | None:
        with self._scope() as session:
            return session.get(Tag, tag_id)

    def list_product_tags(self, product_id: uuid.UUID) -> list[ProductTag]:
        with self._scope() as session:
            stmt = select(ProductTag).where(ProductTag.product_id == product_id)
            return list(session.scalars(stmt).all())

    def list_tag_labels_for_products(
        self, product_ids: list[uuid.UUID]
    ) -> list[tuple[uuid.UUID, str]]:
        """Batched ``(product_id, tag label)`` pairs for the parent-list read model —
        one joined query per page instead of a tag lookup per product per tag."""
        if not product_ids:
            return []
        with self._scope() as session:
            stmt = (
                select(ProductTag.product_id, Tag.label)
                .join(Tag, Tag.id == ProductTag.tag_id)
                .where(ProductTag.product_id.in_(product_ids))
            )
            return [(row[0], row[1]) for row in session.execute(stmt).all()]

    def add_product_tag(self, *, product_id: uuid.UUID, tag_id: uuid.UUID) -> ProductTag:
        with self._scope() as session:
            existing = session.get(ProductTag, (product_id, tag_id))
            if existing is not None:
                return existing
            link = ProductTag(product_id=product_id, tag_id=tag_id)
            session.add(link)
            session.flush()
            return link

    def remove_product_tag(self, *, product_id: uuid.UUID, tag_id: uuid.UUID) -> None:
        with self._scope() as session:
            link = session.get(ProductTag, (product_id, tag_id))
            if link is not None:
                session.delete(link)
                session.flush()

    # -- variants (grouping support) -------------------------------------------------

    def move_variant(self, variant_id: uuid.UUID, *, target_product_id: uuid.UUID) -> ProductVariant:
        """Re-parent a variant to a different product (used by curated grouping, PR06).

        Always clears ``is_default`` on the moved variant — its old default status was
        scoped to the product it's leaving and means nothing in the new one. Caller
        decides whether it should become the *new* product's default via the dedicated
        ``set_default_variant`` (the only path that safely enforces "at most one
        default variant per product" without a PostgreSQL-only partial unique index).
        Confirmed the hard way: an earlier version left ``is_default`` untouched here,
        which passed every SQLite-backed test (SQLite doesn't enforce that constraint)
        but violated ``ix_product_variant_one_default_per_product`` the first time
        curated grouping ran for real against Postgres.

        Identifiers/assets attached via ``variant_id`` follow automatically (their FK
        is the variant, not the product); only product-scoped rows need separate moves.
        """
        with self._scope() as session:
            variant = session.get(ProductVariant, variant_id)
            if variant is None:
                raise KeyError(f"Variant {variant_id} not found")
            variant.product_id = target_product_id
            variant.is_default = False
            session.flush()
            return variant

    # -- product-scoped reparenting (curated grouping, PR06) -------------------------

    def reparent_identifier(self, identifier_id: uuid.UUID, *, product_id: uuid.UUID) -> ProductIdentifier:
        """Move a *product-scoped* identifier to a different product.

        Only ever called for identifiers already carrying ``product_id`` (never
        ``variant_id``) — a variant-scoped identifier already follows its variant
        automatically once :meth:`move_variant` re-parents that variant.
        """
        with self._scope() as session:
            identifier = session.get(ProductIdentifier, identifier_id)
            if identifier is None:
                raise KeyError(f"Identifier {identifier_id} not found")
            identifier.product_id = product_id
            session.flush()
            return identifier

    def reparent_asset(self, asset_id: uuid.UUID, *, product_id: uuid.UUID) -> ProductAsset:
        with self._scope() as session:
            asset = session.get(ProductAsset, asset_id)
            if asset is None:
                raise KeyError(f"Asset {asset_id} not found")
            asset.product_id = product_id
            session.flush()
            return asset

    def remove_product_categories(self, product_id: uuid.UUID) -> None:
        with self._scope() as session:
            for link in session.scalars(
                select(ProductCategory).where(ProductCategory.product_id == product_id)
            ).all():
                session.delete(link)
            session.flush()

    def remove_product_tags(self, product_id: uuid.UUID) -> None:
        with self._scope() as session:
            for link in session.scalars(
                select(ProductTag).where(ProductTag.product_id == product_id)
            ).all():
                session.delete(link)
            session.flush()

    def list_channel_mappings(
        self, *, entity_type: str, internal_entity_id: uuid.UUID
    ) -> list[ChannelMapping]:
        with self._scope() as session:
            stmt = select(ChannelMapping).where(
                ChannelMapping.entity_type == entity_type,
                ChannelMapping.internal_entity_id == internal_entity_id,
            )
            return list(session.scalars(stmt).all())

    def sum_stock_on_hand_for_variants(self, variant_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
        """``{variant_id: total on_hand across locations}`` for the parent-list read
        model. Reads ``inventory_stock`` (PR13/14, shadow mode) directly rather than
        going through ``InventoryRepository`` — a read-only aggregate, not a write, so
        it doesn't need that service's idempotency/alert machinery. Variants with no
        row at all (the common case today — shadow mode has never recorded a real
        movement yet) are simply absent from the returned dict; callers render that as
        "—", not 0, since "no data" and "confirmed zero stock" are different things."""
        if not variant_ids:
            return {}
        with self._scope() as session:
            stmt = (
                select(InventoryStock.variant_id, func.sum(InventoryStock.on_hand))
                .where(InventoryStock.variant_id.in_(variant_ids))
                .group_by(InventoryStock.variant_id)
            )
            return {row[0]: int(row[1] or 0) for row in session.execute(stmt).all()}

    def list_channel_mappings_for_entities(
        self, entity_ids: list[uuid.UUID], *, entity_type: str
    ) -> list[ChannelMapping]:
        """Batched sibling of :meth:`list_channel_mappings` for the parent-list read
        model — one query per page, not one per product."""
        if not entity_ids:
            return []
        with self._scope() as session:
            stmt = select(ChannelMapping).where(
                ChannelMapping.entity_type == entity_type,
                ChannelMapping.internal_entity_id.in_(entity_ids),
            )
            return list(session.scalars(stmt).all())

    def list_channel_mappings_by_channel(
        self, *, channel: str, entity_type: str = "product"
    ) -> list[ChannelMapping]:
        """Return stable mappings for a channel-owned source scan.

        The Wix snapshot worker starts from mappings rather than creating canonical
        products from every remote object. This keeps source ingestion read-only.
        """
        with self._scope() as session:
            stmt = (
                select(ChannelMapping)
                .where(ChannelMapping.channel == channel, ChannelMapping.entity_type == entity_type)
                .order_by(ChannelMapping.external_id)
            )
            return list(session.scalars(stmt).all())

    def record_wix_catalog_missing(self, mapping_id: uuid.UUID, *, external_id: str,
                                   external_parent_id: str | None, parent_absent: bool = False) -> int:
        """Preserve mappings and business data; mark only verified source absence.

        A confirmed missing parent also proves absence of its exact mapped variants
        in the same local product. Commit these together so a worker crash cannot
        leave a deleted parent's variants eligible for export.
        """
        with self._scope() as session:
            mapping = session.scalar(select(ChannelMapping).where(ChannelMapping.id == mapping_id).with_for_update())
            if (mapping is None or mapping.channel != "wix" or mapping.external_id != external_id
                    or mapping.external_parent_id != external_parent_id):
                return 0
            targets = [mapping]
            if parent_absent:
                parent_id = canonical_wix_id(mapping.external_parent_id if mapping.entity_type == "variant" else mapping.external_id)
                variant = session.get(ProductVariant, mapping.internal_entity_id) if mapping.entity_type == "variant" else None
                product_id = variant.product_id if variant is not None else mapping.internal_entity_id if mapping.entity_type == "product" else None
                if parent_id and product_id is not None:
                    variant_ids = select(ProductVariant.id).where(ProductVariant.product_id == product_id)
                    siblings = session.scalars(select(ChannelMapping).where(ChannelMapping.channel == "wix",
                        ((ChannelMapping.entity_type == "product") & (ChannelMapping.internal_entity_id == product_id)) |
                        ((ChannelMapping.entity_type == "variant") & ChannelMapping.internal_entity_id.in_(variant_ids))).with_for_update())
                    targets = [row for row in siblings if canonical_wix_id(row.external_parent_id if row.entity_type == "variant" else row.external_id) == parent_id]
            count = 0
            for target in targets:
                if target.sync_status == WIX_CATALOG_MISSING:
                    continue
                target.sync_status = WIX_CATALOG_MISSING
                target.last_error = "Confirmed absent from complete Wix catalog and detail read"
                ProductHubRepository(session).record_audit(actor_type="system", actor_id="wix-snapshot",
                    entity_type=target.entity_type, entity_id=target.internal_entity_id,
                    action="wix_catalog_absence_confirmed", changed_fields=["sync_status"],
                    after_data={"mapping_id": str(target.id), "sync_status": WIX_CATALOG_MISSING})
                count += 1
            session.flush()
            return count

    def record_channel_pull(
        self,
        mapping_id: uuid.UUID,
        *,
        external_revision: str | None,
        payload_hash: str,
        external_updated_at: datetime.datetime | None = None,
    ) -> ChannelMapping:
        """Record a successful read without implying that anything was pushed."""
        with self._scope() as session:
            mapping = session.scalar(select(ChannelMapping).where(ChannelMapping.id == mapping_id).with_for_update())
            if mapping is None:
                raise KeyError(f"Channel mapping {mapping_id} not found")
            now = datetime.datetime.now(datetime.timezone.utc)
            mapping.external_revision = external_revision or None
            mapping.source_payload_hash = payload_hash
            mapping.last_pulled_at = now
            mapping.last_external_updated_at = external_updated_at
            mapping.last_success_at = now
            was_missing = mapping.channel == "wix" and mapping.sync_status == WIX_CATALOG_MISSING
            mapping.sync_status = "synced"
            mapping.last_error = None
            if was_missing:
                ProductHubRepository(session).record_audit(actor_type="system", actor_id="wix-snapshot",
                    entity_type=mapping.entity_type, entity_id=mapping.internal_entity_id,
                    action="wix_catalog_presence_restored", changed_fields=["sync_status"],
                    after_data={"mapping_id": str(mapping.id), "sync_status": "synced"})
            session.flush()
            return mapping

    def record_channel_push(
        self,
        mapping_id: uuid.UUID,
        *,
        external_revision: str | None,
        payload_hash: str,
    ) -> ChannelMapping:
        """Record a successful canonical-to-channel projection.

        The mapping metadata is operational bookkeeping only; the external
        channel remains the source of truth for its own revision.  Keeping the
        write marker here lets retries compare the latest provider revision and
        detect direct external edits before overwriting them.
        """
        with self._scope() as session:
            mapping = session.scalar(select(ChannelMapping).where(ChannelMapping.id == mapping_id).with_for_update())
            if mapping is None:
                raise KeyError(f"Channel mapping {mapping_id} not found")
            now = datetime.datetime.now(datetime.timezone.utc)
            mapping.external_revision = external_revision or None
            mapping.source_payload_hash = payload_hash
            mapping.last_pushed_at = now
            mapping.last_success_at = now
            # Inventory readback does not prove the product still exists in the
            # catalog; a concurrent historical classification remains authoritative.
            if mapping.channel != "wix" or mapping.sync_status != WIX_CATALOG_MISSING:
                mapping.sync_status = "synced"
                mapping.last_error = None
            session.flush()
            return mapping

    def assign_sevdesk_part_to_variant(
        self, *, product_id: uuid.UUID, variant_id: uuid.UUID, part_id: str
    ) -> ChannelMapping:
        """Assign one sevDesk Part to one exact Hub variant.

        A sevDesk Part must not be represented by both the old product-level row and
        a variant row. When the old row belongs to this product, this explicit action
        migrates it in place. A Part owned elsewhere is rejected instead of silently
        stealing a stock relation.
        """
        clean_part_id = str(part_id or "").strip()
        if not clean_part_id:
            raise ValueError("sevDesk Part-ID is required")
        with self._scope() as session:
            variant = session.get(ProductVariant, variant_id)
            if variant is None or variant.product_id != product_id:
                raise KeyError(f"Variant {variant_id} does not belong to product {product_id}")
            part_mappings = list(
                session.scalars(
                    select(ChannelMapping).where(
                        ChannelMapping.channel == "sevdesk",
                        ChannelMapping.external_id == clean_part_id,
                    )
                ).all()
            )
            if len(part_mappings) > 1:
                raise ValueError("Diese sevDesk Part-ID ist mehrfach im Hub zugeordnet")
            part_mapping = part_mappings[0] if part_mappings else None
            target_mapping = session.scalar(
                select(ChannelMapping).where(
                    ChannelMapping.channel == "sevdesk",
                    ChannelMapping.entity_type == "variant",
                    ChannelMapping.internal_entity_id == variant_id,
                )
            )
            if part_mapping is not None and not (
                part_mapping.entity_type == "variant" and part_mapping.internal_entity_id == variant_id
            ):
                if not (
                    part_mapping.entity_type == "product"
                    and part_mapping.internal_entity_id == product_id
                ):
                    raise ValueError("Diese sevDesk Part-ID ist bereits einer anderen Hub-Entitaet zugeordnet")
                if target_mapping is not None and target_mapping.id != part_mapping.id:
                    session.delete(target_mapping)
                part_mapping.entity_type = "variant"
                part_mapping.internal_entity_id = variant_id
                mapping = part_mapping
            elif target_mapping is not None:
                target_mapping.external_id = clean_part_id
                mapping = target_mapping
            else:
                mapping = ChannelMapping(
                    id=uuid.uuid4(),
                    channel="sevdesk",
                    entity_type="variant",
                    internal_entity_id=variant_id,
                    external_id=clean_part_id,
                )
                session.add(mapping)
            mapping.sync_status = "never"
            mapping.external_revision = None
            mapping.last_pulled_at = None
            mapping.last_pushed_at = None
            mapping.last_external_updated_at = None
            mapping.last_success_at = None
            mapping.source_payload_hash = None
            mapping.last_error = None
            session.flush()
            return mapping

    def remove_sevdesk_part_from_variant(
        self, *, product_id: uuid.UUID, variant_id: uuid.UUID
    ) -> bool:
        """Remove a variant-only sevDesk Part mapping; legacy product mapping stays intact."""
        with self._scope() as session:
            variant = session.get(ProductVariant, variant_id)
            if variant is None or variant.product_id != product_id:
                raise KeyError(f"Variant {variant_id} does not belong to product {product_id}")
            mapping = session.scalar(
                select(ChannelMapping).where(
                    ChannelMapping.channel == "sevdesk",
                    ChannelMapping.entity_type == "variant",
                    ChannelMapping.internal_entity_id == variant_id,
                )
            )
            if mapping is None:
                return False
            session.delete(mapping)
            session.flush()
            return True

    def reparent_channel_mapping(
        self, mapping_id: uuid.UUID, *, internal_entity_id: uuid.UUID
    ) -> ChannelMapping:
        with self._scope() as session:
            mapping = session.get(ChannelMapping, mapping_id)
            if mapping is None:
                raise KeyError(f"Channel mapping {mapping_id} not found")
            mapping.internal_entity_id = internal_entity_id
            session.flush()
            return mapping

    def archive_product(self, product_id: uuid.UUID) -> Product:
        """Soft-delete: set ``active=False``/``archived_at`` (never hard-delete)."""
        with self._scope() as session:
            product = session.get(Product, product_id)
            if product is None:
                raise KeyError(f"Product {product_id} not found")
            product.active = False
            product.archived_at = datetime.datetime.now(datetime.timezone.utc)
            product.row_version += 1
            session.flush()
            return product

    # -- audit log --------------------------------------------------------------

    def record_audit(
        self,
        *,
        actor_type: str,
        entity_type: str,
        entity_id: uuid.UUID,
        action: str,
        source: str = "product_hub",
        actor_id: str = "",
        changed_fields: list[str] | None = None,
        before_data: dict[str, object] | None = None,
        after_data: dict[str, object] | None = None,
        correlation_id: uuid.UUID | None = None,
    ) -> AuditLog:
        with self._scope() as session:
            entry = AuditLog(
                id=uuid.uuid4(),
                actor_type=actor_type,
                actor_id=actor_id or None,
                source=source,
                entity_type=entity_type,
                entity_id=entity_id,
                action=action,
                changed_fields=list(changed_fields or []),
                before_data=before_data,
                after_data=after_data,
                correlation_id=correlation_id,
            )
            session.add(entry)
            session.flush()
            return entry

    def list_audit_log(self, entity_type: str, entity_id: uuid.UUID) -> list[AuditLog]:
        with self._scope() as session:
            stmt = (
                select(AuditLog)
                .where(AuditLog.entity_type == entity_type, AuditLog.entity_id == entity_id)
                .order_by(AuditLog.created_at)
            )
            return list(session.scalars(stmt).all())

    # -- internal -------------------------------------------------------------

    def _generate_unique_slug(self, session: Session, base_text: str) -> str:
        base_slug = slugify(base_text)
        candidate = base_slug
        suffix = 2
        while session.scalar(select(Product.id).where(Product.slug == candidate)) is not None:
            candidate = f"{base_slug}-{suffix}"
            suffix += 1
        return candidate
