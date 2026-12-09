"""Catalog export preserves selection, field order, price context and privacy."""
import csv
import io
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from xw_office.models.base import Base
from xw_office.models.product_hub import PriceList
from xw_office.repositories.product_hub import ProductHubRepository
from xw_office.services.product_hub.catalog_export import CatalogExportRequest, CatalogExportService
from xw_office.web.routers.catalog_export import build_catalog_export_router


@pytest.fixture
def setup():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    repo = ProductHubRepository(factory)
    product, variant = repo.create_product(sku="0012", name="=Formula Title", description="Long text")
    other, _ = repo.create_product(sku="OTHER", name="Not linked")
    repo.create_channel_mapping(channel="wix", entity_type="product", internal_entity_id=product.id, external_id="wix-1")
    repo.add_identifier(scheme="ISBN10", value="0123456789", normalized_value="0123456789", variant_id=variant.id)
    repo.add_asset(product_id=product.id, role="COVER", storage_kind="WIX_MEDIA", uri="private-object-key", source_url="https://static.wixstatic.com/media/example.jpg", public_share_allowed=True)
    repo.add_asset(product_id=product.id, role="SAMPLE_SCORE", storage_kind="ONEDRIVE", uri="private-file", source_url="https://secret.example/signed?key=secret", public_share_allowed=True)
    with factory() as session:
        retail = PriceList(code="RETAIL_EUR", name="Retail")
        dealer = PriceList(code="B2B_EUR", name="Dealer")
        session.add_all([retail, dealer])
        session.commit()
    repo.set_price(variant.id, price_list_id=retail.id, gross_amount=Decimal("19.90"))
    return SimpleNamespace(repo=repo, product=product, variant=variant, other=other, dealer=dealer, service=CatalogExportService(factory))


def request(**kwargs):
    return CatalogExportRequest(columns=[{"field": key, "label": label} for key, label in (("sku", "Artikel"), ("title", "Titel"), ("isbn", "ISBN"), ("price", "Preis"), ("cover_url", "Cover"), ("sample_url", "Sample"))], **kwargs)


def test_export_wix_scope_and_price_missing_never_falls_back(setup):
    result = setup.service.build(request(price_list="B2B_EUR"))
    assert result["headers"] == ["Artikel", "Titel", "ISBN", "Preis", "Cover", "Sample"]
    assert result["row_count"] == 1
    assert result["rows"][0] == ["0012", "=Formula Title", "0123456789", "", "https://static.wixstatic.com/media/example.jpg", ""]
    assert result["warnings"]["missing_or_ambiguous_price"] == 1
    assert result["warnings"]["unlinked_products_excluded"] == 1
    assert "secret" not in str(result)
    setup.repo.set_price(setup.variant.id, price_list_id=setup.dealer.id, net_amount=Decimal("0"))
    result = setup.service.build(request(price_list="B2B_EUR", price_basis="net"))
    assert result["rows"][0][3] == "0"


def test_unlinked_scope_never_includes_wix_linked_products_even_with_selected_ids(setup):
    result = setup.service.build(request(scope="unlinked", selected_ids=[setup.product.id, setup.other.id]))
    assert result["row_count"] == 1
    assert result["rows"][0][0] == "OTHER"
    assert result["warnings"]["selected_products_unavailable"] == 1
    with pytest.raises(ValueError, match="Marketing ZIP"):
        request(scope="unlinked", format="zip")


def test_csv_xlsx_json_preserve_text_and_formula_safety(setup):
    for kind in ("csv", "xlsx", "json"):
        spec = request(format=kind)
        content, _, extension = setup.service.serialize(spec, setup.service.build(spec))
        assert extension == kind
        if kind == "csv":
            rows = list(csv.reader(io.StringIO(content.decode("utf-8-sig")), delimiter=";"))
            assert rows[1][:3] == ["0012", "'=Formula Title", "0123456789"]
        if kind == "xlsx":
            book = load_workbook(io.BytesIO(content))
            sheet = book.active
            assert sheet["A2"].value == "0012" and sheet["A2"].data_type == "s"
            assert sheet["B2"].value == "=Formula Title" and sheet["B2"].data_type == "s"
        if kind == "json":
            assert b'"Artikel": "0012"' in content


def test_preview_token_rejects_changes_and_selection_is_explicit(setup):
    app = FastAPI()
    app.include_router(build_catalog_export_router(lambda: setup.service))
    client = TestClient(app)
    spec = request(scope="internal_audit", selected_ids=[setup.other.id])
    body = spec.model_dump(mode="json")
    preview = client.post("/api/v1/catalog-export/preview", json=body)
    assert preview.status_code == 200 and preview.json()["row_count"] == 1
    assert preview.json()["rows"][0][0] == "OTHER"
    payload = {"request": body, "preview_token": preview.json()["token"]}
    assert client.post("/api/v1/catalog-export/download", json=payload).status_code == 200
    setup.repo.update_product(setup.other.id, expected_row_version=setup.other.row_version, name="Changed")
    assert client.post("/api/v1/catalog-export/download", json=payload).status_code == 409


def test_product_grain_does_not_invent_price_or_include_unlinked_variant(setup):
    second = setup.repo.create_variant(product_id=setup.product.id, sku="0013", name="Digital", option_values={"Format": "PDF"})
    internal = setup.repo.create_variant(product_id=setup.product.id, sku="0014", name="Internal", option_values={"Format": "Internal"})
    for variant, external in ((setup.variant, "variant-1"), (second, "variant-2")):
        setup.repo.create_channel_mapping(channel="wix", entity_type="variant", internal_entity_id=variant.id, external_id=external, external_parent_id="wix-1")
    retail = setup.repo.get_price_list_by_code("RETAIL_EUR")
    setup.repo.set_price(second.id, price_list_id=retail.id, gross_amount=Decimal("9.90"))
    setup.repo.set_price(internal.id, price_list_id=retail.id, gross_amount=Decimal("999"))
    spec = CatalogExportRequest(grain="product", columns=[{"field": field, "label": field} for field in ("price", "price_min", "price_max", "wix_parent_id", "wix_variant_id")])
    result = setup.service.build(spec)
    assert result["row_count"] == 1
    assert result["rows"][0] == ["", "9.9", "19.9", "wix-1", "variant-1 | variant-2"]
    assert result["warnings"]["price_range_required"] == 1
    assert result["warnings"]["unlinked_variants_excluded"] == 2


def test_shared_profiles_save_only_configuration_and_optimistic_revision(setup):
    spec = request(selected_ids=[setup.product.id], search="private search")
    saved = setup.service.save_profile(name="Verlag", spec=spec)
    assert "selected_ids" not in saved["spec"] and "search" not in saved["spec"]
    assert setup.service.profiles()[0]["version"] == saved["version"]
    with pytest.raises(ValueError, match="changed"):
        setup.service.save_profile(name="verlag", spec=spec)
    updated = setup.service.save_profile(name="Verlag", spec=request(format="json"), expected_version=saved["version"])
    assert updated["version"] != saved["version"]
    with pytest.raises(ValueError, match="changed"):
        setup.service.save_profile(name="Verlag", spec=spec, expected_version=saved["version"])


def test_marketing_zip_contains_only_approved_images_and_manifest(setup):
    import hashlib
    import json
    import zipfile
    from PIL import Image

    from xw_office.models.product_hub import ProductAsset

    image_bytes = io.BytesIO()
    Image.new("RGB", (8, 8), "white").save(image_bytes, format="JPEG")
    content = image_bytes.getvalue()
    with setup.service._factory() as session:
        sample = ProductAsset(product_id=setup.product.id, role="SAMPLE_SCORE", storage_kind="OBJECT_STORAGE", uri="r2://private/secret-key", source_channel="sample-page-render", mime_type="image/jpeg", size_bytes=len(content), checksum_sha256=hashlib.sha256(content).hexdigest(), health_status="ok", public_share_allowed=False)
        source = ProductAsset(product_id=setup.product.id, role="PRINT_PDF", storage_kind="OBJECT_STORAGE", uri="r2://private/full-score", public_share_allowed=True, health_status="ok")
        session.add_all([sample, source])
        session.commit()
    setup.service.approve_asset(product_id=setup.product.id, asset_id=sample.id, expected_row_version=sample.row_version, approved=True)
    with pytest.raises(ValueError, match="eligible"):
        setup.service.approve_asset(product_id=setup.product.id, asset_id=source.id, expected_row_version=source.row_version, approved=True)
    seen = []
    def read(asset):
        seen.append(asset.role)
        return content
    setup.service._read_asset = read
    spec = request(format="zip")
    app = FastAPI()
    app.include_router(build_catalog_export_router(lambda: setup.service))
    client = TestClient(app)
    body = spec.model_dump(mode="json")
    preview = client.post("/api/v1/catalog-export/preview", json=body).json()
    assert preview["asset_count"] == 2
    assert "_assets" not in preview and "secret-key" not in str(preview)
    download = client.post("/api/v1/catalog-export/download", json={"request": body, "preview_token": preview["token"]})
    assert download.status_code == 200
    assert sorted(seen) == ["COVER", "SAMPLE_SCORE"]
    with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
        assert len(archive.namelist()) == 3
        manifest = json.loads(archive.read("manifest.json"))
        assert all(file["catalog_rows"] == [1] for file in manifest["files"])
        assert "secret-key" not in str(manifest) and "full-score" not in str(manifest)
        assert all(file["sha256"] == hashlib.sha256(content).hexdigest() for file in manifest["files"])
    latest = setup.repo.get_asset(sample.id)
    setup.service.approve_asset(product_id=setup.product.id, asset_id=sample.id, expected_row_version=latest.row_version, approved=False)
    assert client.post("/api/v1/catalog-export/download", json={"request": body, "preview_token": preview["token"]}).status_code == 409


def test_confirmed_historical_mapping_excluded_from_active_export_preserves_internal_history(setup):
    repo = setup.repo
    mapping = repo.get_channel_mapping(channel="wix", entity_type="product", external_id="wix-1")
    assert repo.record_wix_catalog_missing(mapping.id, external_id=mapping.external_id, external_parent_id=mapping.external_parent_id)
    assert setup.service.build(request())["row_count"] == 0
    assert setup.service.build(request())["warnings"]["historical_products_excluded"] == 1
    assert setup.service.build(request(scope="historical"))["rows"][0][0] == "0012"
    assert setup.service.build(request(scope="unlinked"))["rows"][0][0] == "OTHER"
    assert setup.service.build(request(scope="internal_audit"))["row_count"] == 2
    with pytest.raises(ValueError, match="Marketing ZIP"):
        request(scope="historical",format="zip")


def test_missing_variant_never_falls_back_to_existing_parent_in_active_export(setup):
    repo=setup.repo
    mapping=repo.create_channel_mapping(channel="wix",entity_type="variant",internal_entity_id=setup.variant.id,external_id="variant-1",external_parent_id="wix-1")
    repo.record_wix_catalog_missing(mapping.id,external_id=mapping.external_id,external_parent_id=mapping.external_parent_id)
    result=setup.service.build(request())
    assert result["row_count"] == 0 and result["warnings"]["historical_variants_excluded"] == 1
    assert setup.service.build(request(scope="internal_audit"))["row_count"]==2
