import type { SevdeskUsageCandidate, SevdeskUsageReport } from "../api/types";

export const usageStateLabels: Record<string, string> = {
  used: "Verwendet", protected: "Geschützt", unknown: "Verwendung ungeklärt", review_candidate: "Prüfkandidat",
};
export const usageCoverageLabels: Record<string, string> = {
  parts: "Artikelliste", local_references: "Lokale Beziehungen", wix_catalog: "Wix-Katalog",
  InvoicePos: "Rechnungen", CreditNotePos: "Gutschriften", OrderPos: "Aufträge",
};
export const usageReasonLabels: Record<string, string> = {
  document_reference: "Belegposition vorhanden", nonzero_stock: "Bestand ungleich null", local_reference: "Lokale Artikelbeziehung",
  wix_sku_match: "SKU im Wix-Katalog", duplicate_sku: "Mehrfach belegte SKU", missing_sku: "SKU fehlt",
  tenant_unverified: "Mandant nicht bestätigt", stock_unknown: "Bestand unbekannt", coverage_incomplete: "Datenabdeckung unvollständig",
  no_reference_in_checked_scope: "Keine Referenz im geprüften Umfang – keine Löschfreigabe",
};
function cell(value: unknown): string {
  let text = String(value ?? "");
  if (/^[\s\uFEFF]*[=+\-@\t\r\n]/.test(text)) text = "'" + text;
  return `"${text.replaceAll('"', '""')}"`;
}
export function usageCsv(report: SevdeskUsageReport, items: SevdeskUsageCandidate[]): string {
  const coverage = [...Object.entries(report.coverage).map(([key, complete]) => `${usageCoverageLabels[key] ?? key}: ${complete ? "gelesen" : "unvollständig"}`), ...(report.limitations ?? [])].join(" | ");
  return "\uFEFF" + [
    ["Part-ID", "SKU", "Titel", "Status", "Prüfgründe", "Rechnungen", "Gutschriften", "Aufträge", "Letzte Positionsanlage", "Bestand", "Mandant bestätigt", "Datenabdeckung", "Löschfreigabe"],
    ...items.map(item => [item.part_id, item.sku, item.name, usageStateLabels[item.state], item.reasons.map(reason => usageReasonLabels[reason] ?? reason).join(" | "),
      report.coverage.InvoicePos ? item.references.InvoicePos : "?", report.coverage.CreditNotePos ? item.references.CreditNotePos : "?", report.coverage.OrderPos ? item.references.OrderPos : "?", item.last_position_date, item.stock, item.tenant_verified ? "Ja" : "Nein", coverage, "Nein"]),
  ].map(row => row.map(cell).join(";")).join("\r\n");
}
