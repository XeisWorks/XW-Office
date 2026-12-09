import { useState } from "react";
import { Link } from "react-router-dom";
import { api, ApiError } from "../api/client";
import type { WixBatchImportItem, WixOnlyProduct, WixOnlyVariant } from "../api/types";
import { useApi } from "../hooks/useApi";

export default function WixReconciliationPage({ onUnauthorized }: { onUnauthorized: () => void }) {
  const [reload, setReload] = useState(0);
  const [showDeferred, setShowDeferred] = useState(false);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState("");
  const [selected, setSelected] = useState<string[]>([]);
  const [batchResults, setBatchResults] = useState<WixBatchImportItem[]>([]);
  const result = useApi(() => api.getWixOnlyReconciliation(showDeferred), [reload, showDeferred], onUnauthorized);
  const eligible = (result.data?.items ?? []).filter(item => item.import_eligible);
  const selection = eligible.filter(item => selected.includes(item.external_id));
  const unavailable = Boolean(busy || result.loading || result.error);

  async function importSelection() {
    if (unavailable || !selection.length || !window.confirm(`${selection.length} Wix-Produkte oder fehlende Varianten in den Hub übernehmen? Wix und sevDesk bleiben unverändert.`)) return;
    const names = new Map(selection.map(item => [item.external_id, item.name]));
    setBusy("batch"); setMessage(""); setBatchResults([]);
    try {
      const rows = await api.importWixCatalogBatch(selection.map(item => item.external_id));
      setBatchResults(rows.map(row => ({...row, product_name: row.product_name || names.get(row.external_id) || row.external_id})));
      setSelected([]);
      setReload(value => value + 1);
    } catch (error) { handleError(error); }
    finally { setBusy(""); }
  }

  function handleError(error: unknown) {
    if (error instanceof ApiError && error.status === 401) onUnauthorized();
    setMessage(error instanceof Error ? error.message : String(error));
  }

  async function link(productId: string, externalId: string, sku: string, variantExternalId?: string) {
    if (!window.confirm(`Wix-SKU ${sku} mit dem vorgeschlagenen Hub-Produkt verknüpfen? Wix selbst wird nicht geändert.`)) return;
    setBusy(`${externalId}:${variantExternalId || "product"}`);
    try {
      await api.linkWixOnlyReconciliation(productId, externalId, sku, variantExternalId);
      setMessage(`Wix-SKU ${sku} wurde mit dem Hub verknüpft.`);
      setReload((value) => value + 1);
    } catch (error) { handleError(error); }
    finally { setBusy(""); }
  }

  async function importParent(externalId: string, sku: string, name: string, extend = false) {
    if (!window.confirm(
      extend ? "Nur fehlende Varianten übernehmen? Bestehende Daten, Wix und sevDesk bleiben unverändert." : "Gesamtes Wix-Produkt mit Varianten, Texten und Medien übernehmen? Wix und sevDesk bleiben unverändert.",
    )) return;
    setBusy(`${externalId}:product`);
    try {
      const created = await api.importWixOnlyReconciliation(externalId, sku, name);
      setMessage(extend ? `Fehlende Varianten von ${created.product_name} wurden ergänzt. Bestehende Daten blieben unverändert.` : `Wix-Produkt ${created.product_name} wurde in den Hub übernommen. Ungeklärte Artikel- und Steuerdaten bleiben zur Prüfung offen.`);
      setReload((value) => value + 1);
    } catch (error) { handleError(error); }
    finally { setBusy(""); }
  }

  async function setDisposition(
    externalId: string,
    disposition: "active" | "deferred" | "ignored",
    variantExternalId?: string,
  ) {
    const key = `${externalId}:${variantExternalId || "product"}`;
    const label = disposition === "ignored" ? "dauerhaft ausblenden" : disposition === "deferred" ? "30 Tage zurückstellen" : "wieder in die Arbeitsliste aufnehmen";
    if (!window.confirm(`${label}? Wix wird dabei nicht geändert.`)) return;
    setBusy(key);
    try {
      const deferredUntil = disposition === "deferred"
        ? new Date(Date.now() + 30 * 24 * 60 * 60 * 1000).toISOString()
        : undefined;
      await api.setWixOnlyReconciliationDisposition(externalId, disposition, variantExternalId, deferredUntil);
      setMessage(disposition === "ignored"
        ? "Position dauerhaft ausgeblendet. Sie bleibt über ‚Ausgeblendete anzeigen‘ wieder aktivierbar."
        : disposition === "deferred"
          ? "Position wurde für 30 Tage zurückgestellt. Wix blieb unverändert."
          : "Position ist wieder in der regulären Arbeitsliste.");
      setReload((value) => value + 1);
    } catch (error) { handleError(error); }
    finally { setBusy(""); }
  }

  function actions(entry: WixOnlyProduct | WixOnlyVariant, parentId: string, parentName: string, variant = false) {
    const sku = entry.sku;
    const variantId = variant ? entry.external_id : undefined;
    if (entry.disposition !== "active") return <div className="mapping-candidate-actions">
      <span className="hint">{entry.disposition === "ignored" ? "Dauerhaft ausgeblendet" : `Zurückgestellt bis ${new Date(entry.deferred_until!).toLocaleDateString("de-AT")}`}</span>
      <button type="button" disabled={unavailable} onClick={() => setDisposition(parentId, "active", variantId)}>Wieder aufnehmen</button>
    </div>;
    return <div className="mapping-candidate-actions">
      {sku && entry.suggested_hub_product_id
        ? <button type="button" disabled={unavailable} onClick={() => link(entry.suggested_hub_product_id!, parentId, sku, variantId)}>Mit {entry.suggested_hub_product_name} verknüpfen</button>
        : variant
        ? <span className="hint">Variante im Katalogabgleich übernehmen oder SKU-Zuordnung prüfen.</span>
        : <button className="primary-button" type="button" disabled={unavailable || !(entry as WixOnlyProduct).import_eligible} onClick={() => importParent(parentId, sku, entry.name || parentName)}>Gesamtes Produkt übernehmen</button>}
      {!sku && <span className="hint">Keine eigene SKU. Fehlende Artikelnummer bleibt zur Prüfung offen.</span>}
      <button type="button" disabled={unavailable} onClick={() => setDisposition(parentId, "deferred", variantId)}>In 30 Tagen prüfen</button>
      <button type="button" disabled={unavailable} onClick={() => setDisposition(parentId, "ignored", variantId)}>Dauerhaft ausblenden</button>
    </div>;
  }

  return <section className="wix-import-workspace">
    <Link to="/conflicts">← Zur Konfliktliste</Link>
    <div className="conflict-heading"><div><h1>Wix-Katalogabgleich</h1><p>Neue Produkte mit Text und Medien oder fehlende Varianten übernehmen. Kein Schreibvorgang in Wix oder sevDesk.</p></div><button className="wix-refresh-button" type="button" disabled={Boolean(busy || result.loading)} onClick={() => {setSelected([]);setReload((value) => value + 1);}}>Liste aktualisieren</button></div>
    {message && <p role="status" className="hint">{message}</p>}
    {result.loading && <p className="hint">Wix-Katalog wird geladen …</p>}
    {result.error && <p className="hint-error">{result.error}</p>}
    {result.data && <>
      <p className="hint">{result.data.total_products} Wix-Produkte mit offenen Zuordnungen · {result.data.total_variants} Wix-Varianten ohne eigene Hub-Verknüpfung</p>
      <label className="reconciliation-toggle"><input type="checkbox" disabled={unavailable} checked={showDeferred} onChange={(event) => {setSelected([]);setShowDeferred(event.target.checked);}} /> Ausgeblendete anzeigen ({result.data.deferred_items} zurückgestellt, {result.data.ignored_items} ignoriert)</label>
      <section className="content-draft-panel export-panel wix-batch-panel" aria-label="Mehrfachübernahme">
        <h2>Wix-Katalog übernehmen</h2><p>Nur ausgewählte neue Produkte oder fehlende Varianten. Die Eignung wird beim Import erneut geprüft.</p>
        <p className="draft-source">{selection.length} von {eligible.length} geeigneten Produkten ausgewählt · max. 50</p>
        <div className="edit-form-actions"><button className="projection-secondary" type="button" disabled={unavailable || !eligible.length} onClick={()=>setSelected(eligible.slice(0,50).map(item=>item.external_id))}>{eligible.length > 50 ? "Erste 50 geeignete auswählen" : "Geeignete auswählen"}</button>
        <button className="projection-secondary" type="button" disabled={unavailable || !selection.length} onClick={()=>setSelected([])}>Auswahl leeren</button>
        <button className="primary-button" type="button" disabled={unavailable || !selection.length} onClick={importSelection}>{busy === "batch" ? "Wird übernommen …" : `Auswahl übernehmen (${selection.length})`}</button></div>
      </section>
      {batchResults.length > 0 && <section className="content-draft-panel wix-batch-panel" aria-label="Import-Ergebnis"><h2>Ergebnis</h2><p role="status">{batchResults.filter(row=>row.state==="available").length} verfügbar · {batchResults.filter(row=>row.state!=="available").length} prüfen</p>
        <ul className="wix-batch-results">{batchResults.map(row=><li key={row.external_id}><strong>{row.product_name}</strong>{row.state === "available" && row.product_id ? <Link to={`/products/${row.product_id}`}>Im Hub verfügbar · öffnen</Link> : <span>{row.state === "review" ? "Zuordnung prüfen" : "Später erneut versuchen"}: {row.reason}</span>}</li>)}</ul>
      </section>}
      <div className="reconciliation-list wix-catalog-workspace">{result.data.items.map((item) => <article className="mapping-comparison" key={item.external_id}>
        <h2>{item.name || "Ohne Produktname"}</h2>
        {item.import_eligible ? <label className="wix-batch-choice"><input type="checkbox" checked={selected.includes(item.external_id)} disabled={unavailable || (!selected.includes(item.external_id) && selection.length >= 50)} onChange={event=>setSelected(current=>event.target.checked ? [...current,item.external_id] : current.filter(id=>id!==item.external_id))}/> {item.name || item.external_id} auswählen</label> : item.import_blocker && <p className="hint">{item.import_blocker}</p>}
        <div className="mapping-candidate"><div><strong>Wix-Produkt</strong><span>{item.sku || "ohne eigene SKU"}</span><span className="mapping-id">{item.external_id}</span></div>{item.parent_mapped ? <div className="mapping-candidate-actions"><strong>Bereits im Hub verknüpft</strong><span className="hint">Nur fehlende Varianten werden ergänzt. Bestehende Daten bleiben unverändert.</span><button className="primary-button" type="button" disabled={unavailable || !item.import_eligible} onClick={() => importParent(item.external_id, item.sku, item.name, true)}>Fehlende Varianten übernehmen</button>{item.disposition !== "active" && <button type="button" disabled={unavailable} onClick={() => setDisposition(item.external_id, "active")}>Wieder aufnehmen</button>}</div> : actions(item, item.external_id, item.name)}</div>
        {item.variants.length > 0 && <div className="mapping-candidate-list"><h3>Nicht einzeln verknüpfte Varianten</h3>{item.variants.map((variant) => <div className="mapping-candidate" key={variant.external_id}><div><strong>{variant.name || "Variante"}</strong><span>{variant.sku || "ohne SKU"}</span><span className="mapping-id">{variant.external_id}</span></div>{actions(variant, item.external_id, item.name, true)}</div>)}</div>}
      </article>)}</div>
      {!result.data.items.length && <p className="hint">Alle aktuell erreichbaren Wix-Positionen sind verknüpft.</p>}
    </>}
  </section>;
}
