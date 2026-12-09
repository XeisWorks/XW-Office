import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, ApiError } from "../api/client";
import type { ProductOnboardingResult } from "../api/types";
import { isChannelConfirmed } from "../utils/onboardingStatus";
import PrecreateSalesPdf from "../components/PrecreateSalesPdf";
import ProviderLinksPanel from "../components/ProviderLinksPanel";

const fieldLabel: Record<string,string> = { name:"Name", partNumber:"SKU", text:"Belegtext", priceGross:"Bruttopreis", taxRate:"Umsatzsteuer",category:"Kategorie",unity:"Einheit" };
const statusLabel = (job: ProductOnboardingResult) => job.complete ? "Anlage bestätigt"
  : job.hub_state === "needs_review" ? "Prüfung erforderlich"
  : job.hub_state === "retrying" ? "Bestätigung noch ausstehend" : "Auftrag gespeichert";

export default function OnboardingJobsPage({ onUnauthorized }: { onUnauthorized: () => void }) {
  const { eventId } = useParams();
  const [job, setJob] = useState<ProductOnboardingResult | null>(null);
  const [jobs, setJobs] = useState<ProductOnboardingResult[]>([]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [reviewed, setReviewed] = useState(false);
  const [retrying, setRetrying] = useState(false);

  const refresh = useCallback(async () => {
    try {
      if (eventId) setJob(await api.getOnboardingJob(eventId));
      else setJobs(await api.listOnboardingJobs());
      setError("");
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) onUnauthorized();
      else setError(e instanceof Error ? e.message : "Auftrag konnte nicht geladen werden.");
    } finally { setLoading(false); }
  }, [eventId, onUnauthorized]);

  useEffect(() => {
    setLoading(true); setJob(null); setReviewed(false);
    void refresh();
  }, [refresh]);
  useEffect(() => {
    if (!eventId || job?.event_id !== eventId || job.complete || job.hub_state === "needs_review") return;
    const timer = window.setInterval(() => void refresh(), 5000);
    return () => window.clearInterval(timer);
  }, [eventId, job, refresh]);

  async function retry() {
    if (!eventId || !reviewed || retrying) return;
    setRetrying(true);
    try {
      setJob(await api.retryOnboardingJob(eventId));
      setReviewed(false); setError("");
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) onUnauthorized();
      else setError(e instanceof Error ? e.message : "Auftrag konnte nicht fortgesetzt werden.");
    } finally { setRetrying(false); }
  }

  return <section className="onboarding-page wix-onboarding onboarding-jobs">
    <p className="eyebrow">{eventId ? "GEFÜHRTE ANLAGE · SCHRITT 4 / 4" : "PRODUCT HUB · ANLAGE"}</p>
    <h1>{eventId ? "Anlageauftrag" : "Anlageaufträge"}</h1>
    {eventId && <Link className="job-back" to="/onboarding-jobs">Alle Anlageaufträge</Link>}
    {loading && <p role="status">Status wird geladen …</p>}
    {error && <p className="error-message" role="alert">{error}</p>}
    {!eventId && <>
      <p className="hint">Letzte 50 Aufträge · geräteübergreifend</p>
      {!loading && !error && jobs.length === 0 && <p>Noch keine Anlageaufträge.</p>}
      <div className="job-history">
        {jobs.map(item => <article key={item.event_id} className="job-card">
          <strong>{item.sku} · {item.title}</strong>
          <p className="job-state">{statusLabel(item)}</p>
          <Link className="primary-button job-action" to={`/onboarding-jobs/${item.event_id}`}>Auftrag öffnen</Link>
        </article>)}
      </div>
      <Link className="primary-button job-action" to="/products/new">Neues Produkt anlegen</Link>
      <button type="button" className="job-action job-secondary" onClick={() => void refresh()}>Status aktualisieren</button>
    </>}
    {eventId && job?.event_id === eventId && <>
      <p className="job-title">{job.sku} · {job.title}</p>
      <article className="job-card">
        <h2 role="status" className="job-state">{statusLabel(job)}</h2>
        <p className="hint">{job.complete ? "Wix- und sevDesk-Zuordnungen bestätigt. Stammdatenabgleich separat prüfen."
          : "Der Auftrag ist gespeichert. Du kannst diese Seite verlassen und den Status später erneut öffnen."}</p>
        <div className="job-channels">
          <div className="job-channel"><strong>Product Hub</strong><span>Entwurf reserviert</span></div>
          {job.channels.map(item => <div key={item.channel} className="job-channel">
            <strong>{item.channel === "wix" ? "Wix" : "sevDesk"}</strong>
            <span className={isChannelConfirmed(item.state) ? "job-confirmed" : ""}>
              {isChannelConfirmed(item.state) ? "Bestätigt" : item.state === "queued" ? "Bestätigung ausstehend"
                : item.state === "blocked" && item.channel === "sevdesk" && !job.channels.some(channel=>channel.channel==="wix"&&isChannelConfirmed(channel.state)) ? "Wartet auf Wix" : "Prüfung ausstehend"}
            </span>
            {!!item.review_fields?.length && <small className="job-state">Zu prüfen: {item.review_fields.map(field=>fieldLabel[field]??field).join(", ")}</small>}
          </div>)}
        </div>
        <p className="hint">{!job.complete && job.hub_state !== "needs_review" ? "Letzter Stand wird automatisch aktualisiert." : "Gespeicherter Auftragsstatus."}</p>
        <button className="job-action job-secondary" type="button" onClick={() => void refresh()}>Status aktualisieren</button>
        <Link className="primary-button job-action" to={`/products/${job.product_id}`}>Produkt im Hub öffnen</Link>
        {job.digital_file_pending && !job.channels.some(channel=>channel.channel==="wix"&&isChannelConfirmed(channel.state)) && <PrecreateSalesPdf key={job.variant_id} productId={job.product_id} variantId={job.variant_id} onUnauthorized={onUnauthorized} onSaved={()=>void refresh()}/>}
        {job.digital_file_pending && job.channels.some(channel=>channel.channel==="wix"&&isChannelConfirmed(channel.state)) && <div className="publish-note"><strong>Digitale Verkaufsdatei ausstehend</strong><p>Die Anlage ist keine Verkaufsfreigabe. Private Verkaufs-PDF und Sichtbarkeit separat prüfen.</p><Link className="job-action job-secondary" to={`/products/${job.product_id}?tab=layout`}>Zu LAYOUT</Link></div>}
        {job.channels.some(item=>item.channel==="sevdesk"&&item.review_fields?.length) && <Link className="job-action job-secondary" to={`/products/${job.product_id}?tab=channels`}>Zum sevDesk-Artikelabgleich</Link>}
      </article>
      {job.channels.some(channel=>isChannelConfirmed(channel.state)) && <ProviderLinksPanel key={`${job.product_id}:${job.variant_id}:${job.complete}`} productId={job.product_id} variantId={job.variant_id} onUnauthorized={onUnauthorized}/>}
      {job.hub_state === "needs_review" && <article className="job-card">
        <h2 className="job-state">Auftrag prüfen</h2>
        <p className="hint">Wix und sevDesk auf die SKU prüfen. Nur derselbe gespeicherte Auftrag wird fortgesetzt. Unklare Anlage-Claims bleiben gesperrt.</p>
        <label className="job-review"><input type="checkbox" checked={reviewed} onChange={e => setReviewed(e.target.checked)} /> Ich habe den externen Stand geprüft.</label>
        <button className="primary-button job-action" type="button" disabled={!reviewed || retrying} onClick={() => void retry()}>{retrying ? "Wird gespeichert …" : "Geprüften Auftrag fortsetzen"}</button>
      </article>}
    </>}
    {eventId && !job && !loading && <button className="job-action job-secondary" onClick={() => void refresh()}>Status aktualisieren</button>}
  </section>;
}
