import { useEffect, useState } from "react";
import { api, ApiError } from "../api/client";
import type { WixCategoryPreview, WixEditOperation, WixMetadataCategory } from "../api/types";

interface Props {
  productId: string;
  onConfirmed: () => void;
  onUnauthorized: () => void;
  onDirtyChange: (dirty: boolean) => void;
}
type Selection = {categoryId: string; add: boolean};
const pendingStates = ["queued", "dispatching", "needs_review"];
const labels = {queued: "Auftrag gespeichert", dispatching: "Wix-Antwort ausstehend", confirmed: "Wix bestätigt",
  conflict: "Wix-Stand geändert", needs_review: "Ausgang nicht bestätigt"};

export default function WixCategoryEditor({productId, onConfirmed, onUnauthorized, onDirtyChange}: Props) {
  const [preview, setPreview] = useState<WixCategoryPreview | null>(null);
  const [operation, setOperation] = useState<WixEditOperation | null>(null);
  const [selection, setSelection] = useState<Selection | null>(null);
  const [query, setQuery] = useState("");
  const [reviewed, setReviewed] = useState(false);
  const [busy, setBusy] = useState(true);
  const [stale, setStale] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    api.getWixCategories(productId).then(source => {
      if (!active) return;
      setPreview(source); setOperation(source.pending);
    }).catch((reason: unknown) => {
      if (!active) return;
      if (reason instanceof ApiError && reason.status === 401) onUnauthorized();
      setError(reason instanceof Error ? reason.message : String(reason));
    }).finally(() => {if (active) setBusy(false);});
    return () => {active = false;};
  }, [productId, onUnauthorized]);
  const pending = !!operation && pendingStates.includes(operation.state);
  const dirty = !!selection && !pending;
  useEffect(() => onDirtyChange(dirty), [dirty, onDirtyChange]);
  const disabled = busy || pending || !preview?.can_write || stale;
  const members = new Set(preview?.direct_category_ids ?? []);
  const categories = preview?.categories ?? [];
  const selected = categories.find(category => category.id === selection?.categoryId);
  const valid = !!selection && !!selected && selection.categoryId !== preview?.system_category_id &&
    (selection.add || selection.categoryId !== preview?.main_category_id) && selection.add !== members.has(selection.categoryId);

  function report(reason: unknown) {
    if (reason instanceof ApiError && reason.status === 401) onUnauthorized();
    setError(reason instanceof Error ? reason.message : String(reason));
  }
  async function reload(check = false) {
    setBusy(true); setError(""); setReviewed(false);
    try {
      if (check) {
        const result = await api.recheckWixEdit(productId);
        setOperation(result);
        if (result?.state === "confirmed") {onConfirmed(); setSelection(null);}
      }
      const source = await api.getWixCategories(productId);
      setPreview(source); setOperation(source.pending); setStale(false);
      if (source.pending?.state === "confirmed" && source.pending.event_id !== operation?.event_id) {
        onConfirmed(); setSelection(null);
      }
    } catch (reason) {report(reason); setStale(true);}
    finally {setBusy(false);}
  }
  async function submit() {
    if (!preview || !selection || !valid || !reviewed || disabled) return;
    setBusy(true); setReviewed(false); setError("");
    try {
      const result = await api.submitWixCategory(productId, {
        expected_row_version: preview.row_version, base_token: preview.base_token,
        category_id: selection.categoryId, add: selection.add,
      });
      setOperation(result); setSelection(null); setStale(true);
      if (result.state === "confirmed") {onConfirmed(); await reload();}
    } catch (reason) {report(reason); setStale(true);}
    finally {setBusy(false);}
  }
  function row(category: WixMetadataCategory, assigned: boolean) {
    const system = category.id === preview?.system_category_id;
    const primary = category.id === preview?.main_category_id;
    const protectedRow = system || (assigned && primary);
    const active = selection?.categoryId === category.id;
    return <div className="wix-category-row" key={category.id}>
      <div><strong>{category.name}</strong>
        <small>{category.path?.join(" / ")}{category.visible === false && " · ausgeblendet"}</small>
        <small>{system ? "Systemkategorie · geschützt" : primary ? "Hauptkategorie · geschützt" : assigned ? "Direkt zugewiesen" : "Nicht zugewiesen"}</small></div>
      {!protectedRow && <button type="button" className="wix-metadata-secondary" aria-pressed={active}
        aria-label={(assigned ? "Entfernen: " : "Hinzufügen: ") + category.name} disabled={disabled}
        onClick={() => {setSelection({categoryId: category.id, add: !assigned}); setReviewed(false);}}>
        {assigned ? "Entfernen" : "Hinzufügen"}</button>}
    </div>;
  }
  const systemId = preview?.system_category_id;
  const assigned = categories.filter(category => members.has(category.id) && category.id !== systemId);
  const available = categories.filter(category => !members.has(category.id) && category.id !== systemId &&
    [category.name, category.id, ...(category.path ?? [])].join(" ").toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()));
  return <section className="wix-metadata-editor wix-category-editor" aria-label="Wix Kategorieverwaltung">
    <h2>Wix-Kategorien</h2><p>Direkte Zuordnungen ändern. Wix bleibt die Quelle.</p>
    {error && <p role="alert" className="hint-error">{error}</p>}
    {operation && <div className={`wix-operation wix-operation-${operation.state}`} role="status">
      <strong>{operation.category_edit ? "Kategorieauftrag" : "Anderer Wix-Auftrag"} · {labels[operation.state]}</strong>
      {operation.category_id && <p>{operation.add ? "Hinzufügen" : "Entfernen"}: {categories.find(category => category.id === operation.category_id)?.name ?? operation.category_id}</p>}
      {operation.state === "needs_review" && <p>Kein automatischer neuer Schreibversuch. Rückbestätigung prüfen.</p>}
      {operation.state !== "confirmed" && <button type="button" disabled={busy} className="wix-refresh-button" onClick={() => void reload(true)}>Status prüfen</button>}
    </div>}
    {busy && !preview && <p role="status">Lade Wix-Stand …</p>}
    {preview && <>
      {!preview.can_write && <p>Wix-Schreibzugriff ist deaktiviert.</p>}
      <div className="wix-category-panel"><h3>Aktuell zugewiesen</h3>
        {systemId && row({id: systemId, name: "Alle Produkte", visible: true}, true)}
        {assigned.map(category => row(category, true))}
        <p>Die Hauptkategorie kann unter Marke, Kategorie &amp; Infos geändert werden.</p>
      </div>
      <div className="wix-category-panel"><h3>Kategorien suchen</h3>
        <input aria-label="Kategorien suchen" placeholder="Name oder Kategorie-ID" value={query} onChange={event => setQuery(event.target.value)}/>
        <div className="wix-category-results">{available.map(category => row(category, false))}
          {!available.length && <p>Keine passenden verfügbaren Kategorien.</p>}</div>
      </div>
      {selection && <form className="wix-category-panel" onSubmit={event => {event.preventDefault(); void submit();}}>
        <h3>Änderung prüfen</h3>
        <div className="wix-variant-field"><strong>{selected?.name ?? selection.categoryId}</strong>
          <small>{selection.add ? "Nicht zugewiesen" : "Direkt zugewiesen"}</small>
          <div className="wix-category-row">{selection.add ? "Direkt zugewiesen" : "Nicht zugewiesen"}</div></div>
        {!valid && <p role="alert">Der aktuelle Wix-Stand erlaubt diese Änderung nicht mehr. Bitte neu auswählen.</p>}
        <label className="wix-variant-confirm"><input type="checkbox" checked={reviewed} disabled={disabled || !valid}
          onChange={event => setReviewed(event.target.checked)}/> Ich bestätige die genaue Änderung.</label>
        <button type="submit" className="primary-button wix-variant-submit" disabled={disabled || !valid || !reviewed}>Geprüften Wix-Auftrag erstellen</button>
        <button type="button" className="wix-metadata-secondary" disabled={busy} onClick={() => {setSelection(null); setReviewed(false);}}>Auswahl verwerfen</button>
      </form>}
    </>}
    <button type="button" className="link-button wix-variant-reload" disabled={busy} onClick={() => void reload()}>Wix-Stand neu laden</button>
  </section>;
}
