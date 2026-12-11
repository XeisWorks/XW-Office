"""Desktop cover tab and live preview smoke tests."""
from __future__ import annotations

import os
from pathlib import Path

import pytest
import fitz
from PIL import Image
from PySide6.QtWidgets import QTabWidget

from xw_office.bootstrap import register_default_services
from xw_office.core.config import AppConfig
from xw_office.core import onedrive_paths
from xw_office.core.container import Container
from xw_office.services.layout import cover_designer as cover
from xw_office.ui.modules.layout import cover_designer_panel as ui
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
    monkeypatch.setattr(onedrive_paths, "_account_roots", lambda: [("OneDrive - XeisWorks", root)])
    container = Container(AppConfig())
    register_default_services(container)
    view = LayoutView(container)
    qtbot.addWidget(view)
    tabs = view.findChild(QTabWidget)
    tabs.setCurrentIndex(tabs.count() - 1)
    view.resize(1060, 680)
    view.show()
    qtbot.waitExposed(view)
    assert view._watermark_output_lbl.text() == r"OneDrive - XeisWorks\02 XeisWorks\24 Digitale Lizensierung"
    assert view.grab().save(str(tmp_path / "watermark.png"))
    chosen = root / "selected"
    chosen.mkdir()
    monkeypatch.setattr("xw_office.ui.modules.layout.view.QFileDialog.getExistingDirectory", lambda *_: str(chosen))
    view._pick_watermark_output_dir()
    assert view._watermark_output_lbl.text() == r"OneDrive - XeisWorks\selected"
    source = tmp_path / "Piece GESAMT.pdf"
    with fitz.open() as document:
        document.new_page()
        document.save(source)
    errors = []
    monkeypatch.setattr("xw_office.ui.modules.layout.view.QMessageBox.information", lambda *_: None)
    monkeypatch.setattr("xw_office.ui.modules.layout.view.QMessageBox.critical", lambda *args: errors.append(args))
    view._watermark_source_path = str(source)
    view._watermark_name.setText("Anna Example")
    view._run_watermark()
    qtbot.waitUntil(lambda: view._worker is None, timeout=10000)
    assert not errors
    assert (chosen / "Piece - Anna Example.pdf").is_file()
    assert view._watermark_status.text().startswith("Gespeichert:")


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
