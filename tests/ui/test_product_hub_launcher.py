"""Native Product Hub launcher: real Qt geometry and token-free deep links."""
from __future__ import annotations

import os
import uuid
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QLineEdit, QScrollArea

from xw_office.services.product_hub.desktop_client import DesktopHubSnapshot
from xw_office.ui.modules.products.hub_launcher import ProductHubLauncherView
from xw_office.ui.widgets.actions import ActionButton
from xw_office.ui.theme import apply_app_theme


def test_desktop_lookup_opens_verified_product_and_layout_export(qtbot, qapp, monkeypatch):
    identity=str(uuid.uuid4())
    lookups=[]
    urls=[]
    title="Cabernet – ausführliche Ausgabe für großes Blechbläserensemble mit zusätzlichen Stimmen und langen Werkangaben"
    class Client:
        def get_product_snapshot_by_sku(self, sku):
            lookups.append(sku)
            return DesktopHubSnapshot("v1", {"id": identity, "sku":"XW-TEST", "name":title}, [{},{}], [{},{},{}])
    monkeypatch.setattr("xw_office.ui.modules.products.hub_launcher.QDesktopServices", SimpleNamespace(openUrl=lambda url: urls.append(url.toString())))
    apply_app_theme(qapp,"dark_gold")
    view=ProductHubLauncherView(hub_base_url="https://hub.example",hub_client=Client())
    qtbot.addWidget(view);view.resize(650,430);view.show()
    entry=view.findChild(QLineEdit,"productHubSku")
    entry.setText("XW-ALIAS")
    qtbot.keyClick(entry,Qt.Key.Key_Return)
    qtbot.waitUntil(lambda:view.findChild(ActionButton,"hubProductProduct").isEnabled())
    qtbot.waitUntil(lambda:view._worker is None)
    assert lookups==["XW-ALIAS"]
    result=next(label for label in view.findChildren(QLabel) if label.text()==title)
    assert result.wordWrap() and result.textFormat()==Qt.TextFormat.PlainText
    scroll=view.findChild(QScrollArea,"productHubScroll")
    assert scroll.widget().minimumSizeHint().width()<=scroll.viewport().width()
    assert scroll.verticalScrollBar().maximum()>0
    for name in ("hubProductProduct","hubProductLayout","hubProductExport"):
        button=view.findChild(ActionButton,name)
        scroll.ensureWidgetVisible(button)
        qtbot.mouseClick(button,Qt.MouseButton.LeftButton)
    assert urls==[f"https://hub.example/app/products/{identity}",f"https://hub.example/app/products/{identity}?tab=layout",f"https://hub.example/app/products/export?product_id={identity}"]
    output=Path(".tmp/product-hub-native");output.mkdir(parents=True,exist_ok=True)
    suffix=os.getenv("QT_SCALE_FACTOR","1").replace(".","-")
    scroll.verticalScrollBar().setValue(0)
    assert view.grab().save(str(output/f"compact-{suffix}.png"))
    view.resize(1060,680)
    qtbot.wait(50)
    assert view.grab().save(str(output/f"desktop-{suffix}.png"))
    entry.setText("OTHER")
    assert not view.findChild(ActionButton,"hubProductProduct").isEnabled()


def test_invalid_hub_origin_disables_navigation(qtbot):
    view=ProductHubLauncherView(hub_base_url="https://user:secret@hub.example/?token=secret")
    qtbot.addWidget(view)
    assert not view.findChild(ActionButton,"hubShortcut0").isEnabled()
    assert "secret" not in view.findChild(QLabel,"productHubLookupStatus").text()
