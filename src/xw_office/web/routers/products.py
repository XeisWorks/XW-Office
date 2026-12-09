"""Product Hub Read API (PR07): stable read-only endpoints for XW-Office Desktop
and a future WebUI.

Auth is applied where this router is *included* (``web/app.py``), not here — this
module only defines routes and stays independent of the app-level bootstrap-token
wiring, matching this project's existing ``create_app(settings)`` factory style.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Generator
from typing import Any, Literal, cast

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import Response
from pydantic import BaseModel

from xw_office.models.product_hub import Product
from xw_office.repositories.product_hub import (
    OptimisticLockError,
    ProductFilter,
    ProductHubRepository,
    normalize_sku,
)
from xw_office.repositories.product_hub_drafts import ProductDraftRepository
from xw_office.services.product_hub.catalog_list import build_parent_product_summaries
from xw_office.services.product_hub.provider_links import provider_links
from xw_office.services.product_hub.content_generation import (
    ContentGenerationError,
    ContentGenerationService,
    ContentProvider,
    ProductContentContext,
)
from xw_office.services.product_hub.editing import EditingService, UnknownFieldError
from xw_office.services.product_hub.onboarding import ProductOnboardingService
from xw_office.services.product_hub.onboarding_queue import OnboardingQueue
from xw_office.services.product_hub.draft_submission import DraftSubmissionService
from xw_office.services.product_hub.onedrive_assets import OneDriveAssetService
from xw_office.services.product_hub.asset_jobs import ProductAssetJobService
from xw_office.services.product_hub.readiness import (
    build_readiness_summary,
    evaluate_product_readiness,
)
from xw_office.web.schemas.products import (
    AssetUpdateRequest,
    AuditLogOut,
    BulletPointsUpdateRequest,
    ChannelMappingOut,
    ProviderLinksOut,
    ContentDraftApplyRequest,
    ContentGenerateResponse,
    DesktopProductSnapshotV1,
    DesktopProductSnapshotsRequest,
    DesktopVariantSnapshotV1,
    EditionCreateRequest,
    EditionOut,
    IdentifierAddRequest,
    IdentifierOut,
    ImprovementCreateRequest,
    ImprovementUpdateRequest,
    Page,
    ParentProductListItem,
    PriceOut,
    PriceSetRequest,
    PrintRuleOut,
    PrintRuleUpsertRequest,
    ProductAssetOut,
    ProductAssetJobOut,
    ProductDetail,
    ProductDraftCreateRequest,
    DraftSalesRequest, DraftSubmitRequest, DraftSubmissionOut,
    ProductDraftCopyRequest,
    ProductDraftOptionCreateRequest,
    ProductDraftOptionOut,
    ProductDraftOut,
    ProductDraftUpdateRequest,
    ProductDraftTemplateOut,
    ProductDraftVariantCreateRequest,
    ProductDraftVariantOut,
    ProductImprovementOut,
    ProductOnboardingOptionsOut,
    ProductOnboardingRequest,
    QueuedOnboardingResultOut,
    OnboardingRetryRequest,
    OneDriveAssetAttachRequest,
    OneDriveBrowseItemOut,
    SamplePageJobRequest,
    ProductReadinessOut,
    ProductSkuRenameRequest,
    ProductUpdateRequest,
    ProductVariantOut,
    ReadinessSummaryOut,
    SevdeskCategoryOut,
    SevdeskPartMappingRequest,
    SkuAvailabilityOut,
    TagAddRequest,
    TagOut,
    VariantOnboardingRequest,
    VariantUpdateRequest,
)

RepoDependency = Callable[[], Generator[ProductHubRepository, None, None]]
EditingDependency = Callable[[], EditingService]
EditGateDependency = Callable[[], None]
ContentGenerationDependency = Callable[[], ContentGenerationService]
OnboardingDependency = Callable[[], ProductOnboardingService]
DraftDependency = Callable[[], Generator[ProductDraftRepository, None, None]]
OneDriveAssetDependency = Callable[[], OneDriveAssetService]
AssetJobDependency = Callable[[], ProductAssetJobService]

DRAFT_TEMPLATES: dict[str, tuple[str, dict[str, object]]] = {
    "mnozil-single": ("Mnozil-Einzeltitel", {"product_type": "physical", "music_attributes": {"series": "Mnozil"}}),
    "musicheroes-booklet": ("MusikHeroes-Heft", {"product_type": "physical", "music_attributes": {"series": "MusikHeroes"}}),
    "additional-part": ("Zusatzstimme", {"product_type": "physical", "music_attributes": {"kind": "Zusatzstimme"}}),
}


def build_products_router(
    get_repo: RepoDependency,
    get_editing: EditingDependency,
    require_edit_enabled: EditGateDependency,
    get_content_generation: ContentGenerationDependency,
    get_onboarding: OnboardingDependency,
    get_drafts: DraftDependency,
    get_onedrive_assets: OneDriveAssetDependency,
    get_asset_jobs: AssetJobDependency,
    get_onboarding_queue: Callable[[], OnboardingQueue],
    get_draft_submission: Callable[[], DraftSubmissionService],
    wix_read: Callable[[str], dict[str, Any] | None] | None = None,
) -> APIRouter:
    """Build the products router, parameterized by a repo + editing-service dependency.

    Mirrors ``create_app(settings)``'s own injection style so tests can pass a
    SQLite-backed repo and Railway gets one bound to the real Postgres session.

    Mutating PATCH/POST/PUT/DELETE routes are registered on ``write_router`` and only
    mounted with ``require_edit_enabled`` applied. Read-only POST batches stay on the
    authenticated read router; the edit gate is a separate kill switch for the write
    API (``ContentWebSettings.product_hub_edit_enabled``, defaults to off).
    """
    router = APIRouter(prefix="/api/v1", tags=["product-hub"])
    write_router = APIRouter()

    def _get_product_or_404(repo: ProductHubRepository, product_id: uuid.UUID) -> Product:
        product = repo.get_product(product_id)
        if product is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
        return product

    def _has_wix_mapping(repo: ProductHubRepository, product_id: uuid.UUID) -> bool:
        if any(m.channel == "wix" for m in repo.list_channel_mappings(
            entity_type="product", internal_entity_id=product_id
        )):
            return True
        return any(
            m.channel == "wix" for variant in repo.list_variants(product_id)
            for m in repo.list_channel_mappings(entity_type="variant", internal_entity_id=variant.id)
        )

    def _require_internal_edit(repo: ProductHubRepository, product_id: uuid.UUID) -> None:
        if _has_wix_mapping(repo, product_id):
            raise HTTPException(status_code=409, detail="Wix-Shopfelder bitte im Wix-Editor mit Vorschau bearbeiten.")

    def _conflict(current: object, out_schema: type[BaseModel]) -> HTTPException:
        """409 body carries the current server state, per the build plan's
        "Konflikt -> HTTP 409 mit aktuellem Serverstand" — the client can show a diff
        or just overwrite its local copy instead of blindly retrying."""
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=jsonable_encoder(out_schema.model_validate(current)),
        )

    def _draft_out(repo: ProductDraftRepository, draft: object) -> ProductDraftOut:
        output = ProductDraftOut.model_validate(draft)
        options = cast(list[object], repo.list_options(output.id))
        variants = cast(list[object], repo.list_variants(output.id))
        return output.model_copy(update={
            "options": [ProductDraftOptionOut.model_validate(item) for item in options],
            "variants": [ProductDraftVariantOut.model_validate(item) for item in variants],
        })

    @router.get("/product-drafts/sku-availability", response_model=SkuAvailabilityOut)
    def draft_sku_availability(
        sku: str = Query(min_length=1, max_length=80),
        drafts: ProductDraftRepository = Depends(get_drafts),
    ) -> SkuAvailabilityOut:
        return SkuAvailabilityOut(sku=sku.strip().upper(), available=drafts.sku_available(sku))

    @router.get("/product-drafts/templates", response_model=list[ProductDraftTemplateOut])
    def list_product_draft_templates() -> list[ProductDraftTemplateOut]:
        return [ProductDraftTemplateOut(code=code, name=name, data=data) for code, (name, data) in DRAFT_TEMPLATES.items()]

    @router.get("/product-drafts", response_model=list[ProductDraftOut])
    def list_product_drafts(drafts: ProductDraftRepository = Depends(get_drafts)) -> list[ProductDraftOut]:
        return [_draft_out(drafts, draft) for draft in drafts.list()]

    @write_router.put("/product-drafts/{draft_id}/sales", response_model=ProductDraftOut)
    def replace_draft_sales(draft_id: uuid.UUID, body: DraftSalesRequest,
                            drafts: ProductDraftRepository = Depends(get_drafts)) -> ProductDraftOut:
        try:
            return _draft_out(drafts, drafts.replace_sales(draft_id, **body.model_dump()))
        except OptimisticLockError:
            current = drafts.get(draft_id)
            if current is None:
                raise HTTPException(status_code=404, detail="Draft not found") from None
            raise HTTPException(status_code=409, detail=jsonable_encoder(_draft_out(drafts, current))) from None
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @write_router.post("/product-drafts/{draft_id}/submit", response_model=DraftSubmissionOut, status_code=202)
    def submit_product_draft(draft_id: uuid.UUID, body: DraftSubmitRequest,
                             service: DraftSubmissionService = Depends(get_draft_submission)) -> DraftSubmissionOut:
        try:
            return DraftSubmissionOut.model_validate(service.submit(draft_id, expected_row_version=body.expected_row_version,
                default_variant_id=body.default_variant_id))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, OptimisticLockError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @router.get("/product-drafts/{draft_id}", response_model=ProductDraftOut)
    def get_product_draft(
        draft_id: uuid.UUID, drafts: ProductDraftRepository = Depends(get_drafts)
    ) -> ProductDraftOut:
        draft = drafts.get(draft_id)
        if draft is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Draft not found")
        return _draft_out(drafts, draft)

    @write_router.post("/product-drafts", response_model=ProductDraftOut, status_code=status.HTTP_201_CREATED)
    def create_product_draft(
        body: ProductDraftCreateRequest, drafts: ProductDraftRepository = Depends(get_drafts)
    ) -> ProductDraftOut:
        values = body.model_dump()
        template = values.get("template_code", "")
        template = {"musicheroes": "musicheroes-booklet"}.get(template, template)
        values["template_code"] = template
        if template and template not in DRAFT_TEMPLATES:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unknown draft template")
        if template:
            values["data"] = {**DRAFT_TEMPLATES[template][1], **values["data"]}
        return _draft_out(drafts, drafts.create(**values))

    @write_router.post("/products/{product_id}/copy-draft", response_model=ProductDraftOut,
                       status_code=status.HTTP_201_CREATED)
    def copy_product_to_draft(product_id: uuid.UUID, body: ProductDraftCopyRequest,
                              drafts: ProductDraftRepository = Depends(get_drafts)) -> ProductDraftOut:
        try:
            return _draft_out(drafts, drafts.create_from_product(product_id, **body.model_dump()))
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @write_router.patch("/product-drafts/{draft_id}", response_model=ProductDraftOut)
    def patch_product_draft(
        draft_id: uuid.UUID, body: ProductDraftUpdateRequest,
        drafts: ProductDraftRepository = Depends(get_drafts),
    ) -> ProductDraftOut:
        changes = body.model_dump(exclude={"expected_row_version"}, exclude_unset=True)
        try:
            return _draft_out(drafts, drafts.update(
                draft_id, expected_row_version=body.expected_row_version, **changes
            ))
        except OptimisticLockError:
            current = drafts.get(draft_id)
            if current is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Draft not found") from None
            raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                                detail=jsonable_encoder(_draft_out(drafts, current))) from None
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    @write_router.post("/product-drafts/{draft_id}/options", response_model=ProductDraftOptionOut,
                       status_code=status.HTTP_201_CREATED)
    def add_product_draft_option(
        draft_id: uuid.UUID, body: ProductDraftOptionCreateRequest,
        drafts: ProductDraftRepository = Depends(get_drafts),
    ) -> ProductDraftOptionOut:
        try:
            return ProductDraftOptionOut.model_validate(drafts.add_option(draft_id, **body.model_dump()))
        except OptimisticLockError:
            current = drafts.get(draft_id)
            if current is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Draft not found") from None
            raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                                detail=jsonable_encoder(_draft_out(drafts, current))) from None
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    @write_router.post("/product-drafts/{draft_id}/variants", response_model=ProductDraftVariantOut,
                       status_code=status.HTTP_201_CREATED)
    def add_product_draft_variant(
        draft_id: uuid.UUID, body: ProductDraftVariantCreateRequest,
        drafts: ProductDraftRepository = Depends(get_drafts),
    ) -> ProductDraftVariantOut:
        try:
            return ProductDraftVariantOut.model_validate(drafts.add_variant(draft_id, **body.model_dump()))
        except OptimisticLockError:
            current = drafts.get(draft_id)
            if current is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Draft not found") from None
            raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                                detail=jsonable_encoder(_draft_out(drafts, current))) from None
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    @router.get("/products", response_model=Page[ParentProductListItem])
    def list_products(
        search: str | None = Query(default=None),
        product_status: str | None = Query(default=None, alias="status"),
        active: bool | None = Query(default=None),
        family_id: uuid.UUID | None = Query(default=None),
        catalog_scope: Literal["wix_linked", "historical", "unlinked", "internal_audit"] = Query(default="internal_audit"),
        limit: int = Query(default=50, ge=1, le=2000),
        offset: int = Query(default=0, ge=0),
        repo: ProductHubRepository = Depends(get_repo),
    ) -> Page[ParentProductListItem]:
        """One row per fachliches Parent-Produkt (curated grouping already merges
        format/ensemble/scoring variants into one Product with several
        ProductVariant rows — see ``services/product_hub/catalog_list.py``); each row
        carries its variants' aggregated price/stock/channel state plus the full
        variant list for the WebUI's expandable sub-table."""
        base_filters = ProductFilter(
            status=product_status, active=active, family_id=family_id, search=search, catalog_scope=catalog_scope
        )
        total = repo.count_products(base_filters)
        page_filters = ProductFilter(
            status=product_status,
            active=active,
            family_id=family_id,
            search=search,
            catalog_scope=catalog_scope,
            limit=limit,
            offset=offset,
        )
        summaries = build_parent_product_summaries(repo, repo.list_products(page_filters), active_catalog_only=catalog_scope == "wix_linked")
        items = [ParentProductListItem.model_validate(s) for s in summaries]
        return Page(items=items, total=total, limit=limit, offset=offset)

    @write_router.get(
        "/product-onboarding/options", response_model=ProductOnboardingOptionsOut
    )
    def product_onboarding_options(
        onboarding: ProductOnboardingService = Depends(get_onboarding),
    ) -> ProductOnboardingOptionsOut:
        try:
            categories = onboarding.list_sevdesk_categories()
        except RuntimeError as exc:
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
        return ProductOnboardingOptionsOut(
            sevdesk_categories=[SevdeskCategoryOut(**item) for item in categories]
        )

    @write_router.post("/onboarding-jobs", response_model=QueuedOnboardingResultOut, status_code=202)
    def enqueue_product_onboarding(body: ProductOnboardingRequest,
                                   queue: OnboardingQueue = Depends(get_onboarding_queue)) -> QueuedOnboardingResultOut:
        try:
            return QueuedOnboardingResultOut.model_validate(queue.submit(**body.model_dump()))
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @write_router.post("/products/{product_id}/variant-onboarding-jobs",
                       response_model=QueuedOnboardingResultOut, status_code=202)
    def enqueue_variant_onboarding(product_id: uuid.UUID, body: VariantOnboardingRequest,
                                   queue: OnboardingQueue = Depends(get_onboarding_queue)) -> QueuedOnboardingResultOut:
        try:
            return QueuedOnboardingResultOut.model_validate(queue.submit(product_id=product_id, **body.model_dump()))
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @router.get("/onboarding-jobs/{event_id}", response_model=QueuedOnboardingResultOut)
    def onboarding_job_status(event_id: uuid.UUID,
                              queue: OnboardingQueue = Depends(get_onboarding_queue)) -> QueuedOnboardingResultOut:
        try:
            return QueuedOnboardingResultOut.model_validate(queue.status(event_id))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Onboarding operation not found") from exc

    @router.get("/onboarding-jobs", response_model=list[QueuedOnboardingResultOut])
    def recent_onboarding_jobs(queue: OnboardingQueue = Depends(get_onboarding_queue)) -> list[QueuedOnboardingResultOut]:
        return [QueuedOnboardingResultOut.model_validate(item) for item in queue.recent()]

    @write_router.post("/onboarding-jobs/{event_id}/retry", response_model=QueuedOnboardingResultOut, status_code=202)
    def retry_onboarding_job(event_id: uuid.UUID, body: OnboardingRetryRequest, queue: OnboardingQueue = Depends(get_onboarding_queue)) -> QueuedOnboardingResultOut:
        try:
            return QueuedOnboardingResultOut.model_validate(queue.retry_reviewed(event_id))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Onboarding operation not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    # Keep explicit retirement responses for cached older PWA bundles.
    @write_router.post("/product-onboarding")
    def retired_product_onboarding() -> None:
        raise HTTPException(status_code=409, detail="Bitte Product Hub aktualisieren: Anlage erfolgt nur noch über dauerhafte Aufträge.")

    @write_router.post("/products/{product_id}/variant-onboarding")
    def retired_variant_onboarding(product_id: uuid.UUID) -> None:
        raise HTTPException(status_code=409, detail="Bitte Product Hub aktualisieren: Anlage erfolgt nur noch über dauerhafte Aufträge.")

    @router.get("/products/by-sku/{sku}", response_model=ProductDetail)
    def get_product_by_sku(
        sku: str, repo: ProductHubRepository = Depends(get_repo)
    ) -> ProductDetail:
        product = repo.get_product_by_sku(sku)
        if product is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
        return ProductDetail.model_validate(product)

    @router.get("/products/{product_id}", response_model=ProductDetail)
    def get_product(
        product_id: uuid.UUID, repo: ProductHubRepository = Depends(get_repo)
    ) -> ProductDetail:
        return ProductDetail.model_validate(_get_product_or_404(repo, product_id))

    @write_router.patch("/products/{product_id}", response_model=ProductDetail)
    def patch_product(
        product_id: uuid.UUID,
        body: ProductUpdateRequest,
        repo: ProductHubRepository = Depends(get_repo),
        editing: EditingService = Depends(get_editing),
    ) -> ProductDetail:
        _get_product_or_404(repo, product_id)
        changes = body.model_dump(exclude={"expected_row_version"}, exclude_unset=True)
        if set(changes) & {"name", "description", "active", "product_type", "brand_name"}:
            _require_internal_edit(repo, product_id)
        try:
            updated = editing.update_product(
                product_id, expected_row_version=body.expected_row_version, changes=changes
            )
        except OptimisticLockError:
            raise _conflict(_get_product_or_404(repo, product_id), ProductDetail) from None
        except UnknownFieldError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return ProductDetail.model_validate(updated)

    @write_router.post("/products/{product_id}/rename-sku", response_model=ProductDetail)
    def rename_product_sku(
        product_id: uuid.UUID,
        body: ProductSkuRenameRequest,
        repo: ProductHubRepository = Depends(get_repo),
        editing: EditingService = Depends(get_editing),
    ) -> ProductDetail:
        _get_product_or_404(repo, product_id)
        _require_internal_edit(repo, product_id)
        try:
            updated = editing.rename_product_sku(
                product_id, expected_row_version=body.expected_row_version, sku=body.sku
            )
        except OptimisticLockError:
            raise _conflict(_get_product_or_404(repo, product_id), ProductDetail) from None
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return ProductDetail.model_validate(updated)

    @write_router.post(
        "/products/{product_id}/generate-content", response_model=ContentGenerateResponse
    )
    def generate_product_content(
        product_id: uuid.UUID,
        repo: ProductHubRepository = Depends(get_repo),
        content_generation: ContentGenerationService = Depends(get_content_generation),
        provider: ContentProvider = "openai",
    ) -> ContentGenerateResponse:
        product = _get_product_or_404(repo, product_id)
        raw_music_attributes = (
            product.attributes.get("music_attributes") if product.attributes else None
        )
        music_attributes = (
            {str(k): str(v) for k, v in raw_music_attributes.items() if v}
            if isinstance(raw_music_attributes, dict)
            else {}
        )
        context = ProductContentContext(
            name=product.name,
            category=product.category,
            brand_name=product.brand_name,
            product_type=product.product_type,
            existing_description=product.description,
            music_attributes=music_attributes,
        )
        try:
            generated = content_generation.generate(context, provider=provider)
        except ContentGenerationError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
            ) from exc
        return ContentGenerateResponse(
            description=generated.description, bullet_points=generated.bullet_points,
            provider=generated.provider, model=generated.model, base_row_version=product.row_version
        )

    @write_router.put("/products/{product_id}/content-draft", response_model=ProductDetail)
    def apply_product_content(
        product_id: uuid.UUID,
        body: ContentDraftApplyRequest,
        repo: ProductHubRepository = Depends(get_repo),
        editing: EditingService = Depends(get_editing),
    ) -> ProductDetail:
        _get_product_or_404(repo, product_id)
        _require_internal_edit(repo, product_id)
        try:
            updated = editing.apply_content_draft(
                product_id, expected_row_version=body.expected_row_version,
                description=body.description, bullet_points=body.bullet_points,
            )
        except OptimisticLockError:
            raise _conflict(_get_product_or_404(repo, product_id), ProductDetail) from None
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return ProductDetail.model_validate(updated)

    @write_router.put("/products/{product_id}/bullet-points", response_model=ProductDetail)
    def put_product_bullet_points(
        product_id: uuid.UUID,
        body: BulletPointsUpdateRequest,
        repo: ProductHubRepository = Depends(get_repo),
        editing: EditingService = Depends(get_editing),
    ) -> ProductDetail:
        _get_product_or_404(repo, product_id)
        try:
            updated = editing.set_bullet_points(
                product_id,
                bullet_points=body.bullet_points,
                expected_row_version=body.expected_row_version,
            )
        except OptimisticLockError:
            raise _conflict(_get_product_or_404(repo, product_id), ProductDetail) from None
        return ProductDetail.model_validate(updated)

    @router.get("/products/{product_id}/variants", response_model=list[ProductVariantOut])
    def get_product_variants(
        product_id: uuid.UUID, repo: ProductHubRepository = Depends(get_repo)
    ) -> list[ProductVariantOut]:
        _get_product_or_404(repo, product_id)
        return [ProductVariantOut.model_validate(v) for v in repo.list_variants(product_id)]

    def _desktop_snapshots(
        products: list[Product], repo: ProductHubRepository
    ) -> dict[uuid.UUID, DesktopProductSnapshotV1]:
        """Build snapshots for many products with bounded repository reads."""
        products_by_id = {product.id: product for product in products}
        product_ids = list(products_by_id)
        variants = repo.list_variants_for_products(product_ids)
        variant_ids = [variant.id for variant in variants]
        prices_by_variant: dict[uuid.UUID, list[PriceOut]] = {}
        for price in repo.list_prices_for_variants(variant_ids):
            prices_by_variant.setdefault(price.variant_id, []).append(PriceOut.model_validate(price))
        rules_by_variant = {
            rule.variant_id: PrintRuleOut.model_validate(rule)
            for rule in repo.list_print_rules_for_variants(variant_ids)
        }
        variants_by_product: dict[uuid.UUID, list[DesktopVariantSnapshotV1]] = {}
        for variant in variants:
            variants_by_product.setdefault(variant.product_id, []).append(
                DesktopVariantSnapshotV1(
                    **ProductVariantOut.model_validate(variant).model_dump(),
                    prices=prices_by_variant.get(variant.id, []),
                    print_rule=rules_by_variant.get(variant.id),
                )
            )
        assets_by_product: dict[uuid.UUID, list[ProductAssetOut]] = {}
        for asset in repo.list_assets_for_products(product_ids):
            assets_by_product.setdefault(asset.product_id, []).append(ProductAssetOut.model_validate(asset))
        return {
            product_id: DesktopProductSnapshotV1(
                product=ProductDetail.model_validate(product),
                variants=variants_by_product.get(product_id, []),
                assets=assets_by_product.get(product_id, []),
            )
            for product_id, product in products_by_id.items()
        }

    def _desktop_snapshot(product: Product, repo: ProductHubRepository) -> DesktopProductSnapshotV1:
        """Versioned, authenticated read contract for desktop print consumers."""
        return _desktop_snapshots([product], repo)[product.id]

    @router.post(
        "/desktop/products/snapshots/batch",
        response_model=dict[str, DesktopProductSnapshotV1],
    )
    def get_desktop_product_snapshots_by_sku(
        body: DesktopProductSnapshotsRequest,
        repo: ProductHubRepository = Depends(get_repo),
    ) -> dict[str, DesktopProductSnapshotV1]:
        resolved = repo.resolve_skus(body.skus)
        products = list({item.product.id: item.product for item in resolved.values()}.values())
        snapshots = _desktop_snapshots(products, repo)
        result: dict[str, DesktopProductSnapshotV1] = {}
        for raw_sku in body.skus:
            sku = normalize_sku(raw_sku)
            item = resolved.get(sku)
            if item is not None and item.product.id in snapshots:
                result[sku] = snapshots[item.product.id]
        return result

    @router.get("/desktop/products/by-sku/{sku}/snapshot", response_model=DesktopProductSnapshotV1)
    def get_desktop_product_snapshot_by_sku(
        sku: str, repo: ProductHubRepository = Depends(get_repo)
    ) -> DesktopProductSnapshotV1:
        resolved = repo.resolve_sku(sku)
        if resolved is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
        return _desktop_snapshot(resolved.product, repo)

    @router.get("/desktop/products/{product_id}/snapshot", response_model=DesktopProductSnapshotV1)
    def get_desktop_product_snapshot(
        product_id: uuid.UUID, repo: ProductHubRepository = Depends(get_repo)
    ) -> DesktopProductSnapshotV1:
        return _desktop_snapshot(_get_product_or_404(repo, product_id), repo)

    @write_router.patch(
        "/products/{product_id}/variants/{variant_id}", response_model=ProductVariantOut
    )
    def patch_product_variant(
        product_id: uuid.UUID,
        variant_id: uuid.UUID,
        body: VariantUpdateRequest,
        repo: ProductHubRepository = Depends(get_repo),
        editing: EditingService = Depends(get_editing),
    ) -> ProductVariantOut:
        _get_product_or_404(repo, product_id)
        changes = body.model_dump(exclude={"expected_row_version"}, exclude_unset=True)
        if set(changes) & {"name", "active", "weight_grams"}:
            _require_internal_edit(repo, product_id)
        try:
            updated = editing.update_variant(
                variant_id, expected_row_version=body.expected_row_version, changes=changes
            )
        except OptimisticLockError:
            current = repo.get_variant(variant_id)
            if current is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND, detail="Variant not found"
                ) from None
            raise _conflict(current, ProductVariantOut) from None
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except UnknownFieldError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return ProductVariantOut.model_validate(updated)

    @write_router.put(
        "/products/{product_id}/variants/{variant_id}/channels/sevdesk",
        response_model=ChannelMappingOut,
    )
    def assign_variant_sevdesk_part(
        product_id: uuid.UUID,
        variant_id: uuid.UUID,
        body: SevdeskPartMappingRequest,
        repo: ProductHubRepository = Depends(get_repo),
    ) -> ChannelMappingOut:
        _get_product_or_404(repo, product_id)
        try:
            mapping = repo.assign_sevdesk_part_to_variant(
                product_id=product_id, variant_id=variant_id, part_id=body.part_id
            )
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        return ChannelMappingOut.model_validate(mapping)

    @write_router.delete(
        "/products/{product_id}/variants/{variant_id}/channels/sevdesk",
        status_code=status.HTTP_204_NO_CONTENT,
    )
    def remove_variant_sevdesk_part(
        product_id: uuid.UUID,
        variant_id: uuid.UUID,
        repo: ProductHubRepository = Depends(get_repo),
    ) -> None:
        _get_product_or_404(repo, product_id)
        try:
            repo.remove_sevdesk_part_from_variant(product_id=product_id, variant_id=variant_id)
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    @router.get(
        "/products/{product_id}/variants/{variant_id}/prices", response_model=list[PriceOut]
    )
    def get_variant_prices(
        product_id: uuid.UUID, variant_id: uuid.UUID, repo: ProductHubRepository = Depends(get_repo)
    ) -> list[PriceOut]:
        _get_product_or_404(repo, product_id)
        return [PriceOut.model_validate(p) for p in repo.list_prices(variant_id)]

    @write_router.post(
        "/products/{product_id}/variants/{variant_id}/prices",
        response_model=PriceOut,
        status_code=status.HTTP_201_CREATED,
    )
    def set_variant_price(
        product_id: uuid.UUID,
        variant_id: uuid.UUID,
        body: PriceSetRequest,
        repo: ProductHubRepository = Depends(get_repo),
        editing: EditingService = Depends(get_editing),
    ) -> PriceOut:
        _get_product_or_404(repo, product_id)
        if body.price_list_code == "RETAIL_EUR":
            _require_internal_edit(repo, product_id)
        try:
            price = editing.set_price(
                variant_id,
                price_list_code=body.price_list_code,
                currency=body.currency,
                net_amount=body.net_amount,
                gross_amount=body.gross_amount,
                tax_rate=body.tax_rate,
            )
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        return PriceOut.model_validate(price)

    @router.get(
        "/products/{product_id}/variants/{variant_id}/print-rule",
        response_model=PrintRuleOut,
    )
    def get_variant_print_rule(
        product_id: uuid.UUID, variant_id: uuid.UUID, repo: ProductHubRepository = Depends(get_repo)
    ) -> PrintRuleOut:
        _get_product_or_404(repo, product_id)
        rule = repo.get_print_rule(variant_id)
        if rule is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Print rule not set")
        return PrintRuleOut.model_validate(rule)

    @write_router.put(
        "/products/{product_id}/variants/{variant_id}/print-rule",
        response_model=PrintRuleOut,
    )
    def upsert_variant_print_rule(
        product_id: uuid.UUID,
        variant_id: uuid.UUID,
        body: PrintRuleUpsertRequest,
        repo: ProductHubRepository = Depends(get_repo),
        editing: EditingService = Depends(get_editing),
    ) -> PrintRuleOut:
        _get_product_or_404(repo, product_id)
        changes = body.model_dump(exclude={"expected_row_version"}, exclude_unset=True)
        try:
            updated = editing.upsert_print_rule(
                variant_id, expected_row_version=body.expected_row_version, changes=changes
            )
        except OptimisticLockError:
            current = repo.get_print_rule(variant_id)
            if current is None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Print rule was removed concurrently",
                ) from None
            raise _conflict(current, PrintRuleOut) from None
        except UnknownFieldError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return PrintRuleOut.model_validate(updated)

    @router.get("/products/{product_id}/assets", response_model=list[ProductAssetOut])
    def get_product_assets(
        product_id: uuid.UUID, repo: ProductHubRepository = Depends(get_repo)
    ) -> list[ProductAssetOut]:
        _get_product_or_404(repo, product_id)
        return [ProductAssetOut.model_validate(a) for a in repo.list_assets(product_id)]

    @router.get("/onedrive/children", response_model=list[OneDriveBrowseItemOut])
    def list_onedrive_children(
        item_id: str | None = Query(default=None, min_length=1, max_length=300),
        assets: OneDriveAssetService = Depends(get_onedrive_assets),
    ) -> list[OneDriveBrowseItemOut]:
        """Browse the approved OneDrive root without issuing public file URLs."""
        try:
            return [OneDriveBrowseItemOut.model_validate(item) for item in assets.list_children(item_id)]
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    @router.get("/products/{product_id}/asset-jobs/{job_id}", response_model=ProductAssetJobOut)
    def get_product_asset_job(
        product_id: uuid.UUID, job_id: uuid.UUID, jobs: ProductAssetJobService = Depends(get_asset_jobs)
    ) -> ProductAssetJobOut:
        job = jobs.get(job_id)
        if job is None or job.product_id != product_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset job not found")
        return ProductAssetJobOut.model_validate(job)

    @router.get("/products/{product_id}/assets/{asset_id}/preview")
    def get_sample_page_preview(
        product_id: uuid.UUID, asset_id: uuid.UUID,
        jobs: ProductAssetJobService = Depends(get_asset_jobs),
    ) -> Response:
        try:
            content, mime_type = jobs.read_preview(product_id=product_id, asset_id=asset_id)
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
        return Response(content=content, media_type=mime_type, headers={"Cache-Control": "private, no-store"})

    @write_router.post("/products/{product_id}/asset-jobs/sample-pages", response_model=ProductAssetJobOut,
                       status_code=status.HTTP_202_ACCEPTED)
    def enqueue_sample_page_job(
        product_id: uuid.UUID, body: SamplePageJobRequest,
        jobs: ProductAssetJobService = Depends(get_asset_jobs),
    ) -> ProductAssetJobOut:
        try:
            return ProductAssetJobOut.model_validate(jobs.enqueue(product_id=product_id, **body.model_dump()))
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @write_router.patch("/products/{product_id}/assets/{asset_id}", response_model=ProductAssetOut)
    def patch_product_asset(
        product_id: uuid.UUID,
        asset_id: uuid.UUID,
        body: AssetUpdateRequest,
        repo: ProductHubRepository = Depends(get_repo),
        editing: EditingService = Depends(get_editing),
    ) -> ProductAssetOut:
        _get_product_or_404(repo, product_id)
        asset = repo.get_asset(asset_id)
        if asset is None or asset.product_id != product_id:
            raise HTTPException(status_code=404, detail="Asset not found")
        changes = body.model_dump(exclude={"expected_row_version"}, exclude_unset=True)
        try:
            updated = editing.update_asset(
                asset_id, expected_row_version=body.expected_row_version, changes=changes
            )
        except OptimisticLockError:
            current = repo.get_asset(asset_id)
            if current is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found"
                ) from None
            raise _conflict(current, ProductAssetOut) from None
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except UnknownFieldError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return ProductAssetOut.model_validate(updated)

    @write_router.post("/products/{product_id}/assets/onedrive", response_model=ProductAssetOut,
                       status_code=status.HTTP_201_CREATED)
    def attach_onedrive_asset(product_id: uuid.UUID, body: OneDriveAssetAttachRequest,
                              assets: OneDriveAssetService = Depends(get_onedrive_assets)) -> ProductAssetOut:
        try:
            return ProductAssetOut.model_validate(assets.attach(product_id=product_id, **body.model_dump()))
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    @router.get("/products/{product_id}/tags", response_model=list[TagOut])
    def get_product_tags(
        product_id: uuid.UUID, repo: ProductHubRepository = Depends(get_repo)
    ) -> list[TagOut]:
        _get_product_or_404(repo, product_id)
        links = repo.list_product_tags(product_id)
        tags = [repo.get_tag(link.tag_id) for link in links]
        return [TagOut.model_validate(t) for t in tags if t is not None]

    @write_router.post(
        "/products/{product_id}/tags", response_model=TagOut, status_code=status.HTTP_201_CREATED
    )
    def add_product_tag(
        product_id: uuid.UUID,
        body: TagAddRequest,
        repo: ProductHubRepository = Depends(get_repo),
        editing: EditingService = Depends(get_editing),
    ) -> TagOut:
        _get_product_or_404(repo, product_id)
        try:
            tag = editing.add_tag(product_id, tag_code=body.tag_code)
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        return TagOut.model_validate(tag)

    @write_router.delete(
        "/products/{product_id}/tags/{tag_id}", status_code=status.HTTP_204_NO_CONTENT
    )
    def remove_product_tag(
        product_id: uuid.UUID,
        tag_id: uuid.UUID,
        repo: ProductHubRepository = Depends(get_repo),
        editing: EditingService = Depends(get_editing),
    ) -> None:
        _get_product_or_404(repo, product_id)
        editing.remove_tag(product_id, tag_id=tag_id)

    @router.get("/products/{product_id}/identifiers", response_model=list[IdentifierOut])
    def get_product_identifiers(
        product_id: uuid.UUID, repo: ProductHubRepository = Depends(get_repo)
    ) -> list[IdentifierOut]:
        _get_product_or_404(repo, product_id)
        return [
            IdentifierOut.model_validate(i) for i in repo.list_identifiers(product_id=product_id)
        ]

    @write_router.post(
        "/products/{product_id}/identifiers",
        response_model=IdentifierOut,
        status_code=status.HTTP_201_CREATED,
    )
    def add_product_identifier(
        product_id: uuid.UUID,
        body: IdentifierAddRequest,
        repo: ProductHubRepository = Depends(get_repo),
        editing: EditingService = Depends(get_editing),
    ) -> IdentifierOut:
        _get_product_or_404(repo, product_id)
        identifier = editing.add_identifier(
            product_id,
            scheme=body.scheme,
            value=body.value,
            variant_id=body.variant_id,
            market=body.market,
            is_primary=body.is_primary,
        )
        return IdentifierOut.model_validate(identifier)

    @write_router.delete(
        "/products/{product_id}/identifiers/{identifier_id}",
        status_code=status.HTTP_204_NO_CONTENT,
    )
    def remove_product_identifier(
        product_id: uuid.UUID,
        identifier_id: uuid.UUID,
        repo: ProductHubRepository = Depends(get_repo),
        editing: EditingService = Depends(get_editing),
    ) -> None:
        _get_product_or_404(repo, product_id)
        try:
            editing.remove_identifier(product_id, identifier_id=identifier_id)
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    @router.get("/products/{product_id}/improvements", response_model=list[ProductImprovementOut])
    def get_product_improvements(
        product_id: uuid.UUID, repo: ProductHubRepository = Depends(get_repo)
    ) -> list[ProductImprovementOut]:
        _get_product_or_404(repo, product_id)
        return [ProductImprovementOut.model_validate(i) for i in repo.list_improvements(product_id)]

    @write_router.post(
        "/products/{product_id}/improvements",
        response_model=ProductImprovementOut,
        status_code=status.HTTP_201_CREATED,
    )
    def add_product_improvement(
        product_id: uuid.UUID,
        body: ImprovementCreateRequest,
        repo: ProductHubRepository = Depends(get_repo),
        editing: EditingService = Depends(get_editing),
    ) -> ProductImprovementOut:
        _get_product_or_404(repo, product_id)
        improvement = editing.create_improvement(
            product_id,
            description=body.description,
            variant_id=body.variant_id,
            title=body.title,
            severity=body.severity,
        )
        return ProductImprovementOut.model_validate(improvement)

    @write_router.patch(
        "/products/{product_id}/improvements/{improvement_id}",
        response_model=ProductImprovementOut,
    )
    def patch_product_improvement(
        product_id: uuid.UUID,
        improvement_id: uuid.UUID,
        body: ImprovementUpdateRequest,
        repo: ProductHubRepository = Depends(get_repo),
        editing: EditingService = Depends(get_editing),
    ) -> ProductImprovementOut:
        _get_product_or_404(repo, product_id)
        changes = body.model_dump(exclude={"expected_row_version"}, exclude_unset=True)
        try:
            updated = editing.update_improvement(
                improvement_id, expected_row_version=body.expected_row_version, changes=changes
            )
        except OptimisticLockError:
            current = repo.get_improvement(improvement_id)
            if current is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND, detail="Improvement not found"
                ) from None
            raise _conflict(current, ProductImprovementOut) from None
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except UnknownFieldError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return ProductImprovementOut.model_validate(updated)

    @router.get("/products/{product_id}/editions", response_model=list[EditionOut])
    def get_product_editions(
        product_id: uuid.UUID, repo: ProductHubRepository = Depends(get_repo)
    ) -> list[EditionOut]:
        _get_product_or_404(repo, product_id)
        return [EditionOut.model_validate(e) for e in repo.list_editions(product_id)]

    @write_router.post(
        "/products/{product_id}/editions",
        response_model=EditionOut,
        status_code=status.HTTP_201_CREATED,
    )
    def add_product_edition(
        product_id: uuid.UUID,
        body: EditionCreateRequest,
        repo: ProductHubRepository = Depends(get_repo),
        editing: EditingService = Depends(get_editing),
    ) -> EditionOut:
        _get_product_or_404(repo, product_id)
        edition = editing.create_edition(
            product_id,
            label=body.label,
            edition_number=body.edition_number,
            notes=body.notes,
            resolve_improvement_ids=body.resolve_improvement_ids,
        )
        return EditionOut.model_validate(edition)

    @router.get("/products/{product_id}/channels", response_model=list[ChannelMappingOut])
    def get_product_channels(
        product_id: uuid.UUID, repo: ProductHubRepository = Depends(get_repo)
    ) -> list[ChannelMappingOut]:
        _get_product_or_404(repo, product_id)
        variants = repo.list_variants(product_id)
        mappings = [
            *repo.list_channel_mappings(entity_type="product", internal_entity_id=product_id),
            *repo.list_channel_mappings_for_entities(
                [variant.id for variant in variants], entity_type="variant"
            ),
        ]
        return [ChannelMappingOut.model_validate(m) for m in mappings]

    @router.get("/products/{product_id}/provider-links", response_model=ProviderLinksOut)
    def get_provider_links(product_id: uuid.UUID, variant_id: uuid.UUID | None = None,
                           verify_storefront: bool = False, repo: ProductHubRepository = Depends(get_repo)) -> ProviderLinksOut:
        _get_product_or_404(repo, product_id)
        try:
            return ProviderLinksOut.model_validate(provider_links(repo, product_id,
                site_id=os.getenv("WIX_SITE_ID", ""), variant_id=variant_id,
                read_storefront=wix_read if verify_storefront else None))
        except KeyError as exc:
            raise HTTPException(404, "Variant not found in this product") from exc

    @router.get("/products/{product_id}/audit", response_model=list[AuditLogOut])
    def get_product_audit(
        product_id: uuid.UUID, repo: ProductHubRepository = Depends(get_repo)
    ) -> list[AuditLogOut]:
        _get_product_or_404(repo, product_id)
        return [AuditLogOut.model_validate(a) for a in repo.list_audit_log("product", product_id)]

    @router.get("/products/{product_id}/readiness", response_model=ProductReadinessOut)
    def get_product_readiness(
        product_id: uuid.UUID, repo: ProductHubRepository = Depends(get_repo)
    ) -> ProductReadinessOut:
        product = _get_product_or_404(repo, product_id)
        return ProductReadinessOut.model_validate(evaluate_product_readiness(repo, product))

    @router.get("/catalog/readiness-summary", response_model=ReadinessSummaryOut)
    def get_readiness_summary(
        repo: ProductHubRepository = Depends(get_repo),
    ) -> ReadinessSummaryOut:
        products = repo.list_products()
        return ReadinessSummaryOut.model_validate(build_readiness_summary(repo, products))

    router.include_router(write_router, dependencies=[Depends(require_edit_enabled)])
    return router
