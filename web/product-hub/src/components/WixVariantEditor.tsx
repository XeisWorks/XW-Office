import { useEffect, useState, type ReactNode } from "react";
import { api, ApiError } from "../api/client";
import type { ProductVariant, WixEditOperation, WixVariantEditPreview } from "../api/types";
import WixDigitalFileEditor from "./WixDigitalFileEditor";
import { variantChanges } from "../utils/variantReview";

type Values = Record<string, string | boolean>;
const pendingStates = ["queued", "dispatching", "needs_review"];
const stateLabels: Record<string, string> = {
  queued: "Variantenauftrag gespeichert", dispatching: "Wix-Antwort ausstehend",
  confirmed: "Wix bestätigt", conflict: "Wix wurde geändert", needs_review: "Ausgang nicht bestätigt",
};


interface Props {
  productId: string;
  productType?: string;
  variants: ProductVariant[];
  onConfirmed: () => void;
  onUnauthorized: () => void;
}

function ReviewField({ label, current, children }: { label: string; current: string; children: ReactNode }) {
  return <label className="wix-variant-field"><strong>{label}</strong><small>Wix aktuell: {current}</small>{children}</label>;
}

function display(value: unknown, unit: string) {
  return value === undefined ? "Nicht bestätigt" : `${String(value).replace(".", ",")} ${unit}`;
}

export default function WixVariantEditor({ productId, productType, variants, onConfirmed, onUnauthorized }: Props) {
  const [selected, setSelected] = useState("");
  const [digitalMode,setDigitalMode]=useState(false);
  const variant = variants.find(item => item.id === selected);
  return <section className="wix-variant-editor" aria-label="Wix Variantenbearbeitung">
    <p className="wix-variant-eyebrow">WIX · VARIANTENBEARBEITUNG</p>
    <h2>Verkaufsdaten bearbeiten</h2>
    <p>Wix führt Preis, Versandgewicht und Sichtbarkeit. Andere Varianten bleiben unverändert.</p>
    {variants.length === 0 ? <p>Eine eindeutige Wix-Variantenverknüpfung ist erforderlich. Prüfe die Kanalzuordnungen.</p> :
      <label className="wix-variant-selector">Variante
        <select aria-label="Variante" value={variant ? selected : ""} onChange={e => {setSelected(e.target.value);setDigitalMode(false);}}>
          <option value="">Variante auswählen</option>
          {variants.map(item => <option key={item.id} value={item.id}>{item.sku}{item.name ? ` · ${item.name}` : ""}</option>)}
        </select>
      </label>}
    {variant && productType === "digital" && <button type="button" className="wix-refresh-button" onClick={()=>setDigitalMode(!digitalMode)}>{digitalMode?"Verkaufsdaten bearbeiten":"Digitale Verkaufsdatei verwalten"}</button>}
    {variant && digitalMode && <WixDigitalFileEditor key={variant.id} productId={productId} variantId={variant.id} sku={variant.sku} onConfirmed={onConfirmed} onUnauthorized={onUnauthorized}/>}
    {variant && !digitalMode && <VariantReview key={variant.id} productId={productId} variantId={variant.id}
      onConfirmed={onConfirmed} onUnauthorized={onUnauthorized}/>}
  </section>;
}

function VariantReview({ productId, variantId, onConfirmed, onUnauthorized }: Omit<Props, "variants"> & { variantId: string }) {
  const [preview, setPreview] = useState<WixVariantEditPreview | null>(null);
  const [values, setValues] = useState<Values>({});
  const [operation, setOperation] = useState<WixEditOperation | null>(null);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  const [reviewed, setReviewed] = useState(false);
  const [stale, setStale] = useState(false);

  function initialValues(source: WixVariantEditPreview): Values {
    const stored = source.pending?.variant_id === variantId && !source.pending.metadata_edit && !source.pending.digital_upload && !source.pending.digital_assign && source.pending.state !== "confirmed" ? source.pending.changes : undefined;
    return { ...source.values, ...stored };
  }

  useEffect(() => {
    let active = true;
    api.getWixVariantEditPreview(productId, variantId).then(source => {
      if (!active) return;
      setPreview(source); setOperation(source.pending);
      const stored = source.pending?.variant_id === variantId && !source.pending.metadata_edit && !source.pending.digital_upload && !source.pending.digital_assign && source.pending.state !== "confirmed" ? source.pending.changes : undefined;
      setValues({ ...source.values, ...stored });
    }).catch((reason: unknown) => {
      if (!active) return;
      if (reason instanceof ApiError && reason.status === 401) onUnauthorized();
      setError(reason instanceof Error ? reason.message : String(reason));
    }).finally(() => { if (active) setBusy(false); });
    return () => { active = false; };
  }, [productId, variantId, onUnauthorized]);

  function handleError(reason: unknown) {
    if (reason instanceof ApiError && reason.status === 401) onUnauthorized();
    setError(reason instanceof Error ? reason.message : String(reason));
  }

  async function reload(keepDraft: boolean) {
    setBusy(true); setError(""); setReviewed(false);
    try {
      const source = await api.getWixVariantEditPreview(productId, variantId);
      const semanticEdits = preview ? variantChanges(values, preview) : null;
      const edited = Object.fromEntries(Object.entries(values).filter(([key, value]) =>
        preview && (semanticEdits ? key in semanticEdits : value !== preview.values[key])));
      setPreview(source); setOperation(source.pending);
      setValues(keepDraft ? { ...initialValues(source), ...edited } : initialValues(source));
      setStale(false);
    } catch (reason) { handleError(reason); setStale(true); }
    finally { setBusy(false); }
  }

  const changes = preview ? variantChanges(values, preview) : null;
  const pending = !!operation && pendingStates.includes(operation.state);
  const disabled = busy || pending || !preview?.can_write;
  const set = (key: string, value: string | boolean) => {
    setValues(previous => ({ ...previous, [key]: value })); setReviewed(false);
  };

  async function submit() {
    if (!preview || !changes || !reviewed || disabled || stale || !Object.keys(changes).length) return;
    setBusy(true); setError(""); setReviewed(false);
    try {
      const result = await api.submitWixVariantEdit(productId, variantId, {
        expected_row_version: preview.row_version, expected_variant_row_version: preview.variant_row_version,
        base_token: preview.base_token, changes,
      });
      setOperation(result); setStale(true);
      if (result.state === "confirmed") { onConfirmed(); await reload(false); }
    } catch (reason) { handleError(reason); setStale(true); }
    finally { setBusy(false); }
  }

  async function recheck() {
    setBusy(true); setError(""); setReviewed(false);
    try {
      const result = await api.recheckWixEdit(productId);
      setOperation(result);
      if (result?.state === "confirmed") { onConfirmed(); await reload(false); }
      else if (result?.state === "conflict") { await reload(true); }
    } catch (reason) { handleError(reason); }
    finally { setBusy(false); }
  }

  return <form className="wix-variant-review-form" onSubmit={e => { e.preventDefault(); void submit(); }}>
    {error && <p role="alert" className="hint-error">{error}</p>}
    {operation && <div className={`wix-operation wix-operation-${operation.state}`} role="status">
      <strong>{operation.digital_upload || operation.digital_assign ? "Digitale Verkaufsdatei · " + stateLabels[operation.state] : operation.variant_id === variantId ? stateLabels[operation.state] : "Anderer Wix-Auftrag · " + stateLabels[operation.state]}</strong>
      <p>{operation.state === "confirmed" ? "Lokale Lesekopie aktualisiert." :
        operation.state === "conflict" ? "Wix-Stand neu laden und Änderungen erneut prüfen." :
        operation.state === "needs_review" ? "Kein automatischer neuer Schreibversuch. Rückbestätigung prüfen." :
          "Auftrag gespeichert. Erfolg erst nach vollständiger Wix-Rückbestätigung."}</p>
      {operation.state !== "confirmed" && <button className="wix-refresh-button" type="button" disabled={busy} onClick={recheck}>Status prüfen</button>}
    </div>}
    {preview ? <>
      <p className="wix-variant-source">Wix {preview.catalog_version.toUpperCase()} · Revision {preview.revision} · SKU {preview.sku}</p>
      {!preview.can_write && <p>Wix-Schreibzugriff ist deaktiviert oder die Währung ist nicht bestätigt.</p>}
      <ReviewField label="Bruttopreis (EUR)" current={display(preview.values.price_gross, "EUR")}>
        <input aria-label="Bruttopreis (EUR)" inputMode="decimal" value={String(values.price_gross ?? "")}
          disabled={disabled} onChange={e => set("price_gross", e.target.value)}/>
      </ReviewField>
      {preview.can_edit_weight && <ReviewField label="Versandgewicht (g)" current={display(preview.values.weight_grams, "g")}>
        <input aria-label="Versandgewicht (g)" inputMode="decimal" value={String(values.weight_grams ?? "")}
          disabled={disabled} onChange={e => set("weight_grams", e.target.value)}/>
      </ReviewField>}
      <ReviewField label="Wix-Variantensichtbarkeit" current={preview.values.variant_visible ? "Sichtbar" : "Verborgen"}>
        <select aria-label="Wix-Variantensichtbarkeit" value={String(values.variant_visible ?? false)}
          disabled={disabled || preview.can_edit_visibility === false} onChange={e => set("variant_visible", e.target.value === "true")}>
          <option value="true">Sichtbar</option><option value="false">Verborgen</option>
        </select>
        {preview.can_edit_visibility === false && <small>Bei Einzelprodukten gilt die Sichtbarkeit des Hauptprodukts. Ändere sie unter Wix-Shop bearbeiten.</small>}
      </ReviewField>
      {!changes && <p className="hint-error" role="alert">Bitte gültige nichtnegative Beträge eingeben (Preis: max. 2, Gewicht: max. 3 Nachkommastellen).</p>}
      <div className="wix-variant-field">
        <label className="wix-variant-confirm"><input type="checkbox" checked={reviewed}
          disabled={disabled || stale || !changes || !Object.keys(changes).length} onChange={e => setReviewed(e.target.checked)}/> Änderungen geprüft</label>
        <small>Auftrag wird gespeichert. Erst vollständige Wix-Rückbestätigung aktualisiert den Hub.</small>
      </div>
      <button type="submit" className="primary-button wix-variant-submit"
        disabled={disabled || stale || !reviewed || !changes || !Object.keys(changes).length}>Geprüften Variantenauftrag speichern</button>
    </> : busy && <p role="status">Lade Wix-Stand …</p>}
    <button type="button" className="link-button wix-variant-reload" disabled={busy}
      onClick={() => reload(true)}>Wix-Stand neu laden</button>
  </form>;
}
