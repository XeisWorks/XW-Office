"""Attach private OneDrive references to Hub assets without downloading PDFs."""
from __future__ import annotations

import uuid
from pathlib import PurePath
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from xw_office.core.database import session_scope
from xw_office.models.product_hub import Product, ProductAsset, ProductVariant
from xw_office.repositories.product_hub import ProductHubRepository
from xw_office.services.product_hub.onedrive import OneDriveAssetClient, OneDriveItem


class OneDriveAssetService:
    def __init__(self, session_factory: sessionmaker[Session], client: OneDriveAssetClient) -> None:
        self._session_factory, self._client = session_factory, client

    def attach(self, *, product_id: uuid.UUID, role: str, drive_id: str, item_id: str,
               variant_id: uuid.UUID | None = None, expected_etag: str | None = None) -> ProductAsset:
        self._client.assert_within_root(drive_id, item_id)
        item = self._client.get_item(drive_id, item_id)
        if expected_etag is not None and item.etag != expected_etag:
            raise ValueError("Selected OneDrive version changed")
        if item.is_folder:
            raise ValueError("A OneDrive folder cannot be attached as a product asset")
        if role in {"PRINT_PDF", "SALES_PDF"} and (PurePath(item.name).suffix.casefold() != ".pdf" or not item.etag):
            raise ValueError("PDF source requires a versioned PDF")
        if role == "SALES_PDF" and (variant_id is None or not expected_etag):
            raise ValueError("Sales PDF requires an explicit variant and reviewed version")
        with session_scope(self._session_factory) as session:
            repo = ProductHubRepository(session)
            if session.scalar(select(Product).where(Product.id == product_id).with_for_update()) is None:
                raise KeyError(f"Product {product_id} not found")
            if variant_id is not None:
                variant = session.get(ProductVariant, variant_id)
                if variant is None or variant.product_id != product_id:
                    raise ValueError("Variant does not belong to this product")
            existing = session.scalar(select(ProductAsset).where(ProductAsset.product_id == product_id,
                ProductAsset.variant_id == variant_id, ProductAsset.role == role, ProductAsset.source_channel == "onedrive",
                ProductAsset.source_external_id == f"{item.drive_id}:{item.item_id}", ProductAsset.source_version == item.etag))
            if existing is not None:
                return existing
            return repo.add_asset(product_id=product_id, variant_id=variant_id, role=role,
                storage_kind="ONEDRIVE", uri=f"onedrive://{item.drive_id}/{item.item_id}",
                source_channel="onedrive", source_external_id=f"{item.drive_id}:{item.item_id}",
                source_version=item.etag,
                original_filename=item.name, size_bytes=item.size, public_share_allowed=False)

    def verify_draft_source(self, drive_id: str, item_id: str, expected_etag: str) -> OneDriveItem:
        """Recheck the exact reviewed private PDF without downloading bytes."""
        self._client.assert_within_root(drive_id, item_id)
        item = self._client.get_item(drive_id, item_id)
        if item.is_folder or PurePath(item.name).suffix.casefold() != ".pdf" or not expected_etag or item.etag != expected_etag:
            raise ValueError("OneDrive source changed or is not a versioned PDF; select again")
        return item

    def list_children(self, item_id: str | None = None) -> list[OneDriveItem]:
        return self._client.list_children(item_id)
