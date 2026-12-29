"""Search parcel contents and unassigned codes without guessing a package."""
from collections.abc import Iterator
from itertools import groupby
from pathlib import Path

from xw_office.repositories.plc_shipment import PlcParcelEvidence
from xw_office.ui.modules.rechnungen.parcel_heading import status_text


SearchRow = tuple[int, str, tuple[str, int | None]]


def matches_filter(entry: PlcParcelEvidence, mode: int) -> bool:
    types = {event.event_type for event in entry.events}
    return (True, not entry.tracking_code, not types.intersection({"ANA", "ANI", "ZUS"}), "ZUS" in types, False)[mode]


def _parcel_text(entry: PlcParcelEvidence, search: str) -> str:
    contents = " · ".join(f"{item.get('quantity')} × {item.get('name')}" for item in entry.contents)
    fields = [entry.reference, entry.tracking_code, contents, *(str(i.get("sku") or "") for i in entry.contents)]
    if not any(search in field.casefold() for field in fields):
        return ""
    status = status_text(entry).split(" · ")[0]
    label = f"Paket {entry.package_number}/{entry.package_count}" if entry.package_number else "Labelvorgang"
    if not entry.package_number and entry.available_codes:
        label += f" · {entry.available_codes[0]}"
    return (
        f"{entry.reference} · {entry.created_at:%d.%m.%Y} · {label}"
        f"\n{contents or 'Inhalt unbekannt'}\n{entry.tracking_code or 'Zuordnung offen'} · {status}"
    )


def _unassigned(shipment: list[tuple[int, PlcParcelEvidence]], search: str) -> list[str]:
    confirmed = {item.tracking_code for _, item in shipment}
    return [code for code in shipment[0][1].available_codes if code not in confirmed and search in code.casefold()]


def matching_rows(entries: list[PlcParcelEvidence], search: str, mode: int) -> Iterator[SearchRow]:
    for _, group in groupby(enumerate(entries), key=lambda pair: pair[1].shipment_id):
        yield from _shipment_rows(list(group), search, mode)


def _shipment_rows(shipment: list[tuple[int, PlcParcelEvidence]], search: str, mode: int
                   ) -> Iterator[SearchRow]:
    visible = [(index, entry) for index, entry in shipment if matches_filter(entry, mode)]
    if not visible:
        return
    matches = [(index, _parcel_text(entry, search), (entry.shipment_id, entry.package_number))
               for index, entry in visible]
    hits = [row for row in matches if row[1]]
    if hits or mode not in (0, 1, 2):
        yield from hits
        return
    codes = _unassigned(shipment, search)
    if codes:
        index, entry = shipment[0]
        yield -index - 1, f"{entry.reference} · Code ohne Paketzuordnung\n{', '.join(codes)}", (entry.shipment_id, None)


def label_index(files: list[tuple[Path, str]], entry: PlcParcelEvidence) -> int:
    if not entry.label_sha256:
        return -1
    matches = [i for i, (_, checksum) in enumerate(files) if checksum == entry.label_sha256]
    return matches[0] if len(matches) == 1 else -1
