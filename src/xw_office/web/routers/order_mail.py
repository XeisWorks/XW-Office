"""Outlook add-in and its narrowly scoped order-assignment API."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
import re
import secrets
from urllib.parse import urlsplit
from xml.sax.saxutils import escape

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Response
from fastapi.responses import FileResponse
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy.exc import SQLAlchemyError

from xw_office.repositories.order_mail import OrderMailRepository
from xw_office.services.invoice_processing.order_mail import (
    extract_references,
    mail_record,
    normalize_invoice_number,
)
from xw_office.services.sevdesk.invoice_client import InvoiceClient, extract_wix_order_number
from xw_office.services.wix.client import WixOrdersClient

_ASSETS = Path(__file__).resolve().parents[1] / "outlook_order_mail"
_ORDER_NUMBER = re.compile(r"[0-9]{4,12}")


class OrderLookup(BaseModel):
    subject: str = Field(default="", max_length=512)
    thread: str = Field(default="", max_length=100_000)
    query: str = Field(default="", max_length=40)


class MailAssignment(BaseModel):
    internet_message_id: str = Field(min_length=1, max_length=1024)
    sender: str = Field(default="", max_length=254)
    subject: str = Field(default="", max_length=512)
    preview: str = Field(default="", max_length=1500)
    received_at: AwareDatetime
    outlook_url: str = Field(default="", max_length=2048)
    wix_number: str = Field(pattern=r"^[0-9]{4,12}$")
    wix_id: str = Field(min_length=1, max_length=64)
    note: str = Field(default="", max_length=1000)


class OrderCandidate(BaseModel):
    wix_number: str
    wix_id: str
    customer_name: str
    created_at: str
    invoice_numbers: list[str]


class AssignmentStatusRequest(BaseModel):
    message_key: str = Field(pattern=r"^[a-f0-9]{64}$")


class AssignmentStatus(BaseModel):
    wix_number: str
    revision: int
    review_pending: bool


def build_order_mail_router(
    repo: OrderMailRepository | None,
    wix: WixOrdersClient,
    invoices: InvoiceClient,
    *,
    token: str,
    public_url: str,
    mailbox: str,
    status_read_token: str = "",
    copilot_assign_token: str = "",
) -> APIRouter:
    router = APIRouter()

    def authorize(authorization: str = Header(default="")) -> None:
        allowed = [value for value in (token, copilot_assign_token) if len(value) >= 32 and value != status_read_token]
        if not allowed or repo is None or not mailbox:
            raise HTTPException(503, "Bestellmails sind auf diesem Server noch nicht eingerichtet.")
        if not any(secrets.compare_digest(authorization.encode(), f"Bearer {value}".encode()) for value in allowed):
            raise HTTPException(401, "Zugangsschlüssel fehlt oder ist ungültig.")

    @router.get("/outlook/bestellmail/manifest.xml", include_in_schema=False)
    def manifest() -> Response:
        url = urlsplit(public_url)
        if (
            url.scheme != "https" or not url.hostname or url.username or url.password
            or url.path.rstrip("/") or url.query or url.fragment
        ):
            raise HTTPException(503, "Für das Outlook-Manifest ist eine öffentliche HTTPS-Basisadresse nötig.")
        xml = (_ASSETS / "manifest.xml").read_text(encoding="utf-8")
        return Response(
            xml.replace("https://xw-office.invalid", escape(public_url.rstrip("/"), {'"': "&quot;"})),
            media_type="application/xml",
        )

    @router.get("/outlook/bestellmail/{name}", include_in_schema=False)
    def asset(name: str) -> FileResponse:
        if name not in {"taskpane.html", "taskpane.js", "commands.html", "icon16.png", "icon32.png", "icon80.png"}:
            raise HTTPException(404)
        return FileResponse(_ASSETS / name)

    @router.get("/api/v1/order-mail/mailbox", dependencies=[Depends(authorize)])
    def get_mailbox() -> dict[str, str]:
        return {"mailbox": mailbox}

    @router.post("/api/v1/order-mail/lookup", dependencies=[Depends(authorize)])
    def lookup(payload: OrderLookup) -> list[OrderCandidate]:
        query = payload.query.strip().lstrip("#").strip()
        if query:
            number = normalize_invoice_number(query)
            if _ORDER_NUMBER.fullmatch(query):
                orders, invoice_numbers = {query}, set()
            elif number:
                orders, invoice_numbers = set(), {number}
            else:
                raise HTTPException(422, "Bitte eine Wix-Bestellnummer oder sevDesk-Rechnungsnummer eingeben.")
        else:
            orders, invoice_numbers = extract_references(f"{payload.subject}\n{payload.thread}")

        if len(orders) + len(invoice_numbers) > 16:
            raise HTTPException(422, "Zu viele Nummern im Verlauf. Bitte die Nummer gezielt eingeben.")
        if orders or invoice_numbers:
            if not wix.has_credentials():
                raise HTTPException(503, "Der Zugriff auf Wix-Bestellungen ist noch nicht eingerichtet.")
        invoice_by_order: dict[str, set[str]] = {}
        try:
            for number in sorted(invoice_numbers):
                for invoice in invoices.search_by_invoice_number(number):
                    if normalize_invoice_number(invoice.invoice_number) != number:
                        continue
                    order_number = extract_wix_order_number(invoice.order_reference or invoice.sevdesk_reference)
                    if order_number:
                        invoice_by_order.setdefault(order_number, set()).add(invoice.invoice_number)

            choices = []
            for number in sorted(orders | invoice_by_order.keys()):
                order = wix.resolve_order(number)
                order_id = str(order.get("id") or "")
                if not order_id or str(order.get("number") or "") != number:
                    continue
                buyer = order.get("buyerInfo") or {}
                name = " ".join(str(buyer.get(key) or "").strip() for key in ("firstName", "lastName")).strip()
                choices.append(OrderCandidate(
                    wix_id=order_id,
                    wix_number=number,
                    customer_name=name,
                    created_at=str(order.get("createdDate") or ""),
                    invoice_numbers=sorted(invoice_by_order.get(number, ())),
                ))
        except (httpx.HTTPError, RuntimeError):
            raise HTTPException(502, "Wix oder sevDesk war beim Suchen nicht erreichbar.") from None
        return choices

    @router.post("/api/v1/order-mail/assignment-status", response_model=AssignmentStatus | None)
    def assignment_status(
        payload: AssignmentStatusRequest, authorization: str = Header(default="")
    ) -> AssignmentStatus | None:
        if len(status_read_token) < 32 or status_read_token in {token, copilot_assign_token} or repo is None or not mailbox:
            raise HTTPException(503, "Bestellmail-Status ist nicht eingerichtet.")
        expected = f"Bearer {status_read_token}".encode()
        if not secrets.compare_digest(authorization.encode(), expected):
            raise HTTPException(401, "Zugangsschlüssel fehlt oder ist ungültig.")
        try:
            status = repo.assignment_status(mailbox, payload.message_key)
        except SQLAlchemyError:
            raise HTTPException(503, "Bestellmail-Status ist derzeit nicht verfügbar.") from None
        if status is None:
            return None
        wix_number, revision, review_pending = status
        return AssignmentStatus(wix_number=wix_number, revision=revision, review_pending=review_pending)

    @router.post("/api/v1/order-mail/assign", dependencies=[Depends(authorize)])
    def assign(payload: MailAssignment) -> dict[str, str]:
        assert repo is not None
        message_id = payload.internet_message_id.strip()
        if not message_id:
            raise HTTPException(422, "Die Outlook-Nachricht hat keine Internet-Message-ID.")
        if not wix.has_credentials():
            raise HTTPException(503, "Der Zugriff auf Wix-Bestellungen ist noch nicht eingerichtet.")
        try:
            order = wix.resolve_order(payload.wix_number)
        except (httpx.HTTPError, RuntimeError):
            raise HTTPException(502, "Die Wix-Bestellung konnte gerade nicht geprüft werden.") from None
        if str(order.get("id")) != payload.wix_id or str(order.get("number")) != payload.wix_number:
            raise HTTPException(409, "Die ausgewählte Wix-Bestellung konnte nicht bestätigt werden.")

        received_at: datetime = payload.received_at
        record = mail_record(
            mailbox=mailbox, message_id=message_id, sender=payload.sender, subject=payload.subject,
            body=payload.preview, received_at=received_at, outlook_url=payload.outlook_url,
        )
        record.update(wix_id=payload.wix_id, wix_number=payload.wix_number, note=payload.note.strip())
        try:
            repo.assign(record)
        except SQLAlchemyError:
            raise HTTPException(503, "Die Zuordnung konnte nicht gespeichert werden.") from None
        return {"wix_number": payload.wix_number}

    return router
