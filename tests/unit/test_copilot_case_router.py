from __future__ import annotations

from unittest.mock import Mock
from types import SimpleNamespace
import uuid
from datetime import datetime

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from xw_office.services.sevdesk.invoice_client import InvoiceSummary
from xw_office.models.plc_shipment import PlcTrackingEvent
from xw_office.models.digital_license_fulfillment import DigitalLicenseFulfillment
from xw_office.web.routers.copilot_case import CasePackage, _read_post_acceptance, build_copilot_case_router


TOKEN = "synthetic-test-read-token" * 2
REQUEST = {
    "mailbox": "office@example.test", "sender": "customer@example.test", "message_key": "a" * 64,
    "number": "00123", "kind": "order",
}


def fixture(session_factory=None, *, shipping_tenant=""):
    wix, invoices, repo = Mock(), Mock(), Mock()
    order = {
        "id": "order-1", "number": "00123", "buyerInfo": {"email": "customer@example.test"},
        "paymentStatus": "PAID", "fulfillmentStatus": "PARTIALLY_FULFILLED",
        "lineItems": [
            {"id": "physical", "quantity": 3, "productName": {"original": "Heft"},
             "physicalProperties": {"sku": "DEMO-1"}},
            {"id": "digital", "quantity": 1, "productName": {"original": "Download"},
             "itemType": {"preset": "DIGITAL"}},
        ],
    }
    wix.search_exact_orders.return_value = [order]
    wix.verified_order_dashboard_url.return_value = "https://manage.wix.com/dashboard/site/order-1"
    wix.read_order_fulfillments.return_value = [
        {"id": "first", "createdDate": "2026-07-01T10:00:00Z", "lineItems": [{"id": "physical", "quantity": 1}],
         "trackingInfo": {"shippingProvider": "Österreichische Post", "trackingNumber": "TEST1"}},
        {"id": "second", "createdDate": "2026-12-01T10:00:00Z", "lineItems": [{"id": "physical", "quantity": 1}]},
    ]
    repo.assignment_status.return_value = None
    app = FastAPI()
    app.include_router(build_copilot_case_router(wix, invoices, repo, token=TOKEN,
                                               mailbox=REQUEST["mailbox"], invoice_base_url="https://my.sevdesk.de/api/v1",
                                               session_factory=session_factory, shipping_tenant=shipping_tenant))
    return TestClient(app), wix, invoices, repo, order


def read(client: TestClient, data: dict | None = None, token: str = TOKEN):
    return client.post("/api/v1/copilot/case", json=data or REQUEST, headers={"Authorization": f"Bearer {token}"})


def test_case_projects_positions_and_two_packages_without_claiming_dispatch():
    client, *_ = fixture()
    result = read(client).json()
    assert result["state"] == "matched"
    assert result["articles"][0]["quantity"] == 3
    assert result["articles"][0]["fulfilled_quantity"] == 2
    assert result["articles"][0]["open_quantity"] == 1
    assert result["articles"][1]["digital"] is True
    assert result["articles"][1]["fulfilled_quantity"] is None
    assert result["packages"][0]["recorded_at"].endswith("+02:00")
    assert result["packages"][1]["recorded_at"].endswith("+01:00")
    assert result["packages"][0]["tracking_url"].endswith("snr=TEST1")
    assert result["packages"][1]["tracking_url"] is None
    assert "shipped_at" not in result["packages"][0]


def test_case_preserves_catalog_and_variant_identity_separately_from_sku():
    client, _, _, _, order = fixture()
    order["lineItems"][0]["catalogReference"] = {
        "catalogItemId": "catalog-1", "options": {"variantId": "variant-1"},
    }
    order["lineItems"][1]["catalogReference"] = {
        "catalogItemId": "catalog-2", "catalogItemOptions": {"variantId": "variant-2", "sku": "DEMO-2"},
    }
    first, second = read(client).json()["articles"]
    assert (first["product_id"], first["variant_id"], first["sku"]) == ("catalog-1", "variant-1", "DEMO-1")
    assert (second["product_id"], second["variant_id"], second["sku"]) == ("catalog-2", "variant-2", "DEMO-2")


def test_case_does_not_infer_catalog_identity_from_the_sku_or_position():
    client, _, _, _, order = fixture()
    order["lineItems"][0]["catalogReference"] = {
        "catalogItemId": {"id": "invalid"}, "options": {"variantId": ["bad"]},
    }
    first, second = read(client).json()["articles"]
    for item in (first, second):
        assert item["product_id"] == item["variant_id"] == ""
    assert first["sku"] == "DEMO-1"


def test_case_suppresses_conflicting_identifiers_without_losing_the_order():
    client, _, _, _, order = fixture()
    order["lineItems"][0]["catalogReference"] = {
        "catalogItemId": "catalog-1", "catalogProductId": "catalog-2",
        "options": {"variantId": "variant-1"},
        "catalogItemOptions": {"variantId": "variant-2", "sku": "OTHER"},
    }
    result = read(client).json()
    assert result["payment_status"] == "PAID"
    first = result["articles"][0]
    assert first["product_id"] == first["variant_id"] == first["sku"] == ""
    assert first["quantity"] == 3 and first["fulfilled_quantity"] == 2


def test_invalid_mailbox_ambiguous_order_customer_and_start_conflict_disclose_no_case():
    client, wix, _, repo, order = fixture()
    assert read(client, token="wrong").status_code == 401
    assert read(client, dict(REQUEST, mailbox="other@example.test")).status_code == 403
    wix.search_exact_orders.assert_not_called()
    for data, assignment, orders in [
        (dict(REQUEST, sender="other@example.test"), None, [order]),
        (REQUEST, ("12345", 1, False), [order]),
        (REQUEST, None, [order, dict(order, id="second")]),
    ]:
        repo.assignment_status.return_value = assignment
        wix.search_exact_orders.return_value = orders
        result = read(client, data).json()
        assert result["state"] == "conflict" and result["order_id"] is None and not result["articles"]
    wix.read_order_fulfillments.assert_not_called()


def test_provider_failure_distinguished_from_missing_and_partial_context():
    client, wix, *_ = fixture()
    wix.read_order_fulfillments.side_effect = httpx.ReadTimeout("synthetic")
    result = read(client).json()
    assert result["state"] == "matched" and not result["fulfillment_data_available"]
    assert result["articles"][0]["open_quantity"] is None
    wix.search_exact_orders.side_effect = httpx.ReadTimeout("synthetic")
    assert read(client).json()["state"] == "unavailable"


def test_invalid_or_duplicate_fulfillments_never_project_confirmed_quantities():
    client, wix, *_ = fixture()
    valid = wix.read_order_fulfillments.return_value[0]
    for rows in ([valid, valid], [dict(valid, lineItems=42)],
                 [dict(valid, lineItems=[{"id": "unknown", "quantity": 1}])]):
        wix.read_order_fulfillments.return_value = rows
        response = read(client)
        assert response.status_code == 200
        result = response.json()
        assert result["state"] == "matched"
        assert result["fulfillment_data_available"] is False
        assert result["packages"] == []
        assert result["articles"][0]["fulfilled_quantity"] is None
        assert result["articles"][0]["handed_over_quantity"] is None


def test_product_search_uses_catalog_and_only_returns_verified_shop_links():
    wix, invoices, repo, products = Mock(), Mock(), Mock(), Mock()
    product = SimpleNamespace(id=uuid.uuid4(), name="Demo Waltz", sku="DEMO-1")
    products.list_products.return_value = [product]
    product_id, site_id = str(uuid.uuid4()), str(uuid.uuid4())
    products.list_variants.return_value = []
    products.list_channel_mappings.return_value = [
        SimpleNamespace(channel="wix", external_id=product_id, sync_status="synced")
    ]
    products.list_channel_mappings_for_entities.return_value = []
    raw = {"id": product_id, "visible": True,
           "url": {"url": "https://shop.example.test/demo", "relativePath": "/demo"}}
    app = FastAPI()
    app.include_router(build_copilot_case_router(
        wix, invoices, repo, token=TOKEN, mailbox=REQUEST["mailbox"],
        invoice_base_url="https://my.sevdesk.de/api/v1", products=products, site_id=site_id,
        read_storefront=lambda _: raw,
    ))
    client = TestClient(app)
    endpoint = "/api/v1/copilot/products/search"
    assert client.post(endpoint, json={"query": "Demo Waltz"}).status_code == 401
    headers = {"Authorization": f"Bearer {TOKEN}"}
    result = client.post(endpoint, headers=headers, json={"query": "Demo Waltz"}).json()["links"][0]
    assert result["url"] == "https://shop.example.test/demo"
    assert result["editor_url"].endswith(product_id)
    assert result["shop_status"] == "confirmed_visible"
    assert result["price"] is None
    products.get_product.return_value = product
    products.list_products.return_value = []
    selected = client.post(endpoint, headers=headers,
                           json={"query": "Demo Waltz", "selected_id": str(product.id)}).json()["links"][0]
    assert selected["url"] == result["url"]
    raw["visible"] = False
    result = client.post(endpoint, headers=headers,
                         json={"query": "Demo Waltz", "selected_id": str(product.id)}).json()["links"][0]
    assert result["url"] == "" and result["shop_status"] == "hidden"


def test_invoice_link_only_uses_exact_invoice_and_linked_order():
    client, wix, invoices, _, order = fixture()
    order["number"] = "12345"
    wix.search_exact_orders.return_value = [order]
    for status, action in [(100, "edit"), (1000, "detail")]:
        invoices.search_by_invoice_number.return_value = [InvoiceSummary(
            id="123", invoiceNumber="RE-4711", status=status, order_reference="12345",
        )]
        result = read(client, dict(REQUEST, kind="invoice", number="RE-4711")).json()
        assert result["state"] == "matched"
        assert result["invoice"]["url"] == f"https://my.sevdesk.de/fi/{action}/type/RE/id/123"


def test_standalone_print_price_requires_a_verified_wix_variant():
    from xw_office.services.product_hub.copilot_search import wix_product_link

    product_id, site_id, variant_id = (str(uuid.uuid4()) for _ in range(3))
    row = {"id": variant_id, "sku": "DEMO-1", "inventoryStatus": {"inStock": True},
           "price": {"actualPrice": {"amount": "42.90"}}}
    raw = {"id": product_id, "name": "Testmarsch", "visible": True, "currency": "EUR",
           "productType": "PHYSICAL", "url": {"url": "https://shop.example.test/test", "relativePath": "/test"},
           "variantsInfo": {"variants": [row]}}
    link = wix_product_link(raw, product_id, site_id=site_id)
    assert link and link["catalog_price"] == 42.90 and link["price"] is None
    for changes in ({"visible": False}, {"currency": "USD"}, {"productType": "DIGITAL"},
                    {"options": [{"name": "Ausgabe"}]}, {"variantsInfo": {"variants": [row, row]}}):
        link = wix_product_link({**raw, **changes}, product_id, site_id=site_id)
        assert link and link["catalog_price"] is None
    row["inventoryStatus"]["inStock"] = False
    link = wix_product_link(raw, product_id, site_id=site_id)
    assert link and link["catalog_price"] is None


def test_unmapped_wix_product_is_found_and_revalidated_without_variant_claims():
    products = Mock()
    products.list_products.return_value = []
    product_id, site_id, unrelated_id = (str(uuid.uuid4()) for _ in range(3))
    raw = {"id": product_id, "name": "Weihnachtsmarsch", "visible": True,
           "url": {"url": "https://shop.example.test/weihnachtsmarsch", "relativePath": "/weihnachtsmarsch"},
           "variantsInfo": {"variants": [{"sku": "DEMO-4085"}]}}
    unrelated = dict(raw, id=unrelated_id, name="Andere Noten", variantsInfo={"variants": [{"sku": "DEMO-1"}]})
    provider = Mock(side_effect=lambda identity: raw if identity == product_id else unrelated)
    search = Mock(return_value=[{"id": unrelated_id}, {"id": product_id}, {"id": product_id}])
    app = FastAPI()
    app.include_router(build_copilot_case_router(Mock(), Mock(), Mock(), token=TOKEN, mailbox=REQUEST["mailbox"],
        invoice_base_url="https://my.sevdesk.de/api/v1", products=products, site_id=site_id,
        read_storefront=provider, search_storefront=search))
    client = TestClient(app)
    endpoint = "/api/v1/copilot/products/search"
    headers = {"Authorization": f"Bearer {TOKEN}"}
    assert client.post(endpoint, json={"query": "Weihnachtsmarsch"}).status_code == 401
    search.assert_not_called()

    def lookup(**payload):
        response = client.post(endpoint, headers=headers, json=payload)
        assert response.status_code == 200
        return response.json()["links"]

    result, = lookup(query="Weihnachtsmarsch")
    assert result["title"] == "Weihnachtsmarsch" and result["sku"] == "DEMO-4085"
    assert result["shop_status"] == "confirmed_visible" and result["url"] == raw["url"]["url"]
    assert result["id"] == f"wix:{product_id}" and result["editor_url"].endswith(product_id)
    assert "purchase_confirmed" not in result
    assert lookup(query="DEMO-4085") == [result]
    search.reset_mock()
    assert lookup(query="previous title", selected_id=result["id"]) == [result]
    assert lookup(query="Weihnachtsmarsch", format="download") == []
    assert lookup(query="Weihnachtsmarsch", selected_id=result["id"], format="download") == []
    search.assert_not_called()
    raw["visible"] = False
    hidden, = lookup(query="Weihnachtsmarsch", selected_id=result["id"])
    assert hidden["shop_status"] == "hidden" and not hidden["url"]
    raw["id"] = unrelated_id
    assert lookup(query="Weihnachtsmarsch", selected_id=result["id"]) == []
    search.side_effect = httpx.ReadTimeout("synthetic")
    assert client.post(endpoint, headers=headers, json={"query": "Weihnachtsmarsch"}).status_code == 503


def test_title_search_expands_all_distinct_wix_arrangements_and_revalidates_exact_variant():
    products = Mock()
    site, parent, single = (str(uuid.uuid4()) for _ in range(3))
    labels = ["Kleine Besetzung", "Böhmische Besetzung", "Blasmusik Supergroup", "Musikkapelle"]
    variants = [
        {"id": str(uuid.uuid4()), "sku": f"TEST-{index}", "visible": True,
         "inventoryStatus": {"inStock": True},
         "choices": [{"optionChoiceNames": {"optionName": "Besetzung", "choiceName": label}}]}
        for index, label in enumerate(labels, 1)
    ]
    raw = {"id": parent, "name": "Mnoschil", "visible": True, "productType": "PHYSICAL",
           "url": {"url": "https://shop.example.test/mnoschil", "relativePath": "/mnoschil"},
           "variantsInfo": {"variants": variants}}
    single_raw = dict(raw, id=single, url={"url": "https://shop.example.test/mnoschil-five",
                                          "relativePath": "/mnoschil-five"},
                      variantsInfo={"variants": [{"id": str(uuid.uuid4()), "sku": "TEST-5"}]})
    hub_parent = SimpleNamespace(id=uuid.uuid4(), name="Mnoschil [Kleine Besetzung]", sku="TEST-1")
    hub_single = SimpleNamespace(id=uuid.uuid4(), name="Mnoschil [5-stimmig]", sku="TEST-5")
    products.list_products.return_value = [hub_parent, hub_single]
    products.list_variants.return_value = []
    products.list_channel_mappings_for_entities.return_value = []
    products.list_channel_mappings.side_effect = lambda **kw: [SimpleNamespace(
        channel="wix", external_id=parent if kw["internal_entity_id"] == hub_parent.id else single,
        sync_status="synced",
    )]
    provider = Mock(side_effect={parent: raw, single: single_raw}.get)
    app = FastAPI()
    app.include_router(build_copilot_case_router(Mock(), Mock(), Mock(), token=TOKEN, mailbox=REQUEST["mailbox"],
        invoice_base_url="https://my.sevdesk.de/api/v1", products=products, site_id=site,
        read_storefront=provider, search_storefront=lambda _: [{"id": parent}, {"id": single}]))
    client = TestClient(app)
    headers = {"Authorization": f"Bearer {TOKEN}"}
    endpoint = "/api/v1/copilot/products/search"

    def lookup(query, selected_id=None):
        response = client.post(endpoint, headers=headers, json={"query": query, "selected_id": selected_id})
        assert response.status_code == 200
        return response.json()["links"]

    for query in ("Mnoschil", "mnosch"):
        links = lookup(query)
        assert len(links) == 5
        assert {link["sku"] for link in links} == {f"TEST-{index}" for index in range(1, 6)}
        assert {link["variant_label"] for link in links if link.get("variant_label")} == set(labels)
        assert len({link["id"] for link in links}) == 5
    chosen = next(link for link in links if link["sku"] == "TEST-2")
    assert chosen["purchase_confirmed"] is True
    assert chosen["url"] == raw["url"]["url"]
    assert lookup("previous search", chosen["id"]) == [chosen]
    variants[1]["visible"] = False
    hidden, = lookup("previous search", chosen["id"])
    assert hidden["shop_status"] == "hidden" and not hidden["url"]
    variants.pop(1)
    assert lookup("previous search", chosen["id"]) == []


def test_structured_product_variant_requires_exact_voice_and_live_purchasability():
    wix, invoices, repo, products = Mock(), Mock(), Mock(), Mock()
    product = SimpleNamespace(id=uuid.uuid4(), name="Abend am Bach", sku="TEST-TP1", attributes={})
    variants = [SimpleNamespace(id=uuid.uuid4(), sku=f"TEST-TP{i}", name=f"{i}. Stimme",
                                active=True, attributes={}, option_values={}) for i in (1, 2)]
    sources = [SimpleNamespace(sku=variant.sku, name=product.name, attributes={
        "music_attributes": {"instrument": "Trompete", "transposition": "B", "voice": str(i)},
        "format": "print" if i == 1 else "download",
    }) for i, variant in enumerate(variants, 1)]
    parent, external, site = (str(uuid.uuid4()) for _ in range(3))
    products.list_products.return_value = [product]
    products.list_variants.return_value = variants
    products.list_products_by_skus.return_value = sources
    products.list_channel_mappings_for_entities.return_value = [SimpleNamespace(
        channel="wix", internal_entity_id=variants[1].id, external_parent_id=parent,
        external_id=external, sync_status="synced")]
    products.open_wix_mapping_conflict_ids.return_value = set()
    row = {"id": external, "sku": "TEST-TP2", "visible": False, "inventoryStatus": {"inStock": True},
           "digitalProperties": {"digitalFile": {"id": "synthetic-file"}}, "price": {"actualPrice": {"amount": "5.50"}}}
    raw = {"id": parent, "visible": True, "currency": "EUR", "productType": "DIGITAL",
           "url": {"url": "https://shop.example.test/abend", "relativePath": "/abend"},
           "variantsInfo": {"variants": [row]}}
    provider = Mock(return_value=raw)
    app = FastAPI()
    app.include_router(build_copilot_case_router(wix, invoices, repo, token=TOKEN, mailbox=REQUEST["mailbox"],
        invoice_base_url="https://my.sevdesk.de/api/v1", products=products, site_id=site, read_storefront=provider))
    client = TestClient(app)
    def search():
        response = client.post("/api/v1/copilot/products/search", headers={"Authorization": f"Bearer {TOKEN}"},
            json={"query": "Abend am Bach", "instrument": "Trompete", "transposition": "Bb", "voice": 2, "format": "download"})
        assert response.status_code == 200
        result, = response.json()["links"]
        assert result["sku"] == "TEST-TP2" and result["voice"] == 2
        return result
    assert search()["shop_status"] == "hidden"
    row["visible"] = True
    result = search()
    assert result["purchase_confirmed"] and result["price"] == 5.50 and result["url"].endswith("/abend")
    products.get_variant.return_value = SimpleNamespace(
        id=variants[1].id, product_id=product.id, active=True, sku=variants[1].sku)
    products.get_product.return_value = product
    products.list_products.return_value = []
    selected = client.post(
        "/api/v1/copilot/products/search", headers={"Authorization": f"Bearer {TOKEN}"},
        json={"query": "previous title", "selected_id": str(variants[1].id),
              "instrument": "Trompete", "transposition": "Bb", "voice": 2, "format": "download"},
    )
    assert selected.status_code == 200 and selected.json()["links"] == [result]
    products.list_products.return_value = [product]
    provider.assert_called_with(parent)
    for key, wrong in [("inventoryStatus", {"inStock": False}), ("digitalProperties", {}), ("sku", "TEST-TP1")]:
        original = row[key]
        row[key] = wrong
        assert not search()["url"] and not search()["purchase_confirmed"]
        row[key] = original
    products.open_wix_mapping_conflict_ids.return_value = {variants[1].id}
    assert not search()["url"]


def test_post_acceptance_requires_matching_physical_scan_after_order():
    engine = create_engine("sqlite:///:memory:")
    PlcTrackingEvent.__table__.create(engine)
    with Session(engine) as session:
        for identity, code, event_type, reason, date in [
            ("1", "TEST1", "AVI", "SE", "2026-07-01T10:00:00"),
            ("2", "TEST1", "ANA", "AO", "2026-06-01T10:00:00"),
            ("3", "OTHER", "ANA", "AO", "2026-07-01T11:00:00"),
            ("4", "TEST1", "ANA", "AO", "2026-07-02T10:00:00"),
        ]:
            session.add(PlcTrackingEvent(tracking_code=code, event_id=identity, event_type=event_type,
                                         event_reason=reason, occurred_at=datetime.fromisoformat(date), source_sha256="a" * 64))
        session.commit()
        package = CasePackage(id="1", recorded_at=None, tracking_number="TEST1", carrier="Post",
                              tracking_url="https://www.post.at/v2/tnt/sendungssuche?snr=TEST1")
        assert _read_post_acceptance(session, package, "2026-07-01T06:00:00Z") == "2026-07-02T10:00:00+02:00"
        assert _read_post_acceptance(session, package, "2026-07-03T06:00:00Z") is None
        assert _read_post_acceptance(session, package, None) is None


def test_case_distinguishes_handed_over_quantity_and_digital_workflow():
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    PlcTrackingEvent.__table__.create(engine)
    DigitalLicenseFulfillment.__table__.create(engine)
    factory = sessionmaker(bind=engine)
    with factory.begin() as session:
        for mode, tenant in (("TEST", "demo:site"), ("LIVE", "foreign:site"), ("LEGACY", "demo:site")):
            session.add(PlcTrackingEvent(tracking_code="TEST1", event_id="1", event_type="ANA", event_reason="AO",
                                         mode=mode, tenant=tenant, occurred_at=datetime(2026, 7, 1, 10),
                                         source_sha256="b" * 64))
        session.add(PlcTrackingEvent(tenant="demo:site", tracking_code="TEST1", event_id="1", event_type="ANA", event_reason="AO",
                                     occurred_at=datetime(2026, 7, 2, 10), source_sha256="a" * 64))
        session.add(DigitalLicenseFulfillment(invoice_id="demo", order_reference="00123", state="DRAFT_READY"))
    client, _, _, _, order = fixture(factory, shipping_tenant="demo:site")
    order["createdDate"] = "2026-07-01T06:00:00Z"
    result = read(client).json()
    assert result["packages"][0]["handed_over_at"] == "2026-07-02T10:00:00+02:00"
    assert result["articles"][0]["fulfilled_quantity"] == 2
    assert result["articles"][0]["handed_over_quantity"] == 1
    assert result["articles"][1]["handed_over_quantity"] is None
    assert result["digital_license_state"] == "DRAFT_READY"

    other, _, _, _, other_order = fixture(factory, shipping_tenant="other:site")
    other_order["createdDate"] = order["createdDate"]
    result = read(other).json()
    assert result["packages"][0]["handed_over_at"] is None
    assert result["articles"][0]["handed_over_quantity"] is None


def test_shipping_projects_distinct_addresses_and_standalone_invoice_only_for_verified_contact():
    client, _, invoices, _, order = fixture()
    order["shippingInfo"] = {"shippingAddress": {
        "firstName": "Test", "lastName": "Empfänger", "addressLine1": "Lieferweg 3",
        "postalCode": "4020", "city": "Linz", "country": "AT",
    }}
    order["billingInfo"] = {
        "contactDetails": {"company": "Test GmbH"},
        "address": {"addressLine1": "Rechnungsweg 9", "postalCode": "1010", "city": "Wien", "country": "AT"},
    }
    invoices.list_invoice_summaries.return_value = []
    data = read(client, dict(REQUEST, shipping=True)).json()["shipment"]
    assert "Lieferweg 3" in data["delivery"]
    assert "Rechnungsweg 9" in data["billing"]
    assert read(client).json()["shipment"] is None

    invoice = InvoiceSummary(id="123", invoiceNumber="RE-123456", contact_name="Test GmbH")
    invoices.search_by_invoice_number.return_value = [invoice]
    invoices.fetch_invoice_by_id.return_value = {
        "id": "123", "invoiceNumber": "RE-123456", "contact": {"id": "42"},
        "address": "Test GmbH\nRechnungsweg 9\n1010 Wien",
        "deliveryAddress": "Test Empfänger\nLieferweg 3\n4020 Linz",
    }
    invoices.fetch_invoice_positions.return_value = [{"name": "Heft", "quantity": 2}]
    request = dict(REQUEST, kind="invoice", number="RE-123456", shipping=True)
    invoices.contact_has_email.return_value = False
    assert read(client, request).status_code == 409
    invoices.contact_has_email.return_value = True
    result = read(client, request).json()
    assert result["shipment"]["invoice_id"] == "123"
    assert result["articles"][0]["quantity"] == 2
    assert "Lieferweg 3" in result["shipment"]["delivery"]
    assert "Rechnungsweg 9" in result["shipment"]["billing"]


def test_shipping_documents_use_exact_invoice_and_render_delivery_without_internal_summary():
    import fitz

    client, _, invoices, _, _ = fixture()
    headers = {"Authorization": f"Bearer {TOKEN}"}
    path = "/api/v1/copilot/shipment-document"
    invoices.fetch_invoice_by_id.return_value = {"invoiceNumber": "RE-123456"}
    payload = {"kind": "invoice", "invoice_id": "123", "invoice_number": "RE-111111"}
    assert client.post(path, headers=headers, json=payload).status_code == 409
    invoices.get_invoice_pdf.assert_not_called()
    invoices.get_invoice_pdf.return_value = b"%PDF-1.7"
    assert client.post(path, headers=headers, json=dict(payload, invoice_number="RE-123456")).content == b"%PDF-1.7"
    data = {
        "kind": "delivery", "order_number": "22058", "invoice_number": "RE-123456",
        "address_lines": ["Test Empfänger", "Lieferweg 3", "4020 Linz"],
        "products": [{"quantity": "2", "name": "Bier-Polka", "sku": "DEMO-1"}],
        "summary": "Interne Notiz",
    }
    response = client.post(path, headers=headers, json=data)
    assert response.status_code == 200
    with fitz.open(stream=response.content, filetype="pdf") as doc:
        text = doc[0].get_text()
    assert "Bier-Polka" in text and "Lieferweg 3" in text and "RE-123456" in text
    assert "Interne Notiz" not in text


def test_invoice_attachment_requires_exact_file_contact_and_order():
    from hashlib import sha256

    client, _, invoices, _, _ = fixture()
    raw = {"id": "123", "invoiceNumber": "RE-4711", "status": 200,
           "customerInternalNote": "00123", "contact": {"id": "42"}}
    invoices.search_by_invoice_number.return_value = [InvoiceSummary.from_api_object(raw)]
    invoices.fetch_invoice_by_id.return_value = raw
    invoices.contact_has_email.return_value = True
    pdf = b"%PDF-1.7 synthetic invoice"
    invoices.get_invoice_pdf.return_value = pdf
    request = dict(REQUEST, kind="invoice", number="RE-4711", invoice_pdf_sha256=sha256(pdf).hexdigest())
    assert read(client, request).json()["invoice_attachment_verified"]
    invoices.contact_has_email.assert_called_with("42", REQUEST["sender"])
    assert not read(client, dict(request, invoice_pdf_sha256="0" * 64)).json()["invoice_attachment_verified"]
    invoices.contact_has_email.return_value = False
    assert not read(client, request).json()["invoice_attachment_verified"]
    invoices.contact_has_email.return_value = True
    invoices.get_invoice_pdf.side_effect = RuntimeError("offline")
    partial = read(client, request).json()
    assert partial["payment_status"] == "PAID" and not partial["invoice_attachment_verified"]
