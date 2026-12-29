"""Explicit compensation of a documented parcel assignment."""
import html

from PySide6.QtWidgets import QInputDialog, QMessageBox, QWidget

from xw_office.repositories.plc_shipment import PlcParcelEvidence, PlcShipmentRepository
from xw_office.repositories.shipping_adjustments import KIND, Reversal


def notes(repo: PlcShipmentRepository, invoice_id: str) -> dict[tuple[str, int], str]:
    result: dict[tuple[str, int], str] = {}
    for row in repo.ledger.changes(repo.scope(invoice_id), KIND):
        key = str(row["shipment"]), int(str(row["package"]))
        message = (f"Gegenbuchung · {row['time']} · {row['line_id']} · "
                   f"Basis {row['base']} · Gratis {row['bonus']} · Beleg {row['proof']} · {row['reason']}")
        result[key] = result.get(key, "") + "<br>" + html.escape(message)
    return result


def available(entry: PlcParcelEvidence, mode: str, has_archive: bool) -> bool:
    if not all((mode == "LIVE", has_archive, entry.contents)):
        return False
    return all(all((row.get("line_id"), "base" in row, "bonus" in row)) for row in entry.contents)


def _evidence(parent: QWidget, title: str) -> tuple[str, str] | None:
    proof, ok = QInputDialog.getText(parent, title, "Beleg für Korrektur oder Storno")
    if not ok or not proof.strip():
        return None
    reason, ok = QInputDialog.getText(parent, title, "Begründung")
    if not ok or not reason.strip():
        return None
    return proof, reason


def choose(parent: QWidget, entry: PlcParcelEvidence) -> Reversal | None:
    title = "Zuordnung korrigieren"
    items = list(entry.contents)
    choices = [f"{i} · {row['line_id']} · {row.get('name')} · {row.get('display_quantity') or row['quantity']}"
               for i, row in enumerate(items, 1)]
    whole = "Ganzes Paket · alle Positionen"
    choice, ok = QInputDialog.getItem(parent, title, "Gegenbuchung für", [*choices, whole], 0, False)
    if not ok:
        return None
    selected = items if choice == whole else [items[choices.index(choice)]]
    evidence = _evidence(parent, title)
    if evidence is None:
        return None
    proof, reason = evidence
    lines = tuple(str(row["line_id"]) for row in selected)
    quantities = "\n".join(f"{row['line_id']} · Basis −{row['base']} · Gratis −{row['bonus']}" for row in selected)
    message = (f"{entry.reference} · Paket {entry.package_number}\n{quantities}\n\n"
               f"Beleg {proof}\n{reason}\n\nNur Versandmengen korrigieren. Kein PLC-Storno. "
               "Danach Rechnung neu öffnen.")
    if QMessageBox.question(parent, title, message, QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                            QMessageBox.StandardButton.Cancel) != QMessageBox.StandardButton.Yes:
        return None
    return Reversal(entry.shipment_id, entry.package_number, lines, proof, reason)


def swap_target(entries: list[PlcParcelEvidence], entry: PlcParcelEvidence, code: str) -> PlcParcelEvidence | None:
    return next((e for e in entries if e.shipment_id == entry.shipment_id
                 and e.tracking_code == code and e.package_number != entry.package_number), None)


def confirm_swap(parent: QWidget, entry: PlcParcelEvidence, other: PlcParcelEvidence) -> bool:
    return QMessageBox.question(
        parent, "Codes tauschen",
        f"Paket {entry.package_number} · {entry.tracking_code} ↔ Paket {other.package_number} · {other.tracking_code}",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Cancel,
    ) == QMessageBox.StandardButton.Yes
