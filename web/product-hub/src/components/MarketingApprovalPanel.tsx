import { useEffect, useState } from "react";
import { api, ApiError } from "../api/client";
import type { ProductAsset } from "../api/types";
const roles: Record<string, string> = {COVER:"Hauptbild", GALLERY_IMAGE:"Zusatzbild", VIDEO:"Produktvideo", SAMPLE_SCORE:"Erzeugte Beispielseite"};
function publicMedia(asset: ProductAsset): string | null {
  if (!["WIX_MEDIA", "EXTERNAL_URL"].includes(asset.storage_kind) || !["ok", "unknown"].includes(asset.health_status)) return null;
  try {const url = new URL(asset.source_url ?? "");return url.protocol === "https:" && ["static.wixstatic.com", "video.wixstatic.com", "media.wix.com"].includes(url.hostname) && !url.username && !url.password && !url.search && !url.hash && !url.port ? url.href : null;} catch {return null;}
}
function generatedSample(asset: ProductAsset): boolean {return ((asset.role === "SAMPLE_SCORE" && asset.source_channel === "sample-page-render") || (asset.role === "COVER" && asset.source_channel === "cover-render")) && asset.storage_kind === "OBJECT_STORAGE" && asset.health_status === "ok" && asset.mime_type === "image/jpeg";}
function ApprovalCard({asset, onChange, onUnauthorized}: {asset: ProductAsset; onChange: () => void; onUnauthorized: () => void}) {
  const [blobUrl, setBlobUrl] = useState("");
  const [reviewed, setReviewed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const publicUrl = publicMedia(asset);
  const sample = generatedSample(asset);
  const canApprove = asset.role in roles && (!!publicUrl || sample);
  useEffect(() => () => {if (blobUrl) URL.revokeObjectURL(blobUrl);}, [blobUrl]);
  function handleError(reason: unknown) {if (reason instanceof ApiError && reason.status === 401) onUnauthorized();setError(reason instanceof Error ? reason.message : String(reason));}
  async function preview() {setBusy(true);setError("");try {setBlobUrl(URL.createObjectURL(await api.getSampleAssetPreview(asset.product_id, asset.id)));}catch(reason){handleError(reason);}finally{setBusy(false);}}
  async function approve(approved: boolean) {setBusy(true);setError("");try{await api.setMarketingApproval(asset.product_id, asset.id, asset.row_version, approved);setReviewed(false);onChange();}catch(reason){handleError(reason);}finally{setBusy(false);}}
  const previewUrl = blobUrl || publicUrl;
  return <article className="marketing-asset-card" aria-label={`${roles[asset.role] ?? asset.role} Marketingfreigabe`}>
    <strong>{roles[asset.role] ?? asset.role}</strong>
    <small className={asset.public_share_allowed ? "coverage-ok" : "coverage-warning"}>{asset.public_share_allowed ? "Freigegeben" : "Noch nicht freigegeben"}</small>
    {previewUrl && (asset.role === "VIDEO" ? <video controls preload="none" src={previewUrl} aria-label="Produktvideo Vorschau"/> : <img src={previewUrl} alt={`${roles[asset.role]} Vorschau`} loading="lazy" referrerPolicy="no-referrer"/>)}
    {sample && !blobUrl && <button className="projection-secondary" type="button" disabled={busy} onClick={preview}>Vorschau anzeigen</button>}
    {asset.public_share_allowed ? <button className="projection-secondary" disabled={busy} type="button" onClick={()=>approve(false)}>Freigabe widerrufen</button> : canApprove && <>
      <p>Dieses Medium darf nach Prüfung in Marketingpakete und öffentliche Händleransichten gelangen.</p>
      <label className="marketing-check"><input type="checkbox" checked={reviewed} disabled={busy || !previewUrl} onChange={event=>setReviewed(event.target.checked)}/>Vorschau geprüft</label>
      <button className="primary-button" type="button" disabled={busy || !reviewed || !previewUrl} onClick={()=>approve(true)}>Für Marketing freigeben</button>
    </>}
    {error && <p role="alert" className="hint-error">{error}</p>}
  </article>;
}
export default function MarketingApprovalPanel({assets, onChange, onUnauthorized}: {assets: ProductAsset[]; onChange: () => void; onUnauthorized: () => void}) {
  const eligible = assets.filter(asset => asset.public_share_allowed || (asset.role in roles && (publicMedia(asset) || generatedSample(asset))));
  if (!eligible.length) return null;
  return <section className="content-draft-panel marketing-approval" aria-label="Marketingfreigabe"><h3>Marketingfreigabe</h3><p>Nur geprüfte Bilder, Videos und erzeugte Beispielseiten. Keine Druck-PDFs oder privaten Quellen.</p><div className="marketing-asset-grid">{eligible.map(asset=><ApprovalCard key={`${asset.id}:${asset.row_version}`} asset={asset} onChange={onChange} onUnauthorized={onUnauthorized}/>)}</div></section>;
}
