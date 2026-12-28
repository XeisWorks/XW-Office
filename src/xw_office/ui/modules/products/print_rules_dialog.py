"""Review the worker's historical comparison without dispatching print jobs."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import uuid4

from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QSpinBox,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget, QComboBox, QLineEdit, QInputDialog,
)
from sqlalchemy.orm import sessionmaker

from xw_office.core.worker import BackgroundWorker
from xw_office.services.product_hub.print_rules import Rule, classify_variants, list_rules, save_rules
from xw_office.services.product_hub.inventory import InventoryV2Service
from xw_office.services.product_hub.stock_correction import Correction, correct, recent_movements, undo
from xw_office.models.product_hub_inventory import InventoryMovement


def _movement_label(item: InventoryMovement) -> str:
    labels = {
        "inventory.manual.receipt": "Wareneingang", "inventory.manual.damage": "Fehldruck / Schaden",
        "inventory.manual.sample": "Muster / Entnahme", "inventory.manual.reversal": "Gegenbuchung",
        "sale": "Verkauf", "return": "Retoure", "recount": "Zählung",
        "print_run": "Produktion", "import_baseline": "Erstbestand",
    }
    return labels.get(item.source, labels.get(item.reason, item.reason))


def describe(row: Rule) -> str:
    if row.review:
        return _review_hint(row)
    if row.kind == "external_print":
        return "Druckerei · kein Hausdruck"
    data = row.suggestion
    if not data:
        return "Daten fehlen"
    if data.get("status") == "review":
        return "Prüfen"
    if "minimum" not in data:
        return "Nicht anwendbar"
    return _describe_comparison(row)


def _describe_comparison(row: Rule) -> str:
    data = row.suggestion
    comparison = {item["minimum"]: item for item in data["comparison"]}
    winner = comparison[data["minimum"]]
    current = comparison.get(row.minimum)
    if data.get("active_mode") == row.print_mode and data.get("active") == row.minimum:
        current = data.get("active_comparison", current)
    elif row.print_mode == "multiple":
        current = None
    active = f" · aktuell {row.minimum} mit {current['starts']} Starts" if current else ""
    return (
        f"{data['minimum']} · {data['units']} Stück an {data['events']} Verkaufstagen · "
        f"{winner['starts']} statt {comparison[1]['starts']} Starts · Rest {winner['remaining']} · "
        f"{data['start']} bis vor {data['end_exclusive']} · Startbestand 0"
        + (" · wenig Daten" if data["status"] == "low_data" else "")
        + (" · veraltet" if row.stale else "")
        + active
    )


def _review_hint(row: Rule) -> str:
    hints = ["Artikelart prüfen" if not row.kind else "Zuordnung prüfen"]
    if row.print_configured:
        hints.append("Druckprofil vorhanden")
    if row.legacy_evidence:
        hints.append(row.legacy_evidence)
    return " · ".join(hints)


class PrintRulesDialog(QDialog):
    def __init__(self, container: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Lager & Druck")
        self.resize(900, 520)
        self._container = container
        self._rows: list[Rule] = []
        self._worker: BackgroundWorker | None = None
        layout = QVBoxLayout(self)
        filters = QHBoxLayout()
        self._search = QLineEdit()
        self._search.setPlaceholderText("SKU, Ausgabe oder Fach suchen")
        self._filter = QComboBox()
        self._filter.addItems(["Alle", "Ungezählt", "Knapp", "Druckerei", "Prüfen", "Druckprofil", "Altbestand"])
        filters.addWidget(self._search)
        filters.addWidget(self._filter)
        self._kind = QComboBox()
        self._kind.addItems(["Eigendruck", "Druckerei", "Ohne Lagerbewegung"])
        classify = QPushButton("Artikelart zuweisen")
        classify.clicked.connect(self._classify)
        filters.addWidget(self._kind)
        filters.addWidget(classify)
        layout.addLayout(filters)
        self._table = QTableWidget(0, 8)
        self._table.setHorizontalHeaderLabels([
            "SKU", "Ausgabe", "Fach", "Frei / Regal", "Alarm", "Ziel", "Mindestdruck", "Vorschlag",
        ])
        self._search.textChanged.connect(self._apply_filter)
        self._filter.currentIndexChanged.connect(self._apply_filter)
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.horizontalHeader().setStretchLastSection(False)
        self._table.verticalHeader().hide()
        self._table.horizontalHeader().setMinimumSectionSize(40)
        for column, width in enumerate((84, 150, 48, 96, 80, 46, 105, 90)):
            self._table.setColumnWidth(column, width)
        layout.addWidget(self._table)
        self._details = QLabel()
        self._details.setWordWrap(True)
        layout.addWidget(self._details)
        self._table.itemSelectionChanged.connect(self._selection)
        self._add_alarm_controls(layout)
        self._add_print_controls(layout)
        self._reload()

    def _add_alarm_controls(self, layout: QVBoxLayout) -> None:
        alarm = QHBoxLayout()
        self._mode = QComboBox()
        self._mode.addItems(["Fix", "Automatik", "Aus"])
        self._alarm = QSpinBox()
        self._target = QSpinBox()
        self._mode.currentIndexChanged.connect(self._alarm_mode_changed)
        for field in (self._alarm, self._target):
            field.setRange(0, 1000000)
        alarm.addWidget(QLabel("Alarm"))
        alarm.addWidget(self._mode)
        alarm.addWidget(self._alarm)
        alarm.addWidget(QLabel("Ziel"))
        alarm.addWidget(self._target)
        save_alarm = QPushButton("Alarm und Ziel speichern")
        save_alarm.clicked.connect(self._save_alarm)
        alarm.addWidget(save_alarm)
        if getattr(getattr(self._container, "config", None), "product_hub", None):
            if self._container.config.product_hub.inventory_master_enabled:
                correction = QPushButton("Korrektur")
                correction.clicked.connect(self._correct)
                alarm.addWidget(correction)
                journal = QPushButton("Journal")
                journal.clicked.connect(self._journal)
                alarm.addWidget(journal)
        layout.addLayout(alarm)

    def _add_print_controls(self, layout: QVBoxLayout) -> None:
        buttons = QHBoxLayout()
        self._minimum = QSpinBox()
        self._minimum.setRange(1, 100000)
        self._profile = QComboBox()
        self._profile.addItems(["Minimum", "Vielfache", "Exakt"])
        self._profile.currentIndexChanged.connect(lambda index: self._minimum.setEnabled(index != 2))
        buttons.addWidget(self._profile)
        buttons.addWidget(self._minimum)
        for label, action in (
            ("Fixieren", self._fix), ("Vergleich", self._compare), ("Vorschläge übernehmen", self._adopt),
            ("Neu laden", self._reload), ("Schließen", self.reject),
        ):
            button = QPushButton(label)
            button.clicked.connect(action)
            buttons.addWidget(button)
        layout.addLayout(buttons)

    def _run(self, job: Callable[[], list[Rule]]) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        self._worker = BackgroundWorker(job)
        self._worker.signals.result.connect(self._show)
        self._worker.signals.error.connect(self._error)
        self._worker.start()

    def _error(self, error: Exception) -> None:
        self._details.setText(str(error))

    def _reload(self) -> None:
        self._run(lambda: list_rules(self._container.resolve(sessionmaker)))

    def _show(self, rows: list[Rule]) -> None:
        self._rows = rows
        self._table.clearContents()
        self._table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            minimum = f"{row.minimum}" + (" · fix" if row.locked else "")
            alarm = "Aus" if row.mode == "off" else f"{row.alarm} · {row.mode}"
            values = (
                row.sku, row.name, row.shelf, f"{row.available} / {row.balance}",
                alarm, str(row.target), minimum if row.kind == "pod" else "–", self._summary(row),
            )
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                self._table.setItem(index, column, item)
        self._apply_filter()

    @staticmethod
    def _summary(row: Rule) -> str:
        if row.review:
            return "Prüfen"
        if row.kind == "external_print":
            return "Druckerei"
        if row.stale:
            return "Veraltet"
        return str(row.suggestion.get("minimum", "–"))

    def _apply_filter(self) -> None:
        query = self._search.text().strip().casefold()
        mode = self._filter.currentIndex()
        self._table.clearSelection()
        first = None
        for index, row in enumerate(self._rows):
            options = (True, row.unverified, row.mode != "off" and row.available <= row.alarm,
                       row.kind == "external_print", row.review, row.print_configured, bool(row.legacy_evidence))
            visible = options[mode] and query in f"{row.sku} {row.name} {row.shelf}".casefold()
            self._table.setRowHidden(index, not visible)
            if visible and first is None:
                first = index
        if first is None:
            self._details.setText("Keine passenden Lagerausgaben")
            return
        self._table.selectRow(first)

    def _selected(self) -> list[Rule]:
        return [self._rows[index.row()] for index in self._table.selectionModel().selectedRows()]

    def _selection(self) -> None:
        selected = self._selected()
        if selected:
            self._minimum.setValue(selected[0].minimum)
            row = selected[0]
            self._profile.setCurrentIndex(("minimum", "multiple", "exact").index(row.print_mode))
            self._mode.setCurrentIndex({"fixed": 0, "auto": 1, "off": 2}[row.mode])
            self._alarm.setValue(row.alarm)
            self._alarm_mode_changed()
            self._target.setValue(row.target)
            capacity = "∞ herstellbar · " if row.kind == "pod" else ""
            note = "Startwert · ungeprüft · " if row.unverified else ""
            self._details.setText(f"{capacity}{note}{describe(row)}")

    def _alarm_mode_changed(self) -> None:
        selected = self._selected()
        self._alarm.setEnabled(self._mode.currentIndex() == 0)
        if selected and self._mode.currentIndex() == 1:
            self._alarm.setValue(selected[0].automatic)

    def _classify(self) -> None:
        rows = self._selected()
        if not rows or any(row.kind for row in rows):
            self._details.setText("Nur Ausgaben ohne Artikelart auswählen")
            return
        kind = ("pod", "external_print", "digital")[self._kind.currentIndex()]
        preview = "\n".join(f"{row.sku} · {row.name} · {_review_hint(row)}" for row in rows)
        title = f"{self._kind.currentText()} · {len(rows)} Ausgaben"
        if QMessageBox.question(self, title, preview) != QMessageBox.StandardButton.Yes:
            return

        def job() -> list[Rule]:
            factory = self._container.resolve(sessionmaker)
            classify_variants(factory, rows, kind)
            return list_rules(factory)

        self._run(job)

    def _save_alarm(self) -> None:
        selected = self._selected()
        if len(selected) != 1:
            self._details.setText("Eine Ausgabe für die Alarmregel auswählen")
            return
        row = selected[0]
        mode = ("fixed", "auto", "off")[self._mode.currentIndex()]
        point, target = self._alarm.value(), self._target.value()
        if QMessageBox.question(self, "Alarm & Ziel", f"{row.sku} · {mode} · {point} · Ziel {target}") != QMessageBox.StandardButton.Yes:
            return

        def job() -> list[Rule]:
            factory = self._container.resolve(sessionmaker)
            service = InventoryV2Service(factory)
            service.update_thresholds(
                variant_id=row.variant_id, reorder_mode=mode, target_stock=target,
                reorder_point=point if mode != "off" else None,
            )
            return list_rules(factory)

        self._run(job)

    def _journal(self) -> None:
        selected = self._selected()
        if len(selected) != 1:
            self._details.setText("Eine Ausgabe für das Journal auswählen")
            return
        if self._worker is not None and self._worker.isRunning():
            return
        row = selected[0]
        self._worker = BackgroundWorker(lambda: recent_movements(self._container.resolve(sessionmaker), row))
        self._worker.signals.result.connect(self._show_journal)
        self._worker.signals.error.connect(self._error)
        self._worker.start()

    def _show_journal(self, movements: list[InventoryMovement]) -> None:
        if not movements:
            self._details.setText("Keine Bewegungen im Lager MAIN")
            return
        row = next((item for item in self._rows if item.variant_id == movements[0].variant_id), None)
        if row is None:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(f"{row.sku} · Letzte Bewegungen")
        dialog.resize(780, 420)
        layout = QVBoxLayout(dialog)
        table = self._journal_table(movements)
        layout.addWidget(table)
        reverse = QPushButton("Korrektur zurücknehmen")
        reverse.clicked.connect(dialog.accept)
        layout.addWidget(reverse)
        if dialog.exec() != QDialog.DialogCode.Accepted or table.currentRow() < 0:
            return
        movement = movements[table.currentRow()]
        preview = f"{row.sku} · {row.balance} → {row.balance - movement.delta} ({-movement.delta:+d})"
        if QMessageBox.question(self, "Gegenbuchung", preview) != QMessageBox.StandardButton.Yes:
            return

        def job() -> list[Rule]:
            factory = self._container.resolve(sessionmaker)
            undo(factory, row, movement.id)
            return list_rules(factory)

        self._run(job)

    @staticmethod
    def _journal_table(movements: list[InventoryMovement]) -> QTableWidget:
        table = QTableWidget(len(movements), 5)
        table.setHorizontalHeaderLabels(["Zeit", "Grund", "Änderung", "Regal", "Referenz"])
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.horizontalHeader().setStretchLastSection(True)
        for index, item in enumerate(movements):
            values = (
                item.occurred_at.astimezone().strftime("%d.%m.%Y %H:%M"), _movement_label(item),
                f"{item.delta:+d}", str(item.on_hand_after), item.external_reference or "",
            )
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value)
                cell.setToolTip(value)
                table.setItem(index, column, cell)
        table.setColumnWidth(0, 155)
        table.setColumnWidth(1, 200)
        return table

    def _correct(self) -> None:
        selected = self._selected()
        if len(selected) != 1 or selected[0].review:
            self._details.setText("Eine geklärte Lagerausgabe auswählen")
            return
        row = selected[0]
        actions = {
            "Zählen": "recount", "Wareneingang +": "receipt", "Retoure +": "return",
            "Fehldruck / Schaden −": "damage", "Muster / Entnahme −": "sample",
        }
        name, ok = QInputDialog.getItem(self, row.sku, "Vorgang", list(actions), editable=False)
        if not ok:
            return
        count = actions[name] == "recount"
        qty, ok = QInputDialog.getInt(self, row.sku, "Stückzahl", row.balance if count else 1, 0 if count else 1, 1000000)
        if not ok:
            return
        prompt = "Rechnung/Position/Gutschrift/Position" if actions[name] == "return" else "Referenz (optional)"
        reference, ok = QInputDialog.getText(self, row.sku, prompt)
        if not ok:
            return
        action = Correction(actions[name], qty, reference, uuid4())
        delta = action.delta(row.balance)
        preview = f"{row.sku} · {name}\n{row.balance} → {row.balance + delta} ({delta:+d})"
        if QMessageBox.question(self, "Bestand buchen", preview) != QMessageBox.StandardButton.Yes:
            return

        def job() -> list[Rule]:
            factory = self._container.resolve(sessionmaker)
            correct(factory, row, action)
            return list_rules(factory)

        self._run(job)

    def _compare(self) -> None:
        selected = self._selected()
        if len(selected) != 1 or not selected[0].suggestion.get("comparison"):
            self._details.setText("Eine Ausgabe mit berechnetem Vorschlag auswählen")
            return
        row = selected[0]
        data = row.suggestion
        dialog = QDialog(self)
        dialog.setWindowTitle(f"{row.sku} · Mindestdruck im Vergleich")
        dialog.resize(720, 440)
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("Mehrdrucke mit 90 Tagen Beobachtung · mindestens 80 % Verbrauch für eine Erhöhung"))
        comparison = data["comparison"]
        table = QTableWidget(len(comparison), 6)
        table.setHorizontalHeaderLabels(["Minimum", "Starts", "Gedruckt", "Rest", "Ø Regal", "Verbraucht / beobachtet"])
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.horizontalHeader().setStretchLastSection(True)
        from datetime import date

        days = max(1, (date.fromisoformat(data["end_exclusive"]) - date.fromisoformat(data["start"])).days)
        for index, result in enumerate(comparison):
            values = (
                result["minimum"], result["starts"], result["produced"], result["remaining"],
                round(result["stock_days"] / days, 2), f"{result['used_within_90']} / {result['observed']}",
            )
            for column, value in enumerate(values):
                table.setItem(index, column, QTableWidgetItem(str(value)))
            if result["minimum"] == data["minimum"]:
                table.selectRow(index)
        layout.addWidget(table)
        dialog.exec()

    def _fix(self) -> None:
        rows = self._selected()
        if len(rows) != 1 or rows[0].kind != "pod":
            self._details.setText("Einen Eigendruck auswählen")
            return
        mode = ("minimum", "multiple", "exact")[self._profile.currentIndex()]
        minimum = self._minimum.value() if mode != "exact" else 1
        preview = f"{rows[0].sku} · {self._profile.currentText()} · {minimum} Stück fixieren?"
        if QMessageBox.question(self, "Druckregel ändern", preview) == QMessageBox.StandardButton.Yes:
            self._save(rows, minimum, mode)

    def _adopt(self) -> None:
        rows = [r for r in self._selected() if not r.review and not r.locked and not r.stale and "minimum" in r.suggestion]
        if not rows:
            self._details.setText("Keine freien, aktuellen Vorschläge ausgewählt")
            return
        preview = "\n".join(f"{r.sku} · {r.minimum} → {r.suggestion['minimum']}" for r in rows)
        if QMessageBox.question(self, "Mindestdruck ändern", preview) == QMessageBox.StandardButton.Yes:
            self._save(rows, None)

    def _save(self, rows: list[Rule], manual: int | None, mode: str = "minimum") -> None:
        def job() -> list[Rule]:
            factory = self._container.resolve(sessionmaker)
            save_rules(factory, rows, manual=manual, mode=mode)
            return list_rules(factory)

        self._run(job)
