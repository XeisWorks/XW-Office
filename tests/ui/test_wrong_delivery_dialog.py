"""Native review of retained and replacement goods with synthetic facts."""
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock
import pytest

from PySide6.QtWidgets import QScrollArea

from xw_office.repositories.customer_aftercare import CustomerAftercareItemInput
from xw_office.services.customer_aftercare.invoice_service import InvoiceCreationResult
from xw_office.services.customer_aftercare.wrong_delivery import WrongDeliveryOrigin, WrongDeliveryQuote
from xw_office.services.sevdesk.invoice_client import InvoiceSummary
from xw_office.services.sevdesk.part_client import SevdeskPart
from xw_office.ui.modules.rechnungen.wrong_delivery_dialog import WrongDeliveryDialog


@pytest.mark.parametrize("print_requested", [False, True])
def test_wrong_delivery_review_requires_price_and_agreement(qtbot, print_requested):
    service = Mock()
    origin = WrongDeliveryOrigin(
        shipment=Mock(), summary=InvoiceSummary(id="1", invoiceNumber="RE-123456", order_reference="22058"),
        invoice={"address": "Test GmbH\nRechnungsweg 9\n1010 Wien"},
        replacements=(CustomerAftercareItemInput(
            role="MISSING_TO_SEND", quantity=2, name="Bier-Polka für kleine Besetzung", sku="DEMO-BIER",
        ),),
        address=("Test Kunde", "Lieferweg 3", "4020 Linz"),
        contact_id="22", email="bookkeeping@example.test", discount=Decimal("25"),
        tax_rate=Decimal("10"), net=False,
        parts=(SevdeskPart(id="8", name="BH Polka für kleine Besetzung", sku="DEMO-BH"),),
    )
    service.quote.return_value = WrongDeliveryQuote(
        origin, CustomerAftercareItemInput(
            role="WRONG_DELIVERED", name="BH Polka für kleine Besetzung", quantity=2,
            sku="DEMO-BH", source_unit_price=Decimal("40"),
        ), "1", Decimal("60"),
    )
    service.create.return_value = InvoiceCreationResult("42", "RE-999", False)
    dialog = WrongDeliveryDialog(service, origin)
    qtbot.addWidget(dialog)
    dialog.resize(640, 490)
    dialog.show()
    qtbot.waitExposed(dialog)
    assert not dialog.create_button.isEnabled() and not dialog.email_enabled.isChecked()
    assert not dialog.print_button.isEnabled()
    dialog.article.setCurrentIndex(0)
    dialog.preview.click()
    qtbot.waitUntil(dialog.agreed.isEnabled)
    assert "60,00" in dialog.price.text() and "25 %" in dialog.price.text()
    dialog.agreed.setChecked(True)
    assert dialog.create_button.isEnabled()
    assert dialog.print_button.isEnabled()
    dialog.email_enabled.setChecked(True)
    assert not dialog.create_button.isEnabled()
    dialog.agreed.setChecked(True)
    scroll = dialog.findChild(QScrollArea)
    assert scroll.verticalScrollBar().maximum() > 0
    assert scroll.horizontalScrollBar().maximum() == 0
    scroll.ensureWidgetVisible(dialog.agreed)
    qtbot.wait(100)
    output = Path(".tmp/wrong-delivery-review.png")
    output.parent.mkdir(exist_ok=True)
    assert dialog.grab().save(str(output))
    dialog.quantity.setValue(1)
    assert not dialog.create_button.isEnabled()
    dialog.quantity.setValue(2)
    dialog.preview.click()
    qtbot.waitUntil(dialog.agreed.isEnabled)
    dialog.agreed.setChecked(True)
    button = dialog.print_button if print_requested else dialog.create_button
    button.click()
    qtbot.waitUntil(lambda: dialog.result_invoice is not None)
    assert service.create.call_args.kwargs["email"] == "bookkeeping@example.test"
    service.create.assert_called_once()
    assert dialog.print_requested == print_requested
