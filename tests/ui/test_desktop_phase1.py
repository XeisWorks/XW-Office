"""Native screenshots and interaction checks for shared desktop components."""
import os
from pathlib import Path
import sys

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QScrollArea, QTabWidget

from xw_office.core.config import AppConfig
from xw_office.core.container import Container
from xw_office.core.signals import AppSignals
from xw_office.ui.home_view import DashboardCard, HomeView
from xw_office.ui.modules.settings.view import SettingsView
from xw_office.ui.theme import apply_app_theme
from xw_office.ui.widgets.actions import ActionButton
from tests.ui.test_settings_view_smoke import _build_container_with_secrets


@pytest.mark.skipif(sys.platform != "win32", reason="Windows native screenshot")
def test_phase1_home_settings(qtbot, qapp, monkeypatch):
    prior_style, prior_palette = qapp.styleSheet(), qapp.palette()
    prior_theme = qapp.property("xwDesktopTheme")
    apply_app_theme(qapp, "dark_gold")
    output = Path(".tmp/phase1")
    output.mkdir(parents=True, exist_ok=True)
    suffix = os.environ.get("XW_INVOICE_SCREENSHOT_SUFFIX", "")
    container = Container(AppConfig())
    signals = AppSignals()
    container.register(AppSignals, lambda _: signals)
    home = HomeView(container)
    qtbot.addWidget(home)
    monkeypatch.setattr(SettingsView, "_load_queue_settings", lambda *_: None)
    monkeypatch.setattr(SettingsView, "_load_fulfillment_mail_template", lambda *_: None)
    settings = SettingsView(_build_container_with_secrets({"MS_GRAPH_TRANSFER_MAILBOX": "demo@example.test"}))
    qtbot.addWidget(settings)
    settings._mail_test_recipient.setText('demo@example.test')
    try:
        cards = home.findChildren(DashboardCard)
        assert len(cards) == 14
        for card in cards:
            glyph = card.findChild(QLabel, "desktopCardIcon")
            assert glyph is not None and not glyph.pixmap().isNull()
        for width, height in ((1380, 960), (1060, 680)):
            home.resize(width, height)
            home.show()
            qtbot.wait(50)
            assert home.grab().save(str(output / f"home-{width}{suffix}.png"))
            assert home.findChild(QScrollArea).horizontalScrollBar().maximum() == 0
            settings.resize(width, height)
            settings.show()
            tabs = settings.findChild(QTabWidget)
            for i in range(tabs.count()):
                tabs.setCurrentIndex(i)
                qtbot.wait(50)
                assert settings.grab().save(str(output / f"settings-{i}-{width}{suffix}.png"))
                assert tabs.widget(i).horizontalScrollBar().maximum() == 0
        hits = []
        signals.navigate_to_module.connect(hits.append)
        card = home.findChild(DashboardCard)
        qtbot.keyClick(card, Qt.Key.Key_Space)
        assert hits == ["rechnungen"]
        buttons = settings.findChildren(ActionButton)
        assert buttons and all(not btn.icon().isNull() for btn in buttons)
        apply_app_theme(qapp, "light_gold")
        qtbot.wait(50)
        assert buttons[0]._last_light
        assert settings.grab().save(str(output / f"settings-light{suffix}.png"))
        apply_app_theme(qapp, "dark_gold")
        qtbot.wait(50)
        assert not buttons[0]._last_light
    finally:
        home.hide()
        settings.hide()
        qapp.setStyleSheet(prior_style)
        qapp.setPalette(prior_palette)
        qapp.setProperty("xwDesktopTheme", prior_theme)

def test_shared_component_contract(qtbot):
    from xw_office.ui.widgets.data_table import DataTable
    from xw_office.ui.widgets.detail_panel import DetailPanel
    from xw_office.ui.widgets.form_fields import FormFields
    from xw_office.ui.widgets.toolbar import Toolbar
    from xw_office.ui.widgets.collapsible_section import CollapsibleSection
    from xw_office.ui.widgets.busy_spinner import SearchStatusBanner

    toolbar = Toolbar()
    qtbot.addWidget(toolbar)
    button = toolbar.add_button("save", "Speichern", icon="save", role="primary")
    assert button.height() == 30
    assert button.property("actionRole") == "primary"
    assert not button.icon().isNull()
    table = DataTable(["Name", "Betrag"])
    qtbot.addWidget(table)
    table.apply_compact_density()
    assert table.verticalHeader().defaultSectionSize() == 28
    assert table.horizontalHeader().height() == 30
    form = FormFields()
    qtbot.addWidget(form)
    field = form.add_text("name", "Langer deutscher Feldname")
    assert field.accessibleName() == "Langer deutscher Feldname"
    assert field.minimumHeight() == 30
    section = CollapsibleSection("Weitere Details")
    qtbot.addWidget(section)
    section.show()
    section._header.click()
    assert not section._content.isVisible()
    section._header.click()
    assert section._content.isVisible()
    panel = DetailPanel("Details")
    qtbot.addWidget(panel)
    panel.show()
    panel.findChild(ActionButton).click()
    assert not panel.isVisible()
    banner = SearchStatusBanner()
    qtbot.addWidget(banner)
    hits = []
    banner.reset_requested.connect(lambda: hits.append(True))
    banner.show_busy("Suche läuft")
    assert banner._spinner.isVisible()
    banner.show_result("Keine Treffer")
    assert not banner._spinner.isVisible()
    banner._reset.click()
    assert hits == [True]

@pytest.mark.skipif(sys.platform != "win32", reason="Windows native screenshot")
def test_shared_dialogs(qtbot, qapp):
    from PySide6.QtWidgets import QDialogButtonBox
    from xw_office.ui.dialogs.confirm_dialog import ConfirmDialog
    from xw_office.ui.dialogs.progress_dialog import ProgressDialog
    from xw_office.ui.dialogs.text_dialog import TextDialog
    prior_style, prior_palette = qapp.styleSheet(), qapp.palette()
    prior_theme = qapp.property("xwDesktopTheme")
    apply_app_theme(qapp, "dark_gold")
    output = Path(".tmp/phase1")
    output.mkdir(parents=True, exist_ok=True)
    suffix = os.environ.get("XW_INVOICE_SCREENSHOT_SUFFIX", "")
    confirm = ConfirmDialog("Bestätigung", "Synthetische Vorschau einer langen Beschreibung. " * 40, True)
    progress = ProgressDialog("Synthetischer Fortschritt")
    text = TextDialog("Hinweise", "Synthetische Hinweise\n" * 80)
    try:
        for name, dialog in (("confirm", confirm), ("progress", progress), ("text", text)):
            qtbot.addWidget(dialog)
            dialog.show()
            qtbot.wait(30)
            assert dialog.grab().save(str(output / f"dialog-{name}{suffix}.png"))
        scroll = confirm.findChild(QScrollArea)
        assert scroll.verticalScrollBar().maximum() > 0
        buttons = confirm.findChild(QDialogButtonBox)
        assert not buttons.button(QDialogButtonBox.StandardButton.Yes).icon().isNull()
        buttons.button(QDialogButtonBox.StandardButton.Cancel).click()
        assert confirm.result() == 0
        progress._cancel_btn.click()
        assert progress.cancelled
        text.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Close).click()
        assert not text.isVisible()
    finally:
        for dialog in (confirm, progress, text):
            dialog.hide()
        qapp.setStyleSheet(prior_style)
        qapp.setPalette(prior_palette)
        qapp.setProperty("xwDesktopTheme", prior_theme)

@pytest.mark.skipif(sys.platform != "win32", reason="Windows native screenshot")
def test_pdf_preview_preserves_document(qtbot, qapp, tmp_path):
    import fitz
    from xw_office.ui.dialogs.pdf_preview_dialog import PdfPreviewDialog

    path = tmp_path / "synthetic.pdf"
    with fitz.open() as doc:
        page = doc.new_page(width=320, height=220)
        page.insert_text((30, 60), "XW Office - synthetic preview")
        doc.save(str(path))
    before = path.read_bytes()
    prior_style, prior_palette = qapp.styleSheet(), qapp.palette()
    prior_theme = qapp.property("xwDesktopTheme")
    apply_app_theme(qapp, "dark_gold")
    dialog = PdfPreviewDialog(path)
    qtbot.addWidget(dialog)
    dialog.resize(700, 500)
    try:
        dialog.show()
        qtbot.wait(30)
        assert dialog._img_layout.count() == 1
        assert path.read_bytes() == before
        output = Path(".tmp/phase1")
        output.mkdir(parents=True, exist_ok=True)
        suffix = os.environ.get("XW_INVOICE_SCREENSHOT_SUFFIX", "")
        assert dialog.grab().save(str(output / f"dialog-pdf{suffix}.png"))
    finally:
        dialog.hide()
        qapp.setStyleSheet(prior_style)
        qapp.setPalette(prior_palette)
        qapp.setProperty("xwDesktopTheme", prior_theme)
