"""Inventory V2 shadow-mode API (PR13/PR14).

Auth is applied where this router is *included* (``web/app.py``), matching the other
Product Hub routers' convention. Read routes (summary/alerts/stock/movements-list)
only need the read gate; movement-recording/threshold/reconcile routes additionally
require the edit gate, same reasoning as the products edit API — they write.
"""
from __future__ import annotations

import uuid
import datetime
from collections.abc import Callable, Generator

from fastapi import APIRouter, Depends, HTTPException, status

from xw_office.repositories.product_hub_inventory import InventoryRepository, NegativeStockError
from xw_office.services.product_hub.inventory import InventoryV2Service
from xw_office.services.product_hub.inventory_forecast_refresh import InventoryForecastRefreshService
from xw_office.web.schemas.inventory import (
    InventoryAlertOut,
    InventoryCutoverCheckOut,
    InventoryCutoverReadinessOut,
    InventorySummaryOut,
    LegacyInventoryBaselineApplyOut,
    LegacyInventoryBaselineApplyRequest,
    LegacyInventoryBaselineItemOut,
    LegacyInventoryBaselinePreviewOut,
    LegacyInventoryShadowConflictOut,
    MovementCreateRequest,
    MovementOut,
    MovementResultOut,
    ReconcileRequest,
    ReconcileResponse,
    StockOut,
    VariantPolicyOut,
    ThresholdUpdateRequest,
    InventoryForecastRefreshOut,
    InventoryForecastRefreshRequest,
)

InventoryRepoDependency = Callable[[], Generator[InventoryRepository, None, None]]
InventoryServiceDependency = Callable[[], InventoryV2Service]
EditGateDependency = Callable[[], None]


def build_inventory_router(
    get_repo: InventoryRepoDependency,
    get_service: InventoryServiceDependency,
    require_edit_enabled: EditGateDependency,
    get_forecast_refresh: Callable[[], InventoryForecastRefreshService] | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1/inventory", tags=["product-hub-inventory"])
    write_router = APIRouter()

    @router.get("/summary", response_model=InventorySummaryOut)
    def get_summary(service: InventoryV2Service = Depends(get_service)) -> InventorySummaryOut:
        summary = service.compute_summary()
        return InventorySummaryOut(
            physical_products=summary.physical_products,
            low_stock=summary.low_stock,
            out_of_stock=summary.out_of_stock,
            open_reprint_alerts=summary.open_reprint_alerts,
            sync_errors=summary.sync_errors,
            updated_at=summary.updated_at,
        )

    @router.get("/audit")
    def get_inventory_audit(service: InventoryV2Service = Depends(get_service)) -> dict[str, object]:
        return service.audit_inventory_sources().as_dict()

    if get_forecast_refresh is not None:

        @router.post("/forecast/refresh", response_model=InventoryForecastRefreshOut)
        def refresh_forecast(
            request: InventoryForecastRefreshRequest,
            service: InventoryForecastRefreshService = Depends(get_forecast_refresh),
            _edit: None = Depends(require_edit_enabled),
        ) -> InventoryForecastRefreshOut:
            years = max(1, min(5, int(request.years)))
            result = service.refresh(as_of=request.as_of, years=years)
            return InventoryForecastRefreshOut(
                refreshed=result.refreshed,
                skipped=result.skipped,
                errors=list(result.errors),
                as_of=request.as_of or datetime.date.today(),
                years=years,
            )

    @router.get("/cutover-readiness", response_model=InventoryCutoverReadinessOut)
    def get_cutover_readiness(
        service: InventoryV2Service = Depends(get_service),
    ) -> InventoryCutoverReadinessOut:
        readiness = service.cutover_readiness()
        return InventoryCutoverReadinessOut(
            master_enabled=readiness.master_enabled,
            shadow_enabled=readiness.shadow_enabled,
            eligible=readiness.eligible,
            checks=[
                InventoryCutoverCheckOut(
                    code=check.code, label=check.label, state=check.state, detail=check.detail
                )
                for check in readiness.checks
            ],
            assessed_at=readiness.assessed_at,
        )

    def baseline_item_out(item: object) -> LegacyInventoryBaselineItemOut:
        return LegacyInventoryBaselineItemOut(
            sku=str(getattr(item, "sku")),
            legacy_on_hand=getattr(item, "legacy_on_hand"),
            variant_id=getattr(item, "variant_id"),
            product_name=str(getattr(item, "product_name")),
            status=str(getattr(item, "status")),
            detail=str(getattr(item, "detail")),
        )

    @router.get("/legacy-baseline/preview", response_model=LegacyInventoryBaselinePreviewOut)
    def get_legacy_baseline_preview(
        service: InventoryV2Service = Depends(get_service),
    ) -> LegacyInventoryBaselinePreviewOut:
        preview = service.legacy_baseline_preview()
        return LegacyInventoryBaselinePreviewOut(
            source_present=preview.source_present,
            source_hash=preview.source_hash,
            shadow_enabled=preview.shadow_enabled,
            items=[baseline_item_out(item) for item in preview.items],
            assessed_at=preview.assessed_at,
        )

    @router.get("/shadow-conflicts", response_model=list[LegacyInventoryShadowConflictOut])
    def list_legacy_shadow_conflicts(
        service: InventoryV2Service = Depends(get_service),
    ) -> list[LegacyInventoryShadowConflictOut]:
        return [
            LegacyInventoryShadowConflictOut(
                id=item.id,
                variant_id=item.variant_id,
                product_id=item.product_id,
                sku=item.sku,
                product_name=item.product_name,
                variant_name=item.variant_name,
                status=item.status,
                detail=item.detail,
                detected_at=item.detected_at,
            )
            for item in service.list_legacy_shadow_conflicts()
        ]

    @router.get("/alerts", response_model=list[InventoryAlertOut])
    def list_alerts(repo: InventoryRepository = Depends(get_repo)) -> list[InventoryAlertOut]:
        return [InventoryAlertOut.model_validate(a) for a in repo.list_open_alerts()]

    router.add_api_route(
        "/variants/{variant_id}/policy", _variant_policy_endpoint(get_service), methods=["GET"],
        response_model=VariantPolicyOut,
    )

    @router.get("/variants/{variant_id}/stock", response_model=list[StockOut])
    def get_variant_stock(
        variant_id: uuid.UUID, repo: InventoryRepository = Depends(get_repo)
    ) -> list[StockOut]:
        out: list[StockOut] = []
        for location in repo.list_locations():
            stock = repo.get_stock(variant_id, location.id)
            if stock is not None:
                out.append(StockOut.model_validate(stock))
        return out

    @router.get("/variants/{variant_id}/movements", response_model=list[MovementOut])
    def get_variant_movements(
        variant_id: uuid.UUID,
        location_code: str = "MAIN",
        repo: InventoryRepository = Depends(get_repo),
    ) -> list[MovementOut]:
        location = repo.get_location_by_code(location_code)
        if location is None:
            return []
        return [MovementOut.model_validate(m) for m in repo.list_movements(variant_id, location.id)]

    @write_router.post(
        "/movements", response_model=MovementResultOut, status_code=status.HTTP_201_CREATED
    )
    def record_movement(
        body: MovementCreateRequest, service: InventoryV2Service = Depends(get_service)
    ) -> MovementResultOut:
        _require_legacy_write(service)
        try:
            result = service.record_movement(
                variant_id=body.variant_id,
                delta=body.delta,
                reason=body.reason,
                source=body.source,
                idempotency_key=body.idempotency_key,
                location_code=body.location_code,
                external_reference=body.external_reference,
                note=body.note,
            )
        except NegativeStockError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        return MovementResultOut(
            movement=MovementOut.model_validate(result.movement),
            alert_opened=result.alert_opened.id if result.alert_opened is not None else None,
        )

    @write_router.post("/legacy-baseline/apply", response_model=LegacyInventoryBaselineApplyOut)
    def apply_legacy_baseline(
        body: LegacyInventoryBaselineApplyRequest,
        service: InventoryV2Service = Depends(get_service),
    ) -> LegacyInventoryBaselineApplyOut:
        _require_legacy_write(service)
        try:
            result = service.apply_legacy_baseline(
                expected_source_hash=body.expected_source_hash
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        return LegacyInventoryBaselineApplyOut(
            applied_skus=result.applied_skus,
            blocked_items=[baseline_item_out(item) for item in result.blocked_items],
        )

    @write_router.put("/variants/{variant_id}/thresholds", response_model=StockOut)
    def set_thresholds(
        variant_id: uuid.UUID,
        body: ThresholdUpdateRequest,
        service: InventoryV2Service = Depends(get_service),
    ) -> StockOut:
        try:
            stock = service.update_thresholds(
                variant_id=variant_id,
                location_code=body.location_code,
                reorder_point=body.reorder_point,
                target_stock=body.target_stock,
                default_reprint_qty=body.default_reprint_qty,
                automatic_reorder_point=body.automatic_reorder_point,
                reorder_mode=body.reorder_mode,
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
        return StockOut.model_validate(stock)

    @write_router.post("/reconcile", response_model=ReconcileResponse)
    def reconcile(
        body: ReconcileRequest, service: InventoryV2Service = Depends(get_service)
    ) -> ReconcileResponse:
        _require_legacy_write(service)
        drift = service.reconcile_variant_stock(
            body.variant_id,
            sevdesk_on_hand=body.sevdesk_on_hand,
            location_code=body.location_code,
        )
        return ReconcileResponse(drift_detected=drift)

    @write_router.post("/alerts/{alert_id}/resolve", response_model=InventoryAlertOut)
    def resolve_alert(
        alert_id: uuid.UUID, repo: InventoryRepository = Depends(get_repo)
    ) -> InventoryAlertOut:
        try:
            alert = repo.resolve_alert(alert_id)
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        return InventoryAlertOut.model_validate(alert)

    router.include_router(write_router, dependencies=[Depends(require_edit_enabled)])
    return router


def _variant_policy_endpoint(get_service: InventoryServiceDependency) -> Callable[..., VariantPolicyOut]:
    def get_variant_policy(
        variant_id: uuid.UUID, service: InventoryV2Service = Depends(get_service)
    ) -> VariantPolicyOut:
        policy = service.variant_policy(variant_id)
        if policy is None:
            raise HTTPException(status_code=404, detail="Lagerausgabe nicht gefunden")
        return VariantPolicyOut.model_validate(policy)

    return get_variant_policy


def _require_legacy_write(service: InventoryV2Service) -> None:
    if service.internal_inventory_active():
        raise HTTPException(status_code=409, detail="Interne Lagerführung erfordert eine geprüfte Buchung.")
