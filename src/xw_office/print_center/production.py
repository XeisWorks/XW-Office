"""Use the Office print claim and recovery journal for standalone production."""
from __future__ import annotations

from collections.abc import Callable

from sqlalchemy.orm import Session, sessionmaker

from xw_office.core.config import AppConfig
from xw_office.print_center.models import PrintArticle, PrintReceipt
from xw_office.repositories.settings_kv import SettingKvRepository
from xw_office.services.http_client import build_sevdesk_connection
from xw_office.services.inventory.service import InventoryService
from xw_office.services.product_hub.inventory import InventoryV2Service
from xw_office.services.product_hub.inventory_policy import local_print_tracking
from xw_office.services.products.catalog import Product, ProductCatalogService
from xw_office.services.products.print_decision import PieceBlock, PrintDecisionEngine
from xw_office.services.sevdesk.part_client import PartClient
from xw_office.ui.modules.rechnungen.product_print_controller import InvoiceProductPrintController


class PrintCenterProduction:
    def __init__(
        self, config: AppConfig, sessions: sessionmaker[Session],
        settings: SettingKvRepository, inventory: InventoryService,
    ) -> None:
        if not inventory.master_enabled:
            raise ValueError("Interner Bestand fehlt")
        self._hub = InventoryV2Service(sessions, master_enabled=True)
        # The shared engine requires a PartClient for legacy mode. Never supply credentials here.
        part = PartClient(build_sevdesk_connection(config, api_token=""))
        engine = PrintDecisionEngine(ProductCatalogService(settings), part, settings, hub=self._hub)
        self._controller = InvoiceProductPrintController(engine, inventory)

    def execute(
        self, article: PrintArticle, copies: int, dispatch: Callable[[], PrintReceipt],
    ) -> PrintReceipt:
        resolved = self._hub.resolve_variant_by_sku(article.sku)
        if not local_print_tracking(article.sku, resolved):
            raise ValueError("Bestandsführung deaktiviert. Für Probedrucke Druck wählen.")
        product = Product(id=article.id, sku=article.sku, name=article.name, article_kind="pod")
        piece = PieceBlock(article.sku, article.name, copies, product=product)
        jobs: list[str] = []

        def print_job() -> None:
            jobs.extend(dispatch().job_ids)

        result = self._controller.execute(piece, copies, invoice_ref="", print_job=print_job)
        self._require_full_booking(result, copies)
        if result.get("print_warning"):
            raise RuntimeError(f"Bestand gebucht. Druck prüfen. {result['print_warning']}")
        return PrintReceipt(name=article.name, copies=copies, job_ids=tuple(jobs))

    @staticmethod
    def _require_full_booking(result: dict[str, object], copies: int) -> None:
        if result.get("claim_warning"):
            raise RuntimeError(str(result["claim_warning"]))
        if result.get("stock_warning") or result.get("stock_disabled"):
            raise RuntimeError("Druck bestätigt. Bestand prüfen und Druck vorerst nicht wiederholen.")
        if result.get("quantity") != copies:
            raise RuntimeError(f"Teildruck. {result['quantity']} Exemplare gebucht. Rest prüfen.")
