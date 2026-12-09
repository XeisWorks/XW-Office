import { useEffect, useState } from "react";
import { api, ApiError } from "../api/client";
import type { WixEditOperation, WixEditPreview } from "../api/types";

interface Props {
  productId: string;
  proposal: { description: string; bulletPoints: string[] } | null;
  onConfirmed: () => void;
  onUnauthorized: () => void;
  onDirtyChange?: (dirty: boolean) => void;
}
const labels: Record<string, string> = {
  queued: "Auftrag gespeichert", dispatching: "Wix-Antwort ausstehend",
  confirmed: "Wix bestätigt", conflict: "Wix wurde geändert",
  needs_review: "Ausgang nicht bestätigt",
};

export default function WixShopEditor({ productId, proposal, onConfirmed, onUnauthorized, onDirtyChange }: Props) {
  const [preview, setPreview] = useState<WixEditPreview | null>(null);
  const [values, setValues] = useState<Record<string, string | boolean>>({});
  const [operation, setOperation] = useState<WixEditOperation | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [needsReload, setNeedsReload] = useState(false);
  const [allowReplacement, setAllowReplacement] = useState(false);

  function handleError(reason: unknown) {
    if (reason instanceof ApiError && reason.status === 401) onUnauthorized();
    setError(reason instanceof Error ? reason.message : String(reason));
  }

  async function reload(keepDraft: boolean) {
    setBusy(true); setError("");
    try {
      const source = await api.getWixEditPreview(productId);
      const changed = Object.fromEntries(Object.entries(values).filter(([key, value]) =>
        preview && key in preview.values && value !== preview.values[key]));
      setPreview(source); setOperation(source.pending);
      setValues(keepDraft ? { ...source.values, ...changed } : {
        ...source.values,
        ...(source.pending && !source.pending.variant_id && !source.pending.metadata_edit && !source.pending.category_edit && !source.pending.gallery_edit && !source.pending.media_upload && !source.pending.digital_assign && ["conflict", "needs_review"].includes(source.pending.state) ? source.pending.changes : {}),
        ...(proposal ? { description: proposal.description } : {}),
      });
      setNeedsReload(false);
      setAllowReplacement(false);
    } catch (reason) { handleError(reason); }
    finally { setBusy(false); }
  }

  useEffect(() => {
    let current = true;
    setBusy(true);
    api.getWixEditPreview(productId).then((source) => {
      if (!current) return;
      setPreview(source); setOperation(source.pending);
      setValues({
        ...source.values,
        ...(source.pending && !source.pending.variant_id && !source.pending.metadata_edit && !source.pending.category_edit && !source.pending.gallery_edit && !source.pending.media_upload && !source.pending.digital_assign && ["conflict", "needs_review"].includes(source.pending.state) ? source.pending.changes : {}),
        ...(proposal ? { description: proposal.description } : {}),
      });
    }).catch((reason: unknown) => {
      if (!current) return;
      if (reason instanceof ApiError && reason.status === 401) onUnauthorized();
      setError(reason instanceof Error ? reason.message : String(reason));
    }).finally(() => { if (current) setBusy(false); });
    return () => { current = false; };
  }, [productId, proposal, onUnauthorized]);

  const changes = Object.fromEntries(Object.entries(values).filter(([key, value]) =>
    preview && key in preview.values && value !== preview.values[key]));
  const pending = operation?.state === "queued" || operation?.state === "dispatching" || operation?.state === "needs_review";
  const descriptionChanged = "description" in changes;
  const hasUnsavedChanges = !pending && Object.keys(changes).length > 0;
  useEffect(() => { onDirtyChange?.(hasUnsavedChanges); }, [hasUnsavedChanges, onDirtyChange]);

  async function submit() {
    if (!preview || busy || needsReload) return;
    setBusy(true); setError("");
    try {
      const result = await api.submitWixEdit(productId, {
        expected_row_version: preview.row_version, base_token: preview.base_token, changes,
        ...(proposal && descriptionChanged ? { bullet_points: proposal.bulletPoints } : {}),
      });
      setOperation(result);
      if (result.state === "confirmed") {
        onConfirmed();
        await reload(false);
      } else setNeedsReload(true);
    } catch (reason) { handleError(reason); setNeedsReload(true); }
    finally { setBusy(false); }
  }
  async function recheck() {
    setBusy(true); setError("");
    try {
      const result = await api.recheckWixEdit(productId);
      setOperation(result);
      if (result?.state === "confirmed") {
        onConfirmed();
        await reload(false);
      }
    } catch (reason) { handleError(reason); }
    finally { setBusy(false); }
  }

  return <section className="content-draft-panel wix-shop-editor" aria-label="Wix Shop-Editor">
    <h3>Wix Shop-Editor</h3>
    <p>Wix führt die Shopdaten. Nur geänderte und geprüfte Felder werden gesendet.</p>
    {error && <p role="alert" className="hint-error">{error}</p>}
    {operation && <div className={`wix-operation wix-operation-${operation.state}`} role="status">
      <strong>{operation.digital_upload ? "Private Verkaufsdatei · " : operation.digital_assign ? "Digitaldatei-Zuordnung · " : operation.variant_id ? "Variantenauftrag · " : operation.metadata_edit ? "Stammdatenauftrag · " : operation.category_edit ? "Kategorieauftrag · " : operation.media_upload ? "Upload-Auftrag · " : operation.gallery_edit ? "Medienauftrag · " : ""}{labels[operation.state] ?? operation.state}</strong>
      <p>{operation.state === "confirmed" ? "Lokale Lesekopie aktualisiert." :
        operation.state === "conflict" || operation.state === "needs_review" ?
          "Entwurf bleibt erhalten. Kein automatischer neuer Schreibversuch." : "Erfolg erst nach Rücklesen."}</p>
      {operation.state !== "confirmed" && <button type="button" onClick={recheck} disabled={busy}>Status prüfen</button>}
    </div>}
    {preview && <>
      <p className="draft-source">Wix {preview.catalog_version.toUpperCase()} | Revision {preview.revision || "ohne Revision"}</p>
      {!preview.can_write && <p>Wix-Schreibzugriff ist deaktiviert.</p>}
      {preview.catalog_version === "v1" && <p>Wix V1 hat keine Revisionssperre. Vor und nach dem Senden wird zurückgelesen.</p>}
      {"name" in preview.values && <label>Wix-Name
        <small>Aktuell: {String(preview.values.name)}</small>
        <input value={String(values.name ?? "")} disabled={busy || pending || !preview.can_write}
          onChange={(e) => setValues({ ...values, name: e.target.value })}/>
      </label>}
      {"description" in preview.values && <label>Wix-Beschreibung
        <small className="wix-current-text">Aktuell: {String(preview.values.description || "(leer)")}</small>
        <textarea rows={5} value={String(values.description ?? "")} disabled={busy || pending || !preview.can_write}
          onChange={(e) => { setValues({ ...values, description: e.target.value }); setAllowReplacement(false); }}/>
      </label>}
      {descriptionChanged && <label className="wix-confirm-format">
        <input type="checkbox" checked={allowReplacement} onChange={(e) => setAllowReplacement(e.target.checked)}/>
        Vorhandene Formatierung durch den geprüften Text ersetzen.
      </label>}
      {"visible" in preview.values && <label>Sichtbarkeit
        <small>Aktuell: {preview.values.visible ? "Sichtbar" : "Verborgen"}</small>
        <select value={String(values.visible)} disabled={busy || pending || !preview.can_write}
          onChange={(e) => setValues({ ...values, visible: e.target.value === "true" })}>
          <option value="false">Verborgen</option><option value="true">Sichtbar</option>
        </select>
      </label>}
      <div className="edit-form-actions">
        <button type="button" disabled={busy || pending || needsReload || !preview.can_write ||
          !Object.keys(changes).length || (descriptionChanged && !allowReplacement) || ("name" in changes && !String(changes.name).trim())}
          onClick={submit}>Geprüfte Änderungen nach Wix senden</button>
        <button type="button" className="link-button" disabled={busy} onClick={() => reload(true)}>Wix-Stand neu laden</button>
      </div>
    </>}
    {!preview && <button type="button" disabled={busy} onClick={() => reload(false)}>{busy ? "Lade Wix-Stand..." : "Wix-Stand laden"}</button>}
  </section>;
}
