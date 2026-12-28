"""Standalone entry point: no Office main window, sync or external write services."""
from __future__ import annotations

import logging
import hashlib
import os
import sys
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QStandardPaths
from PySide6.QtWidgets import QApplication

from xw_office.app import _handle_exception, _retain_main_window
from xw_office.core.app_paths import ensure_app_user_model_id
from xw_office.core.config import load_config
from xw_office.core.container import Container
from xw_office.core.database import create_session_factory
from xw_office.core.logging_setup import install_qt_message_handler, setup_logging
from xw_office.print_center.official import OfficialCatalogue
from xw_office.print_center.cache import CatalogueCache
from xw_office.print_center.central_settings import PrintCenterSettingsRepository
from xw_office.print_center.icons import printer_icon
from xw_office.print_center.repository import OwnArticleRepository
from xw_office.print_center.remote_agent import start_configured_agent
from xw_office.print_center.service import PrintCenterService
from xw_office.print_center.production import PrintCenterProduction
from xw_office.print_center.window import PrintCenterWindow
from xw_office.services.printing.print_queue import PrintQueueService
from xw_office.repositories.settings_kv import SettingKvRepository
from xw_office.services.inventory.service import InventoryService
from xw_office.services.product_hub.inventory import LegacyInventoryShadowBridge
from xw_office.ui.theme import apply_app_theme

logger = logging.getLogger(__name__)


def create_print_center_application() -> QApplication:
    ensure_app_user_model_id("at.xeisworks.printcenter")
    setup_logging()
    install_qt_message_handler()
    config = load_config()
    app = QApplication(sys.argv)
    app.setApplicationName("XeisWorks Druckcenter")
    app.setApplicationDisplayName("XeisWorks Druckcenter")
    app.setWindowIcon(printer_icon())
    apply_app_theme(app, config.app.theme)
    sys.excepthook = _handle_exception
    database_url = os.getenv("XW_PRINT_CENTER_DATABASE_URL", "").strip()
    if database_url:
        config = replace(config, database_url=database_url)
    sessions = create_session_factory(config)
    master = config.product_hub.inventory_master_enabled
    database_identity = hashlib.sha256(
        (database_url or config.database_url or "").encode()
    ).hexdigest()[:24]
    cache_path = Path(QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.CacheLocation
    )) / f"official-{database_identity}.json"
    container = Container(config)
    container.register(
        OfficialCatalogue,
        lambda _: OfficialCatalogue(
            sessions, prefer_hub=config.product_hub.catalog_read_enabled,
            include_unreleased=True,
            cache=CatalogueCache(cache_path),
        ),
    )
    container.register(OwnArticleRepository, lambda _: OwnArticleRepository(sessions))
    container.register(SettingKvRepository, lambda _: PrintCenterSettingsRepository(sessions))
    container.register(PrintQueueService, lambda _: PrintQueueService())
    container.register(
        InventoryService,
        lambda c: InventoryService(
            config, c.resolve(SettingKvRepository), c.resolve(PrintQueueService),
            master_store=LegacyInventoryShadowBridge(sessions) if master else None,
            master_enabled=master,
        ),
    )
    container.register(
        PrintCenterService,
        lambda c: PrintCenterService(
            c.resolve(OfficialCatalogue), c.resolve(OwnArticleRepository),
            lambda: load_config().printing, c.resolve(PrintQueueService),
            c.resolve(InventoryService),
            production=PrintCenterProduction(
                config, sessions, SettingKvRepository(sessions), c.resolve(InventoryService),
            ) if master and not database_url else None,
        ),
    )
    service = container.resolve(PrintCenterService)
    window = PrintCenterWindow(service)
    journal = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)) / "copilot-print-receipts"
    agent_stop = start_configured_agent(service, journal)
    if agent_stop is not None:
        app.aboutToQuit.connect(agent_stop.set)
    window.setWindowIcon(printer_icon())
    _retain_main_window(app, window)
    window.show()
    logger.info("Standalone print center started; Office synchronization is not initialized.")
    return app


def main() -> None:
    app = create_print_center_application()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
