import type {
  AuditLogEntry,
  BulletPointsUpdateRequest,
  ConflictAction,
  ConflictAdvice,
  ConflictCase,
  ConflictCaseDetail,
  ConflictCreateWixProductResult,
  ConflictMappingOwner,
  WixOnlyReconciliation,
  WixBatchImportItem,
  WixVariantSkuUpdateResult,
  ConflictSummary,
  ChannelMapping,
  Edition,
  GeneratedContent,
  WixEditOperation, WixEditPreview, WixVariantEditPreview, WixMetadataPreview, WixMetadataChanges, WixCategoryPreview, WixGalleryPreview, WixChoiceMedia, WixUploadPreview, WixDigitalPreview,
  SevdeskProjectionOperation, SevdeskProjectionPreview, SevdeskReviewCandidate, SevdeskUsageReport,
  CatalogExportSpec, CatalogExportOptions, CatalogExportPreview, CatalogExportProfile,
  ContentProvider,
  ImprovementCreateRequest,
  ImprovementUpdateRequest,
  InventoryCutoverReadiness,
  LegacyInventoryBaselineApplyResult,
  LegacyInventoryBaselinePreview,
  LegacyInventoryShadowConflict,
  Page,
  ParentProductListItem,
  ProviderLinks,
  ProductAsset,
  ProductDetail,
  ProductImprovement,
  ProductListFilters,
  ProductOnboardingOptions,
  ProductOnboardingRequest,
  ProductOnboardingResult,
  ProductDraft, ProductDraftTemplate, DraftSalesInput, DraftSubmission,
  OneDriveBrowseItem,
  CoverTemplate, CoverFontReadiness, CoverConfiguration,
  ProductAssetJob, DeckSheetInput, CoverRenderInput,
  VariantOnboardingRequest,
  ProductReadiness,
  ProductSkuRenameRequest,
  ProductUpdateRequest,
  ProductVariant,
  ReadinessSummary, ProductHubOperations,
  SevdeskPartMappingRequest,
  Tag,
} from "./types";

const TOKEN_KEY = "xw_product_hub_token";

export function getToken(): string | null {
  try {
    return localStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

export function setToken(token: string): void {
  try {
    localStorage.setItem(TOKEN_KEY, token);
  } catch {
    // localStorage can throw in private-browsing/blocked-storage contexts; the
    // token then simply stays in-memory for this page load, which is an
    // acceptable degradation for a read-only internal tool.
  }
}

export function clearToken(): void {
  try {
    localStorage.removeItem(TOKEN_KEY);
  } catch {
    // see setToken
  }
}

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

/** Thrown on 409 — `current` is the server's current state (see build plan's
 * "Konflikt -> HTTP 409 mit aktuellem Serverstand"), so callers can show it or
 * refetch instead of guessing what changed. */
export class ConflictApiError<T = unknown> extends ApiError {
  constructor(public current: T) {
    super(409, "Der Datensatz wurde zwischenzeitlich geändert.");
    this.name = "ConflictApiError";
  }
}

interface RequestOptions {
  method?: "GET" | "POST" | "PATCH" | "PUT" | "DELETE";
  body?: unknown;
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const token = getToken();
  const headers: Record<string, string> = token ? { Authorization: `Bearer ${token}` } : {};
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  const response = await fetch(path, {
    method: options.method ?? "GET",
    headers,
    body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
  });
  if (response.status === 401) {
    clearToken();
    throw new ApiError(401, "Nicht angemeldet oder Token abgelaufen.");
  }
  if (response.status === 503) {
    throw new ApiError(503, "Product Hub API ist nicht konfiguriert oder deaktiviert.");
  }
  if (response.status === 409) {
    const body = await response.json().catch(() => null);
    const detail = body && typeof body === "object" && "detail" in body ? body.detail : undefined;
    if (detail && typeof detail === "object") throw new ConflictApiError(detail);
    throw new ApiError(409, typeof detail === "string" ? detail : "Konflikt beim Speichern.");
  }
  if (response.status === 204) {
    return undefined as T;
  }
  if (!response.ok) {
    const text = await response.text().catch(() => "");
    let message = text;
    try {
      const parsed = JSON.parse(text) as { detail?: unknown };
      if (typeof parsed.detail === "string") message = parsed.detail;
    } catch {
      // Non-JSON errors are already useful as plain text.
    }
    throw new ApiError(response.status, message || `HTTP ${response.status}`);
  }
  return (await response.json()) as T;
}

async function requestBlob(path: string, options: RequestOptions = {}): Promise<Blob> {
  const token = getToken();
  const headers: Record<string, string> = token ? { Authorization: `Bearer ${token}` } : {};
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  const response = await fetch(path, {
    method: options.method ?? "GET",
    headers,
    body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
  });
  if (response.status === 401) {
    clearToken();
    throw new ApiError(401, "Nicht angemeldet oder Token abgelaufen.");
  }
  if (!response.ok) {
    const text = await response.text().catch(() => "");
    throw new ApiError(response.status, text || `HTTP ${response.status}`);
  }
  return response.blob();
}

function buildQuery(filters: ProductListFilters): string {
  const params = new URLSearchParams();
  if (filters.search) params.set("search", filters.search);
  if (filters.status) params.set("status", filters.status);
  if (filters.active !== undefined) params.set("active", String(filters.active));
  if (filters.catalog_scope) params.set("catalog_scope", filters.catalog_scope);
  params.set("limit", String(filters.limit ?? 50));
  params.set("offset", String(filters.offset ?? 0));
  return params.toString();
}

export const api = {
  listDrafts: () => request<ProductDraft[]>("/api/v1/product-drafts"),
  saveDraftSales: (id: string, body: DraftSalesInput) => request<ProductDraft>(`/api/v1/product-drafts/${id}/sales`, { method: "PUT", body }),
  submitDraft: (id: string, body: {expected_row_version: number; default_variant_id: string; reviewed: true}) => request<DraftSubmission>(`/api/v1/product-drafts/${id}/submit`, {method:"POST",body}),
  listDraftTemplates: () => request<ProductDraftTemplate[]>("/api/v1/product-drafts/templates"),
  createDraft: (body: { template_code?: string; data?: Record<string, unknown> }) => request<ProductDraft>("/api/v1/product-drafts", { method: "POST", body }),
  getDraft: (id: string) => request<ProductDraft>(`/api/v1/product-drafts/${id}`),
  saveDraft: (id: string, body: { expected_row_version: number; current_step?: number; completed_steps?: number[]; data?: Record<string, unknown> }) => request<ProductDraft>(`/api/v1/product-drafts/${id}`, { method: "PATCH", body }),
  listOneDriveChildren: (itemId?: string) => request<OneDriveBrowseItem[]>(`/api/v1/onedrive/children${itemId ? `?item_id=${encodeURIComponent(itemId)}` : ""}`),
  getCoverConfiguration: () => request<CoverConfiguration>("/api/v1/covers/configuration"),
  listCoverTemplates: () => request<CoverTemplate[]>("/api/v1/covers/templates"),
  getCoverFontReadiness: () => request<CoverFontReadiness>("/api/v1/covers/font-readiness"),
  getCoverTemplateThumbnail: (templateId: string) => requestBlob(`/api/v1/covers/templates/${encodeURIComponent(templateId)}/thumbnail`),
  previewCover: (body: { template_id: string; composer?: string; title?: string; arranger?: string; edition?: string }) =>
    requestBlob("/api/v1/covers/preview", { method: "POST", body }),
  renderDeckSheet: (id: string, body: DeckSheetInput, preview = false) => requestBlob(`/api/v1/product-layout/${id}/deck-sheet?preview=${preview}`, {method:"POST",body}),
  saveProductCover: (id: string, body: CoverRenderInput & {expected_digest: string; variant_id?: string}) => request<ProductAsset>(`/api/v1/product-layout/${id}/cover`, {method:"POST", body}),
  attachOneDriveAsset: (id: string, body: {role: string; drive_id: string; item_id: string; variant_id?: string; expected_etag?: string}) => request<ProductAsset>(`/api/v1/products/${id}/assets/onedrive`, {method:"POST",body}),
  getSourceInfo: (id: string, asset: string) => request<{page_count: number}>(`/api/v1/product-layout/${id}/source/${asset}`),
  getSourcePage: (id: string, asset: string, page: number) => requestBlob(`/api/v1/product-layout/${id}/source/${asset}/page/${page}`),
  enqueueSamplePages: (id: string, body: {source_asset_id: string; pages: number[]; watermarked_pages: number[]; watermark_asset_id?: string; variant_id?: string}) => request<ProductAssetJob>(`/api/v1/products/${id}/asset-jobs/sample-pages`, {method:"POST",body}),
  listSampleJobs: (id: string) => request<ProductAssetJob[]>(`/api/v1/product-layout/${id}/sample-jobs`),
  listProducts: (filters: ProductListFilters = {}) =>
    request<Page<ParentProductListItem>>(`/api/v1/products?${buildQuery(filters)}`),
  getProduct: (id: string) => request<ProductDetail>(`/api/v1/products/${id}`),
  getProductIdentifiers: (id: string) => request<{scheme: string; value: string}[]>(`/api/v1/products/${id}/identifiers`),
  getProductBySku: (sku: string) =>
    request<ProductDetail>(`/api/v1/products/by-sku/${encodeURIComponent(sku)}`),
  getVariants: (id: string) => request<ProductVariant[]>(`/api/v1/products/${id}/variants`),
  getAssets: (id: string) => request<ProductAsset[]>(`/api/v1/products/${id}/assets`),
  getImprovements: (id: string) =>
    request<ProductImprovement[]>(`/api/v1/products/${id}/improvements`),
  getWixEditPreview: (id: string) => request<WixEditPreview>(`/api/v1/products/${id}/wix-edit`),
  submitWixEdit: (id: string, body: { expected_row_version: number; base_token: string; changes: Record<string, string | boolean>; bullet_points?: string[] }) =>
    request<WixEditOperation>(`/api/v1/products/${id}/wix-edit`, { method: "POST", body }),
  getWixDigital: (id: string, variant: string) => request<WixDigitalPreview>(`/api/v1/products/${id}/variants/${variant}/wix-digital`),
  uploadWixDigital: (id: string, variant: string, body: {expected_row_version: number; base_token: string; asset_id: string}) => request<WixEditOperation>(`/api/v1/products/${id}/variants/${variant}/wix-digital/upload`, {method:"POST",body}),
  assignWixDigital: (id: string, variant: string, body: {expected_row_version: number; base_token: string; file_id: string}) => request<WixEditOperation>(`/api/v1/products/${id}/variants/${variant}/wix-digital/assign`, {method:"POST",body}),
  getWixUpload: (id: string) => request<WixUploadPreview>(`/api/v1/products/${id}/wix-upload`),
  submitWixUpload: (id: string, body: {expected_row_version: number; base_token: string; asset_id: string}) =>
    request<WixEditOperation>(`/api/v1/products/${id}/wix-upload`, {method: "POST", body}),
  getWixGallery: (id: string) => request<WixGalleryPreview>(`/api/v1/products/${id}/wix-gallery`),
  submitWixGallery: (id: string, body: {expected_row_version: number; base_token: string; media_ids: string[]; choice_media: WixChoiceMedia[]}) =>
    request<WixEditOperation>(`/api/v1/products/${id}/wix-gallery`, {method: "POST", body}),
  getWixCategories: (id: string) => request<WixCategoryPreview>(`/api/v1/products/${id}/wix-categories`),
  submitWixCategory: (id: string, body: {expected_row_version: number; base_token: string; category_id: string; add: boolean}) =>
    request<WixEditOperation>(`/api/v1/products/${id}/wix-categories`, {method: "POST", body}),
  getWixMetadataPreview: (id: string) => request<WixMetadataPreview>(`/api/v1/products/${id}/wix-metadata`),
  submitWixMetadata: (id: string, body: {expected_row_version: number; base_token: string; changes: WixMetadataChanges}) =>
    request<WixEditOperation>(`/api/v1/products/${id}/wix-metadata`, {method: "POST", body}),
  getWixVariantEditPreview: (id: string, variantId: string) =>
    request<WixVariantEditPreview>(`/api/v1/products/${id}/variants/${variantId}/wix-edit`),
  submitWixVariantEdit: (id: string, variantId: string, body: { expected_row_version: number; expected_variant_row_version: number; base_token: string; changes: Record<string, string | boolean> }) =>
    request<WixEditOperation>(`/api/v1/products/${id}/variants/${variantId}/wix-edit`, { method: "POST", body }),
  recheckWixEdit: (id: string) =>
    request<WixEditOperation | null>(`/api/v1/products/${id}/wix-edit/recheck`, { method: "POST" }),
  getProviderLinks: (id: string, variantId?: string, verify = false) => {
    const params = new URLSearchParams();
    if (variantId) params.set("variant_id", variantId);
    if (verify) params.set("verify_storefront", "true");
    return request<ProviderLinks>(`/api/v1/products/${id}/provider-links?${params}`);
  },
  getChannels: (id: string) => request<ChannelMapping[]>(`/api/v1/products/${id}/channels`),
  getSevdeskProjection: (id: string) => request<SevdeskProjectionPreview>(`/api/v1/sevdesk-projection/${id}`),
  approveSevdeskAccounting: (id: string, body: {source_token: string; fields: Record<string, string>}) =>
    request<SevdeskProjectionPreview>(`/api/v1/sevdesk-projection/${id}/accounting-approval`, {method: "POST", body}),
  submitSevdeskProjection: (id: string, body: {source_token: string; changes: Record<string, string>}) =>
    request<SevdeskProjectionOperation>(`/api/v1/sevdesk-projection/${id}`, {method: "POST", body}),
  recheckSevdeskProjection: (id: string) => request<SevdeskProjectionOperation | null>(`/api/v1/sevdesk-projection/${id}/recheck`, {method: "POST"}),
  getSevdeskReviewCandidates: () => request<SevdeskReviewCandidate[]>("/api/v1/sevdesk-projection/unmapped"),
  getSevdeskUsageReview: () => request<SevdeskUsageReport>("/api/v1/sevdesk-projection/usage-review"),
  getCatalogExportOptions: () => request<CatalogExportOptions>("/api/v1/catalog-export/options"),
  getCatalogExportProfiles: () => request<CatalogExportProfile[]>("/api/v1/catalog-export/profiles"),
  saveCatalogExportProfile: (name: string, spec: CatalogExportSpec, expected_version?: string) => request<CatalogExportProfile>("/api/v1/catalog-export/profiles", {method: "PUT", body: {name, spec, expected_version}}),
  setMarketingApproval: (productId: string, assetId: string, expected_row_version: number, approved: boolean) => request<{asset_id: string; approved: boolean; row_version: number}>(`/api/v1/catalog-export/assets/${productId}/${assetId}/approval`, {method: "PUT", body: {expected_row_version, approved}}),
  getSampleAssetPreview: (productId: string, assetId: string) => requestBlob(`/api/v1/products/${productId}/assets/${assetId}/preview`),
  previewCatalogExport: (body: CatalogExportSpec) => request<CatalogExportPreview>("/api/v1/catalog-export/preview", {method: "POST", body}),
  downloadCatalogExport: (body: CatalogExportSpec, token: string) => requestBlob("/api/v1/catalog-export/download", {method: "POST", body: {request: body, preview_token: token}}),
  scanSevdeskProjection: () => request<{variants_checked: number; differences_found: number; errors: {variant_id: string; reason: string}[]}>("/api/v1/sevdesk-projection/scan", {method: "POST"}),
  assignVariantSevdeskPart: (productId: string, variantId: string, body: SevdeskPartMappingRequest) =>
    request<ChannelMapping>(`/api/v1/products/${productId}/variants/${variantId}/channels/sevdesk`, {
      method: "PUT",
      body,
    }),
  removeVariantSevdeskPart: (productId: string, variantId: string) =>
    request<void>(`/api/v1/products/${productId}/variants/${variantId}/channels/sevdesk`, {
      method: "DELETE",
    }),
  getAudit: (id: string) => request<AuditLogEntry[]>(`/api/v1/products/${id}/audit`),
  getReadiness: (id: string) => request<ProductReadiness>(`/api/v1/products/${id}/readiness`),
  getOperations: () => request<ProductHubOperations>("/api/v1/product-hub/operations"),
  getReadinessSummary: () => request<ReadinessSummary>(`/api/v1/catalog/readiness-summary`),
  getProductOnboardingOptions: () =>
    request<ProductOnboardingOptions>("/api/v1/product-onboarding/options"),
  onboardProduct: (body: ProductOnboardingRequest) =>
    request<ProductOnboardingResult>("/api/v1/onboarding-jobs", { method: "POST", body }),
  onboardVariant: (productId: string, body: VariantOnboardingRequest) =>
    request<ProductOnboardingResult>(`/api/v1/products/${productId}/variant-onboarding-jobs`, {
      method: "POST", body,
    }),

  getOnboardingJob: (id: string) => request<ProductOnboardingResult>(`/api/v1/onboarding-jobs/${id}`),
  listOnboardingJobs: () => request<ProductOnboardingResult[]>("/api/v1/onboarding-jobs"),
  retryOnboardingJob: (id: string) => request<ProductOnboardingResult>(`/api/v1/onboarding-jobs/${id}/retry`, { method: "POST", body: { reviewed: true } }),

  // -- PR09: edit API -----------------------------------------------------------
  updateProduct: (id: string, body: ProductUpdateRequest) =>
    request<ProductDetail>(`/api/v1/products/${id}`, { method: "PATCH", body }),
  renameProductSku: (id: string, body: ProductSkuRenameRequest) =>
    request<ProductDetail>(`/api/v1/products/${id}/rename-sku`, { method: "POST", body }),
  getTags: (productId: string) => request<Tag[]>(`/api/v1/products/${productId}/tags`),
  addTag: (productId: string, tagCode: string) =>
    request<Tag>(`/api/v1/products/${productId}/tags`, {
      method: "POST",
      body: { tag_code: tagCode },
    }),
  removeTag: (productId: string, tagId: string) =>
    request<void>(`/api/v1/products/${productId}/tags/${tagId}`, { method: "DELETE" }),
  createImprovement: (productId: string, body: ImprovementCreateRequest) =>
    request<ProductImprovement>(`/api/v1/products/${productId}/improvements`, {
      method: "POST",
      body,
    }),
  updateImprovement: (productId: string, improvementId: string, body: ImprovementUpdateRequest) =>
    request<ProductImprovement>(`/api/v1/products/${productId}/improvements/${improvementId}`, {
      method: "PATCH",
      body,
    }),
  getEditions: (productId: string) => request<Edition[]>(`/api/v1/products/${productId}/editions`),
  createEdition: (productId: string, label: string, resolveImprovementIds: string[] = []) =>
    request<Edition>(`/api/v1/products/${productId}/editions`, {
      method: "POST",
      body: { label, resolve_improvement_ids: resolveImprovementIds },
    }),

  // -- OpenAI description/bullet-point generator ---------------------------------
  generateContent: (productId: string, provider: ContentProvider = "openai") =>
    request<GeneratedContent>(`/api/v1/products/${productId}/generate-content?provider=${provider}`, {
      method: "POST",
    }),
  applyContentDraft: (productId: string, body: { expected_row_version: number; description: string; bullet_points: string[] }) =>
    request<ProductDetail>(`/api/v1/products/${productId}/content-draft`, { method: "PUT", body }),
  setBulletPoints: (productId: string, body: BulletPointsUpdateRequest) =>
    request<ProductDetail>(`/api/v1/products/${productId}/bullet-points`, {
      method: "PUT",
      body,
    }),

  // -- Conflict Wizard ----------------------------------------------------------
  getConflictSummary: () => request<ConflictSummary>("/api/v1/conflicts/summary"),
  getInventoryCutoverReadiness: () => request<InventoryCutoverReadiness>("/api/v1/inventory/cutover-readiness"),
  getLegacyInventoryShadowConflicts: () => request<LegacyInventoryShadowConflict[]>("/api/v1/inventory/shadow-conflicts"),
  getLegacyInventoryBaselinePreview: () => request<LegacyInventoryBaselinePreview>("/api/v1/inventory/legacy-baseline/preview"),
  applyLegacyInventoryBaseline: (expectedSourceHash: string) => request<LegacyInventoryBaselineApplyResult>("/api/v1/inventory/legacy-baseline/apply", {
    method: "POST", body: { expected_source_hash: expectedSourceHash },
  }),
  getWixOnlyReconciliation: (includeDeferred = false) => request<WixOnlyReconciliation>(`/api/v1/conflicts/reconciliation/wix-only${includeDeferred ? "?include_deferred=true" : ""}`),
  linkWixOnlyReconciliation: (productId: string, externalId: string, sku: string, variantExternalId?: string) =>
    request<{ external_id: string; operation: "linked" }>("/api/v1/conflicts/reconciliation/wix-only/link", {
      method: "POST", body: { product_id: productId, external_id: externalId, sku, ...(variantExternalId ? { variant_external_id: variantExternalId } : {}) },
    }),
  importWixOnlyReconciliation: (externalId: string, sku: string, name: string, variantExternalId?: string) =>
    request<{ product_id: string; product_name: string; sku: string; operation: "imported_as_draft" }>("/api/v1/conflicts/reconciliation/wix-only/import", {
      method: "POST", body: { external_id: externalId, sku, name, ...(variantExternalId ? { variant_external_id: variantExternalId } : {}) },
    }),
  importWixCatalogBatch: (externalIds: string[]) => request<WixBatchImportItem[]>("/api/v1/conflicts/reconciliation/wix-only/import-batch", {
    method: "POST", body: { external_ids: externalIds },
  }),
  setWixOnlyReconciliationDisposition: (
    externalId: string,
    disposition: "active" | "deferred" | "ignored",
    variantExternalId?: string,
    deferredUntil?: string,
  ) => request<{ external_id: string; variant_external_id: string; disposition: string; deferred_until: string | null }>("/api/v1/conflicts/reconciliation/wix-only/disposition", {
    method: "POST",
    body: {
      external_id: externalId,
      disposition,
      ...(variantExternalId ? { variant_external_id: variantExternalId } : {}),
      ...(deferredUntil ? { deferred_until: deferredUntil } : {}),
    },
  }),
  listConflicts: (filters: Record<string, string> = {}) => {
    const params = new URLSearchParams(filters);
    return request<Page<ConflictCase>>(`/api/v1/conflicts?${params.toString()}`);
  },
  getConflict: (id: string) => request<ConflictCaseDetail>(`/api/v1/conflicts/${id}`),
  getConflictAdvice: (id: string) =>
    request<ConflictAdvice>(`/api/v1/conflicts/${id}/advice`, { method: "POST" }),
  remapConflict: (id: string, expectedRowVersion: number, externalId: string, variantExternalId?: string, note?: string) =>
    request<ConflictCase>(`/api/v1/conflicts/${id}/mapping`, {
      method: "POST",
      body: {
        expected_row_version: expectedRowVersion,
        external_id: externalId,
        ...(variantExternalId ? { variant_external_id: variantExternalId } : {}),
        ...(note ? { note } : {}),
      },
    }),
  getConflictMappingOwner: (id: string, externalId: string, variantExternalId?: string) =>
    request<ConflictMappingOwner>(`/api/v1/conflicts/${id}/mapping-owner`, {
      method: "POST",
      body: {
        external_id: externalId,
        ...(variantExternalId ? { variant_external_id: variantExternalId } : {}),
      },
    }),
  transferWixMappingForConflict: (id: string, expectedRowVersion: number, externalId: string, variantExternalId?: string) =>
    request<ConflictCase>(`/api/v1/conflicts/${id}/transfer-wix-mapping`, {
      method: "POST",
      body: {
        expected_row_version: expectedRowVersion,
        external_id: externalId,
        ...(variantExternalId ? { variant_external_id: variantExternalId } : {}),
      },
    }),
  updateWixVariantSkuForConflict: (
    id: string,
    expectedRowVersion: number,
    externalId: string,
    variantExternalId: string,
    currentSku: string,
    sku: string,
  ) => request<WixVariantSkuUpdateResult>(`/api/v1/conflicts/${id}/wix-variant-sku`, {
    method: "POST",
    body: {
      expected_row_version: expectedRowVersion,
      external_id: externalId,
      variant_external_id: variantExternalId,
      current_sku: currentSku,
      sku,
    },
  }),
  createWixProductForConflict: (id: string, expectedRowVersion: number) =>
    request<ConflictCreateWixProductResult>(`/api/v1/conflicts/${id}/create-wix-product`, {
      method: "POST",
      body: { expected_row_version: expectedRowVersion },
    }),
  archiveHubProductForConflict: (id: string, expectedRowVersion: number) =>
    request<ConflictCase>(`/api/v1/conflicts/${id}/archive-hub-product`, {
      method: "POST",
      body: { expected_row_version: expectedRowVersion },
    }),
  scanConflicts: (productId?: string) =>
    request<{ differences_found: number; cases_created: number; cases_updated: number }>(
      `/api/v1/conflicts/scan${productId ? `?product_id=${encodeURIComponent(productId)}` : ""}`,
      { method: "POST" },
    ),
  scanWixConflicts: (force = false) =>
    request<{
      differences_found: number;
      cases_created: number;
      cases_updated: number;
      source: {
        catalog_products_indexed: number;
        products_fetched: number;
        products_cached: number;
        products_missing_from_index: number;
        duplicate_wix_skus: number;
        duplicate_sku_conflicts_created: number;
        wix_only_catalog_products: number;
        wix_only_catalog_variants: number;
        full_refresh: boolean;
        images_created: number;
        images_updated: number;
        fields_adopted: number;
        errors: string[];
      };
    }>(`/api/v1/conflicts/scan/wix${force ? "?force=true" : ""}`, { method: "POST" }),
  startConflict: (id: string, expectedRowVersion: number) =>
    request<ConflictCase>(`/api/v1/conflicts/${id}/start`, {
      method: "POST",
      body: { expected_row_version: expectedRowVersion },
    }),
  decideConflict: (
    id: string,
    body: {
      expected_row_version: number;
      resolution_type: string;
      selected_source?: string;
      custom_value?: unknown;
      note?: string;
    },
  ) => request<ConflictCase>(`/api/v1/conflicts/${id}/decision`, { method: "POST", body }),
  previewConflict: (id: string, channels?: string[]) =>
    request<ConflictAction[]>(`/api/v1/conflicts/${id}/preview`, {
      method: "POST",
      body: { channels },
    }),
  applyConflict: (id: string, expectedRowVersion: number) =>
    request<ConflictCase>(`/api/v1/conflicts/${id}/apply`, {
      method: "POST",
      body: { expected_row_version: expectedRowVersion },
    }),
  snoozeConflict: (id: string, expectedRowVersion: number, until: string) =>
    request<ConflictCase>(`/api/v1/conflicts/${id}/snooze`, {
      method: "POST",
      body: { expected_row_version: expectedRowVersion, until },
    }),
  ignoreConflict: (id: string, expectedRowVersion: number) =>
    request<ConflictCase>(`/api/v1/conflicts/${id}/ignore`, {
      method: "POST",
      body: { expected_row_version: expectedRowVersion },
    }),
};
