"""Isolation, readonly catalogues, stale writes and spooler-confirmed printing."""
from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import date, timedelta
from dataclasses import replace
from pathlib import Path
import time
from unittest.mock import MagicMock

import fitz
import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, func, inspect, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from xw_office.core.config import AppConfig, PrintingSection
from xw_office.models import Base
from xw_office.models.product_hub import Product, ProductAsset, ProductVariant, PrintRule
from xw_office.models.settings_kv import SettingKV
from xw_office.print_center.models import (
    ArticleInput, OwnArticle, PrintArticle, PrintCenterBase, PrintStep,
)
from xw_office.print_center.official import OfficialCatalogue
from xw_office.print_center.cache import CatalogueCache
from xw_office.print_center.central_settings import PrintCenterSettingsRepository
from xw_office.print_center.repository import OwnArticleRepository, provision_storage
from xw_office.print_center.service import PrintCenterService
from xw_office.print_center.production import PrintCenterProduction
from xw_office.print_center.models import PrintReceipt
from xw_office.services.product_hub.inventory import InventoryV2Service, LegacyInventoryShadowBridge
from xw_office.services.product_hub.inventory_opening import opening
from xw_office.services.printing.print_jobs import PdfPrintJob, PrintJobResult
from xw_office.services.printing.planned_pdf_printer import PrintPlanPartialFailure
from xw_office.services.printing.print_queue import PrintQueueService
from xw_office.services.products.catalog import ProductCatalogService
from xw_office.services.inventory.service import InventoryService
from xw_office.repositories.settings_kv import SettingKvRepository


@pytest.fixture
def sessions() -> Iterator[sessionmaker[Session]]:
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False},
        execution_options={"schema_translate_map": {"print_center": None}},
    )
    Base.metadata.create_all(engine)
    provision_storage(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    with factory.begin() as session:
        session.add(SettingKV(key="inventory.products", value_json="[]"))
    yield factory
    engine.dispose()


@pytest.fixture
def printing() -> PrintingSection:
    return PrintingSection(print_profiles=[
        {"id": "score", "label": "Noten", "printer_name": "Test printer", "backend": "pdf_xchange"},
        {"id": "raster", "printer_name": "Test printer", "backend": "qt_raster"},
    ])


@pytest.fixture
def pdf(tmp_path: Path) -> str:
    path = tmp_path / "test.pdf"
    with fitz.open() as doc:
        doc.new_page()
        doc.new_page()
        doc.save(path)
    return str(path)


def article_input(pdf: str) -> ArticleInput:
    return ArticleInput(name="Private Noten", pdf_path=pdf, print_plan=(
        PrintStep(range="1", profile_id="score"),
        PrintStep(range="2", profile_id="score"),
    ))


def queue_mock() -> MagicMock:
    queue = MagicMock(spec=PrintQueueService)
    queue.enqueue_and_wait.side_effect = lambda job: PrintJobResult(
        job_id=job.id, success=True, description=job.description, printer_name=job.printer_name,
    )
    return queue


def service(
    sessions: sessionmaker[Session], printing: PrintingSection, queue: MagicMock,
) -> PrintCenterService:
    return PrintCenterService(
        OfficialCatalogue(sessions), OwnArticleRepository(sessions), lambda: printing, queue,
    )


def test_own_crud_has_no_sku_and_never_enters_office(sessions: sessionmaker[Session], pdf: str) -> None:
    repository = OwnArticleRepository(sessions)
    saved = repository.save(article_input(pdf))
    assert saved.sku == ""
    assert saved.source == "own"
    assert saved.row_version == 1
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(Product)) == 0
        assert session.scalar(select(func.count()).select_from(ProductVariant)) == 0
        assert session.get(SettingKV, "inventory.products").value_json == "[]"
    assert OfficialCatalogue(sessions).list_articles() == []
    assert "print_center.article" not in Base.metadata.tables
    assert "sku" not in PrintCenterBase.metadata.tables["print_center.article"].columns
    updated = repository.save(
        article_input(pdf).model_copy(update={"name": "Geaendert"}),
        article_id=saved.id, version=saved.row_version,
    )
    assert updated.row_version == 2
    assert repository.get(saved.id).name == "Geaendert"
    with pytest.raises(ValueError, match="anderen PC"):
        repository.save(article_input(pdf), article_id=saved.id, version=1)
    with pytest.raises(ValueError, match="inzwischen"):
        repository.delete(saved.id, version=1)
    repository.delete(saved.id, version=2)
    assert repository.list_articles() == []
    assert Path(pdf).is_file()
    with pytest.raises(ValidationError):
        ArticleInput.model_validate({**article_input(pdf).model_dump(), "sku": "UNWANTED"})


def test_storage_is_additive_and_idempotent(sessions: sessionmaker[Session]) -> None:
    engine = sessions.kw["bind"]
    provision_storage(engine)
    assert inspect(engine).has_table("article")
    assert not OwnArticle.__table__.foreign_keys


def test_setting_kv_value_and_revision_are_read_together(sessions: sessionmaker[Session]) -> None:
    repository = SettingKvRepository(sessions)
    original_value, original_revision = repository.get_value_json_with_updated_at("inventory.products")
    assert original_value == "[]"
    assert original_revision is not None

    with sessions.begin() as session:
        setting = session.get(SettingKV, "inventory.products")
        assert setting is not None
        setting.value_json = '[{"sku":"REVISION-2"}]'
        setting.updated_at = original_revision + timedelta(seconds=1)

    changed_value, changed_revision = repository.get_value_json_with_updated_at("inventory.products")
    assert changed_value == '[{"sku":"REVISION-2"}]'
    assert changed_revision is not None
    assert changed_revision != original_revision


def test_print_center_settings_writer_is_limited_to_product_print_config(
    sessions: sessionmaker[Session],
) -> None:
    repository = PrintCenterSettingsRepository(sessions)
    repository.mutate_value_json("inventory.products", lambda _current: '[{"sku":"X"}]')
    assert repository.get_value_json("inventory.products") == '[{"sku":"X"}]'
    with pytest.raises(PermissionError, match="nicht aendern"):
        repository.mutate_value_json("unrelated.setting", lambda _current: "changed")


def seed_official(sessions: sessionmaker[Session], pdf: str) -> None:
    with sessions.begin() as session:
        session.get(SettingKV, "inventory.products").value_json = json.dumps([{
            "sku": "SCORE", "name": "Offiziell", "print_file_path": pdf,
            "print_profile_id": "score",
            "title_print_configs": {"Spezial": {
                "path": pdf, "profile_id": "score", "print_plan": [],
            }},
        }, {"sku": "DIGITAL", "is_digital": True}])
        product = Product(sku="SCORE", name="Hub Titel", slug="hub-titel")
        session.add(product)
        session.flush()
        variant = ProductVariant(product_id=product.id, sku="SCORE", is_default=True)
        session.add(variant)
        session.flush()
        session.add_all([
            ProductAsset(product_id=product.id, variant_id=variant.id, role="PRINT_PDF",
                         storage_kind="NETWORK_PATH", uri=pdf),
            PrintRule(variant_id=variant.id, print_profile_id="score"),
        ])


def test_official_production_books_only_confirmed_pod(
    sessions: sessionmaker[Session], pdf: str, printing: PrintingSection, monkeypatch: pytest.MonkeyPatch,
) -> None:
    seed_official(sessions, pdf)
    with sessions.begin() as session:
        product = session.scalar(select(Product))
        assert product is not None
        product.status = "live"
        product.attributes = {"article_kind": "pod"}
    opening(sessions, apply=True, first_eligible_date=date(2026, 1, 1))
    config = AppConfig()
    config = replace(config, inventory=replace(config.inventory, start_stock_booking_enabled=True))
    settings = SettingKvRepository(sessions)
    inventory = InventoryService(
        config, settings, master_enabled=True, master_store=LegacyInventoryShadowBridge(sessions),
    )
    official = OfficialCatalogue(sessions, prefer_hub=True)
    center = PrintCenterService(
        official, OwnArticleRepository(sessions), lambda: printing, queue_mock(), inventory,
        PrintCenterProduction(config, sessions, settings, inventory),
    )
    article = official.list_articles()[0]
    dispatch = MagicMock(return_value=PrintReceipt(name=article.name, copies=3, job_ids=("job",)))
    monkeypatch.setattr(center, "_dispatch", dispatch)
    monkeypatch.setattr(center, "_prepare_article", lambda *args: (article, pdf, printing, [], 1))
    hub = InventoryV2Service(sessions)
    resolved = hub.resolve_variant_by_sku("SCORE")
    assert resolved is not None
    center.print_article(article, 3)
    assert hub.variant_on_hand(resolved.variant.id) == 0
    center.print_and_book(article, 3)
    assert hub.variant_on_hand(resolved.variant.id) == 3
    with pytest.raises(ValueError):
        center.print_and_book(article.model_copy(update={"source": "own"}), 3)
    dispatch.side_effect = RuntimeError("Spooler")
    with pytest.raises(RuntimeError, match="Spooler"):
        center.print_and_book(article, 3)
    with pytest.raises(RuntimeError, match="Claim"):
        center.print_and_book(article, 3)
    assert dispatch.call_count == 3
    assert hub.variant_on_hand(resolved.variant.id) == 3


def test_official_legacy_titles_and_hub_precedence(
    sessions: sessionmaker[Session], pdf: str,
) -> None:
    seed_official(sessions, pdf)
    before: str
    with sessions() as session:
        before = session.get(SettingKV, "inventory.products").value_json
    legacy = OfficialCatalogue(sessions).list_articles()
    assert [(a.name, a.sku) for a in legacy] == [("Offiziell", "SCORE"), ("Spezial", "SCORE")]
    hub = OfficialCatalogue(sessions, prefer_hub=True).list_articles()
    assert {a.name for a in hub} == {"Hub Titel", "Spezial"}
    with sessions() as session:
        assert session.get(SettingKV, "inventory.products").value_json == before


def test_central_product_config_uses_inventory_pipeline(
    sessions: sessionmaker[Session], printing: PrintingSection, pdf: str,
) -> None:
    seed_official(sessions, pdf)
    catalogue = OfficialCatalogue(sessions)
    center = PrintCenterService(
        catalogue,
        OwnArticleRepository(sessions),
        lambda: printing,
        queue_mock(),
        InventoryService(AppConfig(printing=printing), SettingKvRepository(sessions)),
    )
    article = next(item for item in center.list_articles() if item.id == "office:SCORE:")
    saved = center.save_product_print_config(
        article,
        ArticleInput(
            name=article.name,
            pdf_path=pdf,
            print_plan=(PrintStep(range="2", profile_id="score"),),
        ),
    )
    assert saved.print_plan == (PrintStep(range="2", profile_id="score"),)
    with sessions() as session:
        payload = json.loads(session.get(SettingKV, "inventory.products").value_json)
    row = next(item for item in payload if item["sku"] == "SCORE")
    assert row["print_file_path"] == pdf
    assert row["print_plan"] == [{"range": "2", "profile_id": "score"}]


def test_unreleased_catalog_and_config_are_title_specific(
    sessions: sessionmaker[Session], printing: PrintingSection, pdf: str,
) -> None:
    with sessions.begin() as session:
        session.get(SettingKV, "inventory.products").value_json = json.dumps([{
            "sku": "XW-010", "name": "Unreleased", "print_file_path": "generic.pdf",
            "print_profile_id": "score", "print_plan": [],
        }])
    catalogue = OfficialCatalogue(sessions, include_unreleased=True)
    center = PrintCenterService(
        catalogue,
        OwnArticleRepository(sessions),
        lambda: printing,
        queue_mock(),
        InventoryService(AppConfig(printing=printing), SettingKvRepository(sessions)),
    )
    article = next(item for item in center.list_articles() if item.source == "unreleased")
    saved = center.save_product_print_config(
        article,
        ArticleInput(
            name=article.name,
            pdf_path=pdf,
            print_plan=(PrintStep(profile_id="score"),),
        ),
    )
    assert saved.source == "unreleased"
    assert saved.pdf_path == pdf
    with sessions() as session:
        row = json.loads(session.get(SettingKV, "inventory.products").value_json)[0]
    assert row["print_file_path"] == "generic.pdf"
    assert row["title_print_configs"][article.name]["path"] == pdf


def test_invalid_catalogue_fails_explicitly(sessions: sessionmaker[Session]) -> None:
    with sessions.begin() as session:
        session.get(SettingKV, "inventory.products").value_json = "not json"
    with pytest.raises(ValidationError):
        OfficialCatalogue(sessions).list_articles()


def test_generic_unreleased_sku_never_prints_another_titles_default(
    sessions: sessionmaker[Session], pdf: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    resolver = MagicMock(return_value={})
    monkeypatch.setattr(ProductCatalogService, "_resolve_unreleased_pdf_config", resolver)
    with sessions.begin() as session:
        session.get(SettingKV, "inventory.products").value_json = json.dumps([{
            "sku": "XW-010", "name": "Unreleased", "print_file_path": pdf,
            "print_profile_id": "score",
        }])
        product = Product(sku="XW-010", name="Unreleased", slug="unreleased")
        session.add(product)
        session.flush()
        variant = ProductVariant(product_id=product.id, sku="XW-010", is_default=True)
        session.add(variant)
        session.flush()
        session.add_all([
            ProductAsset(product_id=product.id, variant_id=variant.id, role="PRINT_PDF",
                         storage_kind="NETWORK_PATH", uri=pdf),
            PrintRule(variant_id=variant.id, print_profile_id="score"),
        ])
    for prefer_hub in (False, True):
        articles = OfficialCatalogue(sessions, prefer_hub=prefer_hub).list_articles()
        assert len(articles) == 1
        assert articles[0].pdf_path == ""
    assert all(call.args[0] == "Unreleased" for call in resolver.call_args_list)


def test_catalogue_cache_hits_updates_deletions_and_force_reload(
    sessions: sessionmaker[Session], pdf: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    seed_official(sessions, pdf)
    cache = CatalogueCache(tmp_path / "official.json")
    catalog = OfficialCatalogue(sessions, prefer_hub=True, cache=cache)
    loader = MagicMock(wraps=catalog._load_articles)
    monkeypatch.setattr(catalog, "_load_articles", loader)
    initial = catalog.list_articles()
    assert loader.call_count == 1
    assert catalog.list_articles() == initial
    assert loader.call_count == 1
    assert catalog.cached_articles() == initial
    restarted = OfficialCatalogue(sessions, prefer_hub=True, cache=cache)
    assert restarted.cached_articles() == initial
    restarted_loader = MagicMock(wraps=restarted._load_articles)
    monkeypatch.setattr(restarted, "_load_articles", restarted_loader)
    assert restarted.list_articles() == initial
    restarted_loader.assert_not_called()
    with sessions.begin() as session:
        session.scalar(select(Product)).name = "Neuer Hubname"
    changed = catalog.list_articles()
    assert any(a.name == "Neuer Hubname" for a in changed)
    assert loader.call_count == 2
    with sessions.begin() as session:
        session.delete(session.scalar(select(PrintRule)))
    deleted_rule = catalog.list_articles()
    # The shared inventory.products config remains authoritative even when a
    # Product-Hub shadow rule disappears.
    assert next(a for a in deleted_rule if a.id == "office:SCORE:").profile_id == "score"
    assert loader.call_count == 3
    catalog.list_articles(force_refresh=True)
    assert loader.call_count == 4
    catalog._last_resolution = time.monotonic() - 301
    catalog.list_articles()
    assert loader.call_count == 5


def test_print_checks_database_even_with_a_warm_catalogue_cache(
    sessions: sessionmaker[Session], printing: PrintingSection, pdf: str,
) -> None:
    seed_official(sessions, pdf)
    catalog = OfficialCatalogue(sessions)
    queue = queue_mock()
    center = PrintCenterService(
        catalog, OwnArticleRepository(sessions), lambda: printing, queue,
    )
    selection = center.list_articles()[0]
    with sessions.begin() as session:
        session.get(SettingKV, "inventory.products").value_json = json.dumps([{
            "sku": "SCORE", "name": "Offiziell", "print_file_path": pdf,
            "print_profile_id": "raster",
        }])
    with pytest.raises(ValueError, match="PDF-XChange"):
        center.print_article(selection, 1)
    queue.enqueue_and_wait.assert_not_called()


def test_broken_local_cache_is_reported_and_does_not_mask_db_failure(
    sessions: sessionmaker[Session], tmp_path: Path, caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "official.json"
    path.write_text("invalid json", encoding="utf-8")
    catalog = OfficialCatalogue(sessions, cache=CatalogueCache(path))
    assert catalog.cached_articles() == []
    assert "Cache konnte nicht gelesen" in caplog.text
    catalog.list_articles()
    monkeypatch.setattr(catalog, "_fingerprint", MagicMock(side_effect=RuntimeError("DB offline")))
    with pytest.raises(RuntimeError, match="DB offline"):
        catalog.list_articles()


def test_print_own_dispatches_complete_sets_and_waits_for_confirmation(
    sessions: sessionmaker[Session], printing: PrintingSection, pdf: str,
) -> None:
    queue = queue_mock()
    center = service(sessions, printing, queue)
    saved = center.save_own(article_input(pdf))
    receipt = center.print_article(saved, 2)
    assert receipt.copies == 2
    assert len(receipt.job_ids) == 4
    jobs = [call.args[0] for call in queue.enqueue_and_wait.call_args_list]
    assert [j.pages for j in jobs] == [[0], [1], [0], [1]]
    assert all(j.backend == "pdf_xchange" and j.copies == 1 for j in jobs)
    queue.enqueue.assert_not_called()


def test_official_print_reloads_instead_of_trusting_modified_selection(
    sessions: sessionmaker[Session], printing: PrintingSection, pdf: str,
) -> None:
    seed_official(sessions, pdf)
    queue = queue_mock()
    center = service(sessions, printing, queue)
    selection = center.list_articles()[0]
    tampered = selection.model_copy(update={"pdf_path": "untrusted.pdf", "profile_id": "raster"})
    center.print_article(tampered, 1)
    assert queue.enqueue_and_wait.call_args.args[0].pdf_path == pdf
    assert queue.enqueue_and_wait.call_args.args[0].backend == "pdf_xchange"
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(OwnArticle)) == 0


def test_print_failure_reports_partial_copies(
    sessions: sessionmaker[Session], printing: PrintingSection, pdf: str,
) -> None:
    queue = queue_mock()
    center = service(sessions, printing, queue)
    saved = center.save_own(article_input(pdf))
    count = 0

    def result(job: PdfPrintJob) -> PrintJobResult:
        nonlocal count
        count += 1
        return PrintJobResult(
            job_id=job.id, success=count < 3, message="Spooler fehlt",
            description=job.description, printer_name=job.printer_name,
        )

    queue.enqueue_and_wait.side_effect = result
    with pytest.raises(PrintPlanPartialFailure) as failure:
        center.print_article(saved, 2)
    assert failure.value.completed_copies == 1
    assert queue.enqueue_and_wait.call_count == 3


def test_native_only_and_all_ranges_preflight_before_dispatch(
    sessions: sessionmaker[Session], printing: PrintingSection, pdf: str,
) -> None:
    queue = queue_mock()
    center = service(sessions, printing, queue)
    with pytest.raises(ValueError, match="PDF-XChange"):
        center.save_own(article_input(pdf).model_copy(update={
            "print_plan": (PrintStep(profile_id="raster"),),
        }))
    with pytest.raises(RuntimeError, match="ausserhalb"):
        center.save_own(article_input(pdf).model_copy(update={
            "print_plan": (PrintStep(range="3", profile_id="score"),),
        }))
    saved = OwnArticleRepository(sessions).save(article_input(pdf).model_copy(update={
        "print_plan": (
            PrintStep(range="1", profile_id="score"), PrintStep(range="3", profile_id="score"),
        ),
    }))
    with pytest.raises(RuntimeError, match="ausserhalb"):
        center.print_article(saved, 1)
    queue.enqueue_and_wait.assert_not_called()


@pytest.mark.parametrize("copies", [0, 1000])
def test_quantity_bounds(
    sessions: sessionmaker[Session], printing: PrintingSection, copies: int,
) -> None:
    queue = queue_mock()
    center = service(sessions, printing, queue)
    with pytest.raises(ValueError, match="1 und 999"):
        center.print_article(PrintArticle(id="missing", source="own", name="test"), copies)
    queue.enqueue_and_wait.assert_not_called()
