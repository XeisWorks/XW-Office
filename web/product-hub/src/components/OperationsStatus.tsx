import { useState } from "react";
import { api } from "../api/client";
import { useApi } from "../hooks/useApi";
const connectionLabels:Record<string,string>={wix:"Wix",sevdesk:"sevDesk",openai:"OpenAI",gemini:"Gemini",onedrive:"OneDrive",r2:"R2"};
const featureLabels:Record<string,string>={wix_write:"Wix",sevdesk_projection:"sevDesk",sevdesk_auto_correct:"Automatische sevDesk-Korrektur",onboarding:"Neuanlage",asset_worker:"Asset-Worker"};
const states:Record<string,string>={missing:"Kein Heartbeat",online:"Online",degraded:"Prüfung erforderlich",stale:"Heartbeat veraltet",invalid:"Status ungültig"};
function date(value?:string){if(!value)return "Nicht bestätigt";const parsed=new Date(value);return Number.isNaN(parsed.valueOf())?"Nicht bestätigt":parsed.toLocaleString("de-AT");}
export default function OperationsStatus({onUnauthorized}:{onUnauthorized:()=>void}){
  const [reload,setReload]=useState(0);
  const {data,loading,error}=useApi(api.getOperations,[reload],onUnauthorized);
  const worker=data?.catalog_worker;
  return <section className="hub-operations wix-variant-editor" aria-label="Betriebsstatus">
    <h2>Betriebsstatus</h2><p>Systemstatus und Konfiguration · keine Schreibaktion</p>
    <div className="wix-category-panel wix-upload-panel"><h3>Katalog-Worker</h3>
      {error?<p className="hint-error" role="alert">Betriebsstatus nicht verfügbar. {error}</p>:loading?<p role="status">Betriebsstatus wird geladen …</p>:worker&&<>
        <strong className={worker.state==="online"?"ops-good":"ops-warning"}>{states[worker.state]??"Unbekannt"}</strong>
        <p>{worker.state==="missing"?"Keine regelmäßige Katalogverarbeitung bestätigt.":worker.state==="online"?"Worker meldet sich regelmäßig.":"Katalogverarbeitung prüfen."}</p>
        <dl className="ops-rows">
          <div><dt>API-Stand</dt><dd title={data.build_sha}>{data.build_sha.slice(0,8)}</dd></div>
          <div><dt>Datenbank</dt><dd>{data.database_revisions.join(", ")||"Nicht bestätigt"}</dd></div>
          {worker.at&&<div><dt>Heartbeat</dt><dd>{date(worker.at)}</dd></div>}
          {worker.last_scan_at&&<div><dt>Letzter Scan</dt><dd>{date(worker.last_scan_at)}{worker.last_scan_success===false?" · Fehler":""}</dd></div>}
          {worker.build_sha&&<div><dt>Worker-Stand</dt><dd title={worker.build_sha}>{worker.build_sha.slice(0,8)}</dd></div>}
          {worker.at&&<div><dt>Auftragsverarbeitung</dt><dd>{worker.apply?"Freigegebene Aufträge":"Nur Quellprüfung"}</dd></div>}
        </dl>
      </>}
      <button type="button" className="primary-button wix-variant-submit" disabled={loading} onClick={()=>setReload(n=>n+1)}>Status aktualisieren</button>
    </div>
    {data&&!error&&!loading&&<div className="wix-category-panel wix-upload-panel"><h3>Verbindungen</h3>
      <dl className="ops-rows">{Object.entries(connectionLabels).map(([key,label])=><div key={key}><dt>{label}</dt><dd className={data.configured[key]?"ops-good":"ops-warning"}>{data.configured[key]?"Konfiguriert":"Konfiguration fehlt"}</dd></div>)}</dl>
      <p>Konfiguriert bedeutet nicht fachlich abgenommen.</p><h3>Schreibfreigaben</h3>
      <dl className="ops-rows">{Object.entries(featureLabels).map(([key,label])=><div key={key}><dt>{label}</dt><dd className={data.features[key]?"ops-good":"ops-warning"}>{data.features[key]?"An":"Aus"}</dd></div>)}</dl>
    </div>}
  </section>;
}
