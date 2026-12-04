from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

from xw_office.ui.modules.rechnungen.prepayment_action_dialog import PrepaymentActionDialog
from xw_office.ui.theme import apply_app_theme


def test_prepayment_dialog_buttons_fit_dark_theme_at_compact_width(qtbot, qapp):
    old_style = qapp.styleSheet()
    try:
        apply_app_theme(qapp, "dark_gold")
        parent = QWidget()
        qtbot.addWidget(parent)
        dialog = PrepaymentActionDialog(parent, "B2B-Zahlungsregeln", "\n".join(f"Kunde {n}: Vorkasse" for n in range(100)))
        qtbot.addWidget(dialog)
        labels = ["Kundenregel bearbeiten", "Unklaren Versand abgleichen", "Vorkasse konfigurieren", "Bank in sevdesk öffnen", "Zahlungen erneut prüfen (START)", "Schließen"]
        for index, label in enumerate(labels):
            dialog.add_action(str(index), label, enabled=index != 1)
        dialog.resize(480, 540)
        dialog.show()
        qtbot.waitUntil(lambda: dialog.isVisible())
        buttons = list(dialog.buttons.values())
        for button in buttons:
            assert button.width() >= button.fontMetrics().horizontalAdvance(button.text().upper()) + 32
            assert dialog.rect().contains(button.geometry())
        assert all(a.geometry().bottom() < b.geometry().top() for a, b in zip(buttons, buttons[1:]))
        assert dialog.details.verticalScrollBar().maximum() > 0
        qtbot.mouseClick(buttons[2], Qt.MouseButton.LeftButton)
        assert dialog.selected_action == "2"
    finally:
        qapp.setStyleSheet(old_style)
