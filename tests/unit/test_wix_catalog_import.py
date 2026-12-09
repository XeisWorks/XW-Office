"""Isolated catalog import and source-of-truth tests."""
from __future__ import annotations

from decimal import Decimal
import datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from xw_office.models.base import Base
from xw_office.models.product_hub import PriceList
from xw_office.models.product_hub_conflicts import WixReconciliationDisposition
from xw_office.repositories.product_hub import ProductHubRepository
from xw_office.repositories.product_hub_sync import SyncRepository
from xw_office.services.product_hub.wix_catalog_import import import_wix_parent


@pytest.fixture
def factory():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with factory() as session:
        session.add(PriceList(code="RETAIL_EUR", name="Retail EUR"))
        session.commit()
    return factory


def raw_product():
    return {
        "id": "p1", "name": "Cabernet", "productType": "PHYSICAL", "visible": False,
        "revision": "4", "currency": "EUR", "plainDescription": "Original description",
        "description": {"nodes": [{"type": "PARAGRAPH"}]},
        "media": {"itemsInfo": {"items": [
            {"mediaType": "IMAGE", "image": {"id": "cover", "url": "https://example.invalid/cover.jpg"}},
            {"mediaType": "VIDEO", "video": {"id": "video", "resolutions": [
                {"format": "mp4", "url": "https://example.invalid/video.mp4"},
            ]}},
        ]}},
        "variantsInfo": {"variants": [
            {"id": "v1", "sku": "XW-001", "visible": True, "price": {"actualPrice": {"amount": "0"}},
             "choices": [{"optionChoiceNames": {"optionName": "Besetzung", "choiceName": "Gross"}}]},
            {"id": "v2", "sku": "XW-002", "visible": True, "price": {"actualPrice": {"amount": "19.90"}},
             "choices": [{"optionChoiceNames": {"optionName": "Besetzung", "choiceName": "Klein"}}]},
        ]},
    }


def test_import_full_hidden_catalog_parent_preserves_media_prices_and_variants(factory):
    raw = raw_product()
    product = import_wix_parent(factory, external_id="p1", raw=raw, variants=[])
    repo = ProductHubRepository(factory)
    assert product.active is False
    assert product.description == "Original description"
    variants = repo.list_variants(product.id)
    assert [v.sku for v in variants] == ["XW-001", "XW-002"]
    assert repo.list_prices(variants[0].id)[0].gross_amount == Decimal("0")
    assert repo.list_prices(variants[1].id)[0].gross_amount == Decimal("19.90")
    assert repo.list_prices(variants[1].id)[0].tax_rate is None
    assert not any(v.stock_enabled for v in variants)
    assert [a.role for a in repo.list_assets(product.id)] == ["COVER", "VIDEO"]
    payload = SyncRepository(factory).get_latest_external_payload(channel="wix", entity_type="product", external_id="p1")
    assert payload.payload["product"]["description"] == raw["description"]
    assert import_wix_parent(factory, external_id="p1", raw=raw, variants=[]).id == product.id
    assert len(repo.list_products()) == 1


def test_missing_sku_is_storage_identity_not_sellable(factory):
    raw = raw_product()
    del raw["variantsInfo"]["variants"][0]["sku"]
    product = import_wix_parent(factory, external_id="p1", raw=raw, variants=[])
    repo = ProductHubRepository(factory)
    assert product.attributes["wix_sku_missing"] is True
    assert product.sku.startswith("WIX-UNASSIGNED-")
    variant = repo.get_default_variant(product.id)
    assert variant is not None and not variant.active
    assert variant.attributes["wix_sku"] == ""


def test_collision_rolls_back_entire_import_and_leaves_existing_product_untouched(factory):
    repo = ProductHubRepository(factory)
    legacy, _ = repo.create_product(sku="XW-002", name="Legacy")
    with pytest.raises(ValueError, match="reconciliation"):
        import_wix_parent(factory, external_id="p1", raw=raw_product(), variants=[])
    assert [p.id for p in repo.list_products()] == [legacy.id]
    assert repo.list_channel_mappings_by_channel(channel="wix", entity_type="product") == []


def test_pending_variant_disposition_prevents_whole_parent_import(factory):
    with factory.begin() as session:
        session.add(WixReconciliationDisposition(external_id="p1", variant_external_id="v2", disposition="deferred",
            deferred_until=datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=1)))
    with pytest.raises(ValueError, match="reopen"):
        import_wix_parent(factory, external_id="p1", raw=raw_product(), variants=[])
    assert ProductHubRepository(factory).list_products() == []


def test_explicit_single_variant_keeps_wix_variant_identity(factory):
    raw = raw_product()
    raw["variantsInfo"]["variants"] = raw["variantsInfo"]["variants"][:1]
    product = import_wix_parent(factory, external_id="p1", raw=raw, variants=[])
    repo = ProductHubRepository(factory)
    assert repo.get_default_variant(product.id).attributes["wix_variant_id"] == "v1"
    assert repo.get_channel_mapping(channel="wix", entity_type="variant", external_id="v1", external_parent_id="p1").internal_entity_id == repo.get_default_variant(product.id).id


def test_same_variant_ids_under_distinct_parents(factory):
    a = import_wix_parent(factory, external_id="p1", raw=raw_product(), variants=[])
    raw = raw_product()
    raw["id"] = "p2"
    for row in raw["variantsInfo"]["variants"]:
        row["sku"] += "-B"
    b = import_wix_parent(factory, external_id="p2", raw=raw, variants=[])
    repo = ProductHubRepository(factory)
    for parent, product in [("p1", a), ("p2", b)]:
        mapping = repo.get_channel_mapping(channel="wix", entity_type="variant", external_id="v1", external_parent_id=parent)
        assert mapping.internal_entity_id == repo.get_default_variant(product.id).id
    with pytest.raises(ValueError, match="parent ID"):
        repo.get_channel_mapping(channel="wix", entity_type="variant", external_id="v1")


def test_extend_existing_parent_preserves_existing_rows_and_snapshot(factory):
    initial = raw_product()
    initial["variantsInfo"]["variants"] = initial["variantsInfo"]["variants"][:1]
    product = import_wix_parent(factory, external_id="p1", raw=initial, variants=[])
    repo = ProductHubRepository(factory)
    original = repo.get_default_variant(product.id)
    full = raw_product()
    full["name"] = "Externally edited"
    full["variantsInfo"]["variants"][0]["price"]["actualPrice"]["amount"] = "90"
    assert import_wix_parent(factory, external_id="p1", raw=full, variants=[]).id == product.id
    variants = repo.list_variants(product.id)
    assert len(variants) == 2
    assert repo.get_default_variant(product.id).id == original.id
    assert repo.list_prices(original.id)[0].gross_amount == Decimal("0")
    assert repo.get_product(product.id).name == "Cabernet"
    assert not variants[1].stock_enabled
    assert repo.list_prices(variants[1].id)[0].gross_amount == Decimal("19.90")
    payload = SyncRepository(factory).get_latest_external_payload(channel="wix", entity_type="product", external_id="p1")
    assert payload.payload["product"]["name"] == "Cabernet"
    import_wix_parent(factory, external_id="p1", raw=full, variants=[])
    assert len(repo.list_variants(product.id)) == 2


def test_extend_collision_is_atomic(factory):
    initial = raw_product()
    initial["variantsInfo"]["variants"] = initial["variantsInfo"]["variants"][:1]
    product = import_wix_parent(factory, external_id="p1", raw=initial, variants=[])
    repo = ProductHubRepository(factory)
    repo.create_product(sku="XW-002", name="Unrelated")
    with pytest.raises(ValueError, match="reconciliation"):
        import_wix_parent(factory, external_id="p1", raw=raw_product(), variants=[])
    assert len(repo.list_variants(product.id)) == 1


def test_extend_legacy_default_exact_sku(factory):
    repo = ProductHubRepository(factory)
    product, variant = repo.create_product(sku="XW-001", name="Legacy")
    repo.create_channel_mapping(channel="wix", entity_type="product", internal_entity_id=product.id,
        external_id="p1", sync_status="synced")
    import_wix_parent(factory, external_id="p1", raw=raw_product(), variants=[])
    assert repo.get_channel_mapping(channel="wix", entity_type="variant", external_id="v1",
        external_parent_id="p1").internal_entity_id == variant.id
    assert len(repo.list_variants(product.id)) == 2
