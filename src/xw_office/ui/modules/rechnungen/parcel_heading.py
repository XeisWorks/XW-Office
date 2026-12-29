"""Source-specific dates and status for the selected parcel."""
import html

from xw_office.repositories.plc_shipment import PlcParcelEvidence
from xw_office.ui.modules.rechnungen.parcel_details import local_time


def heading(entry: PlcParcelEvidence, prints: dict[str, str], corrections: dict[tuple[str, int], str]) -> str:
    title = f"<h3>{html.escape(entry.reference)} · Paket {entry.package_number}</h3>"
    title += f"<b>{status_text(entry)}</b><br>Reservierung · {local_time(entry.created_at)}"
    if entry.responded_at:
        title += f"<br>PLC-Antwort · {local_time(entry.responded_at)}"
    if entry.printed_at:
        title += f"<br>Druck bestätigt · {local_time(entry.printed_at)}"
    for key in (entry.label_sha256, entry.packing_pdf_sha256):
        if key and prints.get(key):
            title += "<br>" + prints[key]
    return title + corrections.get((entry.shipment_id, entry.package_number), "")

def status_text(entry: PlcParcelEvidence) -> str:
    types = {event.event_type for event in entry.events}
    if "ZUS" in types:
        return "Zugestellt · XML" if "ANA" in types else "Zugestellt · XML · Annahmezeit unbekannt"
    if "ANA" in types:
        return "Post-Annahme · XML"
    if "ANI" in types:
        return "Annahme im Ausland · XML"
    if "AVI" in types:
        return "Angekündigt · Übergabe nicht belegt"
    return "Keine Postdaten · Annahme offen"
