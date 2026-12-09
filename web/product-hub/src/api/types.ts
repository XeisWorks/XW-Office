// Mirrors src/xw_office/web/schemas/products.py exactly (PR07 Read API). Keep these
// two in sync by hand - there is no shared codegen between the Python and TS sides
// for this small, slow-moving read-only surface.

export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export interface ProductListItem {
  id: string;
  sku: string;
  name: string;
  slug: string;
  status: string;
  active: boolean;
  product_type: string;
  brand_name: string | null;
  category: string | null;
  row_version: number;
  updated_at: string;
}

export interface ProductDetail extends ProductListItem {
  short_description: string | null;
  description: string | null;
  family_id: string | null;
  release_date: string | null;
  created_at: string;
  archived_at: string | null;
  /** Free-form bag (bullet_points, music_attributes, ...) - see products.py's own
   * comment on this field for why it isn't several bespoke fields yet. */
  attributes: Record<string, unknown>;
}

export interface SevdeskCategory {
  id: string;
  name: string;
}

export interface ProductOnboardingOptions {
  sevdesk_categories: SevdeskCategory[];
}

export interface ProductOnboardingRequest {
  sku: string;
  name: string;
  product_type: "physical" | "digital";
  price_gross: string;
  tax_rate: string;
  sevdesk_category_id: string;
  sevdesk_category_name: string;
  brand_name?: string;
  category?: string;
  weight_grams?: string;
  resume_product_id?: string;
}

export interface ProductDraftOption { id: string; name: string; values: unknown[]; sort_order: number; row_version: number; }
export interface ProductDraftVariant { id: string; sku: string; option_values: Record<string, unknown>; price_gross: string | null; tax_rate: string | null; currency: string; selected: boolean; row_version: number; }
export interface DraftSubmission { draft_id: string; product_id: string; event_ids: string[]; reviewed_row_version: number; default_variant_id: string }
export interface DraftSalesInput { expected_row_version: number; product_type: "physical" | "digital"; brand_name: string; category: string; sevdesk_category_id: string; sevdesk_category_name: string; weight_grams?: string; option_name: string; variants: {sku: string; choice: string; price_gross: string | null; tax_rate: string | null; selected: boolean}[] }
export interface ProductDraft { id: string; source_product_id: string | null; template_code: string | null; current_step: number; schema_version: number; completed_steps: number[]; data: Record<string, unknown>; submission?: Partial<DraftSubmission>; row_version: number; options: ProductDraftOption[]; variants: ProductDraftVariant[]; }
export interface ProductDraftTemplate { code: string; name: string; data: Record<string, unknown>; }
export interface OneDriveBrowseItem { drive_id: string; item_id: string; name: string; etag: string; size: number; is_folder: boolean; }
export interface CoverTemplate { item_id: string; name: string; etag: string; size: number; }
export interface CoverFontReadiness { available_families: string[]; missing_families: string[]; export_ready: boolean; }
export interface CoverConfiguration { output_width_px: number; output_height_px: number; output_format: string; preserve_aspect_ratio: boolean; required_families: string[]; }
export interface ProductAssetJob { id: string; product_id: string; source_asset_id: string; status: string; recipe: Record<string, unknown>; output_manifest: {asset_id?: string; page_number?: number; watermarked?: boolean}[]; last_error: string | null; created_at: string; updated_at: string }
export interface DeckSheetInput { title: string; subtitle: string; author: string; isbn: string }
export interface CoverRenderInput { template_id: string; title: string; composer: string; arranger: string; edition: string }

export interface ChannelOnboardingResult {
  channel: "wix" | "sevdesk";
  state: "created" | "reused" | "synced" | "error" | "queued" | "blocked";
  external_id: string;
  message: string;
  review_fields?: string[];
}

export interface ProductOnboardingResult {
  product_id: string;
  variant_id: string;
  sku: string;
  hub_state: "created" | "reused" | "queued" | "retrying" | "needs_review" | "complete";
  event_id: string;
  title: string;
  complete: boolean;
  digital_file_pending?: boolean;
  channels: ChannelOnboardingResult[];
}

export interface VariantOnboardingRequest {
  sku: string;
  name: string;
  option_name: string;
  option_value: string;
  existing_default_option_value: string;
  price_gross: string;
  tax_rate: string;
  sevdesk_category_id: string;
  sevdesk_category_name: string;
  weight_grams?: string;
  resume_variant_id?: string;
}

/** One channel's aggregated status for a product/variant row - see catalog_list.py's
 * `_channel_state`. "not_applicable" is a deliberate, non-error state (e.g. a
 * sevdesk-only shipping line item was never meant to have a Wix listing). */
export type ChannelState = "synced" | "error" | "pending" | "not_applicable" | "catalog_missing";

/** One variant row inside a ParentProductListItem's expandable section. Mirrors
 * ProductVariantSummaryOut / catalog_list.VariantSummary. */
export interface ProductVariantSummary {
  id: string;
  sku: string;
  name: string | null;
  format: string | null;
  ensemble: string | null;
  scoring: string | null;
  instrument: string | null;
  is_default: boolean;
  active: boolean;
  price_net: string | null;
  price_gross: string | null;
  vat_percent: string | null;
  currency: string | null;
  stock: number | null;
  wix_state: ChannelState;
  sevdesk_state: ChannelState;
  amazon_state: ChannelState;
}

/** The product list's main row shape ("Product List V2: expandable variants") - one
 * row per fachliches Parent-Produkt; curated grouping already consolidates format/
 * ensemble/scoring variants into a single Product with several ProductVariant rows,
 * this is the read model for that. Mirrors ParentProductListItem /
 * catalog_list.ParentProductSummary. Replaces the old flat ProductListItem shape as
 * the `/products` list endpoint's response. */
export interface ParentProductListItem {
  id: string;
  display_sku: string;
  name: string;
  title_short: string | null;
  category: string | null;
  brand_name: string | null;
  product_type: string;
  status: string;
  active: boolean;
  variant_count: number;
  formats: string[];
  ensembles: string[];
  scorings: string[];
  instruments: string[];
  isbns: string[];
  asins: string[];
  price_net_min: string | null;
  price_net_max: string | null;
  price_gross_min: string | null;
  price_gross_max: string | null;
  currency: string | null;
  stock_total: number | null;
  tags: string[];
  wix_state: ChannelState;
  sevdesk_state: ChannelState;
  amazon_state: ChannelState;
  content_status: string | null;
  review_required: boolean;
  row_version: number;
  updated_at: string;
  variants: ProductVariantSummary[];
  catalog_membership: "parent_linked" | "variant_linked" | "unlinked" | "historical";
  historical_variant_count?: number;
  catalog_mapping_review: boolean;
}

export interface ProductVariant {
  id: string;
  product_id: string;
  sku: string;
  name: string | null;
  is_default: boolean;
  active: boolean;
  stock_enabled: boolean;
  weight_grams: string | null;
  option_values: Record<string, unknown>;
  attributes: Record<string, unknown>;
  row_version: number;
  updated_at: string;
}

/** PRINT_PDF's `uri` is metadata only (network path text) - never render it as a
 * clickable/downloadable link. See docs/product_hub/ architecture decisions. */
export interface ProductAsset {
  id: string;
  product_id: string;
  variant_id: string | null;
  role: "COVER" | "GALLERY_IMAGE" | "VIDEO" | "SAMPLE_SCORE" | "PRINT_PDF" | "SALES_PDF" | "PREVIEW_PDF" | "AUDIO" | "DOWNLOAD" | "OTHER";
  sort_order: number;
  storage_kind: "OBJECT_STORAGE" | "NETWORK_PATH" | "ONEDRIVE" | "WIX_MEDIA" | "EXTERNAL_URL";
  uri: string;
  original_filename?: string | null;
  mime_type: string | null;
  size_bytes: number | null;
  source_channel: string | null;
  source_external_id: string | null;
  source_version: string | null;
  source_url: string | null;
  public_share_allowed: boolean;
  health_status: "unknown" | "ok" | "missing" | "unreadable" | "checksum_mismatch" | "stale";
  last_checked_at: string | null;
  row_version: number;
}

export interface ProductImprovement {
  id: string;
  product_id: string;
  variant_id: string | null;
  title: string | null;
  description: string;
  source: string;
  severity: "info" | "minor" | "major" | "critical";
  status: "open" | "planned" | "resolved" | "wont_fix";
  row_version: number;
  created_at: string;
  resolved_at: string | null;
}

export interface ChannelMapping {
  id: string;
  channel: "wix" | "sevdesk" | "amazon" | "vlb";
  entity_type: string;
  internal_entity_id: string;
  external_id: string;
  external_parent_id?: string | null;
  sync_status: "never" | "pending" | "synced" | "conflict" | "error" | "disabled" | "catalog_missing";
  last_pulled_at: string | null;
  last_pushed_at: string | null;
  last_success_at: string | null;
  last_error: string | null;
}

export interface ProviderLinks {
  wix_identity: "mapped" | "ambiguous" | "unmapped" | "unconfigured";
  wix_editor_url: string | null;
  wix_overview_url: string | null;
  shop_url: string | null;
  shop_status: "not_checked" | "not_mapped" | "hidden" | "confirmed_visible" | "unavailable" | "invalid_url";
  sevdesk_app_url: string | null;
  sevdesk_articles: {sku: string; part_id: string; variant_id: string}[];
}

export interface SevdeskPartMappingRequest {
  part_id: string;
}

export interface AuditLogEntry {
  id: string;
  actor_type: string;
  actor_id: string | null;
  source: string;
  action: string;
  changed_fields: string[];
  created_at: string;
}

export interface ProductReadiness {
  wix_ready: boolean;
  wix_missing: string[];
  b2b_ready: boolean;
  b2b_missing: string[];
  print_ready: boolean;
  print_missing: string[];
  sevdesk_ready: boolean;
  sevdesk_missing: string[];
}

export interface ReadinessSummary {
  total_products: number;
  wix_ready: number;
  b2b_ready: number;
  print_ready: number;
  sevdesk_ready: number;
  missing_cover: number;
  open_improvements: number;
}

export interface ProductListFilters {
  search?: string;
  status?: string;
  active?: boolean;
  limit?: number;
  offset?: number;
  catalog_scope?: CatalogScope;
}

export type CatalogScope = "wix_linked" | "historical" | "unlinked" | "internal_audit";

// -- PR09: edit API ------------------------------------------------------------

export interface Tag {
  id: string;
  code: string;
  label: string;
}

export interface Edition {
  id: string;
  product_id: string;
  label: string;
  edition_number: number | null;
  status: string;
  published_at: string | null;
  notes: string | null;
  created_at: string;
}

/** Every edit request carries the row_version the client last saw; the server
 * rejects a stale one with 409 and returns the current server state instead of
 * silently overwriting a concurrent change. */
export interface ProductUpdateRequest {
  expected_row_version: number;
  name?: string;
  short_description?: string;
  description?: string;
  category?: string;
  status?: string;
  active?: boolean;
}

export interface ProductSkuRenameRequest {
  expected_row_version: number;
  sku: string;
}

export interface ImprovementCreateRequest {
  description: string;
  title?: string;
  severity?: "info" | "minor" | "major" | "critical";
}

export interface ImprovementUpdateRequest {
  expected_row_version: number;
  status?: "open" | "planned" | "resolved" | "wont_fix";
}

// -- OpenAI description/bullet-point generator ----------------------------------

/** A draft - never auto-saved. Apply description via the normal PATCH, bullets via
 * setBulletPoints(). Mirrors ContentGenerateResponse in schemas/products.py. */
export type ContentProvider = "openai" | "gemini";
export interface GeneratedContent {
  description: string;
  bullet_points: string[];
  provider: ContentProvider;
  model: string;
  base_row_version: number;
}

export interface BulletPointsUpdateRequest {
  expected_row_version: number;
  bullet_points: string[];
}

// -- Persistent Conflict Wizard ------------------------------------------------

export interface ConflictCase {
  id: string;
  product_id: string;
  variant_id: string | null;
  conflict_type: string;
  severity: "INFO" | "LOW" | "MEDIUM" | "HIGH" | "CRITICAL";
  status: string;
  priority_score: number;
  title: string;
  summary: string | null;
  detected_at: string;
  last_seen_at: string;
  snoozed_until: string | null;
  resolution_type: string | null;
  resolution_note: string | null;
  row_version: number;
}

export interface ConflictObservation {
  id: string;
  source: "hub" | "wix" | "sevdesk" | "amazon";
  raw_value: unknown;
  normalized_value: unknown;
  source_revision: string | null;
  observed_at: string;
}

export interface ConflictField {
  id: string;
  field_path: string;
  selected_value: unknown;
  selected_source: string | null;
  resolution_type: string | null;
  status: string;
  observations: ConflictObservation[];
}

export interface ConflictAction {
  id: string;
  channel: string;
  action_type: string;
  field_path: string | null;
  before_value: unknown;
  after_value: unknown;
  selected: boolean;
  status: string;
  outbox_event_id: string | null;
  error: string | null;
  verified_at: string | null;
}

export interface ConflictCaseDetail extends ConflictCase {
  product_sku: string;
  product_name: string;
  fields: ConflictField[];
  actions: ConflictAction[];
}

export interface ConflictCreateWixProductResult extends ConflictCase {
  external_id: string;
  catalog_version: "v1" | "v3";
  operation: "created_and_mapped" | "reused_existing";
}

export interface ConflictAdvice {
  title: string;
  explanation: string;
  likely_causes: string[];
  recommendation: string;
  next_steps: string[];
  confidence: "low" | "medium" | "high";
  warnings: string[];
  evidence: string[];
  mapping_search_status: "not_mapping" | "found" | "ambiguous" | "none" | "unavailable";
  mapping_search_terms: string[];
  mapping_candidates: ConflictMappingCandidate[];
  mapping_comparison: ConflictMappingComparison | null;
}

export interface ConflictMappingCandidate {
  external_id: string;
  name: string;
  sku: string;
  variant_external_id: string;
  variant_name: string;
  score: number;
  match_reasons: string[];
  description: string;
  product_type: string;
}

export interface WixVariantSkuUpdateResult {
  external_id: string;
  variant_external_id: string;
  previous_sku: string;
  sku: string;
  catalog_version: string;
  operation: "updated";
}

export interface ConflictMappingOwner {
  found: boolean;
  is_current_case_owner: boolean;
  mapping_id: string;
  external_id: string;
  external_parent_id: string;
  entity_type: "product" | "variant" | "";
  product_id: string;
  product_name: string;
  product_sku: string;
  variant_id: string;
  variant_sku: string;
}

export interface WixOnlyVariant {
  external_id: string;
  name: string;
  sku: string;
  mapped: boolean;
  suggested_hub_product_id: string | null;
  suggested_hub_product_name: string;
  disposition: "active" | "deferred" | "ignored";
  deferred_until: string | null;
}

export interface WixOnlyProduct {
  external_id: string;
  name: string;
  sku: string;
  parent_mapped: boolean;
  import_eligible: boolean;
  import_blocker: string;
  suggested_hub_product_id: string | null;
  suggested_hub_product_name: string;
  disposition: "active" | "deferred" | "ignored";
  deferred_until: string | null;
  variants: WixOnlyVariant[];
}

export interface WixOnlyReconciliation {
  items: WixOnlyProduct[];
  total_products: number;
  total_variants: number;
  deferred_items: number;
  ignored_items: number;
}

export interface WixBatchImportItem {
  external_id: string;
  state: "available" | "review" | "unavailable";
  product_id: string | null;
  product_name: string;
  sku: string;
  reason: string;
}

export interface InventoryCutoverCheck {
  code: string;
  label: string;
  state: "ready" | "blocked" | "manual";
  detail: string;
}

export interface InventoryCutoverReadiness {
  master_enabled: boolean;
  shadow_enabled: boolean;
  eligible: boolean;
  checks: InventoryCutoverCheck[];
  assessed_at: string;
}

export interface LegacyInventoryShadowConflict {
  id: string;
  variant_id: string;
  product_id: string | null;
  sku: string;
  product_name: string;
  variant_name: string;
  status: "inactive" | "baseline_required" | "shortage" | "retry_required" | string;
  detail: string;
  detected_at: string;
}

export interface LegacyInventoryBaselineItem {
  sku: string;
  legacy_on_hand: number | null;
  variant_id: string | null;
  product_name: string;
  status: "ready" | "missing_hub_variant" | "inactive_hub_variant" | "ledger_already_initialized" | "invalid_legacy_value" | "invalid_source";
  detail: string;
}

export interface LegacyInventoryBaselinePreview {
  source_present: boolean;
  source_hash: string;
  shadow_enabled: boolean;
  items: LegacyInventoryBaselineItem[];
  assessed_at: string;
}

export interface LegacyInventoryBaselineApplyResult {
  applied_skus: string[];
  blocked_items: LegacyInventoryBaselineItem[];
}

export interface ConflictMappingComparison {
  hub_name: string;
  hub_sku: string;
  hub_description: string;
  hub_product_type: string;
  hub_category: string;
  hub_status: string;
  hub_active: boolean;
  old_external_id: string;
  old_status: string;
  candidate: ConflictMappingCandidate | null;
}

export interface ConflictSummary {
  open: number;
  critical: number;
  waiting: number;
  partially_resolved: number;
  resolved: number;
}

/** Thrown by the API client when the server responds 409 (stale row_version) - the
 * conflict body is the current server state, per the build plan's "Konflikt -> HTTP
 * 409 mit aktuellem Serverstand". */
export interface ConflictError<T> {
  kind: "conflict";
  current: T;
}


interface WixEditOperationBase {
  event_id: string;
  variant_id?: string;
  gallery_edit?: boolean;
  media_upload?: boolean;
  digital_upload?: boolean;
  digital_assign?: boolean;
  asset_id?: string;
  media_ids?: string[];
  category_edit?: boolean;
  category_id?: string;
  add?: boolean;
  state: "queued" | "dispatching" | "confirmed" | "conflict" | "needs_review";
  message?: string;
}
export type WixEditOperation = WixEditOperationBase & (
  { metadata_edit: true; changes?: WixMetadataChanges } |
  { metadata_edit?: false; changes?: Record<string, string | boolean> }
);

export interface SevdeskProjectionOperation {
  event_id: string;
  state: string;
  changes: Record<string, string>;
}
export interface SevdeskProjectionPreview {
  variant_id: string;
  part_id: string;
  sku: string;
  source_token: string;
  actual: Record<string, string>;
  desired: Record<string, string>;
  changes: Record<string, string>;
  accounting_candidate?: Record<string, string> | null;
  can_write: boolean;
  operation: SevdeskProjectionOperation | null;
}
export interface SevdeskReviewCandidate {
  part_id: string;
  sku: string;
  name: string;
  status: string | number | null;
  reason: string;
}
export interface SevdeskUsageCandidate extends Omit<SevdeskReviewCandidate, "reason"> {
  state: "used" | "protected" | "unknown" | "review_candidate";
  reasons: string[];
  references: Record<string, number>;
  last_position_date: string | null;
  stock: string | null;
  tenant_verified: boolean;
}
export interface SevdeskUsageReport {
  coverage: Record<string, boolean>;
  items: SevdeskUsageCandidate[];
  mapped_excluded: number;
  counts: Record<string, number>;
  deactivation_allowed: false;
  limitations?: string[];
}
export interface CatalogExportSpec {
  grain: "product" | "variant";
  scope: CatalogScope;
  format: "csv" | "xlsx" | "json" | "zip";
  delimiter: ";" | "," | "\t";
  price_list: string;
  price_basis: "gross" | "net";
  search?: string;
  status?: string;
  selected_ids?: string[];
  columns: {field: string; label: string}[];
}
export interface CatalogExportOptions { fields: Record<string, string>; price_lists: {code: string; name: string; currency: string}[] }
export interface CatalogExportPreview { headers: string[]; rows: string[][]; row_count: number; warnings: Record<string, number>; token: string; asset_count?: number }
export interface CatalogExportProfile { name: string; version: string; spec: CatalogExportSpec }
export interface WixEditPreview {
  external_id: string;
  row_version: number;
  base_token: string;
  revision: string;
  catalog_version: "v1" | "v3";
  values: Record<string, string | boolean>;
  can_write: boolean;
  pending: WixEditOperation | null;
}


export interface WixVariantEditPreview extends WixEditPreview {
  external_variant_id: string;
  sku: string;
  variant_row_version: number;
  can_edit_weight: boolean;
  can_edit_visibility?: boolean;
}

export interface WixMetadataBrand { id: string; name: string }
export interface WixMetadataCategory { id: string; name: string; visible: boolean; path?: string[] }
export interface WixMetadataSection { id: string; title: string; text: string; fingerprint: string; unique_name?: string }
export type WixMetadataSectionTarget = { id: string } | { title: string; text: string };
export interface WixMetadataChanges {
  brand_id?: string;
  brand_name?: string;
  main_category_id?: string;
  info_sections?: WixMetadataSectionTarget[];
}
export interface WixMetadataPreview {
  external_id: string;
  row_version: number;
  base_token: string;
  revision: string;
  catalog_version: "v1" | "v3";
  values: {
    brand: WixMetadataBrand | null;
    main_category_id: string;
    direct_category_ids: string[] | null;
    info_sections: WixMetadataSection[] | null;
  };
  brands: WixMetadataBrand[] | null;
  categories: WixMetadataCategory[] | null;
  can_write: boolean;
  pending: WixEditOperation | null;
}

export interface WixCategoryPreview {
  external_id: string; system_category_id: string; direct_category_ids: string[];
  main_category_id: string | null; categories: WixMetadataCategory[];
  row_version: number; base_token: string; can_write: boolean; pending: WixEditOperation | null;
}

export interface WixChoiceMedia { option_id: string; choice_id: string; media_ids: string[] }
export interface WixGalleryPreview {
  external_id: string; revision: string; items: {id: string; altText?: string}[];
  choices: (WixChoiceMedia & {option_name: string; choice_name: string})[];
  display: {external_id: string; url: string; role: string; original_filename?: string}[];
  uploaded?: {id: string; name: string}[];
  row_version: number; base_token: string; can_write: boolean; pending: WixEditOperation | null;
}

export interface WixUploadPreview {
  candidates: {asset_id: string; row_version: number; sha256: string; size: number; mime_type: string; name: string}[];
  row_version: number; base_token: string; can_write: boolean; pending: WixEditOperation | null;
}

export interface WixDigitalPreview { candidates: {asset_id: string; name: string; size: number}[]; uploaded: {id: string; name: string}[]; has_file: boolean; row_version: number; base_token: string; can_write: boolean; pending: WixEditOperation | null; }

export interface ProductHubOperations {
  build_sha: string;
  database_revisions: string[];
  catalog_worker: {state: "missing" | "online" | "degraded" | "stale" | "invalid"; at?: string; last_scan_at?: string; last_scan_success?: boolean; build_sha?: string; apply?: boolean; auto_correct?: boolean; render_assets?: boolean};
  features: Record<string, boolean>;
  configured: Record<string, boolean>;
}
