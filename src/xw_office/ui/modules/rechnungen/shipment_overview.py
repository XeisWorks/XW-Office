"""Shipment list and approved replacement details for the invoice dashboard."""
from __future__ import annotations

from dataclasses import dataclass
import json

from xw_office.models.customer_aftercare import WRONG_ITEM_KEPT, CustomerAftercareCase, CustomerAftercareItem
from xw_office.services.sendungen.service import SendungCase, SendungProductLine


def redelivery_cases(cases: list[CustomerAftercareCase]) -> list[CustomerAftercareCase]:
    return [case for case in cases if case.shipping_mode != WRONG_ITEM_KEPT]


def shipment_rows(
    shipments: list[SendungCase], linked: dict[str, CustomerAftercareCase], *, wrong: bool,
) -> list[SendungCase]:
    """Linked cases take precedence over the mail subject, even after the mail expires."""
    if not wrong:
        return [case for case in shipments if case.id not in linked and case.delivery_kind == "delivery"]
    return _wrong_rows(shipments, linked)


def _wrong_rows(shipments: list[SendungCase], linked: dict[str, CustomerAftercareCase]) -> list[SendungCase]:
    rows = [case for case in shipments if case.id not in linked and case.delivery_kind == "wrong_delivery"]
    by_id = {case.id: case for case in shipments}
    for key, case in linked.items():
        if case.shipping_mode != WRONG_ITEM_KEPT:
            continue
        rows.append(by_id.get(key) or _archived_mail(key, case))
    return rows


def _archived_mail(key: str, case: CustomerAftercareCase) -> SendungCase:
    return SendungCase(
        id=key, sender=case.source_mail_sender, sender_name=case.customer_name,
        subject=case.source_subject, snippet="", body=case.source_mail_body,
        received_at=case.created_at.isoformat() if case.created_at else "",
        thread_id="", order_number=case.source_wix_order_number,
        invoice_number=case.source_invoice_number, source_type="aftercare",
    )


@dataclass(frozen=True)
class SupplementDetails:
    retained: str
    replacements: list[SendungProductLine]
    address: list[str]
    note: str
    invoice_id: str


def supplement_details(case: CustomerAftercareCase, items: list[CustomerAftercareItem]) -> SupplementDetails:
    replacements = [
        SendungProductLine(name=item.name, sku=item.sku, quantity=str(item.quantity))
        for item in items if item.role == "MISSING_TO_SEND"
    ]
    retained = "\n".join(
        f"{item.quantity} × {item.name} · {item.sku}" for item in items if item.role == "WRONG_DELIVERED"
    )
    if not retained or not replacements:
        raise ValueError("Positionen der Falschlieferung fehlen. Bitte den Vorgang prüfen.")
    address = json.loads(case.address_lines_json)
    if not isinstance(address, list) or not address:
        raise ValueError("Die Lieferanschrift fehlt. Bitte den Vorgang prüfen.")
    return SupplementDetails(
        retained=retained, replacements=replacements, address=address,
        note=json.loads(case.ai_payload_json).get("delivery_note", ""),
        invoice_id=case.sevdesk_invoice_id if case.invoice_status == "created" else "",
    )
