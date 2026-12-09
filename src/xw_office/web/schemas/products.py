"""Pydantic response models for the Product Hub Read API (PR07).

These are the **internal** API's schemas — protected by the same bearer-token
dependency as the rest of this service, meant for XW-Office Desktop and a future
authenticated WebUI. They deliberately still only expose *metadata* for
``PRINT_PDF`` assets (path string, health status — never a download/stream), per the
confirmed architecture decision; a future public/dealer-share schema (PR12) must
define its own, separately field-whitelisted models rather than reusing these.
"""

from __future__ import annotations

import datetime
import uuid
from decimal import Decimal
from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field

T = TypeVar("T")


class Page(BaseModel, Generic[T]):
    """Generic limit/offset pagination envelope."""

    items: list[T]
    total: int
    limit: int
    offset: int


class ProductListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    sku: str
    name: str
    slug: str
    status: str
    active: bool
    product_type: str
    brand_name: str | None = None
    category: str | None = None
    row_version: int
    updated_at: datetime.datetime


class ProductDetail(ProductListItem):
    short_description: str | None = None
    description: str | None = None
    family_id: uuid.UUID | None = None
    release_date: datetime.date | None = None
    created_at: datetime.datetime
    archived_at: datetime.datetime | None = None
    #: Free-form bag (bullet_points, music_attributes, content_status, title_short,
    #: code_short, grouping hints, conflict_flags — see master_seed_import.py) — these
    #: aren't first-class columns yet, exposed as-is rather than one bespoke field each.
    attributes: dict[str, object] = {}


class ProductVariantSummaryOut(BaseModel):
    """One variant row within a :class:`ParentProductListItem`'s expandable section —
    mirrors ``catalog_list.VariantSummary``."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    sku: str
    name: str | None = None
    format: str | None = None
    ensemble: str | None = None
    scoring: str | None = None
    instrument: str | None = None
    is_default: bool
    active: bool
    price_net: Decimal | None = None
    price_gross: Decimal | None = None
    vat_percent: Decimal | None = None
    currency: str | None = None
    stock: int | None = None
    wix_state: str
    sevdesk_state: str
    amazon_state: str


class ParentProductListItem(BaseModel):
    """The product list's main row shape ("Product List V2: expandable variants") —
    one row per fachliches Product (curated grouping already consolidates format/
    ensemble/scoring variants into a single Product with several ProductVariant rows;
    this is the read model for that, not a second grouping step). Mirrors
    ``catalog_list.ParentProductSummary``."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    display_sku: str
    name: str
    title_short: str | None = None
    category: str | None = None
    brand_name: str | None = None
    product_type: str
    status: str
    active: bool
    variant_count: int
    formats: list[str] = []
    ensembles: list[str] = []
    scorings: list[str] = []
    instruments: list[str] = []
    isbns: list[str] = []
    asins: list[str] = []
    price_net_min: Decimal | None = None
    price_net_max: Decimal | None = None
    price_gross_min: Decimal | None = None
    price_gross_max: Decimal | None = None
    currency: str | None = None
    stock_total: int | None = None
    tags: list[str] = []
    wix_state: str
    sevdesk_state: str
    amazon_state: str
    content_status: str | None = None
    review_required: bool
    row_version: int
    updated_at: datetime.datetime
    variants: list[ProductVariantSummaryOut] = []
    catalog_membership: str = "unlinked"
    historical_variant_count: int = 0
    catalog_mapping_review: bool = False


class ProductVariantOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    product_id: uuid.UUID
    sku: str
    name: str | None = None
    is_default: bool
    active: bool
    stock_enabled: bool
    weight_grams: Decimal | None = None
    option_values: dict[str, object] = Field(default_factory=dict)
    attributes: dict[str, object] = Field(default_factory=dict)
    row_version: int
    updated_at: datetime.datetime


class ProductAssetOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    product_id: uuid.UUID
    variant_id: uuid.UUID | None = None
    role: str
    sort_order: int
    storage_kind: str
    uri: str
    original_filename: str | None = None
    mime_type: str | None = None
    size_bytes: int | None = None
    source_channel: str | None = None
    source_external_id: str | None = None
    source_version: str | None = None
    source_url: str | None = None
    public_share_allowed: bool
    health_status: str
    last_checked_at: datetime.datetime | None = None
    row_version: int


class ProductImprovementOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    product_id: uuid.UUID
    variant_id: uuid.UUID | None = None
    title: str | None = None
    description: str
    source: str
    severity: str
    status: str
    row_version: int
    created_at: datetime.datetime
    resolved_at: datetime.datetime | None = None


class ChannelMappingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    channel: str
    entity_type: str
    internal_entity_id: uuid.UUID
    external_id: str
    external_parent_id: str | None = None
    sync_status: str
    last_pulled_at: datetime.datetime | None = None
    last_pushed_at: datetime.datetime | None = None
    last_success_at: datetime.datetime | None = None
    last_error: str | None = None


class ProviderArticleOut(BaseModel):
    sku: str
    part_id: str
    variant_id: uuid.UUID


class ProviderLinksOut(BaseModel):
    wix_identity: str
    wix_editor_url: str | None = None
    wix_overview_url: str | None = None
    shop_url: str | None = None
    shop_status: str
    sevdesk_app_url: str | None = None
    sevdesk_articles: list[ProviderArticleOut]


class AuditLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    actor_type: str
    actor_id: str | None = None
    source: str
    action: str
    changed_fields: list[str]
    created_at: datetime.datetime


class ProductReadinessOut(BaseModel):
    """Mirrors :class:`xw_office.services.product_hub.readiness.ProductReadiness`."""

    model_config = ConfigDict(from_attributes=True)

    wix_ready: bool
    wix_missing: list[str]
    b2b_ready: bool
    b2b_missing: list[str]
    print_ready: bool
    print_missing: list[str]
    sevdesk_ready: bool
    sevdesk_missing: list[str]


class ReadinessSummaryOut(BaseModel):
    """Mirrors :class:`xw_office.services.product_hub.readiness.ReadinessSummary`."""

    model_config = ConfigDict(from_attributes=True)

    total_products: int
    wix_ready: int
    b2b_ready: int
    print_ready: int
    sevdesk_ready: int
    missing_cover: int
    open_improvements: int


class SevdeskCategoryOut(BaseModel):
    id: str
    name: str


class ProductOnboardingOptionsOut(BaseModel):
    sevdesk_categories: list[SevdeskCategoryOut]


class ProductOnboardingRequest(BaseModel):
    sku: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=300)
    product_type: str = Field(pattern="^(physical|digital)$")
    price_gross: Decimal = Field(ge=0)
    tax_rate: Decimal = Field(ge=0, le=100)
    sevdesk_category_id: str = ""
    sevdesk_category_name: str = ""
    brand_name: str = ""
    category: str = ""
    weight_grams: Decimal | None = Field(default=None, ge=0)
    resume_product_id: uuid.UUID | None = None


class ChannelOnboardingResultOut(BaseModel):
    channel: str
    state: str
    external_id: str = ""
    message: str = ""
    review_fields: list[str] = Field(default_factory=list)


class ProductOnboardingResultOut(BaseModel):
    product_id: uuid.UUID
    variant_id: uuid.UUID
    sku: str
    hub_state: str
    complete: bool
    channels: list[ChannelOnboardingResultOut]


class QueuedOnboardingResultOut(ProductOnboardingResultOut):
    event_id: uuid.UUID
    title: str = ''
    digital_file_pending: bool = False


class OnboardingRetryRequest(BaseModel):
    reviewed: Literal[True]


class VariantOnboardingRequest(BaseModel):
    sku: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=300)
    option_name: str = Field(min_length=1, max_length=80)
    option_value: str = Field(min_length=1, max_length=120)
    existing_default_option_value: str = Field(min_length=1, max_length=120)
    price_gross: Decimal = Field(ge=0)
    tax_rate: Decimal = Field(ge=0, le=100)
    sevdesk_category_id: str = ""
    sevdesk_category_name: str = ""
    weight_grams: Decimal | None = Field(default=None, ge=0)
    resume_variant_id: uuid.UUID | None = None


class VariantOnboardingResultOut(ProductOnboardingResultOut):
    pass


class ProductDraftOptionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    draft_id: uuid.UUID
    name: str
    values: list[object] = Field(default_factory=list)
    sort_order: int
    row_version: int


class ProductDraftVariantOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    draft_id: uuid.UUID
    sku: str
    option_values: dict[str, object] = Field(default_factory=dict)
    price_gross: Decimal | None = None
    tax_rate: Decimal | None = None
    currency: str
    selected: bool
    row_version: int


class ProductDraftOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    source_product_id: uuid.UUID | None = None
    template_code: str | None = None
    current_step: int
    schema_version: int
    completed_steps: list[object] = Field(default_factory=list)
    data: dict[str, object] = Field(default_factory=dict)
    submission: dict[str, object] = Field(default_factory=dict)
    row_version: int
    created_at: datetime.datetime
    updated_at: datetime.datetime
    options: list[ProductDraftOptionOut] = Field(default_factory=list)
    variants: list[ProductDraftVariantOut] = Field(default_factory=list)


class ProductDraftCreateRequest(BaseModel):
    source_product_id: uuid.UUID | None = None
    template_code: str = Field(default="", max_length=80)
    data: dict[str, object] = Field(default_factory=dict)


class ProductDraftCopyRequest(BaseModel):
    include_asset_ids: list[uuid.UUID] = Field(default_factory=list)


class ProductDraftTemplateOut(BaseModel):
    code: str
    name: str
    data: dict[str, object]


class ProductDraftUpdateRequest(BaseModel):
    expected_row_version: int
    current_step: int | None = Field(default=None, ge=0, le=7)
    completed_steps: list[int] | None = None
    data: dict[str, object] | None = None
    template_code: str | None = Field(default=None, max_length=80)


class DraftSalesVariant(BaseModel):
    selected: bool = True
    sku: str = Field(min_length=1, max_length=64)
    choice: str = Field(default="", max_length=120)
    price_gross: Decimal | None = Field(default=None, ge=0)
    tax_rate: Decimal | None = Field(default=None, ge=0, le=100)


class DraftSalesRequest(BaseModel):
    expected_row_version: int
    product_type: Literal["physical", "digital"]
    brand_name: str = Field(default="", max_length=128)
    category: str = Field(default="", max_length=64)
    sevdesk_category_id: str = ""
    sevdesk_category_name: str = ""
    weight_grams: Decimal | None = Field(default=None, ge=0)
    option_name: str = Field(default="", max_length=80)
    variants: list[DraftSalesVariant] = Field(min_length=1, max_length=30)


class DraftSubmitRequest(BaseModel):
    expected_row_version: int
    default_variant_id: uuid.UUID
    reviewed: Literal[True]


class DraftSubmissionOut(BaseModel):
    draft_id: uuid.UUID
    product_id: uuid.UUID
    event_ids: list[uuid.UUID]
    reviewed_row_version: int
    default_variant_id: uuid.UUID


class ProductDraftOptionCreateRequest(BaseModel):
    expected_draft_row_version: int
    name: str = Field(min_length=1, max_length=80)
    values: list[str] = Field(min_length=1, max_length=100)
    sort_order: int = Field(default=0, ge=0)


class ProductDraftVariantCreateRequest(BaseModel):
    expected_draft_row_version: int
    sku: str = Field(min_length=1, max_length=80)
    option_values: dict[str, object] = Field(default_factory=dict)
    price_gross: Decimal | None = Field(default=None, ge=0)
    tax_rate: Decimal | None = Field(default=None, ge=0, le=100)
    currency: str = Field(default="EUR", min_length=3, max_length=3)
    selected: bool = True


class SkuAvailabilityOut(BaseModel):
    sku: str
    available: bool


# -- PR09: edit API -----------------------------------------------------------------
#
# Response schemas below add ``row_version`` (required by every PATCH's If-Match-style
# body) and expose entities PR07 never surfaced (tags, identifiers, prices, print
# rules, editions). Request bodies are intentionally separate models, not
# ``ProductDetail.model_copy(update=...)`` — every field is optional so a PATCH only
# sends what changed, and ``expected_row_version`` is required so the client can never
# forget it.


class TagOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    code: str
    label: str


class TagAddRequest(BaseModel):
    tag_code: str


class IdentifierOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    scheme: str
    value: str
    variant_id: uuid.UUID | None = None
    market: str | None = None
    is_primary: bool


class IdentifierAddRequest(BaseModel):
    scheme: str
    value: str
    variant_id: uuid.UUID | None = None
    market: str = ""
    is_primary: bool = False


class PriceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    price_list_id: uuid.UUID
    currency: str
    net_amount: Decimal | None = None
    gross_amount: Decimal | None = None
    tax_rate: Decimal | None = None
    valid_from: datetime.datetime
    valid_until: datetime.datetime | None = None


class PriceSetRequest(BaseModel):
    price_list_code: str
    currency: str = "EUR"
    net_amount: Decimal | None = None
    gross_amount: Decimal | None = None
    tax_rate: Decimal | None = None


class PrintRuleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    variant_id: uuid.UUID
    min_stock_target: int
    reprint_batch_qty: int
    print_profile_id: str | None = None
    print_plan: list[object] = Field(default_factory=list)
    primary_print_asset_id: uuid.UUID | None = None
    row_version: int


class DesktopVariantSnapshotV1(ProductVariantOut):
    """Stable, read-only desktop contract for one sellable Hub variant."""

    prices: list[PriceOut] = Field(default_factory=list)
    print_rule: PrintRuleOut | None = None


class DesktopProductSnapshotV1(BaseModel):
    """One authenticated Hub response a desktop print consumer can cache safely.

    ``PRINT_PDF`` remains metadata only; the desktop resolves the returned local
    ``NETWORK_PATH`` itself and this endpoint never streams a score.
    """

    contract_version: str = "v1"
    product: ProductDetail
    variants: list[DesktopVariantSnapshotV1]
    assets: list[ProductAssetOut]


class DesktopProductSnapshotsRequest(BaseModel):
    """SKU batch for the authenticated read-only desktop snapshot endpoint."""

    skus: list[str] = Field(min_length=1, max_length=100)


class PrintRuleUpsertRequest(BaseModel):
    expected_row_version: int | None = None
    min_stock_target: int | None = None
    reprint_batch_qty: int | None = None
    print_profile_id: str | None = None
    primary_print_asset_id: uuid.UUID | None = None


class EditionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    product_id: uuid.UUID
    label: str
    edition_number: int | None = None
    status: str
    published_at: datetime.date | None = None
    notes: str | None = None
    created_at: datetime.datetime


class EditionCreateRequest(BaseModel):
    label: str
    edition_number: int | None = None
    notes: str = ""
    resolve_improvement_ids: list[uuid.UUID] = []


class ProductUpdateRequest(BaseModel):
    expected_row_version: int
    name: str | None = None
    short_description: str | None = None
    description: str | None = None
    category: str | None = None
    status: str | None = None
    active: bool | None = None
    product_type: str | None = None
    brand_name: str | None = None
    release_date: datetime.date | None = None


class ProductSkuRenameRequest(BaseModel):
    expected_row_version: int
    sku: str = Field(min_length=1, max_length=80)


class VariantUpdateRequest(BaseModel):
    expected_row_version: int
    name: str | None = None
    active: bool | None = None
    stock_enabled: bool | None = None
    weight_grams: Decimal | None = None


class SevdeskPartMappingRequest(BaseModel):
    part_id: str = Field(min_length=1, max_length=240)


class AssetUpdateRequest(BaseModel):
    expected_row_version: int
    role: str | None = None
    sort_order: int | None = None


class OneDriveAssetAttachRequest(BaseModel):
    expected_etag: str | None = Field(default=None, max_length=300)
    role: str = Field(min_length=1, max_length=20)
    drive_id: str = Field(min_length=1, max_length=300)
    item_id: str = Field(min_length=1, max_length=300)
    variant_id: uuid.UUID | None = None


class OneDriveBrowseItemOut(BaseModel):
    """Private Graph metadata for the product wizard; intentionally no download URL."""

    drive_id: str
    item_id: str
    name: str
    etag: str
    size: int
    is_folder: bool


class SamplePageJobRequest(BaseModel):
    source_asset_id: uuid.UUID
    pages: list[int] = Field(default_factory=list, max_length=30)
    watermarked_pages: list[int] = Field(default_factory=list, max_length=30)
    watermark_asset_id: uuid.UUID | None = None
    variant_id: uuid.UUID | None = None


class ProductAssetJobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    product_id: uuid.UUID
    source_asset_id: uuid.UUID
    variant_id: uuid.UUID | None = None
    job_key: str
    recipe: dict[str, object]
    status: str
    output_manifest: list[dict[str, object]]
    last_error: str | None = None
    created_at: datetime.datetime
    updated_at: datetime.datetime


class ImprovementCreateRequest(BaseModel):
    description: str
    variant_id: uuid.UUID | None = None
    title: str = ""
    severity: str = "minor"


class ImprovementUpdateRequest(BaseModel):
    expected_row_version: int
    title: str | None = None
    description: str | None = None
    severity: str | None = None
    status: str | None = None


class ContentGenerateResponse(BaseModel):
    """A draft — never auto-saved. Apply the description via the normal product
    PATCH; apply bullet points via ``PUT .../bullet-points``."""

    description: str
    bullet_points: list[str]
    provider: str
    model: str
    base_row_version: int


class ContentDraftApplyRequest(BaseModel):
    expected_row_version: int
    description: str
    bullet_points: list[str]


class BulletPointsUpdateRequest(BaseModel):
    expected_row_version: int
    bullet_points: list[str]
