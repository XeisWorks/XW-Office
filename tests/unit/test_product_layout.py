"""Product-bound layout operations use the actual renderer and private storage adapters."""
from __future__ import annotations

import hashlib
import io
from types import SimpleNamespace

import fitz
import pytest
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from xw_office.models.base import Base
from xw_office.repositories.product_hub import ProductHubRepository
from xw_office.services.product_hub.cover_templates import CoverPreviewRequest
from xw_office.services.product_hub.layout_assets import ProductLayoutService


@pytest.fixture
def setup():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    repo = ProductHubRepository(factory)
    product, variant = repo.create_product(sku="XW-LAYOUT", name="Long score title")
    calls = []
    class Storage:
        def put_private(self, **kwargs):
            calls.append(kwargs)
            return "r2://private/" + kwargs["key"]
    return SimpleNamespace(product=product, variant=variant, repo=repo, service=ProductLayoutService(factory, storage=Storage), calls=calls)


def test_deck_sheet_long_title_wraps_and_raster_preview_is_valid(setup):
    title = "A very long score title for an orchestral arrangement with several instruments and a long subtitle"
    pdf = setup.service.deck_sheet(product_id=setup.product.id, title=title, subtitle="Edition: Brass Quartet", author="Composer", isbn="0123456789")
    with fitz.open(stream=pdf, filetype="pdf") as doc:
        assert len(doc) == 1
        text = " ".join(doc[0].get_text().split())
        assert title in text
        assert "0123456789" in text
    with Image.open(io.BytesIO(setup.service.deck_preview(pdf))) as image:
        assert image.format == "PNG"
        assert image.height > image.width


def test_reviewed_cover_is_saved_privately_and_idempotently(setup):
    stream = io.BytesIO()
    Image.new("RGB", (100, 150), "white").save(stream, format="JPEG")
    content = stream.getvalue()
    class Covers:
        def render_preview(self, request):
            return SimpleNamespace(content=content, template=SimpleNamespace(etag="version1"))
    request = CoverPreviewRequest(template_id="template", title="Score")
    with pytest.raises(ValueError, match="changed"):
        setup.service.save_cover(product_id=setup.product.id, variant_id=setup.variant.id, request=request, expected_digest="0"*64, covers=Covers())
    assert setup.calls == []
    options = dict(product_id=setup.product.id, variant_id=setup.variant.id, request=request, expected_digest=hashlib.sha256(content).hexdigest(), covers=Covers())
    asset = setup.service.save_cover(**options)
    duplicate = setup.service.save_cover(**options)
    assert asset.id == duplicate.id
    assert len(setup.calls) == 1
    assert asset.source_channel == "cover-render" and not asset.public_share_allowed
    assert asset.storage_kind == "OBJECT_STORAGE" and asset.checksum_sha256 == options["expected_digest"]


def test_product_layout_deck_api_returns_only_generated_document(setup):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from xw_office.web.routers.product_layout import build_product_layout_router

    app=FastAPI()
    app.include_router(build_product_layout_router(lambda: setup.service, lambda: None, lambda: None, lambda: None))
    client=TestClient(app)
    path=f"/api/v1/product-layout/{setup.product.id}/deck-sheet"
    preview=client.post(path+"?preview=true",json={"title":"Score"})
    assert preview.status_code==200 and preview.content.startswith(b"\x89PNG")
    pdf=client.post(path,json={"title":"Score"})
    assert pdf.status_code==200 and pdf.content.startswith(b"%PDF")
    assert pdf.headers["cache-control"]=="private, no-store"
