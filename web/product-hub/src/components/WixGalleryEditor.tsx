import { useEffect, useState } from "react";
import { api, ApiError } from "../api/client";
import type { WixChoiceMedia, WixGalleryPreview, WixEditOperation } from "../api/types";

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
  function adopt(next: WixGalleryPreview) {
    setSource(next); setIds(next.items.map(item=>item.id)); setChoices(next.choices);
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
    return source?.display.find(row=>row.external_id===id)?.original_filename||source?.items.find(row=>row.id===id)?.altText||id;
  }
  return <section className="wix-metadata-editor wix-category-editor" aria-label="Wix Medienverwaltung">
    <h2>Wix-Medien</h2><p>Galerie und Optionsbilder bearbeiten. Das erste Medium ist das Hauptmedium.</p>
    {error&&<p role="alert" className="hint-error">{error}</p>}
    {operation&&<div role="status" className={`wix-operation wix-operation-${operation.state}`}>
      <strong>{operation.gallery_edit?"Medienauftrag":"Anderer Wix-Auftrag"} · {operation.state==="confirmed"?"Wix bestätigt":operation.state==="queued"?"Auftrag gespeichert":operation.state==="needs_review"?"Ausgang nicht bestätigt":operation.state==="conflict"?"Wix-Stand geändert":"Wix-Antwort ausstehend"}</strong>
      {operation.state!=="confirmed"&&<button type="button" className="wix-refresh-button" disabled={busy} onClick={()=>void reload(true)}>Status prüfen</button>}
    </div>}
    {source&&<>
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
              disabled={disabled||(!choice.media_ids.includes(id)&&choice.media_ids.length>=15)}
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
