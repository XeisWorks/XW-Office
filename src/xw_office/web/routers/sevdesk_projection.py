"""Reviewed sevDesk projection operations, behind the Product Hub edit gate."""
from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from xw_office.services.product_hub.outbox_worker import OutboxWorker
from xw_office.services.product_hub.sevdesk_article_review import SevdeskArticleReview
from xw_office.services.product_hub.sevdesk_master_projection import SevdeskMasterProjection


class ProjectionRequest(BaseModel):
    source_token: str = Field(min_length=64, max_length=64)
    changes: dict[str, str]


class AccountingApproval(BaseModel):
    source_token: str = Field(min_length=64, max_length=64)
    fields: dict[str, str]


def build_sevdesk_projection_router(get_service: Callable[[], SevdeskMasterProjection],
                                    get_worker: Callable[[], OutboxWorker],
                                    refresh_conflicts: Callable[[], object] | None = None,
                                    get_article_review: Callable[[], SevdeskArticleReview] | None = None) -> APIRouter:
    router = APIRouter(prefix="/api/v1/sevdesk-projection", tags=["sevdesk-projection"])

    @router.get("/unmapped")
    def unmapped() -> list[dict[str, Any]]:
        try:
            return get_service().review_unmapped_articles()
        except Exception as exc:
            raise HTTPException(502, "Complete sevDesk inventory unavailable") from exc

    @router.post("/scan")
    def scan() -> dict[str, Any]:
        result = get_service().scan_differences()
        if refresh_conflicts is not None:
            refresh_conflicts()
        return result

    @router.get("/usage-review")
    def usage_review() -> dict[str, Any]:
        if get_article_review is None:
            raise HTTPException(503, "Article usage review unavailable")
        try:
            return get_article_review().run()
        except Exception as exc:
            raise HTTPException(502, "Complete article inventory or local references unavailable") from exc

    @router.get("/{variant_id}")
    def preview(variant_id: uuid.UUID) -> dict[str, Any]:
        service = get_service()
        try:
            return {**asdict(service.preview(variant_id)), "operation": service.operation(variant_id),
                    "can_write": service.can_write}
        except KeyError as exc:
            raise HTTPException(404, "Variant not found") from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(502, "Article source unavailable") from exc

    @router.post("/{variant_id}/accounting-approval")
    def approve_accounting(variant_id: uuid.UUID, body: AccountingApproval) -> dict[str, Any]:
        service = get_service()
        try:
            return {**asdict(service.approve_existing_accounting(variant_id, **body.model_dump())),
                    "operation": service.operation(variant_id), "can_write": service.can_write}
        except KeyError as exc:
            raise HTTPException(404, "Variant not found") from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(502, "Accounting source unavailable") from exc

    @router.post("/{variant_id}")
    def submit(variant_id: uuid.UUID, body: ProjectionRequest) -> dict[str, Any]:
        service = get_service()
        try:
            event_id = service.submit(variant_id, **body.model_dump())
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(503, "Article correction unavailable") from exc
        get_worker().process_once(event_id=event_id, limit=1)
        result = service.operation(variant_id) or {"event_id": str(event_id), "state": "queued"}
        if result.get("state") == "confirmed" and refresh_conflicts is not None:
            refresh_conflicts()
        return result

    @router.post("/{variant_id}/recheck")
    def recheck(variant_id: uuid.UUID) -> dict[str, Any] | None:
        service = get_service()
        pending = service.operation(variant_id)
        if pending and pending.get("state") == "queued":
            get_worker().process_once(event_id=uuid.UUID(str(pending["event_id"])), limit=1)
            result = service.operation(variant_id)
        else:
            result = service.recheck(variant_id)
        if result and result.get("state") == "confirmed" and refresh_conflicts is not None:
            refresh_conflicts()
        return result

    return router
