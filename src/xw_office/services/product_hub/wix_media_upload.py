"""Product-bound source validation for Wix media uploads."""
from __future__ import annotations

import hashlib
import uuid
from typing import Any

from xw_office.models.product_hub import ProductAsset
from xw_office.services.product_hub.catalog_export import marketing_asset_eligible, _image_suffix
from xw_office.services.product_hub.r2_storage import R2Storage

from xw_office.services.wix.resumable_upload import SINGLE_UPLOAD_BYTES as MAX_UPLOAD_BYTES, MAX_SALES_UPLOAD_BYTES


def approved_image_witness(asset: ProductAsset) -> dict[str, Any]:
    if (asset.storage_kind != "OBJECT_STORAGE" or not marketing_asset_eligible(asset)
            or not asset.size_bytes or asset.size_bytes > MAX_UPLOAD_BYTES):
        raise ValueError("Only approved product-bound rendered images can be uploaded")
    return {"asset_id": str(asset.id), "row_version": asset.row_version,
            "sha256": asset.checksum_sha256, "size": asset.size_bytes, "mime_type": asset.mime_type}


def load_approved_image(asset: ProductAsset, witness: dict[str, Any]) -> bytes:
    if approved_image_witness(asset) != witness:
        raise ValueError("Reviewed image changed or approval revoked")
    data = R2Storage.from_environment().get_private_uri(asset.uri, max_bytes=MAX_UPLOAD_BYTES)
    if (len(data) != witness["size"] or hashlib.sha256(data).hexdigest() != witness["sha256"]
            or _image_suffix(data) != "jpg"):
        raise ValueError("Reviewed image bytes differ or are invalid")
    return data


def verify_uploaded_file(descriptor: dict[str, Any], *, identity: str, size: int, private: bool,
                         media_type: str) -> bool:
    return bool(descriptor.get("id") == identity and descriptor.get("operationStatus") == "READY"
                and descriptor.get("private") is private and descriptor.get("mediaType") == media_type
                and str(descriptor.get("sizeInBytes")) == str(size))


def sales_pdf_witness(asset: ProductAsset, *, variant_id: uuid.UUID | None) -> dict[str, Any]:
    if (variant_id is None or asset.role != "SALES_PDF" or asset.storage_kind != "ONEDRIVE"
            or asset.source_channel != "onedrive" or asset.variant_id != variant_id
            or asset.public_share_allowed or not asset.source_version
            or not asset.original_filename or not asset.original_filename.lower().endswith(".pdf")
            or not asset.size_bytes or asset.size_bytes > MAX_SALES_UPLOAD_BYTES):
        raise ValueError("Explicit private versioned variant sales PDF required")
    return {"asset_id": str(asset.id), "row_version": asset.row_version,
            "size": asset.size_bytes, "source_version": asset.source_version,
            "variant_id": str(variant_id)}


def load_sales_pdf(asset: ProductAsset, witness: dict[str, Any]) -> bytes:
    from xw_office.services.product_hub.asset_jobs import ProductAssetJobService, _private_source_ids
    from xw_office.services.product_hub.onedrive import OneDriveAssetClient
    import fitz  # type: ignore[import-untyped]

    if sales_pdf_witness(asset, variant_id=asset.variant_id) != witness:
        raise ValueError("Reviewed sales PDF changed")
    drive_id, item_id = _private_source_ids(asset)
    content = ProductAssetJobService._read_pinned_source(OneDriveAssetClient.from_environment(),
        drive_id, item_id, witness["source_version"], max_bytes=MAX_SALES_UPLOAD_BYTES)
    if len(content) != witness["size"]:
        raise ValueError("Reviewed sales PDF size changed")
    with fitz.open(stream=content, filetype="pdf") as document:
        if not document.is_pdf or document.needs_pass or not document.page_count:
            raise ValueError("Sales PDF must be a readable unencrypted PDF")
    return content
