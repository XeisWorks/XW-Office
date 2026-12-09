"""Wix-led sevDesk article projection preview with isolated providers."""
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from xw_office.models.base import Base
from xw_office.repositories.product_hub import ProductHubRepository
from xw_office.services.product_hub.sevdesk_master_projection import SevdeskMasterProjection
from xw_office.services.wix.product_details_client import CatalogVersion


class Wix:
    def detect_catalog_version(self):
        return CatalogVersion.V3

    def get_product_raw(self, product_id):
        return {"id": product_id, "revision": "1", "name": "Wix title"}

    def query_variants(self, parent_id, *, strict):
        assert strict
        return [{"variantId": "var-1", "sku": "XW-TEST", "choices": {"Edition": "Print"}}]


class Parts:
    def __init__(self):
        self.rows = [{"id": "10", "partNumber": "XW-TEST", "name": "Old", "stock": 42},
                     {"id": "11", "partNumber": "OTHER", "name": "Historical"}]

    def find_unique_part_by_sku(self, sku):
        return SimpleNamespace(id="10")

    def get_part_raw_strict(self, part_id):
        return self.rows[0]

    def fetch_parts_complete(self):
        return self.rows


@pytest.fixture
def setup():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    repo = ProductHubRepository(factory)
    product, variant = repo.create_product(sku="XW-TEST", name="Local stale title")
    repo.create_channel_mapping(channel="wix", entity_type="product", internal_entity_id=product.id, external_id="parent")
    repo.create_channel_mapping(channel="wix", entity_type="variant", internal_entity_id=variant.id,
                                external_id="var-1", external_parent_id="parent")
    repo.create_channel_mapping(channel="sevdesk", entity_type="variant", internal_entity_id=variant.id, external_id="10")
    parts = Parts()
    return variant, parts, SevdeskMasterProjection(factory, wix=Wix(), parts=parts)


def test_preview_uses_wix_not_stale_hub_and_never_stock(setup):
    variant, parts, service = setup
    preview = service.preview(variant.id)
    assert preview.changes == {"name": "Wix title - Print"}
    assert preview.actual == {"name": "Old"}
    assert parts.rows[0]["stock"] == 42
    parts.rows[0]["name"] = "Wix title - Print"
    updated = service.preview(variant.id)
    assert updated.changes == {}
    assert updated.source_token != preview.source_token


def test_mismatched_sku_blocks_mapping(setup):
    variant, parts, service = setup
    parts.rows[0]["partNumber"] = "OTHER"
    with pytest.raises(ValueError, match="changed during lookup"):
        service.preview(variant.id)


def test_unmapped_is_not_certified_unused(setup):
    _, _, service = setup
    assert service.review_unmapped_articles() == [
        {"part_id": "11", "sku": "OTHER", "name": "Historical", "status": None,
         "reason": "unmapped_usage_unknown"}
    ]
