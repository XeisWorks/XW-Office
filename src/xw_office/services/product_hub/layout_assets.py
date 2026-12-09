"""Product-bound LAYOUT rendering using existing private template and PDF services."""
from __future__ import annotations

import hashlib
import uuid
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from xw_office.core.database import session_scope
from xw_office.models.product_hub import Product, ProductAsset, ProductVariant
from xw_office.repositories.product_hub import ProductHubRepository
from xw_office.services.layout.service import LayoutToolsService
from xw_office.services.product_hub.cover_templates import CoverPreviewRequest, CoverTemplateService
from xw_office.services.product_hub.r2_storage import R2Storage


class ProductLayoutService:
    def __init__(self, factory: sessionmaker[Session], *, storage: Callable[[], R2Storage] = R2Storage.from_environment) -> None:
        self._factory = factory
        self._storage = storage

    def deck_sheet(self, *, product_id: uuid.UUID, title: str, subtitle: str = "", author: str = "", isbn: str = "") -> bytes:
        if ProductHubRepository(self._factory).get_product(product_id) is None:
            raise KeyError("Product not found")
        if not title.strip():
            raise ValueError("Title required")
        return LayoutToolsService().generate_cover_pdf(title.strip(), subtitle=subtitle.strip(), author=author.strip(), isbn=isbn.strip())

    @staticmethod
    def deck_preview(pdf: bytes) -> bytes:
        import fitz  # type: ignore[import-untyped]
        with fitz.open(stream=pdf, filetype="pdf") as document:
            return bytes(document[0].get_pixmap(matrix=fitz.Matrix(1.2, 1.2)).tobytes("png"))

    def save_cover(self, *, product_id: uuid.UUID, variant_id: uuid.UUID | None, request: CoverPreviewRequest,
                   expected_digest: str, covers: CoverTemplateService) -> ProductAsset:
        if not request.title.strip():
            raise ValueError("Title required")
        with session_scope(self._factory) as session:
            if session.get(Product, product_id) is None:
                raise KeyError("Product not found")
            if variant_id is not None:
                variant = session.get(ProductVariant, variant_id)
                if variant is None or variant.product_id != product_id:
                    raise ValueError("Variant does not belong to this product")
        rendered = covers.render_preview(request)
        digest = hashlib.sha256(rendered.content).hexdigest()
        if digest != expected_digest:
            raise ValueError("Cover changed since preview; render again")
        with session_scope(self._factory) as session:
            existing = session.scalar(select(ProductAsset).where(ProductAsset.product_id == product_id,
                ProductAsset.variant_id == variant_id, ProductAsset.source_channel == "cover-render", ProductAsset.checksum_sha256 == digest))
            if existing is not None:
                return existing
        # Content-addressed private output, same bytes on retry, never overwrite
        # another cover version or publish automatically.
        key = f"product-assets/{product_id}/covers/{digest}.jpg"
        uri = self._storage().put_private(key=key, content=rendered.content, content_type="image/jpeg")
        with session_scope(self._factory) as session:
            product = session.scalar(select(Product).where(Product.id == product_id).with_for_update())
            if product is None:
                raise KeyError("Product not found")
            existing = session.scalar(select(ProductAsset).where(ProductAsset.product_id == product_id,
                ProductAsset.variant_id == variant_id, ProductAsset.source_channel == "cover-render", ProductAsset.checksum_sha256 == digest))
            if existing is not None:
                return existing
            asset = ProductAsset(product_id=product_id, variant_id=variant_id, role="COVER", storage_kind="OBJECT_STORAGE",
                uri=uri, original_filename="cover.jpg", mime_type="image/jpeg", size_bytes=len(rendered.content),
                checksum_sha256=digest, source_channel="cover-render", source_external_id=digest,
                source_version=rendered.template.etag, public_share_allowed=False, health_status="ok")
            session.add(asset)
            session.flush()
            ProductHubRepository(session).record_audit(actor_type="user", actor_id="layout-cover", entity_type="product_asset",
                entity_id=asset.id, action="cover_rendered", changed_fields=["role", "checksum_sha256"],
                after_data={"sha256": digest, "template_etag": rendered.template.etag})
            return asset
