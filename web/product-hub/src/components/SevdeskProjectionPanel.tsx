import { useState } from "react";
import { api, ApiError } from "../api/client";
import type { SevdeskProjectionOperation, SevdeskProjectionPreview, SevdeskReviewCandidate } from "../api/types";

const fieldLabels: Record<string, string> = { name: "Name", text: "Belegtext", priceGross: "Bruttopreis" };
const stateLabels: Record<string, string> = {
  queued: "Auftrag gespeichert", dispatching: "Antwort ausstehend", confirmed: "sevDesk bestätigt",
  conflict: "Stand geändert – bitte neu vergleichen", needs_review: "Ausgang nicht bestätigt – nur Rücklesen",
};
const valueLabel = (field: string, value: string) => field === "priceGross" ?
  new Intl.NumberFormat("de-AT", { style: "currency", currency: "EUR" }).format(Number(value)) : value || "—";

export function SevdeskProjectionPanel({ variantId, onUnauthorized }: { variantId: string; onUnauthorized: () => void }) {
  const [preview, setPreview] = useState<SevdeskProjectionPreview | null>(null);
  const [operation, setOperation] = useState<SevdeskProjectionOperation | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [needsReload, setNeedsReload] = useState(false);
  function handleError(reason: unknown) {
    if (reason instanceof ApiError && reason.status === 401) onUnauthorized();
    setError(reason instanceof Error ? reason.message : String(reason));
  }
  async function reload() {
    setBusy(true); setError(""); setNeedsReload(true);
    try {
      const next = await api.getSevdeskProjection(variantId);
      setPreview(next); setOperation(next.operation); setNeedsReload(false);
    } catch (reason) { handleError(reason); }
    finally { setBusy(false); }
  }
  async function submit() {
    if (!preview || busy || needsReload) return;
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
  return <section className="content-draft-panel sevdesk-projection" aria-label="sevDesk Artikelabgleich">
    <h3>sevDesk · Artikelabgleich</h3>
    <p>Wix führt die Artikelstammdaten. Lager und Belege bleiben unverändert.</p>
    {preview && <>
      <p className="draft-source">{preview.sku} · Artikel {preview.part_id}</p>
      {Object.keys(preview.desired).map(field => <div className="sevdesk-compare" key={field}>
        <div><small>sevDesk aktuell · {fieldLabels[field] ?? field}</small><strong>{valueLabel(field, preview.actual[field] ?? "")}</strong></div>
        <div><small>Wix Soll · {fieldLabels[field] ?? field}</small><strong>{valueLabel(field, preview.desired[field])}</strong>{field in preview.changes && <small className="projection-difference">Abweichung</small>}</div>
      </div>)}
      {!changed.length && <p role="status" className="projection-success">Alle geprüften Felder stimmen überein.</p>}
      {!preview.can_write && <p>Schreibzugriff nicht freigegeben. Die Vorschau bleibt lesend.</p>}
      {changed.length > 0 && <p>Nur die angezeigten Abweichungen werden korrigiert. Der Zielartikel wird anschließend erneut gelesen.</p>}
    </>}
    {operation && <div className={`wix-operation ${operation.state === "confirmed" ? "wix-operation-confirmed" : ""}`} role="status">
      {stateLabels[operation.state] ?? operation.state}
      {pending && <button type="button" onClick={recheck} disabled={busy}>Auftrag prüfen</button>}
    </div>}
    {error && <p role="alert" className="hint-error">{error}</p>}
    <div className="edit-form-actions">
      {preview && changed.length > 0 && <button className="primary-button" type="button" disabled={busy || needsReload || pending || !preview.can_write} onClick={submit}>Geprüfte Korrektur ausführen</button>}
      <button type="button" className={preview ? "projection-secondary" : "primary-button"} disabled={busy} onClick={reload}>{busy ? "Abgleich läuft …" : preview ? "Aktuellen Stand neu laden" : "Artikel vergleichen"}</button>
    </div>
  </section>;
}

export function SevdeskCandidateReview({ onUnauthorized }: { onUnauthorized: () => void }) {
  const [items, setItems] = useState<SevdeskReviewCandidate[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function load() {
    setBusy(true); setError(""); setItems(null);
    try { setItems(await api.getSevdeskReviewCandidates()); }
    catch (reason) {
      if (reason instanceof ApiError && reason.status === 401) onUnauthorized();
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally { setBusy(false); }
  }
  return <section className="content-draft-panel sevdesk-projection" aria-label="Artikel zur Prüfung">
    <h3>Artikel zur Prüfung</h3>
    <p>Nicht zugeordnet bedeutet nicht unbenutzt. Verwendungsprüfung erforderlich; keine automatische Löschung.</p>
    <button className="projection-secondary" type="button" onClick={load} disabled={busy}>{busy ? "Prüfliste wird geladen …" : "Prüfliste laden"}</button>
    {error && <p role="alert" className="hint-error">{error}</p>}
    {items && <><p role="status">{items.length} nicht zugeordnete Artikel</p><ul className="projection-candidates">
      {items.map(item => <li key={item.part_id}><strong>{item.sku || "Ohne SKU"} · {item.name || "Ohne Titel"}</strong><small>Artikel {item.part_id} · Verwendung unbekannt</small></li>)}
    </ul></>}
  </section>;
}
