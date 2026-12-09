import { describe, expect, it } from "vitest";
import type { WixVariantEditPreview } from "../api/types";
import { variantChanges } from "./variantReview";

const preview: WixVariantEditPreview = {
  external_id: "p", external_variant_id: "v", sku: "SKU", row_version: 1, variant_row_version: 1,
  base_token: "token", revision: "1", catalog_version: "v3", can_write: true, can_edit_weight: true, pending: null,
  values: { price_gross: "19.90", weight_grams: "100", variant_visible: true },
};

describe("reviewed Wix variant changes", () => {
  it("normalizes comma decimals and omits semantically unchanged values", () => {
    expect(variantChanges({ price_gross: "19,9", weight_grams: "150,25", variant_visible: false }, preview))
      .toEqual({ weight_grams: "150.25", variant_visible: false });
  });
  it("rejects negative, excessive precision and non-finite amounts", () => {
    for (const price of ["-1", "1,999", "1e3", "Infinity", "999999999", ""]) {
      expect(variantChanges({ price_gross: price }, preview)).toBeNull();
    }
  });
  it("does not send coupled single-variant visibility", () => {
    expect(variantChanges({variant_visible: false}, {...preview, can_edit_visibility: false})).toEqual({});
  });
  it("never sends weight on digital products and accepts explicit zero", () => {
    expect(variantChanges({ weight_grams: "200", price_gross: "0" }, { ...preview, can_edit_weight: false }))
      .toEqual({ price_gross: "0" });
  });
});
