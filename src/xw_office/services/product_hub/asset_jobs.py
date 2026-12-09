"""Durable private sample-page rendering backed by the existing outbox worker."""
from __future__ import annotations

import hashlib
import json
import tempfile
import uuid
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from xw_office.core.database import session_scope
from xw_office.models.product_hub import Product, ProductAsset
from xw_office.models.product_hub_sync import OutboxEvent, ProductAssetJob
from xw_office.repositories.product_hub_sync import append_outbox_event
from xw_office.services.layout.sample_pages_models import SamplePageExportSettings, SamplePageJob
from xw_office.services.layout.sample_pages_service import SamplePageExportService
from xw_office.services.product_hub.onedrive import OneDriveAssetClient
from xw_office.services.product_hub.r2_storage import R2Storage

RENDERER_VERSION = "sample-pages-v1"
MAX_SOURCE_BYTES = 80 * 1024 * 1024


class AssetJobError(ValueError):
    pass


def _private_source_ids(asset: ProductAsset) -> tuple[str, str]:
    if asset.storage_kind != "ONEDRIVE" or not asset.source_external_id:
        raise AssetJobError("Sample pages require a private OneDrive source asset")
    drive_id, separator, item_id = asset.source_external_id.partition(":")
    if not separator or not drive_id or not item_id:
        raise AssetJobError("The OneDrive source reference is invalid")
    return drive_id, item_id


def _recipe_page_numbers(recipe: dict[str, object], key: str) -> tuple[int, ...]:
    value = recipe.get(key)
    if not isinstance(value, list) or any(
        not isinstance(page, int) or isinstance(page, bool) or page < 1 for page in value
    ):
        raise AssetJobError(f"Stored sample-page recipe field {key!r} is invalid")
    return tuple(value)


def _recipe_positive_int(recipe: dict[str, object], key: str) -> int:
    value = recipe.get(key)
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise AssetJobError(f"Stored sample-page recipe field {key!r} is invalid")
    return value


class ProductAssetJobService:
    """Enqueue and run retry-safe sample-page jobs.

    Rendering always occurs in a temporary directory. The persistent state is the
    database recipe/status plus private R2 output; neither source PDFs nor temporary
    JPGs remain on the Railway filesystem.
    """

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    @staticmethod
    def _recipe(*, pages: list[int], watermarked_pages: list[int], watermark_asset_id: uuid.UUID | None) -> dict[str, object]:
        if any(type(page) is not int or page < 1 for page in [*pages, *watermarked_pages]):
            raise AssetJobError("Page numbers start at 1")
        regular = sorted(set(pages))
        watermarked = sorted(set(watermarked_pages))
        if not regular and not watermarked:
            raise AssetJobError("At least one page must be selected")
        if any(page < 1 for page in [*regular, *watermarked]):
            raise AssetJobError("Page numbers start at 1")
        if len(regular) + len(watermarked) > 30:
            raise AssetJobError("Select at most 30 sample pages per job")
        if set(regular).intersection(watermarked):
            raise AssetJobError("A page cannot be regular and watermarked at the same time")
        if watermarked and watermark_asset_id is None:
            raise AssetJobError("Watermarked pages require a private watermark asset")
        return {
            "renderer_version": RENDERER_VERSION,
            "target_height_px": 1000,
            "max_size_kb": 200,
            "pages": regular,
            "watermarked_pages": watermarked,
            "watermark_asset_id": str(watermark_asset_id) if watermark_asset_id else "",
        }

    def enqueue(
        self,
        *,
        product_id: uuid.UUID,
        source_asset_id: uuid.UUID,
        pages: list[int],
        watermarked_pages: list[int] | None = None,
        watermark_asset_id: uuid.UUID | None = None,
        variant_id: uuid.UUID | None = None,
    ) -> ProductAssetJob:
        recipe = self._recipe(
            pages=pages,
            watermarked_pages=watermarked_pages or [],
            watermark_asset_id=watermark_asset_id,
        )
        with session_scope(self._session_factory) as session:
            session.scalar(select(Product).where(Product.id == product_id).with_for_update())
            source = session.get(ProductAsset, source_asset_id)
            if source is None or source.product_id != product_id:
                raise KeyError("Source asset not found for this product")
            _private_source_ids(source)
            if source.role != "PRINT_PDF" or not source.source_version:
                raise AssetJobError("Sample pages require a versioned print PDF source")
            recipe["source_identity"] = source.source_external_id
            recipe["source_version"] = source.source_version
            if watermark_asset_id is not None:
                watermark = session.get(ProductAsset, watermark_asset_id)
                if watermark is None or watermark.product_id != product_id or not watermark.source_version:
                    raise AssetJobError("Watermark must be a versioned private asset of this product")
                _private_source_ids(watermark)
                recipe["watermark_identity"] = watermark.source_external_id
                recipe["watermark_version"] = watermark.source_version
            if variant_id is not None:
                from xw_office.models.product_hub import ProductVariant
                variant = session.get(ProductVariant, variant_id)
                if variant is None or variant.product_id != product_id:
                    raise AssetJobError("Variant does not belong to this product")
            payload = {"product_id": str(product_id), "source": source.source_external_id,
                       "source_version": source.source_version or "", "recipe": recipe,
                       "variant_id": str(variant_id) if variant_id else ""}
            job_key = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            existing = session.scalar(select(ProductAssetJob).where(ProductAssetJob.job_key == job_key))
            if existing is not None:
                return existing
            job = ProductAssetJob(id=uuid.uuid4(), product_id=product_id, source_asset_id=source_asset_id,
                                  variant_id=variant_id, job_key=job_key, recipe=recipe, status="queued")
            session.add(job)
            session.flush()
            append_outbox_event(session, aggregate_type="product_asset_job", aggregate_id=job.id,
                                event_type="product.asset_render_requested", payload={"asset_job_id": str(job.id)})
            return job

    def get(self, job_id: uuid.UUID) -> ProductAssetJob | None:
        with session_scope(self._session_factory) as session:
            return session.get(ProductAssetJob, job_id)

    def list_jobs(self, product_id: uuid.UUID) -> list[ProductAssetJob]:
        with session_scope(self._session_factory) as session:
            return list(session.scalars(select(ProductAssetJob).where(ProductAssetJob.product_id == product_id).order_by(ProductAssetJob.created_at.desc())))

    @staticmethod
    def _read_pinned_source(graph: OneDriveAssetClient, drive_id: str, item_id: str, etag: str, *, max_bytes: int = MAX_SOURCE_BYTES) -> bytes:
        graph.assert_within_root(drive_id, item_id)
        before = graph.get_item(drive_id, item_id)
        if not etag or before.etag != etag or before.is_folder or before.size > max_bytes:
            raise AssetJobError("Private source changed or exceeds size limit; attach current version")
        content = graph.download(drive_id, item_id, max_bytes=max_bytes)
        after = graph.get_item(drive_id, item_id)
        if after.etag != etag or len(content) != before.size:
            raise AssetJobError("Private source changed during read")
        return content

    def inspect_source(self, *, product_id: uuid.UUID, asset_id: uuid.UUID, page: int | None = None) -> tuple[int, bytes | None]:
        """Authenticated count/one raster preview only; never return the source PDF."""
        import fitz  # type: ignore[import-untyped]
        with session_scope(self._session_factory) as session:
            asset = session.get(ProductAsset, asset_id)
            if asset is None or asset.product_id != product_id:
                raise KeyError("Source asset not found")
            if asset.role != "PRINT_PDF" or not asset.source_version:
                raise AssetJobError("Versioned print PDF required")
            drive_id, item_id = _private_source_ids(asset)
            version = asset.source_version
        content = self._read_pinned_source(OneDriveAssetClient.from_environment(), drive_id, item_id, version)
        with fitz.open(stream=content, filetype="pdf") as document:
            count = document.page_count
            if page is None:
                return count, None
            if not 1 <= page <= count:
                raise AssetJobError("Page outside current document")
            source_page = document[page - 1]
            scale = min(1.0, 800 / max(source_page.rect.width, source_page.rect.height))
            return count, bytes(source_page.get_pixmap(matrix=fitz.Matrix(scale, scale)).tobytes("png"))

    def read_preview(self, *, product_id: uuid.UUID, asset_id: uuid.UUID) -> tuple[bytes, str]:
        """Return an authenticated sample image, never a source PDF or R2 URL."""
        with session_scope(self._session_factory) as session:
            asset = session.get(ProductAsset, asset_id)
            if asset is None or asset.product_id != product_id:
                raise KeyError("Sample-page asset not found")
            if ((asset.role, asset.source_channel) not in {("SAMPLE_SCORE", "sample-page-render"), ("COVER", "cover-render")}
                    or asset.storage_kind != "OBJECT_STORAGE" or asset.mime_type != "image/jpeg"
                    or asset.health_status != "ok" or not asset.checksum_sha256):
                raise AssetJobError("Only generated sample-page images can be previewed")
            uri, checksum = asset.uri, asset.checksum_sha256
        content = R2Storage.from_environment().get_private_uri(uri, max_bytes=12 * 1024 * 1024)
        if hashlib.sha256(content).hexdigest() != checksum:
            raise AssetJobError("Sample-page image checksum changed")
        return content, "image/jpeg"

    def run(self, event: OutboxEvent) -> None:
        job_id = uuid.UUID(str(event.payload["asset_job_id"]))
        with session_scope(self._session_factory) as session:
            job = session.get(ProductAssetJob, job_id)
            if job is None:
                raise KeyError("Asset job not found")
            if job.status == "succeeded":
                return
            job.status = "running"
            job.last_error = None
        try:
            self._render(job_id)
        except Exception as exc:
            with session_scope(self._session_factory) as session:
                job = session.get(ProductAssetJob, job_id)
                if job is not None and job.status != "succeeded":
                    job.status = "failed"
                    job.last_error = str(exc)[:4000]
            raise

    def _render(self, job_id: uuid.UUID) -> list[dict[str, object]]:
        with session_scope(self._session_factory) as session:
            job = session.get(ProductAssetJob, job_id)
            if job is None:
                raise KeyError("Asset job not found")
            source = session.get(ProductAsset, job.source_asset_id)
            if source is None:
                raise AssetJobError("Source asset was deleted")
            drive_id, item_id = _private_source_ids(source)
            recipe: dict[str, object] = dict(job.recipe)
            product_id, variant_id = job.product_id, job.variant_id
            if not recipe.get("source_version") or source.source_external_id != recipe.get("source_identity") or source.source_version != recipe.get("source_version"):
                raise AssetJobError("Stored source version changed; create a reviewed new request")
        graph = OneDriveAssetClient.from_environment()
        pdf_bytes = self._read_pinned_source(graph, drive_id, item_id, str(recipe["source_version"]))
        storage = R2Storage.from_environment()
        with tempfile.TemporaryDirectory(prefix="xw-sample-pages-") as directory:
            work_dir = Path(directory)
            source_path = work_dir / "source.pdf"
            source_path.write_bytes(pdf_bytes)
            watermark_path: Path | None = None
            watermark_raw = str(recipe.get("watermark_asset_id") or "")
            if watermark_raw:
                with session_scope(self._session_factory) as session:
                    watermark = session.get(ProductAsset, uuid.UUID(watermark_raw))
                    if watermark is None or watermark.product_id != product_id:
                        raise AssetJobError("Watermark asset not found for this product")
                    if watermark.source_external_id != recipe.get("watermark_identity") or watermark.source_version != recipe.get("watermark_version"):
                        raise AssetJobError("Watermark version changed; create a new request")
                    watermark_drive, watermark_item = _private_source_ids(watermark)
                watermark_path = work_dir / "watermark.png"
                watermark_path.write_bytes(self._read_pinned_source(graph, watermark_drive, watermark_item, str(recipe["watermark_version"]), max_bytes=12*1024*1024))
            results = SamplePageExportService().export(
                [SamplePageJob(
                    source_path,
                    _recipe_page_numbers(recipe, "pages"),
                    _recipe_page_numbers(recipe, "watermarked_pages"),
                )],
                SamplePageExportSettings(
                    output_folder=work_dir / "out",
                    target_height_px=_recipe_positive_int(recipe, "target_height_px"),
                    max_size_kb=_recipe_positive_int(recipe, "max_size_kb"),
                    watermark_path=watermark_path,
                ),
            )
            manifest: list[dict[str, object]] = []
            uploaded = []
            for result in results:
                marker = f"{result.page_number}-{'watermarked' if result.is_watermarked else 'regular'}"
                content = result.output_path.read_bytes()
                digest = hashlib.sha256(content).hexdigest()
                object_key = f"product-assets/{product_id}/{job_id}/{marker}-{digest}.jpg"
                uri = storage.put_private(key=object_key, content=content, content_type="image/jpeg")
                external_id = f"{job_id}:{marker}"
                uploaded.append((result, uri, external_id, len(content), digest))
            # Publish all private local asset records and terminal job status in
            # one transaction only after every upload has succeeded.
            with session_scope(self._session_factory) as session:
                job = session.scalar(select(ProductAssetJob).where(ProductAssetJob.id == job_id).with_for_update())
                if job is None:
                    raise KeyError("Asset job not found")
                if job.status == "succeeded":
                    return job.output_manifest
                for result, uri, external_id, content_size, digest in uploaded:
                    existing = session.scalar(select(ProductAsset).where(
                        ProductAsset.source_channel == "sample-page-render",
                        ProductAsset.source_external_id == external_id,
                    ))
                    if existing is None:
                        asset = ProductAsset(id=uuid.uuid4(), product_id=product_id, variant_id=variant_id,
                            role="SAMPLE_SCORE", storage_kind="OBJECT_STORAGE", uri=uri,
                            original_filename=result.output_path.name, mime_type="image/jpeg", size_bytes=content_size,
                            checksum_sha256=digest, source_channel="sample-page-render",
                            source_external_id=external_id, source_version=RENDERER_VERSION,
                            public_share_allowed=False, health_status="ok")
                        session.add(asset)
                    else:
                        if existing.checksum_sha256 != digest:
                            raise AssetJobError("Existing rendered sample differs; review source before retry")
                        asset = existing
                    manifest.append({"asset_id": str(asset.id), "page_number": result.page_number,
                                     "watermarked": result.is_watermarked, "size_bytes": content_size})
                job.status = "succeeded"
                job.output_manifest = manifest
                job.last_error = None
            return manifest
