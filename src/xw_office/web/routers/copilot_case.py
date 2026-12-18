"""Read-only field projection for the authenticated Flow CoPilot service."""
from __future__ import annotations

from datetime import datetime, timezone
import re
import secrets
from typing import Any, Literal
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.exc import SQLAlchemyError

from xw_office.repositories.order_mail import OrderMailRepository
from xw_office.services.invoice_processing.order_mail import normalize_invoice_number
from xw_office.services.sevdesk.invoice_client import InvoiceClient, InvoiceSummary, extract_wix_order_number
from xw_office.services.sevdesk.urls import sevdesk_invoice_url
from xw_office.services.wix.client import WixOrdersClient


class CaseReadRequest(BaseModel):
    mailbox: str = Field(min_length=3, max_length=254)
    message_key: str = Field(pattern=r"^[0-9a-f]{64}$")
    sender: str = Field(min_length=3, max_length=254)
    kind: Literal["order", "invoice"]
    number: str = Field(min_length=3, max_length=40)


class CaseArticle(BaseModel):
    id: str
    title: str
    sku: str
    variant: str
    quantity: int
    digital: bool
    fulfilled_quantity: int | None = None
    open_quantity: int | None = None


class CasePackage(BaseModel):
    id: str
    recorded_at: str | None
    tracking_number: str | None
    tracking_url: str | None
    carrier: str | None


class CaseInvoice(BaseModel):
    id: str
    number: str
    status: str
    url: str


class CaseResult(BaseModel):
    state: Literal["matched", "missing", "conflict", "unavailable"]
    order_id: str | None = None
    order_number: str | None = None
    order_url: str | None = None
    retrieved_at: datetime | None = None
    payment_status: str | None = None
    fulfillment_status: str | None = None
    articles: list[CaseArticle] = Field(default_factory=list)
    packages: list[CasePackage] = Field(default_factory=list)
    fulfillment_data_available: bool = False
    invoice: CaseInvoice | None = None


def _object(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _local_time(value: object) -> str | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed.astimezone(ZoneInfo("Europe/Vienna")).isoformat() if parsed.tzinfo else None
    except ValueError:
        return None


def _package(raw: dict[str, Any]) -> CasePackage:
    tracking = _object(raw.get("trackingInfo"))
    code = str(tracking.get("trackingNumber") or "").strip()
    carrier = str(tracking.get("shippingProvider") or "").strip()
    post = carrier.casefold() in {"österreichische post", "austrian post", "post.at", "post at"}
    return CasePackage(
        id=str(raw.get("id") or ""), recorded_at=_local_time(raw.get("createdDate")),
        tracking_number=code or None, carrier=carrier or None,
        tracking_url=f"https://www.post.at/v2/tnt/sendungssuche?snr={quote(code, safe='')}" if post and code else None,
    )


def _articles(order: dict[str, Any], fulfillments: list[dict[str, Any]] | None) -> list[CaseArticle]:
    quantities: dict[str, int] = {}
    if fulfillments is not None:
        for fulfillment in fulfillments:
            for item in fulfillment.get("lineItems") or []:
                if not isinstance(item, dict) or type(item.get("quantity")) is not int or item["quantity"] < 1:
                    fulfillments = None
                    break
                identity = str(item.get("id") or "")
                quantities[identity] = quantities.get(identity, 0) + item["quantity"]
    result = []
    for raw in order.get("lineItems") or []:
        if not isinstance(raw, dict) or type(raw.get("quantity")) is not int or raw["quantity"] < 1:
            continue
        identity = str(raw.get("id") or "")
        if not identity:
            continue
        quantity = raw["quantity"]
        digital = WixOrdersClient.line_item_is_digital(raw)
        fulfilled: int | None = quantities.get(identity, 0)
        if digital or fulfillments is None or fulfilled > quantity or (
            order.get("fulfillmentStatus") == "FULFILLED" and fulfilled != quantity
        ):
            fulfilled = None
        result.append(CaseArticle(
            id=identity, title=str(_object(raw.get("productName")).get("original") or "Artikel"),
            sku=str(_object(raw.get("physicalProperties")).get("sku") or raw.get("sku") or ""),
            variant=" · ".join(str(_object(line.get("plainText")).get("original") or "")
                               for line in raw.get("descriptionLines") or [] if isinstance(line, dict)).strip(" ·"),
            quantity=quantity, digital=digital, fulfilled_quantity=fulfilled,
            open_quantity=quantity - fulfilled if fulfilled is not None else None,
        ))
    return result


def build_copilot_case_router(
    wix: WixOrdersClient, invoices: InvoiceClient, repo: OrderMailRepository | None,
    *, token: str, mailbox: str, invoice_base_url: str,
) -> APIRouter:
    router = APIRouter()

    @router.post("/api/v1/copilot/case", response_model=CaseResult)
    def read_case(payload: CaseReadRequest, authorization: str = Header(default="")) -> CaseResult:
        if len(token) < 32 or repo is None or not mailbox:
            raise HTTPException(503, "Fallabgleich ist nicht eingerichtet.")
        if not secrets.compare_digest(authorization.encode(), f"Bearer {token}".encode()):
            raise HTTPException(401, "Fallabgleich nicht autorisiert.")
        if payload.mailbox.strip().casefold() != mailbox.casefold():
            raise HTTPException(403, "Postfach nicht freigegeben.")
        invoice: InvoiceSummary | None = None
        order_number = payload.number.strip().lstrip("#")
        try:
            if payload.kind == "invoice":
                invoice_number = normalize_invoice_number(payload.number)
                matches = [item for item in invoices.search_by_invoice_number(payload.number)
                           if normalize_invoice_number(item.invoice_number) == invoice_number and item.id]
                if len({item.id for item in matches}) != 1:
                    return CaseResult(state="conflict" if matches else "missing")
                invoice = matches[0]
                order_number = extract_wix_order_number(invoice.order_reference or invoice.sevdesk_reference) or ""
            if not re.fullmatch(r"[0-9]{4,12}", order_number):
                return CaseResult(state="missing")
            assignment = repo.assignment_status(mailbox, payload.message_key)
            if assignment and assignment[0] != order_number:
                return CaseResult(state="conflict")
            orders = wix.search_exact_orders(order_number)
            if len(orders) != 1:
                return CaseResult(state="conflict" if orders else "missing")
            order = orders[0]
            if str(order.get("number")) != order_number or not order.get("id"):
                return CaseResult(state="conflict")
            buyer_email = str(_object(order.get("buyerInfo")).get("email") or "").strip().casefold()
            if not buyer_email or buyer_email != payload.sender.strip().casefold():
                return CaseResult(state="conflict")
            order_id = str(order["id"])
        except (httpx.HTTPError, ValueError, RuntimeError, SQLAlchemyError):
            return CaseResult(state="unavailable")
        try:
            fulfillments = wix.read_order_fulfillments(order_id)
        except (httpx.HTTPError, ValueError, RuntimeError):
            fulfillments = None
        return CaseResult(
            state="matched", order_id=order_id, order_number=order_number,
            order_url=wix.verified_order_dashboard_url(order_id), retrieved_at=datetime.now(timezone.utc),
            payment_status=order.get("paymentStatus"), fulfillment_status=order.get("fulfillmentStatus"),
            articles=_articles(order, fulfillments), packages=[_package(row) for row in fulfillments or []],
            fulfillment_data_available=fulfillments is not None,
            invoice=CaseInvoice(id=invoice.id, number=invoice.invoice_number, status=invoice.status_label(),
                                url=sevdesk_invoice_url(invoice_base_url, invoice.id, edit=invoice.status_code == 100))
                    if invoice else None,
        )

    return router
