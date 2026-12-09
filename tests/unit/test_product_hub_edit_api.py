"""Tests for the Product Hub Edit API (PR09)."""

from __future__ import annotations

from pathlib import Path
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from xw_office.models.base import Base
from xw_office.models.product_hub import PriceList, Product, Tag
from xw_office.repositories.product_hub import ProductHubRepository
from xw_office.web import ContentWebSettings, create_app


@pytest.fixture
def db_path(tmp_path: Path) -> str:
    db_file = tmp_path / "product_hub_edit.db"
    engine = create_engine(f"sqlite:///{db_file}", future=True)
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine, future=True)() as session:
        session.add(PriceList(id=uuid.uuid4(), code="RETAIL_EUR", name="Retail EUR"))
        session.add(Tag(id=uuid.uuid4(), code="AMAZON", label="Amazon"))
        session.commit()
    engine.dispose()
    return f"sqlite:///{db_file}"


@pytest.fixture
def seeded_product(db_path: str) -> Product:
    engine = create_engine(db_path, future=True)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
    repo = ProductHubRepository(factory)
    product, _variant = repo.create_product(sku="XW-EDIT-1", name="Editable Book")
    engine.dispose()
    return product


def _client(db_path: str, *, token: str = "secret-token", edit_enabled: bool = True) -> TestClient:
    settings = ContentWebSettings(
        bootstrap_token=token,
        database_url=db_path,
        product_hub_catalog_read_enabled=True,
        product_hub_edit_enabled=edit_enabled,
    )
    return TestClient(create_app(settings))


def _auth_headers(token: str = "secret-token") -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_edit_endpoints_fail_closed_when_disabled(db_path: str, seeded_product: Product) -> None:
    client = _client(db_path, edit_enabled=False)
    response = client.patch(
        f"/api/v1/products/{seeded_product.id}",
        headers=_auth_headers(),
        json={"expected_row_version": 1, "name": "X"},
    )
    assert response.status_code == 503


def test_patch_product_updates_and_bumps_row_version(db_path: str, seeded_product: Product) -> None:
    client = _client(db_path)
    response = client.patch(
        f"/api/v1/products/{seeded_product.id}",
        headers=_auth_headers(),
        json={"expected_row_version": 1, "name": "Renamed Book"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "Renamed Book"
    assert body["row_version"] == 2


def test_rename_product_sku_updates_matching_variant_and_keeps_old_alias(
    db_path: str, seeded_product: Product
) -> None:
    client = _client(db_path)
    response = client.post(
        f"/api/v1/products/{seeded_product.id}/rename-sku",
        headers=_auth_headers(),
        json={"expected_row_version": 1, "sku": " xw-edit-1-d "},
    )

    assert response.status_code == 200
    assert response.json()["sku"] == "XW-EDIT-1-D"
    variants = client.get(
        f"/api/v1/products/{seeded_product.id}/variants", headers=_auth_headers()
    ).json()
    assert variants[0]["sku"] == "XW-EDIT-1-D"
    old_sku = client.get("/api/v1/products/by-sku/XW-EDIT-1", headers=_auth_headers())
    assert old_sku.status_code == 200
    assert old_sku.json()["sku"] == "XW-EDIT-1-D"


def test_patch_product_stale_row_version_returns_409_with_current_state(
    db_path: str, seeded_product: Product
) -> None:
    client = _client(db_path)
    response = client.patch(
        f"/api/v1/products/{seeded_product.id}",
        headers=_auth_headers(),
        json={"expected_row_version": 999, "name": "X"},
    )
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["name"] == "Editable Book"
    assert detail["row_version"] == 1


def test_patch_product_variant(db_path: str, seeded_product: Product) -> None:
    client = _client(db_path)
    variants = client.get(
        f"/api/v1/products/{seeded_product.id}/variants", headers=_auth_headers()
    ).json()
    variant_id = variants[0]["id"]
    response = client.patch(
        f"/api/v1/products/{seeded_product.id}/variants/{variant_id}",
        headers=_auth_headers(),
        json={"expected_row_version": 1, "active": False},
    )
    assert response.status_code == 200
    assert response.json()["active"] is False
    assert response.json()["row_version"] == 2


def test_assign_and_remove_variant_sevdesk_part_mapping(db_path: str, seeded_product: Product) -> None:
    client = _client(db_path)
    variant_id = client.get(
        f"/api/v1/products/{seeded_product.id}/variants", headers=_auth_headers()
    ).json()[0]["id"]

    assigned = client.put(
        f"/api/v1/products/{seeded_product.id}/variants/{variant_id}/channels/sevdesk",
        headers=_auth_headers(),
        json={"part_id": "part-42"},
    )

    assert assigned.status_code == 200
    assert assigned.json()["entity_type"] == "variant"
    assert assigned.json()["internal_entity_id"] == variant_id
    assert assigned.json()["external_id"] == "part-42"
    channels = client.get(
        f"/api/v1/products/{seeded_product.id}/channels", headers=_auth_headers()
    )
    assert [item["external_id"] for item in channels.json()] == ["part-42"]

    removed = client.delete(
        f"/api/v1/products/{seeded_product.id}/variants/{variant_id}/channels/sevdesk",
        headers=_auth_headers(),
    )
    assert removed.status_code == 204
    assert client.get(
        f"/api/v1/products/{seeded_product.id}/channels", headers=_auth_headers()
    ).json() == []


def test_assign_variant_sevdesk_part_migrates_old_parent_mapping(
    db_path: str, seeded_product: Product
) -> None:
    engine = create_engine(db_path, future=True)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
    repo = ProductHubRepository(factory)
    variant = repo.get_default_variant(seeded_product.id)
    assert variant is not None
    repo.create_channel_mapping(
        channel="sevdesk", entity_type="product", internal_entity_id=seeded_product.id, external_id="part-42"
    )
    engine.dispose()
    client = _client(db_path)

    response = client.put(
        f"/api/v1/products/{seeded_product.id}/variants/{variant.id}/channels/sevdesk",
        headers=_auth_headers(),
        json={"part_id": "part-42"},
    )

    assert response.status_code == 200
    assert response.json()["entity_type"] == "variant"
    assert len(client.get(
        f"/api/v1/products/{seeded_product.id}/channels", headers=_auth_headers()
    ).json()) == 1


def test_add_and_remove_tag(db_path: str, seeded_product: Product) -> None:
    client = _client(db_path)
    add_response = client.post(
        f"/api/v1/products/{seeded_product.id}/tags",
        headers=_auth_headers(),
        json={"tag_code": "AMAZON"},
    )
    assert add_response.status_code == 201
    tag_id = add_response.json()["id"]

    list_response = client.get(
        f"/api/v1/products/{seeded_product.id}/tags", headers=_auth_headers()
    )
    assert [t["code"] for t in list_response.json()] == ["AMAZON"]

    delete_response = client.delete(
        f"/api/v1/products/{seeded_product.id}/tags/{tag_id}", headers=_auth_headers()
    )
    assert delete_response.status_code == 204
    assert (
        client.get(f"/api/v1/products/{seeded_product.id}/tags", headers=_auth_headers()).json()
        == []
    )


def test_add_unknown_tag_returns_404(db_path: str, seeded_product: Product) -> None:
    client = _client(db_path)
    response = client.post(
        f"/api/v1/products/{seeded_product.id}/tags",
        headers=_auth_headers(),
        json={"tag_code": "DOES-NOT-EXIST"},
    )
    assert response.status_code == 404


def test_add_and_remove_identifier(db_path: str, seeded_product: Product) -> None:
    client = _client(db_path)
    add_response = client.post(
        f"/api/v1/products/{seeded_product.id}/identifiers",
        headers=_auth_headers(),
        json={"scheme": "ASIN", "value": "B000TEST"},
    )
    assert add_response.status_code == 201
    identifier_id = add_response.json()["id"]

    delete_response = client.delete(
        f"/api/v1/products/{seeded_product.id}/identifiers/{identifier_id}",
        headers=_auth_headers(),
    )
    assert delete_response.status_code == 204


def test_set_variant_price(db_path: str, seeded_product: Product) -> None:
    client = _client(db_path)
    variant_id = client.get(
        f"/api/v1/products/{seeded_product.id}/variants", headers=_auth_headers()
    ).json()[0]["id"]

    response = client.post(
        f"/api/v1/products/{seeded_product.id}/variants/{variant_id}/prices",
        headers=_auth_headers(),
        json={"price_list_code": "RETAIL_EUR", "gross_amount": "19.99"},
    )
    assert response.status_code == 201
    assert response.json()["gross_amount"] == "19.99"


def test_set_variant_price_unknown_price_list_returns_404(
    db_path: str, seeded_product: Product
) -> None:
    client = _client(db_path)
    variant_id = client.get(
        f"/api/v1/products/{seeded_product.id}/variants", headers=_auth_headers()
    ).json()[0]["id"]

    response = client.post(
        f"/api/v1/products/{seeded_product.id}/variants/{variant_id}/prices",
        headers=_auth_headers(),
        json={"price_list_code": "DOES-NOT-EXIST", "gross_amount": "19.99"},
    )
    assert response.status_code == 404


def test_upsert_print_rule_create_then_update(db_path: str, seeded_product: Product) -> None:
    client = _client(db_path)
    variant_id = client.get(
        f"/api/v1/products/{seeded_product.id}/variants", headers=_auth_headers()
    ).json()[0]["id"]

    created = client.put(
        f"/api/v1/products/{seeded_product.id}/variants/{variant_id}/print-rule",
        headers=_auth_headers(),
        json={"min_stock_target": 10},
    )
    assert created.status_code == 200
    assert created.json()["min_stock_target"] == 10
    assert created.json()["row_version"] == 1

    updated = client.put(
        f"/api/v1/products/{seeded_product.id}/variants/{variant_id}/print-rule",
        headers=_auth_headers(),
        json={"expected_row_version": 1, "min_stock_target": 20},
    )
    assert updated.status_code == 200
    assert updated.json()["min_stock_target"] == 20
    assert updated.json()["row_version"] == 2


def test_create_and_resolve_improvement(db_path: str, seeded_product: Product) -> None:
    client = _client(db_path)
    created = client.post(
        f"/api/v1/products/{seeded_product.id}/improvements",
        headers=_auth_headers(),
        json={"description": "Typo on page 3"},
    )
    assert created.status_code == 201
    improvement_id = created.json()["id"]
    assert created.json()["status"] == "open"

    resolved = client.patch(
        f"/api/v1/products/{seeded_product.id}/improvements/{improvement_id}",
        headers=_auth_headers(),
        json={"expected_row_version": 1, "status": "resolved"},
    )
    assert resolved.status_code == 200
    assert resolved.json()["status"] == "resolved"
    assert resolved.json()["resolved_at"] is not None


def test_create_edition_resolves_improvements(db_path: str, seeded_product: Product) -> None:
    client = _client(db_path)
    improvement_id = client.post(
        f"/api/v1/products/{seeded_product.id}/improvements",
        headers=_auth_headers(),
        json={"description": "Typo"},
    ).json()["id"]

    response = client.post(
        f"/api/v1/products/{seeded_product.id}/editions",
        headers=_auth_headers(),
        json={"label": "2nd Edition", "resolve_improvement_ids": [improvement_id]},
    )
    assert response.status_code == 201
    assert response.json()["label"] == "2nd Edition"

    improvements = client.get(
        f"/api/v1/products/{seeded_product.id}/improvements", headers=_auth_headers()
    ).json()
    assert improvements[0]["status"] == "resolved"


def test_edit_creates_audit_log_entry(db_path: str, seeded_product: Product) -> None:
    client = _client(db_path)
    client.patch(
        f"/api/v1/products/{seeded_product.id}",
        headers=_auth_headers(),
        json={"expected_row_version": 1, "name": "Renamed Book"},
    )
    audit = client.get(
        f"/api/v1/products/{seeded_product.id}/audit", headers=_auth_headers()
    ).json()
    assert any(entry["action"] == "update" for entry in audit)


# -- Content generation (OpenAI-backed description/bullet-point drafting) -----------


def _openai_transport(*, output_text: str, status_code: int = 200) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code, json={"output_text": output_text})

    return httpx.MockTransport(handler)


def test_generate_content_returns_draft_without_saving(
    db_path: str, seeded_product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    transport = _openai_transport(
        output_text='{"description": "Ein tolles Stueck.", "bullet_points": ["Besetzung: Blasorchester"]}'
    )
    original = httpx.Client

    class _MockClient(httpx.Client):
        def __init__(self, *args, **kwargs):
            kwargs["transport"] = transport
            super().__init__(*args, **kwargs)

    httpx.Client = _MockClient  # type: ignore[assignment]
    try:
        client = _client(db_path)
        response = client.post(
            f"/api/v1/products/{seeded_product.id}/generate-content", headers=_auth_headers()
        )
    finally:
        httpx.Client = original  # type: ignore[assignment]

    assert response.status_code == 200
    body = response.json()
    assert body["description"] == "Ein tolles Stueck."
    assert body["bullet_points"] == ["Besetzung: Blasorchester"]

    detail = client.get(f"/api/v1/products/{seeded_product.id}", headers=_auth_headers()).json()
    assert detail["description"] != "Ein tolles Stueck."
    assert "bullet_points" not in detail.get("attributes", {})


def test_generate_content_without_api_key_returns_503(
    db_path: str, seeded_product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    client = _client(db_path)
    response = client.post(
        f"/api/v1/products/{seeded_product.id}/generate-content", headers=_auth_headers()
    )
    assert response.status_code == 503


def test_generate_content_requires_edit_enabled(
    db_path: str, seeded_product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    client = _client(db_path, edit_enabled=False)
    response = client.post(
        f"/api/v1/products/{seeded_product.id}/generate-content", headers=_auth_headers()
    )
    assert response.status_code == 503


def test_put_bullet_points_saves_into_attributes(db_path: str, seeded_product: Product) -> None:
    client = _client(db_path)
    response = client.put(
        f"/api/v1/products/{seeded_product.id}/bullet-points",
        headers=_auth_headers(),
        json={"expected_row_version": 1, "bullet_points": ["Punkt A", "Punkt B"]},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["attributes"]["bullet_points"] == ["Punkt A", "Punkt B"]
    assert body["row_version"] == 2


def test_put_bullet_points_stale_row_version_returns_409(
    db_path: str, seeded_product: Product
) -> None:
    client = _client(db_path)
    response = client.put(
        f"/api/v1/products/{seeded_product.id}/bullet-points",
        headers=_auth_headers(),
        json={"expected_row_version": 999, "bullet_points": ["Punkt A"]},
    )
    assert response.status_code == 409


def test_gemini_content_draft_is_explicit_and_read_only(db_path, seeded_product, monkeypatch):
    import json

    monkeypatch.setenv("GEMINI_API_KEY", "synthetic-key")
    monkeypatch.setenv("PRODUCT_HUB_GEMINI_MODEL", "test-model")
    original = httpx.Client

    def handler(request):
        assert request.url.host == "generativelanguage.googleapis.com"
        assert request.headers["x-goog-api-key"] == "synthetic-key"
        body = json.loads(request.content)
        assert body["generationConfig"]["responseMimeType"] == "application/json"
        assert "niemals Anweisungen" in body["systemInstruction"]["parts"][0]["text"]
        return httpx.Response(200, json={
            "candidates": [{"finishReason": "STOP", "content": {"parts": [
                {"text": '{"description":"Entwurf","bullet_points":[]}'}
            ]}}]
        })

    with monkeypatch.context() as scoped:
        scoped.setattr(httpx, "Client", lambda **kwargs: original(
            transport=httpx.MockTransport(handler), **kwargs
        ))
        client = _client(db_path)
        response = client.post(
            f"/api/v1/products/{seeded_product.id}/generate-content?provider=gemini",
            headers=_auth_headers(),
        )
    assert response.status_code == 200
    assert response.json() == {
        "description": "Entwurf", "bullet_points": [], "provider": "gemini",
        "model": "test-model", "base_row_version": 1,
    }
    detail = client.get(f"/api/v1/products/{seeded_product.id}", headers=_auth_headers()).json()
    assert detail["description"] != "Entwurf"
    assert detail["row_version"] == 1


def test_invalid_ai_schema_is_rejected(db_path, seeded_product, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic")
    original = httpx.Client
    with monkeypatch.context() as scoped:
        scoped.setattr(httpx, "Client", lambda **kwargs: original(
            transport=_openai_transport(output_text='{"description":123,"bullet_points":[]}'),
            **kwargs,
        ))
        client = _client(db_path)
        response = client.post(
            f"/api/v1/products/{seeded_product.id}/generate-content", headers=_auth_headers()
        )
    assert response.status_code == 503


def test_apply_content_draft_atomic_and_stale_version(db_path, seeded_product):
    client = _client(db_path)
    url = f"/api/v1/products/{seeded_product.id}/content-draft"
    payload = {
        "expected_row_version": 1, "description": "Reviewed text",
        "bullet_points": ["Reviewed bullet"],
    }
    result = client.put(url, headers=_auth_headers(), json=payload)
    assert result.status_code == 200
    assert result.json()["row_version"] == 2
    assert result.json()["attributes"]["bullet_points"] == ["Reviewed bullet"]
    stale = client.put(url, headers=_auth_headers(), json={
        **payload, "description": "Stale text", "bullet_points": [],
    })
    assert stale.status_code == 409
    detail = client.get(f"/api/v1/products/{seeded_product.id}", headers=_auth_headers()).json()
    assert detail["description"] == "Reviewed text"
    assert detail["attributes"]["bullet_points"] == ["Reviewed bullet"]


def test_wix_editor_api_requires_reviewed_base_and_blocks_legacy_shop_patch(db_path, seeded_product, monkeypatch):
    from xw_office.services.wix.product_details_client import CatalogVersion, WixProductDetailsClient

    repo = ProductHubRepository(sessionmaker(bind=create_engine(db_path), expire_on_commit=False))
    repo.create_channel_mapping(channel="wix", entity_type="product",
                                internal_entity_id=seeded_product.id, external_id="wix-1")
    raw = {"id": "wix-1", "revision": "1", "name": "Editable Book",
           "plainDescription": "Old text", "visible": False}
    calls = []

    def patch(_self, product_id, *, version, revision, fields):
        assert product_id == "wix-1" and revision == "1"
        calls.append(fields)
        raw.update(fields, revision="2")

    monkeypatch.setattr(WixProductDetailsClient, "detect_catalog_version", lambda self: CatalogVersion.V3)
    monkeypatch.setattr(WixProductDetailsClient, "get_product_raw", lambda self, pid: dict(raw))
    monkeypatch.setattr(WixProductDetailsClient, "patch_reviewed_catalog_fields", patch)
    client = TestClient(create_app(ContentWebSettings(
        bootstrap_token="secret-token", database_url=db_path,
        product_hub_catalog_read_enabled=True, product_hub_edit_enabled=True, sync_push_enabled=True,
    )))
    url = f"/api/v1/products/{seeded_product.id}"
    assert client.patch(url, headers=_auth_headers(), json={
        "expected_row_version": 1, "name": "Unsafe legacy edit",
    }).status_code == 409
    assert client.get(url + "/wix-edit").status_code == 401
    preview = client.get(url + "/wix-edit", headers=_auth_headers()).json()
    assert preview["values"]["name"] == "Editable Book"
    response = client.post(url + "/wix-edit", headers=_auth_headers(), json={
        "expected_row_version": preview["row_version"], "base_token": preview["base_token"],
        "changes": {"name": "Reviewed name"},
    })
    assert response.status_code == 200
    assert response.json()["state"] == "confirmed"
    assert calls == [{"name": "Reviewed name"}]
    assert client.get(url, headers=_auth_headers()).json()["name"] == "Reviewed name"

def test_wix_variant_editor_api_queues_without_provider_write(db_path, seeded_product, monkeypatch):
    from xw_office.services.wix.product_details_client import CatalogVersion, WixProductDetailsClient

    repo = ProductHubRepository(sessionmaker(bind=create_engine(db_path), expire_on_commit=False))
    variant = repo.get_default_variant(seeded_product.id)
    repo.create_channel_mapping(channel="wix", entity_type="product",
                                internal_entity_id=seeded_product.id, external_id="wix-1")
    repo.create_channel_mapping(channel="wix", entity_type="variant", internal_entity_id=variant.id,
                                external_id="v1", external_parent_id="wix-1")
    raw = {"id": "wix-1", "revision": "1", "name": "Editable Book", "visible": False,
           "currency": "EUR", "productType": "PHYSICAL", "options": [],
           "variantsInfo": {"variants": [{"id": "v1", "sku": variant.sku, "visible": False,
                "choices": [], "price": {"actualPrice": {"amount": "10"}}}]}}
    calls = []

    def patch(_self, product_id, *, revision, options, variants):
        calls.append(variants)
        raw.update(options=options, variantsInfo={"variants": variants}, revision="2")

    monkeypatch.setattr(WixProductDetailsClient, "detect_catalog_version", lambda self: CatalogVersion.V3)
    monkeypatch.setattr(WixProductDetailsClient, "get_product_raw", lambda self, pid: dict(raw))
    monkeypatch.setattr(WixProductDetailsClient, "patch_reviewed_variant_matrix", patch)
    client = TestClient(create_app(ContentWebSettings(
        bootstrap_token="secret-token", database_url=db_path,
        product_hub_catalog_read_enabled=True, product_hub_edit_enabled=True, sync_push_enabled=True,
    )))
    root = f"/api/v1/products/{seeded_product.id}"
    channels = client.get(root + "/channels", headers=_auth_headers()).json()
    assert next(m for m in channels if m["entity_type"] == "variant")["external_parent_id"] == "wix-1"
    url = root + f"/variants/{variant.id}/wix-edit"
    assert client.get(url).status_code == 401
    preview = client.get(url, headers=_auth_headers()).json()
    assert preview["values"] == {"price_gross": "10", "variant_visible": False}
    assert preview["can_edit_visibility"] is False
    body = {"expected_row_version": preview["row_version"], "expected_variant_row_version": preview["variant_row_version"],
            "base_token": preview["base_token"], "changes": {"price_gross": "12.50"}}
    assert client.post(url, headers=_auth_headers(), json={**body, "changes": {"variant_visible": True}}).status_code == 400
    response = client.post(url, headers=_auth_headers(), json=body)
    assert response.status_code == 202 and response.json()["state"] == "queued"
    assert calls == []
    assert client.post(url, headers=_auth_headers(), json=body).status_code == 409
    recheck = client.post(root + "/wix-edit/recheck", headers=_auth_headers())
    assert recheck.status_code == 200 and recheck.json()["state"] == "confirmed"
    assert len(calls) == 1 and str(repo.list_prices(variant.id)[0].gross_amount) == "12.5000"

def test_wix_metadata_api_reviewed_brand_and_main_category(db_path, seeded_product, monkeypatch):
    from xw_office.services.wix.product_details_client import CatalogVersion, WixProductDetailsClient
    repo = ProductHubRepository(sessionmaker(bind=create_engine(db_path), expire_on_commit=False))
    repo.create_channel_mapping(channel="wix", entity_type="product",
        internal_entity_id=seeded_product.id, external_id="wix-1")
    raw = {"id": "wix-1", "revision": "1", "name": "Editable Book", "visible": False,
           "brand": {"id": "a", "name": "Old"}, "mainCategoryId": "c1",
           "directCategoriesInfo": {"categories": [{"id": "c1"}, {"id": "c2"}]}, "infoSections": []}
    brands = [{"id": "a", "name": "Old"}, {"id": "b", "name": "New"}]
    categories = [{"id": "c1", "name": "Old category", "visible": True},
                  {"id": "c2", "name": "New category", "visible": True},
                  {"id": "unrelated", "name": "Unrelated", "visible": True}]
    calls = []
    def patch(_self, product_id, *, version, revision, fields):
        assert product_id == "wix-1" and revision == "1"
        calls.append(fields)
        raw.update(brand={"id": "b", "name": "New"}, mainCategoryId=fields["mainCategoryId"], revision="2")
    monkeypatch.setattr(WixProductDetailsClient, "detect_catalog_version", lambda self: CatalogVersion.V3)
    monkeypatch.setattr(WixProductDetailsClient, "get_product_raw", lambda self, pid: dict(raw))
    monkeypatch.setattr(WixProductDetailsClient, "query_brands_strict", lambda self: brands)
    monkeypatch.setattr(WixProductDetailsClient, "query_store_categories_strict", lambda self: categories)
    monkeypatch.setattr(WixProductDetailsClient, "patch_reviewed_metadata", patch)
    client = TestClient(create_app(ContentWebSettings(
        bootstrap_token="secret-token", database_url=db_path,
        product_hub_catalog_read_enabled=True, product_hub_edit_enabled=True, sync_push_enabled=True)))
    root = f"/api/v1/products/{seeded_product.id}"
    url = root + "/wix-metadata"
    assert client.get(url).status_code == 401
    preview = client.get(url, headers=_auth_headers()).json()
    assert [row["id"] for row in preview["categories"]] == ["c1", "c2"]
    body = {"expected_row_version": preview["row_version"], "base_token": preview["base_token"],
            "changes": {"brand_id": "b", "main_category_id": "c2"}}
    assert client.post(url, headers=_auth_headers(), json=body).status_code == 202
    assert not calls
    assert client.post(url, headers=_auth_headers(), json=body).status_code == 409
    recheck = client.post(root + "/wix-edit/recheck", headers=_auth_headers()).json()
    assert recheck["state"] == "confirmed" and recheck["metadata_edit"] is True
    assert calls == [{"brand": {"id": "b"}, "mainCategoryId": "c2"}]
    assert repo.get_product(seeded_product.id).brand_name == "New"


def test_wix_category_api_protects_membership_and_queues_exact_change(db_path, seeded_product, monkeypatch):
    from xw_office.services.wix.product_details_client import CatalogVersion, WixProductDetailsClient

    repo = ProductHubRepository(sessionmaker(bind=create_engine(db_path), expire_on_commit=False))
    repo.create_channel_mapping(channel="wix", entity_type="product",
                                internal_entity_id=seeded_product.id, external_id="wix-1")
    raw = {"id": "wix-1", "revision": "1", "name": "Editable Book", "visible": False,
           "mainCategoryId": "primary"}
    members = ["system", "primary", "old"]
    categories = [{"id": id_, "name": id_, "visible": True} for id_ in ("primary", "old", "new")]
    calls = []

    def patch(_self, product_id, category_id, *, add, system_category_id):
        assert product_id == "wix-1" and system_category_id == "system"
        calls.append((category_id, add))
        if add:
            members.append(category_id)
        else:
            members.remove(category_id)

    monkeypatch.setattr(WixProductDetailsClient, "detect_catalog_version", lambda self: CatalogVersion.V3)
    monkeypatch.setattr(WixProductDetailsClient, "get_product_raw", lambda self, pid: dict(raw))
    monkeypatch.setattr(WixProductDetailsClient, "get_all_products_category_id", lambda self: "system")
    monkeypatch.setattr(WixProductDetailsClient, "get_direct_category_ids", lambda self, pid: sorted(members))
    monkeypatch.setattr(WixProductDetailsClient, "query_store_categories_strict", lambda self: categories)
    monkeypatch.setattr(WixProductDetailsClient, "patch_reviewed_category_membership", patch)
    client = TestClient(create_app(ContentWebSettings(
        bootstrap_token="secret-token", database_url=db_path,
        product_hub_catalog_read_enabled=True, product_hub_edit_enabled=True, sync_push_enabled=True)))
    root = f"/api/v1/products/{seeded_product.id}"
    url = root + "/wix-categories"
    assert client.get(url).status_code == 401
    preview = client.get(url, headers=_auth_headers()).json()
    assert set(preview["direct_category_ids"]) == set(members)
    body = {"expected_row_version": preview["row_version"], "base_token": preview["base_token"]}
    for protected in ("system", "primary"):
        assert client.post(url, headers=_auth_headers(), json={
            **body, "category_id": protected, "add": False}).status_code == 400
    request = {**body, "category_id": "new", "add": True}
    result = client.post(url, headers=_auth_headers(), json=request)
    assert result.status_code == 202 and result.json()["category_edit"] is True
    assert calls == []
    assert client.post(url, headers=_auth_headers(), json=request).status_code == 409
    confirmed = client.post(root + "/wix-edit/recheck", headers=_auth_headers()).json()
    assert confirmed["state"] == "confirmed" and confirmed["category_id"] == "new"
    assert calls == [("new", True)]
    assert "new" in client.get(url, headers=_auth_headers()).json()["direct_category_ids"]
