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
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from xw_office.models.digital_license_fulfillment import DigitalLicenseFulfillment
from xw_office.models.plc_shipment import PlcTrackingEvent
from xw_office.repositories.order_mail import OrderMailRepository
from xw_office.repositories.customer_aftercare import CustomerAftercareItemInput, CustomerAftercareRepository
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
    handed_over_quantity: int | None = None


class CasePackage(BaseModel):
    id: str
    recorded_at: str | None
    tracking_number: str | None
    tracking_url: str | None
    carrier: str | None
    handed_over_at: str | None = None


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
    redelivery_address: list[str] = Field(default_factory=list)
    digital_license_state: str | None = None


class RedeliveryRequest(CaseReadRequest):
    order_id: str = Field(min_length=1, max_length=64)
    article_id: str = Field(min_length=1, max_length=128)
    quantity: int = Field(strict=True, ge=1, le=500)
    address: list[str] = Field(min_length=3, max_length=8)
    reason: str = Field(min_length=3, max_length=500)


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


def _read_post_acceptance(session: Session, package: CasePackage, order_created: object) -> str | None:
    # Post master data EventReasonList, ANA = acceptance, specific physical acceptance reasons.
    # AVI (pre-advice) and later scans do not establish the original handover time.
    if not package.tracking_url or not package.tracking_number:
        return None
    created = _local_time(order_created)
    if created is None:
        return None
    local_created = datetime.fromisoformat(created).replace(tzinfo=None)
    event_time = session.scalar(select(PlcTrackingEvent.occurred_at).where(
        PlcTrackingEvent.tracking_code == package.tracking_number,
        PlcTrackingEvent.event_type == "ANA",
        PlcTrackingEvent.event_reason.in_(("AAO", "AAQ", "AO", "AP", "AQS", "LA", "PT")),
        PlcTrackingEvent.occurred_at >= local_created,
    ).order_by(PlcTrackingEvent.occurred_at).limit(1))
    if event_time is None:
        return None
    local = event_time.replace(tzinfo=ZoneInfo("Europe/Vienna"))
    if local.utcoffset() != local.replace(fold=1).utcoffset():
        # Source stores a local wall clock. During the DST overlap the offset is unknown.
        return event_time.isoformat()
    return local.isoformat()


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
    aftercare: CustomerAftercareRepository | None = None, redelivery_token: str = "",
    session_factory: sessionmaker[Session] | None = None,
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
        packages = [_package(row) for row in fulfillments or []]
        license_state = None
        articles = _articles(order, fulfillments)
        if session_factory is not None:
            try:
                with session_factory() as session:
                    for package in packages:
                        package.handed_over_at = _read_post_acceptance(session, package, order.get("createdDate"))
                    accepted_items: dict[str, int] = {}
                    for package, fulfillment in zip(packages, fulfillments or [], strict=True):
                        if package.handed_over_at:
                            for line in fulfillment.get("lineItems") or []:
                                if isinstance(line, dict) and type(line.get("quantity")) is int and line["quantity"] > 0:
                                    identity = str(line.get("id") or "")
                                    accepted_items[identity] = accepted_items.get(identity, 0) + line["quantity"]
                    for article in articles:
                        accepted = accepted_items.get(article.id)
                        if (not article.digital and accepted is not None and article.fulfilled_quantity is not None
                                and accepted <= article.fulfilled_quantity):
                            article.handed_over_quantity = accepted
                    if any(item.digital for item in articles):
                        query = select(DigitalLicenseFulfillment.state).where(
                            DigitalLicenseFulfillment.invoice_id == invoice.id if invoice else
                            DigitalLicenseFulfillment.order_reference == order_number
                        )
                        states = session.scalars(query.limit(2)).all()
                        license_state = states[0] if len(states) == 1 else None
            except SQLAlchemyError:
                pass  # The independently verified order remains usable.
        return CaseResult(
            state="matched", order_id=order_id, order_number=order_number,
            order_url=wix.verified_order_dashboard_url(order_id), retrieved_at=datetime.now(timezone.utc),
            payment_status=order.get("paymentStatus"), fulfillment_status=order.get("fulfillmentStatus"),
            articles=articles, packages=packages, digital_license_state=license_state,
            fulfillment_data_available=fulfillments is not None,
            redelivery_address=wix.best_address_lines_from_order(order)
                if aftercare is not None and len(redelivery_token) >= 32 else [],
            invoice=CaseInvoice(id=invoice.id, number=invoice.invoice_number, status=invoice.status_label(),
                                url=sevdesk_invoice_url(invoice_base_url, invoice.id, edit=invoice.status_code == 100))
                    if invoice else None,
        )

    @router.post("/api/v1/copilot/redelivery")
    def create_redelivery(payload: RedeliveryRequest, authorization: str = Header(default="")) -> dict[str, str]:
        if aftercare is None or len(redelivery_token) < 32 or redelivery_token == token:
            raise HTTPException(503, "Nachlieferungen sind deaktiviert.")
        if not secrets.compare_digest(authorization.encode(), f"Bearer {redelivery_token}".encode()):
            raise HTTPException(401, "Nachlieferung nicht autorisiert.")
        case = read_case(payload, f"Bearer {token}")
        if case.state != "matched" or case.order_id != payload.order_id or not case.order_number:
            raise HTTPException(409, "Bestellung konnte nicht erneut bestätigt werden.")
        article = next((item for item in case.articles if item.id == payload.article_id), None)
        address = [line.strip() for line in payload.address]
        if (article is None or article.digital or payload.quantity > article.quantity
                or not all(0 < len(line) <= 200 and "\n" not in line and "\r" not in line for line in address)
                or not payload.reason.strip()):
            raise HTTPException(422, "Position, Menge, Lieferadresse oder Grund ungültig.")
        try:
            correction = aftercare.create_copilot_redelivery(
                message_key=payload.message_key, order_id=case.order_id, order_number=case.order_number,
                customer_email=payload.sender, address_lines=address,
                item=CustomerAftercareItemInput(
                    role="MISSING_TO_SEND", sku=article.sku, name=article.title, quantity=payload.quantity,
                    source_kind="wix_order_line", source_item_id=article.id, origin_order_number=case.order_number,
                ), note=payload.reason.strip(),
            )
        except ValueError:
            raise HTTPException(409, "Für diese Mail besteht eine andere Lieferkorrektur.") from None
        return {"case_id": str(correction.id), "status": "created", "dispatch_id": correction.dispatch_id}

    return router
