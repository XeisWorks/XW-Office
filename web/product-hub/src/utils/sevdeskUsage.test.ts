import { describe, expect, it } from "vitest";
import { usageCsv } from "./sevdeskUsage";
import type { SevdeskUsageReport } from "../api/types";

describe("sevDesk usage export", () => {
  it("escapes provider text, exposes coverage and never grants deletion", () => {
    const report: SevdeskUsageReport = { coverage: { InvoicePos: true, CreditNotePos: true, OrderPos: false }, counts: {}, mapped_excluded: 0,
      deactivation_allowed: false, items: [{ part_id: "1", sku: "=CMD()", name: 'Title; "quoted"', status: null, state: "unknown", reasons: ["coverage_incomplete"],
        references: { InvoicePos: 2, CreditNotePos: 0, OrderPos: 0 }, last_position_date: null, stock: null, tenant_verified: false }] };
    const csv = usageCsv(report, report.items);
    expect(csv).toContain(`"'=CMD()"`);
    expect(csv).toContain('"Title; ""quoted"""');
    expect(csv).toContain('"2";"0";"?"');
    expect(csv).toContain("Aufträge: unvollständig");
    expect(csv.endsWith('"Nein"')).toBe(true);
  });
});
