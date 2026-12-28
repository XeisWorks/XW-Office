from __future__ import annotations

from threading import Event
from types import SimpleNamespace

from PySide6.QtCore import QTimer

from xw_office.services.product_hub.inventory import InventoryV2Service
from xw_office.services.product_hub.inventory_alert_tasks import InventoryAlertTaskService
from xw_office.services.mailing.service import MailDeliveryService
from xw_office.ui.modules.rechnungen.inventory_alerts_dialog import InventoryAlertsDialog


class _AlertsContainer:
    def __init__(self, inventory: object) -> None:
        self.inventory = inventory

    def resolve(self, service_type: object) -> object:
        if service_type is InventoryV2Service:
            return self.inventory
        if service_type is InventoryAlertTaskService:
            return SimpleNamespace()
        if service_type is MailDeliveryService:
            return SimpleNamespace()
        raise KeyError(service_type)


def test_alert_reprint_requires_confirmation_and_only_uses_marked_rows(qtbot, monkeypatch) -> None:
    from PySide6.QtWidgets import QMessageBox
    from xw_office.ui.modules.rechnungen.start_production import Production

    details = [
        SimpleNamespace(
            alert=SimpleNamespace(id=sku), sku=sku, title=sku, on_hand=0, available=0,
            reorder_point=1, reorder_mode="fixed", automatic_reorder_point=0, average_monthly_sales=0,
            three_month_demand=0, forecast_window="", target_stock=4, suggested_order_quantity=4, kind="pod",
        )
        for sku in ("A", "B", "C")
    ]
    container = _AlertsContainer(SimpleNamespace(list_open_alert_details=lambda: details))
    container.config = SimpleNamespace(product_hub=SimpleNamespace(inventory_master_enabled=True))
    calls = []

    def simulate(container, rows, run_id):
        calls.append([row.sku for row in rows])
        return Production(printed={"A": 4, "C": 4})

    monkeypatch.setattr("xw_office.ui.modules.rechnungen.inventory_alerts_dialog.replenish_alerts", simulate)
    monkeypatch.setattr(QMessageBox, "information", lambda *args: None)
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.No)
    dialog = InventoryAlertsDialog(container)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog._worker is None)
    dialog._list.item(2).setSelected(True)
    dialog._reprint.click()
    assert not calls
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    dialog._reprint.click()
    qtbot.waitUntil(lambda: dialog._worker is None and bool(calls))
    assert calls == [["A", "C"]]


def test_inventory_alert_load_and_save_leave_event_loop_responsive(qtbot) -> None:
    load_started = Event()
    save_started = Event()
    release = Event()
    saved: list[dict[str, object]] = []
    load_calls = 0
    detail = SimpleNamespace(
        alert=SimpleNamespace(id="alert-1", variant_id="variant-1"),
        sku="XW-TEST",
        title="Test",
        location_code="MAIN",
        on_hand=2,
        reorder_point=4,
        automatic_reorder_point=5,
        reorder_mode="fixed",
        average_monthly_sales=1.0,
        three_month_demand=3,
        forecast_window="90d",
    )

    class Inventory:
        def list_open_alert_details(self):
            nonlocal load_calls
            load_calls += 1
            load_started.set()
            release.wait(2)
            return [detail]

        def update_thresholds(self, **kwargs):
            save_started.set()
            release.wait(2)
            saved.append(kwargs)
            detail.reorder_point = kwargs["reorder_point"]

    dialog = InventoryAlertsDialog(_AlertsContainer(Inventory()))  # type: ignore[arg-type]
    qtbot.addWidget(dialog)
    dialog.show()
    heartbeats: list[bool] = []
    QTimer.singleShot(20, lambda: heartbeats.append(True))
    qtbot.waitUntil(load_started.is_set, timeout=1000)
    qtbot.waitUntil(lambda: bool(heartbeats), timeout=1000)
    assert dialog._list.isEnabled() is False  # noqa: SLF001

    release.set()
    qtbot.waitUntil(lambda: dialog._worker is None, timeout=1000)  # noqa: SLF001
    dialog._threshold.setValue(7)  # noqa: SLF001
    release.clear()
    dialog._save_threshold()  # noqa: SLF001
    qtbot.waitUntil(save_started.is_set, timeout=1000)
    dialog.accept()
    dialog.reject()
    dialog.close()
    assert dialog.isVisible()
    assert saved == []
    release.set()
    qtbot.waitUntil(lambda: dialog._worker is None, timeout=1000)  # noqa: SLF001
    assert saved == [
        {
            "variant_id": "variant-1",
            "location_code": "MAIN",
            "reorder_point": 7,
            "reorder_mode": "fixed",
        }
    ]
    qtbot.waitUntil(lambda: load_calls == 2, timeout=1000)
    qtbot.waitUntil(lambda: dialog._worker is None, timeout=1000)  # noqa: SLF001
    assert dialog._threshold.value() == 7  # noqa: SLF001
    dialog.accept()
    assert not dialog.isVisible()


def test_inventory_service_resolution_does_not_block_dialog_creation(qtbot) -> None:
    resolve_started = Event()
    release = Event()

    class SlowContainer(_AlertsContainer):
        def resolve(self, service_type: object) -> object:
            if service_type is InventoryV2Service:
                resolve_started.set()
                release.wait(2)
                return self.inventory
            return super().resolve(service_type)

    class Inventory:
        def list_open_alert_details(self):
            return []

    dialog = InventoryAlertsDialog(SlowContainer(Inventory()))  # type: ignore[arg-type]
    qtbot.addWidget(dialog)
    heartbeats: list[bool] = []
    QTimer.singleShot(20, lambda: heartbeats.append(True))
    qtbot.waitUntil(resolve_started.is_set, timeout=1000)
    qtbot.waitUntil(lambda: bool(heartbeats), timeout=1000)
    assert dialog._list.isEnabled() is False  # noqa: SLF001
    release.set()
    qtbot.waitUntil(lambda: dialog._worker is None, timeout=1000)  # noqa: SLF001
    assert dialog._list.count() == 0  # noqa: SLF001


def test_threshold_change_notifies_parent_immediately(qtbot) -> None:
    detail = SimpleNamespace(
        alert=SimpleNamespace(id="alert-2", variant_id="variant-2"),
        sku="XW-TEST-2", title="Test 2", location_code="MAIN", on_hand=1,
        reorder_point=3, automatic_reorder_point=4, reorder_mode="fixed",
        average_monthly_sales=1.0, three_month_demand=3, forecast_window="90d",
    )
    changed: list[bool] = []

    class Inventory:
        def list_open_alert_details(self):
            return [detail]

        def update_thresholds(self, **kwargs):
            detail.reorder_point = kwargs["reorder_point"]

    dialog = InventoryAlertsDialog(_AlertsContainer(Inventory()))  # type: ignore[arg-type]
    qtbot.addWidget(dialog)
    dialog.alerts_changed.connect(lambda: changed.append(True))
    qtbot.waitUntil(lambda: dialog._worker is None, timeout=1000)  # noqa: SLF001
    dialog._threshold.setValue(5)  # noqa: SLF001
    dialog._save_threshold()  # noqa: SLF001
    qtbot.waitUntil(lambda: bool(changed), timeout=1000)
    assert changed == [True]
