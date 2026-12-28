"""Separate entry point and immutable official-product UI."""
from __future__ import annotations

from unittest.mock import MagicMock
from pathlib import Path
from time import perf_counter

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QComboBox, QMessageBox, QSpinBox, QToolButton
from pytestqt.qtbot import QtBot

from xw_office.core.config import PrintingSection
from xw_office.print_center.article_dialog import ArticleDialog
from xw_office.print_center.details_dialog import PrintDetailsDialog
from xw_office.print_center.icons import printer_icon
from xw_office.print_center.models import PrintArticle, PrintReceipt, PrintStep
from xw_office.print_center.service import PrintCenterService
from xw_office.print_center.window import PrintCenterWindow


def test_official_preferred_result_and_own_editor_visibility(qtbot: QtBot) -> None:
    service = MagicMock(spec=PrintCenterService)
    service.printing_settings.return_value = PrintingSection()
    service.list_articles.return_value = [
        PrintArticle(id="office:ONE:", name="Offiziell", source="official", sku="ONE"),
        PrintArticle(id="own-id", name="Privat", source="own"),
    ]
    service.shutdown.return_value = True
    window = PrintCenterWindow(service)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitUntil(lambda: window._worker is None)
    assert window._preferred.name == "Offiziell"
    assert window.table.rowCount() == 0
    assert not window.new_button.isVisible()
    assert not window.edit_button.isVisible()
    assert not window.delete_button.isVisible()
    assert not window._preferred_widget.findChild(QToolButton, "article_print").isEnabled()
    assert not hasattr(window, "print_button")
    assert not hasattr(window, "preview_button")
    assert not hasattr(window, "favorite_button")
    assert not hasattr(window, "copies")
    window.tabs.setCurrentIndex(2)
    assert window.table.isColumnHidden(2)
    assert window.new_button.isVisible()
    assert window.edit_button.isEnabled()
    assert window.delete_button.isEnabled()
    assert window._preferred.name == "Privat"
    window.search.setText("not found")
    assert window.table.rowCount() == 0
    assert not window.edit_button.isEnabled()
    service.save_own.assert_not_called()
    service.delete_own.assert_not_called()
    service.print_article.assert_not_called()


def test_row_actions_target_their_article_without_selection(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    monkeypatch.setattr(
        "xw_office.print_center.window.QSettings",
        lambda *args: QSettings(str(tmp_path / "favorites.ini"), QSettings.Format.IniFormat),
    )
    service = MagicMock(spec=PrintCenterService)
    service.printing_settings.return_value = PrintingSection()
    first = PrintArticle(
        id="office:A:", name="A", source="official", sku="A",
        pdf_path=r"C:\Druckdaten\Erster Titel.pdf", profile_id="noten_simplex",
    )
    second = PrintArticle(
        id="office:B:", name="B", source="official", sku="B",
        pdf_path=r"C:\Druckdaten\Zweiter Titel.pdf", profile_id="noten_simplex",
    )
    service.list_articles.return_value = [first, second]
    service.production_enabled = True
    service.print_and_book.return_value = PrintReceipt(name="B", copies=7, job_ids=("confirmed",))
    service.print_article.return_value = PrintReceipt(name="B", copies=7, job_ids=("confirmed",))
    service.shutdown.return_value = True
    window = PrintCenterWindow(service)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitUntil(lambda: window._worker is None)
    assert window.table.horizontalHeaderItem(0).text() == "★"
    assert window.table.horizontalHeaderItem(4).text() == "Aktionen"
    assert window._preferred.id == first.id
    assert window.table.item(0, 3).text() == "Zweiter Titel.pdf"
    assert window.table.cellWidget(0, 0).text() == "☆"
    preview = MagicMock()
    details = MagicMock()
    monkeypatch.setattr(window, "_preview", preview)
    monkeypatch.setattr(window, "_show_print_details", details)
    actions = window.table.cellWidget(0, 4)
    actions.findChild(QToolButton, "article_pdf").click()
    preview.assert_called_once_with(second)
    actions.findChild(QToolButton, "article_details").click()
    details.assert_called_once_with(second)
    actions.findChild(QSpinBox, "article_copies").setValue(7)
    copies_widget = actions.findChild(QSpinBox, "article_copies")
    assert copies_widget.lineEdit().width() >= copies_widget.fontMetrics().horizontalAdvance("999")
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    actions.findChild(QToolButton, "article_print").click()
    qtbot.waitUntil(lambda: window._worker is None)
    service.print_article.assert_called_once_with(second, 7)
    service.print_and_book.assert_not_called()
    menu = window._preferred_widget.findChild(QToolButton, "article_print").menu()
    assert menu.actions()[0].text() == "Drucken + Bestand"
    menu.actions()[0].trigger()
    qtbot.waitUntil(lambda: window._worker is None)
    service.print_and_book.assert_called_once_with(second, 7)
    assert "Bestand gebucht" in window.status.text()
    assert window._preferred.id == second.id
    window._preferred_widget.findChild(QToolButton, "article_favorite").click()
    assert window._preferred_widget.findChild(QToolButton, "article_favorite").text() == "★"
    window.favorite_only.setChecked(True)
    assert window._preferred.name == "B"
    assert window.table.rowCount() == 0
    window._preferred_widget.findChild(QToolButton, "article_favorite").click()
    assert window.table.rowCount() == 0
    assert window._preferred is None


def test_results_rank_assigned_and_recent_before_unassigned(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    monkeypatch.setattr(
        "xw_office.print_center.window.QSettings",
        lambda *args: QSettings(str(tmp_path / "ranking.ini"), QSettings.Format.IniFormat),
    )
    service = MagicMock(spec=PrintCenterService)
    service.list_articles.return_value = [
        PrintArticle(id="missing", source="official", name="Blondinen Walzer", sku="XW-4016.2"),
        PrintArticle(id="older", source="official", name="Blondinen Walzer", sku="XW-4016",
                     pdf_path="older.pdf", profile_id="score"),
        PrintArticle(id="recent", source="official", name="Blondinen Walzer", sku="XW-416",
                     pdf_path="recent.pdf", profile_id="score"),
    ]
    service.shutdown.return_value = True
    window = PrintCenterWindow(service)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitUntil(lambda: window._worker is None)
    recent = next(item for item in window._articles if item.id == "recent")
    window._touch(recent)
    window.search.setText("Blondinen Walzer")
    assert window._preferred.id == "recent"
    assert [window.table.item(row, 1).text() for row in range(window.table.rowCount())] == [
        "Blondinen Walzer", "Blondinen Walzer",
    ]
    assert window._visible[-1].id == "missing"


def test_details_show_full_path_plan_and_profile_settings(qtbot: QtBot) -> None:
    printing = PrintingSection(print_profiles=[{
        "id": "score", "label": "Noten", "printer_name": "Canon",
        "backend": "pdf_xchange", "page_size": "A4", "orientation": "portrait",
        "scale_mode": "none", "scale_percent": 100.0, "x_offset_mm": 1.25,
        "native_pdf_exe": r"C:\PDF-XChange\PDFXEdit.exe",
    }])
    article = PrintArticle(
        id="office:ONE:", source="official", name="Noten",
        pdf_path=r"C:\Druckdaten\Noten.pdf",
        print_plan=(PrintStep(range="1-3", profile_id="score"),),
    )
    dialog = PrintDetailsDialog(article, printing)
    qtbot.addWidget(dialog)
    assert dialog.settings_text.isReadOnly()
    assert hasattr(dialog, "edit_button")
    text = dialog.settings_text.toPlainText()
    for expected in (
        article.pdf_path, "1-3", "Canon", "pdf_xchange", "A4", "portrait",
        "Skalierung (%): 100.0", "Horizontaler Versatz (mm): 1.25",
        r"C:\PDF-XChange\PDFXEdit.exe",
    ):
        assert expected in text
    own = PrintDetailsDialog(article.model_copy(update={"source": "own", "sku": ""}), printing)
    qtbot.addWidget(own)
    assert own.settings_text.isReadOnly()
    own.edit_button.click()
    assert own.edit_requested
    assert not printer_icon().isNull()


def test_editor_accepts_official_article_with_locked_identity(qtbot: QtBot) -> None:
    dialog = ArticleDialog(
        PrintingSection(), PrintArticle(id="office:X:", name="X", source="official", sku="X")
    )
    qtbot.addWidget(dialog)
    assert dialog.name_edit.isReadOnly()
    assert dialog.windowTitle() == "Druck konfigurieren - X"


def test_profile_names_match_office_without_duplicate_labels(qtbot: QtBot) -> None:
    printing = PrintingSection(print_profiles=[
        {"id": "score", "label": "Noten A4 Simplex", "printer_name": "Noten A4 Simplex",
         "backend": "pdf_xchange"},
        {"id": "other", "label": "Anderes Profil", "printer_name": "Canon",
         "backend": "pdf_xchange"},
    ])
    dialog = ArticleDialog(printing)
    qtbot.addWidget(dialog)
    combo = dialog.plan_table.cellWidget(0, 1)
    assert isinstance(combo, QComboBox)
    assert [combo.itemText(i) for i in range(combo.count())] == ["Noten A4 Simplex", "Canon"]
    assert combo.itemData(0) == "score"


def test_large_catalogue_builds_only_visible_controls_and_scroll_keeps_counts(qtbot: QtBot) -> None:
    service = MagicMock(spec=PrintCenterService)
    service.cached_articles.return_value = []
    service.list_articles.return_value = []
    service.shutdown.return_value = True
    window = PrintCenterWindow(service)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitUntil(lambda: window._worker is None)
    window._articles = [
        PrintArticle(id=f"perf:{i}", source="official", name=f"Product {i}") for i in range(1000)
    ]
    started = perf_counter()
    window._render()
    assert perf_counter() - started < 1.0
    assert window.table.rowCount() == 999
    assert len(window._control_rows) < 25
    assert window.table.cellWidget(998, 4) is None
    copies = window.table.cellWidget(0, 4).findChild(QSpinBox, "article_copies")
    copies.setValue(9)
    window.table.scrollToBottom()
    qtbot.waitUntil(lambda: window.table.cellWidget(998, 4) is not None)
    assert len(window._control_rows) < 25
    window.table.scrollToTop()
    qtbot.waitUntil(lambda: window.table.cellWidget(0, 4) is not None)
    assert window.table.cellWidget(0, 4).findChild(QSpinBox, "article_copies").value() == 9
    initial_calls = service.list_articles.call_count
    window.tabs.setCurrentIndex(1)
    window.tabs.setCurrentIndex(0)
    window.search.setText("Product 99")
    assert service.list_articles.call_count == initial_calls
    assert window.table.rowCount() == 10


def test_background_refresh_skips_unchanged_table_and_force_reload(qtbot: QtBot) -> None:
    service = MagicMock(spec=PrintCenterService)
    cached = [PrintArticle(id="cached", source="official", name="Snapshot")]
    service.cached_articles.return_value = cached
    service.list_articles.return_value = cached
    service.shutdown.return_value = True
    window = PrintCenterWindow(service)
    qtbot.addWidget(window)
    window.show()
    assert window._preferred.name == "Snapshot"
    assert window.table.rowCount() == 0
    assert window.centralWidget().isEnabled()
    qtbot.waitUntil(lambda: window._worker is None)
    controls = window._preferred_widget
    window.reload()
    qtbot.waitUntil(lambda: window._worker is None)
    assert window._preferred_widget is controls
    assert window._refresh_timer.interval() == 60_000
    window.refresh_button.click()
    qtbot.waitUntil(lambda: window._worker is None)
    service.list_articles.assert_called_with(force_refresh=True)


def test_window_cannot_close_with_active_operation(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = MagicMock(spec=PrintCenterService)
    service.list_articles.return_value = []
    service.printing_settings.return_value = PrintingSection()
    service.shutdown.return_value = False
    monkeypatch.setattr(QMessageBox, "information", lambda *args: QMessageBox.StandardButton.Ok)
    window = PrintCenterWindow(service)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitUntil(lambda: window._worker is None)
    assert not window.close()
    service.shutdown.return_value = True
    assert window.close()
