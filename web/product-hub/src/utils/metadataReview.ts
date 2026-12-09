import type { WixMetadataChanges, WixMetadataPreview, WixMetadataSection, WixMetadataSectionTarget } from "../api/types";

export interface MetadataSectionDraft {
  key: string;
  source?: WixMetadataSection;
  retained: boolean;
  title: string;
  text: string;
  removed?: boolean;
}
export interface MetadataDraft {
  brand: string;
  category: string;
  sections: MetadataSectionDraft[];
}

function baseBrand(preview: WixMetadataPreview): string {
  return preview.catalog_version === "v3" ? preview.values.brand?.id ?? "" : preview.values.brand?.name ?? "";
}

function retained(row: WixMetadataSection): MetadataSectionDraft {
  return {key: row.id, source: row, retained: true, title: row.title, text: row.text};
}

export function freshMetadataDraft(preview: WixMetadataPreview): MetadataDraft {
  return {brand: baseBrand(preview), category: preview.values.main_category_id,
    sections: (preview.values.info_sections ?? []).map(retained)};
}

export function restoreMetadataDraft(preview: WixMetadataPreview): { draft: MetadataDraft; sectionConflict: boolean } {
  const draft = freshMetadataDraft(preview);
  const operation = preview.pending;
  if (!operation?.metadata_edit || operation.state === "confirmed" || !operation.changes) {
    return {draft, sectionConflict: false};
  }
  const changes = operation.changes;
  draft.brand = changes.brand_id ?? changes.brand_name ?? draft.brand;
  draft.category = changes.main_category_id ?? draft.category;
  if (changes.info_sections) {
    const existing = new Map(draft.sections.map(row => [row.key, row]));
    draft.sections = changes.info_sections.map((row, index) => "id" in row
      ? existing.get(row.id) ?? {key: row.id, retained: true, title: "Nicht mehr verknüpft", text: row.id}
      : {key: `pending-${index}`, retained: false, title: row.title, text: row.text});
  }
  return {draft, sectionConflict: operation.state === "conflict" && Boolean(changes.info_sections)};
}

function sectionTargets(draft: MetadataDraft): WixMetadataSectionTarget[] {
  return draft.sections.filter(row => !row.removed).map(row => row.retained
    ? {id: row.source?.id ?? row.key} : {title: row.title.trim(), text: row.text.replace(/\r\n/g, "\n").trim()});
}

function sectionChanges(draft: MetadataDraft, preview: WixMetadataPreview): boolean {
  const targets = sectionTargets(draft);
  const base = (preview.values.info_sections ?? []).map(row => ({id: row.id}));
  return JSON.stringify(targets) !== JSON.stringify(base);
}

export function buildMetadataChanges(draft: MetadataDraft, preview: WixMetadataPreview): WixMetadataChanges | null {
  const changes: WixMetadataChanges = {};
  if (draft.brand !== baseBrand(preview)) {
    if (preview.catalog_version === "v3") {
      if (!preview.brands?.some(row => row.id === draft.brand)) return null;
      changes.brand_id = draft.brand;
    } else {
      const brand = draft.brand.trim();
      if (!brand || brand.length > 50) return null;
      if (brand !== baseBrand(preview)) changes.brand_name = brand;
    }
  }
  if (draft.category !== preview.values.main_category_id) {
    if (!preview.categories?.some(row => row.id === draft.category)) return null;
    changes.main_category_id = draft.category;
  }
  if (sectionChanges(draft, preview)) {
    const targets = sectionTargets(draft);
    if (preview.values.info_sections === null || targets.length > 20) return null;
    const existing = new Set(preview.values.info_sections.map(row => row.id));
    const seen = new Set<string>();
    for (const row of targets) {
      if ("id" in row) {
        if (!existing.has(row.id) || seen.has(row.id)) return null;
        seen.add(row.id);
      } else if (!row.title || row.title.length > 50 || !row.text || row.text.length > 12000) {
        return null;
      }
    }
    changes.info_sections = targets;
  }
  return changes;
}

export function metadataHasChanges(draft: MetadataDraft, preview: WixMetadataPreview): boolean {
  const changes = buildMetadataChanges(draft, preview);
  return changes === null || Object.keys(changes).length > 0;
}

export function rebaseMetadataDraft(draft: MetadataDraft, previous: WixMetadataPreview, source: WixMetadataPreview,
                                    alreadyConflicted: boolean): { draft: MetadataDraft; sectionConflict: boolean } {
  const next = freshMetadataDraft(source);
  if (draft.brand !== baseBrand(previous)) next.brand = draft.brand;
  if (draft.category !== previous.values.main_category_id) next.category = draft.category;
  const modifiedSections = alreadyConflicted || sectionChanges(draft, previous);
  if (modifiedSections) next.sections = draft.sections;
  // An entire array write must never silently detach externally added or changed sections.
  const signature = (p: WixMetadataPreview) => JSON.stringify(p.values.info_sections?.map(row => [row.id, row.fingerprint]) ?? null);
  return {draft: next, sectionConflict: modifiedSections && (alreadyConflicted || signature(previous) !== signature(source))};
}

export function reconcileAuthoredSections(draft: MetadataDraft, preview: WixMetadataPreview): MetadataDraft {
  // Preserve all latest Wix attachments and only the user's newly authored text.
  // Reordering/detaching is deliberately not inferred after source drift.
  const current = freshMetadataDraft(preview).sections;
  const authored = draft.sections.filter(row => !row.retained && !row.removed).map((row, index) => ({
    ...row, key: `reconciled-${index}-${row.key}`, source: undefined,
  }));
  return {...draft, sections: [...current, ...authored]};
}
