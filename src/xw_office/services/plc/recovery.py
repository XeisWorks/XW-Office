"""Resume only archived PLC responses. No transport client is used here."""
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
import json
import os
from pathlib import Path

from xw_office.repositories.plc_shipment import PlcShipmentRepository
from xw_office.repositories.shipping_ledger import fingerprint, Stored
from xw_office.repositories.shipping_print import check_print_state
from xw_office.services.plc import shipment_documents
from xw_office.services.plc.documents import verify
from xw_office.services.plc.customs_document import PlcCustomsPrintDetails, build_customs_a5_print_pdf, customs_a5_print_path
from xw_office.services.plc.label_archive import PlcLabelArchive, save_original
from xw_office.services.plc.models import PlcShipmentDraft
from xw_office.services.plc.packing_list import PackingListContext
from xw_office.services.plc.webservice import PlcWebserviceResult


@dataclass(frozen=True)
class Recovery:
    key: str
    invoice_id: str
    mode: str
    reference: str
    label: str
    checksum: str
    packing: str
    customs: str = ""
    customs_checksum: str = ""
    print_checksum: str = ""
    customs_required: bool = False

    @classmethod
    def from_response(cls, archive: PlcLabelArchive, shipment: PlcShipmentDraft,
                      response: PlcWebserviceResult, contexts: tuple[PackingListContext, ...]) -> "Recovery":
        target = archive.for_mode(shipment.mode)
        customs = response.shipment_documents
        return cls(
            shipment.request_fingerprint(), shipment.invoice_id, shipment.mode, shipment.reference,
            target.path_for(shipment).name, sha256(response.pdf_bytes).hexdigest(),
            shipment_documents.snapshot(contexts),
            target.customs_path_for(shipment).name if customs else "",
            sha256(customs).hexdigest() if customs else "",
            customs_required=shipment.country_group == "NON_EU",
        )

    def encode(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)

    def stage(self, archive: PlcLabelArchive, response: PlcWebserviceResult,
              details: PlcCustomsPrintDetails | None = None) -> "Recovery":
        directory = self._stage_dir(archive)
        save_original(directory / "label.pdf", response.pdf_bytes)
        if self.customs:
            save_original(directory / "customs.pdf", response.shipment_documents)
            output = build_customs_a5_print_pdf(response.shipment_documents, details=details)
            save_original(directory / "print.pdf", output)
            return replace(self, print_checksum=sha256(output).hexdigest())
        return self

    def _stage_dir(self, archive: PlcLabelArchive) -> Path:
        root = archive.for_mode(self.mode).packing_lists_dir.parent
        return root / ".pending" / fingerprint(self.key, self.invoice_id)

    def verify_files(self, archive: PlcLabelArchive) -> Path:
        root = archive.for_mode(self.mode).packing_lists_dir.parent
        if Path(self.label).name != self.label or Path(self.customs).name != self.customs:
            raise ValueError("Ungültiger Archivschlüssel")
        directory = self._stage_dir(archive)
        if self.customs:
            original = _publish(directory / "customs.pdf", root / "customs" / self.customs, self.customs_checksum)
            if self.print_checksum:
                _publish(directory / "print.pdf", customs_a5_print_path(original), self.print_checksum)
        return _publish(directory / "label.pdf", root / self.label, self.checksum)


def _publish(staged: Path, target: Path, checksum: str) -> Path:
    if not target.exists():
        verify(staged, checksum)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.link(staged, target)
        except FileExistsError:
            pass
    verify(target, checksum)
    staged.unlink(missing_ok=True)
    return target


def resume(repo: PlcShipmentRepository, archive: PlcLabelArchive, plan: Recovery,
           submit: Callable[[Path, str, str], str]) -> dict[str, str]:
    if not any(Recovery(**json.loads(value)) == plan for value in repo.pending(plan.invoice_id, plan.mode)):
        raise ValueError("Nachbereitung bereits abgeschlossen oder fremde Sendung")
    if plan.customs_required and not plan.customs:
        raise ValueError("PLC-Zolloriginal fehlt · Abgleich erforderlich")
    scope = repo.scope(plan.invoice_id, plan.mode)
    ledger = repo.ledger
    with ledger.transaction(scope.key) as session:
        check_print_state(session, scope.key)
    label = plan.verify_files(archive)
    customs = _customs(repo, plan, label)
    packing = _packing(repo, plan, label)
    document = shipment_documents.archive(ledger, scope, "label", plan.key, label)
    job = ledger.queue(document, lambda path: submit(path, plan.reference, "label"))
    repo.mark_print_queued(plan.key, job)
    jobs = {"label": job}
    if customs:
        jobs["customs"] = ledger.queue(customs, lambda path: submit(path, plan.reference, "customs"))
    if packing and len(shipment_documents.restore(plan.packing)) > 1:
        jobs["packing_list"] = ledger.queue(packing, lambda path: submit(path, plan.reference, "packing_list"))
    repo.finish_recovery(plan.key)
    return jobs


def _customs(repo: PlcShipmentRepository, plan: Recovery, label: Path) -> Stored | None:
    if not plan.customs:
        return None
    original = label.parent / "customs" / plan.customs
    if not plan.print_checksum:
        raise ValueError("Zoll-Druckfassung prüfen")
    derivative = verify(customs_a5_print_path(original), plan.print_checksum)
    scope = repo.scope(plan.invoice_id, plan.mode)
    shipment_documents.archive(repo.ledger, scope, "customs", plan.key, original)
    return shipment_documents.archive(repo.ledger, scope, "customs_print", plan.key, derivative)


def _packing(repo: PlcShipmentRepository, plan: Recovery, label: Path) -> Stored | None:
    contexts = shipment_documents.restore(plan.packing)
    if not contexts:
        return None
    scope = repo.scope(plan.invoice_id, plan.mode)
    if len(contexts) == 1:
        key = fingerprint("packing_list", plan.packing)
        if not any(row.snapshot == key for row in repo.ledger.originals(scope)):
            return None
    document = shipment_documents.packing(repo.ledger, scope, label.parent / "packlists", contexts, plan.key)
    repo.set_packing_pdf_sha256(plan.key, document.sha256)
    return document
