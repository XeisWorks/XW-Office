"""Read-only field projection for the authenticated Flow CoPilot service."""
from __future__ import annotations

from datetime import datetime, timezone
import re
import secrets
import uuid
from hashlib import sha256
from collections.abc import Callable
from typing import Annotated, Any, Literal, TypedDict
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, Header, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from xw_office.models.digital_license_fulfillment import DigitalLicenseFulfillment
from xw_office.core.exceptions import SevdeskApiError
from xw_office.models.plc_shipment import PlcTrackingEvent
from xw_office.repositories.order_mail import OrderMailRepository
from xw_office.repositories.product_hub import ProductFilter, ProductHubRepository
from xw_office.repositories.invoice_search_index import InvoiceSearchIndexRepository
from xw_office.repositories.customer_aftercare import CustomerAftercareItemInput, CustomerAftercareRepository
from xw_office.services.invoice_processing.order_mail import normalize_invoice_number
from xw_office.services.sevdesk.invoice_client import InvoiceClient, InvoiceSummary, extract_wix_order_number
from xw_office.services.sevdesk.urls import sevdesk_invoice_url
from xw_office.services.sendungen.service import OffeneSendungenService, SendungProductLine
from xw_office.services.wix.client import WixOrdersClient
from xw_office.services.product_hub.provider_links import provider_links
from xw_office.services.product_hub.copilot_search import (
    search_product_variants, search_wix_product_links, wix_product_link, wix_variant_links,
)


class CaseReadRequest(BaseModel):
    mailbox: str = Field(min_length=3, max_length=254)
    message_key: str = Field(pattern=r"^[0-9a-f]{64}$")
    sender: str = Field(min_length=3, max_length=254)
    kind: Literal["order", "invoice"]
    number: str = Field(min_length=3, max_length=40)
    shipping: bool = False
    invoice_pdf_sha256: str | None = Field(default=None, pattern=r'^[a-f0-9]{64}$')


class CaseArticle(BaseModel):
    id: str
    title: str
    sku: str
    variant: str
    product_id: str = ""
    variant_id: str = ""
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


class ShipmentFacts(BaseModel):
    delivery: list[str] = Field(default_factory=list)
    billing: list[str] = Field(default_factory=list)
    invoice_date: str = ""
    invoice_status: str = ""
    invoice_id: str = ""
    invoice_number: str = ""
    customer: str = ""


class ShipmentDocument(BaseModel):
    kind: Literal["invoice", "delivery"]
    invoice_id: str = Field(default="", max_length=80)
    invoice_number: str = Field(default="", max_length=120)
    order_number: str = Field(default="", max_length=80)
    address_lines: list[str] = Field(default_factory=list, max_length=8)
    products: list[SendungProductLine] = Field(default_factory=list, max_length=50)
    short_note: str = Field(default="", max_length=1000)


class CaseResult(BaseModel):
    shipment: ShipmentFacts | None = None
    state: Literal["matched", "missing", "conflict", "unavailable"]
    order_id: str | None = None
    order_number: str | None = None
    order_url: str | None = None
    order_created_at: str | None = None
    retrieved_at: datetime | None = None
    payment_status: str | None = None
    fulfillment_status: str | None = None
    articles: list[CaseArticle] = Field(default_factory=list)
    packages: list[CasePackage] = Field(default_factory=list)
    fulfillment_data_available: bool = False
    invoice: CaseInvoice | None = None
    invoice_attachment_verified: bool = False
    redelivery_address: list[str] = Field(default_factory=list)
    digital_license_state: str | None = None


class RedeliveryRequest(CaseReadRequest):
    wait_for_next_order: bool = False
    order_id: str = Field(min_length=1, max_length=64)
    article_id: str = Field(min_length=1, max_length=128)
    quantity: int = Field(strict=True, ge=1, le=500)
    address: list[str] = Field(min_length=3, max_length=8)
    reason: str = Field(min_length=3, max_length=500)


class ProductSearch(BaseModel):
    selected_id: uuid.UUID | Annotated[str, Field(pattern=(
        r"^wix:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
        r"(?::[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})?$"
    ))] | None = None
    query: str = Field(min_length=2, max_length=160)
    instrument: str | None = Field(default=None, max_length=80)
    transposition: str | None = Field(default=None, max_length=20)
    voice: int | None = Field(default=None, ge=1, le=99)
    format: Literal["print", "download"] | None = None


def _invoice_for_order(invoices: InvoiceClient, number: str,
                       session_factory: sessionmaker[Session] | None) -> InvoiceSummary | None:
    """Use index candidates, then re-read the exact invoice from sevDesk."""
    candidates: list[InvoiceSummary] = []
    if session_factory is not None:
        for row in InvoiceSearchIndexRepository(session_factory).search([number], limit=40):
            try:
                cached = InvoiceSummary.model_validate_json(row.payload_json)
            except ValueError:
                continue
            if extract_wix_order_number(cached.order_reference or cached.sevdesk_reference) == number:
                candidates.append(cached)
    if not candidates:
        candidates = [invoice for invoice in invoices.list_invoice_summaries(limit=100)
                      if extract_wix_order_number(invoice.order_reference or invoice.sevdesk_reference) == number]
    ids = {invoice.id for invoice in candidates if invoice.id}
    if len(ids) != 1:
        return None
    result = InvoiceSummary.from_api_object(invoices.fetch_invoice_by_id(next(iter(ids))))
    return result if extract_wix_order_number(result.order_reference or result.sevdesk_reference) == number else None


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


def _read_post_acceptance(session: Session, package: CasePackage, order_created: object, *, tenant: str = "") -> str | None:
    # Post master data EventReasonList, ANA = acceptance, specific physical acceptance reasons.
    # AVI (pre-advice) and later scans do not establish the original handover time.
    if not package.tracking_url or not package.tracking_number:
        return None
    created = _local_time(order_created)
    if created is None:
        return None
    local_created = datetime.fromisoformat(created).replace(tzinfo=None)
    event_time = session.scalar(select(PlcTrackingEvent.occurred_at).where(
        PlcTrackingEvent.mode == "LIVE",
        PlcTrackingEvent.tenant == tenant,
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


def _catalog_identifier(value: object) -> str:
    return value.strip() if isinstance(value, str) and len(value) <= 128 else ""


def _unique_identifier(*values: object) -> str:
    candidates = {_catalog_identifier(value) for value in values} - {""}
    return next(iter(candidates)) if len(candidates) == 1 else ""


class _ArticleIdentity(TypedDict):
    product_id: str
    variant_id: str
    sku: str


def _article_identity(raw: dict[str, Any]) -> _ArticleIdentity:
    reference = _object(raw.get("catalogReference"))
    options = _object(reference.get("options"))
    legacy = _object(reference.get("catalogItemOptions"))
    return {
        "product_id": _unique_identifier(
            reference.get("catalogItemId"), reference.get("catalogProductId"), reference.get("productId"),
        ),
        "variant_id": _unique_identifier(options.get("variantId"), legacy.get("variantId")),
        "sku": _unique_identifier(
            _object(raw.get("physicalProperties")).get("sku"), legacy.get("sku"), raw.get("sku"),
        ),
    }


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
            **_article_identity(raw),
            variant=" · ".join(str(_object(line.get("plainText")).get("original") or "")
                               for line in raw.get("descriptionLines") or [] if isinstance(line, dict)).strip(" ·"),
            quantity=quantity, digital=digital, fulfilled_quantity=fulfilled,
            open_quantity=quantity - fulfilled if fulfilled is not None else None,
        ))
    return result


def _order_quantities(order: dict[str, Any]) -> dict[str, int]:
    ordered: dict[str, int] = {}
    for line in order.get("lineItems") or []:
        if not isinstance(line, dict) or not line.get("id"):
            raise ValueError("Invalid Wix order line")
        identity = str(line["id"])
        quantity = line.get("quantity")
        if type(quantity) is not int or quantity < 1:
            raise ValueError("Invalid Wix order quantity")
        if identity in ordered:
            raise ValueError("Invalid or duplicated Wix order line")
        ordered[identity] = quantity
    return ordered


def _assign_handovers(
    session: Session, packages: list[CasePackage], fulfillments: list[dict[str, Any]], articles: list[CaseArticle],
    *, order_created: object, tenant: str,
) -> None:
    for package in packages:
        package.handed_over_at = _read_post_acceptance(session, package, order_created, tenant=tenant)
    tracking = [package.tracking_number for package in packages if package.handed_over_at]
    if len(tracking) != len(set(tracking)):
        for package in packages:
            package.handed_over_at = None
        return
    accepted = _accepted_quantities(packages, fulfillments)
    for article in articles:
        quantity = accepted.get(article.id)
        if quantity and article.fulfilled_quantity and quantity <= article.fulfilled_quantity:
            article.handed_over_quantity = quantity


def _accepted_quantities(packages: list[CasePackage], fulfillments: list[dict[str, Any]]) -> dict[str, int]:
    accepted: dict[str, int] = {}
    for package, fulfillment in zip(packages, fulfillments, strict=True):
        if not package.handed_over_at:
            continue
        for line in fulfillment["lineItems"]:
            identity = str(line["id"])
            accepted[identity] = accepted.get(identity, 0) + line["quantity"]
    return accepted


def _validate_fulfillments(order: dict[str, Any], fulfillments: list[dict[str, Any]]) -> None:
    ordered = _order_quantities(order)
    seen: set[str] = set()
    quantities: dict[str, int] = {}
    for fulfillment in fulfillments:
        identity = str(fulfillment.get("id") or "")
        lines = fulfillment.get("lineItems")
        if not identity or identity in seen or not isinstance(lines, list):
            raise ValueError("Invalid or duplicated Wix fulfillment")
        seen.add(identity)
        for line in lines:
            if not isinstance(line, dict):
                raise ValueError("Invalid Wix fulfillment line")
            line_id = str(line.get("id") or "")
            quantity = line.get("quantity")
            if line_id not in ordered or type(quantity) is not int or quantity < 1:
                raise ValueError("Unknown Wix fulfillment line or invalid quantity")
            quantities[line_id] = quantities.get(line_id, 0) + quantity
            if quantities[line_id] > ordered[line_id]:
                raise ValueError("Wix fulfillment quantity exceeds order quantity")


def _invoice_attachment_verified(
    invoices: InvoiceClient, invoice: InvoiceSummary | None, order: dict[str, Any], payload: CaseReadRequest,
) -> bool:
    if not invoice or not payload.invoice_pdf_sha256:
        return False
    try:
        raw = invoices.fetch_invoice_by_id(invoice.id)
        current = InvoiceSummary.from_api_object(raw)
        if current.id != invoice.id or current.invoice_number != invoice.invoice_number:
            return False
        if current.status_code not in {200, 300, 1000}:
            return False
        if extract_wix_order_number(current.order_reference or current.sevdesk_reference) != str(order["number"]):
            return False
        contact = str(_object(raw.get("contact")).get("id") or "")
        if not contact or invoices.contact_has_email(contact, payload.sender) is not True:
            return False
        pdf = invoices.get_invoice_pdf(invoice.id)
        return bool(pdf.startswith(b"%PDF-") and len(pdf) <= 10 * 1024 * 1024
                    and secrets.compare_digest(sha256(pdf).hexdigest(), payload.invoice_pdf_sha256))
    except (httpx.HTTPError, ValueError, RuntimeError, SevdeskApiError):
        return False


def _shipment_facts(
    invoices: InvoiceClient, invoice: InvoiceSummary | None, order: dict[str, Any],
    *, sender: str,
) -> ShipmentFacts:
    facts = ShipmentFacts(
        delivery=WixOrdersClient.shipping_address_lines_from_order(order),
        billing=WixOrdersClient.billing_address_lines_from_order(order),
    )
    if not invoice:
        return facts
    raw = invoices.fetch_invoice_by_id(invoice.id)
    if normalize_invoice_number(str(raw.get("invoiceNumber") or "")) != normalize_invoice_number(invoice.invoice_number):
        raise HTTPException(409, "Rechnungsnummer hat sich geändert.")
    current = InvoiceSummary.from_api_object(raw)
    linked_order = extract_wix_order_number(current.order_reference or current.sevdesk_reference)
    if linked_order != str(order.get("number") or ""):
        raise HTTPException(409, "Rechnungsbezug hat sich geändert.")
    if not order:
        contact_id = str(_object(raw.get("contact")).get("id") or "")
        if not contact_id or invoices.contact_has_email(contact_id, sender) is not True:
            raise HTTPException(409, "Rechnungskontakt nicht bestätigt.")
    facts.customer = current.contact_name or invoice.contact_name
    facts.invoice_number = invoice.invoice_number
    facts.invoice_id = invoice.id
    facts.invoice_date = str(current.invoice_date or invoice.invoice_date or "")
    facts.invoice_status = current.status_label()
    billing = OffeneSendungenService._invoice_address_lines(raw, invoice, billing=True)
    if OffeneSendungenService._is_usable_address(billing):
        facts.billing = billing
    if not facts.delivery:
        delivery = OffeneSendungenService._invoice_address_lines(raw, invoice, delivery_only=True)
        if OffeneSendungenService._is_usable_address(delivery):
            facts.delivery = delivery
    return facts


def _valid_order(order: dict[str, Any], number: str) -> bool:
    if any(order.get(key) for key in ("demo", "test", "isTest", "testOrder", "isDemo")):
        return False
    return str(order.get("number")) == number and bool(order.get("id"))


def build_copilot_case_router(
    wix: WixOrdersClient, invoices: InvoiceClient, repo: OrderMailRepository | None,
    *, token: str, mailbox: str, invoice_base_url: str,
    aftercare: CustomerAftercareRepository | None = None, redelivery_token: str = "",
    session_factory: sessionmaker[Session] | None = None,
    products: ProductHubRepository | None = None, site_id: str = "", shipping_tenant: str = "",
    read_storefront: Callable[[str], dict[str, Any] | None] | None = None,
    search_storefront: Callable[[str], list[dict[str, Any]]] | None = None,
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
                if payload.shipping and invoice and not order_number:
                    standalone = _shipment_facts(invoices, invoice, {}, sender=payload.sender)
                    positions = invoices.fetch_invoice_positions(invoice.id)
                    lines = OffeneSendungenService._invoice_product_lines(positions)
                    return CaseResult(
                        state="matched", shipment=standalone, retrieved_at=datetime.now(timezone.utc),
                        articles=[CaseArticle(id=str(i), title=line.name, sku=line.sku, variant=line.note,
                                              quantity=int(line.quantity), digital=False)
                                  for i, line in enumerate(lines) if line.quantity.isdigit() and int(line.quantity) > 0],
                    )
                return CaseResult(state="missing")
            assignment = repo.assignment_status(mailbox, payload.message_key)
            if assignment and assignment[0] != order_number:
                return CaseResult(state="conflict")
            orders = wix.search_exact_orders(order_number)
            if len(orders) != 1:
                return CaseResult(state="conflict" if orders else "missing")
            order = orders[0]
            if not _valid_order(order, order_number):
                return CaseResult(state="conflict")
            buyer_email = str(_object(order.get("buyerInfo")).get("email") or "").strip().casefold()
            if not buyer_email or buyer_email != payload.sender.strip().casefold():
                return CaseResult(state="conflict")
            order_id = str(order["id"])
        except (httpx.HTTPError, ValueError, RuntimeError, SQLAlchemyError, SevdeskApiError):
            return CaseResult(state="unavailable")
        if invoice is None and (session_factory is not None or payload.shipping):
            try:
                invoice = _invoice_for_order(invoices, order_number, session_factory)
            except (httpx.HTTPError, ValueError, RuntimeError, SQLAlchemyError, SevdeskApiError):
                pass  # Wix order remains independently verified.
        try:
            fulfillments = wix.read_order_fulfillments(order_id)
            _validate_fulfillments(order, fulfillments)
        except (httpx.HTTPError, ValueError, RuntimeError):
            fulfillments = None
        packages = [_package(row) for row in fulfillments or []]
        license_state = None
        articles = _articles(order, fulfillments)
        if session_factory is not None:
            try:
                with session_factory() as session:
                    _assign_handovers(session, packages, fulfillments or [], articles,
                                      order_created=order.get("createdDate"), tenant=shipping_tenant)
                    if any(item.digital for item in articles):
                        query = select(DigitalLicenseFulfillment.state).where(
                            DigitalLicenseFulfillment.invoice_id == invoice.id if invoice else
                            DigitalLicenseFulfillment.order_reference == order_number
                        )
                        states = session.scalars(query.limit(2)).all()
                        license_state = states[0] if len(states) == 1 else None
            except SQLAlchemyError:
                pass  # The independently verified order remains usable.
        facts: ShipmentFacts | None = None
        if payload.shipping:
            try:
                facts = _shipment_facts(invoices, invoice, order, sender=payload.sender)
            except (httpx.HTTPError, ValueError, RuntimeError, SevdeskApiError):
                # The verified Wix address remains usable during a sevDesk outage.
                facts = _shipment_facts(invoices, None, order, sender=payload.sender)
        return CaseResult(
            state="matched", order_id=order_id, order_number=order_number, shipment=facts,
            invoice_attachment_verified=_invoice_attachment_verified(invoices, invoice, order, payload),
            order_created_at=_local_time(order.get("createdDate")),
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

    @router.post("/api/v1/copilot/shipment-document")
    def shipment_document(payload: ShipmentDocument, authorization: str = Header(default="")) -> Response:
        if len(token) < 32 or not secrets.compare_digest(authorization.encode(), f"Bearer {token}".encode()):
            raise HTTPException(401, "Dokumentabruf nicht autorisiert.")
        try:
            if payload.kind == "invoice":
                if not payload.invoice_id.isdigit() or not payload.invoice_number:
                    raise HTTPException(422, "Rechnungsbezug fehlt.")
                raw = invoices.fetch_invoice_by_id(payload.invoice_id)
                if str(raw.get("invoiceNumber") or "").casefold() != payload.invoice_number.casefold():
                    raise HTTPException(409, "Rechnungsnummer stimmt nicht überein.")
                data = invoices.get_invoice_pdf(payload.invoice_id)
            else:
                if not OffeneSendungenService._is_usable_address(payload.address_lines) or not payload.products:
                    raise HTTPException(422, "Lieferanschrift oder Produkt fehlt.")
                if any(not p.name.strip() or not p.quantity.isdigit() or int(p.quantity) <= 0
                       for p in payload.products):
                    raise HTTPException(422, "Positionen prüfen.")
                data = OffeneSendungenService.delivery_note_bytes(
                    order_number=payload.order_number, invoice_number=payload.invoice_number,
                    address_lines=payload.address_lines, products=payload.products, short_note=payload.short_note,
                )
        except (ValueError, RuntimeError, httpx.HTTPError, SevdeskApiError):
            raise HTTPException(502, "Dokument derzeit nicht verfügbar.") from None
        return Response(data, media_type="application/pdf", headers={"Cache-Control": "no-store"})

    @router.post("/api/v1/copilot/products/search")
    def search_products(payload: ProductSearch, authorization: str = Header(default="")) -> dict[str, Any]:
        if len(token) < 32 or products is None or read_storefront is None:
            raise HTTPException(503, "Produktsuche nicht eingerichtet.")
        if not secrets.compare_digest(authorization.encode(), f"Bearer {token}".encode()):
            raise HTTPException(401, "Produktsuche nicht autorisiert.")
        query = payload.query.strip()
        if len(query) < 2:
            return {"links": []}
        criteria = payload.model_dump(exclude={"query", "selected_id"}, exclude_none=True)
        if isinstance(payload.selected_id, str):
            if criteria:
                return {"links": []}
            product_id, _, variant_id = payload.selected_id.removeprefix("wix:").partition(":")
            raw = read_storefront(product_id)
            if variant_id:
                return {"links": wix_variant_links(raw, product_id, site_id=site_id, selected_variant=variant_id)}
            link = wix_product_link(raw, product_id, site_id=site_id)
            return {"links": [link] if link else []}
        tokens = list(dict.fromkeys(re.findall(r"\w{3,}", query.casefold())))
        if payload.selected_id:
            if criteria:
                variant = products.get_variant(payload.selected_id)
                product = products.get_product(variant.product_id) if variant and variant.active else None
                if variant and product:
                    query = variant.sku
            else:
                product = products.get_product(payload.selected_id)
            found = [product] if product else []
        else:
            found = products.list_products(ProductFilter(search=query, catalog_scope="wix_linked", limit=12))
        if not payload.selected_id and not found and tokens:
            candidates = {}
            for term in sorted(tokens, key=len, reverse=True)[:3]:
                for product in products.list_products(ProductFilter(search=term, catalog_scope="wix_linked", limit=40)):
                    candidates[product.id] = product
            ranked = sorted(candidates.values(), key=lambda product: (
                -sum(term in product.name.casefold() for term in tokens), product.name
            ))
            found = [product for product in ranked if sum(term in product.name.casefold() for term in tokens)
                     >= min(2, len(tokens))][:12]
        links = []
        if criteria:
            variants = search_product_variants(
                products, found, criteria, query=query, site_id=site_id, read_storefront=read_storefront,
            )
            if payload.selected_id:
                variants = [row for row in variants if row["id"] == str(payload.selected_id)]
            return {"links": variants}
        raw_cache: dict[str, dict[str, Any] | None] = {}

        def storefront(product_id: str) -> dict[str, Any] | None:
            if product_id not in raw_cache:
                raw_cache[product_id] = read_storefront(product_id)
            return raw_cache[product_id]

        for product in found:
            resolved = provider_links(products, product.id, site_id=site_id, read_storefront=storefront)
            catalog_price = None
            if not payload.selected_id and resolved["wix_editor_url"]:
                parent_id = resolved["wix_editor_url"].rsplit("/", 1)[-1]
                variants = wix_variant_links(raw_cache.get(parent_id), parent_id, site_id=site_id, query=query)
                if variants:
                    links.extend(variants)
                    continue
                live = wix_product_link(raw_cache.get(parent_id), parent_id, site_id=site_id, query=query)
                if live and live["url"] == resolved["shop_url"]:
                    catalog_price = live["catalog_price"]
            links.append({"id": str(product.id), "title": product.name, "sku": product.sku,
                          "catalog_price": catalog_price,
                          "url": resolved["shop_url"] or "", "editor_url": resolved["wix_editor_url"],
                          "shop_status": resolved["shop_status"], "price": None,
                          "currency": "EUR", "imageUrl": "", "source": "wix"})
        if search_storefront is not None and not payload.selected_id:
            try:
                live_links = search_wix_product_links(query, site_id=site_id, candidates=search_storefront(query),
                                                      read_storefront=storefront)
            except (httpx.HTTPError, RuntimeError, ValueError):
                if not links:
                    raise HTTPException(503, "Wix-Produktsuche derzeit nicht verfügbar.") from None
            else:
                by_editor = {link["editor_url"]: link for link in links
                             if link["editor_url"] and not link.get("variant_label")}
                links = [by_editor.get(link["editor_url"], link) if not link.get("variant_label") else link
                         for link in live_links] + links
        grouped_editors = {link["editor_url"] for link in links if link.get("variant_label")}
        deduplicated = {link["id"]: link for link in reversed(links)
                        if link.get("variant_label") or link["editor_url"] not in grouped_editors}
        return {"links": list(reversed(deduplicated.values()))}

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
            matches = wix.search_exact_orders(case.order_number)
            if len(matches) != 1 or str(matches[0].get("id")) != case.order_id:
                raise HTTPException(409, "Bestellung hat sich geändert.")
            buyer = _object(matches[0].get("buyerInfo"))
            if str(buyer.get("email") or "").casefold() != payload.sender.strip().casefold():
                raise HTTPException(409, "Kundenbezug hat sich geändert.")
            wix_contact_id = str(buyer.get("contactId") or "").strip()
            sevdesk_contact_id = ""
            if case.invoice:
                raw = invoices.fetch_invoice_by_id(case.invoice.id)
                sevdesk_contact_id = str(_object(raw.get("contact")).get("id") or raw.get("contactId") or "")
                if str(raw.get("invoiceNumber") or "") != case.invoice.number:
                    raise HTTPException(409, "Rechnungsnummer hat sich geändert.")
                if payload.wait_for_next_order and not invoices.contact_matches_wix(sevdesk_contact_id, wix_contact_id):
                    raise HTTPException(409, "Wix- und sevDesk-Kontakt stimmen nicht überein.")
            correction = aftercare.create_copilot_redelivery(
                wait_for_next_order=payload.wait_for_next_order, wix_contact_id=wix_contact_id,
                sevdesk_contact_id=sevdesk_contact_id,
                source_invoice_id=case.invoice.id if case.invoice else "",
                source_invoice_number=case.invoice.number if case.invoice else "",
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
