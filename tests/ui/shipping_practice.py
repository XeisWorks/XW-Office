"""Interactive acceptance session. Run this file explicitly with pytest."""

from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot

from tests.ui.test_shipping_timeline import partial_delivery_workspace
from xw_office.ui.modules.rechnungen import plc_label_dialog
from xw_office.ui.theme import apply_app_theme


def observe_search(dialog):
    """Capture the evidence actually displayed when the user requests the remainder."""
    observed = []

    def record():
        history = dialog._history
        details = history._details.toPlainText()
        observed.append((
            history._search.text().strip().upper(),
            history._list.count(),
            history._current_entry().package_number if history._current_entry() else None,
            "Post-Annahme: 10.11.2026 09:00 · Wien (CET) · XML" in details,
            "2026-11-10T08:00:00Z" in details and "XML-SHA-256" in details,
        ))

    dialog._rest.pressed.connect(record)
    return observed


def test_shipping_practice(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, qapp: QApplication
) -> None:
    apply_app_theme(qapp, "dark_gold")
    attempts: list[bool] = []

    def record_attempt(*args: object, **kwargs: object) -> None:
        attempts.append(True)

    dialog_type = plc_label_dialog.PlcLabelPrintDialog
    for name in ("_start_send", "_start_archived_reprint", "_print_packing_lists", "_send_to_plc"):
        monkeypatch.setattr(dialog_type, name, record_attempt)
    for name in ("queue_archived_plc_label", "queue_archived_plc_customs", "queue_packing_lists"):
        monkeypatch.setattr(plc_label_dialog, name, record_attempt)

    dialog, repo = partial_delivery_workspace(qtbot, monkeypatch, tmp_path, (1180, 680))
    observed = observe_search(dialog)
    dialog.setWindowTitle("Praxistest · Demo · BK-01")
    dialog.raise_()
    dialog.activateWindow()
    qtbot.waitUntil(lambda: not dialog.isVisible(), timeout=300000)

    assert observed == [("BK-01", 1, 1, True, True)]
    assert not attempts, "Versand- oder Druckaktion ausgelöst"
    assert repo.progress("demo")[0] == {"line-0": 4, "line-1": 2}
    assert len(repo.ledger.jobs(repo.scope("demo"))) == 2
    table = dialog._packing_table
    article = table.item(1, 0)
    remaining = table.item(1, 4)
    assert article and "BK-01" in article.text()
    assert remaining and remaining.text() == "2"
