"""Bind exact packing versions to their shipment and its queued documents."""
from dataclasses import asdict, replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from xw_office.models.shipping_ledger import ShippingDocument, ShippingPrint
from xw_office.repositories.shipping_ledger import Original, Scope, ShippingLedger, Stored, fingerprint
from xw_office.services.plc import documents
from xw_office.services.plc.label_archive import PlcLabelArchive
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


def reissue(ledger: ShippingLedger, scope: Scope, root: Path, path: Path, checksum: str) -> Stored:
    source = _reissue_source(ledger, scope, path, checksum)
    if path.parent != root:
        raise ValueError("Falscher Archivpfad")
    manifest = json.loads(source.manifest)
    contexts = restore(json.dumps(manifest["contexts"]))
    if fingerprint("packing_list", snapshot(contexts)) != source.snapshot:
        raise ValueError("Gesicherter Packlistenstand widersprüchlich")
    manifest["reissue_of"] = source.id
    origin = Original("packing_reissue", fingerprint("packing_reissue", source.id), json.dumps(manifest))
    return ledger.store(scope, origin, root, lambda: PackingListService().generate_pdf(
        contexts, output_dir=root, reissue_of=source.version
    ))


def _reissue_source(ledger: ShippingLedger, scope: Scope, path: Path, checksum: str) -> ShippingDocument:
    if path.exists():
        raise ValueError("Original ist verfügbar")
    records = ledger.originals(scope)
    originals = [row for row in records if (row.kind, row.archive_key, row.sha256) == ("packing_list", path.name, checksum)]
    if len(originals) != 1:
        raise ValueError("Neuausgabe benötigt eindeutigen Nachweis")
    return originals[0]


def archive(ledger: ShippingLedger, scope: Scope, kind: str, key: str, path: Path) -> Stored:
    origin = Original(kind, fingerprint(kind, key), "{}", key)
    stored = ledger.store(scope, origin, path.parent, lambda: path)
    if stored.sha256 != documents.digest(path):
        raise ValueError("Abweichende Archivversion")
    return stored


def check_archive(ledger: ShippingLedger, scope: Scope, archive: PlcLabelArchive,
                  order: str, invoice: str) -> None:
    originals = {(row.kind, row.archive_key): row.sha256 for row in ledger.originals(scope)}
    labels = archive.find_all_for_invoice(order_reference=order, invoice_number=invoice)
    lists = archive.find_packing_lists_for_invoice(order_reference=order, invoice_number=invoice)
    for kind, paths in (("label", labels), ("packing_list", lists)):
        for path in paths:
            if originals.get((kind, path.name)) != documents.digest(path):
                raise ValueError(f"{path.name} ohne eindeutigen Nachweis")


def preflight(contexts: tuple[PackingListContext, ...]) -> None:
    with TemporaryDirectory() as directory:
        PackingListService().generate_pdf(contexts, output_dir=Path(directory))


def original_for_print(ledger: ShippingLedger, scope: Scope, path: Path, kind: str = "packing_list") -> Stored:
    rows = [row for row in ledger.originals(scope) if (row.archive_key, row.kind) == (path.name, kind)]
    if len(rows) != 1:
        raise ValueError("Original ohne eindeutigen Nachweis · Belege prüfen")
    row = rows[0]
    return Stored(row.id, documents.verify(path, row.sha256), row.sha256, row.version)


def check_printed(ledger: ShippingLedger, scope: Scope, contexts: tuple[PackingListContext, ...],
                  root: Path | None = None) -> str:
    jobs = ledger.jobs(scope)
    key = fingerprint("packing_list", snapshot(contexts))
    originals = ledger.originals(scope)
    if root is not None:
        _verify_matching_version(originals, root, key)
    unlinked = [row for row in originals if not row.shipment_key]
    printed = _printed_version(unlinked, jobs, contexts[0].invoice_number)
    if printed is None:
        return ""
    if printed.snapshot == key:
        return f"Packliste bereits eingereiht · Version {printed.version}"
    versions = {row.snapshot: f"Version {row.version}" for row in unlinked}
    version = versions.get(key, "neue Fassung")
    raise ValueError(f"Packliste veraltet · Version {printed.version} · {version} prüfen und drucken")


def _printed_version(rows: list[ShippingDocument], jobs: dict[str, list[ShippingPrint]],
                     invoice: str) -> ShippingDocument | None:
    versions = []
    for row in rows:
        if row.kind != "packing_list" or row.id not in jobs:
            continue
        _check_jobs(jobs[row.id])
        if _invoice_number(row) == invoice:
            versions.append(row)
    return next(iter(versions), None)


def _invoice_number(row: ShippingDocument) -> str:
    return str(json.loads(row.manifest)["contexts"][0]["invoice_number"])


def _verify_matching_version(originals: list[ShippingDocument], root: Path, key: str) -> None:
    for row in originals:
        if (row.kind, row.snapshot) != ("packing_list", key):
            continue
        path = root / row.archive_key
        if not path.resolve().is_relative_to(root.resolve()):
            raise ValueError("Ungültiger Archivschlüssel")
        documents.verify(path, row.sha256)


def _check_jobs(jobs: list[ShippingPrint]) -> None:
    if not all(job.job_id for job in jobs):
        raise ValueError("Druckausgang unklar · Warteschlange prüfen")
