from __future__ import annotations

from pathlib import Path

from xw_office.bootstrap import register_default_services
from xw_office.core.config import AppConfig
from xw_office.core.container import Container
from xw_office.ui.modules.layout.sample_pages_panel import (
    _LEGACY_OUTPUT_FOLDER,
    _LEGACY_WATERMARK_IMAGE,
    SamplePagesPanel,
    _default_output_folder,
    _default_watermark_image,
)
from xw_office.ui.modules.layout.view import LayoutView


def test_layout_view_registers_sample_pages_panel(qtbot) -> None:
    container = Container(AppConfig())
    register_default_services(container)
    view = LayoutView(container)
    qtbot.addWidget(view)

    assert view.findChild(SamplePagesPanel) is not None


def test_sample_pages_panel_add_and_remove_rows(qtbot, tmp_path) -> None:
    from xw_office.services.layout.sample_pages_service import SamplePageExportService

    panel = SamplePagesPanel(SamplePageExportService())
    qtbot.addWidget(panel)

    pdf_path = tmp_path / "sample.pdf"
    pdf_path.write_bytes(b"%PDF-1.4 fake")

    panel._add_pdf_paths([str(pdf_path)])  # noqa: SLF001 - UI smoke test
    assert panel._table.rowCount() == 1  # noqa: SLF001
    assert panel._table.columnCount() == 4  # noqa: SLF001
    assert panel._table.item(0, 2) is not None  # noqa: SLF001

    panel._table.selectRow(0)  # noqa: SLF001
    panel._remove_selected()  # noqa: SLF001
    assert panel._table.rowCount() == 0  # noqa: SLF001


def test_sample_pages_panel_uses_legacy_default_paths(qtbot) -> None:
    from xw_office.services.layout.sample_pages_service import SamplePageExportService

    panel = SamplePagesPanel(SamplePageExportService())
    qtbot.addWidget(panel)

    assert _LEGACY_OUTPUT_FOLDER.endswith(r"02 XeisWorks\27 Notenbeispiele")
    assert _LEGACY_WATERMARK_IMAGE.endswith(r"01 Grafik\XeisWorks_NEU.png")
    assert panel._output_folder_edit.text() == _default_output_folder()  # noqa: SLF001
    assert panel._watermark_image_edit.text() == _default_watermark_image()  # noqa: SLF001


def test_preview_selects_pages_and_changes_mode(qtbot, tmp_path):
    import fitz
    from xw_office.services.layout.sample_pages_service import SamplePageExportService

    path = tmp_path / "sample.pdf"
    with fitz.open() as doc:
        for _ in range(3):
            doc.new_page()
        doc.save(path)
    panel = SamplePagesPanel(SamplePageExportService())
    qtbot.addWidget(panel)
    panel._add_pdf_paths([str(path), str(path)])
    assert panel._table.rowCount() == 1
    assert panel._preview.page_count == 3
    assert panel._open_pdf_button.isEnabled()
    panel._preview._page.setValue(2)
    assert panel._preview.page_number == 2
    panel._preview.selection_requested.emit(2, "normal")
    assert panel._table.item(0, 1).text() == "2"
    panel._preview.selection_requested.emit(2, "watermark")
    assert panel._table.item(0, 1).text() == ""
    assert panel._table.item(0, 2).text() == "2"
    panel._preview.selection_requested.emit(2, "none")
    assert panel._table.item(0, 2).text() == ""
    panel._remove_selected()
    assert panel._preview.page_count == 0
    assert not panel._open_pdf_button.isEnabled()


def test_shared_setting_legacy_path_is_migrated(qtbot, tmp_path, monkeypatch):
    from xw_office.core import onedrive_paths
    from xw_office.services.layout.sample_pages_service import SamplePageExportService
    from xw_office.ui.modules.layout import sample_pages_panel as module

    sync_root = tmp_path / "CurrentSync"
    sync_root.mkdir()
    monkeypatch.setattr(onedrive_paths, "_account_roots", lambda: [("OneDrive", sync_root)])
    class Settings:
        def __init__(self, *_args):
            self.values = {}
        def value(self, key, default, **_kwargs):
            return self.values.get(key, default)
        def setValue(self, key, value):
            self.values[key] = value
        def remove(self, key):
            self.values.pop(key, None)
        def get_value_json(self, key):
            return self.values.get(key)
        def set_value_json(self, key, value):
            self.values[key] = value

    monkeypatch.setattr(module, "QSettings", Settings)
    repo = Settings()
    repo.values[module._OUTPUT_FOLDER_SETTING_KEY] = "C:/Users/bernh/OneDrive/Desktop"
    panel = SamplePagesPanel(SamplePageExportService(), repo)
    qtbot.addWidget(panel)
    assert panel._output_folder_edit.text() == str(sync_root / "Desktop")
    panel._save_path(module._OUTPUT_FOLDER_SETTING_KEY, panel._output_folder_edit.text())
    assert repo.values[module._OUTPUT_FOLDER_SETTING_KEY] == r"OneDrive\Desktop"
    panel._save_path(module._OUTPUT_FOLDER_SETTING_KEY, str(tmp_path / "Local"))
    assert repo.values[module._OUTPUT_FOLDER_SETTING_KEY] == r"OneDrive\Desktop"
    assert panel._load_output_folder() == str(tmp_path / "Local")


def test_export_from_legacy_desktop_path_with_watermark(qtbot, tmp_path, monkeypatch):
    import fitz
    from PIL import Image
    from xw_office.core import onedrive_paths
    from xw_office.services.layout.sample_pages_service import SamplePageExportService
    from xw_office.ui.modules.layout import sample_pages_panel as module

    personal = tmp_path / "LocalPersonal"
    business = tmp_path / "LocalBusiness"
    personal.mkdir()
    business.mkdir()
    monkeypatch.setattr(onedrive_paths, "_account_roots", lambda: [
        ("OneDrive", personal), ("OneDrive - XeisWorks", business),
    ])
    watermark = business / "logo.png"
    Image.new("RGBA", (100, 30), (0, 0, 255, 255)).save(watermark)
    pdf = tmp_path / "Titel.pdf"
    with fitz.open() as doc:
        for _ in range(3):
            doc.new_page()
        doc.save(pdf)
    panel = SamplePagesPanel(SamplePageExportService())
    qtbot.addWidget(panel)
    panel._add_pdf_paths([str(pdf)])
    panel._output_folder_edit.setText("C:/Users/bernh/OneDrive/Desktop")
    panel._watermark_image_edit.setText(r"C:\Users\Other\OneDrive - XeisWorks\logo.png")
    panel._table.item(0, 1).setText("1")
    panel._table.item(0, 2).setText("2-3")
    opened = []
    monkeypatch.setattr(module.QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile()) or True)
    panel._open_pdf_button.click()
    assert Path(opened[-1]) == pdf
    monkeypatch.setattr(module.QMessageBox, "critical", lambda *_args: None)
    panel._start_export()
    qtbot.waitUntil(lambda: panel._worker is None, timeout=10000)
    assert len(list((personal / "Desktop").glob("*.jpg"))) == 3
    assert "3 Seite(n) exportiert" in panel._status_label.text()
    assert panel._open_folder_button.isEnabled()
    assert panel._table.item(0, 3).text() == "3 exportiert"
    panel._open_folder_button.click()
    assert Path(opened[-1]) == personal / "Desktop"
