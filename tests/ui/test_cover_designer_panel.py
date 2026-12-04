"""Desktop cover tab and live preview smoke tests."""
from __future__ import annotations

import os
from pathlib import Path

import pytest
from PIL import Image
from PySide6.QtWidgets import QTabWidget

from xw_office.bootstrap import register_default_services
from xw_office.core.config import AppConfig
from xw_office.core.container import Container
from xw_office.services.layout import cover_designer as cover
from xw_office.ui.modules.layout import cover_designer_panel as ui
from xw_office.ui.modules.layout.view import LayoutView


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
