"""Product-bound private LAYOUT operations; source PDFs never downloaded by browser."""
from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from xw_office.services.product_hub.asset_jobs import ProductAssetJobService
from xw_office.services.product_hub.cover_templates import CoverPreviewRequest, CoverTemplateService
from xw_office.services.product_hub.layout_assets import ProductLayoutService
from xw_office.web.routers.covers import CoverPreviewIn
from xw_office.web.schemas.products import ProductAssetJobOut, ProductAssetOut


class DeckSheetRequest(BaseModel):
    title: str = Field(min_length=1, max_length=250)
    subtitle: str = Field(default="", max_length=250)
    author: str = Field(default="", max_length=250)
    isbn: str = Field(default="", max_length=80)


class SaveCoverRequest(CoverPreviewIn):
    expected_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    variant_id: uuid.UUID | None = None


def build_product_layout_router(get_layout: Callable[[], ProductLayoutService], get_covers: Callable[[], CoverTemplateService],
                                get_jobs: Callable[[], ProductAssetJobService], require_edit: Callable[[], None]) -> APIRouter:
    router = APIRouter(prefix="/api/v1/product-layout", tags=["product-layout"])

    @router.post("/{product_id}/deck-sheet")
    def deck_sheet(product_id: uuid.UUID, body: DeckSheetRequest, preview: bool = Query(default=False)) -> Response:
        try:
            pdf = get_layout().deck_sheet(product_id=product_id, **body.model_dump())
            content = get_layout().deck_preview(pdf) if preview else pdf
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return Response(content, media_type="image/png" if preview else "application/pdf", headers={"Cache-Control": "private, no-store"})

    @router.post("/{product_id}/cover", dependencies=[Depends(require_edit)], response_model=ProductAssetOut)
    def save_cover(product_id: uuid.UUID, body: SaveCoverRequest, covers: CoverTemplateService = Depends(get_covers)) -> ProductAssetOut:
        try:
            request = CoverPreviewRequest(**body.model_dump(exclude={"expected_digest", "variant_id"}))
            asset = get_layout().save_cover(product_id=product_id, variant_id=body.variant_id, request=request, expected_digest=body.expected_digest, covers=covers)
            return ProductAssetOut.model_validate(asset)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(502, "Private cover storage or rendering unavailable") from exc

    @router.get("/{product_id}/sample-jobs", response_model=list[ProductAssetJobOut])
    def jobs(product_id: uuid.UUID) -> list[ProductAssetJobOut]:
        return [ProductAssetJobOut.model_validate(job) for job in get_jobs().list_jobs(product_id)]

    @router.get("/{product_id}/source/{asset_id}")
    def source_info(product_id: uuid.UUID, asset_id: uuid.UUID) -> dict[str, Any]:
        try:
            count, _ = get_jobs().inspect_source(product_id=product_id, asset_id=asset_id)
            return {"page_count": count}
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(502, "Private PDF source unavailable") from exc

    @router.get("/{product_id}/source/{asset_id}/page/{page}")
    def source_preview(product_id: uuid.UUID, asset_id: uuid.UUID, page: int) -> Response:
        try:
            _, image = get_jobs().inspect_source(product_id=product_id, asset_id=asset_id, page=page)
            if image is None:
                raise ValueError("Page preview unavailable")
            return Response(image, media_type="image/png", headers={"Cache-Control": "private, no-store"})
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(502, "Private PDF source unavailable") from exc

    return router
