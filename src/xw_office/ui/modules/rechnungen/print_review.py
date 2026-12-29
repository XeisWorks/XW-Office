"""Explicit reconciliation of an ambiguous shipping print job."""
import html
from collections.abc import Callable
from pathlib import Path

from PySide6.QtWidgets import QInputDialog, QMessageBox, QWidget

from xw_office.repositories.shipping_print import PrintEvidence
from xw_office.repositories.shipping_ledger import Scope, ShippingLedger
from xw_office.services.plc.documents import verify
from xw_office.ui.widgets.actions import ActionButton
from xw_office.models.shipping_ledger import ShippingDocument, ShippingPrint
from xw_office.ui.modules.rechnungen.parcel_details import local_time


def button(callback: Callable[[], None]) -> ActionButton:
    return _action("Druck abgleichen", "check", callback)


def reissue_button(callback: Callable[[], None]) -> ActionButton:
    return _action("Neuausgabe", "draft", callback)


def _action(title: str, icon: str, callback: Callable[[], None]) -> ActionButton:
    action = ActionButton(title, icon)
    action.setAutoDefault(False)
    action.hide()
    action.clicked.connect(callback)
    return action


def save(ledger: ShippingLedger, scope: Scope, path: Path, evidence: PrintEvidence) -> None:
    verify(path, evidence.checksum)
    ledger.reconcile_print(scope, evidence)


def request(parent: QWidget, path: Path, checksum: str, pending: tuple[str, str]) -> PrintEvidence | None:
    title = "Druckauftrag abgleichen"
    job, ok = QInputDialog.getText(parent, title, "Nachgewiesene Auftrags-ID")
    if not ok or not job.strip():
        return None
    source, ok = QInputDialog.getText(parent, title, "Quelle des Nachweises")
    if not ok or not source.strip():
        return None
    message = (f"{path.name}\nSHA-256 {checksum}\n\nAuftrag {job} · {source}\n\n"
               "Zuordnung bestätigen? Kein erneuter Druck.")
    if QMessageBox.question(parent, title, message, QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                            QMessageBox.StandardButton.Cancel) != QMessageBox.StandardButton.Yes:
        return None
    document, claim = pending
    return PrintEvidence(claim, document, checksum, job, source)


def print_notes(row: ShippingDocument, jobs: list[ShippingPrint],
                 reviews: dict[str, dict[str, object]]) -> str:
    kind = {"label": "Label", "packing_list": "Packliste", "customs_print": "Zoll"}.get(row.kind, "Dokument")
    notes = []
    for job in jobs:
        note = f"{kind} · V{row.version} · "
        note += _job_note(job, reviews.get(job.claim))
        if job.confirmed:
            note += f" · bestätigt {local_time(job.confirmed)}"
        notes.append(note)
    return "<br>".join(notes)


def _job_note(job: ShippingPrint, review: dict[str, object] | None) -> str:
    if review:
        return html.escape(f"Auftrag {review['job']} · Abgleich {review['time']} · {review['source']}")
    if not job.job_id:
        return "Druckausgang unklar"
    return f"eingereiht {local_time(job.queued)}" if job.queued else "Einreihzeit unbekannt"


def can_reissue(path: Path, checksum: str, missing: bool) -> bool:
    return all((missing, checksum, path.parent.name == "packlists", " - Packlisten - " in path.name))


def document_title(path: Path, checksum: str) -> str:
    if not checksum:
        return f"Archivkandidat · {path.name}"
    if " - Neuausgabe - " in path.name:
        return f"Neuausgabe · {path.stem.split(' - ')[0]}"
    if path.parent.name == "packlists":
        return f"Packliste · {path.stem.split(' - ')[0]} · {path.stem.rsplit(' - ', 1)[-1]}"
    return f"Original · {path.stem}"


def document_open_text(path: Path, checksum: str) -> str:
    if not checksum:
        return "Archivkandidat öffnen"
    return "Neuausgabe öffnen" if " - Neuausgabe - " in path.name else "Original öffnen"
