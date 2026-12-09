import { describe, expect, it } from "vitest";
import type { WixMetadataPreview } from "../api/types";
import { buildMetadataChanges, freshMetadataDraft, rebaseMetadataDraft, reconcileAuthoredSections, restoreMetadataDraft } from "./metadataReview";

const source: WixMetadataPreview = {
  external_id: "parent", row_version: 1, base_token: "token", revision: "1", catalog_version: "v3", can_write: true, pending: null,
  values: {brand: {id: "a", name: "A"}, main_category_id: "c1", direct_category_ids: ["c1", "c2"],
    info_sections: [{id: "i1", title: "First", text: "Start", fingerprint: "f1"}, {id: "i2", title: "Second", text: "Old", fingerprint: "f2"}]},
  brands: [{id: "a", name: "A"}, {id: "b", name: "B"}],
  categories: [{id: "c1", name: "C1", visible: true}, {id: "c2", name: "C2", visible: false}],
};

describe("Wix metadata review", () => {
  it("sends only changed values and retains section identities", () => {
    const draft = freshMetadataDraft(source);
    expect(buildMetadataChanges(draft, source)).toEqual({});
    draft.brand = "b";
    draft.sections[1] = {...draft.sections[1], retained: false, text: "Edited"};
    expect(buildMetadataChanges(draft, source)).toEqual({brand_id: "b", info_sections: [
      {id: "i1"}, {title: "Second", text: "Edited"},
    ]});
  });
  it("preserves authored text while preventing silent detachment after drift", () => {
    const draft = freshMetadataDraft(source);
    draft.sections[1] = {...draft.sections[1], retained: false, text: "Edited"};
    draft.brand = "b";
    const later = {...source, values: {...source.values, info_sections: [
      ...source.values.info_sections!, {id: "i3", title: "External", text: "New", fingerprint: "f3"},
    ]}};
    const rebased = rebaseMetadataDraft(draft, source, later, false);
    expect(rebased.sectionConflict).toBe(true);
    const reconciled = reconcileAuthoredSections(rebased.draft, later);
    expect(buildMetadataChanges(reconciled, later)).toEqual({brand_id: "b", info_sections: [
      {id: "i1"}, {id: "i2"}, {id: "i3"}, {title: "Second", text: "Edited"},
    ]});
  });
  it("does not replay a pending conflict array against a fresh unrelated list", () => {
    const restored = restoreMetadataDraft({...source, pending: {event_id: "e", metadata_edit: true, state: "conflict",
      changes: {info_sections: [{id: "i1"}, {title: "New", text: "Draft"}]}}});
    expect(restored.sectionConflict).toBe(true);
    expect(restored.draft.sections[1].text).toBe("Draft");
  });
  it("rejects missing choices and invalid text; V1 uses name only", () => {
    const draft = freshMetadataDraft(source);
    draft.brand = "unknown";
    expect(buildMetadataChanges(draft, source)).toBeNull();
    const v1 = {...source, catalog_version: "v1" as const, brands: null, categories: null};
    const legacy = freshMetadataDraft(v1);
    legacy.brand = "Other";
    expect(buildMetadataChanges(legacy, v1)).toEqual({brand_name: "Other"});
  });
});
