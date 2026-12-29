"""Read the mode-specific archive and shared document history off the UI thread."""
from dataclasses import dataclass
from pathlib import Path

from xw_office.models.shipping_ledger import ShippingDocument, ShippingPrint
from xw_office.repositories.plc_shipment import PlcParcelEvidence, PlcShipmentRepository
from xw_office.repositories.shipping_ledger import Scope
from xw_office.services.plc import documents
from xw_office.services.plc.label_archive import PlcLabelArchive
from xw_office.ui.modules.rechnungen.parcel_details import local_time


@dataclass(frozen=True)
class EvidenceArchive:
    archive: PlcLabelArchive
    reference: str
    invoice: str

    def load(self, repo: PlcShipmentRepository, scope: Scope, entries: list[PlcParcelEvidence]
             ) -> tuple[list[tuple[Path, str]], dict[str, str], set[Path]]:
        paths = self._candidates(repo, scope)
        originals = repo.ledger.originals(scope)
        jobs = repo.ledger.jobs(scope)
        history = {row.sha256: _print_notes(row, jobs.get(row.id, [])) for row in originals}
        versions = {self._path(row): row.sha256 for row in originals}
        known = {value for entry in entries for value in (entry.label_sha256, entry.packing_pdf_sha256)}
        files = []
        missing = set()
        for path in dict.fromkeys([*paths, *versions]):
            if not path.is_file():
                missing.add(path)
            checksum = "" if path in missing else documents.digest(path)
            files.append((path, versions.get(path, checksum if checksum in known else "")))
        return files, history, missing

    def _candidates(self, repo: PlcShipmentRepository, scope: Scope) -> list[Path]:
        try:
            repo.check_identity(scope.invoice_id, self.invoice, self.reference)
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


def _print_notes(row: ShippingDocument, jobs: list[ShippingPrint]) -> str:
    kind = {"label": "Label", "packing_list": "Packliste", "customs_print": "Zoll"}.get(row.kind, "Dokument")
    notes = []
    for job in jobs:
        note = f"{kind} · V{row.version} · "
        note += f"eingereiht {local_time(job.queued)}" if job.queued else "Druckausgang unklar"
        if job.confirmed:
            note += f" · bestätigt {local_time(job.confirmed)}"
        notes.append(note)
    return "<br>".join(notes)


def original_index(files: list[tuple[Path, str]], entry: PlcParcelEvidence) -> int:
    for expected in (entry.packing_pdf_sha256, entry.label_sha256):
        if expected:
            matches = [i for i, (_, checksum) in enumerate(files) if checksum == expected]
            if len(matches) == 1:
                return matches[0]
    return -1
