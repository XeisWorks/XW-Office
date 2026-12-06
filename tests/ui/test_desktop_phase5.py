"""Final native common-dialog and status theme checks, using synthetic text."""
from pathlib import Path
import os

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QLabel, QWidget, QVBoxLayout, QGroupBox

from xw_office.ui.dialogs.confirm_dialog import ConfirmDialog
from xw_office.ui.dialogs.progress_dialog import ProgressDialog
from xw_office.ui.modules.rechnungen.prepayment_action_dialog import PrepaymentActionDialog
from xw_office.ui.theme import apply_app_theme
from xw_office.ui.widgets.semantic_text import set_text_role
from xw_office.ui.widgets.progress_overlay import ProgressOverlay
from xw_office.ui.design_tokens import SEMANTIC_TEXT_DARK, SEMANTIC_TEXT_LIGHT


def test_common_dialogs_and_status_roles(qtbot, qapp):
    previous = qapp.styleSheet(), qapp.palette(), qapp.property("xwDesktopTheme")
    output = Path(".tmp/phase5")
    output.mkdir(parents=True, exist_ok=True)
    suffix = os.environ.get("XW_INVOICE_SCREENSHOT_SUFFIX", "")
    try:
        apply_app_theme(qapp, "dark_gold")
        parent = QWidget()
        qtbot.addWidget(parent)
        layout = QVBoxLayout(parent)
        group = QGroupBox("Status: synthetische Beispiele")
        statuses = QVBoxLayout(group)
        labels = {}
        for role in ("success", "warning", "danger"):
            label = QLabel(f"{role}: Teststatus")
            set_text_role(label, role)
            statuses.addWidget(label)
            labels[role] = label
        layout.addWidget(group)
        parent.resize(600, 300)
        parent.show()
        qtbot.wait(30)
        for role, label in labels.items():
            assert label.palette().color(QPalette.ColorRole.WindowText) == QColor(SEMANTIC_TEXT_DARK[role])
        assert parent.grab().save(str(output / f"status-dark{suffix}.png"))
        prepayment = PrepaymentActionDialog(parent, "Vorkasse", "Synthetischer Beleg\n" * 80)
        qtbot.addWidget(prepayment)
        prepayment.add_action("confirm", "Zahlung buchen und f\u00fcr START freigeben")
        disabled = prepayment.add_action("recovery", "Unklaren Versand abgleichen", enabled=False)
        later = prepayment.add_action("later", "Sp\u00e4ter pr\u00fcfen")
        prepayment.resize(480, 540)
        prepayment.show()
        qtbot.wait(30)
        assert not disabled.isEnabled() and not disabled.icon().isNull()
        assert later.height() == 38
        assert prepayment.grab().save(str(output / f"vorkasse{suffix}.png"))
        apply_app_theme(qapp, "light_blue")
        assert later.height() == 38
        for role, label in labels.items():
            assert label.palette().color(QPalette.ColorRole.WindowText) == QColor(SEMANTIC_TEXT_LIGHT[role])
        assert parent.grab().save(str(output / f"status-light{suffix}.png"))
        qtbot.mouseClick(later, Qt.MouseButton.LeftButton)
        assert prepayment.selected_action == "later"
        apply_app_theme(qapp, "dark_gold")
        confirm = ConfirmDialog("Testbestaetigung", "Diese Aktion wurde nicht ausgefuehrt.\n" * 30, True, parent)
        qtbot.addWidget(confirm)
        confirm.show()
        qtbot.wait(30)
        assert confirm.grab().save(str(output / f"confirm{suffix}.png"))
        qtbot.keyClick(confirm, Qt.Key.Key_Escape)
        assert not confirm.isVisible()
        progress = ProgressDialog("Testlauf", parent)
        qtbot.addWidget(progress)
        progress.set_progress(42, "Synthetischer Fortschritt")
        progress.show()
        qtbot.wait(30)
        assert progress.grab().save(str(output / f"progress{suffix}.png"))
        qtbot.mouseClick(progress._cancel_btn, Qt.MouseButton.LeftButton)
        assert progress.cancelled
        overlay = ProgressOverlay(parent)
        overlay.show_with_message("Synthetischer Ladezustand")
        assert overlay.isVisible() and overlay.geometry() == parent.rect()
        assert parent.grab().save(str(output / f"loading{suffix}.png"))
        overlay.hide()
    finally:
        qapp.setStyleSheet(previous[0])
        qapp.setPalette(previous[1])
        qapp.setProperty("xwDesktopTheme", previous[2])


def test_product_hub_desktop_launcher(qtbot, qapp, monkeypatch):
    from types import SimpleNamespace
    from xw_office.ui.modules.products.hub_launcher import ProductHubLauncherView
    from xw_office.ui.widgets.actions import ActionButton

    previous = qapp.styleSheet(), qapp.palette(), qapp.property("xwDesktopTheme")
    output = Path(".tmp/phase5")
    output.mkdir(parents=True, exist_ok=True)
    suffix = os.environ.get("XW_INVOICE_SCREENSHOT_SUFFIX", "")
    urls = []
    monkeypatch.setattr("xw_office.ui.modules.products.hub_launcher.QDesktopServices",
                        SimpleNamespace(openUrl=lambda url: urls.append(url.toString())))
    try:
        apply_app_theme(qapp, "dark_gold")
        view = ProductHubLauncherView(hub_base_url="https://example.test")
        qtbot.addWidget(view)
        view.resize(1060, 680)
        view.show()
        button = view.findChild(ActionButton)
        assert button.height() == 30 and not button.icon().isNull()
        assert view.grab().save(str(output / f"product-hub-launcher{suffix}.png"))
        qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
        assert urls == ["https://example.test/app/"]
    finally:
        qapp.setStyleSheet(previous[0])
        qapp.setPalette(previous[1])
        qapp.setProperty("xwDesktopTheme", previous[2])


def test_reprint_preview_semantic_status(qtbot, qapp):
    from xw_office.services.inventory.service import ReprintDecision, ReprintPreflight
    from xw_office.ui.modules.rechnungen.reprint_dialog import ReprintPreviewDialog
    from xw_office.ui.widgets.data_table import DataTable, SimpleTableModel

    previous = qapp.styleSheet(), qapp.palette(), qapp.property("xwDesktopTheme")
    output = Path(".tmp/phase5")
    output.mkdir(parents=True, exist_ok=True)
    suffix = os.environ.get("XW_INVOICE_SCREENSHOT_SUFFIX", "")
    try:
        apply_app_theme(qapp, "dark_gold")
        preflight = ReprintPreflight([ReprintDecision("TEST-001", 0, 5, 4, True, 4),
                                      ReprintDecision("TEST-002", 5, 5, 0, False, 0)], False)
        dialog = ReprintPreviewDialog(preflight)
        qtbot.addWidget(dialog)
        dialog.resize(700, 500)
        dialog.show()
        tables = dialog.findChildren(DataTable)
        assert tables[0].model().index(0, 2).data(SimpleTableModel.SEMANTIC_ROLE) == "warning"
        assert tables[1].model().index(0, 1).data(SimpleTableModel.SEMANTIC_ROLE) == "success"
        assert dialog.grab().save(str(output / f"reprint{suffix}.png"))
        qtbot.keyClick(dialog, Qt.Key.Key_Escape)
        assert not dialog.isVisible()
    finally:
        qapp.setStyleSheet(previous[0])
        qapp.setPalette(previous[1])
        qapp.setProperty("xwDesktopTheme", previous[2])


def test_critical_business_dialog_screenshots(qtbot, qapp):
    from types import SimpleNamespace
    from PySide6.QtWidgets import QScrollArea, QPlainTextEdit, QPushButton
    from xw_office.core.config import AppConfig
    from xw_office.core.container import Container
    from xw_office.services.special_orders import SpecialOrderService
    from xw_office.services.flow_api import FlowRefundsClient
    from xw_office.services.draft_invoice.service import ProductDraft, ProductIssue
    from xw_office.ui.modules.rechnungen.special_order_dialog import SpecialOrderDialog
    from xw_office.ui.modules.rechnungen.refunds_dialog import RefundsDialog
    from xw_office.ui.modules.rechnungen.product_preflight_dialog import ProductPreflightDialog
    from xw_office.ui.modules.taxes.result_dialog import OperationResultDialog

    previous = qapp.styleSheet(), qapp.palette(), qapp.property("xwDesktopTheme")
    output = Path(".tmp/phase5")
    output.mkdir(parents=True, exist_ok=True)
    suffix = os.environ.get("XW_INVOICE_SCREENSHOT_SUFFIX", "")

    def shot(widget, name):
        assert widget.grab().save(str(output / f"{name}{suffix}.png"))

    try:
        apply_app_theme(qapp, "dark_gold")
        container = Container(AppConfig())
        products = [SimpleNamespace(id=str(i), sku=f"TEST-{i:03}", name=f"Synthetischer Artikel {i}", price=24.0)
                    for i in range(12)]
        container.register(SpecialOrderService, lambda _: SimpleNamespace(list_wix_products=lambda: products))
        container.register(FlowRefundsClient, lambda _: SimpleNamespace(list_refunds=lambda **_: [
            {"wix_refund_id": "refund-test-1", "wix_order_number": "12345", "amount": 24.5,
             "currency": "EUR", "wix_refund_status": "SUCCEEDED", "sevdesk_action": "creditnote",
             "process_status": "done_creditnote", "sevdesk_credit_note_id": "credit-test"},
            {"wix_refund_id": "refund-test-2", "wix_order_number": "12346", "amount": 5.0,
             "currency": "EUR", "wix_refund_status": "PENDING", "process_status": "pending"},
        ]))
        special = SpecialOrderDialog(container)
        qtbot.addWidget(special)
        special.resize(820, 600)
        special.show()
        qtbot.waitUntil(lambda: special._worker is None and special._status.text().startswith("Wix-Produkte:"))
        special._title.setText("Synthetische Sonderanfertigung")
        shot(special, "sonderauftrag")
        special._mode.setCurrentIndex(2)
        qtbot.wait(30)
        assert not special._title.isVisible() and special._product_list.isVisible()
        assert special._create_btn.isVisible() and special.rect().contains(special._create_btn.geometry())
        assert special.findChild(QScrollArea).horizontalScrollBar().maximum() == 0
        shot(special, "sonderauftrag-digital")
        special.reject()
        refund = RefundsDialog(container)
        qtbot.addWidget(refund)
        refund.resize(980, 520)
        refund.show()
        qtbot.waitUntil(lambda: refund._worker is None and refund._table.rowCount() == 2)
        assert refund._table.rowHeight(0) >= 30
        assert refund._table.item(0, 2).textAlignment() & Qt.AlignmentFlag.AlignRight
        shot(refund, "stornos")
        refund.reject()
        issue = ProductIssue(sku="TEST-001", wix_name="Synthetischer Artikel", wix_order_number="12345",
                             wix_description="Synthetischer Text", wix_price_gross=24.5, is_digital=False,
                             draft=ProductDraft(name="Synthetischer Artikel", sku="TEST-001", text="Test",
                                                internal_comment="", price_gross=24.5, tax_rate=19.0,
                                                unity={"id": 1, "objectName": "Unity"}, category_id="TEST",
                                                category_name="Test"))
        preflight = ProductPreflightDialog(issue, part_categories=[{"id": "TEST", "name": "Test"}])
        qtbot.addWidget(preflight)
        preflight.show()
        shot(preflight, "produkt-pruefung")
        preflight.reject()
        result = OperationResultDialog(None, tone="error", title="Synthetischer Fehler",
                                       summary="Vorgang nicht ausgefuehrt", details="Testdiagnose ohne Kundendaten")
        qtbot.addWidget(result)
        result.show()
        shot(result, "steuer-fehler")
        result.findChild(QPushButton).click()
        assert result.findChild(QPlainTextEdit).isVisible()
        shot(result, "steuer-fehler-details")
        result.reject()
    finally:
        qapp.setStyleSheet(previous[0])
        qapp.setPalette(previous[1])
        qapp.setProperty("xwDesktopTheme", previous[2])
