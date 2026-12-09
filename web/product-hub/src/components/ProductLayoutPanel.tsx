import { useEffect, useState } from "react";
import { api, ApiError } from "../api/client";
import type { CoverFontReadiness, CoverRenderInput, CoverTemplate, DeckSheetInput, OneDriveBrowseItem, ProductAsset, ProductAssetJob, ProductDetail } from "../api/types";
import { parsePageSelection } from "../utils/pageSelection";

interface Props { product: ProductDetail; assets: ProductAsset[]; onRefresh: () => void; onUnauthorized: () => void }
function errorMessage(reason: unknown, onUnauthorized: () => void) {if (reason instanceof ApiError && reason.status === 401) onUnauthorized(); return reason instanceof Error ? reason.message : String(reason);}
function usePreviewUrl() {const [url,setUrl]=useState("");useEffect(()=>()=>{if(url) URL.revokeObjectURL(url);},[url]);return [url,setUrl] as const;}
function downloadBlob(blob: Blob, name: string) {const url=URL.createObjectURL(blob);const link=document.createElement("a");link.href=url;link.download=name;link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}
function attribute(product: ProductDetail, key: string): string {const value=product.attributes?.[key];if(typeof value === "string") return value;const music=product.attributes?.music_attributes;if(music && typeof music === "object" && key in music){const item=(music as Record<string,unknown>)[key];return typeof item === "string" ? item : "";}return "";}

function DeckSheet({product,onUnauthorized}: Props) {
  const [form,setForm]=useState<DeckSheetInput>({title:product.name,subtitle:"",author:attribute(product,"composer"),isbn:""});
  const [url,setUrl]=usePreviewUrl();const [busy,setBusy]=useState(false);const [error,setError]=useState("");
  const [isbns,setIsbns]=useState<string[]>([]);
  useEffect(()=>{let active=true;api.getProductIdentifiers(product.id).then(rows=>{if(!active)return;const values=[...new Set(rows.filter(row=>["ISBN10","ISBN13"].includes(row.scheme)).map(row=>row.value))];setIsbns(values);}).catch(reason=>{if(active&&reason instanceof ApiError&&reason.status===401)onUnauthorized();});return()=>{active=false;};},[product.id,onUnauthorized]);
  function change(key:keyof DeckSheetInput,value:string){setForm(current=>({...current,[key]:value}));setUrl("");}
  async function render(preview:boolean){setBusy(true);setError("");try{const blob=await api.renderDeckSheet(product.id,form,preview);if(preview)setUrl(URL.createObjectURL(blob));else downloadBlob(blob,"deckblatt.pdf");}catch(reason){setError(errorMessage(reason,onUnauthorized));}finally{setBusy(false);}}
  return <section className="content-draft-panel export-panel" aria-label="Deckblatt erstellen"><h3>Deckblatt · PDF</h3>
    {([["title","Titel"],["subtitle","Untertitel"],["author","Autor / Komponist"],["isbn","ISBN"]] as const).map(([key,label])=><label key={key}>{label}<input value={form[key]} disabled={busy} onChange={event=>change(key,event.target.value)}/></label>)}
    {isbns.length>0 && <label>ISBN aus Produktdaten übernehmen<select disabled={busy} value="" onChange={event=>change("isbn",event.target.value)}><option value="">ISBN wählen</option>{isbns.map(value=><option key={value}>{value}</option>)}</select></label>}
    <button type="button" className="projection-secondary" disabled={busy || !form.title.trim()} onClick={()=>render(true)}>Deckblatt-Vorschau</button>
    {url && <img className="layout-preview" src={url} alt="Deckblatt Vorschau"/>}
    <button type="button" className="primary-button" disabled={busy || !form.title.trim()} onClick={()=>render(false)}>PDF herunterladen</button>
    {error&&<p role="alert" className="hint-error">{error}</p>}
  </section>;
}
function CoverDesigner({product,onRefresh,onUnauthorized}: Props) {
  const [form,setForm]=useState<CoverRenderInput>({template_id:"",title:product.name,composer:attribute(product,"composer"),arranger:attribute(product,"arranger"),edition:attribute(product,"ensemble")});
  const [templates,setTemplates]=useState<CoverTemplate[]>([]);const [fonts,setFonts]=useState<CoverFontReadiness|null>(null);
  const [url,setUrl]=usePreviewUrl();const [thumb,setThumb]=usePreviewUrl();const [digest,setDigest]=useState("");const [busy,setBusy]=useState(false);const [error,setError]=useState("");const [message,setMessage]=useState("");
  function change(key:keyof CoverRenderInput,value:string){setForm(current=>({...current,[key]:value}));setUrl("");setDigest("");setMessage("");}
  async function load(){setBusy(true);setError("");try{const [items,readiness]=await Promise.all([api.listCoverTemplates(),api.getCoverFontReadiness()]);setTemplates(items);setFonts(readiness);}catch(reason){setError(errorMessage(reason,onUnauthorized));}finally{setBusy(false);}}
  async function choose(id:string){change("template_id",id);setThumb("");if(!id)return;setBusy(true);try{setThumb(URL.createObjectURL(await api.getCoverTemplateThumbnail(id)));}catch(reason){setError(errorMessage(reason,onUnauthorized));}finally{setBusy(false);}}
  async function preview(){setBusy(true);setError("");setDigest("");try{const blob=await api.previewCover(form);setUrl(URL.createObjectURL(blob));const hash=await crypto.subtle.digest("SHA-256",await blob.arrayBuffer());setDigest(Array.from(new Uint8Array(hash),value=>value.toString(16).padStart(2,"0")).join(""));}catch(reason){setError(errorMessage(reason,onUnauthorized));}finally{setBusy(false);}}
  async function save(){setBusy(true);setError("");try{await api.saveProductCover(product.id,{...form,expected_digest:digest});setMessage("Cover privat gespeichert. Marketingfreigabe separat prüfen.");onRefresh();}catch(reason){setError(errorMessage(reason,onUnauthorized));setDigest("");}finally{setBusy(false);}}
  return <section className="content-draft-panel export-panel" aria-label="Cover gestalten"><h3>Cover · JPG</h3><p>Private Vorlagen und geprüfte Schriftdateien. Keine automatische Veröffentlichung.</p>
    <button type="button" className="projection-secondary" onClick={load} disabled={busy}>Vorlagen laden</button>
    {fonts && !fonts.export_ready && <p role="alert" className="hint-error">Schrift fehlt: {fonts.missing_families.join(", ")}</p>}
    <label>Vorlage<select value={form.template_id} disabled={busy} onChange={event=>choose(event.target.value)}><option value="">Vorlage wählen</option>{templates.map(item=><option key={item.item_id} value={item.item_id}>{item.name}</option>)}</select></label>
    {thumb&&!url&&<img className="layout-preview" src={thumb} alt="Hintergrund Vorschau"/>}
    {([["title","Cover-Titel"],["composer","Komponist"],["arranger","Arrangeur"],["edition","Edition"]] as const).map(([key,label])=><label key={key}>{label}<input value={form[key]} disabled={busy} onChange={event=>change(key,event.target.value)}/></label>)}
    <button type="button" className="projection-secondary" disabled={busy || !form.template_id || !form.title.trim() || !fonts?.export_ready} onClick={preview}>Cover-Vorschau</button>
    {url&&<img className="layout-preview" src={url} alt="Cover Vorschau"/>}
    <button type="button" className="primary-button" disabled={busy || !digest} onClick={save}>Privates Cover speichern</button>
    {message&&<p role="status" className="draft-source">{message}</p>}{error&&<p role="alert" className="hint-error">{error}</p>}
  </section>;
}
function SamplePages({product,assets,onRefresh,onUnauthorized}: Props) {
  const [source,setSource]=useState("");const [count,setCount]=useState(0);const [page,setPage]=useState(1);const [regular,setRegular]=useState("1");const [watermarked,setWatermarked]=useState("");const [watermark,setWatermark]=useState("");
  const [url,setUrl]=usePreviewUrl();const [busy,setBusy]=useState(false);const [error,setError]=useState("");const [message,setMessage]=useState("");
  const [jobs,setJobs]=useState<ProductAssetJob[]>([]);const [items,setItems]=useState<OneDriveBrowseItem[]|null>(null);const [folderPath,setFolderPath]=useState<string[]>([]);
  const sources=assets.filter(asset=>asset.role==="PRINT_PDF" && asset.storage_kind==="ONEDRIVE" && asset.source_version);
  const watermarks=assets.filter(asset=>asset.role==="OTHER" && asset.storage_kind==="ONEDRIVE" && asset.source_version && /\.png$/i.test(asset.original_filename??""));
  function selectSource(id:string){setSource(id);setCount(0);setUrl("");setPage(1);}
  async function refreshJobs(){try{setJobs(await api.listSampleJobs(product.id));onRefresh();}catch(reason){setError(errorMessage(reason,onUnauthorized));}}
  useEffect(()=>{let active=true;api.listSampleJobs(product.id).then(result=>{if(active)setJobs(result);}).catch(reason=>{if(active)setError(errorMessage(reason,onUnauthorized));});return()=>{active=false;};},[product.id,onUnauthorized]);
  useEffect(()=>{if(!jobs.some(job=>["queued","running"].includes(job.status))) return;const timer=window.setTimeout(()=>{void api.listSampleJobs(product.id).then(result=>{setJobs(result);if(result.some(job=>job.status==="succeeded"))onRefresh();}).catch(reason=>setError(errorMessage(reason,onUnauthorized)));},5000);return()=>window.clearTimeout(timer);},[jobs,product.id,onRefresh,onUnauthorized]);
  async function browse(path:string[]){setBusy(true);setError("");try{setItems(await api.listOneDriveChildren(path.at(-1)));setFolderPath(path);}catch(reason){setError(errorMessage(reason,onUnauthorized));}finally{setBusy(false);}}
  async function attach(item:OneDriveBrowseItem){setBusy(true);setError("");try{const role=/\.pdf$/i.test(item.name)?"PRINT_PDF":"OTHER";const asset=await api.attachOneDriveAsset(product.id,{role,drive_id:item.drive_id,item_id:item.item_id});if(role==="PRINT_PDF")selectSource(asset.id);else setWatermark(asset.id);onRefresh();setItems(null);setMessage("Private Quelle zugeordnet.");}catch(reason){setError(errorMessage(reason,onUnauthorized));}finally{setBusy(false);}}
  async function inspect(){setBusy(true);setError("");setCount(0);setUrl("");try{const info=await api.getSourceInfo(product.id,source);setCount(info.page_count);}catch(reason){setError(errorMessage(reason,onUnauthorized));}finally{setBusy(false);}}
  async function showPage(){setBusy(true);setError("");try{setUrl(URL.createObjectURL(await api.getSourcePage(product.id,source,page)));}catch(reason){setError(errorMessage(reason,onUnauthorized));}finally{setBusy(false);}}
  async function enqueue(){setBusy(true);setError("");try{const pages=parsePageSelection(regular,count),marked=parsePageSelection(watermarked,count);if(!pages.length&&!marked.length)throw new Error("Mindestens eine Seite auswählen.");if(pages.length+marked.length>30||marked.some(value=>pages.includes(value)))throw new Error("Maximal 30 unterschiedliche Seiten pro Auftrag.");if(marked.length&&!watermark)throw new Error("Wasserzeichen-Quelle wählen.");const job=await api.enqueueSamplePages(product.id,{source_asset_id:source,pages,watermarked_pages:marked,...(watermark?{watermark_asset_id:watermark}:{})});setJobs(current=>[job,...current.filter(item=>item.id!==job.id)]);setMessage("Render-Auftrag gespeichert. Die Ausgabe bleibt privat.");}catch(reason){setError(errorMessage(reason,onUnauthorized));}finally{setBusy(false);}}
  const states:Record<string,string>={queued:"Wartet auf Worker",running:"Wird gerendert",succeeded:"Erzeugt · privat",failed:"Fehlgeschlagen"};
  return <section className="content-draft-panel export-panel" aria-label="Beispielseiten erstellen"><h3>Beispielseiten · Noten-PDF</h3><p>Quell-PDF bleibt in OneDrive. Einzelne Seiten werden privat gerendert und erst nach Freigabe exportiert.</p>
    <button type="button" className="projection-secondary" onClick={()=>browse([])} disabled={busy}>OneDrive-Quelle zuordnen</button>
    {items&&<div className="layout-source-browser"><div className="edit-form-actions"><button type="button" disabled={busy||!folderPath.length} className="projection-secondary" onClick={()=>browse(folderPath.slice(0,-1))}>Eine Ebene zurück</button><button type="button" className="projection-secondary" onClick={()=>setItems(null)}>Schließen</button></div><ul>{items.filter(item=>item.is_folder||/\.(pdf|png)$/i.test(item.name)).map(item=><li key={item.item_id}><button type="button" className="projection-secondary" disabled={busy} onClick={()=>item.is_folder?browse([...folderPath,item.item_id]):attach(item)}>{item.is_folder?"Ordner: ":"Zuordnen: "}{item.name}</button></li>)}</ul></div>}
    <label>Versionierte Quelle<select value={source} disabled={busy} onChange={event=>selectSource(event.target.value)}><option value="">Noten-PDF wählen</option>{sources.map(item=><option value={item.id} key={item.id}>{item.original_filename??"Private Notendatei"} · {item.source_version}</option>)}</select></label>
    <button type="button" className="projection-secondary" disabled={busy||!source} onClick={inspect}>PDF prüfen</button>
    {count>0&&<><p className="draft-source">{count} Seiten · zugeordnete Version bestätigt</p><label>Seite zur Vorschau<input type="number" min={1} max={count} value={page} disabled={busy} onChange={event=>{setPage(Number(event.target.value));setUrl("");}}/></label>
      <button type="button" className="projection-secondary" disabled={busy||page<1||page>count||!Number.isInteger(page)} onClick={url ? ()=>setUrl("") : showPage}>{url ? "Seitenvorschau schließen" : "Seitenvorschau öffnen"}</button>
      {url ? <img className="layout-preview" src={url} alt={`Notenseite ${page} Vorschau`}/> : <p>Vorschau geschlossen · Quelle bleibt privat</p>}
      <form className="layout-range-form" onSubmit={event=>{event.preventDefault();if(!busy)void enqueue();}}>
      <label>Reguläre Seiten<input value={regular} disabled={busy} onChange={event=>setRegular(event.target.value)} placeholder="1, 3-5"/></label>
      <label>Seiten mit Wasserzeichen<input value={watermarked} disabled={busy} onChange={event=>setWatermarked(event.target.value)} placeholder="6"/></label>
      {watermarked.trim()&&<label>Wasserzeichen<select value={watermark} disabled={busy} onChange={event=>setWatermark(event.target.value)}><option value="">Private PNG-Quelle wählen</option>{watermarks.map(item=><option value={item.id} key={item.id}>{item.original_filename}</option>)}</select></label>}
      <button type="submit" className="primary-button" disabled={busy}>Render-Auftrag speichern</button>
      </form>
    </>}
    <div className="layout-job-list"><h4>Render-Aufträge</h4>{jobs.map(job=><div key={job.id}><strong>{states[job.status]??job.status}</strong><span>{job.output_manifest.length} Beispielseiten · {new Date(job.created_at).toLocaleString("de-AT")}</span>{job.status==="failed"&&<small>Quelle und Worker prüfen; Auftrag bleibt nachvollziehbar.</small>}</div>)}{!jobs.length&&<p>Keine Render-Aufträge.</p>}</div>
    <button type="button" className="projection-secondary" onClick={refreshJobs}>Aufträge aktualisieren</button>{message&&<p role="status" className="draft-source">{message}</p>}{error&&<p role="alert" className="hint-error">{error}</p>}
  </section>;
}
export default function ProductLayoutPanel(props:Props){return <section className="catalog-export-workspace product-layout-workspace" aria-label="LAYOUT am Produkt"><section className="content-draft-panel export-panel"><h2>LAYOUT am Produkt</h2><p>Deckblatt, Cover und Beispielseiten ohne Veröffentlichung.</p></section><div className="export-grid"><DeckSheet {...props}/><CoverDesigner {...props}/></div><SamplePages {...props}/></section>;}
