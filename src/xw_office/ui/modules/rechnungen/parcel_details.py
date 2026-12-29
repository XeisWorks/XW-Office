"""Render one package, retaining post source times and the carrier event codes."""
import html
from datetime import datetime
from itertools import groupby
from zoneinfo import ZoneInfo
from urllib.parse import quote

from xw_office.repositories.plc_shipment import PlcParcelEvidence
from xw_office.services.post_tracking import PostTrackingEvent


def parcel_html(entry: PlcParcelEvidence) -> str:
    title = f"Paket {entry.package_number}/{entry.package_count}" if entry.package_number else "Keine Paketzuordnung"
    if entry.weight_kg is not None:
        title += f" · {entry.weight_kg} kg"
    contents = _contents(entry)
    tracking = tracking_link(entry)
    pdf_note = "Packlisten-Prüfsumme hinterlegt" if entry.packing_pdf_sha256 else "Kein Packlisten-PDF nachgewiesen"
    accepted = event_time(entry, "ANA")
    accepted_abroad = event_time(entry, "ANI")
    delivered = event_time(entry, "ZUS")
    acceptance_note = (
        "Post-Annahme: " + accepted + " · XML"
        if accepted else "Post-Annahme: nicht aus importierten Ereignissen belegt"
    )
    if accepted_abroad:
        acceptance_note += "<br>Annahme im Ausland: " + accepted_abroad + " · XML"
    delivery_note = (
        "Zustellung: " + delivered + " · XML"
        if delivered else "Zustellung: nicht aus importierten Ereignissen belegt"
    )
    return (
        f"<h4>{html.escape(title)}</h4><ul>{contents}</ul>"
        f"<p>Tracking: {tracking}<br>{pdf_note}<br>{acceptance_note}<br>{delivery_note}<br>"
        + ("Offizielle Details über den Tracking-Link prüfen." if entry.tracking_code else "")
        + "</p>" + event_notes(entry)
    )


def _contents(entry: PlcParcelEvidence) -> str:
    return "".join(
        "<li>" + html.escape(str(item.get("display_quantity") or item.get("quantity") or "?"))
        + " × " + html.escape(str(item.get("name") or "Unbekannt"))
        + (f" ({html.escape(str(item.get('sku')))})" if item.get("sku") else "")
        + "</li>"
        for item in entry.contents
    ) or "<li>Kein Produktinhalt erfasst</li>"


def event_notes(entry: PlcParcelEvidence) -> str:
    if not entry.events:
        return "<p>Keine Post-Ereignisse importiert</p>"
    parts = ["<p>Post-Ereignisse (Zeit laut Originaldatei)</p>"]
    for has_zone, events in groupby(entry.events, key=lambda event: event.source_datetime.tzinfo is not None):
        heading = "Mit Zeitzone" if has_zone else "Ohne Zeitzone"
        parts.append(f"<b>{heading}</b><ul>{_event_rows(tuple(events))}</ul>")
    return "".join(parts)


_EVENT_NAMES = {
    "AVI": "Elektronisch angekündigt (AVI)",
    "ANA": "Post-Annahme (ANA)",
    "ANI": "Annahme im Ausland (ANI)",
    "ZUS": "Zustellung (ZUS)",
}


def _event_rows(events: tuple[PostTrackingEvent, ...]) -> str:
    return "".join(
        "<li>" + html.escape(event.source_time or event.occurred_at.isoformat())
        + " · " + html.escape(_EVENT_NAMES.get(event.event_type, event.event_type))
        + (" / " + html.escape(event.event_reason) if event.event_reason else "")
        + (" · " + html.escape(event.event_city or event.event_postal_code)
           if event.event_city or event.event_postal_code else "")
        + " · XML-SHA-256 " + html.escape(event.source_sha256) + "</li>"
        for event in events
    )


def event_time(entry: PlcParcelEvidence, kind: str) -> str:
    """Compare only within a common time basis. Never infer an offset for naive XML."""
    groups: dict[bool, list[datetime]] = {}
    for event in entry.events:
        if event.event_type != kind:
            continue
        source = event.source_datetime
        groups.setdefault(source.tzinfo is not None, []).append(source)
    choose = max if kind == "ZUS" else min
    return " / ".join(local_time(choose(times)) for times in groups.values())


def _assignment(entry: PlcParcelEvidence) -> str:
    if entry.confirmed_at:
        return " (vom Bediener bestätigt am " + html.escape(local_time(entry.confirmed_at)) + ")"
    if entry.code_assignment == "single_parcel":
        return " (eindeutig: ein Paket)"
    return " (bestätigt)"


def tracking_link(entry: PlcParcelEvidence) -> str:
    if entry.code_conflict and not entry.tracking_code:
        return "Code mehrfach vergeben · Zuordnung prüfen"
    if entry.tracking_code:
        code = html.escape(entry.tracking_code)
        url = "https://www.post.at/v2/tnt/sendungssuche?snr=" + quote(entry.tracking_code)
        assignment = _assignment(entry)
        tracking = f'<a href="{html.escape(url, quote=True)}">{code}</a>{assignment}'
    else:
        tracking = "Noch nicht zugeordnet"
        if entry.available_codes:
            tracking += " · PLC-Codes dieser Sendung: " + ", ".join(
                html.escape(code) for code in entry.available_codes
            )
    return tracking


def local_time(value: datetime) -> str:
    if value.tzinfo is None:
        return value.strftime("%d.%m.%Y %H:%M") + " · ohne Zeitzone"
    return value.astimezone(ZoneInfo("Europe/Vienna")).strftime("%d.%m.%Y %H:%M · Wien (%Z)")


def correction_notes(changes: list[dict[str, object]]) -> dict[tuple[str, int], str]:
    notes: dict[tuple[str, int], str] = {}
    for change in changes:
        key = str(change["shipment"]), int(str(change["package"]))
        timestamp = str(change.get("time") or "Zeit unbekannt")
        text = f"Korrektur · {timestamp} · {change['before']} → {change['after']} · {change['reason']}"
        notes[key] = notes.get(key, "") + "<br>" + html.escape(text)
    return notes
