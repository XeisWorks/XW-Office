"""Authenticated, configurable catalog export from a consistent Hub read model.

Never substitutes retail for dealer prices or exposes internal storage paths.
Preview tokens bind exact headers, options, and every exported row.
"""
from __future__ import annotations

import csv
import datetime
import hashlib
import io
import json
import re
import uuid
import zipfile
from collections import defaultdict
from collections.abc import Callable
from decimal import Decimal
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx
from openpyxl import Workbook
from PIL import Image
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from xw_office.core.database import session_scope
from xw_office.models.product_hub import PriceList, ProductAsset, ProductIdentifier, ProductPrice, ProductVariant
from xw_office.models.settings_kv import SettingKV
from xw_office.repositories.product_hub import ProductFilter, ProductHubRepository
from xw_office.services.product_hub.r2_storage import R2Storage
from xw_office.services.wix.identifiers import WIX_CATALOG_MISSING, canonical_wix_id, is_catalog_mapping_id

FIELDS = {
    "sku": "SKU", "product_sku": "Produkt-SKU", "title": "Titel", "variant": "Variante",
    "category": "Kategorie", "brand": "Marke", "product_type": "Produkttyp", "status": "Status",
    "active": "Aktiv", "options": "Optionen", "isbn": "ISBN", "identifiers": "Kennungen",
    "ensemble": "Besetzung", "instrument": "Instrument", "composer": "Komponist", "arranger": "Arrangeur",
    "short_description": "Kurzbeschreibung", "description": "Beschreibung", "price": "Preis",
    "price_min": "Preis min", "price_max": "Preis max", "currency": "Währung", "price_list": "Preisliste",
    "price_basis": "Preisbasis", "tax_rate": "Steuersatz", "cover_url": "Cover-Link", "video_url": "Video-Link",
    "sample_url": "Beispielseiten-Link", "product_id": "Interne Produkt-ID", "variant_id": "Interne Varianten-ID",
    "wix_id": "Wix-ID", "wix_parent_id": "Wix-Produkt-ID", "wix_variant_id": "Wix-Varianten-ID",
    "sevdesk_id": "sevDesk-ID", "wix_state": "Wix-Sync", "sevdesk_state": "sevDesk-Sync",
}


class ExportColumn(BaseModel):
    field: str
    label: str = Field(min_length=1, max_length=100)


class CatalogExportRequest(BaseModel):
    grain: Literal["product", "variant"] = "variant"
    scope: Literal["wix_linked", "historical", "unlinked", "internal_audit"] = "wix_linked"
    format: Literal["csv", "xlsx", "json", "zip"] = "csv"
    delimiter: Literal[";", ",", "\t"] = ";"
    price_list: str = Field(default="RETAIL_EUR", min_length=1, max_length=80)
    price_basis: Literal["gross", "net"] = "gross"
    search: str | None = Field(default=None, max_length=300)
    status: str | None = Field(default=None, max_length=40)
    selected_ids: list[uuid.UUID] | None = Field(default=None, max_length=10000)
    columns: list[ExportColumn] = Field(min_length=1, max_length=40)

    @model_validator(mode="after")
    def validate_columns(self) -> CatalogExportRequest:
        if any(c.field not in FIELDS for c in self.columns):
            raise ValueError("Unsupported export field")
        labels = [c.label.strip() for c in self.columns]
        if not all(labels) or len(set(labels)) != len(labels):
            raise ValueError("Export labels must be distinct and nonempty")
        if len({c.field for c in self.columns}) != len(self.columns):
            raise ValueError("Duplicate export field")
        if self.format == "zip" and self.scope != "wix_linked":
            raise ValueError("Marketing ZIP requires Wix-linked scope")
        if self.format == "zip" and any(c.field in {"product_id", "variant_id", "wix_id", "wix_parent_id", "wix_variant_id", "sevdesk_id", "wix_state", "sevdesk_state"} for c in self.columns):
            raise ValueError("Marketing ZIP cannot contain internal channel identifiers")
        return self


def _utc(value: datetime.datetime) -> datetime.datetime:
    return value if value.tzinfo else value.replace(tzinfo=datetime.timezone.utc)


def _text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    return str(value)


def _safe_csv(value: str) -> str:
    return "'" + value if re.match(r"^[\s\ufeff]*[=+\-@\t\r\n]", value) else value


def _public_media_url(asset: ProductAsset) -> str:
    if asset.health_status not in {"ok", "unknown"}:
        return ""
    if asset.role not in {"COVER", "GALLERY_IMAGE", "VIDEO", "SAMPLE_SCORE", "PREVIEW_PDF"}:
        return ""
    # Only public Wix CDN links; no object-store keys, signed URLs, OneDrive
    # references or arbitrary external URLs in this export.
    if asset.storage_kind not in {"WIX_MEDIA", "EXTERNAL_URL"}:
        return ""
    try:
        url = urlsplit(asset.source_url or "")
        if url.scheme == "https" and url.hostname in {"static.wixstatic.com", "video.wixstatic.com", "media.wix.com"} and not (url.username or url.password or url.query or url.fragment or url.port):
            return str(asset.source_url)
    except ValueError:
        pass
    return ""


def _approved_media(asset: ProductAsset) -> str:
    return _public_media_url(asset) if asset.public_share_allowed else ""


MAX_ASSET_BYTES = 12 * 1024 * 1024
MAX_PACKAGE_BYTES = 80 * 1024 * 1024
MAX_PACKAGE_ASSETS = 200


def marketing_asset_eligible(asset: ProductAsset) -> bool:
    """Only approved images; full source PDFs and arbitrary object keys excluded."""
    if asset.role not in {"COVER", "GALLERY_IMAGE", "SAMPLE_SCORE"}:
        return False
    if asset.storage_kind == "OBJECT_STORAGE":
        return bool((asset.role, asset.source_channel) in {("SAMPLE_SCORE", "sample-page-render"), ("COVER", "cover-render")}
                    and asset.public_share_allowed and asset.health_status == "ok" and asset.checksum_sha256
                    and asset.mime_type == "image/jpeg" and asset.size_bytes and asset.size_bytes <= MAX_ASSET_BYTES)
    return bool(_approved_media(asset))


def _can_approve_marketing(asset: ProductAsset) -> bool:
    if asset.role not in {"COVER", "GALLERY_IMAGE", "VIDEO", "SAMPLE_SCORE"}:
        return False
    if asset.storage_kind == "OBJECT_STORAGE":
        return bool((asset.role, asset.source_channel) in {("SAMPLE_SCORE", "sample-page-render"), ("COVER", "cover-render")}
                    and asset.health_status == "ok" and asset.checksum_sha256 and asset.mime_type == "image/jpeg"
                    and asset.size_bytes and asset.size_bytes <= MAX_ASSET_BYTES)
    return bool(_public_media_url(asset))


def _read_marketing_asset(asset: ProductAsset) -> bytes:
    if not marketing_asset_eligible(asset):
        raise ValueError("Asset no longer approved for export")
    if asset.storage_kind == "OBJECT_STORAGE":
        return R2Storage.from_environment().get_private_uri(asset.uri, max_bytes=MAX_ASSET_BYTES)
    url = _approved_media(asset)
    with httpx.Client(timeout=15, follow_redirects=False, trust_env=False) as client:
        with client.stream("GET", url) as response:
            response.raise_for_status()
            if response.headers.get("Content-Length", "").isdigit() and int(response.headers["Content-Length"]) > MAX_ASSET_BYTES:
                raise ValueError("Asset exceeds size limit")
            data = bytearray()
            for chunk in response.iter_bytes():
                data.extend(chunk)
                if len(data) > MAX_ASSET_BYTES:
                    raise ValueError("Asset exceeds size limit")
            return bytes(data)


def _image_suffix(content: bytes) -> str:
    try:
        with Image.open(io.BytesIO(content)) as image:
            suffix = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}.get(image.format or "")
            if suffix is None or image.width * image.height > 40_000_000:
                raise ValueError("Unsupported image format or dimensions")
            image.verify()
            return suffix
    except Exception as exc:
        raise ValueError("Only valid JPEG, PNG and WebP marketing images supported") from exc


class CatalogExportService:
    def __init__(self, factory: sessionmaker[Session], *, read_asset: Callable[[ProductAsset], bytes] = _read_marketing_asset) -> None:
        self._factory = factory
        self._read_asset = read_asset

    def options(self) -> dict[str, Any]:
        with session_scope(self._factory) as session:
            lists = session.scalars(select(PriceList).where(PriceList.active.is_(True)).order_by(PriceList.code))
            return {"fields": FIELDS, "price_lists": [{"code": row.code, "name": row.name, "currency": row.currency} for row in lists]}

    def profiles(self) -> list[dict[str, Any]]:
        with session_scope(self._factory) as session:
            rows = session.scalars(select(SettingKV).where(SettingKV.key.startswith("product_hub.export_profile.")))
            result = []
            for row in rows:
                record = json.loads(row.value_json)
                spec = CatalogExportRequest.model_validate(record["spec"])
                result.append({"name": record["name"], "version": record["version"], "spec": spec.model_dump(mode="json", exclude_none=True)})
            return sorted(result, key=lambda row: row["name"].casefold())

    def save_profile(self, *, name: str, spec: CatalogExportRequest, expected_version: str | None = None) -> dict[str, Any]:
        name = name.strip()
        if not name or len(name) > 80 or any(ord(c) < 32 for c in name):
            raise ValueError("Invalid profile name")
        key = "product_hub.export_profile." + hashlib.sha256(name.casefold().encode()).hexdigest()
        # A profile never stores actual selected IDs, search queries or data.
        clean = spec.model_dump(mode="json", exclude={"selected_ids", "search", "status"})
        record = {"name": name, "version": str(uuid.uuid4()), "spec": clean}
        try:
            with session_scope(self._factory) as session:
                row = session.scalar(select(SettingKV).where(SettingKV.key == key).with_for_update())
                if row is None:
                    if expected_version is not None:
                        raise ValueError("Export profile no longer exists")
                    session.add(SettingKV(key=key, value_json=json.dumps(record, ensure_ascii=False)))
                else:
                    if expected_version is None or json.loads(row.value_json)["version"] != expected_version:
                        raise ValueError("Export profile changed; reload before replacing")
                    row.value_json = json.dumps(record, ensure_ascii=False)
            return record
        except IntegrityError as exc:
            raise ValueError("Export profile changed; reload before replacing") from exc

    def approve_asset(self, *, product_id: uuid.UUID, asset_id: uuid.UUID, expected_row_version: int, approved: bool) -> dict[str, Any]:
        """Explicit human approval of a safe derived asset or public Wix link."""
        with session_scope(self._factory) as session:
            asset = session.scalar(select(ProductAsset).where(ProductAsset.id == asset_id, ProductAsset.product_id == product_id).with_for_update())
            if asset is None:
                raise KeyError("Asset not found")
            if asset.row_version != expected_row_version:
                raise ValueError("Asset changed; reload before approving")
            if approved and not _can_approve_marketing(asset):
                raise ValueError("Only eligible public media or generated sample images can be approved")
            repo = ProductHubRepository(session)
            if asset.public_share_allowed != approved:
                repo.update_asset(asset_id, expected_row_version=expected_row_version, public_share_allowed=approved)
                repo.record_audit(actor_type="user", actor_id="marketing-approval", entity_type="product_asset", entity_id=asset_id,
                                  action="marketing_approval", changed_fields=["public_share_allowed"], after_data={"approved": approved})
            return {"asset_id": str(asset.id), "approved": asset.public_share_allowed, "row_version": asset.row_version}

    def build(self, request: CatalogExportRequest) -> dict[str, Any]:
        now = datetime.datetime.now(datetime.timezone.utc)
        with session_scope(self._factory) as session:
            if session.get_bind().dialect.name == "postgresql":
                session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            repo = ProductHubRepository(session)
            products = repo.list_products(ProductFilter(search=request.search, status=request.status,
                catalog_scope=request.scope if request.scope in {"unlinked", "historical"} else "internal_audit"))
            selected_missing = 0
            if request.selected_ids is not None:
                selected = set(request.selected_ids)
                products = [p for p in products if p.id in selected]
                selected_missing = len(selected) - len(products)
            ids = [p.id for p in products]
            variants = repo.list_variants_for_products(ids)
            variant_ids = [v.id for v in variants]
            by_product: dict[uuid.UUID, list[ProductVariant]] = defaultdict(list)
            for variant in variants:
                by_product[variant.product_id].append(variant)
            mappings = repo.list_channel_mappings_for_entities(ids, entity_type="product") + repo.list_channel_mappings_for_entities(variant_ids, entity_type="variant")
            channel = {(m.entity_type, m.internal_entity_id, m.channel): m for m in mappings}
            price_list = repo.get_price_list_by_code(request.price_list)
            prices: dict[uuid.UUID, list[ProductPrice]] = defaultdict(list)
            if price_list and price_list.active:
                for price in repo.list_prices_for_variants(variant_ids):
                    if price.price_list_id == price_list.id and price.currency == price_list.currency and _utc(price.valid_from) <= now and (price.valid_until is None or _utc(price.valid_until) > now):
                        prices[price.variant_id].append(price)
            identifiers: dict[uuid.UUID, list[ProductIdentifier]] = defaultdict(list)
            for identifier in session.scalars(select(ProductIdentifier).where(ProductIdentifier.product_id.in_(ids) | ProductIdentifier.variant_id.in_(variant_ids))):
                owner = identifier.product_id or identifier.variant_id
                if owner:
                    identifiers[owner].append(identifier)
            assets: dict[uuid.UUID, list[ProductAsset]] = defaultdict(list)
            for asset in repo.list_assets_for_products(ids):
                assets[asset.product_id].append(asset)
            rows: list[list[str]] = []
            package_assets: dict[uuid.UUID, ProductAsset] = {}
            package_asset_rows: dict[uuid.UUID, list[int]] = defaultdict(list)
            warnings: dict[str, int] = defaultdict(int)
            if selected_missing:
                warnings["selected_products_unavailable"] = selected_missing
            used_price_fields = any(column.field in {"price", "price_min", "price_max", "tax_rate"} for column in request.columns)
            fields = [column.field for column in request.columns]
            for product in sorted(products, key=lambda p: (p.sku.casefold(), str(p.id))):
                children = sorted(by_product[product.id], key=lambda v: (v.sku.casefold(), str(v.id)))
                parent_map = channel.get(("product", product.id, "wix"))
                def linked(variant: ProductVariant) -> bool:
                    mapping = channel.get(("variant", variant.id, "wix"))
                    return bool((mapping and mapping.sync_status != WIX_CATALOG_MISSING and is_catalog_mapping_id(mapping.external_id) and is_catalog_mapping_id(mapping.external_parent_id)) or (mapping is None and len(children) == 1 and parent_map and parent_map.sync_status != WIX_CATALOG_MISSING and is_catalog_mapping_id(parent_map.external_id)))
                eligible = [v for v in children if request.scope != "wix_linked" or linked(v)]
                if request.scope == "wix_linked":
                    missing_children = [v for v in children if (m := channel.get(("variant", v.id, "wix"))) and m.sync_status == WIX_CATALOG_MISSING]
                    if missing_children:
                        warnings["historical_variants_excluded"] += len(missing_children)
                    if not eligible and ((parent_map and parent_map.sync_status == WIX_CATALOG_MISSING) or missing_children):
                        warnings["historical_products_excluded"] += 1
                if len(eligible) < len(children):
                    warnings["unlinked_variants_excluded"] += len(children) - len(eligible)
                if not eligible:
                    warnings["unlinked_products_excluded"] += 1
                    continue
                groups = [[v] for v in eligible] if request.grain == "variant" else [eligible]
                for group in groups:
                    single = group[0] if request.grain == "variant" else None
                    relevant = identifiers[product.id] + [i for v in group for i in identifiers[v.id]]
                    values = []
                    taxes = []
                    for v in group:
                        found = prices[v.id]
                        amount = getattr(found[0], f"{request.price_basis}_amount") if len(found) == 1 else None
                        if amount is not None:
                            values.append(amount)
                            if found[0].tax_rate is not None:
                                taxes.append(found[0].tax_rate)
                    complete_price = len(values) == len(group)
                    if used_price_fields and not complete_price:
                        warnings["missing_or_ambiguous_price"] += 1
                    if "price" in fields and complete_price and len(set(values)) > 1:
                        warnings["price_range_required"] += 1
                    def mapping_values(name: str, key: str) -> str:
                        ms = [channel.get(("variant", v.id, name)) for v in group]
                        if not any(ms):
                            ms = [channel.get(("product", product.id, name))]
                        return " | ".join(sorted({str(getattr(m, key)) for m in ms if m is not None and getattr(m, key)}))
                    media = sorted((a for a in assets[product.id] if a.variant_id is None or a.variant_id in {v.id for v in group}), key=lambda a: (a.sort_order, str(a.id)))
                    if request.format == "zip":
                        eligible_assets = [a for a in media if marketing_asset_eligible(a)]
                        package_assets.update({a.id: a for a in eligible_assets})
                        for asset in eligible_assets:
                            package_asset_rows[asset.id].append(len(rows) + 1)
                        if not any(a.role == "COVER" for a in eligible_assets):
                            warnings["missing_approved_cover"] += 1
                        if not any(a.role == "SAMPLE_SCORE" for a in eligible_assets):
                            warnings["missing_approved_sample"] += 1
                    def media_url(roles: set[str]) -> str:
                        return next((url for a in media if a.role in roles and (url := _approved_media(a))), "")
                    data = {
                        "sku": single.sku if single else product.sku, "product_sku": product.sku, "title": product.name,
                        "variant": single.name if single else None, "category": product.category, "brand": product.brand_name,
                        "product_type": product.product_type, "status": product.status, "active": single.active if single else product.active,
                        "options": " | ".join(sorted({f"{k}: {v}" for item in group for k, v in item.option_values.items()})),
                        "isbn": " | ".join(sorted({i.value for i in relevant if i.scheme in {"ISBN10", "ISBN13"}})),
                        "identifiers": " | ".join(sorted({f"{i.scheme}: {i.value}" for i in relevant})),
                        "short_description": product.short_description, "description": product.description,
                        "price": values[0] if complete_price and len(set(values)) == 1 else None,
                        "price_min": min(values) if complete_price else None, "price_max": max(values) if complete_price else None,
                        "currency": price_list.currency if price_list and price_list.active else None, "price_list": request.price_list,
                        "price_basis": request.price_basis, "tax_rate": taxes[0] if len(taxes) == len(group) and len(set(taxes)) == 1 else None,
                        "cover_url": media_url({"COVER"}), "video_url": media_url({"VIDEO"}), "sample_url": media_url({"SAMPLE_SCORE", "PREVIEW_PDF"}),
                        "product_id": product.id, "variant_id": single.id if single else None,
                        "wix_id": mapping_values("wix", "external_id"), "sevdesk_id": mapping_values("sevdesk", "external_id"),
                        "wix_parent_id": " | ".join(sorted({canonical_wix_id(m.external_parent_id) for v in group if (m := channel.get(("variant", v.id, "wix"))) and m.external_parent_id} or ({canonical_wix_id(parent_map.external_id)} if parent_map else set()))),
                        "wix_variant_id": " | ".join(sorted({canonical_wix_id(m.external_id) for v in group if (m := channel.get(("variant", v.id, "wix"))) and m.external_id})),
                        "wix_state": mapping_values("wix", "sync_status"), "sevdesk_state": mapping_values("sevdesk", "sync_status"),
                    }
                    music = product.attributes.get("music_attributes")
                    for field in ("ensemble", "instrument", "composer", "arranger"):
                        known = {str(v.attributes[field]) for v in group if isinstance(v.attributes.get(field), str) and v.attributes[field]}
                        if not known:
                            raw = music.get(field) if isinstance(music, dict) else None
                            raw = raw or product.attributes.get(field)
                            if isinstance(raw, str) and raw:
                                known.add(raw)
                        data[field] = " | ".join(sorted(known))
                    for field in ("cover_url", "video_url", "sample_url"):
                        if field in fields and not data[field]:
                            warnings[f"missing_{field}"] += 1
                    rows.append([_text(data[field]) for field in fields])
            headers = [c.label.strip() for c in request.columns]
            asset_fingerprints = [{"id": str(a.id), "version": a.row_version, "hash": a.checksum_sha256, "uri": a.uri, "url": a.source_url,
                                   "role": a.role, "owner": str(a.product_id), "variant": str(a.variant_id), "rows": package_asset_rows[a.id]} for a in sorted(package_assets.values(), key=lambda a: str(a.id))]
            token = hashlib.sha256(json.dumps({"request": request.model_dump(mode="json"), "headers": headers, "rows": rows, "warnings": warnings, "assets": asset_fingerprints}, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            return {"headers": headers, "rows": rows, "row_count": len(rows), "warnings": dict(warnings), "token": token,
                    "asset_count": len(package_assets), "_assets": list(package_assets.values()), "_asset_rows": package_asset_rows}

    def serialize(self, request: CatalogExportRequest, report: dict[str, Any]) -> tuple[bytes, str, str]:
        headers, rows = report["headers"], report["rows"]
        if request.format == "zip":
            assets = report["_assets"]
            if len(assets) > MAX_PACKAGE_ASSETS:
                raise ValueError("Too many marketing assets; narrow the selection")
            stream = io.BytesIO()
            files = []
            total_bytes = 0
            with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                for number, asset in enumerate(assets, 1):
                    if not marketing_asset_eligible(asset):
                        raise ValueError("Asset approval changed")
                    try:
                        content = self._read_asset(asset)
                    except Exception as exc:
                        raise ValueError("Approved marketing asset unavailable; reload and verify") from exc
                    total_bytes += len(content)
                    if len(content) > MAX_ASSET_BYTES or total_bytes > MAX_PACKAGE_BYTES:
                        raise ValueError("Marketing package exceeds size limit; narrow the selection")
                    digest = hashlib.sha256(content).hexdigest()
                    if asset.checksum_sha256 and asset.checksum_sha256 != digest:
                        raise ValueError("Approved marketing asset changed; reload and verify")
                    path = f"media/{number:04d}-{asset.role.lower()}.{_image_suffix(content)}"
                    archive.writestr(path, content)
                    files.append({"file": path, "role": asset.role, "catalog_rows": report["_asset_rows"][asset.id], "sha256": digest, "bytes": len(content)})
                archive.writestr("manifest.json", json.dumps({"columns": headers, "rows": [dict(zip(headers, row, strict=True)) for row in rows], "files": files, "warnings": report["warnings"]}, ensure_ascii=False, indent=2))
            return stream.getvalue(), "application/zip", "zip"
        if request.format == "json":
            payload = {"schema": headers, "rows": [dict(zip(headers, row, strict=True)) for row in rows], "warnings": report["warnings"]}
            return json.dumps(payload, ensure_ascii=False, indent=2).encode(), "application/json", "json"
        if request.format == "xlsx":
            if any(len(value) > 32767 or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", value) for row in [headers, *rows] for value in row):
                raise ValueError("XLSX cell limit or unsupported characters; choose CSV or JSON")
            workbook = Workbook(write_only=True)
            sheet = workbook.create_sheet("Katalog")
            from openpyxl.cell import WriteOnlyCell
            for row in [headers, *rows]:
                cells = [WriteOnlyCell(sheet, value=value) for value in row]
                for cell in cells:
                    cell.data_type = "s"  # Preserve leading zeros, never formulas.
                sheet.append(cells)
            stream = io.BytesIO()
            workbook.save(stream)
            return stream.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx"
        stream_text = io.StringIO(newline="")
        writer = csv.writer(stream_text, delimiter=request.delimiter)
        writer.writerows([[_safe_csv(value) for value in row] for row in [headers, *rows]])
        return stream_text.getvalue().encode("utf-8-sig"), "text/csv; charset=utf-8", "csv"
