import { useEffect, useState } from "react";
import { api, ApiError } from "../api/client";
import type { WixChoiceMedia, WixGalleryPreview, WixEditOperation, WixUploadPreview } from "../api/types";

interface Props {productId: string; onConfirmed: () => void; onUnauthorized: () => void; onDirtyChange: (dirty: boolean) => void}
const key = (choice: WixChoiceMedia) => JSON.stringify([choice.option_id, choice.choice_id]);
const equal = (a: string[], b: string[]) => JSON.stringify(a) === JSON.stringify(b);
function safePreview(url: string | undefined) {
  try {
    const parsed = new URL(url ?? "");
    return parsed.protocol === "https:" && parsed.hostname === "static.wixstatic.com" &&
      !parsed.username && !parsed.password && !parsed.search && !parsed.hash && !parsed.port ? parsed.href : null;
  } catch {return null;}
}
const blocked = ["queued", "dispatching", "needs_review"];
export default function WixGalleryEditor({productId,onConfirmed,onUnauthorized,onDirtyChange}: Props) {
  const [source,setSource] = useState<WixGalleryPreview|null>(null);
  const [ids,setIds] = useState<string[]>([]);
  const [choices,setChoices] = useState<WixChoiceMedia[]>([]);
  const [busy,setBusy] = useState(true);
  const [error,setError] = useState("");
  const [stale,setStale] = useState(false);
  const [reviewed,setReviewed] = useState(false);
  const [operation,setOperation] = useState<WixEditOperation|null>(null);
  const [upload,setUpload] = useState<WixUploadPreview|null>(null);
  const [assetId,setAssetId] = useState("");
  const [uploadReviewed,setUploadReviewed] = useState(false);
  function adopt(next: WixGalleryPreview) {
    setSource(next); setIds(next.items.map(item=>item.id)); setChoices(next.choices);
    setUpload(null); setAssetId(""); setUploadReviewed(false);
    setOperation(next.pending); setStale(false); setReviewed(false);
  }
  useEffect(()=>{
    let active = true;
    api.getWixGallery(productId).then(next=>{if(active) adopt(next);}).catch((reason:unknown)=>{
      if(!active) return;
      if(reason instanceof ApiError && reason.status===401) onUnauthorized();
      setError(reason instanceof Error ? reason.message : String(reason));
    }).finally(()=>{if(active) setBusy(false);});
    return ()=>{active=false;};
  },[productId,onUnauthorized]);
  const originalIds = source?.items.map(item=>item.id) ?? [];
  const edits = choices.filter(choice=>!equal(choice.media_ids, source?.choices.find(row=>key(row)===key(choice))?.media_ids??[]));
  const changed = !!source && (!equal(ids,originalIds)||edits.length>0);
  const pending = !!operation && blocked.includes(operation.state);
  const disabled = busy||pending||stale||!source?.can_write;
  useEffect(()=>onDirtyChange(changed&&!pending),[changed,pending,onDirtyChange]);
  function report(reason: unknown) {
    if(reason instanceof ApiError && reason.status===401) onUnauthorized();
    setError(reason instanceof Error ? reason.message : String(reason));
  }
  async function reload(check=false) {
    setBusy(true);setError("");setReviewed(false);
    try {
      if(check) {
        const result=await api.recheckWixEdit(productId);
        setOperation(result);
        if(result?.state==="confirmed") onConfirmed();
      }
      adopt(await api.getWixGallery(productId));
    } catch(reason) {report(reason);setStale(true);}
    finally {setBusy(false);}
  }
  async function loadUpload() {
    setBusy(true); setError("");
    try {setUpload(await api.getWixUpload(productId)); setAssetId(""); setUploadReviewed(false);}
    catch(reason){report(reason);}
    finally {setBusy(false);}
  }
  async function submitUpload() {
    if(!upload||!assetId||!uploadReviewed||disabled||changed||!upload.can_write) return;
    setBusy(true); setError(""); setUploadReviewed(false);
    try {setOperation(await api.submitWixUpload(productId,{expected_row_version:upload.row_version,base_token:upload.base_token,asset_id:assetId}));setUpload(null);setAssetId("");setStale(true);}
    catch(reason){report(reason);setStale(true);}
    finally {setBusy(false);}
  }
  async function submit() {
    if(!source||!changed||!reviewed||disabled) return;
    setBusy(true);setError("");setReviewed(false);
    try {
      setOperation(await api.submitWixGallery(productId,{expected_row_version:source.row_version,base_token:source.base_token,
        media_ids:ids,choice_media:edits.map(({option_id,choice_id,media_ids})=>({option_id,choice_id,media_ids}))}));
      setStale(true);
    } catch(reason) {report(reason);setStale(true);}
    finally {setBusy(false);}
  }
  function move(i:number,d:number) {
    const next=[...ids];[next[i],next[i+d]]=[next[i+d],next[i]];setIds(next);setReviewed(false);
  }
  function name(id:string) {
    return source?.display.find(row=>row.external_id===id)?.original_filename||source?.items.find(row=>row.id===id)?.altText||source?.uploaded?.find(row=>row.id===id)?.name||id;
  }
  return <section className="wix-metadata-editor wix-category-editor" aria-label="Wix Medienverwaltung">
    <h2>Wix-Medien</h2><p>Galerie und Optionsbilder bearbeiten. Das erste Medium ist das Hauptmedium.</p>
    {error&&<p role="alert" className="hint-error">{error}</p>}
    {operation&&<div role="status" className={`wix-operation wix-operation-${operation.state}`}>
      <strong>{operation.media_upload?"Upload-Auftrag":operation.gallery_edit?"Medienauftrag":"Anderer Wix-Auftrag"} · {operation.state==="confirmed"?"Wix bestätigt":operation.state==="queued"?"Auftrag gespeichert":operation.state==="needs_review"?"Ausgang nicht bestätigt":operation.state==="conflict"?"Wix-Stand geändert":"Wix-Antwort ausstehend"}</strong>
      {operation.state!=="confirmed"&&<button type="button" className="wix-refresh-button" disabled={busy} onClick={()=>void reload(true)}>Status prüfen</button>}
    </div>}
    {source&&<>
      <div className="wix-category-panel wix-upload-panel">
        <h3>Freigegebene Bilder übernehmen</h3>
        <p>Nur freigegebene, produktgebundene Renderbilder. Maximal 10 MiB.</p>
        {!upload?<button type="button" className="wix-metadata-secondary" disabled={disabled||changed} onClick={()=>void loadUpload()}>Freigegebene Bilder laden</button>:
          <form className="wix-upload-form" onSubmit={event=>{event.preventDefault();void submitUpload();}}>
            {!upload.candidates.length?<p>Keine weiteren freigegebenen Bilder verfügbar.</p>:<>
              <label>Bild auswählen<select value={assetId} disabled={disabled||changed} onChange={event=>{setAssetId(event.target.value);setUploadReviewed(false);}}>
                <option value="">Bitte auswählen</option>{upload.candidates.map(asset=><option key={asset.asset_id} value={asset.asset_id}>{asset.name} · {asset.mime_type} · {Math.ceil(asset.size/1024)} KiB</option>)}
              </select></label>
              <label className="wix-variant-confirm"><input type="checkbox" checked={uploadReviewed} disabled={disabled||changed||!assetId} onChange={event=>setUploadReviewed(event.target.checked)}/>Bild wird als öffentliches Wix-Medium hochgeladen. Noch nicht im Shop zugeordnet.</label>
              <button type="submit" className="primary-button wix-variant-submit" disabled={disabled||changed||!upload.can_write||!assetId||!uploadReviewed}>Geprüften Upload-Auftrag erstellen</button>
            </>}
          </form>}
      </div>
      {!!source.uploaded?.some(row=>!ids.includes(row.id))&&<div className="wix-category-panel"><h3>Bereit zur Galerieaufnahme</h3>
        {source.uploaded.filter(row=>!ids.includes(row.id)).map(row=><div className="wix-category-row" key={row.id}><div><strong>{row.name}</strong><small>Wix bestätigt</small></div><button type="button" className="primary-button" disabled={disabled||ids.length>=50} onClick={()=>{setIds([...ids,row.id]);setReviewed(false);setUploadReviewed(false);}}>Zur Galerie hinzufügen</button></div>)}
        <p>Optionen erst nach bestätigter Galerieaufnahme zuordnen.</p>
      </div>}
      <div className="wix-category-panel"><h3>Galerie · {ids.length} Medien</h3>
        {ids.map((id,i)=><div className="wix-category-row wix-gallery-row" key={id}>
          <div>{safePreview(source.display.find(row=>row.external_id===id && ["COVER","GALLERY_IMAGE"].includes(row.role))?.url) && <img className="wix-gallery-thumbnail" alt="" loading="lazy" src={safePreview(source.display.find(row=>row.external_id===id)?.url) ?? undefined}/>}<strong>{i+1} · {name(id)}</strong><small>{i===0?"Hauptmedium":source.display.find(row=>row.external_id===id)?.role}</small></div>
          <div className="wix-metadata-actions">
            <button type="button" aria-label={`${name(id)} nach oben`} disabled={disabled||i===0} onClick={()=>move(i,-1)}>Nach oben</button>
            <button type="button" aria-label={`${name(id)} nach unten`} disabled={disabled||i===ids.length-1} onClick={()=>move(i,1)}>Nach unten</button>
            <button type="button" aria-label={`${name(id)} entfernen`} disabled={disabled||choices.some(row=>row.media_ids.includes(id))} onClick={()=>{setIds(ids.filter(item=>item!==id));setReviewed(false);}}>Entfernen</button>
          </div>
        </div>)}
        {originalIds.filter(id=>!ids.includes(id)).map(id=><button key={id} type="button" className="wix-metadata-secondary" disabled={disabled} onClick={()=>{setIds([...ids,id]);setReviewed(false);}}>{name(id)} wiederherstellen</button>)}
        <p>Vor dem Entfernen bitte vorhandene Optionszuordnungen lösen. Wix-Dateien werden nicht gelöscht.</p>
      </div>
      <div className="wix-category-panel"><h3>Optionsbilder</h3>
        {!choices.length&&<p>Keine Produktoptionen vorhanden.</p>}
        {choices.map(choice=>{
          const label=source.choices.find(row=>key(row)===key(choice));
          return <fieldset className="wix-gallery-choices" key={key(choice)}><legend>{label?.option_name} · {label?.choice_name}</legend>
            {ids.map(id=><label key={id} className="wix-variant-confirm"><input type="checkbox" checked={choice.media_ids.includes(id)}
              disabled={disabled||!originalIds.includes(id)||(!choice.media_ids.includes(id)&&choice.media_ids.length>=15)}
              onChange={event=>{setChoices(choices.map(row=>key(row)===key(choice)?{...row,media_ids:event.target.checked?[...row.media_ids,id]:row.media_ids.filter(value=>value!==id)}:row));setReviewed(false);}}/>{name(id)}</label>)}
          </fieldset>;
        })}
      </div>
      {changed&&<form className="wix-category-panel" onSubmit={event=>{event.preventDefault();void submit();}}><h3>Änderung prüfen</h3>
        <div className="wix-variant-field"><strong>Galerie vorher → nachher</strong><small>{originalIds.map(name).join(" · ")||"Leer"}</small><p>{ids.map(name).join(" · ")||"Leer"}</p></div>
        {edits.map(choice=><div key={key(choice)} className="wix-variant-field"><strong>{source.choices.find(row=>key(row)===key(choice))?.choice_name}</strong><small>{source.choices.find(row=>key(row)===key(choice))?.media_ids.map(name).join(" · ")||"Keine"}</small><p>{choice.media_ids.map(name).join(" · ")||"Keine"}</p></div>)}
        <label className="wix-variant-confirm"><input type="checkbox" checked={reviewed} disabled={disabled} onChange={event=>setReviewed(event.target.checked)}/>Ich bestätige die Galerie und Optionszuordnungen.</label>
        <button type="submit" className="primary-button wix-variant-submit" disabled={disabled||!reviewed}>Geprüften Medienauftrag erstellen</button>
      </form>}
    </>}
    {stale&&!pending&&<p>Wix-Stand neu laden; anschließend Änderungen erneut auswählen und bestätigen.</p>}
    {busy&&!source&&<p role="status">Lade Wix-Stand …</p>}
    <button type="button" className="link-button wix-variant-reload" disabled={busy} onClick={()=>{if(!changed||pending||window.confirm("Medienentwurf verwerfen und Wix-Stand neu laden?"))void reload();}}>Wix-Stand neu laden</button>
  </section>;
}
