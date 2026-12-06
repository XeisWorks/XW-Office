"""Native Phase 2 review using synthetic desktop data only."""
import os
from pathlib import Path
import sys
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import QSettings

from xw_office.core.config import AppConfig, PrintingSection
from xw_office.core.container import Container
from xw_office.print_center.article_dialog import ArticleDialog
from xw_office.print_center.models import PrintArticle
from xw_office.print_center.service import PrintCenterService
from xw_office.print_center.window import PrintCenterWindow
from xw_office.services.crm import CrmService
from xw_office.ui.modules.crm.view import CrmView, _DEMO_CONTACTS
from xw_office.ui.modules.gutscheine.view import GutscheineView
from xw_office.ui.modules.products.view import ProductsView, _SyncRow
from xw_office.ui.theme import apply_app_theme
from xw_office.ui.widgets.actions import ActionButton


@pytest.mark.skipif(sys.platform != "win32", reason="Native Windows screenshots")
def test_phase2_workspace(qtbot, qapp, monkeypatch, tmp_path):
    prior_style, prior_palette = qapp.styleSheet(), qapp.palette()
    prior_theme = qapp.property("xwDesktopTheme")
    apply_app_theme(qapp, "dark_gold")
    output = Path(".tmp/phase2")
    output.mkdir(parents=True, exist_ok=True)
    suffix = os.environ.get("XW_INVOICE_SCREENSHOT_SUFFIX", "")
    container = Container(AppConfig())
    crm_service = MagicMock(spec=CrmService)
    crm_service.has_live_connection.return_value = False
    container.register(CrmService, lambda _: crm_service)
    monkeypatch.setattr(CrmView, "_load_contacts", lambda *_: None)
    monkeypatch.setattr(GutscheineView, "reload", lambda *a, **k: None)
    monkeypatch.setattr(ProductsView, "_load_sync_sources", lambda *a, **k: None)
    monkeypatch.setattr("xw_office.print_center.window.QSettings", lambda *_: QSettings(
        str(tmp_path / "print.ini"), QSettings.Format.IniFormat))
    voucher = GutscheineView(container)
    voucher._on_result([{"Ref": "G-001", "Kunde": "Testverein mit langem Namen", "Betrag": "50,00 EUR",
                         "Status": "Offen", "Hinweis": "Synthetische Notiz", "Mark.": "-"}])
    crm = CrmView(container)
    crm._on_contacts_loaded(_DEMO_CONTACTS)
    products = ProductsView(container)
    products._populate_sync_table([
        _SyncRow(sku=f"TEST-{i:03d}", name=f"Testprodukt {i}: Notensatz fuer ein grosses Ensemble",
                 wix_id="demo-wix", sevdesk_id="123456", local_present=False, wix_present=True,
                 sevdesk_present=True, local_stock=0, wix_stock=10, sevdesk_stock=10,
                 local_brand="", wix_brand="Test", local_price="", wix_price="24.90",
                 sevdesk_price="24.90", status="Wix + sevDesk, nicht lokal", can_create_sevdesk=False)
        for i in range(20)
    ])
    products._sync_status_lbl.setText("20 synthetische Vergleichsprodukte")
    print_service = MagicMock(spec=PrintCenterService)
    print_service.shutdown.return_value = True
    print_service.list_articles.return_value = [
        PrintArticle(id=f"test:{i}", name=f"Testartikel {i} mit langem Namen", source="official", sku=f"TEST-{i}")
        for i in range(12)
    ]
    print_service.printing_settings.return_value = PrintingSection()
    printer = PrintCenterWindow(print_service)
    article = ArticleDialog(PrintingSection())
    cases = [("gutscheine", voucher), ("crm", crm), ("produkte", products), ("print-center", printer), ("druckartikel", article)]
    try:
        for name, widget in cases:
            qtbot.addWidget(widget)
            for width, height in ((1380, 960), (1060, 680)):
                widget.resize(width, height)
                widget.show()
                if widget is printer:
                    qtbot.waitUntil(lambda: printer._worker is None)
                if widget is voucher:
                    voucher._table.selectRow(0)
                    assert voucher._detail.isVisible()
                qtbot.wait(50)
                assert widget.width() <= width
                assert widget.grab().save(str(output / f"{name}-{width}{suffix}.png"))
                buttons = widget.findChildren(ActionButton)
                assert buttons and all(not b.icon().isNull() for b in buttons)
            widget.hide()
        apply_app_theme(qapp, "light_gold")
        products.show()
        qtbot.wait(50)
        assert products._sync_load_btn._last_light
        assert products.grab().save(str(output / f"produkte-light{suffix}.png"))
        print_service.print_article.assert_not_called()
        print_service.save_own.assert_not_called()
    finally:
        for _, widget in cases:
            widget.hide()
        qapp.setStyleSheet(prior_style)
        qapp.setPalette(prior_palette)
        qapp.setProperty("xwDesktopTheme", prior_theme)

@pytest.mark.skipif(sys.platform != "win32", reason="Native Windows screenshots")
def test_phase2_shipment_dialogs(qtbot, qapp):
    from tests.ui.test_offene_sendungen_dialog import _FakeContainer, _FakeSendungenService, _wait_dialog_loaded
    from tests.ui.test_buyer_note_review_dialog import _case
    from xw_office.ui.modules.rechnungen.offene_sendungen_dialog import OffeneSendungenDialog
    from xw_office.ui.modules.rechnungen.buyer_note_review_dialog import BuyerNoteReviewDialog

    prior_style, prior_palette = qapp.styleSheet(), qapp.palette()
    prior_theme = qapp.property("xwDesktopTheme")
    apply_app_theme(qapp, "dark_gold")
    output = Path(".tmp/phase2")
    output.mkdir(parents=True, exist_ok=True)
    suffix = os.environ.get("XW_INVOICE_SCREENSHOT_SUFFIX", "")
    service = _FakeSendungenService()
    shipment = OffeneSendungenDialog(_FakeContainer(service))
    buyer_note = BuyerNoteReviewDialog([_case("1"), _case("2")], allow_delivery_note=False)
    try:
        for label, dialog in [("sendungen", shipment), ("kaeufernotiz", buyer_note)]:
            qtbot.addWidget(dialog)
            dialog.show()
            if dialog is shipment:
                _wait_dialog_loaded(qtbot, shipment)
                shipment._silent_refresh_timer.stop()
            for width, height in ((1600, 1000), (1280, 720)):
                dialog.resize(width, height)
                qtbot.wait(50)
                assert dialog.width() <= width
                assert dialog.grab().save(str(output / f"{label}-{width}{suffix}.png"))
            dialog.reject()
        assert not service.mark_done_calls
        assert buyer_note.selections() == {}
    finally:
        shipment.hide()
        buyer_note.hide()
        qapp.setStyleSheet(prior_style)
        qapp.setPalette(prior_palette)
        qapp.setProperty("xwDesktopTheme", prior_theme)
