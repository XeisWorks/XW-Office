"""Internal catalog export; never routed through public sharing tokens."""
from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from xw_office.services.product_hub.catalog_export import CatalogExportRequest, CatalogExportService


class DownloadRequest(BaseModel):
    request: CatalogExportRequest
    preview_token: str = Field(min_length=64, max_length=64)


class ProfileRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    spec: CatalogExportRequest
    expected_version: str | None = None


class AssetApprovalRequest(BaseModel):
    expected_row_version: int = Field(ge=1)
    approved: bool


def build_catalog_export_router(get_service: Callable[[], CatalogExportService], require_edit_enabled: Callable[[], None] = lambda: None) -> APIRouter:
    router = APIRouter(prefix="/api/v1/catalog-export", tags=["catalog-export"])

    @router.get("/options")
    def options() -> dict[str, Any]:
        return get_service().options()

    @router.get("/profiles")
    def profiles() -> list[dict[str, Any]]:
        return get_service().profiles()

    @router.put("/profiles")
    def save_profile(body: ProfileRequest) -> dict[str, Any]:
        try:
            return get_service().save_profile(**body.model_dump(exclude={"spec"}), spec=body.spec)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.put("/assets/{product_id}/{asset_id}/approval", dependencies=[Depends(require_edit_enabled)])
    def approve_asset(product_id: uuid.UUID, asset_id: uuid.UUID, body: AssetApprovalRequest) -> dict[str, Any]:
        try:
            return get_service().approve_asset(product_id=product_id, asset_id=asset_id, **body.model_dump())
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.post("/preview")
    def preview(body: CatalogExportRequest) -> dict[str, Any]:
        report = get_service().build(body)
        return {key: report[key] if key != "rows" else report["rows"][:5]
                for key in ("headers", "rows", "row_count", "warnings", "token", "asset_count")}

    @router.post("/download")
    def download(body: DownloadRequest) -> Response:
        service = get_service()
        report = service.build(body.request)
        if report["token"] != body.preview_token:
            raise HTTPException(409, "Catalog changed after preview; reload before export")
        try:
            content, media_type, suffix = service.serialize(body.request, report)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if body.request.format == "zip" and service.build(body.request)["token"] != body.preview_token:
            raise HTTPException(409, "Catalog or asset approval changed during export")
        return Response(content, media_type=media_type, headers={"Content-Disposition": f'attachment; filename="xw-katalog.{suffix}"', "Cache-Control": "no-store"})

    return router
