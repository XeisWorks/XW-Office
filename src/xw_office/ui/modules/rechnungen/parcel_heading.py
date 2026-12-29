"""Source-specific dates and status for the selected parcel."""
import html

from xw_office.repositories.plc_shipment import PlcParcelEvidence
from xw_office.ui.modules.rechnungen.parcel_details import local_time, event_time


def heading(entry: PlcParcelEvidence, prints: dict[str, str], corrections: dict[tuple[str, int], str]) -> str:
    parcel = f"Paket {entry.package_number}" if entry.package_number else "Labelvorgang · Paketinhalt unbekannt"
    title = f"<h3>{html.escape(entry.reference)} · {parcel}</h3>"
    origin = "Reservierung" if entry.responded_at else "Anlage des Datensatzes"
    title += f"<b>{status_text(entry)}</b><br>{origin} · {local_time(entry.created_at)}"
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
        delivery = f"Zugestellt · XML · {event_time(entry, 'ZUS')}"
        return delivery if "ANA" in types else delivery + " · Annahmezeit unbekannt"
    if "ANA" in types:
        return f"Post-Annahme · XML · {event_time(entry, 'ANA')}"
    if "ANI" in types:
        return f"Annahme im Ausland · XML · {event_time(entry, 'ANI')}"
    if "AVI" in types:
        return "Angekündigt · Übergabe nicht belegt"
    if entry.code_conflict:
        return "Codekonflikt · Zuordnung prüfen"
    return "Keine Postdaten · Annahme offen"
