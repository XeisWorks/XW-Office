import { useState } from "react";
import { api, ApiError } from "../api/client";
import type { SevdeskProjectionOperation, SevdeskProjectionPreview, SevdeskUsageReport } from "../api/types";

import { usageCoverageLabels, usageReasonLabels, usageStateLabels, usageCsv } from "../utils/sevdeskUsage";

const fieldLabels: Record<string, string> = { name: "Name", text: "Belegtext", priceGross: "Bruttopreis", taxRate: "Umsatzsteuer", category: "Kategorie", unity: "Einheit" };
const accountingFields = new Set(["taxRate", "category", "unity"]);
const stateLabels: Record<string, string> = {
  queued: "Auftrag gespeichert", dispatching: "Antwort ausstehend", confirmed: "sevDesk bestätigt",
  conflict: "Stand geändert – bitte neu vergleichen", needs_review: "Ausgang nicht bestätigt – nur Rücklesen",
};
const valueLabel = (field: string, value: string) => field === "priceGross" ?
  new Intl.NumberFormat("de-AT", { style: "currency", currency: "EUR" }).format(Number(value)) : field === "taxRate" && value ? `${value} %` : accountingFields.has(field) && value ? `ID ${value}` : value || "—";

export function SevdeskProjectionPanel({ variantId, onUnauthorized }: { variantId: string; onUnauthorized: () => void }) {
  const [preview, setPreview] = useState<SevdeskProjectionPreview | null>(null);
  const [operation, setOperation] = useState<SevdeskProjectionOperation | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [needsReload, setNeedsReload] = useState(false);
  const [accountingReviewed, setAccountingReviewed] = useState(false);
  const [candidateReviewed, setCandidateReviewed] = useState(false);
  function handleError(reason: unknown) {
    if (reason instanceof ApiError && reason.status === 401) onUnauthorized();
    setError(reason instanceof Error ? reason.message : String(reason));
  }
  async function reload() {
    setBusy(true); setError(""); setNeedsReload(true); setAccountingReviewed(false); setCandidateReviewed(false);
    try {
      const next = await api.getSevdeskProjection(variantId);
      setPreview(next); setOperation(next.operation); setNeedsReload(false);
    } catch (reason) { handleError(reason); }
    finally { setBusy(false); }
  }
  async function approveAccounting() {
    if (!preview?.accounting_candidate || !candidateReviewed || busy || needsReload || pending) return;
    setBusy(true); setError(""); setNeedsReload(true); setCandidateReviewed(false);
    try {
      const next = await api.approveSevdeskAccounting(variantId, { source_token: preview.source_token, fields: preview.accounting_candidate });
      setPreview(next); setOperation(next.operation); setNeedsReload(false);
    } catch (reason) { handleError(reason); }
    finally { setBusy(false); }
  }
  async function submit() {
    if (!preview || busy || needsReload || (Object.keys(preview.changes).some(field=>accountingFields.has(field)) && !accountingReviewed)) return;
    setBusy(true); setError(""); setNeedsReload(true);
    try {
      const next = await api.submitSevdeskProjection(variantId, { source_token: preview.source_token, changes: preview.changes });
      setOperation(next);
      if (next.state === "confirmed") await reload();
    } catch (reason) { handleError(reason); }
    finally { setBusy(false); }
  }
  async function recheck() {
    setBusy(true); setError("");
    try {
      const next = await api.recheckSevdeskProjection(variantId);
      setOperation(next);
      if (next?.state === "confirmed") await reload();
    } catch (reason) { handleError(reason); }
    finally { setBusy(false); }
  }
  const pending = !!operation && ["queued", "dispatching", "needs_review"].includes(operation.state);
  const changed = Object.keys(preview?.changes ?? {});
  const accountingChanged = changed.some(field => accountingFields.has(field));
  return <section className="content-draft-panel sevdesk-projection" aria-label="sevDesk Artikelabgleich">
    <h3>sevDesk · Artikelabgleich</h3>
    <p>Wix führt Shopname und Preis. Steuer, Einheit und Kategorie folgen der geprüften Buchhaltungszuordnung. Lager und Belege bleiben unverändert.</p>
    {preview && <>
      <p className="draft-source">{preview.sku} · Artikel {preview.part_id}</p>
      {preview.accounting_candidate && <div className="accounting-review existing-accounting-review">
        <h4>Bestehende Buchhaltungszuordnung prüfen</h4>
        <p>Nur die Zuordnung im Hub speichern. Es wird kein sevDesk-Artikel geändert.</p>
        <dl className="accounting-grid">{["taxRate", "category", "unity", "text"].map(field => <div key={field}><dt>{fieldLabels[field]}</dt><dd>{valueLabel(field, preview.accounting_candidate?.[field] ?? "")}</dd></div>)}</dl>
        <label className="job-review"><input type="checkbox" checked={candidateReviewed} onChange={event=>setCandidateReviewed(event.target.checked)} disabled={busy || pending || needsReload}/> Ich bestätige die angezeigten Buchhaltungsdaten.</label>
        <button type="button" className="primary-button" disabled={!candidateReviewed || busy || pending || needsReload} onClick={approveAccounting}>Zuordnung im Hub speichern</button>
        <p>Nach dem Speichern: separater Vergleich und Freigabe von Korrekturen.</p>
      </div>}
      {Object.keys(preview.desired).map(field => <div className="sevdesk-compare" key={field}>
        <div><small>sevDesk aktuell · {fieldLabels[field] ?? field}</small><strong>{valueLabel(field, preview.actual[field] ?? "")}</strong></div>
        <div><small>{accountingFields.has(field) ? "Geprüfte Zuordnung" : "Wix Soll"} · {fieldLabels[field] ?? field}</small><strong>{valueLabel(field, preview.desired[field])}</strong>{field in preview.changes && <small className="projection-difference">{preview.actual[field] === preview.desired[field] ? "Bleibt erhalten" : "Abweichung"}</small>}</div>
      </div>)}
      {!changed.length && <p role="status" className="projection-success">Alle geprüften Felder stimmen überein.</p>}
      {!preview.can_write && <p>Schreibzugriff nicht freigegeben. Die Vorschau bleibt lesend.</p>}
      {changed.length > 0 && <p>Nur angezeigte Änderungen werden gesendet. Der Zielartikel wird anschließend erneut gelesen.</p>}
    </>}
    {operation && <div className={`wix-operation ${operation.state === "confirmed" ? "wix-operation-confirmed" : ""}`} role="status">
      {stateLabels[operation.state] ?? operation.state}
      {pending && <button type="button" onClick={recheck} disabled={busy}>Auftrag prüfen</button>}
    </div>}
    {error && <p role="alert" className="hint-error">{error}</p>}
    {accountingChanged && <div className="accounting-review">
      <p>Buchhaltungsfelder werden nie automatisch überschrieben. Bei Steueränderung bleibt der geprüfte Bruttopreis erhalten.</p>
      <label className="job-review"><input type="checkbox" checked={accountingReviewed} onChange={e=>setAccountingReviewed(e.target.checked)} disabled={pending||busy}/> Buchhaltungszuordnung geprüft</label>
    </div>}
    <div className="edit-form-actions">
      {preview && changed.length > 0 && <button className="primary-button" type="button" disabled={busy || needsReload || pending || !preview.can_write || (accountingChanged && !accountingReviewed)} onClick={submit}>Geprüfte Korrektur ausführen</button>}
      <button type="button" className={preview ? "projection-secondary" : "primary-button"} disabled={busy} onClick={reload}>{busy ? "Abgleich läuft …" : preview ? "Aktuellen Stand neu laden" : "Artikel vergleichen"}</button>
    </div>
  </section>;
}

export function SevdeskCandidateReview({ onUnauthorized }: { onUnauthorized: () => void }) {
  const [report, setReport] = useState<SevdeskUsageReport | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [filter, setFilter] = useState("");
  const [query, setQuery] = useState("");
  async function load() {
    setBusy(true); setError(""); setReport(null);
    try { setReport(await api.getSevdeskUsageReview()); }
    catch (reason) {
      if (reason instanceof ApiError && reason.status === 401) onUnauthorized();
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally { setBusy(false); }
  }
  const items = (report?.items ?? []).filter(item => (!filter || item.state === filter) &&
    `${item.sku} ${item.name} ${item.part_id}`.toLocaleLowerCase("de-AT").includes(query.trim().toLocaleLowerCase("de-AT")));
  function exportList() {
    if (!report) return;
    const url = URL.createObjectURL(new Blob([usageCsv(report, items)], {type: "text/csv;charset=utf-8"}));
    const link = document.createElement("a"); link.href = url; link.download = "sevdesk-pruefliste.csv"; link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  return <section className="content-draft-panel sevdesk-projection" aria-label="Artikel zur Verwendungsprüfung">
    <h3>Artikel zur Verwendungsprüfung</h3>
    <p>Keine automatische Löschung. Fehlende Referenzen sind nur ein Prüfkandidat.</p>
    <button className="primary-button" type="button" onClick={load} disabled={busy}>{busy ? "Verwendung wird geprüft …" : "Verwendung prüfen"}</button>
    {error && <p role="alert" className="hint-error">{error}</p>}
    {report && <>
      <div className="projection-coverage"><strong>Datenabdeckung</strong><ul>{Object.entries(report.coverage).map(([key, complete]) => <li key={key} className={complete ? "coverage-ok" : "coverage-warning"}>{usageCoverageLabels[key] ?? key}: {complete ? "gelesen" : "nicht vollständig"}</li>)}</ul></div>
      {!!report.limitations?.length && <p>Historische Lagerbewegungen und gelöschte externe Belege sind nicht vollständig nachgewiesen. Keine Löschfreigabe.</p>}
      <p role="status">{Object.entries(usageStateLabels).map(([state, label]) => `${report.counts[state] ?? 0} ${label}`).join(" · ")} · {report.mapped_excluded} zugeordnete Artikel ausgenommen</p>
      <div className="projection-filters"><label>Prüfstatus<select value={filter} onChange={event => setFilter(event.target.value)}><option value="">Alle Artikel</option>{Object.entries(usageStateLabels).map(([state, label]) => <option value={state} key={state}>{label}</option>)}</select></label>
        <label>Suche nach SKU oder Titel<input value={query} onChange={event => setQuery(event.target.value)} placeholder="SKU, Titel, Part-ID"/></label></div>
      <p>{items.length} angezeigte Artikel</p>
      <ul className="projection-candidates">{items.map(item => <li key={item.part_id}>
        <strong>{item.sku || "Ohne SKU"} · {item.name || "Ohne Titel"}</strong>
        <small className={item.state === "used" || item.state === "protected" ? "coverage-ok" : "coverage-warning"}>{usageStateLabels[item.state]}</small>
        <p>Artikel {item.part_id} · Rechnungen: {report.coverage.InvoicePos ? item.references.InvoicePos : "?"} · Gutschriften: {report.coverage.CreditNotePos ? item.references.CreditNotePos : "?"} · Aufträge: {report.coverage.OrderPos ? item.references.OrderPos : "?"}</p>
        <p>Letzte Positionsanlage: {item.last_position_date ? new Date(`${item.last_position_date}T00:00:00`).toLocaleDateString("de-AT") : "unbekannt"} · Bestand: {item.stock ?? "unbekannt"}</p>
        <small>{item.reasons.map(reason => usageReasonLabels[reason] ?? reason).join(" · ")}</small>
      </li>)}</ul>
      <button type="button" className="projection-secondary" onClick={exportList} disabled={!items.length}>Prüfliste als CSV exportieren</button>
    </>}
  </section>;
}
