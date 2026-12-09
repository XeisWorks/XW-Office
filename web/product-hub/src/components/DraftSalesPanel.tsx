import { useEffect, useState } from "react";
import { api, ApiError, ConflictApiError } from "../api/client";
import type { ProductDraft, ProductOnboardingOptions } from "../api/types";

type Variant = { key: string; sku: string; choice: string; price_gross: string; tax_rate: string; selected: boolean };
const empty = (): Variant => ({ key: crypto.randomUUID(), sku: "", choice: "", price_gross: "", tax_rate: "10", selected:true });

export default function DraftSalesPanel({draft,titleSaved,onChange,onUnauthorized}: {
  draft: ProductDraft; titleSaved: boolean; onChange: (draft: ProductDraft) => void; onUnauthorized: () => void;
}) {
  const [kind,setKind]=useState<"physical"|"digital">(draft.data.product_type==="digital"?"digital":"physical");
  const [brand,setBrand]=useState(String(draft.data.brand_name??"XeisWorks"));
  const [category,setCategory]=useState(String(draft.data.category??""));
  const [weight,setWeight]=useState(String(draft.data.weight_grams??""));
  const [categoryId,setCategoryId]=useState(String(draft.data.sevdesk_category_id??""));
  const [option,setOption]=useState(draft.options[0]?.name??"");
  const [rows,setRows]=useState<Variant[]>(()=>draft.variants.length?draft.variants.map(v=>({
    key:v.id,sku:v.sku,choice:String(v.option_values[draft.options[0]?.name]??v.option_values[draft.options[0]?.id]??""),
    price_gross:v.price_gross??"",tax_rate:v.tax_rate??"10",selected:v.selected,
  })):[empty()]);
  const [defaultId,setDefaultId]=useState(draft.variants.find(v=>v.selected)?.id??"");
  const [options,setOptions]=useState<ProductOnboardingOptions|null>(null);
  const [dirty,setDirty]=useState(false);
  const [reviewed,setReviewed]=useState(false);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [message,setMessage]=useState("");

  useEffect(()=>{ api.getProductOnboardingOptions().then(setOptions).catch(e=>{
    if(e instanceof ApiError&&e.status===401)onUnauthorized();
    else setError("sevDesk-Kategorien konnten nicht geladen werden.");
  }); },[onUnauthorized]);
  useEffect(()=>{setReviewed(false);},[draft.row_version]);
  function changed(){setDirty(true);setReviewed(false);setMessage("");}
  function updateRow(key:string,field: keyof Omit<Variant,"key"|"selected">,value:string){
    setRows(old=>old.map(v=>v.key===key?{...v,[field]:value}:v));changed();
  }
  const valid=rows.length>0&&rows.every(v=>v.sku.trim()&&v.price_gross!==""&&Number(v.price_gross)>=0&&v.tax_rate!==""&&Number(v.tax_rate)>=0&&Number(v.tax_rate)<=100)
    &&(rows.length===1||Boolean(option.trim())&&rows.every(v=>v.choice.trim()));
  const savedReady=!dirty&&titleSaved&&Boolean(String(draft.data.title_full??"").trim())&&Boolean(draft.data.sevdesk_category_id)
    &&draft.variants.some(v=>v.selected&&v.id===defaultId)&&!(draft.options.length>0&&draft.variants.filter(v=>v.selected).length===1)&&draft.variants.filter(v=>v.selected).every(v=>v.price_gross!==null&&v.tax_rate!==null);
  function handleError(e:unknown){
    if(e instanceof ApiError&&e.status===401)onUnauthorized();
    else if(e instanceof ConflictApiError){setError("Entwurf wurde geändert. Bitte neu laden und erneut prüfen.");}
    else setError(e instanceof Error?e.message:"Auftrag konnte nicht gespeichert werden.");
  }
  async function save(){
    if(!valid||busy)return;
    setBusy(true);setError("");
    try{
      const next=await api.saveDraftSales(draft.id,{expected_row_version:draft.row_version,product_type:kind,brand_name:brand,category,
        sevdesk_category_id:categoryId,sevdesk_category_name:options?.sevdesk_categories.find(x=>x.id===categoryId)?.name??"",
        weight_grams:kind==="physical"&&weight!==""?weight:undefined,option_name:rows.length>1?option.trim():"",
        variants:rows.map(v=>({sku:v.sku.trim().toUpperCase(),choice:rows.length>1?v.choice.trim():"",
          price_gross:v.price_gross,tax_rate:v.tax_rate,selected:v.selected}))});
      onChange(next);setDefaultId(next.variants.find(v=>v.selected)?.id??"");setDirty(false);setReviewed(false);setMessage("Verkaufsdaten gespeichert.");
    }catch(e){handleError(e);}finally{setBusy(false);}
  }
  async function submit(){
    if(!savedReady||!reviewed||busy)return;
    setBusy(true);setError("");
    try{
      const result=await api.submitDraft(draft.id,{expected_row_version:draft.row_version,default_variant_id:defaultId,reviewed:true});
      onChange({...draft,submission:result,row_version:draft.row_version+1,current_step:7});
    }catch(e){handleError(e);}finally{setBusy(false);}
  }
  return <section id="draft-sales" className="draft-sales onboarding-jobs">
    <p className="eyebrow">PRODUCT HUB · VERKAUF UND FREIGABE</p>
    <article className="job-card"><h2>Verkauf und Varianten</h2>
      <p className="hint">Eine Option mit einer oder mehreren verkaufbaren Ausgaben. Jede Variante erhält eine eigene SKU und einen eigenen Preis.</p>
      {draft.options.length>1&&<p className="error-message">Dieser Entwurf hat mehrere Optionen. Der aktuelle Wix-Anlageweg unterstützt eine Dimension. Prüfe die Varianten vor dem Speichern.</p>}
      <div className="form-grid">
        <label>Produkttyp<select value={kind} onChange={e=>{setKind(e.target.value as "physical"|"digital");changed();}}><option value="physical">Physisch</option><option value="digital">Digital</option></select></label>
        <label>Marke<input value={brand} onChange={e=>{setBrand(e.target.value);changed();}} /></label>
        <label>Interne Kategorie<input value={category} onChange={e=>{setCategory(e.target.value);changed();}} /></label>
        {kind==="physical"&&<label>Gewicht in Gramm<input type="number" min="0" value={weight} onChange={e=>{setWeight(e.target.value);changed();}} /></label>}
        <label>sevDesk-Kategorie<select value={categoryId} onChange={e=>{setCategoryId(e.target.value);changed();}} disabled={!options}><option value="">Bitte wählen</option>{options?.sevdesk_categories.map(c=><option value={c.id} key={c.id}>{c.name}</option>)}</select></label>
        {rows.length>1&&<label>Wix-Option<input value={option} onChange={e=>{setOption(e.target.value);changed();}} placeholder="Besetzung"/></label>}
      </div>
      <div className="draft-variant-grid">{rows.map((v,i)=><fieldset key={v.key} className="draft-variant-card">
        <legend>Variante {i+1}</legend>
        <label className="job-review"><input type="checkbox" checked={v.selected} onChange={e=>{setRows(old=>old.map(x=>x.key===v.key?{...x,selected:e.target.checked}:x));changed();}}/> Für Anlage auswählen</label>
        <label>SKU {i+1}<input value={v.sku} onChange={e=>updateRow(v.key,"sku",e.target.value.toUpperCase())}/></label>
        {rows.length>1&&<label>Auswahl {i+1}<input value={v.choice} onChange={e=>updateRow(v.key,"choice",e.target.value)}/></label>}
        <label>Bruttopreis EUR {i+1}<input type="number" min="0" step="0.01" value={v.price_gross} onChange={e=>updateRow(v.key,"price_gross",e.target.value)}/></label>
        <label>USt. {i+1}<input type="number" min="0" max="100" step="0.01" value={v.tax_rate} onChange={e=>updateRow(v.key,"tax_rate",e.target.value)}/></label>
        {rows.length>1&&<button type="button" onClick={()=>{setRows(old=>old.filter(x=>x.key!==v.key));changed();}}>Variante {i+1} entfernen</button>}
      </fieldset>)}</div>
      <button className="job-action job-secondary" type="button" disabled={busy||rows.length>=30} onClick={()=>{setRows(old=>[...old,empty()]);if(!option)setOption("Besetzung");changed();}}>Weitere Variante</button>
      <button className="primary-button job-action" type="button" disabled={!valid||busy} onClick={()=>void save()}>Verkauf speichern</button>
      {message&&<p role="status">{message}</p>}
    </article>
    <article className="job-card">
      <h2 className="job-state">Gespeicherten Entwurf freigeben</h2>
      <label>Standardvariante<select value={defaultId} onChange={e=>{setDefaultId(e.target.value);setReviewed(false);}} disabled={dirty}><option value="">Bitte wählen</option>{draft.variants.filter(v=>v.selected).map(v=><option key={v.id} value={v.id}>{v.sku} · {v.price_gross??"Preis fehlt"} EUR</option>)}</select></label>
      <p className="hint">{draft.variants.filter(v=>v.selected).length} gespeicherte Varianten · {draft.data.source_asset?"private Notenquelle":"keine Notenquelle ausgewählt"} · Wix verborgen · sevDesk folgt nach Wix-Bestätigung. Texte und Cover bleiben bis zur weiteren Prüfung Entwurf.</p>
      {!savedReady&&<p className="hint">Speichere Titel, Verkaufsdaten und sevDesk-Kategorie. Bei einer Option müssen mindestens zwei Varianten ausgewählt sein.</p>}
      <label className="job-review"><input type="checkbox" checked={reviewed} disabled={!savedReady} onChange={e=>setReviewed(e.target.checked)}/> Ich habe die gespeicherten Angaben geprüft.</label>
      <button type="button" className="primary-button job-action" disabled={!savedReady||!reviewed||busy} onClick={()=>void submit()}>Anlageaufträge speichern</button>
      {error&&<p role="alert" className="error-message">{error}</p>}
    </article>
  </section>;
}
