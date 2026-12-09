import { useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { api, ApiError } from "../api/client";
import { useApi } from "../hooks/useApi";
import type { CatalogExportPreview, CatalogExportSpec } from "../api/types";

const columns = (...pairs: [string, string][]) => pairs.map(([field, label]) => ({field, label}));
const presets: Record<string, CatalogExportSpec> = {
  "Händlerpreisliste": {grain: "variant", scope: "wix_linked", format: "xlsx", delimiter: ";", price_list: "B2B_EUR", price_basis: "net", columns: columns(["sku", "Artikelnummer"], ["title", "Titel"], ["isbn", "ISBN"], ["options", "Ausgabe"], ["price", "Händlerpreis"], ["currency", "Währung"], ["price_basis", "Preisbasis"])},
  "Marketing-Links": {grain: "product", scope: "wix_linked", format: "csv", delimiter: ";", price_list: "RETAIL_EUR", price_basis: "gross", columns: columns(["sku", "Artikelnummer"], ["title", "Titel"], ["short_description", "Kurztext"], ["cover_url", "Cover"], ["video_url", "Video"], ["sample_url", "Beispielseiten"])},
  "Marketingpaket": {grain: "product", scope: "wix_linked", format: "zip", delimiter: ";", price_list: "RETAIL_EUR", price_basis: "gross", columns: columns(["sku", "Artikelnummer"], ["title", "Titel"], ["short_description", "Kurztext"], ["video_url", "Video"])},
  "Datenprüfung": {grain: "variant", scope: "internal_audit", format: "json", delimiter: ";", price_list: "RETAIL_EUR", price_basis: "gross", columns: columns(["sku", "SKU"], ["title", "Titel"], ["product_id", "Produkt-ID"], ["variant_id", "Varianten-ID"], ["wix_parent_id", "Wix-Produkt-ID"], ["wix_variant_id", "Wix-Varianten-ID"], ["sevdesk_id", "sevDesk-ID"], ["wix_state", "Wix-Sync"], ["sevdesk_state", "sevDesk-Sync"])},
};
const PROFILE_KEY = "xw_catalog_export_profiles_v1";
function loadProfiles(): Record<string, CatalogExportSpec> {
  try {
    const saved = JSON.parse(localStorage.getItem(PROFILE_KEY) ?? "{}");
    if (!saved || typeof saved !== "object" || Array.isArray(saved)) return {};
    return Object.fromEntries(Object.entries(saved).filter(([name, value]) => {
      if (!name || Object.hasOwn(presets, name) || !value || typeof value !== "object") return false;
      const candidate = value as CatalogExportSpec;
      return ["product", "variant"].includes(candidate.grain) && ["wix_linked", "historical", "unlinked", "internal_audit"].includes(candidate.scope) &&
        ["csv", "xlsx", "json", "zip"].includes(candidate.format) && Array.isArray(candidate.columns) && candidate.columns.length > 0 &&
        candidate.columns.every(c => c && typeof c.field === "string" && typeof c.label === "string");
    })) as Record<string, CatalogExportSpec>;
  } catch {return {};}
}
const warnings: Record<string, string> = { historical_products_excluded: "Historische Wix-Produkte ausgeschlossen", historical_variants_excluded: "Historische Wix-Varianten ausgeschlossen", missing_or_ambiguous_price: "Keine eindeutigen Preise in gewählter Liste/Basis", price_range_required: "Unterschiedliche Variantenpreise – Preis-min/max-Spalten verwenden", unlinked_products_excluded: "Nicht verknüpfte Produkte ausgeschlossen", unlinked_variants_excluded: "Nicht verknüpfte Varianten ausgeschlossen", selected_products_unavailable: "Ausgewählte Produkte nicht verfügbar", missing_cover_url: "Freigegebene Cover-Links fehlen", missing_video_url: "Freigegebene Video-Links fehlen", missing_sample_url: "Freigegebene Beispielseiten-Links fehlen", missing_approved_cover: "Freigegebene Cover-Datei fehlt", missing_approved_sample: "Freigegebene Beispielseiten-Datei fehlt" };

export default function CatalogExportPage({onUnauthorized}: {onUnauthorized: () => void}) {
  const location = useLocation();
  const desktopProduct = new URLSearchParams(location.search).get("product_id");
  const selection = (location.state ?? (desktopProduct && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(desktopProduct) ? {selectedIds:[desktopProduct]} : {})) as {search?: string; status?: string; selectedIds?: string[]; total?: number; scope?: CatalogExportSpec["scope"]};
  const initialScope = selection.scope === "historical" || selection.scope === "unlinked" || selection.scope === "internal_audit" ? selection.scope : "wix_linked";
  const initialProfile = initialScope === "wix_linked" ? "Händlerpreisliste" : "Datenprüfung";
  const [source, setSource] = useState(selection.selectedIds?.length ? "selected" : "filter");
  const [spec, setSpec] = useState<CatalogExportSpec>(() => ({...presets[initialProfile],scope:initialScope}));
  const [localProfiles] = useState(loadProfiles);
  const [profileReload, setProfileReload] = useState(0);
  const [profile, setProfile] = useState(initialProfile);
  const [profileName, setProfileName] = useState("");
  const [newField, setNewField] = useState("");
  const [columnsOpen, setColumnsOpen] = useState(() => !window.matchMedia("(max-width: 640px)").matches);
  const [preview, setPreview] = useState<CatalogExportPreview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const options = useApi(api.getCatalogExportOptions, [], onUnauthorized);
  const shared = useApi(api.getCatalogExportProfiles, [profileReload], onUnauthorized);
  const saved = {...localProfiles, ...Object.fromEntries((shared.data ?? []).map(item => [item.name, item.spec]))};
  const fields = options.data?.fields ?? {};
  function change(patch: Partial<CatalogExportSpec>) {setSpec(current => ({...current, ...patch})); setPreview(null); setMessage("");}
  function selectProfile(name: string) {setProfile(name); setSpec(presets[name] ?? saved[name]); setPreview(null); setMessage(""); if (window.matchMedia("(max-width: 640px)").matches) setColumnsOpen(false);}
  async function saveProfile() {
    const name = profileName.trim(); if (!name || Object.hasOwn(presets, name)) return;
    const existing = shared.data?.find(item => item.name.toLocaleLowerCase("de-AT") === name.toLocaleLowerCase("de-AT"));
    setBusy(true); setError("");
    try {const result = await api.saveCatalogExportProfile(name, spec, existing?.version); setProfile(result.name); setMessage("Profil geräteübergreifend gespeichert."); setProfileName(""); setProfileReload(n => n + 1);}
    catch (reason) {handleError(reason); setProfileReload(n => n + 1);}
    finally {setBusy(false);}
  }
  function move(index: number, delta: number) {const next = [...spec.columns]; [next[index], next[index + delta]] = [next[index + delta], next[index]]; change({columns: next});}
  function currentRequest(): CatalogExportSpec {
    const {grain, scope, format, delimiter, price_list, price_basis, columns} = spec;
    return {grain, scope, format, delimiter, price_list, price_basis, columns,
      ...(source === "selected" ? {selected_ids: selection.selectedIds ?? []} : source === "filter" ? {search: selection.search || undefined, status: selection.status || undefined} : {})};
  }
  function handleError(reason: unknown) {if (reason instanceof ApiError && reason.status === 401) onUnauthorized(); setError(reason instanceof Error ? reason.message : String(reason));}
  async function makePreview() {setBusy(true); setError(""); setMessage(""); setPreview(null); try {setPreview(await api.previewCatalogExport(currentRequest()));} catch (reason) {handleError(reason);} finally {setBusy(false);}}
  async function download() {
    if (!preview) return;
    setBusy(true); setError("");
    try {const blob = await api.downloadCatalogExport(currentRequest(), preview.token); const url = URL.createObjectURL(blob); const a = document.createElement("a"); a.href = url; a.download = `xw-katalog.${spec.format}`; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000); setMessage(`${preview.row_count} Zeilen exportiert.`);}
    catch (reason) {handleError(reason); setPreview(null);} finally {setBusy(false);}
  }
  const valid = (spec.format !== "zip" || spec.scope === "wix_linked") && spec.columns.length && spec.columns.every(c => c.label.trim()) && new Set(spec.columns.map(c => c.label.trim())).size === spec.columns.length;
  return <section className="catalog-export-workspace">
    <Link to="/products">← Zur Produktliste</Link>
    <section className="content-draft-panel export-panel"><h1>Katalog exportieren</h1><p>Interner Export aus dem Hub-Lesestand. Keine Shopänderungen und keine privaten Dateipfade.</p></section>
    <div className="export-grid">
      <section className="content-draft-panel export-panel" aria-label="Daten und Profil">
        <h3>1 · Daten &amp; Profil</h3>
        <label>Exportprofil<select aria-label="Exportprofil" disabled={busy} value={profile} onChange={e => selectProfile(e.target.value)}>{[...Object.keys(presets), ...Object.keys(saved)].map(name => <option key={name}>{name}</option>)}</select></label>
        <label>Datenbasis<select aria-label="Datenbasis" disabled={busy} value={spec.scope} onChange={e => change({scope: e.target.value as CatalogExportSpec["scope"]})}><option value="wix_linked">Wix-verknüpfter Katalog (Lesestand)</option><option value="historical">Historisch · in Wix nicht mehr vorhanden</option><option value="unlinked">Ohne Wix-Zuordnung</option><option value="internal_audit">Interne Datenprüfung (auch ohne Wix)</option></select></label>
        {spec.format === "zip" && spec.scope !== "wix_linked" && <p role="alert" className="hint-error">Marketing-ZIP benötigt den Wix-verknüpften Katalog. Bitte Datenbasis oder Format ändern.</p>}
        <label>Auswahl<select aria-label="Auswahl" disabled={busy} value={source} onChange={e => {setSource(e.target.value); setPreview(null);}}><option value="filter">Aktueller Filter{selection.total !== undefined ? ` · ${selection.total} Produkte` : ""}</option><option value="selected" disabled={!selection.selectedIds?.length}>Ausgewählte Produkte · {selection.selectedIds?.length ?? 0}</option><option value="all">Alle Produkte der Datenbasis</option></select></label>
        {source === "filter" && <p>Suche: {selection.search || "Alle"} · Status: {selection.status || "Alle"}</p>}
        <label>Zeilen<select disabled={busy} value={spec.grain} onChange={e => change({grain: e.target.value as CatalogExportSpec["grain"]})}><option value="variant">Eine Zeile je Variante</option><option value="product">Eine Zeile je Produkt</option></select></label>
        <label>Dateiformat<select disabled={busy} value={spec.format} onChange={e => change({format: e.target.value as CatalogExportSpec["format"]})}><option value="xlsx">XLSX · Kennungen als Text</option><option value="csv">CSV · UTF-8</option><option value="json">JSON</option><option value="zip" disabled={spec.scope!=="wix_linked"}>ZIP · freigegebene Marketingbilder</option></select></label>
        {spec.format === "csv" && <label>Trennzeichen<select disabled={busy} value={spec.delimiter} onChange={e => change({delimiter: e.target.value as CatalogExportSpec["delimiter"]})}><option value=";">Semikolon</option><option value=",">Komma</option><option value={"\t"}>Tabulator</option></select></label>}
        <label>Preisliste<select disabled={busy} value={spec.price_list} onChange={e => change({price_list: e.target.value})}>{!options.data?.price_lists.some(p => p.code === spec.price_list) && <option value={spec.price_list}>{spec.price_list} (nicht verfügbar)</option>}{options.data?.price_lists.map(p => <option value={p.code} key={p.code}>{p.name} · {p.currency}</option>)}</select></label>
        <label>Preisbasis<select disabled={busy} value={spec.price_basis} onChange={e => change({price_basis: e.target.value as CatalogExportSpec["price_basis"]})}><option value="net">Netto</option><option value="gross">Brutto</option></select></label>
        <label>Eigener Profilname<input disabled={busy} value={profileName} onChange={e => setProfileName(e.target.value)} maxLength={80}/></label>
        <button className="projection-secondary" type="button" disabled={busy || !profileName.trim() || Object.hasOwn(presets, profileName.trim())} onClick={saveProfile}>Profil speichern</button>
      </section>
      <section className="content-draft-panel export-panel" aria-label="Spalten konfigurieren"><h3>2 · Spalten</h3><p>{spec.columns.length} Spalten · Reihenfolge und Bezeichnungen bleiben editierbar.</p>
        <button type="button" className="projection-secondary" aria-controls="export-column-settings" aria-expanded={columnsOpen} disabled={busy} onClick={()=>setColumnsOpen(value=>!value)}>{columnsOpen ? "Spalten einklappen" : `Spalten bearbeiten (${spec.columns.length})`}</button>
        <div id="export-column-settings" className="export-column-settings" hidden={!columnsOpen}>
        <ol className="export-fields">{spec.columns.map((c, i) => <li key={c.field}>
          <label>{fields[c.field] ?? c.field}<input aria-label={`Spaltenname ${c.field}`} disabled={busy} value={c.label} onChange={e => change({columns: spec.columns.map((col, j) => j === i ? {...col, label: e.target.value} : col)})}/></label>
          <div className="export-field-actions"><button type="button" className="projection-secondary" aria-label={`${c.field} nach oben`} disabled={busy || i === 0} onClick={() => move(i, -1)}>↑</button><button type="button" className="projection-secondary" aria-label={`${c.field} nach unten`} disabled={busy || i === spec.columns.length - 1} onClick={() => move(i, 1)}>↓</button><button type="button" className="projection-secondary" aria-label={`${c.field} entfernen`} disabled={busy || spec.columns.length === 1} onClick={() => change({columns: spec.columns.filter((_, j) => i !== j)})}>Entfernen</button></div>
        </li>)}</ol>
        <label>Weitere Spalte<select value={newField} disabled={busy} onChange={e => setNewField(e.target.value)}><option value="">Feld wählen</option>{Object.entries(fields).filter(([key]) => !spec.columns.some(c => c.field === key)).map(([key, label]) => <option value={key} key={key}>{label}</option>)}</select></label>
        <button type="button" className="projection-secondary" disabled={busy || !newField} onClick={() => {change({columns: [...spec.columns, {field: newField, label: fields[newField]}]}); setNewField("");}}>Spalte hinzufügen</button>
        </div>
        <button type="button" className="primary-button" disabled={busy || !valid} onClick={makePreview}>{busy ? "Wird verarbeitet …" : "Vorschau erstellen"}</button>
      </section>
    </div>
    <section className="content-draft-panel export-panel" aria-label="Exportvorschau"><h3>3 · Vorschau</h3>
      {!preview && <p>Erstelle eine Vorschau, um die Dateiinhalte und fehlende Angaben zu prüfen.</p>}
      {preview && <><p className="draft-source">{preview.row_count} Exportzeilen · {preview.rows.length} Vorschauzeilen{spec.format === "zip" ? ` · ${preview.asset_count ?? 0} freigegebene Bilder` : ""}</p>
        {Object.keys(preview.warnings).length > 0 && <ul className="export-warnings">{Object.entries(preview.warnings).map(([key, count]) => <li key={key}>{count} · {warnings[key] ?? key}</li>)}</ul>}
        <div className="asset-table-scroll export-preview-table"><table className="data-table"><thead><tr>{preview.headers.map(header => <th key={header}>{header}</th>)}</tr></thead><tbody>{preview.rows.map((row, i) => <tr key={i}>{row.map((value, j) => <td key={j}>{value || "—"}</td>)}</tr>)}</tbody></table></div>
        <button type="button" disabled={busy || !preview.row_count} className="primary-button" onClick={download}>Datei herunterladen</button>
      </>}
      {(error || options.error || shared.error) && <p role="alert" className="hint-error">{error || options.error || shared.error}</p>}
      {message && <p role="status" className="projection-success">{message}</p>}
    </section>
  </section>;
}
