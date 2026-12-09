"""Tests for the Product Hub Read API (PR07)."""
from __future__ import annotations

from pathlib import Path
import uuid
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from xw_office.models.base import Base
from xw_office.models.product_hub import PriceList, Product, ProductSkuAlias
from xw_office.repositories.product_hub import ProductHubRepository
from xw_office.repositories.product_hub_sync import SyncRepository
from xw_office.services.product_hub.desktop_client import ProductHubDesktopClient
from xw_office.web import ContentWebSettings, create_app


@pytest.fixture
def db_path(tmp_path: Path) -> str:
    db_file = tmp_path / "product_hub_web.db"
    engine = create_engine(f"sqlite:///{db_file}", future=True)
    Base.metadata.create_all(engine)
    engine.dispose()
    return f"sqlite:///{db_file}"


@pytest.fixture
def seeded_product(db_path: str) -> Product:
    engine = create_engine(db_path, future=True)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
    repo = ProductHubRepository(factory)
    product, _variant = repo.create_product(
        sku="XW-1", name="Testprodukt", description="Eine Beschreibung"
    )
    repo.add_asset(
        product_id=product.id, role="COVER", storage_kind="EXTERNAL_URL", uri="https://x/c.jpg"
    )
    engine.dispose()
    return product


def _client(db_path: str, *, token: str = "secret-token", read_enabled: bool = True) -> TestClient:
    settings = ContentWebSettings(
        bootstrap_token=token, database_url=db_path, product_hub_catalog_read_enabled=read_enabled
    )
    return TestClient(create_app(settings))


def _auth_headers(token: str = "secret-token") -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_products_endpoint_requires_bootstrap_token(db_path: str, seeded_product: Product) -> None:
    client = _client(db_path)
    response = client.get("/api/v1/products")
    assert response.status_code == 401


def test_products_endpoint_fails_closed_without_database_url() -> None:
    settings = ContentWebSettings(bootstrap_token="t")
    client = TestClient(create_app(settings))
    response = client.get("/api/v1/products", headers=_auth_headers("t"))
    assert response.status_code == 503


def test_products_endpoint_fails_closed_when_flag_disabled(
    db_path: str, seeded_product: Product
) -> None:
    client = _client(db_path, read_enabled=False)
    response = client.get("/api/v1/products", headers=_auth_headers())
    assert response.status_code == 503


def test_list_products_returns_seeded_product(db_path: str, seeded_product: Product) -> None:
    client = _client(db_path)
    response = client.get("/api/v1/products", headers=_auth_headers())
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 1
    assert payload["items"][0]["display_sku"] == "XW-1"
    assert "row_version" in payload["items"][0]


def test_list_products_includes_variant_summary(db_path: str, seeded_product: Product) -> None:
    client = _client(db_path)
    response = client.get("/api/v1/products", headers=_auth_headers())
    assert response.status_code == 200
    item = response.json()["items"][0]
    assert item["variant_count"] == 1
    assert item["variants"][0]["sku"] == "XW-1"
    assert item["variants"][0]["is_default"] is True


def test_catalog_scope_partitions_valid_wix_links_and_preserves_internal_lookup(db_path: str, seeded_product: Product) -> None:
    engine = create_engine(db_path, future=True)
    repo = ProductHubRepository(sessionmaker(bind=engine, expire_on_commit=False))
    linked, _ = repo.create_product(sku="WIX-A", name="A linked", status="review")
    variant_only, variant = repo.create_product(sku="WIX-B", name="B variants")
    invalid, _ = repo.create_product(sku="INVALID", name="Invalid mapping")
    broken, broken_variant = repo.create_product(sku="BROKEN", name="Missing parent")
    repo.create_channel_mapping(channel="wix", entity_type="product", internal_entity_id=linked.id, external_id="product_wix-a")
    repo.create_channel_mapping(channel="wix", entity_type="variant", internal_entity_id=variant.id, external_id="v1", external_parent_id="wix-b")
    repo.create_channel_mapping(channel="wix", entity_type="product", internal_entity_id=invalid.id, external_id="x|y")
    repo.create_channel_mapping(channel="wix", entity_type="variant", internal_entity_id=broken_variant.id, external_id="v2")
    repo.add_sku_alias(linked.id, alias_sku="HISTORICAL-ALIAS")
    client = _client(db_path)
    base = "/api/v1/products"
    headers = _auth_headers()
    page = client.get(base, params={"catalog_scope":"wix_linked", "limit":1}, headers=headers).json()
    assert page["total"] == 2 and page["items"][0]["id"] == str(linked.id)
    assert page["items"][0]["catalog_membership"] == "parent_linked"
    next_page = client.get(base, params={"catalog_scope":"wix_linked", "limit":1,"offset":1}, headers=headers).json()
    assert next_page["total"] == 2 and next_page["items"][0]["catalog_membership"] == "variant_linked"
    assert next_page["items"][0]["review_required"] is True
    unlinked = client.get(base, params={"catalog_scope":"unlinked"}, headers=headers).json()
    assert {item["id"] for item in unlinked["items"]} == {str(seeded_product.id),str(invalid.id),str(broken.id)}
    assert all(item["catalog_membership"] == "unlinked" for item in unlinked["items"])
    assert client.get(base, headers=headers).json()["total"] == 5
    alias = client.get(base, params={"catalog_scope":"wix_linked","search":"HISTORICAL-ALIAS"}, headers=headers).json()
    assert alias["total"] == 1 and alias["items"][0]["id"] == str(linked.id)
    assert client.get(base, params={"catalog_scope":"wrong"}, headers=headers).status_code == 422
    SyncRepository(sessionmaker(bind=engine, expire_on_commit=False)).create_sync_conflict(
        channel="wix", entity_type="product", internal_entity_id=linked.id,
        field_name="mapping", hub_value={"state":"linked"}, external_value={"state":"not_found"},
    )
    observed = client.get(base, params={"catalog_scope":"wix_linked","search":"HISTORICAL-ALIAS"}, headers=headers).json()["items"][0]
    assert observed["catalog_mapping_review"] is True
    assert observed["review_required"] is True
    assert observed["catalog_membership"] == "parent_linked"


def test_get_product_by_id(db_path: str, seeded_product: Product) -> None:
    client = _client(db_path)
    response = client.get(f"/api/v1/products/{seeded_product.id}", headers=_auth_headers())
    assert response.status_code == 200
    assert response.json()["sku"] == "XW-1"


def test_get_product_unknown_id_returns_404(db_path: str, seeded_product: Product) -> None:
    client = _client(db_path)
    response = client.get(f"/api/v1/products/{uuid.uuid4()}", headers=_auth_headers())
    assert response.status_code == 404


def test_get_product_by_sku(db_path: str, seeded_product: Product) -> None:
    client = _client(db_path)
    response = client.get("/api/v1/products/by-sku/XW-1", headers=_auth_headers())
    assert response.status_code == 200
    assert response.json()["id"] == str(seeded_product.id)


def test_get_product_by_sku_unknown_returns_404(db_path: str, seeded_product: Product) -> None:
    client = _client(db_path)
    response = client.get("/api/v1/products/by-sku/NOPE", headers=_auth_headers())
    assert response.status_code == 404


def test_get_product_variants(db_path: str, seeded_product: Product) -> None:
    client = _client(db_path)
    response = client.get(f"/api/v1/products/{seeded_product.id}/variants", headers=_auth_headers())
    assert response.status_code == 200
    assert len(response.json()) == 1
    assert response.json()[0]["is_default"] is True


def test_desktop_snapshot_exposes_versioned_variant_and_print_contract(
    db_path: str, seeded_product: Product
) -> None:
    engine = create_engine(db_path, future=True)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
    repo = ProductHubRepository(factory)
    variant = repo.get_default_variant(seeded_product.id)
    assert variant is not None
    with factory() as session:
        session.add(PriceList(id=uuid.uuid4(), code="RETAIL_EUR", name="Retail EUR"))
        session.commit()
    price_list = repo.get_price_list_by_code("RETAIL_EUR")
    assert price_list is not None
    repo.set_price(variant.id, price_list_id=price_list.id, gross_amount=Decimal("27.90"))
    repo.upsert_print_rule(
        variant.id,
        min_stock_target=5,
        reprint_batch_qty=3,
        print_profile_id="noten_duplex",
        print_plan=[{"range": "Alle Seiten", "profile_id": "noten_duplex"}],
    )
    engine.dispose()

    client = _client(db_path)
    response = client.get(
        f"/api/v1/desktop/products/{seeded_product.id}/snapshot", headers=_auth_headers()
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["contract_version"] == "v1"
    assert payload["product"]["id"] == str(seeded_product.id)
    assert payload["variants"][0]["id"] == str(variant.id)
    assert payload["variants"][0]["print_rule"]["print_plan"] == [
        {"range": "Alle Seiten", "profile_id": "noten_duplex"}
    ]
    assert payload["variants"][0]["prices"][0]["gross_amount"] == "27.9000"

    def desktop_transport(request: httpx.Request) -> httpx.Response:
        upstream = client.get(request.url.path, headers=dict(request.headers))
        return httpx.Response(upstream.status_code, json=upstream.json())

    desktop_snapshot = ProductHubDesktopClient(
        base_url="https://hub.test",
        token="secret-token",
        transport=httpx.MockTransport(desktop_transport),
    ).get_product_snapshot(str(seeded_product.id))
    assert desktop_snapshot.product["id"] == payload["product"]["id"]
    assert desktop_snapshot.variants[0]["prices"][0]["gross_amount"] == "27.9000"


def test_desktop_batch_snapshots_resolve_aliases_and_omit_unknown_skus(
    db_path: str, seeded_product: Product
) -> None:
    engine = create_engine(db_path, future=True)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
    repo = ProductHubRepository(factory)
    variant = repo.get_default_variant(seeded_product.id)
    assert variant is not None
    with factory() as session:
        session.add(
            ProductSkuAlias(
                product_id=seeded_product.id,
                alias_sku="OLD-1",
                source="test",
                variant_id=variant.id,
            )
        )
        session.commit()
    engine.dispose()

    response = _client(db_path).post(
        "/api/v1/desktop/products/snapshots/batch",
        headers=_auth_headers(),
        json={"skus": ["xw-1", "OLD-1", "missing"]},
    )

    assert response.status_code == 200
    payload = response.json()
    assert set(payload) == {"XW-1", "OLD-1"}
    assert payload["XW-1"]["product"]["id"] == str(seeded_product.id)
    assert payload["OLD-1"]["variants"][0]["id"] == str(variant.id)
    assert payload["XW-1"]["assets"][0]["uri"] == "https://x/c.jpg"


def test_get_product_assets(db_path: str, seeded_product: Product) -> None:
    client = _client(db_path)
    response = client.get(f"/api/v1/products/{seeded_product.id}/assets", headers=_auth_headers())
    assert response.status_code == 200
    assert response.json()[0]["role"] == "COVER"


def test_get_product_improvements_empty(db_path: str, seeded_product: Product) -> None:
    client = _client(db_path)
    response = client.get(
        f"/api/v1/products/{seeded_product.id}/improvements", headers=_auth_headers()
    )
    assert response.status_code == 200
    assert response.json() == []


def test_get_product_channels_empty(db_path: str, seeded_product: Product) -> None:
    client = _client(db_path)
    response = client.get(f"/api/v1/products/{seeded_product.id}/channels", headers=_auth_headers())
    assert response.status_code == 200
    assert response.json() == []


def test_get_product_audit(db_path: str, seeded_product: Product) -> None:
    client = _client(db_path)
    response = client.get(f"/api/v1/products/{seeded_product.id}/audit", headers=_auth_headers())
    assert response.status_code == 200


def test_get_product_readiness(db_path: str, seeded_product: Product) -> None:
    client = _client(db_path)
    response = client.get(f"/api/v1/products/{seeded_product.id}/readiness", headers=_auth_headers())
    assert response.status_code == 200
    assert "wix_ready" in response.json()


def test_readiness_summary(db_path: str, seeded_product: Product) -> None:
    client = _client(db_path)
    response = client.get("/api/v1/catalog/readiness-summary", headers=_auth_headers())
    assert response.status_code == 200
    assert response.json()["total_products"] == 1


def test_list_products_pagination(db_path: str) -> None:
    engine = create_engine(db_path, future=True)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
    repo = ProductHubRepository(factory)
    for i in range(5):
        repo.create_product(sku=f"XW-P{i}", name=f"Produkt {i}")
    engine.dispose()

    client = _client(db_path)
    response = client.get("/api/v1/products?limit=2&offset=0", headers=_auth_headers())
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 5
    assert len(payload["items"]) == 2


def test_list_products_search_filter(db_path: str) -> None:
    engine = create_engine(db_path, future=True)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
    repo = ProductHubRepository(factory)
    repo.create_product(sku="XW-M1", name="MusikHeroes Sonderausgabe")
    repo.create_product(sku="XW-M2", name="Etwas anderes")
    engine.dispose()

    client = _client(db_path)
    response = client.get("/api/v1/products?search=MusikHeroes", headers=_auth_headers())
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 1
    assert payload["items"][0]["display_sku"] == "XW-M1"

def test_onboarding_job_api_is_gated_and_queues_without_provider_calls(db_path, monkeypatch):
    from xw_office.models.product_hub_sync import OutboxEvent
    for flag in ("XW_PRODUCT_HUB_ONBOARDING_ENABLED", "XW_PRODUCT_HUB_SEVDESK_PROJECTION_ENABLED"):
        monkeypatch.setenv(flag, "true")
    monkeypatch.setenv("XW_PRODUCT_HUB_SEVDESK_TENANT_ID", "isolated")
    factory = sessionmaker(bind=create_engine(db_path), autoflush=False, expire_on_commit=False)
    with factory.begin() as session:
        session.add(PriceList(code="RETAIL_EUR", name="Retail"))
    payload = {"sku": "XW-QUEUE-API", "name": "Queue API", "product_type": "physical",
               "price_gross": "19.90", "tax_rate": "10", "sevdesk_category_id": "7"}
    client = TestClient(create_app(ContentWebSettings(bootstrap_token="secret-token", database_url=db_path,
        product_hub_edit_enabled=True, sync_push_enabled=True)))
    assert client.post("/api/v1/onboarding-jobs", json=payload).status_code == 401
    monkeypatch.setenv("XW_PRODUCT_HUB_ONBOARDING_ENABLED", "false")
    assert client.post("/api/v1/onboarding-jobs", json=payload, headers=_auth_headers()).status_code == 503
    monkeypatch.setenv("XW_PRODUCT_HUB_ONBOARDING_ENABLED", "true")
    response = client.post("/api/v1/onboarding-jobs", json=payload, headers=_auth_headers())
    assert response.status_code == 202, response.text
    job = response.json()
    assert job["complete"] is False and job["hub_state"] == "queued"
    assert client.post("/api/v1/product-onboarding", json=payload, headers=_auth_headers()).status_code == 409
    assert client.get("/api/v1/onboarding-jobs/" + job["event_id"], headers=_auth_headers()).json() == job
    assert client.get("/api/v1/onboarding-jobs", headers=_auth_headers()).json() == [job]
    retry_path = "/api/v1/onboarding-jobs/" + job["event_id"] + "/retry"
    assert client.post(retry_path, json={"reviewed": False}, headers=_auth_headers()).status_code == 422
    assert client.post(retry_path, json={"reviewed": True}, headers=_auth_headers()).status_code == 409
    assert client.post("/api/v1/onboarding-jobs", json=payload, headers=_auth_headers()).json() == job
    with factory() as session:
        assert session.query(OutboxEvent).filter_by(event_type="product.onboarding_requested").count() == 1
        assert not session.get(Product, uuid.UUID(job["product_id"])).active


@pytest.mark.parametrize("state", ["visible", "hidden", "unavailable", "wrong_id", "invalid_url", "ambiguous"])
def test_provider_links_use_exact_parent_and_never_guess_shop_or_part_route(db_path, seeded_product, monkeypatch, state):
    from xw_office.services.wix.product_details_client import WixProductDetailsClient
    engine = create_engine(db_path, future=True)
    repo = ProductHubRepository(sessionmaker(bind=engine, expire_on_commit=False))
    product_id = seeded_product.id
    variant = repo.get_default_variant(product_id)
    parent = str(uuid.uuid4())
    site = str(uuid.uuid4())
    monkeypatch.setenv("WIX_SITE_ID", site)
    monkeypatch.setenv("WIX_API_KEY", "synthetic-not-for-output")
    repo.create_channel_mapping(channel="wix", entity_type="product", internal_entity_id=product_id, external_id="product_"+parent)
    repo.create_channel_mapping(channel="wix", entity_type="variant", internal_entity_id=variant.id,
        external_id=str(uuid.uuid4()), external_parent_id=str(uuid.uuid4()) if state == "ambiguous" else parent)
    repo.create_channel_mapping(channel="sevdesk", entity_type="variant", internal_entity_id=variant.id, external_id="104")
    calls = []
    def read(_self, identity):
        calls.append(identity)
        if state == "unavailable":
            raise RuntimeError("private-provider-detail")
        return {"id": str(uuid.uuid4()) if state == "wrong_id" else parent, "visible": state != "hidden", "url": {
            "url": "https://shop.example/product-page/test" if state != "invalid_url" else "https://user:secret@shop.example/product-page/test?token=private",
            "relativePath": "/product-page/test"}, "digitalProperties": {"digitalFile": {"url": "private-pdf"}}}
    monkeypatch.setattr(WixProductDetailsClient, "get_product_raw", read)
    client = _client(db_path)
    path = f"/api/v1/products/{product_id}/provider-links"
    assert client.get(path).status_code == 401
    assert client.get(path+f"?variant_id={uuid.uuid4()}", headers=_auth_headers()).status_code == 404
    response = client.get(path, headers=_auth_headers())
    assert response.status_code == 200 and not calls
    body = response.json()
    assert body["wix_overview_url"] == f"https://manage.wix.com/dashboard/{site}/wix-stores/products"
    assert body["wix_editor_url"] == (None if state == "ambiguous" else body["wix_overview_url"]+f"/product/{parent}")
    assert body["sevdesk_articles"] == [{"sku":"XW-1", "part_id":"104", "variant_id":str(variant.id)}]
    assert body["sevdesk_app_url"] == "https://my.sevdesk.de/"
    response = client.get(path+f"?variant_id={variant.id}&verify_storefront=true", headers=_auth_headers())
    result=response.json()
    assert calls == ([] if state == "ambiguous" else [parent])
    assert result["shop_status"] == {"visible":"confirmed_visible", "hidden":"hidden", "unavailable":"unavailable", "wrong_id":"unavailable", "invalid_url":"invalid_url", "ambiguous":"not_mapped"}[state]
    assert result["shop_url"] == ("https://shop.example/product-page/test" if state == "visible" else None)
    assert all(secret not in response.text for secret in ("synthetic-not-for-output", "private-provider-detail", "private-pdf", "token=private"))


def test_provider_links_without_site_configuration_does_not_construct_editor(db_path, seeded_product, monkeypatch):
    monkeypatch.setenv("WIX_SITE_ID", "https://not-a-site-id.example")
    repo = ProductHubRepository(sessionmaker(bind=create_engine(db_path), expire_on_commit=False))
    repo.create_channel_mapping(channel="wix", entity_type="product", internal_entity_id=seeded_product.id, external_id=str(uuid.uuid4()))
    response = _client(db_path).get(f"/api/v1/products/{seeded_product.id}/provider-links?verify_storefront=true", headers=_auth_headers())
    assert response.status_code == 200
    assert response.json() == {"wix_identity":"unconfigured", "wix_editor_url":None, "wix_overview_url":None,
        "shop_url":None, "shop_status":"not_mapped", "sevdesk_app_url":None, "sevdesk_articles":[]}


def test_confirmed_historical_catalog_scope_keeps_internal_reference(db_path, seeded_product):
    repo=ProductHubRepository(sessionmaker(bind=create_engine(db_path),expire_on_commit=False))
    mapping=repo.create_channel_mapping(channel="wix",entity_type="product",internal_entity_id=seeded_product.id,external_id="old")
    assert repo.record_wix_catalog_missing(mapping.id,external_id="old",external_parent_id=None)==1
    client=_client(db_path)
    def scope(value):
        return client.get("/api/v1/products",params={"catalog_scope":value},headers=_auth_headers()).json()
    assert scope("historical")["items"][0]["catalog_membership"]=="historical"
    assert scope("wix_linked")["total"]==scope("unlinked")["total"]==0
    assert scope("internal_audit")["total"]==1
    assert client.get(f"/api/v1/products/{seeded_product.id}",headers=_auth_headers()).status_code==200
    assert client.get("/api/v1/products/by-sku/XW-1",headers=_auth_headers()).status_code==200
    assert "Wix-Katalogentfall bestätigt" in client.get(f"/api/v1/products/{seeded_product.id}/readiness",headers=_auth_headers()).json()["wix_missing"]
