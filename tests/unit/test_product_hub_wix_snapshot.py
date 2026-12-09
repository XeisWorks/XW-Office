"""Read-only Wix source snapshot tests, including product-image provenance."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from xw_office.models.base import Base
from xw_office.repositories.product_hub import ProductHubRepository
from xw_office.repositories.product_hub_sync import SyncRepository
from xw_office.services.product_hub.conflicts import ConflictWizardService
from xw_office.services.product_hub.wix_snapshot import (
    WixSnapshotService,
    _catalog_sku_entries,
)


class _FakeWix:
    def __init__(self, raw: dict[str, Any]) -> None:
        self.raw = raw
        self.raw_calls = 0

    def has_credentials(self) -> bool:
        return True

    def get_product_raw(self, product_id: str) -> dict[str, Any] | None:
        self.raw_calls += 1
        return self.raw if product_id == "wix-1" else None

    def query_variants(self, product_id: str, *, strict: bool = False) -> list[dict[str, Any]]:
        return [{"id": "variant-1", "sku": "XW-SNAPSHOT"}]

    def query_inventory(self, product_id: str, *, strict: bool = False) -> list[dict[str, Any]]:
        return [{"variantId": "variant-1", "quantity": 4}]


@pytest.fixture
def factory() -> sessionmaker[Session]:
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)


def test_snapshot_archives_mapped_wix_product_and_preserves_all_product_images(
    factory: sessionmaker[Session],
) -> None:
    products = ProductHubRepository(factory)
    product, _ = products.create_product(sku="XW-SNAPSHOT", name="Hub title")
    products.create_channel_mapping(
        channel="wix", entity_type="product", internal_entity_id=product.id, external_id="wix-1"
    )
    wix = _FakeWix(
        {
            "id": "wix-1",
            "revision": "rev-1",
            "name": "Wix title",
            "description": "",
            "visible": True,
            "media": {
                "items": [
                    {"id": "cover", "image": {"url": "https://cdn.example/cover.jpg"}},
                    {"id": "inside", "image": {"url": "https://cdn.example/inside.jpg"}},
                    {"id": "movie", "mediaType": "video", "url": "https://cdn.example/movie.mp4"},
                ]
            },
        }
    )
    service = WixSnapshotService(factory, wix_client=wix)

    first = service.run()
    second = service.run()

    assert first.products_fetched == 1
    assert first.payloads_archived == 1
    assert first.images_created == 3
    assert first.conflicts_created == 1
    assert second.payloads_unchanged == 1
    assert second.images_created == 0
    assert second.images_updated == 0
    assert len(SyncRepository(factory).list_open_sync_conflicts(channel="wix")) == 1
    assets = products.list_assets(product.id)
    assert [(row.role, row.source_external_id, row.uri) for row in assets] == [
        ("COVER", "cover", "https://cdn.example/cover.jpg"),
        ("GALLERY_IMAGE", "inside", "https://cdn.example/inside.jpg"),
        ("VIDEO", "movie", "https://cdn.example/movie.mp4"),
    ]
    assert all(row.storage_kind == "WIX_MEDIA" for row in assets)

    cases = ConflictWizardService(factory).scan_low_level_conflicts()
    assert cases["cases_created"] == 1


def test_incremental_snapshot_uses_catalog_revision_to_skip_unchanged_details(
    factory: sessionmaker[Session],
) -> None:
    class _Catalog:
        def __init__(self) -> None:
            self.rows: list[dict[str, str]] = [{"id": "wix-1", "revision": "rev-1"}]
            self.calls = 0

        def list_products(self, *, include_hidden: bool = True, strict: bool = False) -> list[object]:
            self.calls += 1
            assert include_hidden is True
            return self.rows

    products = ProductHubRepository(factory)
    product, _ = products.create_product(sku="XW-CACHED", name="Hub title")
    products.create_channel_mapping(
        channel="wix", entity_type="product", internal_entity_id=product.id, external_id="wix-1"
    )
    wix = _FakeWix({"id": "wix-1", "revision": "rev-1", "name": "Hub title", "visible": True})
    catalog = _Catalog()
    service = WixSnapshotService(factory, wix_client=wix, wix_catalog_client=catalog)

    first = service.run(force=True)
    second = service.run()

    assert first.full_refresh is True
    assert first.products_fetched == 1
    assert second.catalog_products_indexed == 1
    assert second.products_fetched == 0
    assert second.products_cached == 1
    assert wix.raw_calls == 1

    catalog.rows = [{"id": "wix-1", "revision": "rev-2"}]
    wix.raw["revision"] = "rev-2"
    third = service.run()

    assert third.products_fetched == 1
    assert third.products_cached == 0
    assert wix.raw_calls == 2


def test_catalog_sku_index_ignores_malformed_optional_sku_collections() -> None:
    entries = _catalog_sku_entries({"id": "wix-1", "sku": "MAIN", "skus": {"bad": "shape"}})

    assert [entry["sku"] for entry in entries] == ["MAIN"]


def test_snapshot_marks_removed_wix_image_stale_and_closes_converged_field_conflict(
    factory: sessionmaker[Session],
) -> None:
    products = ProductHubRepository(factory)
    product, _ = products.create_product(sku="XW-STALE", name="Same")
    products.create_channel_mapping(
        channel="wix", entity_type="product", internal_entity_id=product.id, external_id="wix-1"
    )
    wix = _FakeWix(
        {
            "id": "wix-1",
            "name": "Different",
            "visible": True,
            "media": {
                "items": [
                    {"id": "cover", "image": {"url": "https://cdn.example/cover.jpg"}},
                    {"id": "old", "image": {"url": "https://cdn.example/old.jpg"}},
                ]
            },
        }
    )
    service = WixSnapshotService(factory, wix_client=wix)
    service.run()
    wix.raw["name"] = "Same"
    wix.raw["media"]["items"] = [wix.raw["media"]["items"][0]]

    report = service.run()

    assert report.images_marked_stale == 1
    assert report.conflicts_resolved == 1
    assert SyncRepository(factory).list_open_sync_conflicts(channel="wix") == []
    assert [row.health_status for row in products.list_assets(product.id)] == ["unknown", "stale"]


def test_snapshot_reports_missing_wix_credentials_once(factory: sessionmaker[Session]) -> None:
    class _NoCredentialsWix(_FakeWix):
        def has_credentials(self) -> bool:
            return False

    report = WixSnapshotService(factory, wix_client=_NoCredentialsWix({})).run()

    assert report.mappings_seen == 0
    assert report.errors == ["Wix credentials are not configured for the Product Hub service"]


def test_catalog_v1_snapshot_avoids_v3_variant_and_inventory_probes(
    factory: sessionmaker[Session],
) -> None:
    class _V1Wix(_FakeWix):
        def __init__(self) -> None:
            super().__init__({"id": "wix-1", "name": "Product", "visible": True})
            self.variant_calls = self.inventory_calls = 0

        def detect_catalog_version(self) -> str:
            return "v1"

        def query_variants(self, product_id: str, *, strict: bool = False) -> list[dict[str, Any]]:
            self.variant_calls += 1
            return super().query_variants(product_id)

        def query_inventory(self, product_id: str, *, strict: bool = False) -> list[dict[str, Any]]:
            self.inventory_calls += 1
            return super().query_inventory(product_id)

    products = ProductHubRepository(factory)
    product, _ = products.create_product(sku="XW-V1", name="Product")
    products.create_channel_mapping(
        channel="wix", entity_type="product", internal_entity_id=product.id, external_id="wix-1"
    )
    wix = _V1Wix()

    report = WixSnapshotService(factory, wix_client=wix).run()

    assert report.products_fetched == 1
    assert wix.variant_calls == 0
    assert wix.inventory_calls == 0


def test_missing_wix_object_creates_a_critical_mapping_case(
    factory: sessionmaker[Session],
) -> None:
    products = ProductHubRepository(factory)
    product, _ = products.create_product(sku="XW-MISSING-WIX", name="Missing Wix object")
    products.create_channel_mapping(
        channel="wix",
        entity_type="product",
        internal_entity_id=product.id,
        external_id="wix-missing",
    )
    report = WixSnapshotService(factory, wix_client=_FakeWix({})).run()

    assert report.products_fetched == 0
    assert report.mapping_conflicts_created == 1
    low = SyncRepository(factory).list_open_sync_conflicts(channel="wix")
    assert len(low) == 1
    assert low[0].field_name == "mapping"
    assert low[0].external_value == {
        "external_id": "wix-missing",
        "state": "not_found",
        "error": "product detail fetch returned nothing",
    }
    scan = ConflictWizardService(factory).scan_low_level_conflicts()
    case = ConflictWizardService(factory).repository.list_cases()[0][0]
    assert scan["cases_created"] == 1
    assert case.conflict_type == "WRONG_PRODUCT_MAPPING"
    assert case.severity == "CRITICAL"


def test_variant_mapping_is_checked_via_its_wix_parent_and_detects_a_missing_variant(
    factory: sessionmaker[Session],
) -> None:
    products = ProductHubRepository(factory)
    product, variant = products.create_product(sku="XW-VARIANT", name="Variant product")
    products.create_channel_mapping(
        channel="wix",
        entity_type="variant",
        internal_entity_id=variant.id,
        external_id="wix-variant",
        external_parent_id="wix-1",
    )
    wix = _FakeWix(
        {
            "id": "wix-1",
            "name": "Variant product",
            "visible": True,
            "variants": [{"id": "wix-variant", "sku": "XW-VARIANT"}],
        }
    )

    first = WixSnapshotService(factory, wix_client=wix).run()
    assert first.products_fetched == 1
    assert first.mapping_conflicts_created == 0

    wix.raw["variants"] = []
    report = WixSnapshotService(factory, wix_client=wix).run()
    assert report.mapping_conflicts_created == 1
    low = SyncRepository(factory).list_open_sync_conflicts(channel="wix")
    assert low[0].entity_type == "variant"
    assert low[0].internal_entity_id == variant.id

    ConflictWizardService(factory).scan_low_level_conflicts()
    case = ConflictWizardService(factory).repository.list_cases()[0][0]
    assert case.product_id == product.id
    assert case.variant_id == variant.id
    assert case.title.startswith("XW-VARIANT")


def test_catalog_scan_surfaces_hub_product_without_wix_mapping_and_can_link_it(
    factory: sessionmaker[Session],
) -> None:
    class _Catalog:
        def list_products(self, *, include_hidden: bool = True, strict: bool = False) -> list[object]:
            assert include_hidden is True
            return [{"id": "wix-existing", "name": "Already in Wix", "sku": "XW-UNMAPPED"}]

    products = ProductHubRepository(factory)
    product, _ = products.create_product(sku="XW-UNMAPPED", name="Already in Wix")
    service = WixSnapshotService(
        factory,
        wix_client=_FakeWix({"id": "wix-1"}),
        wix_catalog_client=_Catalog(),
    )

    report = service.run()
    assert report.unmapped_hub_products == 1
    assert report.unmapped_mapping_conflicts_created == 1
    low = SyncRepository(factory).list_open_sync_conflicts(channel="wix")
    assert low[0].external_value == {"state": "unmapped", "sku": "XW-UNMAPPED"}

    wizard = ConflictWizardService(factory)
    wizard.scan_low_level_conflicts()
    case = wizard.repository.list_cases()[0][0]
    wizard.remap_wix_mapping(
        case.id, expected_row_version=case.row_version, external_id="wix-existing"
    )

    mappings = products.list_channel_mappings(entity_type="product", internal_entity_id=product.id)
    assert [(mapping.channel, mapping.external_id) for mapping in mappings] == [("wix", "wix-existing")]


def test_catalog_reconciliation_surfaces_duplicate_wix_sku_and_resolves_after_fix(
    factory: sessionmaker[Session],
) -> None:
    class _Catalog:
        def __init__(self) -> None:
            self.rows: list[dict[str, object]] = [
                {"id": "wix-bh", "name": "BH Polka", "sku": "XW-DUP"},
                {
                    "id": "wix-bier",
                    "name": "Bier-Polka",
                    "variants": [
                        {
                            "id": "wix-bier-small",
                            "name": "Besetzung: Kleine Besetzung",
                            "sku": "XW-DUP",
                        }
                    ],
                },
                {"id": "wix-only", "name": "Nur Wix", "sku": "XW-ONLY"},
            ]

        def list_products(self, *, include_hidden: bool = True, strict: bool = False) -> list[object]:
            assert include_hidden is True
            return self.rows

    products = ProductHubRepository(factory)
    product, _ = products.create_product(sku="XW-DUP", name="Hub Polka")
    catalog = _Catalog()
    service = WixSnapshotService(
        factory, wix_client=_FakeWix({"id": "wix-bh"}), wix_catalog_client=catalog
    )

    first = service.run()

    assert first.duplicate_wix_skus == 1
    assert first.duplicate_sku_conflicts_created == 1
    assert first.wix_only_catalog_products == 3
    assert first.wix_only_catalog_variants == 1
    low = [
        row
        for row in SyncRepository(factory).list_open_sync_conflicts(channel="wix")
        if row.field_name == "wix_sku_uniqueness"
    ]
    assert len(low) == 1
    assert low[0].internal_entity_id == product.id
    assert low[0].field_name == "wix_sku_uniqueness"
    assert low[0].external_value == {
        "state": "duplicate_sku",
        "sku": "XW-DUP",
        "matches": [
            {"external_id": "wix-bh", "name": "BH Polka", "sku": "XW-DUP", "variant_external_id": "", "variant_name": ""},
            {"external_id": "wix-bier", "name": "Bier-Polka", "sku": "XW-DUP", "variant_external_id": "wix-bier-small", "variant_name": "Besetzung: Kleine Besetzung"},
        ],
    }

    catalog.rows[1]["variants"] = [{"id": "wix-bier-small", "sku": "XW-BIER"}]
    second = service.run()

    assert second.duplicate_wix_skus == 0
    assert second.duplicate_sku_conflicts_resolved == 1
    assert not [
        row
        for row in SyncRepository(factory).list_open_sync_conflicts(channel="wix")
        if row.field_name == "wix_sku_uniqueness"
    ]


def test_partial_gallery_does_not_find_removed_images_or_fake_description_conflicts(factory):
    products = ProductHubRepository(factory)
    product, _ = products.create_product(sku="XW-PARTIAL", name="Same", description="Existing")
    products.create_channel_mapping(channel="wix", entity_type="product", internal_entity_id=product.id, external_id="wix-1")
    wix = _FakeWix({
        "id": "wix-1", "name": "Same", "visible": True, "description": "Existing",
        "media": {"items": [{"id": "cover", "image": {"url": "https://example.invalid/cover.jpg"}}]},
    })
    service = WixSnapshotService(factory, wix_client=wix)
    service.run()
    wix.raw = {"id": "wix-1", "name": "Same", "description": {"nodes": []}}
    report = service.run()
    assert report.images_marked_stale == 0
    assert report.conflicts_created == 0
    assert products.list_assets(product.id)[0].health_status == "unknown"


def test_full_variant_index_imports_parent_with_multiple_variants(factory):
    from tests.unit.test_wix_catalog_import import raw_product

    class Catalog:
        def list_products(self, *, include_hidden=True, strict=False):
            assert strict
            return [{
                "id": "p1", "name": "Cabernet",
                "variants": [{"id": "v1", "sku": "XW-001"}, {"id": "v2", "sku": "XW-002"}],
            }]

    class Details(_FakeWix):
        def get_product_raw(self, product_id):
            return raw_product() if product_id == "p1" else None

    service = WixSnapshotService(factory, wix_client=Details({}), wix_catalog_client=Catalog())
    product = service.import_catalog_parent("p1")
    assert len(ProductHubRepository(factory).list_variants(product.id)) == 2


def test_batch_import_reads_catalog_once_preserves_siblings_and_is_repeatable(factory):
    from tests.unit.test_wix_catalog_import import raw_product

    class Catalog:
        calls = 0

        def list_products(self, *, include_hidden=True, strict=False):
            assert strict and include_hidden
            self.calls += 1
            return [
                {"id": "p1", "variants": [{"id": "v1", "sku": "XW-001"}, {"id": "v2", "sku": "XW-002"}]},
                {"id": "p2", "sku": "COLLISION"},
                {"id": "p3", "sku": "MISSING"},
                {"id": "p4", "sku": "COLLISION"},
            ]

    class Details(_FakeWix):
        def get_product_raw(self, product_id):
            return raw_product() if product_id == "p1" else None

    catalog = Catalog()
    service = WixSnapshotService(factory, wix_client=Details({}), wix_catalog_client=catalog)
    result = service.import_catalog_parents(["p2", "p1", "p3", "absent"])
    assert catalog.calls == 1
    assert [r.state for r in result] == ["review", "available", "unavailable", "review"]
    assert result[1].product is not None
    repo = ProductHubRepository(factory)
    assert len(repo.list_products()) == 1
    retry = service.import_catalog_parents(["p1"])
    assert retry[0].product.id == result[1].product.id
    assert len(repo.list_products()) == 1
    with pytest.raises(ValueError, match="distinct"):
        service.import_catalog_parents(["p1", "p1"])
    assert catalog.calls == 2


def test_batch_import_http_contract_and_edit_gate(tmp_path):
    from fastapi import FastAPI, HTTPException
    from fastapi.testclient import TestClient
    from tests.unit.test_wix_catalog_import import raw_product
    from xw_office.web.routers.conflicts import build_conflicts_router

    engine = create_engine(f"sqlite:///{tmp_path / 'batch.db'}", future=True)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    class Catalog:
        def list_products(self, *, include_hidden=True, strict=False):
            assert strict
            return [{"id": "p1", "name": "Cabernet", "variants": [
                {"id": "v1", "sku": "XW-001"}, {"id": "v2", "sku": "XW-002"}]},
                {"id": "p2", "name": "Historical", "sku": "OLD-ALIAS"}]

    class Details(_FakeWix):
        def get_product_raw(self, product_id):
            return self.raw if product_id == "p1" else None

    catalog = Catalog()
    snapshot = WixSnapshotService(factory, wix_client=Details(raw_product()), wix_catalog_client=catalog)
    allowed = False

    def edit_gate():
        if not allowed:
            raise HTTPException(status_code=503, detail="disabled")

    app = FastAPI()
    app.include_router(build_conflicts_router(lambda: ConflictWizardService(factory), lambda: snapshot,
        lambda: None, edit_gate, lambda: False, lambda: None, lambda: catalog))
    client = TestClient(app)
    route = "/api/v1/conflicts/reconciliation/wix-only"
    repo = ProductHubRepository(factory)
    legacy, variant = repo.create_product(sku="LEGACY", name="Legacy", status="archived")
    repo.add_sku_alias(legacy.id, alias_sku="OLD-ALIAS", variant_id=variant.id)
    items = client.get(route).json()["items"]
    assert items[0]["import_eligible"] is True
    assert items[1]["import_eligible"] is False
    assert client.post(route + "/import-batch", json={"external_ids": ["p1"]}).status_code == 503
    assert [row.id for row in repo.list_products()] == [legacy.id]
    allowed = True
    assert client.post(route + "/import-batch", json={"external_ids": []}).status_code == 422
    response = client.post(route + "/import-batch", json={"external_ids": ["p1", "unknown"]})
    assert response.status_code == 200
    assert [row["state"] for row in response.json()] == ["available", "review"]
    assert response.json()[0]["product_id"]
    assert len(repo.list_products()) == 2
    # Existing parent receives another Wix variant after the initial import.
    existing_id = response.json()[0]["product_id"]
    product = next(p for p in repo.list_products() if str(p.id) == existing_id)
    original = repo.get_default_variant(product.id)
    extra = {"id": "v3", "sku": "XW-003", "visible": True,
             "choices": [{"optionChoiceNames": {"optionName": "Besetzung", "choiceName": "Solo"}}]}
    snapshot._wix.raw["variantsInfo"]["variants"].append(extra)
    original_index = catalog.list_products
    def extended_index(**kwargs):
        rows = original_index(**kwargs)
        rows[0]["variants"].append({"id": "v3", "sku": "XW-003"})
        return rows
    catalog.list_products = extended_index
    extension = client.get(route).json()["items"][0]
    assert extension["parent_mapped"] is True
    assert extension["import_eligible"] is True
    assert [v["external_id"] for v in extension["variants"]] == ["v3"]
    result = client.post(route + "/import", json={"external_id": "p1", "sku": "", "name": "Cabernet"})
    assert result.status_code == 200
    assert result.json()["product_id"] == existing_id
    assert repo.get_default_variant(product.id).id == original.id
    assert len(repo.list_variants(product.id)) == 3
    assert all(item["external_id"] != "p1" for item in client.get(route).json()["items"])


def test_batch_import_fails_before_detail_on_incomplete_catalog(factory):
    class FailingCatalog:
        def list_products(self, *, include_hidden=True, strict=False):
            assert strict
            raise RuntimeError("Incomplete pagination")

    details = _FakeWix({})
    service = WixSnapshotService(factory, wix_client=details, wix_catalog_client=FailingCatalog())
    with pytest.raises(RuntimeError, match="Incomplete pagination"):
        service.import_catalog_parents(["p1", "p2"])
    assert details.raw_calls == 0
    assert ProductHubRepository(factory).list_products() == []


def test_confirmed_baseline_adopts_normal_external_change_without_push(factory):
    products = ProductHubRepository(factory)
    product, _ = products.create_product(sku="XW-EDITED", name="Old title", description="Text")
    products.create_channel_mapping(channel="wix", entity_type="product",
                                    internal_entity_id=product.id, external_id="wix-1")
    wix = _FakeWix({"id": "wix-1", "name": "Old title", "description": "Text", "visible": True})
    service = WixSnapshotService(factory, wix_client=wix)
    service.run()
    wix.raw["name"] = "New Wix title"
    result = service.run()
    assert result.fields_adopted == 1
    assert products.get_product(product.id).name == "New Wix title"
    assert not SyncRepository(factory).list_open_sync_conflicts(channel="wix")

def test_snapshot_adopts_confirmed_wix_metadata_and_digital_evidence(factory):
    products = ProductHubRepository(factory)
    product, variant = products.create_product(sku="XW-DIGITAL", name="Digital", product_type="digital")
    products.create_channel_mapping(channel="wix", entity_type="product", internal_entity_id=product.id, external_id="wix-1")
    products.create_channel_mapping(channel="wix", entity_type="variant", internal_entity_id=variant.id,
                                    external_id="v1", external_parent_id="wix-1")
    raw = {"id": "wix-1", "revision": "1", "name": "Digital", "productType": "DIGITAL", "visible": False,
        "brand": {"id": "b", "name": "Wix Brand"}, "mainCategoryId": "c",
        "directCategoriesInfo": {"categories": [{"id": "c"}]},
        "infoSections": [{"id": "i", "title": "Details", "uniqueName": "Details", "plainDescription": "<p>Score</p>"}],
        "variantsInfo": {"variants": [{"id": "v1", "sku": "XW-DIGITAL",
            "digitalProperties": {"digitalFile": {"id": "protected", "url": "https://private.invalid/file"}},
            "inventoryStatus": {"inStock": True}}]}}
    wix = _FakeWix(raw)
    service = WixSnapshotService(factory, wix_client=wix)
    assert service.run(force=True).products_fetched == 2
    assert wix.raw_calls == 1  # parent and variant share one fresh read
    stored = products.get_product(product.id)
    assert stored.brand_name == "Wix Brand"
    assert stored.attributes["wix_metadata"]["info_sections"][0]["text"] == "Score"
    attrs = products.get_variant(variant.id).attributes
    assert attrs["wix_digital_file_confirmed"] and attrs["wix_digital_stock_confirmed"]
    assert "private.invalid" not in str(attrs)
    raw["variantsInfo"]["variants"][0]["inventoryStatus"]["inStock"] = False
    raw["brand"]["name"] = "Renamed"
    raw["revision"] = "2"
    service.run(force=True)
    assert products.get_product(product.id).brand_name == "Renamed"
    assert products.get_variant(variant.id).attributes["wix_digital_stock_confirmed"] is False


def test_snapshot_adopts_authoritative_variant_sales_preserving_price_history_and_stock(factory):
    from decimal import Decimal
    from xw_office.models.product_hub import PriceList
    products = ProductHubRepository(factory)
    product, variant = products.create_product(sku="XW-SALES", name="Score", stock_enabled=True)
    products.create_channel_mapping(channel="wix", entity_type="product", internal_entity_id=product.id, external_id="wix-1")
    products.create_channel_mapping(channel="wix", entity_type="variant", internal_entity_id=variant.id,
                                    external_id="v1", external_parent_id="wix-1")
    with factory.begin() as session:
        retail = PriceList(code="RETAIL_EUR", name="Retail EUR")
        session.add(retail)
    products.set_price(variant.id, price_list_id=retail.id, gross_amount=Decimal("11"), tax_rate=Decimal("10"))
    raw = {"id":"wix-1", "name":"Score", "revision":"1", "visible":True, "currency":"EUR", "productType":"PHYSICAL",
           "physicalProperties":{"weightMeasurementUnitInfo":{"weightMeasurementUnit":"KG"}},
           "variantsInfo":{"variants":[{"id":"v1","sku":"XW-SALES","visible":False,
              "price":{"actualPrice":{"amount":"22"}}, "physicalProperties":{"weight":0.125}}]}}
    wix = _FakeWix(raw)
    service = WixSnapshotService(factory, wix_client=wix)
    report = service.run(force=True)
    assert not report.errors
    stored = products.get_variant(variant.id)
    assert stored.active is False and stored.stock_enabled is True and stored.weight_grams == Decimal("125")
    prices = products.list_prices(variant.id)
    assert len(prices) == 2
    current = next(p for p in prices if p.valid_until is None)
    assert current.gross_amount == Decimal("22") and current.net_amount == Decimal("20") and current.tax_rate == Decimal("10")
    service.run(force=True)
    assert len(products.list_prices(variant.id)) == 2
    assert products.get_variant(variant.id).row_version == stored.row_version
    raw["variantsInfo"]["variants"][0].update({"visible":True,"price":{"actualPrice":{"amount":"0"}}})
    service.run(force=True)
    assert products.get_variant(variant.id).active is True
    assert next(p for p in products.list_prices(variant.id) if p.valid_until is None).gross_amount == 0
    locked = products.get_product(product.id)
    products.update_product(product.id, expected_row_version=locked.row_version,
        attributes={**locked.attributes,"wix_edit":{"state":"queued","event_id":"pending"}})
    raw["variantsInfo"]["variants"][0]["price"]["actualPrice"]["amount"] = "99"
    service.run(force=True)
    assert next(p for p in products.list_prices(variant.id) if p.valid_until is None).gross_amount == 0


def test_variant_snapshot_skips_ambiguous_and_partial_sales_fields(factory):
    from decimal import Decimal
    from xw_office.models.product_hub import PriceList
    repo = ProductHubRepository(factory)
    product, variant = repo.create_product(sku="XW-EXACT", name="Score")
    repo.create_channel_mapping(channel="wix", entity_type="variant", internal_entity_id=variant.id,
                                external_id="v1", external_parent_id="wix-1")
    with factory.begin() as session:
        retail = PriceList(code="RETAIL_EUR", name="Retail EUR")
        session.add(retail)
    repo.set_price(variant.id, price_list_id=retail.id, gross_amount=Decimal("10"))
    repo.update_variant(variant.id, expected_row_version=variant.row_version, weight_grams=Decimal("50"))
    row = {"id":"v1","sku":"XW-EXACT","visible":False,"price":{"actualPrice":{"amount":"20"}},
           "physicalProperties":{"weight":0.3}}
    raw = {"id":"wix-1","name":"Score","productType":"PHYSICAL","currency":"USD",
           "variantsInfo":{"variants":[row,{"id":"v2","sku":"XW-EXACT"}]}}
    service = WixSnapshotService(factory,wix_client=_FakeWix(raw))
    service.run(force=True)
    assert repo.get_variant(variant.id).active is True
    raw["variantsInfo"]["variants"] = [row]
    service.run(force=True)
    assert repo.get_variant(variant.id).active is False
    assert repo.get_variant(variant.id).weight_grams == Decimal("50")
    assert len(repo.list_prices(variant.id)) == 1
    row.pop("visible")
    row.pop("price")
    raw["currency"] = "EUR"
    service.run(force=True)
    assert repo.get_variant(variant.id).active is False
    assert len(repo.list_prices(variant.id)) == 1


@pytest.mark.parametrize("failure", ["not_found", "temporary_error", "permission_denied", "incomplete_index"])
def test_historical_parent_requires_independent_complete_catalog_and_explicit_absence(factory, failure):
    from xw_office.repositories.product_hub import ProductFilter
    from xw_office.services.wix.identifiers import WIX_CATALOG_MISSING
    class Catalog:
        rows = [{"id":"wix-other"}]
        def list_products(self, *, include_hidden, strict):
            assert include_hidden and strict
            if failure == "incomplete_index":
                raise RuntimeError("partial cursor")
            return self.rows
    class Details(_FakeWix):
        missing = True
        def get_product_raw(self, product_id):
            return None if self.missing else self.raw
        def get_last_product_raw_failure(self):
            status = 404 if failure in {"not_found", "incomplete_index"} else 403 if failure == "permission_denied" else 503
            return {"state": "not_found" if failure == "incomplete_index" else failure, "status_codes": [status], "error":"synthetic"}
    repo = ProductHubRepository(factory)
    product, variant = repo.create_product(sku="PRESERVE", name="Historical title")
    parent_mapping = repo.create_channel_mapping(channel="wix",entity_type="product",internal_entity_id=product.id,external_id="wix-1")
    variant_mapping = repo.create_channel_mapping(channel="wix",entity_type="variant",internal_entity_id=variant.id,external_id="variant-1",external_parent_id="wix-1")
    details = Details({"id":"wix-1","name":"Historical title","visible":True,"revision":"1", "variants":[{"id":"variant-1","sku":"PRESERVE"}]})
    catalog = Catalog()
    service = WixSnapshotService(factory,wix_client=details,wix_catalog_client=catalog)
    result = service.run()
    confirmed = failure == "not_found"
    assert result.catalog_absence_confirmed == (2 if confirmed else 0)
    assert bool(result.errors) is (not confirmed)
    assert repo.count_products(ProductFilter(catalog_scope="historical")) == int(confirmed)
    assert repo.count_products(ProductFilter(catalog_scope="wix_linked")) == int(not confirmed)
    assert repo.count_products(ProductFilter(catalog_scope="unlinked")) == 0
    assert repo.resolve_sku("PRESERVE").variant.id == variant.id
    assert repo.get_product(product.id).archived_at is None
    assert repo.get_variant(variant.id).active == variant.active
    assert service.run().catalog_absence_confirmed == 0
    if confirmed:
        assert all(m.sync_status == WIX_CATALOG_MISSING for m in repo.list_channel_mappings_by_channel(channel="wix", entity_type="product") + repo.list_channel_mappings_by_channel(channel="wix", entity_type="variant"))
        details.missing = False
        catalog.rows = [{"id":"wix-1","revision":"1","variants":[{"id":"variant-1","sku":"PRESERVE"}]}]
        assert service.run().products_fetched == 2
        assert repo.count_products(ProductFilter(catalog_scope="wix_linked")) == 1
        assert repo.get_channel_mapping(channel="wix",entity_type="product",external_id="wix-1").id == parent_mapping.id
        assert any(row.action == "wix_catalog_presence_restored" for row in repo.list_audit_log("product",product.id))
        assert repo.get_channel_mapping(channel="wix",entity_type="variant",external_id="variant-1",external_parent_id="wix-1").id == variant_mapping.id


@pytest.mark.parametrize("consistent_index", [False, True])
def test_absent_variant_does_not_remove_confirmed_parent_or_sibling(factory, consistent_index):
    from xw_office.services.product_hub.catalog_list import build_parent_product_summaries
    from xw_office.repositories.product_hub import ProductFilter
    repo = ProductHubRepository(factory)
    product, existing = repo.create_product(sku="KEEP",name="Title")
    old = repo.create_variant(product_id=product.id,sku="OLD", name="Old arrangement", option_values={"Edition":"Old"})
    repo.create_channel_mapping(channel="wix",entity_type="product",internal_entity_id=product.id,external_id="wix-1")
    repo.create_channel_mapping(channel="wix",entity_type="variant",internal_entity_id=existing.id,external_id="variant-1",external_parent_id="wix-1")
    repo.create_channel_mapping(channel="wix",entity_type="variant",internal_entity_id=old.id,external_id="variant-2",external_parent_id="wix-1")
    class Catalog:
        def list_products(self, *, include_hidden, strict):
            return [{"id":"wix-1","variants":[{"id":"variant-1","sku":"KEEP"}]+([] if consistent_index else [{"id":"variant-2","sku":"OLD"}])}]
    details = _FakeWix({"id":"wix-1","name":"Title","visible":True,"revision":"2","variants":[{"id":"variant-1","sku":"KEEP"}]})
    report = WixSnapshotService(factory,wix_client=details,wix_catalog_client=Catalog()).run()
    assert report.catalog_absence_confirmed == int(consistent_index)
    assert repo.count_products(ProductFilter(catalog_scope="wix_linked")) == 1
    summary = build_parent_product_summaries(repo,[product],active_catalog_only=True)[0]
    assert summary.historical_variant_count == int(consistent_index)
    assert summary.variant_count == (1 if consistent_index else 2)
    assert repo.resolve_sku("OLD").variant.id == old.id
