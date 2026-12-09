from pathlib import Path

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from xw_office.models.base import Base
from xw_office.models.product_hub_sync import OutboxEvent
from xw_office.repositories.product_hub import ProductHubRepository
from xw_office.services.product_hub.asset_jobs import (
    AssetJobError,
    ProductAssetJobService,
    _recipe_page_numbers,
    _recipe_positive_int,
)
from xw_office.services.product_hub.r2_storage import R2Storage


def _factory(tmp_path: Path):
    engine = create_engine(f"sqlite:///{tmp_path / 'asset-jobs.db'}")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


def _source_asset(factory):
    product, _ = ProductHubRepository(factory).create_product(sku="XW-JOB", name="Asset Job")
    source = ProductHubRepository(factory).add_asset(
        product_id=product.id, role="PRINT_PDF", storage_kind="ONEDRIVE", uri="onedrive://drive/item",
        source_channel="onedrive", source_external_id="drive:item", source_version="etag-1",
    )
    return product, source


def test_sample_page_job_is_idempotent_for_same_source_version_and_recipe(tmp_path: Path) -> None:
    factory = _factory(tmp_path)
    product, source = _source_asset(factory)
    service = ProductAssetJobService(factory)

    first = service.enqueue(product_id=product.id, source_asset_id=source.id, pages=[3, 1, 3])
    second = service.enqueue(product_id=product.id, source_asset_id=source.id, pages=[1, 3])

    assert first.id == second.id
    with factory() as session:
        events = list(session.scalars(select(OutboxEvent)).all())
    assert len(events) == 1
    assert events[0].event_type == "product.asset_render_requested"


def test_sample_page_job_rejects_watermark_request_without_watermark_asset(tmp_path: Path) -> None:
    factory = _factory(tmp_path)
    product, source = _source_asset(factory)

    with pytest.raises(AssetJobError, match="Watermarked"):
        ProductAssetJobService(factory).enqueue(
            product_id=product.id, source_asset_id=source.id, pages=[], watermarked_pages=[1]
        )


def test_sample_page_job_requires_private_onedrive_source(tmp_path: Path) -> None:
    factory = _factory(tmp_path)
    product, _ = _source_asset(factory)
    other = ProductHubRepository(factory).add_asset(
        product_id=product.id, role="PRINT_PDF", storage_kind="OBJECT_STORAGE", uri="r2://bucket/score.pdf"
    )

    with pytest.raises(AssetJobError, match="OneDrive"):
        ProductAssetJobService(factory).enqueue(product_id=product.id, source_asset_id=other.id, pages=[1])


def test_private_r2_uri_cannot_escape_the_configured_bucket() -> None:
    storage = object.__new__(R2Storage)
    storage.bucket = "private-bucket"

    with pytest.raises(ValueError, match="configured private R2 bucket"):
        storage.get_private_uri("r2://other-bucket/object.jpg")
    with pytest.raises(ValueError, match="Invalid private R2 object key"):
        storage.get_private_uri("r2://private-bucket/a/../object.jpg")


@pytest.mark.parametrize("value", [[1, "2"], [True], [0], "1,2", None])
def test_persisted_sample_page_recipe_rejects_invalid_page_lists(value: object) -> None:
    with pytest.raises(AssetJobError, match="pages.*invalid"):
        _recipe_page_numbers({"pages": value}, "pages")


@pytest.mark.parametrize("value", [True, 0, -1, "1000", None])
def test_persisted_sample_page_recipe_rejects_invalid_positive_integers(value: object) -> None:
    with pytest.raises(AssetJobError, match="target_height_px.*invalid"):
        _recipe_positive_int({"target_height_px": value}, "target_height_px")


def test_sample_job_uses_versioned_source_and_real_renderer(tmp_path, monkeypatch):
    import fitz
    from types import SimpleNamespace
    from xw_office.services.product_hub.onedrive import OneDriveAssetClient
    from xw_office.services.product_hub.outbox_worker import OutboxWorker

    factory = _factory(tmp_path)
    product, source = _source_asset(factory)
    with fitz.open() as document:
        for title in ("Page 1", "Page 2"):
            page = document.new_page()
            page.insert_text((60,60), title)
        pdf = document.tobytes()
    class Graph:
        etag = "etag-1"
        def assert_within_root(self, drive, item):
            assert (drive, item) == ("drive", "item")
        def get_item(self, drive, item):
            return SimpleNamespace(etag=self.etag, size=len(pdf), is_folder=False)
        def download(self, drive, item, *, max_bytes):
            assert max_bytes >= len(pdf)
            return pdf
    graph = Graph()
    class Storage:
        def put_private(self, *, key, content, content_type):
            assert content[:3] == b"\xff\xd8\xff" and content_type == "image/jpeg"
            return "r2://private/" + key
    monkeypatch.setattr(OneDriveAssetClient, "from_environment", lambda: graph)
    monkeypatch.setattr(R2Storage, "from_environment", lambda: Storage())
    service = ProductAssetJobService(factory)
    count, image = service.inspect_source(product_id=product.id, asset_id=source.id, page=2)
    assert count == 2 and image.startswith(b"\x89PNG")
    job = service.enqueue(product_id=product.id, source_asset_id=source.id, pages=[2])
    worker = OutboxWorker(factory)
    worker.register_handler("product.asset_render_requested", service.run)
    assert worker.process_once().processed == 1
    actual = service.list_jobs(product.id)[0]
    assert actual.id == job.id and actual.status == "succeeded"
    assets = ProductHubRepository(factory).list_assets(product.id)
    sample = next(a for a in assets if a.role == "SAMPLE_SCORE")
    assert not sample.public_share_allowed and sample.checksum_sha256
    graph.etag = "changed"
    with pytest.raises(AssetJobError, match="changed"):
        service.inspect_source(product_id=product.id, asset_id=source.id)
