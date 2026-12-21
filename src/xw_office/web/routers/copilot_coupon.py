"""Server-to-server creation of one Wix discount coupon for CoPilot."""
from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

import httpx
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator


class CouponIntent(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    code: str = Field(pattern=r"^XW[A-F0-9]{12}$")
    name: str = Field(min_length=1, max_length=50)
    discount_type: Literal["money_off", "percent", "free_shipping"]
    value: float = Field(ge=0, le=10000, allow_inf_nan=False)
    days: int = Field(ge=1, le=365)
    usage_limit: int = Field(ge=1, le=100)

    @model_validator(mode="after")
    def valid_discount(self) -> CouponIntent:
        if self.discount_type == "free_shipping":
            if self.value != 0:
                raise ValueError("Invalid free shipping value")
        elif self.value <= 0 or (self.discount_type == "percent" and self.value > 100):
            raise ValueError("Invalid discount value")
        return self


def build_copilot_coupon_router(*, token: str, api_key: str, site_id: str) -> APIRouter:
    router = APIRouter(prefix="/api/v1/copilot/coupon", tags=["copilot-coupon"])

    def authorize(authorization: str) -> None:
        if len(token) < 32 or not secrets.compare_digest(authorization, f"Bearer {token}"):
            raise HTTPException(401, "Unauthorized")
        if not api_key or not site_id:
            raise HTTPException(503, "Wix coupon credentials unavailable")

    @router.get("")
    def capability(authorization: str = Header(default="")) -> dict[str, bool]:
        authorize(authorization)
        # Read-only permission probe using a random, synthetic coupon code.
        try:
            response = httpx.post(
                "https://www.wixapis.com/stores/v2/coupons/query",
                headers={"Authorization": api_key, "wix-site-id": site_id},
                json={"query": {"filter": json.dumps({"specification.code": {"$eq": secrets.token_hex(10)}}),
                                "paging": {"limit": 1}}}, timeout=15,
            )
            return {"available": response.is_success and isinstance(response.json().get("coupons", []), list)}
        except (httpx.HTTPError, ValueError, AttributeError):
            return {"available": False}

    @router.post("")
    def create_coupon(intent: CouponIntent, authorization: str = Header(default="")) -> dict[str, str]:
        authorize(authorization)
        now = datetime.now(timezone.utc)
        specification: dict[str, Any] = {
            "name": intent.name, "code": intent.code, "active": True,
            "startTime": str(int(now.timestamp() * 1000)),
            "expirationTime": str(int((now + timedelta(days=intent.days)).timestamp() * 1000)),
            "usageLimit": intent.usage_limit, "limitedToOneItem": False,
            "appliesToSubscriptions": False,
        }
        if intent.discount_type == "free_shipping":
            specification["freeShipping"] = True
        else:
            specification["scope"] = {"namespace": "stores"}
            field = "percentOffRate" if intent.discount_type == "percent" else "moneyOffAmount"
            specification[field] = intent.value
        try:
            response = httpx.post(
                "https://www.wixapis.com/stores/v2/coupons",
                headers={"Authorization": api_key, "wix-site-id": site_id},
                json={"specification": specification}, timeout=30,
            )
            # Clear provider rejections are safe to retry. An ambiguous response is not.
            if response.status_code in {400, 401, 403, 404, 422, 429}:
                raise HTTPException(422, "Wix rejected coupon creation")
            response.raise_for_status()
            coupon_id = response.json().get("id")
            if not isinstance(coupon_id, str) or not coupon_id:
                raise ValueError("Missing coupon ID")
        except (httpx.HTTPError, ValueError, AttributeError) as exc:
            raise HTTPException(502, "Wix coupon outcome unconfirmed") from exc
        return {"coupon_code": intent.code}

    return router
