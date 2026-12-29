"""Bind exact packing versions to their shipment and its queued documents."""
from dataclasses import asdict, replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from xw_office.repositories.shipping_ledger import Original, Scope, ShippingLedger, Stored, fingerprint
from xw_office.services.plc import documents
from xw_office.services.plc.packing_list import PackingListContext, PackingListItem, PackingListService


def snapshot(contexts: tuple[PackingListContext, ...]) -> str:
    return json.dumps([asdict(replace(c, customer_name="")) for c in contexts], ensure_ascii=False, sort_keys=True)


def restore(data: str) -> tuple[PackingListContext, ...]:
    return tuple(
        PackingListContext(**{**row, "items": tuple(PackingListItem(**item) for item in row["items"])})
        for row in json.loads(data)
    )


def packing(ledger: ShippingLedger, scope: Scope, root: Path, contexts: tuple[PackingListContext, ...],
            shipment_key: str | None = None) -> Stored:
    content = snapshot(contexts)
    service = PackingListService()
    pages = [
        {"package": section[0].package_number, "page": index // 2 + 1, "half": index % 2 + 1}
        for index, section in enumerate(service._sections(contexts))
    ]
    manifest = json.dumps({"contexts": json.loads(content), "pages": pages}, ensure_ascii=False)
    origin = Original("packing_list", fingerprint("packing_list", content), manifest, shipment_key)
    return ledger.store(scope, origin, root, lambda: service.generate_pdf(contexts, output_dir=root))


def archive(ledger: ShippingLedger, scope: Scope, kind: str, key: str, path: Path) -> Stored:
    origin = Original(kind, fingerprint(kind, key), "{}", key)
    stored = ledger.store(scope, origin, path.parent, lambda: path)
    if stored.sha256 != documents.digest(path):
        raise ValueError("Abweichende Archivversion")
    return stored


def preflight(contexts: tuple[PackingListContext, ...]) -> None:
    with TemporaryDirectory() as directory:
        PackingListService().generate_pdf(contexts, output_dir=Path(directory))


def original_for_print(ledger: ShippingLedger, scope: Scope, path: Path, kind: str = "packing_list") -> Stored:
    rows = [row for row in ledger.originals(scope) if row.archive_key == path.name and row.kind == kind]
    if len(rows) != 1:
        raise ValueError("Original ohne eindeutigen Nachweis · Belege prüfen")
    row = rows[0]
    return Stored(row.id, documents.verify(path, row.sha256), row.sha256, row.version)


def check_printed(ledger: ShippingLedger, scope: Scope, contexts: tuple[PackingListContext, ...]) -> str:
    jobs = ledger.jobs(scope)
    key = fingerprint("packing_list", snapshot(contexts))
    for row in ledger.originals(scope):
        if row.kind != "packing_list" or row.shipment_key or row.id not in jobs:
            continue
        if row.snapshot == key:
            return f"Packliste bereits eingereiht · Version {row.version}"
        raise ValueError(f"Packliste veraltet · Version {row.version} · aktuelle Fassung prüfen und drucken")
    return ""
