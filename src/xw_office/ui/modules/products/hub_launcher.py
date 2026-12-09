"""Native read-only Product Hub entry; all editing uses the shared WebUI."""
from __future__ import annotations

import uuid
from urllib.parse import urlencode

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFrame, QGridLayout, QLabel, QLineEdit, QScrollArea, QVBoxLayout, QWidget

from xw_office.core.worker import BackgroundWorker
from xw_office.services.product_hub.desktop_client import DesktopHubSnapshot, ProductHubDesktopClient, safe_hub_origin
from xw_office.ui.widgets.actions import ActionButton
from xw_office.ui.widgets.semantic_text import set_text_role


class ProductHubLauncherView(QWidget):
    """Find by SKU/alias asynchronously and navigate by verified internal ID.

    No browser token handoff, local write path, or fallback to an unverified
    local SKU record. Native printing and inventory consumers stay independent.
    """

    def __init__(self, *, hub_base_url: str, hub_client: ProductHubDesktopClient | None = None,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._origin = safe_hub_origin(hub_base_url)
        self._url = self._origin + "/app/" if self._origin else ""
        self._client = hub_client
        self._worker: BackgroundWorker | None = None
        self._product_id: str | None = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setObjectName("productHubScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(scroll)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        scroll.setWidget(content)

        intro, intro_layout = self._card(layout)
        title = QLabel("Product Hub", intro)
        title.setObjectName("desktopPageTitle")
        intro_layout.addWidget(title)
        description = self._label("Zentrale Produktverwaltung. Bearbeitung im Standardbrowser ohne Zugangsdaten in der URL.", intro)
        set_text_role(description, "muted")
        intro_layout.addWidget(description)
        shortcuts = QGridLayout()
        shortcuts.setHorizontalSpacing(8)
        shortcuts.setVerticalSpacing(8)
        self._general_buttons: list[ActionButton] = []
        for index, (label, icon, route) in enumerate((
            ("Product Hub", "external", ""), ("Neues Produkt", "plus", "products/wizard"),
            ("Konflikte", "alert", "conflicts"), ("Katalog exportieren", "file", "products/export"),
        )):
            button = ActionButton(label, icon, role="primary" if index == 0 else "secondary")
            button.setObjectName(f"hubShortcut{index}")
            button.clicked.connect(lambda _checked=False, path=route: self._open_route(path))
            shortcuts.addWidget(button, index // 2, index % 2)
            self._general_buttons.append(button)
            button.setEnabled(bool(self._origin))
        intro_layout.addLayout(shortcuts)
        native_note = self._label("Lokale Druck- und Lagerarbeit bleibt in den vorhandenen XW-Office-Modulen.", intro)
        set_text_role(native_note, "muted")
        intro_layout.addWidget(native_note)

        search_card, search_layout = self._card(layout)
        heading = self._label("Produkt direkt öffnen", search_card)
        heading.setObjectName("desktopCardTitle")
        search_layout.addWidget(heading)
        hint = self._label("SKU oder vorhandenen Alias über die gemeinsame Leseschnittstelle suchen.", search_card)
        set_text_role(hint, "muted")
        search_layout.addWidget(hint)
        self._sku = QLineEdit()
        self._sku.setObjectName("productHubSku")
        self._sku.setAccessibleName("SKU oder Alias")
        self._sku.setPlaceholderText("z. B. XW-1234")
        self._sku.setMaxLength(80)
        self._sku.textChanged.connect(self._reset_result)
        self._sku.returnPressed.connect(self.search)
        search_layout.addWidget(self._sku)
        self._search = ActionButton("Produkt suchen", "search", role="primary")
        self._search.setObjectName("productHubSearch")
        self._search.clicked.connect(self.search)
        search_layout.addWidget(self._search, alignment=Qt.AlignmentFlag.AlignLeft)
        self._status = self._label("", search_card)
        self._status.setObjectName("productHubLookupStatus")
        search_layout.addWidget(self._status)

        result, result_layout = self._card(search_layout)
        result.setProperty("productHubResult", True)
        self._result_title = self._label("Noch kein Produkt ausgewählt", result)
        self._result_title.setObjectName("desktopCardTitle")
        result_layout.addWidget(self._result_title)
        self._result_detail = self._label("", result)
        result_layout.addWidget(self._result_detail)
        self._product_buttons: list[ActionButton] = []
        for name, icon, action in (("Produkt bearbeiten", "external", "product"),
                                   ("LAYOUT öffnen", "draft", "layout"),
                                   ("Dieses Produkt exportieren", "file", "export")):
            button = ActionButton(name, icon, role="primary" if action == "product" else "secondary")
            button.setObjectName(f"hubProduct{action.title()}")
            button.clicked.connect(lambda _checked=False, target=action: self._open_product(target))
            result_layout.addWidget(button, alignment=Qt.AlignmentFlag.AlignLeft)
            self._product_buttons.append(button)
        result_layout.addStretch()
        layout.addStretch()
        self._reset_result()
        if not self._origin:
            self._status.setText("Product-Hub-Adresse ist nicht gültig konfiguriert.")
            set_text_role(self._status, "danger")
        elif self._client is None:
            self._status.setText("Desktop-Lesezugriff nicht eingerichtet. Die Browser-Verknüpfungen bleiben verfügbar.")
            set_text_role(self._status, "warning")
        self._sku.setEnabled(bool(self._origin and self._client))

    @staticmethod
    def _label(text: str, parent: QWidget) -> QLabel:
        label = QLabel(text, parent)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        return label

    @staticmethod
    def _card(parent_layout: QVBoxLayout) -> tuple[QWidget, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("desktopCard")
        panel = QVBoxLayout(card)
        panel.setContentsMargins(16, 14, 16, 14)
        panel.setSpacing(10)
        parent_layout.addWidget(card)
        return card, panel

    def _open_route(self, route: str, query: dict[str, str] | None = None) -> None:
        if not self._url:
            return
        url = self._url + route
        if query:
            url += "?" + urlencode(query)
        if QDesktopServices.openUrl(QUrl(url)) is False:
            self._status.setText("Standardbrowser konnte nicht geöffnet werden.")
            set_text_role(self._status, "danger")

    def open_hub(self) -> None:
        self._open_route("")

    def _open_product(self, target: str) -> None:
        if not self._product_id:
            return
        if target == "export":
            self._open_route("products/export", {"product_id": self._product_id})
        else:
            self._open_route(f"products/{self._product_id}", {"tab": "layout"} if target == "layout" else None)

    def _reset_result(self, *_args: object) -> None:
        self._product_id = None
        self._result_title.setText("Noch kein Produkt ausgewählt")
        self._result_detail.clear()
        for button in self._product_buttons:
            button.setEnabled(False)
        self._search.setEnabled(bool(self._origin and self._client and self._sku.text().strip() and self._worker is None))
        if self._client and self._origin:
            self._status.setText("Bereit für die SKU-Suche.")
            set_text_role(self._status, "muted")

    def search(self) -> None:
        if self._client is None or not self._origin or self._worker is not None:
            return
        sku = self._sku.text().strip()
        if not sku:
            return
        self._reset_result()
        self._search.setEnabled(False)
        self._sku.setEnabled(False)
        self._status.setText("Hub-Lesestand wird geladen …")
        set_text_role(self._status, "muted")
        worker = BackgroundWorker(self._client.get_product_snapshot_by_sku, sku)
        self._worker = worker
        worker.signals.result.connect(self._show_snapshot)
        worker.signals.error.connect(self._search_failed)
        worker.signals.finished.connect(self._search_finished)
        worker.start()

    def _show_snapshot(self, value: object) -> None:
        if not isinstance(value, DesktopHubSnapshot):
            self._search_failed(ValueError("Invalid snapshot"))
            return
        try:
            identity = str(uuid.UUID(str(value.product.get("id"))))
        except (ValueError, TypeError, AttributeError):
            self._search_failed(ValueError("Invalid product identity"))
            return
        self._product_id = identity
        self._result_title.setText(str(value.product.get("name") or "Ohne Titel"))
        self._result_detail.setText(f"{value.product.get('sku') or 'Ohne SKU'} · {len(value.variants)} Varianten · {len(value.assets)} Dateien")
        self._status.setText("Aktueller Hub-Lesestand. Änderungen erfolgen im Browser.")
        set_text_role(self._status, "success")
        for button in self._product_buttons:
            button.setEnabled(True)

    def _search_failed(self, _error: Exception) -> None:
        self._reset_result()
        self._status.setText("Produkt nicht gefunden oder Hub nicht erreichbar. Bitte SKU und Verbindung prüfen.")
        set_text_role(self._status, "warning")

    def _search_finished(self) -> None:
        self._worker = None
        self._sku.setEnabled(bool(self._origin and self._client))
        self._search.setEnabled(bool(self._origin and self._client and self._sku.text().strip()))

    def closeEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        if self._worker is not None:
            self._worker.cancel()
        super().closeEvent(event)
