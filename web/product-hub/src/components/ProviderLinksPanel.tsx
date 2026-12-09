import { useState } from "react";
import { api } from "../api/client";
import { useApi } from "../hooks/useApi";

const identityLabels: Record<string, string> = {
  mapped: "Eindeutig zugeordnetes Hauptprodukt", ambiguous: "Zuordnung nicht eindeutig – Übersicht verwenden",
  unmapped: "Noch nicht zugeordnet", unconfigured: "Wix-Site noch nicht konfiguriert",
};
const shopLabels: Record<string, string> = {
  not_checked: "Nur für von Wix bestätigte sichtbare Produkte.", hidden: "Wix bestätigt: Produkt verborgen.",
  confirmed_visible: "Wix bestätigt: sichtbar. Erreichbarkeit im Shop separat prüfen.",
  unavailable: "Wix-Stand nicht verfügbar; kein Shop-Link.", invalid_url: "Kein bestätigter Shop-Link verfügbar.",
};

export default function ProviderLinksPanel({productId, variantId, onUnauthorized}: {
  productId: string; variantId?: string; onUnauthorized: () => void;
}) {
  const [verification, setVerification] = useState(0);
  const [copyStatus, setCopyStatus] = useState("");
  const result = useApi(() => api.getProviderLinks(productId, variantId, verification > 0), [productId, variantId, verification], onUnauthorized);
  const links = result.data && Array.isArray(result.data.sevdesk_articles) ? result.data : null;
  async function copySku(sku: string) {
    try { await navigator.clipboard.writeText(sku); setCopyStatus(`SKU ${sku} kopiert.`); }
    catch { setCopyStatus(`Bitte SKU ${sku} manuell markieren und kopieren.`); }
  }
  return <section className="content-draft-panel provider-links" aria-label="Externe Artikel öffnen">
    <h3>Externe Artikel öffnen</h3>
    <p>Verknüpfte Ziele · keine Änderung durch Öffnen</p>
    {result.loading && <p role="status">Links werden geprüft …</p>}
    {(result.error || (!result.loading && !links)) && <p role="alert" className="hint-error">Links konnten nicht geladen werden.</p>}
    {links && <div className="provider-link-grid">
      <article><h4>Wix</h4><p>{identityLabels[links.wix_identity]}</p>
        {links.wix_editor_url && <a className="primary-button" href={links.wix_editor_url} target="_blank" rel="noopener noreferrer">Wix-Produkteditor öffnen</a>}
        {links.wix_overview_url && <a className="provider-secondary" href={links.wix_overview_url} target="_blank" rel="noopener noreferrer">Wix-Produktübersicht</a>}
        {links.wix_editor_url && <><button className="provider-secondary" type="button" disabled={result.loading} onClick={()=>setVerification(value=>value+1)}>Shop-Link prüfen</button>
          {!result.loading && !result.error && links.shop_url && <a className="provider-secondary" href={links.shop_url} target="_blank" rel="noopener noreferrer">Im Shop öffnen</a>}
          {!result.loading && <small>{shopLabels[links.shop_status]}</small>}</>}
      </article>
      <article><h4>sevDesk</h4>
        {links.sevdesk_articles.length ? <><p>Artikelzuordnungen</p>{links.sevdesk_articles.map(article=><div className="provider-article" key={article.variant_id}><strong>{article.sku}</strong><small>Part-ID {article.part_id}</small><button type="button" className="provider-secondary" onClick={()=>void copySku(article.sku)}>SKU {article.sku} kopieren</button></div>)}
          {links.sevdesk_app_url && <a className="provider-secondary" href={links.sevdesk_app_url} target="_blank" rel="noopener noreferrer">sevDesk öffnen</a>}
          <small>In Produkte / Inventar nach SKU suchen. Direkter Artikellink nicht verifiziert.</small></> : <p>Noch kein eindeutiger Artikel zugeordnet.</p>}
        {copyStatus && <p role="status">{copyStatus}</p>}
      </article>
    </div>}
  </section>;
}
