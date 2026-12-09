import type { WixVariantEditPreview } from "../api/types";

type Values = Record<string, string | boolean>;
function normalizedNumber(value: unknown, precision: number): string | null {
  if (typeof value !== "string") return null;
  const clean = value.trim().replace(",", ".");
  if (!new RegExp(`^\\d+(?:\\.\\d{1,${precision}})?$`).test(clean)) return null;
  const number = Number(clean);
  return Number.isFinite(number) && number <= 99999999 ? String(number) : null;
}

export function variantChanges(values: Values, preview: WixVariantEditPreview): Values | null {
  const changes: Values = {};
  for (const [key, precision] of [["price_gross", 2], ["weight_grams", 3]] as const) {
    if (key === "weight_grams" && !preview.can_edit_weight) continue;
    const value = values[key];
    const base = preview.values[key];
    if (value === undefined || value === base || (value === "" && base === undefined)) continue;
    const normalized = normalizedNumber(value, precision);
    if (normalized === null) return null;
    if (normalized !== normalizedNumber(base, precision)) changes[key] = normalized;
  }
  if (preview.can_edit_visibility !== false && typeof values.variant_visible === "boolean" && values.variant_visible !== preview.values.variant_visible) {
    changes.variant_visible = values.variant_visible;
  }
  return changes;
}

