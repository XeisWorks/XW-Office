"""Native media/tool workspace review; all inputs and output are synthetic/local."""
from dataclasses import replace
import hashlib
import os
from pathlib import Path
import sys
from unittest.mock import MagicMock

import fitz
from PIL import Image
import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QTabWidget, QScrollArea

from xw_office.core.config import AppConfig
from xw_office.core.container import Container
from xw_office.services.filename_generator.service import FilenameGeneratorService
from xw_office.services.filename_generator.wix_media_upload import WixMediaUploadService
from xw_office.services.filename_generator.mh_tracks_cms_import import MhTracksCmsImportService
from xw_office.services.ideas.store import IdeaEntry
from xw_office.services.ideas.stores import MarketingIdeasStore, NotationIdeasStore
from xw_office.services.layout.service import LayoutToolsService
from xw_office.services.layout.sample_pages_service import SamplePageExportService
from xw_office.services.qr_codes.service import QrCodeService
from xw_office.services.xw_copilot.service import XWCopilotService, XWCopilotConfig, AuditEntry
from xw_office.services.xw_copilot.dry_run import XWCopilotDryRunService
from xw_office.services.xw_copilot.ingress import XWCopilotIngress
from xw_office.ui.modules.layout.view import LayoutView
from xw_office.ui.modules.layout.qr_batch_dialog import QrCodeBatchDialog
from xw_office.ui.modules.layout.qr_settings_dialog import QrSettingsDialog
from xw_office.ui.modules.marketing.view import MarketingView
from xw_office.ui.modules.notation.view import NotationView
from xw_office.ui.modules.wuedaramusi.view import WuedaraMusiView
from xw_office.ui.modules.xw_copilot.view import XWCopilotView
from xw_office.ui.theme import apply_app_theme
from xw_office.ui.widgets.actions import ActionButton


@pytest.mark.skipif(sys.platform != "win32", reason="Native Windows screenshots")
def test_phase4_media_workspaces(qtbot, qapp, monkeypatch, tmp_path):
    previous = qapp.styleSheet(), qapp.palette(), qapp.property("xwDesktopTheme")
    apply_app_theme(qapp, "dark_gold")
    output = Path(".tmp/phase4")
    output.mkdir(parents=True, exist_ok=True)
    suffix = os.environ.get("XW_INVOICE_SCREENSHOT_SUFFIX", "")
    container = Container(AppConfig())
    for service in (FilenameGeneratorService, LayoutToolsService, QrCodeService, SamplePageExportService):
        container.register(service, lambda _, cls=service: cls())
    for service in (WixMediaUploadService, MhTracksCmsImportService):
        fake = MagicMock(spec=service)
        fake.is_configured = False
        container.register(service, lambda _, fake=fake: fake)
    marketing_store = MarketingIdeasStore(tmp_path / "marketing.json")
    notation_store = NotationIdeasStore(tmp_path / "notation.json")
    marketing_store.add_idea(IdeaEntry("Test-Kampagne fuer ein Ensemble", "Synthetische Notiz", "ready", "newsletter", "2026-12-15"))
    notation_store.add_idea(IdeaEntry("Testpartitur", "Synthetische Notiz zur Tonart", "in_progress", "transposition"))
    container.register(MarketingIdeasStore, lambda _: marketing_store)
    container.register(NotationIdeasStore, lambda _: notation_store)
    copilot_service = XWCopilotService()
    dry_run = XWCopilotDryRunService()
    ingress = XWCopilotIngress(dry_run, copilot_service)
    container.register(XWCopilotService, lambda _: copilot_service)
    container.register(XWCopilotDryRunService, lambda _: dry_run)
    container.register(XWCopilotIngress, lambda _: ingress)
    for module in ("cover_designer_panel", "sample_pages_panel"):
        monkeypatch.setattr(f"xw_office.ui.modules.layout.{module}.QSettings", lambda *_: QSettings(
            str(tmp_path / "layout.ini"), QSettings.Format.IniFormat))
    monkeypatch.setattr("xw_office.services.layout.cover_designer._shared_dir", lambda _: None)
    font = Path(os.getenv("WINDIR", r"C:\Windows")) / "Fonts" / "arial.ttf"
    if font.is_file():
        monkeypatch.setattr("xw_office.ui.modules.layout.cover_designer_panel.find_cover_fonts", lambda: {"Book Antiqua": font, "Deneane": font})
    layout = LayoutView(container)
    cover_dir = tmp_path / "covers"
    cover_dir.mkdir()
    Image.new("RGB", (746, 1000), "white").save(cover_dir / "Test.png")
    layout._cover_designer_panel._repo_dir = cover_dir
    layout._cover_designer_panel._title.setText("Testcover")
    layout._cover_designer_panel._composer.setText("Musterkomponist")
    layout._watermark_output_lbl.setText(r"C:\Testdaten\Lizenzierung")
    layout._sample_pages_panel._output_folder_edit.setText(r"C:\Testdaten\Export")
    layout._sample_pages_panel._watermark_image_edit.setText(r"C:\Testdaten\Wasserzeichen.png")
    pdf = tmp_path / "Testseite.pdf"
    with fitz.open() as doc:
        page = doc.new_page()
        page.insert_text((72, 90), "Synthetische PDF-Testseite")
        doc.save(pdf)
    before = hashlib.sha256(pdf.read_bytes()).digest()
    layout._sample_pages_panel._add_pdf_paths([str(pdf)])
    marketing = MarketingView(container)
    notation = NotationView(container)
    wuedara = WuedaraMusiView(container)
    copilot = XWCopilotView(container)
    cases = [("layout", layout), ("marketing", marketing), ("notensatz", notation), ("wuedara", wuedara), ("copilot", copilot)]
    try:
        for name, widget in cases:
            qtbot.addWidget(widget)
            for width, height in ((1380, 960), (1060, 680)):
                widget.resize(width, height)
                widget.show()
                if widget in (marketing, notation):
                    qtbot.waitUntil(lambda: widget._load_worker is None)
                    widget._list.setCurrentRow(0)
                    assert widget._delete_btn.isEnabled()
                if widget is copilot:
                    qtbot.waitUntil(lambda: copilot._io_worker is None)
                    copilot._apply_config(XWCopilotConfig(mailbox_address="demo@example.test", default_project="Testprojekt"))
                    copilot._apply_history([AuditEntry("2026-12-01 10:00", "crm.lookup_contact", "test-id", True, "dry_run"), AuditEntry("2026-12-01 10:01", "validation", "test-error", False, "dry_run")])
                tabs = widget.findChild(QTabWidget)
                if tabs is None:
                    qtbot.wait(40)
                    assert widget.grab().save(str(output / f"{name}-{width}{suffix}.png"))
                else:
                    for i in range(tabs.count()):
                        tabs.setCurrentIndex(i)
                        qtbot.wait(60)
                        if widget is layout and tabs.tabText(i) == "Cover" and font.is_file():
                            qtbot.waitUntil(lambda: layout._cover_designer_panel._design is not None)
                        assert widget.grab().save(str(output / f"{name}-{i}-{width}{suffix}.png"))
                    tabs.setCurrentIndex(0)
                assert widget.width() <= width
                assert widget.height() <= height
                assert all(not b.icon().isNull() for b in widget.findChildren(ActionButton))
            widget.hide()
        layout.show()
        tool_tabs = layout.findChild(QTabWidget)
        tool_tabs.setCurrentIndex(4)
        details = layout._filename_rename_panel._advanced_rules
        assert not details._content.isVisible()
        details.set_expanded(True)
        assert details._content.isVisible()
        details.set_expanded(False)
        qtbot.wait(50)
        panes = tool_tabs.currentWidget().findChildren(QScrollArea)
        assert all(pane.horizontalScrollBar().maximum() == 0 for pane in panes)
        assert tool_tabs.tabBar().tabRect(tool_tabs.count() - 1).right() < tool_tabs.tabBar().width()
        layout.hide()
        # Persistence paths stay independent; selected list row is a local-only operation.
        assert marketing._ideas[0].title != notation._ideas[0].title
        assert hashlib.sha256(pdf.read_bytes()).digest() == before
        assert not ingress.is_running
        assert layout._sample_pages_panel._preview.page_count == 1
        apply_app_theme(qapp, "light_gold")
        marketing.show()
        qtbot.wait(50)
        assert marketing._save_btn._last_light
        assert marketing.grab().save(str(output / f"marketing-light{suffix}.png"))
    finally:
        for _, widget in cases:
            widget.hide()
        qapp.setStyleSheet(previous[0])
        qapp.setPalette(previous[1])
        qapp.setProperty("xwDesktopTheme", previous[2])


@pytest.mark.skipif(sys.platform != "win32", reason="Native Windows screenshots")
def test_phase4_qr_dialogs(qtbot, qapp):
    previous = qapp.styleSheet(), qapp.palette(), qapp.property("xwDesktopTheme")
    apply_app_theme(qapp, "dark_gold")
    output = Path(".tmp/phase4")
    output.mkdir(parents=True, exist_ok=True)
    suffix = os.environ.get("XW_INVOICE_SCREENSHOT_SUFFIX", "")
    container = Container(AppConfig())
    qr = QrCodeService()
    container.register(QrCodeService, lambda _: qr)
    batch = QrCodeBatchDialog(container)
    batch._domain_edit.setText("https://example.test")
    batch._refresh_preview()
    settings = QrSettingsDialog(qr, replace(qr.load_settings(), logo_enabled=False, logo_path=""))
    try:
        for name, dialog in (("qr-batch", batch), ("qr-settings", settings)):
            qtbot.addWidget(dialog)
            dialog.resize(1280, 720)
            dialog.show()
            qtbot.wait(100)
            assert dialog.width() <= 1280
            assert dialog.height() <= 720
            assert dialog.grab().save(str(output / f"{name}{suffix}.png"))
            dialog.reject()
    finally:
        batch.hide()
        settings.hide()
        qapp.setStyleSheet(previous[0])
        qapp.setPalette(previous[1])
        qapp.setProperty("xwDesktopTheme", previous[2])


def test_shared_idea_workspace_preserves_separate_local_writes(qtbot, tmp_path):
    container = Container(AppConfig())
    marketing_store = MarketingIdeasStore(tmp_path / "marketing.json")
    notation_store = NotationIdeasStore(tmp_path / "notation.json")
    container.register(MarketingIdeasStore, lambda _: marketing_store)
    container.register(NotationIdeasStore, lambda _: notation_store)
    marketing = MarketingView(container)
    notation = NotationView(container)
    for view, store, title, lane, channel in (
        (marketing, marketing_store, "Lokale Marketingidee", "ready", "newsletter"),
        (notation, notation_store, "Lokales Notenprojekt", "in_progress", "satz"),
    ):
        qtbot.addWidget(view)
        qtbot.waitUntil(lambda: view._load_worker is None)
        assert not view._delete_btn.isEnabled()
        view._title.setPlainText(title)
        view._body.setPlainText("Synthetische Beschreibung")
        view._lane.setCurrentText(lane)
        view._channel.setCurrentText(channel)
        view._save_btn.click()
        qtbot.waitUntil(lambda: view._write_worker is None)
        saved = store.list_ideas()
        assert len(saved) == 1 and saved[0].title == title
        assert saved[0].lane == lane and saved[0].channel == channel
        view._list.setCurrentRow(0)
        assert view._delete_btn.isEnabled()
        assert title in view._detail.toPlainText()
    marketing._delete_btn.click()
    qtbot.waitUntil(lambda: marketing._write_worker is None)
    assert not marketing_store.list_ideas()
    assert len(notation_store.list_ideas()) == 1
