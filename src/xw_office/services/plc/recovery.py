"""Resume only archived PLC responses. No transport client is used here."""
from collections.abc import Callable
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from pathlib import Path

from xw_office.repositories.plc_shipment import PlcShipmentRepository
from xw_office.repositories.shipping_ledger import fingerprint
from xw_office.services.plc import shipment_documents
from xw_office.services.plc.documents import verify
from xw_office.services.plc.label_archive import PlcLabelArchive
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
        )

    def encode(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)

    def verify_files(self, archive: PlcLabelArchive) -> Path:
        root = archive.for_mode(self.mode).packing_lists_dir.parent
        if Path(self.label).name != self.label or Path(self.customs).name != self.customs:
            raise ValueError("Ungültiger Archivschlüssel")
        if self.customs:
            verify(root / "customs" / self.customs, self.customs_checksum)
        return verify(root / self.label, self.checksum)


def resume(repo: PlcShipmentRepository, archive: PlcLabelArchive, plan: Recovery,
           submit: Callable[[Path, str, str], str]) -> dict[str, str]:
    if plan.encode() not in repo.pending(plan.invoice_id, plan.mode):
        raise ValueError("Nachbereitung bereits abgeschlossen oder fremde Sendung")
    label = plan.verify_files(archive)
    scope = repo.scope(plan.invoice_id, plan.mode)
    ledger = repo.ledger
    document = shipment_documents.archive(ledger, scope, "label", plan.key, label)
    job = ledger.queue(document, lambda path: submit(path, plan.reference, "label"))
    repo.mark_print_queued(plan.key, job)
    jobs = {"label": job}
    if plan.customs:
        original = label.parent / "customs" / plan.customs
        derivative = original.parent / "print_ready" / (original.stem + " - A5.pdf")
        versions = [row for row in ledger.originals(scope)
                    if row.kind == "customs_print" and row.shipment_key == plan.key]
        if len(versions) != 1:
            raise ValueError("Zoll-Druckfassung prüfen")
        verify(derivative, versions[0].sha256)
        customs = shipment_documents.archive(ledger, scope, "customs_print", plan.key, derivative)
        jobs["customs"] = ledger.queue(customs, lambda path: submit(path, plan.reference, "customs"))
    contexts = shipment_documents.restore(plan.packing)
    if len(contexts) == 1:
        saved = [row for row in ledger.originals(scope)
                 if row.snapshot == fingerprint("packing_list", plan.packing)]
        if saved:
            packing = shipment_documents.packing(ledger, scope, label.parent / "packlists", contexts, plan.key)
            repo.set_packing_pdf_sha256(plan.key, packing.sha256)
    if len(contexts) > 1:
        packing = shipment_documents.packing(ledger, scope, label.parent / "packlists", contexts, plan.key)
        repo.set_packing_pdf_sha256(plan.key, packing.sha256)
        jobs["packing_list"] = ledger.queue(packing, lambda path: submit(path, plan.reference, "packing_list"))
    repo.finish_recovery(plan.key)
    return jobs
