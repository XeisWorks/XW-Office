"""Desktop cover tab and live preview smoke tests."""
from __future__ import annotations

import os
from pathlib import Path

import pytest
import fitz
from PIL import Image
from PySide6.QtWidgets import QScrollArea, QTabWidget

from xw_office.bootstrap import register_default_services
from xw_office.core.config import AppConfig
from xw_office.core import onedrive_paths
from xw_office.core.container import Container
from xw_office.services.layout import cover_designer as cover
from xw_office.ui.modules.layout import cover_designer_panel as ui
from xw_office.ui.modules.layout import view as layout_ui
from xw_office.ui.modules.layout.view import LayoutView
from xw_office.ui.theme import apply_app_theme


def test_layout_registers_cover_without_replacing_deckblatt(qtbot):
    container = Container(AppConfig())
    register_default_services(container)
    view = LayoutView(container)
    qtbot.addWidget(view)
    tabs = view.findChild(QTabWidget)
    assert tabs is not None
    tab_names = [tabs.tabText(i) for i in range(tabs.count())]
    assert "Cover" in tab_names and "Deckblatt" in tab_names
    assert view.findChild(ui.CoverDesignerPanel) is not None


def test_watermark_tab_uses_portable_output_and_creates_pdf(qtbot, qapp, tmp_path, monkeypatch, request):
    previous = qapp.styleSheet(), qapp.palette(), qapp.property("xwDesktopTheme")
    def restore_theme():
        qapp.setStyleSheet(previous[0])
        qapp.setPalette(previous[1])
        qapp.setProperty("xwDesktopTheme", previous[2])
    request.addfinalizer(restore_theme)
    apply_app_theme(qapp, "dark_gold")
    root = tmp_path / "custom sync"
    root.mkdir()
    notes = root / "02 XeisWorks" / "05 Noten"
    notes.mkdir(parents=True)
    monkeypatch.setattr(onedrive_paths, "_account_roots", lambda: [("OneDrive - XeisWorks", root)])
    container = Container(AppConfig())
    register_default_services(container)
    view = LayoutView(container)
    qtbot.addWidget(view)
    tabs = view.findChild(QTabWidget)
    tabs.setCurrentIndex(tabs.count() - 1)
    # Keep the requested logical dimensions on smaller CI desktops as well.
    view.setFixedSize(1060, 680)
    view.show()
    qtbot.waitExposed(view)
    assert view._watermark_output_lbl.text() == r"OneDrive - XeisWorks\02 XeisWorks\24 Digitale Lizensierung"
    assert layout_ui._WATERMARK_SOURCE_DIR == r"OneDrive - XeisWorks\02 XeisWorks\05 Noten"
    assert not view._watermark_open_btn.isEnabled()
    assert view._watermark_preview.page_count == 0
    assert view.grab().save(str(tmp_path / "watermark.png"))
    chosen = root / "selected"
    chosen.mkdir()
    monkeypatch.setattr("xw_office.ui.modules.layout.view.QFileDialog.getExistingDirectory", lambda *_: str(chosen))
    view._pick_watermark_output_dir()
    assert view._watermark_output_lbl.text() == r"OneDrive - XeisWorks\selected"
    nested = notes / "Notenausgabe mit sehr langer Bezeichnung für die Layoutprüfung"
    nested.mkdir()
    source = nested / "Piece GESAMT.pdf"
    with fitz.open() as document:
        for index in range(3):
            page = document.new_page()
            page.insert_text((72, 100), f"Testseite {index + 1}", fontsize=20)
            for y in range(160, 680, 70):
                for line in range(5):
                    page.draw_line((70, y + line * 8), (525, y + line * 8))
        document.save(source)
    source_before = source.read_bytes()
    starts = []
    selections = iter([str(source), ""])

    def pick_source(_parent, _title, start, _filter):
        starts.append(Path(start))
        return next(selections), "PDF (*.pdf)"

    monkeypatch.setattr(layout_ui.QFileDialog, "getOpenFileName", pick_source)
    view._pick_watermark_source()
    assert view._watermark_source_path == str(source)
    assert view._watermark_source_lbl.text().startswith(layout_ui._WATERMARK_SOURCE_DIR)
    assert starts == [notes]
    errors = []
    monkeypatch.setattr("xw_office.ui.modules.layout.view.QMessageBox.critical", lambda *args: errors.append(args))
    view._watermark_name.setText("Anna Example")
    view._watermark_run_btn.click()
    assert not view._watermark_name.isEnabled()
    assert not view._watermark_open_btn.isEnabled()
    qtbot.waitUntil(lambda: view._worker is None, timeout=10000)
    assert not errors
    output = chosen / "Piece - Anna Example.pdf"
    assert output.is_file()
    assert source.read_bytes() == source_before
    assert view._watermark_status.text().startswith("Gespeichert:")
    assert view._watermark_run_btn.isEnabled()
    assert view._watermark_preview.page_count == 3
    assert view._watermark_preview.page_number == 1
    assert not view._watermark_preview._actions.isVisible()
    assert view._watermark_open_btn.isEnabled()
    with fitz.open(output) as document:
        assert all("Anna Example" in page.get_text() for page in document)
    view._watermark_preview._next.click()
    assert view._watermark_preview.page_number == 2
    view._watermark_preview._zoom.setCurrentText("150 %")
    assert view._watermark_preview._view.zoomFactor() == 1.5
    view._watermark_preview._zoom.setCurrentText("Ganze Seite")
    view._pick_watermark_source()  # Cancel must not discard the generated PDF.
    assert starts == [notes, notes]
    assert view._watermark_open_btn.isEnabled()
    opened = []
    monkeypatch.setattr(layout_ui.QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile()) or True)
    view._watermark_open_btn.click()
    assert [Path(path) for path in opened] == [output]
    warnings = []
    monkeypatch.setattr(layout_ui.QMessageBox, "warning", lambda *args: warnings.append(args))
    monkeypatch.setattr(layout_ui.QDesktopServices, "openUrl", lambda _url: False)
    view._watermark_open_btn.click()
    assert len(warnings) == 1 and "nicht geöffnet" in warnings[0][2]
    assert view._watermark_open_btn.isEnabled()
    screenshot_dir = Path(".tmp/watermark-preview")
    screenshot_dir.mkdir(parents=True, exist_ok=True)
    qtbot.wait(150)
    assert view.width() == 1060 and view.height() == 680
    assert tabs.currentWidget().findChild(QScrollArea).horizontalScrollBar().maximum() == 0
    assert view.grab().save(str(screenshot_dir / "dark-gold-1060.png"))
    view.setFixedSize(1380, 960)
    qtbot.wait(100)
    assert view.grab().save(str(screenshot_dir / "dark-gold-1380.png"))
    view.setFixedSize(1060, 520)
    # Windows can clamp the top-level window to a different height at high DPI.
    # Constrain the actual controls pane so the overflow check is reproducible.
    controls_scroll = tabs.currentWidget().findChild(QScrollArea)
    controls_scroll.setMaximumHeight(320)
    view._watermark_source_lbl.setText(view._watermark_source_lbl.text() + r"\Sehr langer weiterer Unterordner" * 20)
    qtbot.waitUntil(lambda: controls_scroll.verticalScrollBar().maximum() > 0)
    assert controls_scroll.horizontalScrollBar().maximum() == 0
    controls_scroll.ensureWidgetVisible(view._watermark_run_btn)
    assert controls_scroll.verticalScrollBar().value() > 0
    view._watermark_name.setText("Another Example")
    assert view._watermark_preview.page_count == 0
    assert not view._watermark_open_btn.isEnabled()
    assert view._watermark_output_path is None
    source.unlink()
    view._watermark_run_btn.click()
    qtbot.waitUntil(lambda: view._worker is None, timeout=10000)
    assert len(errors) == 1
    assert view._watermark_status.text().startswith("Erstellung fehlgeschlagen:")
    assert view._watermark_run_btn.isEnabled()
    assert view._watermark_name.isEnabled()
    assert not view._watermark_open_btn.isEnabled()


def test_watermark_preview_error_allows_opening_saved_pdf(qtbot, tmp_path, monkeypatch):
    container = Container(AppConfig())
    register_default_services(container)
    view = LayoutView(container)
    qtbot.addWidget(view)
    output = tmp_path / "saved.pdf"
    output.write_bytes(b"%PDF-1.4 invalid")
    view._on_watermark_done(str(output))
    assert view._watermark_preview.page_count == 0
    assert "Vorschau nicht verfügbar" in view._watermark_preview._title.text()
    assert view._watermark_open_btn.isEnabled()
    opened = []
    monkeypatch.setattr(layout_ui.QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile()) or True)
    view._watermark_open_btn.click()
    assert [Path(path) for path in opened] == [output]
    # QtPdf can retain a Windows file handle; simulate an unavailable sync file.
    is_file = Path.is_file
    monkeypatch.setattr(Path, "is_file", lambda path: path != output and is_file(path))
    warnings = []
    monkeypatch.setattr(layout_ui.QMessageBox, "warning", lambda *args: warnings.append(args))
    view._watermark_open_btn.click()
    assert len(opened) == 1
    assert len(warnings) == 1 and "verschoben oder gelöscht" in warnings[0][2]
    assert not view._watermark_open_btn.isEnabled()


@pytest.mark.parametrize("account_available", [False, True])
def test_watermark_missing_notes_folder_shows_warning(qtbot, tmp_path, monkeypatch, account_available):
    monkeypatch.setattr(onedrive_paths, "_account_roots", lambda: [
        ("OneDrive - XeisWorks", tmp_path),
    ] if account_available else [])
    container = Container(AppConfig())
    register_default_services(container)
    view = LayoutView(container)
    qtbot.addWidget(view)
    warnings = []
    monkeypatch.setattr(layout_ui.QMessageBox, "warning", lambda *args: warnings.append(args))
    monkeypatch.setattr(layout_ui.QFileDialog, "getOpenFileName", lambda *_: pytest.fail("Unexpected file picker"))
    view._pick_watermark_source()
    assert len(warnings) == 1
    assert "nicht verfügbar" in warnings[0][2]
    assert view._watermark_source_path is None
    assert not view._watermark_open_btn.isEnabled()


def test_cover_preview_and_export(qtbot, tmp_path, monkeypatch):
    font = Path(os.getenv("WINDIR", r"C:\Windows")) / "Fonts" / "arial.ttf"
    if not font.exists():
        pytest.skip("No installed test font")
    repo = tmp_path / "backgrounds"
    repo.mkdir()
    Image.new("RGB", (746, 1000), "white").save(repo / "Own.png")
    monkeypatch.setattr(cover, "_shared_dir", lambda _: None)
    monkeypatch.setattr(ui, "find_cover_fonts", lambda: {"Book Antiqua": font, "Deneane": font})
    class Settings:
        def __init__(self, *_args):
            pass
        def value(self, _key, default, **_kwargs):
            return default
        def setValue(self, *_args):
            pass
    monkeypatch.setattr(ui, "QSettings", Settings)
    panel = ui.CoverDesignerPanel(repo_dir=repo)
    qtbot.addWidget(panel)
    panel.show()
    qtbot.waitUntil(lambda: panel._design is not None)
    assert not panel._save.isEnabled()
    panel._title.setText("Cabernet")
    panel._title_mode.setCurrentIndex(1)
    assert panel._second_line.isEnabled()
    panel._second_line.setText("Polka")
    panel._composer.setText("Müller")
    panel._arranger.setText("O'Connor")
    panel._edition.setText("Partitur")
    qtbot.waitUntil(lambda: panel._save.isEnabled())
    assert panel._design.title_size_px == 34
    target = tmp_path / "cover.png"
    monkeypatch.setattr(ui.QFileDialog, "getSaveFileName", lambda *_: (str(target), "PNG (*.png)"))
    panel._save.click()
    assert target.exists()
    with Image.open(target) as exported:
        assert exported.size == (746, 1000)
        assert exported.tobytes() == panel._design.image.tobytes()
    assert panel._open_export_button.isEnabled()
