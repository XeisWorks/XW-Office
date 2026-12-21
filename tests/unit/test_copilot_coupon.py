import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from xw_office.web.routers import copilot_coupon


def test_coupon_wix_specification_and_confirmation(monkeypatch):
    calls = []

    def create(url, *, headers, json, timeout):
        calls.append((url, headers, json))
        return httpx.Response(200, json={"id": "synthetic-id"}, request=httpx.Request("POST", url))

    monkeypatch.setattr(copilot_coupon.httpx, "post", create)
    app = FastAPI()
    app.include_router(
        copilot_coupon.build_copilot_coupon_router(
            token="t" * 32,
            api_key="synthetic",
            site_id="site-test",
        )
    )
    client = TestClient(app)
    path = "/api/v1/copilot/coupon"
    data = {
        "name": "Test",
        "code": "XW123456ABCDEF",
        "discount_type": "percent",
        "value": 10,
        "days": 14,
        "usage_limit": 1,
    }
    assert client.post(path, json=data).status_code == 401
    headers = {"Authorization": "Bearer " + "t" * 32}
    assert client.post(path, json={**data, "value": 101}, headers=headers).status_code == 422
    assert calls == []
    assert client.post(path, json=data, headers=headers).json() == {"coupon_code": data["code"]}
    url, auth, payload = calls[0]
    assert url == "https://www.wixapis.com/stores/v2/coupons"
    assert auth["wix-site-id"] == "site-test"
    spec = payload["specification"]
    assert spec["percentOffRate"] == 10 and spec["scope"] == {"namespace": "stores"}
    assert spec["usageLimit"] == 1 and spec["active"] is True
    assert int(spec["expirationTime"]) - int(spec["startTime"]) == 14 * 86400000
    assert "moneyOffAmount" not in spec
    assert (
        client.post(
            path, json={**data, "discount_type": "free_shipping", "value": 0}, headers=headers
        ).status_code
        == 200
    )
    assert calls[-1][2]["specification"]["freeShipping"] is True
    assert "scope" not in calls[-1][2]["specification"]


def test_minimum_and_product_scope_are_exclusive(monkeypatch):
    product_id = "12345678-1234-1234-1234-123456789abc"
    calls = []

    def create(url, *, headers, json, timeout):
        calls.append(json["specification"])
        return httpx.Response(200, json={"id": "synthetic-id"}, request=httpx.Request("POST", url))

    monkeypatch.setattr(copilot_coupon.httpx, "post", create)
    app = FastAPI()
    app.include_router(
        copilot_coupon.build_copilot_coupon_router(
            token="t" * 32,
            api_key="synthetic",
            site_id="site-test",
            read_product=lambda identity: {
                "id": identity,
                "visible": True,
                "name": "Test-Notenset",
            },
        )
    )
    client = TestClient(app)
    path = "/api/v1/copilot/coupon"
    headers = {"Authorization": "Bearer " + "t" * 32}
    data = {
        "name": "Mengenrabatt Test",
        "code": "XW-BLECH-123ABCD",
        "discount_type": "percent",
        "value": 10,
        "days": 14,
        "usage_limit": 1,
    }
    assert (
        client.post(path, json={**data, "minimum_subtotal": 155.40}, headers=headers).status_code
        == 200
    )
    assert calls[-1]["minimumSubtotal"] == 155.40
    assert "scope" not in calls[-1]
    result = client.post(path, json={**data, "product_id": product_id}, headers=headers)
    assert result.json() == {"coupon_code": data["code"], "product_title": "Test-Notenset"}
    assert calls[-1]["scope"] == {
        "namespace": "stores",
        "group": {"name": "product", "entityId": product_id},
    }
    assert "minimumSubtotal" not in calls[-1]
    assert (
        client.post(
            path, json={**data, "product_id": product_id, "minimum_subtotal": 1}, headers=headers
        ).status_code
        == 422
    )
    assert (
        client.post(path, json={**data, "minimum_subtotal": 0}, headers=headers).status_code == 422
    )
    assert (
        client.post(
            path,
            json={**data, "discount_type": "free_shipping", "value": 0, "product_id": product_id},
            headers=headers,
        ).status_code
        == 422
    )
    assert (
        client.post(
            path,
            json={**data, "discount_type": "free_shipping", "value": 0, "minimum_subtotal": 100},
            headers=headers,
        ).status_code
        == 200
    )
    assert "scope" not in calls[-1] and calls[-1]["minimumSubtotal"] == 100
    assert len(calls) == 3
