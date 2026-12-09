import { useEffect, useState } from "react";
import { api, ApiError } from "../api/client";
import type { OneDriveBrowseItem, ProductAsset } from "../api/types";

export default function PrecreateSalesPdf({productId,variantId,onUnauthorized,onSaved}:{
  productId:string;variantId:string;onUnauthorized:()=>void;onSaved:()=>void
}){
  const [assets,setAssets]=useState<ProductAsset[]|null>(null);
  const [items,setItems]=useState<OneDriveBrowseItem[]|null>(null);
  const [path,setPath]=useState<string[]>([]);
  const [chosen,setChosen]=useState<OneDriveBrowseItem|null>(null);
  const [reviewed,setReviewed]=useState(false),[busy,setBusy]=useState(false),[error,setError]=useState("");
  function report(reason:unknown){if(reason instanceof ApiError&&reason.status===401)onUnauthorized();setError(reason instanceof Error?reason.message:String(reason));}
  useEffect(()=>{let mounted=true;api.getAssets(productId).then(rows=>{if(mounted)setAssets(rows.filter(x=>x.role==="SALES_PDF"&&x.variant_id===variantId));}).catch(reason=>{if(mounted){if(reason instanceof ApiError&&reason.status===401)onUnauthorized();setError(reason instanceof Error?reason.message:String(reason));}});return()=>{mounted=false;};},[productId,variantId,onUnauthorized]);
  async function browse(next:string[]){setBusy(true);setError("");try{setItems(await api.listOneDriveChildren(next.at(-1)));setPath(next);}catch(reason){report(reason);}finally{setBusy(false);}}
  async function attach(){if(!chosen||!reviewed||busy||!assets||assets.length)return;setBusy(true);setError("");try{const result=await api.attachOneDriveAsset(productId,{role:"SALES_PDF",variant_id:variantId,drive_id:chosen.drive_id,item_id:chosen.item_id,expected_etag:chosen.etag});setAssets([result]);setChosen(null);setItems(null);setReviewed(false);onSaved();}catch(reason){report(reason);}finally{setBusy(false);}}
  return <section className="publish-note" aria-label="Verkaufsdatei vor Wix-Anlage">
    <h3>Verkaufsdatei vor Wix-Anlage</h3><p>Wix verlangt eine private Verkaufs-PDF bereits bei der Anlage. Keine Druckvorlage und keine automatische Veröffentlichung.</p>
    {assets===null?<p>Zuordnung wird geprüft …</p>:assets.length?<><p role="status">{assets.length===1?`Private Datei zugeordnet: ${assets[0].original_filename??"Verkaufs-PDF"}`:"Mehrere Verkaufsdateien · Zuordnung prüfen"}</p><p>Der gespeicherte Auftrag kann nach der Prüfung fortgesetzt werden.</p></>:<>
    <button type="button" className="job-action job-secondary" disabled={busy} onClick={()=>void browse([])}>OneDrive öffnen</button>
    {items&&<div className="layout-source-browser"><button type="button" className="job-action job-secondary" disabled={busy||!path.length} onClick={()=>void browse(path.slice(0,-1))}>Eine Ebene zurück</button><ul>{items.filter(item=>item.is_folder||/\.pdf$/i.test(item.name)).map(item=><li key={item.item_id}><button type="button" className="job-action job-secondary" disabled={busy||(!item.is_folder&&(!item.etag||!item.size||item.size>80*1024*1024))} onClick={()=>{if(item.is_folder)void browse([...path,item.item_id]);else{setChosen(item);setReviewed(false);setItems(null);}}}>{item.is_folder?"Ordner: ":"Auswählen: "}{item.name}</button></li>)}</ul></div>}
    {chosen&&<p>{chosen.name} · {Math.ceil(chosen.size/1024)} KiB</p>}
    <label className="job-review"><input type="checkbox" disabled={busy||!chosen} checked={reviewed} onChange={event=>setReviewed(event.target.checked)}/> Ich bestätige diese Verkaufsdatei für genau diese Variante.</label>
    <button type="button" className="primary-button job-action" disabled={busy||!reviewed||!chosen} onClick={()=>void attach()}>Private Verkaufs-PDF zuordnen</button></>}
    {error&&<p role="alert" className="hint-error">{error}</p>}
  </section>;
}
