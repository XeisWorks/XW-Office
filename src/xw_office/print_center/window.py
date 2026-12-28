"""Small standalone window, intentionally without Office navigation."""
from __future__ import annotations

import logging
import json
import re
import time
from collections.abc import Callable
from pathlib import Path, PureWindowsPath

from PySide6.QtCore import QEvent, QObject, QSettings, QSize, QTimer, QUrl, Qt
from PySide6.QtGui import QCloseEvent, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow,
    QGroupBox, QMessageBox, QSpinBox, QTabWidget, QTableWidget, QTableWidgetItem,
    QMenu, QToolButton, QVBoxLayout, QWidget,
)

from xw_office.ui.widgets.actions import ActionButton, apply_managed_button_theme
from xw_office.ui.design_tokens import ACCENT
from xw_office.core.shared_paths import resolve_shared_path
from xw_office.core.worker import BackgroundWorker
from xw_office.print_center.article_dialog import ArticleDialog
from xw_office.print_center.models import PrintArticle, PrintReceipt
from xw_office.print_center.service import PrintCenterService
from xw_office.services.printing.planned_pdf_printer import PrintPlanPartialFailure

logger = logging.getLogger(__name__)


class PrintCenterWindow(QMainWindow):
    def __init__(self, service: PrintCenterService) -> None:
        super().__init__()
        self._service = service
        self._worker: BackgroundWorker | None = None
        self._articles: list[PrintArticle] = []
        self._visible: list[PrintArticle] = []
        self._preferred: PrintArticle | None = None
        self._control_rows: set[int] = set()
        self._copy_counts: dict[str, int] = {}
        self._settings = QSettings("XeisWorks", "Druckcenter")
        saved_favorites = self._settings.value("favorites", [], type=list)
        self._favorites: set[str] = (
            {str(value) for value in saved_favorites}
            if isinstance(saved_favorites, list) else set()
        )
        stored_activity_raw = self._settings.value("article_activity", "", type=str)
        stored_activity = stored_activity_raw if isinstance(stored_activity_raw, str) else ""
        try:
            parsed_activity = json.loads(stored_activity) if stored_activity else {}
        except (TypeError, ValueError):
            parsed_activity = {}
        self._activity: dict[str, int] = {
            str(key): int(value) for key, value in parsed_activity.items()
        } if isinstance(parsed_activity, dict) else {}
        self.setWindowTitle("XeisWorks Druckcenter")
        self.resize(1200, 720)
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.addWidget(QLabel("Drucken nach Bedarf - ohne Bestellung und ohne Bestandsbuchung"))
        self.tabs = QTabWidget()
        self.tabs.addTab(QWidget(), "Offizielle Produkte")
        self.tabs.addTab(QWidget(), "Unreleased-Produkte")
        self.tabs.addTab(QWidget(), "Eigene Druckartikel")
        self.tabs.currentChanged.connect(self._render)
        root.addWidget(self.tabs)
        search_row = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Name oder SKU suchen")
        self.search.textChanged.connect(self._render)
        search_row.addWidget(self.search)
        self.favorite_only = QCheckBox("Nur Favoriten")
        self.favorite_only.toggled.connect(self._render)
        search_row.addWidget(self.favorite_only)
        self.refresh_button = ActionButton("Aktualisieren", "refresh", role="secondary")
        self.refresh_button.clicked.connect(lambda: self.reload(force_refresh=True))
        search_row.addWidget(self.refresh_button)
        root.addLayout(search_row)
        self.preferred_box = QGroupBox("Bevorzugtes Ergebnis")
        self._preferred_layout = QVBoxLayout(self.preferred_box)
        self._preferred_reason = QLabel("")
        self._preferred_reason.setWordWrap(True)
        self._preferred_layout.addWidget(self._preferred_reason)
        self._preferred_widget: QWidget | None = None
        root.addWidget(self.preferred_box)
        self.other_results_label = QLabel("Weitere Ergebnisse")
        root.addWidget(self.other_results_label)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["★", "Name", "SKU", "PDF", "Aktionen"])
        favorite_header = QTableWidgetItem("★")
        favorite_header.setToolTip("Favoriten")
        self.table.setHorizontalHeaderItem(0, favorite_header)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, 48)
        self.table.setColumnWidth(2, 110)
        self.table.setColumnWidth(4, 350)
        self.table.verticalHeader().setDefaultSectionSize(40)
        self.table.verticalHeader().hide()
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        header.setFixedHeight(30)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        self._controls_timer = QTimer(self)
        self._controls_timer.setSingleShot(True)
        self._controls_timer.timeout.connect(self._sync_visible_controls)
        self.table.verticalScrollBar().valueChanged.connect(
            lambda: self._controls_timer.start(0)
        )
        self.table.viewport().installEventFilter(self)
        root.addWidget(self.table, stretch=1)
        actions = QHBoxLayout()
        self.new_button = ActionButton("Artikel anlegen", "draft", role="secondary")
        self.edit_button = ActionButton("Bearbeiten", "file", role="secondary")
        self.delete_button = ActionButton("Löschen", "close", role="danger")
        self.new_button.clicked.connect(lambda: self._edit_article(new=True))
        self.edit_button.clicked.connect(lambda: self._edit_article(new=False))
        self.delete_button.clicked.connect(self._delete_article)
        for button in (
            self.new_button, self.edit_button, self.delete_button,
        ):
            actions.addWidget(button)
        actions.addStretch()
        root.addLayout(actions)
        self.status = QLabel("Daten werden aus Railway geladen.")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        self._selection_changed()
        cached = self._service.cached_articles()
        if isinstance(cached, list) and cached:
            self._articles = cached
            self._render()
            self.status.setText("Lokaler Katalog angezeigt; Aktualitaet wird auf Railway geprueft.")
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setInterval(60_000)
        self._refresh_timer.timeout.connect(self.reload)
        self._refresh_timer.start()
        self.reload()

    def reload(self, *, force_refresh: bool = False) -> None:
        self._run(
            lambda: self._service.list_articles(force_refresh=force_refresh), self._loaded,
            "Katalog-Aktualitaet wird geprueft ...", block_ui=False,
        )

    def _run(
        self, operation: Callable[[], object], on_result: Callable[[object], None], message: str,
        *, block_ui: bool = True,
    ) -> None:
        if self._worker is not None:
            if block_ui:
                QMessageBox.information(
                    self, "Vorgang laeuft", "Bitte den laufenden Vorgang zuerst abwarten."
                )
            return
        self.status.setText(message)
        worker = BackgroundWorker(operation)
        self._worker = worker
        worker.signals.result.connect(on_result)
        worker.signals.error.connect(self._error)
        worker.signals.finished.connect(self._finished)
        central_widget = self.centralWidget()
        if block_ui and central_widget is not None:
            central_widget.setEnabled(False)
        worker.start()

    def _finished(self) -> None:
        self._worker = None
        central_widget = self.centralWidget()
        if central_widget is not None:
            central_widget.setEnabled(True)
        self._selection_changed()

    def _error(self, error: Exception) -> None:
        logger.error("Print center operation failed: %s", error)
        message = str(error)
        if isinstance(error, PrintPlanPartialFailure):
            message += (
                f"\nVollstaendig bestaetigte Exemplare: {error.completed_copies}. "
                "Ein weiterer Satz kann teilweise gedruckt sein; bitte vor Wiederholung pruefen."
            )
        elif isinstance(error, TimeoutError):
            message += (
                "\nEin Druckauftrag kann noch laufen. Vor einer Wiederholung bitte "
                "Windows-Druckwarteschlange und Papierausgabe pruefen."
            )
        self.status.setText(f"Fehlgeschlagen: {message}")
        QMessageBox.critical(self, "Druckcenter", message)

    def _loaded(self, result: object) -> None:
        if not isinstance(result, list) or not all(isinstance(a, PrintArticle) for a in result):
            raise TypeError("Ungueltige Katalogantwort.")
        if result != self._articles:
            self._articles = result
            self._render()
        self.status.setText(
            f"{sum(a.source == 'official' for a in self._articles)} offizielle Produkte, "
            f"{sum(a.source == 'unreleased' for a in self._articles)} Unreleased-Produkte, "
            f"{sum(a.source == 'own' for a in self._articles)} eigene Druckartikel."
        )

    def _render(self) -> None:
        source = ("official", "unreleased", "own")[self.tabs.currentIndex()]
        self.table.setColumnHidden(2, source == "own")
        self.search.setPlaceholderText(
            "Eigene Druckartikel suchen" if source == "own" else "Name oder SKU suchen"
        )
        query = self.search.text().strip().casefold()
        matches = [
            a for a in self._articles if a.source == source
            and (not query or query in f"{a.name} {a.sku}".casefold())
            and (not self.favorite_only.isChecked() or a.id in self._favorites)
        ]
        matches.sort(key=lambda article: self._result_sort_key(article, query))
        self._preferred = matches[0] if matches else None
        self._visible = matches[1:]
        self._render_preferred(self._preferred, query)
        self.table.setUpdatesEnabled(False)
        self.table.setRowCount(0)
        self._control_rows.clear()
        self.table.setRowCount(len(self._visible))
        try:
            for index, article in enumerate(self._visible):
                for column, value in enumerate((
                    "★" if article.id in self._favorites else "☆", article.name, article.sku,
                    PureWindowsPath(article.pdf_path).name
                    if article.pdf_path else "(nicht zugeordnet)",
                )):
                    self.table.setItem(index, column, QTableWidgetItem(value))
            self._sync_visible_controls()
        finally:
            self.table.setUpdatesEnabled(True)
        self.table.clearSelection()
        self._selection_changed()

    def _result_sort_key(self, article: PrintArticle, query: str) -> tuple[object, ...]:
        name = article.name.casefold()
        sku = article.sku.casefold()
        relevance = 0
        if query:
            if query == sku:
                relevance = 600
            elif query == name:
                relevance = 550
            elif sku.startswith(query):
                relevance = 500
            elif name.startswith(query):
                relevance = 450
            elif all(token in f"{name} {sku}" for token in query.split()):
                relevance = 350
            else:
                relevance = 250
        assigned = bool(article.pdf_path)
        configured = bool(article.profile_id or article.print_plan)
        natural = tuple(
            (0, int(part)) if part.isdigit() else (1, part)
            for part in re.split(r"(\d+)", f"{name}\0{sku}")
        )
        # Missing PDF assignments are always last. Within the useful results,
        # exact textual relevance wins, followed by readiness and recent use.
        return (
            not assigned, -relevance, not configured,
            -self._activity.get(article.id, 0), article.id not in self._favorites, natural,
        )

    def _render_preferred(self, article: PrintArticle | None, query: str) -> None:
        if self._preferred_widget is not None:
            self._preferred_layout.removeWidget(self._preferred_widget)
            self._preferred_widget.deleteLater()
            self._preferred_widget = None
        self.preferred_box.setVisible(article is not None)
        self.other_results_label.setVisible(bool(self._visible))
        self.table.setVisible(bool(self._visible))
        if article is None:
            return
        reasons = ["beste Suchuebereinstimmung" if query else "zuletzt/bestens verwendbar"]
        reasons.append("druckbereit" if article.pdf_path and (article.profile_id or article.print_plan)
                       else "noch nicht vollstaendig zugeordnet")
        self._preferred_reason.setText(" · ".join(reasons))
        widget = QWidget()
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.addWidget(self._favorite_control(article))
        name = QLabel(f"{article.name}\n{article.sku}" if article.sku else article.name)
        name.setWordWrap(True)
        layout.addWidget(name, stretch=2)
        pdf = QLabel(PureWindowsPath(article.pdf_path).name if article.pdf_path else "(nicht zugeordnet)")
        pdf.setWordWrap(True)
        layout.addWidget(pdf, stretch=2)
        layout.addWidget(self._row_actions(article))
        self._preferred_layout.addWidget(widget)
        self._preferred_widget = widget

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self.table.viewport() and event.type() == QEvent.Type.Resize:
            self._controls_timer.start(0)
        return super().eventFilter(watched, event)

    def _sync_visible_controls(self) -> None:
        if not self._visible:
            return
        first = max(0, self.table.rowAt(0))
        last = self.table.rowAt(self.table.viewport().height() - 1)
        if last < 0:
            last = min(len(self._visible) - 1, first + self.table.viewport().height() // 48 + 1)
        rows = set(range(first, min(last + 2, len(self._visible))))
        for row in self._control_rows - rows:
            self.table.removeCellWidget(row, 0)
            self.table.removeCellWidget(row, 4)
        for row in rows - self._control_rows:
            article = self._visible[row]
            self.table.setCellWidget(row, 0, self._favorite_control(article))
            self.table.setCellWidget(row, 4, self._row_actions(article))
        self._control_rows = rows

    def _favorite_control(self, article: PrintArticle) -> QToolButton:
        button = QToolButton()
        button.setObjectName("article_favorite")
        button.setText("★" if article.id in self._favorites else "☆")
        button.setToolTip("Favorit entfernen" if article.id in self._favorites else "Als Favorit merken")
        button.setAccessibleName(button.toolTip())
        button.setStyleSheet(
            f"QToolButton {{ font-size: 20px; color: {ACCENT}; padding: 0px; "
            "margin: 0px; border: none; min-width: 0px; }"
        )
        button.clicked.connect(lambda: self._toggle_favorite(article))
        return button

    def _style_row_action(self, button: QToolButton, icon: str) -> None:
        button.setProperty("desktopActionIcon", icon)
        button.setProperty("actionRole", "secondary")
        app = QApplication.instance()
        theme = app.property("xwDesktopTheme") if isinstance(app, QApplication) else None
        apply_managed_button_theme(button, str(theme or "dark_gold"))

    def _row_actions(self, article: PrintArticle) -> QWidget:
        widget = QWidget()
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.setSpacing(5)
        preview = QToolButton()
        preview.setObjectName("article_pdf")
        self._style_row_action(preview, "eye")
        preview.setText("PDF")
        preview.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        preview.setIconSize(QSize(16, 16))
        preview.setFixedWidth(79)
        preview.setToolTip("PDF oeffnen")
        preview.setAccessibleName(preview.toolTip())
        preview.setEnabled(bool(article.pdf_path))
        preview.clicked.connect(lambda: self._preview(article))
        layout.addWidget(preview)
        details = QToolButton()
        details.setObjectName("article_details")
        self._style_row_action(details, "settings")
        details.setIconSize(QSize(16, 16))
        details.setFixedWidth(38)
        details.setToolTip("Druckpfad und Druckeinstellungen bearbeiten")
        details.setAccessibleName(details.toolTip())
        details.clicked.connect(lambda: self._show_print_details(article))
        layout.addWidget(details)
        copies = QSpinBox()
        copies.setObjectName("article_copies")
        copies.setRange(1, 999)
        copies.setValue(self._copy_counts.get(article.id, 1))
        copies.valueChanged.connect(
            lambda value: self._copy_counts.__setitem__(article.id, value)
        )
        copies.setFixedWidth(90)
        copies.setToolTip("Anzahl Exemplare")
        copies.setAccessibleName(copies.toolTip())
        layout.addWidget(copies)
        print_button = QToolButton()
        print_button.setObjectName("article_print")
        self._style_row_action(print_button, "print")
        print_button.setIconSize(QSize(16, 16))
        print_button.setText("Druck")
        print_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        print_button.setFixedWidth(92)
        print_button.setToolTip("Mit hinterlegten Einstellungen drucken")
        print_button.setAccessibleName(print_button.toolTip())
        print_button.setEnabled(bool(article.pdf_path and (article.profile_id or article.print_plan)))
        print_button.clicked.connect(lambda: self._print(article, copies.value()))
        if self._allows_production(article):
            self._add_production_menu(print_button, article, copies)
        layout.addWidget(print_button)
        return widget

    def _allows_production(self, article: PrintArticle) -> bool:
        if article.source != "official" or not article.sku:
            return False
        return getattr(self._service, "production_enabled", False) is True

    def _add_production_menu(self, button: QToolButton, article: PrintArticle, copies: QSpinBox) -> None:
        menu = QMenu(button)
        production = menu.addAction("Drucken + Bestand")
        production.triggered.connect(lambda: self._print(article, copies.value(), book=True))
        button.setMenu(menu)
        button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        button.setToolTip("Druck ohne Buchung. Im Menü Drucken + Bestand wählen.")

    def _show_print_details(self, article: PrintArticle) -> None:
        self._touch(article)
        self._edit_article(new=False, article=article)

    def _selected(self) -> PrintArticle | None:
        selection = self.table.selectionModel().selectedRows()
        row = selection[0].row() if selection else -1
        return self._visible[row] if 0 <= row < len(self._visible) else self._preferred

    def _selection_changed(self) -> None:
        article = self._selected()
        own_tab = self.tabs.currentIndex() == 2
        self.new_button.setVisible(own_tab)
        self.edit_button.setVisible(own_tab)
        self.delete_button.setVisible(own_tab)
        self.edit_button.setEnabled(article is not None and article.source == "own")
        self.delete_button.setEnabled(article is not None and article.source == "own")

    def _edit_article(self, *, new: bool, article: PrintArticle | None = None) -> None:
        if self._worker is not None:
            QMessageBox.information(
                self, "Vorgang laeuft", "Bitte die laufende Aktualitaetspruefung abwarten."
            )
            return
        article = None if new else article or self._selected()
        if not new and article is None:
            return
        dialog = ArticleDialog(self._service.printing_settings(), article, self)
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.data is None:
            return
        data = dialog.data
        operation = (
            (lambda: self._service.save_own(
                data, article_id=article.id if article else None,
                version=article.row_version if article else 1,
            ))
            if article is None or article.source == "own"
            else (lambda: self._service.save_product_print_config(article, data))
        )
        self._run(operation, self._saved, "Druckkonfiguration wird zentral gespeichert ...")

    def _saved(self, result: object) -> None:
        if not isinstance(result, PrintArticle):
            raise TypeError("Ungueltige Artikelantwort.")
        self._articles = [a for a in self._articles if a.id != result.id] + [result]
        self._touch(result, render=False)
        self._render()
        self.status.setText(
            "Druckpfad und Druckplan wurden in der zentralen Druck-Pipeline gespeichert."
            if result.source != "own" else "Eigener Druckartikel gespeichert."
        )

    def _delete_article(self) -> None:
        if self._worker is not None:
            QMessageBox.information(
                self, "Vorgang laeuft", "Bitte die laufende Aktualitaetspruefung abwarten."
            )
            return
        article = self._selected()
        if article is None or article.source != "own":
            return
        if QMessageBox.question(
            self, "Artikel loeschen", f"'{article.name}' wirklich loeschen?\nDie PDF bleibt erhalten."
        ) != QMessageBox.StandardButton.Yes:
            return

        def deleted(_result: object) -> None:
            self._articles = [a for a in self._articles if a.id != article.id]
            self._favorites.discard(article.id)
            self._store_favorites()
            self._render()
            self.status.setText("Eigener Druckartikel geloescht.")

        self._run(
            lambda: self._service.delete_own(article.id, version=article.row_version),
            deleted, "Artikel wird geloescht ...",
        )

    def _preview(self, article: PrintArticle) -> None:
        path = resolve_shared_path(article.pdf_path)
        if not Path(path).is_file() or not QDesktopServices.openUrl(QUrl.fromLocalFile(path)):
            QMessageBox.warning(self, "PDF oeffnen", "Die PDF konnte nicht geoeffnet werden.")
            return
        self._touch(article)

    def _touch(self, article: PrintArticle, *, render: bool = True) -> None:
        self._activity[article.id] = max(int(time.time() * 1000), max(self._activity.values(), default=0) + 1)
        self._settings.setValue("article_activity", json.dumps(self._activity, sort_keys=True))
        if render:
            self._render()

    def _store_favorites(self) -> None:
        self._settings.setValue("favorites", sorted(self._favorites))

    def _toggle_favorite(self, article: PrintArticle) -> None:
        if article.id in self._favorites:
            self._favorites.remove(article.id)
        else:
            self._favorites.add(article.id)
        self._store_favorites()
        self._render()

    def _print(self, article: PrintArticle, copies: int, *, book: bool = False) -> None:
        if self._worker is not None:
            QMessageBox.information(
                self, "Aktualisierung laeuft", "Bitte die laufende Aktualitaetspruefung abwarten."
            )
            return
        message = (
            f"{copies} bestätigte Exemplare für {article.sku} zum Regalbestand hinzufügen."
            if book else "Es erfolgt keine Bestandsbuchung."
        )
        if QMessageBox.question(
            self, "Produktdruck", f"{copies} Exemplar(e) von '{article.name}' drucken?\n"
            + message, QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        self._touch(article)
        action = self._service.print_and_book if book else self._service.print_article
        self._run(
            lambda: action(article, copies),
            lambda result: self._printed(result, booked=book), "Druck laeuft - warte auf Windows-Spooler-Bestaetigung ...",
        )

    def _printed(self, result: object, *, booked: bool = False) -> None:
        if not isinstance(result, PrintReceipt):
            raise TypeError("Ungueltige Druckbestaetigung.")
        self.status.setText(
            f"Windows-Spooler hat {result.copies} Exemplar(e) von '{result.name}' bestaetigt."
            + (" Bestand gebucht." if booked else "")
        )

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._worker is not None:
            QMessageBox.information(
                self, "Vorgang laeuft", "Bitte den laufenden Vorgang vor dem Schliessen abwarten."
            )
            event.ignore()
            return
        if not self._service.shutdown():
            QMessageBox.information(
                self, "Druckauftrag laeuft",
                "Die Druckpipeline ist noch aktiv. Bitte kurz warten und erneut schliessen.",
            )
            event.ignore()
            return
        super().closeEvent(event)
