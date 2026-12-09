"""Internal catalog export; never routed through public sharing tokens."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from xw_office.services.product_hub.catalog_export import CatalogExportRequest, CatalogExportService


class DownloadRequest(BaseModel):
    request: CatalogExportRequest
    preview_token: str = Field(min_length=64, max_length=64)


def build_catalog_export_router(get_service: Callable[[], CatalogExportService]) -> APIRouter:
    router = APIRouter(prefix="/api/v1/catalog-export", tags=["catalog-export"])

    @router.get("/options")
    def options() -> dict[str, Any]:
        return get_service().options()

    @router.post("/preview")
    def preview(body: CatalogExportRequest) -> dict[str, Any]:
        report = get_service().build(body)
        return {**report, "rows": report["rows"][:5]}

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
        return Response(content, media_type=media_type, headers={"Content-Disposition": f'attachment; filename="xw-katalog.{suffix}"', "Cache-Control": "no-store"})

    return router
