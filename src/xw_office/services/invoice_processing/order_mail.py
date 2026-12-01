"""Incremental inbox check and order/invoice-number matching for START."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import logging
import re
from typing import Any
from urllib.parse import urlsplit

from xw_office.repositories.order_mail import OrderMailRepository
from xw_office.repositories.settings_kv import SettingKvRepository
from xw_office.services.invoice_processing.buyer_notes import OrderMailNotice
from xw_office.services.mailing.graph_client import GraphMailClient, html_to_text
from xw_office.services.secrets.service import SecretService
from xw_office.services.sevdesk.invoice_client import InvoiceSummary, extract_wix_order_number

logger = logging.getLogger(__name__)
ORDER_MAILBOX = "office@xeisworks.at"
GRAPH_READ_SCOPES = ["Mail.Read", "Mail.Read.Shared"]
_INVOICE_PATTERN = re.compile(r"\bRE[\s\-–]*([0-9]{4,16})\b", re.IGNORECASE)
_INVOICE_LABEL_PATTERN = re.compile(
    r"\brechnungs(?:nummer|nr\.?)[ \t]*[:#]?[ \t]*([0-9]{4,16})\b", re.IGNORECASE,
)
_ORDER_PATTERN = re.compile(
    r"(?:\b(?:wix(?:[\s-]+(?:order|bestellung))?|bestellung(?:s(?:nummer|nr\.?))?"
    r"|bestell(?:nummer|nr\.?)|order)(?:[\s-]+(?:nummer|number|no\.?|nr\.?))?[ \t]*"
    r"(?:[:#№-][ \t]*)?|(?<![\w/])#[ \t]*)([0-9]{5})\b",
    re.IGNORECASE,
)
_SEPARATOR = re.compile(r"\n\s*(?:Von:|From:|Am .+ schrieb|On .+ wrote:|[-_]{5,})", re.IGNORECASE)
_AUTOMATED_SENDER = re.compile(r"^(?:no[-._]?reply|donotreply|mailer-daemon|postmaster)@", re.I)
_OUTLOOK_HOSTS = {"outlook.office.com", "outlook.office365.com", "outlook.cloud.microsoft"}


def extract_references(text: str) -> tuple[set[str], set[str]]:
    invoice_numbers = _INVOICE_PATTERN.findall(text) + _INVOICE_LABEL_PATTERN.findall(text)
    return set(_ORDER_PATTERN.findall(text)), {f"RE-{number}" for number in invoice_numbers}


def normalize_invoice_number(text: str) -> str:
    match = _INVOICE_PATTERN.fullmatch(text.strip())
    return f"RE-{match[1]}" if match else ""


def safe_outlook_url(value: str) -> str:
    try:
        target = urlsplit(value)
    except ValueError:
        return ""
    if target.scheme == "https" and target.netloc.lower() in _OUTLOOK_HOSTS:
        return value
    return ""


def mail_record(
    *, mailbox: str, message_id: str, sender: str, subject: str,
    body: str, received_at: datetime, outlook_url: str,
) -> dict[str, Any]:
    # Internet Message-ID is available in both Outlook and Graph and survives folder moves.
    return {
        "id": sha256(f"{mailbox}\n{message_id.strip().removeprefix('<').removesuffix('>')}".encode()).hexdigest(),
        "mailbox": mailbox,
        "received_at": received_at,
        "sender": sender.strip().lower()[:254],
        "subject": subject.strip()[:512],
        "preview": _SEPARATOR.split(body.strip(), maxsplit=1)[0].strip()[:900],
        "outlook_url": safe_outlook_url(outlook_url),
        "wix_number": "",
        "invoice_number": "",
        "wix_id": "",
        "note": "",
    }


def _record_from_graph(row: dict[str, Any], mailbox: str) -> dict[str, Any] | None:
    sender_info = row.get("from") or {}
    address_info = sender_info.get("emailAddress") or {}
    sender = str(address_info.get("address") or "").strip().lower()
    if not sender or sender in {mailbox, "shop@xeisworks.at"} or _AUTOMATED_SENDER.match(sender):
        return None

    subject = str(row.get("subject") or "")
    body_node = row.get("body") or {}
    body = str(body_node.get("content") or "")
    if str(body_node.get("contentType") or "").lower() == "html":
        body = html_to_text(body)
    body = body or str(row.get("bodyPreview") or "")
    current_text = _SEPARATOR.split(body, maxsplit=1)[0]
    orders, invoices = extract_references(f"{subject}\n{current_text}")
    if not orders and not invoices:
        orders, invoices = extract_references(body)
    if (not orders and not invoices) or len(orders) > 1 or len(invoices) > 1:
        return None

    identity = str(row.get("internetMessageId") or "").strip()
    if not identity:
        # A regular Graph id can change on folder moves. Preserve the message
        # as a review candidate even when Exchange did not supply a message header.
        identity = f"graph:{row['id']}"
    received_at = datetime.fromisoformat(str(row["receivedDateTime"]).replace("Z", "+00:00"))
    record = mail_record(
        mailbox=mailbox, message_id=identity, sender=sender, subject=subject, body=body,
        received_at=received_at, outlook_url=str(row.get("webLink") or ""),
    )
    record["wix_number"] = next(iter(orders), "")
    record["invoice_number"] = next(iter(invoices), "")
    return record


@dataclass(frozen=True)
class OrderMailCheck:
    by_invoice: dict[str, tuple[OrderMailNotice, ...]] = field(default_factory=dict)
    scan_failed: bool = False


class OrderMailService:
    """Scan independently of the current selection so later runs see its messages."""

    def __init__(
        self, repo: OrderMailRepository, settings: SettingKvRepository, secrets: SecretService,
    ) -> None:
        self._repo = repo
        self._settings = settings
        self._secrets = secrets

    def graph_client(self, mailbox: str) -> GraphMailClient:
        tenant = self._secrets.get_secret("MS_GRAPH_TENANT_ID")
        client = self._secrets.get_secret("MS_GRAPH_CLIENT_ID")
        if not tenant or not client:
            raise RuntimeError("Microsoft Graph ist nicht eingerichtet.")
        return GraphMailClient(
            tenant_id=tenant, client_id=client, mailbox_user=mailbox, scopes=GRAPH_READ_SCOPES,
        )

    def mailbox(self) -> str:
        return self._secrets.get_secret("MS_GRAPH_ORDER_MAILBOX").strip().lower()

    def check(self, summaries: list[InvoiceSummary]) -> OrderMailCheck:
        mailbox = self.mailbox()
        if not mailbox or not summaries:
            return OrderMailCheck()
        failed = False
        try:
            self.scan(mailbox)
        except Exception as exc:
            # Keep the effective warning generic. Graph/SQL errors can contain mail contents.
            logger.warning("START customer mail scan failed (%s)", type(exc).__name__)
            failed = True
        return OrderMailCheck(self.pending(summaries, mailbox), failed)

    def scan(self, mailbox: str) -> None:
        extra_folders = self._secrets.get_secret("MS_GRAPH_ORDER_MAIL_FOLDERS")
        folders = tuple(dict.fromkeys(["inbox", *(s.strip() for s in extra_folders.split(",") if s.strip())]))
        # Adding a folder starts a fresh window so mail routed there can be detected.
        folder_key = sha256("\n".join(sorted(folders)).encode()).hexdigest()[:16]
        checkpoint = f"rechnungen.order_mail_scan.{mailbox}.{folder_key}"
        end = datetime.now(timezone.utc).replace(microsecond=0)
        previous = self._settings.get_value_json(checkpoint)
        start = (
            datetime.fromisoformat(json.loads(previous)) - timedelta(minutes=5)
            if previous else end - timedelta(days=3)
        )
        rows = self.graph_client(mailbox).list_order_mail(start, end, folders=folders)
        messages = [record for row in rows if (record := _record_from_graph(row, mailbox))]
        self._repo.save_detected(messages)
        stamp = end.isoformat()
        self._settings.mutate_value_json(
            checkpoint, lambda current: json.dumps(max(json.loads(current) if current else "", stamp))
        )

    def pending(
        self, summaries: list[InvoiceSummary], mailbox: str | None = None,
    ) -> dict[str, tuple[OrderMailNotice, ...]]:
        mailbox = mailbox or self.mailbox()
        if not mailbox:
            return {}
        by_order: dict[str, set[str]] = defaultdict(set)
        by_number: dict[str, set[str]] = defaultdict(set)
        for summary in summaries:
            order = extract_wix_order_number(summary.order_reference)
            number = normalize_invoice_number(summary.invoice_number)
            if order:
                by_order[order].add(summary.id)
            if number:
                by_number[number].add(summary.id)

        result: dict[str, list[OrderMailNotice]] = defaultdict(list)
        for mail in self._repo.pending(mailbox, set(by_order), set(by_number)):
            targets = []
            if mail.wix_number:
                targets.append(by_order.get(mail.wix_number, set()))
            if mail.invoice_number:
                targets.append(by_number.get(mail.invoice_number, set()))
            # Both references, when present, must identify the same invoice.
            matching_ids = set.intersection(*targets)
            for invoice_id in matching_ids:
                result[invoice_id].append(OrderMailNotice(
                    id=mail.id, revision=mail.revision, subject=mail.subject, sender=mail.sender,
                    preview=mail.preview, note=mail.note, outlook_url=mail.outlook_url,
                ))
        return {invoice_id: tuple(notices) for invoice_id, notices in result.items()}

    def mark_reviewed(self, notices: set[tuple[str, int]]) -> None:
        self._repo.mark_reviewed(notices)
