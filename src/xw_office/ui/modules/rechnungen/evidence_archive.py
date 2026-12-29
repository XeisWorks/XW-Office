"""Read the mode-specific archive and shared document history off the UI thread."""
import json
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QUrl

from xw_office.models.shipping_ledger import ShippingDocument, ShippingPrint
from xw_office.repositories.plc_shipment import PlcParcelEvidence, PlcShipmentRepository
from xw_office.repositories.shipping_ledger import Scope
from xw_office.services.plc import documents
from xw_office.services.plc.label_archive import PlcLabelArchive
from xw_office.ui.modules.rechnungen.print_review import print_notes


Pages = dict[Path, dict[int, int]]


def first_pages(row: ShippingDocument) -> dict[int, int]:
    if row.kind != "packing_list":
        return {}
    pages: dict[int, int] = {}
    for section in json.loads(row.manifest).get("pages", []):
        pages.setdefault(section["package"], section["page"])
    return pages


@dataclass(frozen=True)
class EvidenceArchive:
    archive: PlcLabelArchive
    reference: str
    invoice: str

    def load(self, repo: PlcShipmentRepository, scope: Scope, entries: list[PlcParcelEvidence]
             ) -> tuple[list[tuple[Path, str]], dict[str, str], set[Path], dict[Path, tuple[str, str]], Pages]:
        paths = self._candidates(repo, scope)
        originals = repo.ledger.originals(scope)
        jobs = repo.ledger.jobs(scope)
        reviews = {str(row["claim"]): row for row in repo.ledger.changes(scope, "print_review")}
        history = {row.sha256: print_notes(row, jobs.get(row.id, []), reviews) for row in originals}
        pending = self._pending(originals, jobs)
        versions = {self._path(row): row.sha256 for row in originals}
        files, missing = verified_files(paths, versions, entries)
        return files, history, missing, pending, {self._path(row): first_pages(row) for row in originals}

    def _pending(self, originals: list[ShippingDocument], jobs: dict[str, list[ShippingPrint]]
                 ) -> dict[Path, tuple[str, str]]:
        return {self._path(row): (row.id, job.claim) for row in originals
                for job in jobs.get(row.id, []) if not job.job_id}

    def _candidates(self, repo: PlcShipmentRepository, scope: Scope) -> list[Path]:
        try:
            repo.check_identity(scope.invoice_id, self.invoice, self.reference, mode=scope.mode)
        except ValueError:
            if not repo.legacy_archive_candidate(scope, self.invoice, self.reference):
                return []
            name = f"{self.reference} - {self.invoice}.pdf"
            path = self.archive.packing_lists_dir.parent / name
            return [path] if path.name == name and path.is_file() else []
        labels = self.archive.find_all_for_invoice(order_reference=self.reference, invoice_number=self.invoice)
        lists = self.archive.find_packing_lists_for_invoice(order_reference=self.reference, invoice_number=self.invoice)
        return labels + lists

    def _path(self, row: ShippingDocument) -> Path:
        root = self.archive.packing_lists_dir.parent
        base = {"packing_list": self.archive.packing_lists_dir, "packing_reissue": self.archive.packing_lists_dir,
                "customs": root / "customs",
                "customs_print": root / "customs" / "print_ready"}.get(row.kind, root)
        path = base / row.archive_key
        if not path.resolve().is_relative_to(base.resolve()):
            raise ValueError("Ungültiger Archivschlüssel")
        return path


def original_index(files: list[tuple[Path, str]], entry: PlcParcelEvidence) -> int:
    for expected in (entry.packing_pdf_sha256, entry.label_sha256):
        if expected:
            matches = [i for i, (_, checksum) in enumerate(files) if checksum == expected]
            if len(matches) == 1:
                return matches[0]
    return -1


def legacy_hashes(entries: list[PlcParcelEvidence]) -> set[str]:
    return {entry.label_sha256 for entry in entries} | {entry.packing_pdf_sha256 for entry in entries}


def verified_files(paths: list[Path], versions: dict[Path, str], entries: list[PlcParcelEvidence]
                   ) -> tuple[list[tuple[Path, str]], set[Path]]:
    known = legacy_hashes(entries).difference(versions.values())
    files = []
    missing = set()
    for path in dict.fromkeys([*paths, *versions]):
        checksum = versions.get(path, "")
        if not path.is_file():
            missing.add(path)
        elif path not in versions:
            checksum = candidate_checksum(path, known)
        files.append((path, checksum))
    return files, missing


def candidate_checksum(path: Path, known: set[str]) -> str:
    checksum = documents.digest(path)
    return checksum if checksum in known else ""


def document_url(path: Path, checksum: str, pages: Pages, entry: PlcParcelEvidence | None) -> QUrl:
    if checksum:
        documents.verify(path, checksum)
    elif not path.is_file():
        raise ValueError("Original nicht verfügbar")
    url = QUrl.fromLocalFile(str(path))
    if entry is None:
        return url
    if checksum != entry.packing_pdf_sha256:
        return url
    page = pages.get(path, {}).get(entry.package_number)
    if page:
        url.setFragment(f"page={page}")
    return url
