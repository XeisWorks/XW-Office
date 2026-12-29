"""Scanner targets for visible parcels with pending code assignments."""
from collections.abc import Iterator

from xw_office.repositories.plc_shipment import PlcParcelEvidence


def scanner_choices(entries: list[PlcParcelEvidence]) -> Iterator[tuple[tuple[str, int], str]]:
    for entry in entries:
        if not entry.package_number:
            continue
        if entry.available_codes and not entry.tracking_code:
            yield (entry.shipment_id, entry.package_number), f"{entry.reference} · Paket {entry.package_number}"
