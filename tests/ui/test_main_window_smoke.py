"""Smoke-test: MainWindow can be constructed (pytest-qt)."""
from __future__ import annotations

from threading import Event

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QLabel, QWidget

from xw_office.bootstrap import register_default_services
from xw_office.core.config import AppConfig
from xw_office.core.container import Container
from xw_office.core.signals import AppSignals
from xw_office.core.types import ModuleKey
from xw_office.core.worker import BackgroundWorker
from xw_office.ui.home_view import DASHBOARD_CARDS
from xw_office.ui.main_window import MainWindow
from xw_office.ui.sidebar import SIDEBAR_ENTRIES


@pytest.fixture
def window(qtbot, monkeypatch):
    monkeypatch.setattr(MainWindow, "_start_startup_preload", lambda _self: None)
    monkeypatch.setattr(MainWindow, "_refresh_printer_status_async", lambda _self: None)
    cfg = AppConfig()
    container = Container(cfg)
    container.register(AppSignals, lambda _: AppSignals())
    register_default_services(container)
    window = MainWindow(container)
    qtbot.addWidget(window)
    yield window
    window.close()
    qtbot.waitUntil(lambda: window._shutdown_finished, timeout=2000)  # noqa: SLF001


def test_main_window_opens(window: MainWindow) -> None:
    window.show()
    assert "XeisWorks" in window.windowTitle() or "Office" in window.windowTitle()

    window._page_factories[ModuleKey.RECHNUNGEN.value] = QWidget  # noqa: SLF001
    window._navigate_to(ModuleKey.RECHNUNGEN.value)  # noqa: SLF001
    assert window.page(ModuleKey.RECHNUNGEN) is None
    label = window._stack.currentWidget().findChild(QLabel)  # noqa: SLF001
    assert label is not None
    assert "wird geladen" in label.text()


def test_travel_costs_is_not_offered_in_navigation(window: MainWindow) -> None:
    assert all(entry.key is not ModuleKey.TRAVEL_COSTS for entry in SIDEBAR_ENTRIES)
    assert all(card["key"] is not ModuleKey.TRAVEL_COSTS for card in DASHBOARD_CARDS)
    assert ModuleKey.TRAVEL_COSTS.value not in window._page_factories  # noqa: SLF001


@pytest.mark.qt_application_exit
def test_close_shows_shutdown_status_and_exits_after_workers_stop(window: MainWindow, qapp) -> None:
    started = Event()
    release = Event()

    def job() -> None:
        started.set()
        release.wait(2)

    worker = BackgroundWorker(job)
    window._startup_preload_worker = worker  # noqa: SLF001
    worker.start()
    assert started.wait(1)

    window.show()
    assert window._printer_status_timer.isActive()  # noqa: SLF001
    window.close()

    assert window.isVisible()
    status = window.findChild(QLabel, "shutdownStatus")
    assert status is not None and status.isVisible()
    assert "Office wird beendet" in status.text()
    assert not window._sidebar.isEnabled()
    window._navigate_to(ModuleKey.RECHNUNGEN.value)
    assert window._stack.currentWidget() is status
    assert not window._printer_status_timer.isActive()  # noqa: SLF001
    assert worker.cancelled
    assert not window._shutdown_finished  # noqa: SLF001

    QTimer.singleShot(100, release.set)
    watchdog = QTimer()
    watchdog.setSingleShot(True)
    watchdog.timeout.connect(lambda: qapp.exit(42))
    watchdog.start(2000)
    try:
        assert qapp.exec() == 0
    finally:
        release.set()
        watchdog.stop()
    assert window._shutdown_finished  # noqa: SLF001
    assert not worker.isRunning()
    assert not window.isVisible()

@pytest.mark.qt_application_exit
def test_shutdown_forces_event_loop_exit_after_all_workers_stop(window: MainWindow, qapp) -> None:
    """A vetoed Quit event must not leave an invisible process behind."""
    from PySide6.QtCore import QEvent, QObject

    class QuitVeto(QObject):
        def eventFilter(self, watched, event):
            if event.type() == QEvent.Type.Quit:
                return True
            return super().eventFilter(watched, event)

    veto = QuitVeto()
    qapp.installEventFilter(veto)
    started = Event()
    release = Event()
    worker = BackgroundWorker(lambda: (started.set(), release.wait(2)))
    worker.start()
    assert started.wait(1)
    window.show()
    watchdog = QTimer()
    watchdog.setSingleShot(True)
    watchdog.timeout.connect(lambda: qapp.exit(42))
    QTimer.singleShot(0, window.close)
    QTimer.singleShot(100, release.set)
    watchdog.start(2000)
    try:
        assert qapp.exec() == 0
    finally:
        release.set()
        watchdog.stop()
        qapp.removeEventFilter(veto)
    assert worker.cancelled
    assert not worker.isRunning()
    assert window._shutdown_finished


def test_shutdown_does_not_materialize_queued_page_and_renders_status(window, qtbot, qapp) -> None:
    from pathlib import Path
    from xw_office.ui.theme import apply_app_theme

    previous = qapp.styleSheet(), qapp.palette(), qapp.property("xwDesktopTheme")
    started, release = Event(), Event()
    worker = BackgroundWorker(lambda: (started.set(), release.wait(5)))
    worker.start()
    try:
        assert started.wait(1)
        apply_app_theme(qapp, "dark_gold")
        window.resize(1024, 700)
        window.show()
        calls = []
        window._page_factories[ModuleKey.RECHNUNGEN.value] = lambda: (calls.append(True), QWidget())[1]
        window._navigate_to(ModuleKey.RECHNUNGEN.value)
        window.close()
        qtbot.wait(100)
        assert calls == []
        label = window.findChild(QLabel, "shutdownStatus")
        assert label.isVisible() and label.height() >= label.heightForWidth(label.width())
        output = Path(".tmp/shutdown")
        output.mkdir(parents=True, exist_ok=True)
        assert window.grab().save(str(output / "shutdown-status.png"))
    finally:
        release.set()
        qtbot.waitUntil(lambda: window._shutdown_finished, timeout=3000)
        qapp.setStyleSheet(previous[0])
        qapp.setPalette(previous[1])
        qapp.setProperty("xwDesktopTheme", previous[2])


def test_all_navigation_routes_and_module_load_retry(window: MainWindow, qtbot, qapp) -> None:
    """Exercise real navigation, lazy loading and recovery without live services."""
    from pathlib import Path
    import os

    from xw_office.ui.theme import apply_app_theme
    from xw_office.ui.widgets.actions import ActionButton

    previous = qapp.styleSheet(), qapp.palette(), qapp.property("xwDesktopTheme")
    output = Path(".tmp/phase5")
    output.mkdir(parents=True, exist_ok=True)
    suffix = os.environ.get("XW_INVOICE_SCREENSHOT_SUFFIX", "")
    try:
        apply_app_theme(qapp, "dark_gold")
        # Retain all real factory registrations, but no external service startup.
        keys = set(window._page_factories)
        assert keys == ({entry.key.value for entry in SIDEBAR_ENTRIES} - {ModuleKey.HOME.value}) | {
            ModuleKey.SETTINGS.value, ModuleKey.MOLLIE.value,
        }
        for key in keys:
            window._page_factories[key] = lambda key=key: QLabel(f"Synthetisches Modul: {key}")
        calls = []

        def flaky_factory():
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("synthetischer Ladefehler")
            return QLabel("Synthetischer Wiederholungsversuch")

        key = ModuleKey.PRODUCTS.value
        window._page_factories[key] = flaky_factory
        window.resize(1280, 720)
        window.show()
        window._sidebar._buttons[key].click()
        placeholder = window._stack.currentWidget()
        assert "wird geladen" in placeholder.findChild(QLabel, "moduleLoadStatus").text()
        assert window.grab().save(str(output / f"module-loading{suffix}.png"))
        qtbot.waitUntil(lambda: key in window._failed_pages)
        retry = placeholder.findChild(ActionButton, "moduleLoadRetry")
        assert retry.isVisible() and window.page(key) is None
        assert window.grab().save(str(output / f"module-error{suffix}.png"))
        retry.click()
        qtbot.waitUntil(lambda: isinstance(window.page(key), QLabel))
        assert calls == [1, 1]
        for entry in SIDEBAR_ENTRIES:
            key = entry.key.value
            window._sidebar._buttons[key].click()
            qtbot.waitUntil(lambda: window.page(key) is not None)
            assert window._stack.currentWidget() is window.page(key)
            assert window._sidebar._buttons[key].isChecked()
        window._sidebar._settings_btn.click()
        qtbot.waitUntil(lambda: window.page(ModuleKey.SETTINGS) is not None)
        assert window._stack.currentWidget() is window.page(ModuleKey.SETTINGS)
        window._navigate_to(ModuleKey.MOLLIE.value)
        qtbot.waitUntil(lambda: window.page(ModuleKey.MOLLIE) is not None)
        assert window._stack.currentWidget() is window.page(ModuleKey.MOLLIE)
    finally:
        qapp.setStyleSheet(previous[0])
        qapp.setPalette(previous[1])
        qapp.setProperty("xwDesktopTheme", previous[2])
