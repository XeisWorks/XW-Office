"""Shared customer-facing delivery-note PDF renderer."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import re
import httpx

from xw_office.services.invoice_processing.buyer_notes import BuyerNoteProduct


@dataclass(frozen=True)
class DeliveryNoteContext:
    invoice_number: str
    order_reference: str
    customer_name: str
    address_lines: tuple[str, ...]
    products: tuple[BuyerNoteProduct, ...]
    buyer_note: str
    manual_note: str = ""


class DeliveryNoteService:
    """Render the same style of customer delivery note used by Offene Sendungen."""

    def suggest_manual_note(self, context: DeliveryNoteContext, api_key: str) -> str:
        """Suggest only an optional delivery instruction; never rewrite order facts."""
        if not api_key.strip():
            raise RuntimeError("OPENAI_API_KEY fehlt")
        prompt = (
            "Du formulierst einen knappen, sachlichen Zusatz für einen Lieferschein auf Deutsch. "
            "Verwende nur ausdrückliche Versand- oder Lieferhinweise aus der Käufernotiz. "
            "Keine erfundenen Zusagen, Mengen, Termine oder Antworten auf Kundenfragen. "
            "Wenn kein solcher Hinweis vorliegt, antworte exakt mit LEER. "
            "Gib ausschließlich den Zusatztext zurück, maximal zwei Sätze.\n\n"
            f"Käufernotiz:\n{context.buyer_note}"
        )
        with httpx.Client(timeout=30.0) as client:
            response = client.post(
                "https://api.openai.com/v1/responses",
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={"model": "gpt-4.1-mini", "input": prompt, "max_output_tokens": 180},
            )
            response.raise_for_status()
            payload = response.json()
        parts = [
            str(item.get("text") or "")
            for output in payload.get("output", [])
            if isinstance(output, dict)
            for item in output.get("content", [])
            if isinstance(item, dict) and item.get("type") == "output_text"
        ]
        suggestion = "\n".join(parts).strip()
        return "" if suggestion.upper() == "LEER" else suggestion

    def generate_pdf(self, context: DeliveryNoteContext) -> Path:
        from xw_office.services.sendungen.service import OffeneSendungenService, SendungProductLine

        root = Path(__file__).resolve().parents[4]
        out_dir = root / "state" / "generated" / "lieferscheine"
        out_dir.mkdir(parents=True, exist_ok=True)
        stem = self._safe_part(context.order_reference or context.invoice_number, "rechnung")
        out_path = out_dir / f"lieferschein_{stem}_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}.pdf"

        data = OffeneSendungenService.delivery_note_bytes(
            invoice_number=context.invoice_number,
            order_number=context.order_reference,
            address_lines=list(context.address_lines),
            products=[SendungProductLine(
                quantity=item.quantity, name=item.name, sku=item.sku, note=item.note,
            ) for item in context.products],
            short_note="\n".join(filter(None, (context.buyer_note, context.manual_note))),
            show_conditions=False,
        )
        out_path.write_bytes(data)
        return out_path

    @staticmethod
    def _safe_part(value: object, fallback: str) -> str:
        text = re.sub(r"[^\w.-]+", "_", str(value or "").strip(), flags=re.UNICODE).strip("._")
        return (text or fallback)[:80]
