"""Explicit Wix catalog edits. Authentication and edit gate are app-level."""
from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import asdict

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from xw_office.repositories.product_hub import OptimisticLockError
from xw_office.services.product_hub.outbox_worker import OutboxWorker
from xw_office.services.product_hub.wix_catalog_edit import WixCatalogEditService, WixEditConflict


class WixEditRequest(BaseModel):
    expected_row_version: int = Field(ge=1)
    base_token: str = Field(min_length=64, max_length=64)
    changes: dict[str, object]
    bullet_points: list[str] | None = None


class WixUploadRequest(BaseModel):
    expected_row_version: int = Field(ge=1)
    base_token: str = Field(min_length=64, max_length=64)
    asset_id: uuid.UUID


class WixDigitalAssignRequest(BaseModel):
    expected_row_version: int = Field(ge=1)
    base_token: str = Field(min_length=64, max_length=64)
    file_id: str = Field(min_length=1, max_length=200)


class WixChoiceMediaRequest(BaseModel):
    option_id: str = Field(min_length=1, max_length=100)
    choice_id: str = Field(min_length=1, max_length=100)
    media_ids: list[str] = Field(max_length=15)


class WixGalleryEditRequest(BaseModel):
    expected_row_version: int = Field(ge=1)
    base_token: str = Field(min_length=64, max_length=64)
    media_ids: list[str] = Field(max_length=50)
    choice_media: list[WixChoiceMediaRequest] = Field(default_factory=list, max_length=1000)


class WixCategoryEditRequest(BaseModel):
    expected_row_version: int = Field(ge=1)
    base_token: str = Field(min_length=64, max_length=64)
    category_id: str = Field(min_length=1, max_length=100)
    add: bool


class WixMetadataEditRequest(BaseModel):
    expected_row_version: int = Field(ge=1)
    base_token: str = Field(min_length=64, max_length=64)
    changes: dict[str, object]


class WixVariantEditRequest(BaseModel):
    expected_row_version: int = Field(ge=1)
    expected_variant_row_version: int = Field(ge=1)
    base_token: str = Field(min_length=64, max_length=64)
    changes: dict[str, object]


def build_wix_catalog_edit_router(
    get_service: Callable[[], WixCatalogEditService], get_worker: Callable[[], OutboxWorker],
) -> APIRouter:
    router = APIRouter(prefix="/api/v1/products", tags=["wix-catalog-edit"])

    @router.get("/{product_id}/wix-edit")
    def preview(product_id: uuid.UUID) -> dict[str, object]:
        try:
            return asdict(get_service().preview(product_id))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @router.post("/{product_id}/wix-edit")
    def submit(product_id: uuid.UUID, body: WixEditRequest) -> dict[str, object]:
        service = get_service()
        try:
            event_id = service.submit(product_id, **body.model_dump())
        except (OptimisticLockError, WixEditConflict) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        get_worker().process_once(event_id=event_id, limit=1)
        return service.operation(product_id) or {"event_id": str(event_id), "state": "queued"}

    @router.get("/{product_id}/wix-edit/operation")
    def operation(product_id: uuid.UUID) -> dict[str, object] | None:
        return get_service().operation(product_id)

    @router.post("/{product_id}/wix-edit/recheck")
    def recheck(product_id: uuid.UUID) -> dict[str, object] | None:
        service = get_service()
        pending = service.operation(product_id)
        if pending and pending.get("state") == "queued":
            get_worker().process_once(event_id=uuid.UUID(str(pending["event_id"])), limit=1)
            return service.operation(product_id)
        try:
            return service.recheck(product_id)
        except (KeyError, ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @router.get("/{product_id}/variants/{variant_id}/wix-edit")
    def variant_preview(product_id: uuid.UUID, variant_id: uuid.UUID) -> dict[str, object]:
        try:
            return get_service().variant_preview(product_id, variant_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, WixEditConflict) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @router.post("/{product_id}/variants/{variant_id}/wix-edit", status_code=202)
    def variant_submit(product_id: uuid.UUID, variant_id: uuid.UUID, body: WixVariantEditRequest) -> dict[str, object]:
        service = get_service()
        try:
            event_id = service.submit_variant(product_id, variant_id, **body.model_dump())
        except (OptimisticLockError, WixEditConflict) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return service.operation(product_id) or {"event_id": str(event_id), "state": "queued"}

    @router.get("/{product_id}/variants/{variant_id}/wix-digital")
    def digital_preview(product_id: uuid.UUID, variant_id: uuid.UUID) -> dict[str, object]:
        try:
            return get_service().digital_preview(product_id, variant_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, WixEditConflict) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @router.post("/{product_id}/variants/{variant_id}/wix-digital/upload", status_code=202)
    def digital_upload(product_id: uuid.UUID, variant_id: uuid.UUID, body: WixUploadRequest) -> dict[str, object]:
        service = get_service()
        try:
            event_id = service.submit_digital_upload(product_id, variant_id, **body.model_dump())
        except (OptimisticLockError, WixEditConflict) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return service.operation(product_id) or {"event_id": str(event_id), "state": "queued"}

    @router.post("/{product_id}/variants/{variant_id}/wix-digital/assign", status_code=202)
    def digital_assign(product_id: uuid.UUID, variant_id: uuid.UUID, body: WixDigitalAssignRequest) -> dict[str, object]:
        service = get_service()
        try:
            event_id = service.submit_digital_assignment(product_id, variant_id, **body.model_dump())
        except (OptimisticLockError, WixEditConflict) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return service.operation(product_id) or {"event_id": str(event_id), "state": "queued"}

    @router.get("/{product_id}/wix-metadata")
    def metadata_preview(product_id: uuid.UUID) -> dict[str, object]:
        try:
            return get_service().metadata_preview(product_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, WixEditConflict) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @router.post("/{product_id}/wix-metadata", status_code=202)
    def metadata_submit(product_id: uuid.UUID, body: WixMetadataEditRequest) -> dict[str, object]:
        service = get_service()
        try:
            event_id = service.submit_metadata(product_id, **body.model_dump())
        except (OptimisticLockError, WixEditConflict) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return service.operation(product_id) or {"event_id": str(event_id), "state": "queued"}

    @router.get("/{product_id}/wix-upload")
    def upload_preview(product_id: uuid.UUID) -> dict[str, object]:
        try:
            return get_service().upload_preview(product_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, WixEditConflict) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @router.post("/{product_id}/wix-upload", status_code=202)
    def upload_submit(product_id: uuid.UUID, body: WixUploadRequest) -> dict[str, object]:
        service = get_service()
        try:
            event_id = service.submit_upload(product_id, **body.model_dump())
        except (OptimisticLockError, WixEditConflict) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return service.operation(product_id) or {"event_id": str(event_id), "state": "queued"}

    @router.get("/{product_id}/wix-gallery")
    def gallery_preview(product_id: uuid.UUID) -> dict[str, object]:
        try:
            return get_service().gallery_preview(product_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, WixEditConflict) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @router.post("/{product_id}/wix-gallery", status_code=202)
    def gallery_submit(product_id: uuid.UUID, body: WixGalleryEditRequest) -> dict[str, object]:
        service = get_service()
        try:
            event_id = service.submit_gallery(product_id, **body.model_dump())
        except (OptimisticLockError, WixEditConflict) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return service.operation(product_id) or {"event_id": str(event_id), "state": "queued"}

    @router.get("/{product_id}/wix-categories")
    def category_preview(product_id: uuid.UUID) -> dict[str, object]:
        try:
            return get_service().category_preview(product_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, WixEditConflict) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @router.post("/{product_id}/wix-categories", status_code=202)
    def category_submit(product_id: uuid.UUID, body: WixCategoryEditRequest) -> dict[str, object]:
        service = get_service()
        try:
            event_id = service.submit_category(product_id, **body.model_dump())
        except (OptimisticLockError, WixEditConflict) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return service.operation(product_id) or {"event_id": str(event_id), "state": "queued"}

    return router
