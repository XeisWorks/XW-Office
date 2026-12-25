"""One agreed B2B sale of retained goods, paired with a free replacement shipment."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import hashlib
import json
import re
from typing import Any
import uuid

from xw_office.models.customer_aftercare import WRONG_ITEM_KEPT, CustomerAftercareCase
from xw_office.repositories.customer_aftercare import CustomerAftercareItemInput, CustomerAftercareRepository
from xw_office.services.b2b_credit.prepayment import vienna_today
from xw_office.services.customer_aftercare.invoice_service import (
    CustomerAftercareInvoiceService, InvoiceCreationResult, build_marker,
)
from xw_office.services.invoice_processing.context import normalize_invoice_positions
from xw_office.services.sendungen.service import OffeneSendungenService, SendungCase, SendungProductLine
from xw_office.services.sevdesk.invoice_client import InvoiceClient, InvoiceSummary
from xw_office.services.sevdesk.part_client import PartClient, SevdeskPart

_CENT = Decimal("0.01")
_MARKER_SUFFIX = " | BEHALTEN"
_DUPLICATE_NOTICE = "Diese Rechnung wird als Papierbeleg und als PDF per E-Mail übermittelt. Beide Ausfertigungen betreffen dieselbe Rechnung."


@dataclass(frozen=True)
class WrongDeliveryOrigin:
    shipment: SendungCase
    summary: InvoiceSummary
    invoice: dict[str, Any]
    replacements: tuple[CustomerAftercareItemInput, ...]
    address: tuple[str, ...]
    contact_id: str
    email: str
    parts: tuple[SevdeskPart, ...]
    discount: Decimal
    tax_rate: Decimal
    net: bool


@dataclass(frozen=True)
class WrongDeliveryQuote:
    origin: WrongDeliveryOrigin
    retained: CustomerAftercareItemInput
    unity_id: str
    gross_total: Decimal


def _amount(value: object, label: str) -> Decimal:
    try:
        result = Decimal(str(value).strip().replace(",", "."))
    except InvalidOperation:
        raise ValueError(f"{label} fehlt oder ist ungültig.") from None
    if not result.is_finite() or result < 0:
        raise ValueError(f"{label} ungültig.")
    return result


def _percentage(position: dict[str, Any]) -> Decimal:
    """A cash discount on the invoice header is not a product discount."""
    value = _amount(position.get("discount") or 0, "Rabatt")
    if not value:
        if _amount(position.get("sumDiscount") or 0, "Rabattbetrag"):
            raise ValueError("Rabattbetrag ohne eindeutigen Prozentsatz.")
        return value
    if str(position.get("isPercentage")).lower() not in ("1", "true") or value >= 100:
        raise ValueError("Nur ein eindeutiger prozentualer B2B-Rabatt kann übernommen werden.")
    return value


def _date(value: object) -> date:
    text = str(value or "").strip()
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return datetime.strptime(text, "%d.%m.%Y").date()


def _reference(shipment: SendungCase) -> str:
    marker = re.match(r"^\[XWC:([0-9a-f]{32})\]", shipment.subject, re.I)
    identity = marker.group(1) if marker else shipment.id
    return "wrong-delivery:" + hashlib.sha256(identity.encode()).hexdigest()


def is_retained_invoice(summary: InvoiceSummary) -> bool:
    return summary.sevdesk_reference.startswith("LIEFERKORREKTUR:") and summary.sevdesk_reference.endswith(
        _MARKER_SUFFIX
    )


def retained_plan(case: CustomerAftercareCase) -> dict[str, Any]:
    if case.shipping_mode != WRONG_ITEM_KEPT:
        raise ValueError("Keine bestätigte Falschlieferung.")
    plan = json.loads(case.ai_payload_json)
    if not isinstance(plan, dict) or plan.get("source") != "wrong_delivery":
        raise ValueError("Versandfreigabe fehlt.")
    return plan


def validate_retained_invoice(
    case: CustomerAftercareCase, raw: dict[str, Any], positions: list[dict[str, Any]],
) -> None:
    """Recheck the approved draft after edits in sevDesk, before any irreversible action."""
    plan = retained_plan(case)
    expected = plan["invoice"]
    if (
        str(raw.get("id")) != case.sevdesk_invoice_id
        or str(raw.get("customerInternalNote")) != expected["customerInternalNote"]
        or str((raw.get("contact") or {}).get("id")) != case.sevdesk_contact_id
        or str(raw.get("address") or "").strip() != expected["address"].strip()
        or str(raw.get("currency") or "").upper() != "EUR"
        or _date(raw.get("deliveryDate")) != _date(expected["deliveryDate"])
        or (str(raw.get("showNet")).lower() in ("1", "true")) != expected["showNet"]
        or len(positions) != 1
        or str(raw.get("invoiceType") or "") != "RE"
    ):
        raise ValueError("Zusatzrechnung stimmt nicht mit der bestätigten Falschlieferung überein.")
    for key in ("taxRule", "taxSet", "addressCountry"):
        if expected.get(key) and str((raw.get(key) or {}).get("id")) != str(expected[key]["id"]):
            raise ValueError("Steuerregel der Zusatzrechnung geändert.")
    if str(raw.get("taxType") or "") != str(expected.get("taxType") or ""):
        raise ValueError("Steuerart der Zusatzrechnung geändert.")
    if _amount(raw.get("discount") or 0, "Skonto") or _amount(raw.get("discountTime") or 0, "Skontofrist"):
        raise ValueError("Zusätzliches Skonto der Zusatzrechnung prüfen.")
    if not all(text in str(raw.get("headText") or "") for text in plan["notices"]):
        raise ValueError("Bezug zur Originalrechnung oder Hinweis auf Ausfertigungen fehlt.")
    item = positions[0]
    approved = plan["position"]
    if (
        str((item.get("part") or {}).get("id")) != approved["part"]["id"]
        or str(item.get("name") or "").strip() != approved["name"]
        or _amount(item.get("quantity"), "Menge") != approved["quantity"]
        or _amount(item.get("price"), "Preis") != Decimal(str(approved["price"]))
        or _amount(item.get("taxRate"), "Steuersatz") != Decimal(str(approved["taxRate"]))
        or _percentage(item) != Decimal(str(approved["discount"]))
        or _amount(raw.get("sumGross"), "Bruttobetrag") != Decimal(plan["gross_total"])
    ):
        raise ValueError("Artikel, Rabatt oder Betrag der Zusatzrechnung geändert.")


class WrongDeliveryService:
    def __init__(
        self, repo: CustomerAftercareRepository | None, invoices: InvoiceClient, parts: PartClient,
        aftercare: CustomerAftercareInvoiceService, shipments: OffeneSendungenService,
    ) -> None:
        self._repo = repo
        self._invoices = invoices
        self._parts = parts
        self._aftercare = aftercare
        self._shipments = shipments

    def prepare(
        self, shipment: SendungCase, invoice_number: str, order_number: str,
        products: tuple[SendungProductLine, ...], address: tuple[str, ...],
    ) -> WrongDeliveryOrigin:
        if self._repo is None:
            raise ValueError("Lieferkorrekturen benötigen die gemeinsame Datenbank.")
        if self._repo.get_case_by_message_id(_reference(shipment)):
            raise ValueError("Diese Falschlieferung ist bereits erfasst. Bitte den START-Status prüfen.")
        if not invoice_number and not order_number:
            raise ValueError("Bitte zuerst Originalrechnung oder Wix-Bestellung zuordnen.")
        if shipment.source_type != "graph_mail" or not OffeneSendungenService._is_usable_address(address):
            raise ValueError("Eine Versandmail mit vollständiger Lieferanschrift ist erforderlich.")
        if not products or any(not item.sku.strip() for item in products):
            from_flow = self._shipments.copilot_replacement_products(
                shipment, order_number=order_number, invoice_number=invoice_number,
            )
            if from_flow:
                products = from_flow
        if invoice_number:
            matches = self._invoices.search_by_invoice_number(invoice_number)
            matches = [row for row in matches if row.invoice_number.casefold() == invoice_number.casefold()]
        else:
            matches, _ = self._invoices.search_invoice_summaries(order_number)
            matches = [row for row in matches if row.order_reference == order_number]
        matches = [row for row in matches if row.id and row.status_code in {200, 300, 1000}
                   and not row.sevdesk_reference.startswith("LIEFERKORREKTUR:")]
        if len({row.id for row in matches}) != 1:
            raise ValueError("Originalrechnung nicht eindeutig. Bitte die genaue Rechnungsnummer angeben.")
        invoice = self._invoices.fetch_invoice_by_id(matches[0].id)
        summary = InvoiceSummary.from_api_object(invoice)
        if (
            summary.id != matches[0].id or summary.invoice_number != matches[0].invoice_number
            or summary.status_code not in {200, 300, 1000}
            or (order_number and summary.order_reference != order_number)
            or str(invoice.get("invoiceType") or "") != "RE"
            or str(invoice.get("currency") or "").upper() != "EUR"
            or summary.sevdesk_reference.startswith(("EDU:", "LIEFERKORREKTUR:"))
        ):
            raise ValueError("Rechnung, Bestellung oder Rechnungsart stimmt nicht überein.")
        contact_id = str((invoice.get("contact") or {}).get("id") or "")
        if not contact_id or not invoice.get("address") or not (invoice.get("addressCountry") or {}).get("id"):
            raise ValueError("Kontakt, Rechnungsadresse oder Rechnungsland fehlt.")
        if not (invoice.get("taxType") or invoice.get("taxRule")):
            raise ValueError("Steuerregel der Originalrechnung fehlt.")
        if str(invoice.get("taxType")) == "custom" and not invoice.get("taxSet"):
            raise ValueError("Steuersatzgruppe fehlt.")
        if str(invoice.get("showNet")).lower() not in ("0", "1", "false", "true"):
            raise ValueError("Netto-/Bruttobasis der Originalrechnung fehlt.")
        net = str(invoice["showNet"]).lower() in ("1", "true")
        rows = self._invoices.fetch_invoice_positions(summary.id)
        normalized = normalize_invoice_positions(rows)
        if not products:
            physical = [pos for pos in normalized if pos.kind == "product" and pos.printable]
            if len(physical) == 1:
                only = physical[0]
                products = (SendungProductLine(
                    sku=only.sku, name=only.name, quantity=str(only.quantity_int),
                ),)
        if not products or any(not item.sku.strip() or not re.fullmatch(r"[1-9]\d{0,3}", item.quantity)
                               for item in products):
            raise ValueError("Bitte die nachzusendenden Artikel mit SKU und Stückzahl eintragen.")
        replacements: list[CustomerAftercareItemInput] = []
        discounts = set()
        taxes = set()
        for item in products:
            candidates = [(row, pos) for row, pos in zip(rows, normalized, strict=True)
                          if pos.kind == "product" and pos.sku == item.sku.strip().upper()]
            if len(candidates) != 1 or any(line.sku == item.sku.strip().upper() for line in replacements):
                raise ValueError(f"SKU {item.sku} ist auf der Originalrechnung nicht eindeutig.")
            row, pos = candidates[0]
            if not pos.printable or int(item.quantity) > pos.quantity or not pos.part_id:
                raise ValueError(f"Nachliefermenge oder Artikel {item.sku} prüfen.")
            discounts.add(_percentage(row))
            taxes.add(_amount(row.get("taxRate"), "Steuersatz"))
            replacements.append(CustomerAftercareItemInput(
                role="MISSING_TO_SEND", sku=pos.sku, name=pos.name, quantity=int(item.quantity),
                sevdesk_part_id=pos.part_id, source_kind="sevdesk_invoice_position", source_item_id=pos.source_id,
                origin_invoice_number=summary.invoice_number, origin_order_number=summary.order_reference,
                note="Bereits verrechnet · kostenfreie Nachlieferung",
            ))
        if len(discounts) != 1 or len(taxes) != 1:
            raise ValueError("Unterschiedliche Rabatte oder Steuersätze. Bitte einzeln prüfen.")
        discount = discounts.pop()
        if not discount:
            raise ValueError("Auf den Originalpositionen ist kein prozentualer B2B-Rabatt ausgewiesen.")
        if discount != discount.quantize(_CENT):
            raise ValueError("B2B-Rabatt mit mehr als zwei Nachkommastellen prüfen.")
        if any(pos.kind == "discount" for pos in normalized):
            raise ValueError("Zusätzliche Rabattpositionen erfordern eine manuelle Prüfung.")
        email = str(invoice.get("email") or (invoice.get("contact") or {}).get("email") or "").strip()
        parts = tuple(part for part in self._parts.list_parts() if part.sku and part.stock_enabled)
        return WrongDeliveryOrigin(
            shipment, summary, invoice, tuple(replacements), address, contact_id, email, parts,
            discount, taxes.pop(), net,
        )

    def quote(self, origin: WrongDeliveryOrigin, sku: str, quantity: int) -> WrongDeliveryQuote:
        if not 1 <= quantity <= 9999 or not sku.strip():
            raise ValueError("Bitte Artikel und Stückzahl der behaltenen Ausgabe wählen.")
        part = self._parts.find_unique_part_by_sku(sku.strip())
        if not part or not part.stock_enabled or not part.name or len(part.name) > 255 or len(part.sku) > 64:
            raise ValueError("Kein eindeutig zugeordneter physischer sevDesk-Artikel.")
        if any(part.sku.upper() == line.sku for line in origin.replacements):
            raise ValueError("Behaltene und nachzusendende Ausgabe müssen verschieden sein.")
        raw = self._parts.get_part_raw_strict(part.id)
        if str(raw.get("partNumber") or "").casefold() != part.sku.casefold() or str(raw.get("name")) != part.name:
            raise ValueError("Artikelnummer hat sich geändert.")
        unity_id = str((raw.get("unity") or {}).get("id") or "")
        if not unity_id:
            raise ValueError("Einheit des Artikels fehlt.")
        if origin.tax_rate and _amount(raw.get("taxRate"), "Artikelsteuersatz") != origin.tax_rate:
            raise ValueError("Steuersatz der behaltenen Ausgabe weicht von der Originalposition ab.")
        price = _amount(raw.get("priceNet" if origin.net else "priceGross"), "Artikelpreis")
        if not price or price != price.quantize(_CENT):
            raise ValueError("Artikelpreis fehlt oder hat mehr als zwei Nachkommastellen.")
        total = price * quantity * (100 - origin.discount) / 100
        if origin.net:
            total *= (100 + origin.tax_rate) / 100
        retained = CustomerAftercareItemInput(
            role="WRONG_DELIVERED", sku=part.sku, name=part.name, quantity=quantity,
            sevdesk_part_id=part.id, source_unit_price=price, source_tax_rate=origin.tax_rate,
            source_discount_percent=origin.discount, source_kind="sevdesk_part", source_item_id=part.id,
            origin_invoice_number=origin.summary.invoice_number, origin_order_number=origin.summary.order_reference,
        )
        return WrongDeliveryQuote(origin, retained, unity_id, total.quantize(_CENT, rounding=ROUND_HALF_UP))

    def create(
        self, quote: WrongDeliveryQuote, *, delivered: date, email: str, agreed: bool,
        delivery_note: str = "",
    ) -> InvoiceCreationResult:
        if len(delivery_note) > 250:
            raise ValueError("Lieferschein-Notiz darf höchstens 250 Zeichen enthalten.")
        if self._repo is None or not agreed:
            raise ValueError("Die vereinbarte Übernahme muss bestätigt sein.")
        origin = quote.origin
        if delivered > vienna_today() or delivered < date(2000, 1, 1):
            raise ValueError("Tatsächliches Lieferdatum prüfen.")
        if email and (not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email)
                      or not self._invoices.contact_has_email(origin.contact_id, email)):
            raise ValueError("Rechnungsadresse für E-Mail stimmt nicht mit dem sevDesk-Kontakt überein.")
        current = self.prepare(
            origin.shipment, origin.summary.invoice_number, origin.summary.order_reference,
            tuple(SendungProductLine(sku=line.sku, name=line.name, quantity=str(line.quantity))
                  for line in origin.replacements), origin.address,
        )
        checked = self.quote(current, quote.retained.sku, quote.retained.quantity)
        if (checked.retained != quote.retained or checked.unity_id != quote.unity_id
                or current.invoice != origin.invoice or current.replacements != origin.replacements):
            raise ValueError("Rechnungs- oder Artikeldaten geändert. Bitte Vorschau neu laden.")
        case_id = uuid.uuid4()
        item = quote.retained
        original = origin.summary.invoice_number
        order = origin.summary.order_reference
        ref = f"Originalrechnung {original}" + (f", Wix-Bestellung {order}" if order else "")
        notices = [
            f"Zusatzrechnung zu {ref}.",
            "Berechnet wird ausschließlich die bereits gelieferte und vereinbarungsgemäß behaltene Ausgabe.",
            "Die ursprünglich bestellte Ausgabe liefern wir versandkostenfrei nach. Sie ist bereits verrechnet.",
        ]
        if email:
            notices.append(_DUPLICATE_NOTICE)
        invoice = {key: origin.invoice[key] for key in (
            "address", "addressCountry", "contactPerson", "currency", "taxRule", "taxType",
            "taxSet", "taxText", "taxRate", "timeToPay", "showNet",
        ) if origin.invoice.get(key) is not None}
        invoice.update(
            status=100, invoiceType="RE", header="Rechnung", invoiceDate=vienna_today().isoformat(),
            deliveryDate=delivered.isoformat(), contact={"id": origin.contact_id, "objectName": "Contact"},
            customerInternalNote=build_marker(case_id) + _MARKER_SUFFIX,
            headText="<br>".join(notices), showNet=origin.net,
        )
        position = {
            "name": item.name, "text": f"{item.sku} · Bereits erhalten und behalten",
            "quantity": item.quantity, "price": float(item.source_unit_price or 0),
            "taxRate": float(origin.tax_rate), "discount": float(origin.discount), "isPercentage": True,
            "positionNumber": 1, "part": {"id": item.sevdesk_part_id, "objectName": "Part"},
            "unity": {"id": quote.unity_id, "objectName": "Unity"},
        }
        plan = {
            "source": "wrong_delivery", "invoice": invoice, "position": position, "notices": notices,
            "gross_total": str(quote.gross_total), "email": email, "delivery_note": delivery_note.strip(),
        }
        case = CustomerAftercareCase(
            id=case_id, case_type="B2B_WRONG_DELIVERY", customer_type="B2B", courtesy=False,
            shipping_mode=WRONG_ITEM_KEPT, dispatch_id=origin.shipment.id, dispatch_status="ATTACHED",
            status="TRIGGERED", trigger_reason="IMMEDIATE", classification_confirmed_at=datetime.now(timezone.utc),
            source_message_id=_reference(origin.shipment), source_subject=origin.shipment.subject,
            source_invoice_id=origin.summary.id, source_invoice_number=original,
            source_invoice_date=origin.summary.invoice_date or "", source_wix_order_number=order,
            customer_name=origin.summary.contact_name or origin.address[0], customer_email=email,
            sevdesk_contact_id=origin.contact_id, invoice_required=True, invoice_status="creating",
            address_lines_json=json.dumps(origin.address, ensure_ascii=False),
            ai_payload_json=json.dumps(plan, ensure_ascii=False),
            note=f"Falschlieferung · {item.quantity} × {item.name} behalten, {origin.discount} % Rabatt, "
                 f"{quote.gross_total:.2f} EUR brutto. START druckt Rechnung, Lieferschein und Label."
                 + (" Zusätzlich per E-Mail." if email else " Nur Papier."),
        )
        reservation = self._repo.reserve_wrong_delivery(case, [*origin.replacements, item])
        if reservation.state != "created":
            raise ValueError("Die Falschlieferung wird bereits verarbeitet.")
        try:
            response = self._invoices.update_invoice_draft(invoice, [position])
            result = self._aftercare.record_created_invoice(case, response)
        except Exception as exc:
            self._repo.mark_invoice_failed(case.id, error_message="Entwurf prüfen. Keine automatische Wiederholung.")
            self._shipments.sync_wrong_delivery()
            raise RuntimeError("Entwurfsstatus unklar. Bitte den Vorgang in sevDesk abgleichen.") from exc
        self._shipments.sync_wrong_delivery()
        return result
