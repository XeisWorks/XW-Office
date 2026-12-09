"""Product-bound source validation for Wix media uploads."""
from __future__ import annotations

import hashlib
from typing import Any

from xw_office.models.product_hub import ProductAsset
from xw_office.services.product_hub.catalog_export import marketing_asset_eligible, _image_suffix
from xw_office.services.product_hub.r2_storage import R2Storage

MAX_UPLOAD_BYTES = 10 * 1024 * 1024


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
