"""Order-independent printing with immutable official catalogue data."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import fitz  # type: ignore[import-untyped]

from xw_office.core.config import PrintingSection
from xw_office.core.shared_paths import resolve_shared_path
from xw_office.print_center.models import ArticleInput, PrintArticle, PrintReceipt, article_version
from xw_office.core.printer_detect import printer_is_ready
from xw_office.print_center.official import OfficialCatalogue
from xw_office.print_center.production import PrintCenterProduction
from xw_office.print_center.repository import OwnArticleRepository
from xw_office.services.printing.planned_pdf_printer import (
    PlanTarget,
    page_indices_from_range_text,
    print_pdf_by_plan,
    resolve_plan_targets,
)
from xw_office.services.printing.print_queue import PrintQueueService
from xw_office.services.inventory.service import InventoryService


class PrintCenterService:
    def __init__(
        self, official: OfficialCatalogue, own: OwnArticleRepository,
        printing: Callable[[], PrintingSection], queue: PrintQueueService,
        inventory: InventoryService | None = None,
        production: PrintCenterProduction | None = None,
    ) -> None:
        self._official = official
        self._own = own
        self._printing = printing
        self._queue = queue
        self._inventory = inventory
        self.production_enabled = production is not None
        self._production = production

    def cached_articles(self) -> list[PrintArticle]:
        return self._official.cached_articles()

    def list_articles(self, *, force_refresh: bool = False) -> list[PrintArticle]:
        return self._official.list_articles(force_refresh=force_refresh) + self._own.list_articles()

    def printing_settings(self) -> PrintingSection:
        return self._printing()

    def shutdown(self) -> bool:
        return self._queue.shutdown(wait_ms=100)

    def save_own(
        self, data: ArticleInput, *, article_id: str | None = None, version: int = 1
    ) -> PrintArticle:
        # Validate profiles/ranges before storing, but allow temporarily unavailable
        # shared PDFs so an article can be maintained from a non-print workstation.
        self._validate_input(data)
        return self._own.save(data, article_id=article_id, version=version)

    def save_product_print_config(
        self, article: PrintArticle, data: ArticleInput,
    ) -> PrintArticle:
        """Persist through the exact central pipeline used by XW-Office."""
        if article.source not in {"official", "unreleased"}:
            raise ValueError("Nur zentrale Produkte koennen hier gespeichert werden.")
        if self._inventory is None:
            raise RuntimeError(
                "Das Druckcenter hat keine Schreibverbindung zur zentralen Produktkonfiguration."
            )
        self._validate_input(data)
        plan = [step.model_dump() for step in data.print_plan]
        self._inventory.save_product_print_config(
            sku=article.sku,
            name=article.name,
            print_file_path=data.pdf_path,
            print_profile_id=plan[0]["profile_id"] if plan else "",
            print_plan=plan,
            title_specific_only=article.source == "unreleased",
        )
        refreshed = self._official.list_articles(force_refresh=True)
        return next((item for item in refreshed if item.id == article.id), article.model_copy(
            update={"pdf_path": data.pdf_path, "print_plan": data.print_plan,
                    "profile_id": plan[0]["profile_id"] if plan else ""}
        ))

    def _validate_input(self, data: ArticleInput) -> None:
        targets = resolve_plan_targets(
            self._printing(), print_plan=[step.model_dump() for step in data.print_plan]
        )
        self._require_native(targets)
        path = resolve_shared_path(data.pdf_path)
        if Path(path).is_file():
            with fitz.open(path) as document:
                for target in targets:
                    page_indices_from_range_text(target.range_text, page_count=len(document))

    def delete_own(self, article_id: str, *, version: int) -> None:
        self._own.delete(article_id, version=version)

    @staticmethod
    def _require_native(
        targets: list[PlanTarget],
    ) -> None:
        if not targets:
            raise ValueError("Bitte mindestens ein Druckprofil zuordnen.")
        if any(target.backend != "pdf_xchange" for target in targets):
            raise ValueError(
                "Produktdruck benoetigt ein natives PDF-XChange-Profil. "
                "Druckprofile werden ausschliesslich in XW-Office gepflegt."
            )

    def _prepare_article(
        self, selection: PrintArticle, copies: int, expected_version: str | None,
    ) -> tuple[PrintArticle, str, PrintingSection, list[dict[str, str]], int]:
        if not 1 <= copies <= 999:
            raise ValueError("Die Druckmenge muss zwischen 1 und 999 liegen.")
        if selection.source in {"official", "unreleased"}:
            article = next(
                (item for item in self._official.list_articles(force_refresh=expected_version is not None)
                 if item.id == selection.id), None
            )
            if article is None:
                raise ValueError("Das offizielle Produkt ist nicht mehr im Katalog. Bitte neu laden.")
        else:
            article = self._own.get(selection.id)
        if expected_version is not None and article_version(article) != expected_version:
            raise ValueError("Katalogversion wurde geändert. Bitte den Artikel erneut auswählen.")
        path = resolve_shared_path(article.pdf_path)
        if not path or not Path(path).is_file():
            raise ValueError("Die zugeordnete PDF ist auf diesem PC nicht erreichbar.")
        printing = self._printing()
        plan = [step.model_dump() for step in article.print_plan]
        targets = resolve_plan_targets(printing, print_plan=plan, profile_id=article.profile_id)
        self._require_native(targets)
        if expected_version is not None and any(not printer_is_ready(target.printer_name) for target in targets):
            raise ValueError("Drucker ist derzeit nicht bereit.")
        # Preflight every row before dispatching the first page.
        with fitz.open(path) as document:
            if document.needs_pass or len(document) == 0:
                raise ValueError("Die PDF ist leer oder passwortgeschuetzt.")
            page_count = len(document)
            for target in targets:
                page_indices_from_range_text(target.range_text, page_count=page_count)
        return article, path, printing, plan, page_count

    def validate_remote_print(self, selection: PrintArticle, copies: int, expected_version: str) -> None:
        """Repeat selection and printer checks before the remote job becomes irreversible."""
        self._prepare_article(selection, copies, expected_version)

    def print_and_book(self, selection: PrintArticle, copies: int) -> PrintReceipt:
        if self._production is None or selection.source != "official":
            raise ValueError("Produktion nur für offizielle Artikel mit internem Bestand")
        prepared = self._prepare_article(selection, copies, article_version(selection))
        return self._production.execute(selection, copies, lambda: self._dispatch(prepared, copies))

    def print_article(self, selection: PrintArticle, copies: int, *, expected_version: str | None = None) -> PrintReceipt:
        prepared = self._prepare_article(selection, copies, expected_version)
        return self._dispatch(prepared, copies)

    def _dispatch(
        self, prepared: tuple[PrintArticle, str, PrintingSection, list[dict[str, str]], int], copies: int,
    ) -> PrintReceipt:
        article, path, printing, plan, page_count = prepared
        job_ids = print_pdf_by_plan(
            path, printing, print_plan=plan, profile_id=article.profile_id,
            copies=copies, page_count=page_count, print_queue=self._queue,
            job_kind="product", wait=True,
        )
        return PrintReceipt(name=article.name, copies=copies, job_ids=tuple(job_ids))
