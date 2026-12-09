import { useEffect, useState } from "react";
import { api, ApiError } from "../api/client";
import type { OneDriveBrowseItem, WixDigitalPreview, WixEditOperation } from "../api/types";

interface Props {productId:string; variantId:string; sku:string; onConfirmed:()=>void; onUnauthorized:()=>void}
export default function WixDigitalFileEditor({productId,variantId,sku,onConfirmed,onUnauthorized}:Props){
  const [source,setSource]=useState<WixDigitalPreview|null>(null);
  const [operation,setOperation]=useState<WixEditOperation|null>(null);
  const [busy,setBusy]=useState(true),[stale,setStale]=useState(false),[error,setError]=useState("");
  const [items,setItems]=useState<OneDriveBrowseItem[]|null>(null),[path,setPath]=useState<string[]>([]);
  const [selected,setSelected]=useState<OneDriveBrowseItem|null>(null),[assetId,setAssetId]=useState("");
  const [fileId,setFileId]=useState(""),[uploadReviewed,setUploadReviewed]=useState(false),[assignReviewed,setAssignReviewed]=useState(false);
  function adopt(next:WixDigitalPreview){setSource(next);setOperation(next.pending);setStale(false);setUploadReviewed(false);setAssignReviewed(false);setSelected(null);setAssetId("");setFileId("");}
  useEffect(()=>{let active=true;api.getWixDigital(productId,variantId).then(next=>{if(active)adopt(next);}).catch((reason:unknown)=>{if(active){if(reason instanceof ApiError&&reason.status===401)onUnauthorized();setError(reason instanceof Error?reason.message:String(reason));}}).finally(()=>{if(active)setBusy(false);});return()=>{active=false;};},[productId,variantId,onUnauthorized]);
  const pending=!!operation&&["queued","dispatching","needs_review"].includes(operation.state);
  const disabled=busy||stale||pending||!source?.can_write;
  function report(reason:unknown){if(reason instanceof ApiError&&reason.status===401)onUnauthorized();setError(reason instanceof Error?reason.message:String(reason));}
  async function reload(check=false){setBusy(true);setError("");try{if(check){const result=await api.recheckWixEdit(productId);setOperation(result);if(result?.state==="confirmed")onConfirmed();}adopt(await api.getWixDigital(productId,variantId));}catch(reason){report(reason);setStale(true);}finally{setBusy(false);}}
  async function browse(next:string[]){setBusy(true);setError("");try{setItems(await api.listOneDriveChildren(next.at(-1)));setPath(next);}catch(reason){report(reason);}finally{setBusy(false);}}
  async function upload(){if(disabled||!source||!uploadReviewed||(!selected&&!assetId))return;setBusy(true);setError("");setUploadReviewed(false);try{
    let id=assetId, preview=source;
    if(selected){const asset=await api.attachOneDriveAsset(productId,{role:"SALES_PDF",drive_id:selected.drive_id,item_id:selected.item_id,variant_id:variantId,expected_etag:selected.etag});
      id=asset.id;preview=await api.getWixDigital(productId,variantId);
      if(!preview.candidates.some(row=>row.asset_id===id))throw new Error("Die gewählte PDF ist nicht mehr als neue Verkaufsdatei verfügbar.");
    }
    setOperation(await api.uploadWixDigital(productId,variantId,{expected_row_version:preview.row_version,base_token:preview.base_token,asset_id:id}));setStale(true);setItems(null);setSelected(null);setAssetId("");
  }catch(reason){report(reason);setStale(true);}finally{setBusy(false);}}
  async function assign(){if(disabled||!source||!assignReviewed||!fileId)return;setBusy(true);setError("");setAssignReviewed(false);try{setOperation(await api.assignWixDigital(productId,variantId,{expected_row_version:source.row_version,base_token:source.base_token,file_id:fileId}));setStale(true);}catch(reason){report(reason);setStale(true);}finally{setBusy(false);}}
  return <section className="wix-digital-editor" aria-label="Digitale Verkaufsdatei">
    <h2>Digitale Verkaufsdatei</h2>
    <p className={source?.has_file?"wix-digital-success":"wix-digital-warning"}>Variante {sku} · {source?.has_file?"Wix-Datei vorhanden":"Wix-Datei fehlt"}</p>
    <p>Produkt und Variante müssen verborgen sein. Veröffentlichung bleibt separat.</p>
    {error&&<p role="alert" className="hint-error">{error}</p>}
    {operation&&<div role="status" className="wix-operation"><strong>{operation.state==="confirmed"?"Wix bestätigt":operation.state==="queued"?"Auftrag gespeichert":operation.state==="needs_review"?"Ausgang nicht bestätigt":operation.state==="conflict"?"Stand geändert":"Wix-Antwort ausstehend"}</strong>{operation.state!=="confirmed"&&<button type="button" className="wix-refresh-button" disabled={busy} onClick={()=>void reload(true)}>Status prüfen</button>}</div>}
    {source&&<>
      <div className="wix-category-panel wix-upload-panel"><h3>1. Private OneDrive-PDF auswählen</h3><p>Keine Druckvorlage. Die Datei wird nach Kauf an Käufer ausgeliefert. Maximal 80 MiB.</p>
        <button type="button" className="primary-button wix-variant-submit" disabled={disabled} onClick={()=>void browse([])}>OneDrive öffnen</button>
        {items&&<div className="layout-source-browser"><button type="button" className="wix-refresh-button" disabled={busy||!path.length} onClick={()=>void browse(path.slice(0,-1))}>Eine Ebene zurück</button><ul>{items.filter(item=>item.is_folder||/\.pdf$/i.test(item.name)).map(item=><li key={item.item_id}><button type="button" className="wix-refresh-button" disabled={disabled||(!item.is_folder&&(!item.etag||item.size>80*1024*1024))} onClick={()=>{if(item.is_folder)void browse([...path,item.item_id]);else{setSelected(item);setAssetId("");setItems(null);setUploadReviewed(false);}}}>{item.is_folder?"Ordner: ":"Auswählen: "}{item.name}</button></li>)}</ul></div>}
        {source.candidates.length>0&&<label>Bereits zugeordnete Verkaufs-PDF<select value={assetId} disabled={disabled} onChange={event=>{setAssetId(event.target.value);setSelected(null);setUploadReviewed(false);}}><option value="">Bitte auswählen</option>{source.candidates.map(row=><option value={row.asset_id} key={row.asset_id}>{row.name} · {Math.ceil(row.size/1024)} KiB</option>)}</select></label>}
        {selected&&<p>{selected.name} · {Math.ceil(selected.size/1024)} KiB</p>}
        <label className="wix-variant-confirm"><input type="checkbox" disabled={disabled||(!selected&&!assetId)} checked={uploadReviewed} onChange={event=>setUploadReviewed(event.target.checked)}/>Diese Datei ist die freigegebene Verkaufs-PDF dieser Variante.</label>
        <button type="button" className="primary-button wix-variant-submit" disabled={disabled||!uploadReviewed||(!selected&&!assetId)} onClick={()=>void upload()}>Private PDF hochladen</button>
      </div>
      <div className="wix-category-panel wix-upload-panel"><h3>2. Bestätigte Datei zuordnen</h3>
        {source.uploaded.length?<label>Privat bestätigt<select value={fileId} disabled={disabled} onChange={event=>{setFileId(event.target.value);setAssignReviewed(false);}}><option value="">Bitte auswählen</option>{source.uploaded.map(row=><option value={row.id} key={row.id}>{row.name}</option>)}</select></label>:<p>Keine bestätigte private Wix-Datei verfügbar.</p>}
        <label className="wix-variant-confirm"><input type="checkbox" disabled={disabled||!fileId} checked={assignReviewed} onChange={event=>setAssignReviewed(event.target.checked)}/>Ich bestätige die Zuordnung dieser Verkaufsdatei.</label>
        <button type="button" className="primary-button wix-variant-submit" disabled={disabled||!assignReviewed||!fileId} onClick={()=>void assign()}>Datei der Variante zuordnen</button>
        <p>Keine Änderung von Preis, Bestand oder Sichtbarkeit.</p>
      </div>
    </>}
    <button type="button" className="link-button wix-variant-reload" disabled={busy} onClick={()=>void reload()}>Wix-Stand neu laden</button>
  </section>;
}
