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
    app.include_router(copilot_coupon.build_copilot_coupon_router(
        token="t" * 32, api_key="synthetic", site_id="site-test",
    ))
    client = TestClient(app)
    path = "/api/v1/copilot/coupon"
    data = {"name": "Test", "code": "XW123456ABCDEF", "discount_type": "percent", "value": 10,
            "days": 14, "usage_limit": 1}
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
    assert client.post(path, json={**data, "discount_type": "free_shipping", "value": 0}, headers=headers).status_code == 200
    assert calls[-1][2]["specification"]["freeShipping"] is True
    assert "scope" not in calls[-1][2]["specification"]
