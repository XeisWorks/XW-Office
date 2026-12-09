"""Transactional storage for the resumable Product Hub wizard."""
from __future__ import annotations

import datetime
import builtins
import uuid
from collections.abc import Generator
from contextlib import contextmanager
from decimal import Decimal

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, sessionmaker

from xw_office.core.database import session_scope
from xw_office.models.product_hub import (
    Product,
    ProductAsset,
    ProductDraft,
    ProductDraftOption,
    ProductDraftVariant,
    ProductPrice,
    ProductSkuAlias,
    ProductVariant,
)
from xw_office.repositories.product_hub import OptimisticLockError, normalize_sku


class ProductDraftRepository:
    def __init__(self, session_or_factory: Session | sessionmaker[Session]) -> None:
        self._session_or_factory = session_or_factory

    @contextmanager
    def _scope(self) -> Generator[Session, None, None]:
        if isinstance(self._session_or_factory, Session):
            yield self._session_or_factory
        else:
            with session_scope(self._session_or_factory) as session:
                yield session

    @staticmethod
    def _touch(draft: ProductDraft) -> None:
        draft.row_version += 1
        draft.updated_at = datetime.datetime.now(datetime.timezone.utc)

    @staticmethod
    def _require_version(draft: ProductDraft, expected: int) -> None:
        if draft.submission:
            raise OptimisticLockError("Submitted draft is immutable")
        if draft.row_version != expected:
            raise OptimisticLockError(
                f"Draft {draft.id} row_version is {draft.row_version}, expected {expected}"
            )

    def create(
        self, *, source_product_id: uuid.UUID | None = None, template_code: str = "",
        data: dict[str, object] | None = None,
    ) -> ProductDraft:
        with self._scope() as session:
            draft = ProductDraft(
                id=uuid.uuid4(), source_product_id=source_product_id,
                template_code=template_code.strip() or None, data=data or {},
                completed_steps=[], current_step=0, schema_version=1, row_version=1,
            )
            session.add(draft)
            session.flush()
            return draft

    def create_from_product(
        self, product_id: uuid.UUID, *, include_asset_ids: list[uuid.UUID] | None = None
    ) -> ProductDraft:
        """Create an isolated copy draft, never copying provider mappings or inventory."""
        with self._scope() as session:
            product = session.get(Product, product_id)
            if product is None:
                raise KeyError(f"Product {product_id} not found")
            variants = list(session.scalars(
                select(ProductVariant).where(ProductVariant.product_id == product_id)
            ).all())
            selected_ids = set(include_asset_ids or [])
            assets = list(session.scalars(
                select(ProductAsset).where(ProductAsset.product_id == product_id, ProductAsset.id.in_(selected_ids))
            ).all()) if selected_ids else []
            if selected_ids != {asset.id for asset in assets}:
                raise ValueError("Selected assets do not belong to the source product")
            draft = ProductDraft(
                id=uuid.uuid4(), source_product_id=product.id, current_step=0, schema_version=1,
                completed_steps=[], row_version=1,
                data={
                    "title_full": product.name,
                    "title_short": (product.attributes or {}).get("title_short", ""),
                    "description": product.description or "",
                    "short_description": product.short_description or "",
                    "brand_name": product.brand_name or "",
                    "product_type": product.product_type,
                    "asset_references": [
                        {"source_asset_id": str(asset.id), "role": asset.role, "explicitly_selected": True}
                        for asset in assets
                    ],
                    "cover_status": "regenerate_required",
                },
            )
            session.add(draft)
            option_values: dict[str, list[str]] = {}
            for variant in variants:
                for key, value in (variant.option_values or {}).items():
                    option_values.setdefault(str(key), []).append(str(value))
            for index, (name, values) in enumerate(option_values.items()):
                session.add(ProductDraftOption(id=uuid.uuid4(), draft_id=draft.id, name=name,
                    values=list(dict.fromkeys(values)), sort_order=index, row_version=1))
            for variant in variants:
                gross = session.scalar(select(ProductPrice.gross_amount).where(
                    ProductPrice.variant_id == variant.id, ProductPrice.valid_until.is_(None)
                ).order_by(ProductPrice.valid_from.desc()).limit(1))
                tax = session.scalar(select(ProductPrice.tax_rate).where(
                    ProductPrice.variant_id == variant.id, ProductPrice.valid_until.is_(None)
                ).order_by(ProductPrice.valid_from.desc()).limit(1))
                session.add(ProductDraftVariant(id=uuid.uuid4(), draft_id=draft.id,
                    sku=f"{variant.sku}-COPY", option_values=dict(variant.option_values or {}),
                    price_gross=gross, tax_rate=tax, currency="EUR", selected=True, row_version=1))
            session.flush()
            return draft

    def get(self, draft_id: uuid.UUID) -> ProductDraft | None:
        with self._scope() as session:
            return session.get(ProductDraft, draft_id)

    def list(self, *, limit: int = 50) -> list[ProductDraft]:
        with self._scope() as session:
            return list(session.scalars(
                select(ProductDraft).order_by(ProductDraft.updated_at.desc()).limit(limit)
            ).all())

    def update(self, draft_id: uuid.UUID, *, expected_row_version: int, **fields: object) -> ProductDraft:
        allowed = {"current_step", "completed_steps", "data", "template_code"}
        unknown = set(fields) - allowed
        if unknown:
            raise ValueError(f"Unknown draft field(s): {', '.join(sorted(unknown))}")
        with self._scope() as session:
            draft = session.scalar(select(ProductDraft).where(ProductDraft.id == draft_id).with_for_update())
            if draft is None:
                raise KeyError(f"Draft {draft_id} not found")
            self._require_version(draft, expected_row_version)
            for name, value in fields.items():
                setattr(draft, name, value)
            self._touch(draft)
            session.flush()
            return draft

    def list_options(self, draft_id: uuid.UUID) -> builtins.list[ProductDraftOption]:
        with self._scope() as session:
            return list(session.scalars(
                select(ProductDraftOption).where(ProductDraftOption.draft_id == draft_id)
                .order_by(ProductDraftOption.sort_order, ProductDraftOption.name)
            ).all())

    def add_option(self, draft_id: uuid.UUID, *, expected_draft_row_version: int, name: str,
                   values: builtins.list[object], sort_order: int = 0) -> ProductDraftOption:
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Option name is required")
        clean_values = [str(value).strip() for value in values if str(value).strip()]
        if not clean_values:
            raise ValueError("Option values are required")
        if len({value.casefold() for value in clean_values}) != len(clean_values):
            raise ValueError("Option values must be unique")
        with self._scope() as session:
            draft = session.scalar(select(ProductDraft).where(ProductDraft.id == draft_id).with_for_update())
            if draft is None:
                raise KeyError(f"Draft {draft_id} not found")
            self._require_version(draft, expected_draft_row_version)
            option = ProductDraftOption(
                id=uuid.uuid4(), draft_id=draft_id, name=clean_name, values=clean_values,
                sort_order=sort_order, row_version=1,
            )
            session.add(option)
            self._touch(draft)
            session.flush()
            return option

    def list_variants(self, draft_id: uuid.UUID) -> builtins.list[ProductDraftVariant]:
        with self._scope() as session:
            return list(session.scalars(
                select(ProductDraftVariant).where(ProductDraftVariant.draft_id == draft_id)
                .order_by(ProductDraftVariant.sku)
            ).all())

    def add_variant(self, draft_id: uuid.UUID, *, expected_draft_row_version: int, sku: str,
                    option_values: dict[str, object], price_gross: Decimal | None,
                    tax_rate: Decimal | None, currency: str = "EUR", selected: bool = True,
                    ) -> ProductDraftVariant:
        clean_sku = normalize_sku(sku)
        if not clean_sku:
            raise ValueError("SKU is required")
        with self._scope() as session:
            draft = session.scalar(select(ProductDraft).where(ProductDraft.id == draft_id).with_for_update())
            if draft is None:
                raise KeyError(f"Draft {draft_id} not found")
            self._require_version(draft, expected_draft_row_version)
            variant = ProductDraftVariant(
                id=uuid.uuid4(), draft_id=draft_id, sku=clean_sku,
                option_values={str(k).strip(): str(v).strip() for k, v in option_values.items() if str(k).strip()},
                price_gross=price_gross, tax_rate=tax_rate, currency=currency.upper(), selected=selected,
                row_version=1,
            )
            session.add(variant)
            self._touch(draft)
            session.flush()
            return variant

    def replace_sales(self, draft_id: uuid.UUID, *, expected_row_version: int,
                      product_type: str, brand_name: str, category: str, sevdesk_category_id: str,
                      sevdesk_category_name: str, weight_grams: Decimal | None, option_name: str,
                      variants: builtins.list[dict[str, object]]) -> ProductDraft:
        """Replace draft-only sales rows atomically before submission."""
        if product_type not in {"physical", "digital"} or not variants or len(variants) > 30:
            raise ValueError("Invalid product type or variant count")
        option = option_name.strip()
        if len(variants) > 1 and not option:
            raise ValueError("Multiple variants require one option name")
        if len(variants) == 1 and option:
            raise ValueError("Use the implicit variant for a single sellable item")
        rows = []
        skus: set[str] = set()
        choices: set[str] = set()
        for item in variants:
            sku = normalize_sku(str(item.get("sku") or ""))
            choice = str(item.get("choice") or "").strip()
            if not sku or len(sku) > 64 or sku in skus:
                raise ValueError("Variant SKUs must be unique and nonempty")
            if (option and (not choice or choice.casefold() in choices)) or (not option and choice):
                raise ValueError("Variant choices must be unique and match the option")
            skus.add(sku)
            choices.add(choice.casefold())
            rows.append((sku, choice, item.get("price_gross"), item.get("tax_rate"), item.get("selected", True) is True))
        with self._scope() as session:
            draft = session.scalar(select(ProductDraft).where(ProductDraft.id == draft_id).with_for_update())
            if draft is None:
                raise KeyError("Draft not found")
            self._require_version(draft, expected_row_version)
            # Only local draft rows are replaced; none are catalog entities.
            session.execute(delete(ProductDraftVariant).where(ProductDraftVariant.draft_id == draft_id))
            session.execute(delete(ProductDraftOption).where(ProductDraftOption.draft_id == draft_id))
            if option:
                session.add(ProductDraftOption(id=uuid.uuid4(), draft_id=draft.id, name=option,
                    values=[row[1] for row in rows], sort_order=0, row_version=1))
            for sku, choice, price, tax, selected in rows:
                session.add(ProductDraftVariant(id=uuid.uuid4(), draft_id=draft.id, sku=sku,
                    option_values={option: choice} if option else {},
                    price_gross=price, tax_rate=tax, currency="EUR", selected=selected, row_version=1))
            draft.data = {**draft.data, "product_type": product_type, "brand_name": brand_name,
                "category": category, "sevdesk_category_id": sevdesk_category_id,
                "sevdesk_category_name": sevdesk_category_name,
                "weight_grams": str(weight_grams) if weight_grams is not None else ""}
            self._touch(draft)
            session.flush()
            return draft

    def sku_available(self, sku: str) -> bool:
        clean_sku = normalize_sku(sku)
        if not clean_sku:
            return False
        with self._scope() as session:
            variant_exists = session.scalar(
                select(ProductVariant.id).where(func.upper(ProductVariant.sku) == clean_sku).limit(1)
            )
            alias_exists = session.scalar(
                select(ProductSkuAlias.id).where(func.upper(ProductSkuAlias.alias_sku) == clean_sku).limit(1)
            )
            return variant_exists is None and alias_exists is None
