import { useState, type FormEvent } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { api, ConflictApiError } from "../api/client";
import AsyncState from "../components/AsyncState";
import WixEditorWorkspace from "../components/WixEditorWorkspace";
import WixVariantEditor from "../components/WixVariantEditor";
import MarketingApprovalPanel from "../components/MarketingApprovalPanel";
import ProductLayoutPanel from "../components/ProductLayoutPanel";
import ProviderLinksPanel from "../components/ProviderLinksPanel";
import { SevdeskProjectionPanel } from "../components/SevdeskProjectionPanel";
import StatusBadge from "../components/StatusBadge";
import { healthTone, readinessTone, syncTone } from "../components/tone";
import { useApi } from "../hooks/useApi";
import type { ContentProvider, GeneratedContent, ProductDetail, ProductAsset } from "../api/types";

function existingBulletPoints(product: ProductDetail): string[] {
  const raw = product.attributes?.bullet_points;
  return Array.isArray(raw) ? raw.filter((item): item is string => typeof item === "string") : [];
}

function isWixGalleryAsset(asset: ProductAsset): boolean {
  return ["COVER", "GALLERY_IMAGE", "VIDEO", "OTHER"].includes(asset.role) &&
    asset.storage_kind === "WIX_MEDIA" && asset.source_channel === "wix";
}
function galleryLabel(asset: ProductAsset): string {
  return asset.role === "COVER" ? "Hauptbild" : asset.role === "GALLERY_IMAGE" ? "Zusatzbild" :
    asset.role === "VIDEO" ? "Video" : "Unbekanntes Medium";
}

interface ProductDetailPageProps {
  onUnauthorized: () => void;
}

type TabKey = "variants" | "assets" | "layout" | "channels" | "improvements" | "audit";

const TABS: { key: TabKey; label: string }[] = [
  { key: "variants", label: "Varianten" },
  { key: "assets", label: "Assets / Print" },
  { key: "layout", label: "LAYOUT" },
  { key: "channels", label: "Sync / Kanäle" },
  { key: "improvements", label: "Verbesserungen" },
  { key: "audit", label: "Audit-Log" },
];

const SEVERITIES = ["info", "minor", "major", "critical"] as const;

function formatDate(value: string | null): string {
  return value ? new Date(value).toLocaleString("de-DE") : "—";
}

export default function ProductDetailPage(props: ProductDetailPageProps) {
  const { id = "" } = useParams<{ id: string }>();
  return <ProductDetailWorkspace key={id} id={id} {...props}/>;
}

function ProductDetailWorkspace({ id, onUnauthorized }: ProductDetailPageProps & { id: string }) {
  const [params, setParams] = useSearchParams();
  const tab = TABS.find(item => item.key === params.get("tab"))?.key ?? "variants";
  function setTab(next: TabKey) {
    if (tab === next) return;
    const updated = new URLSearchParams(params);
    updated.set("tab", next);
    setParams(updated);
  }
  const [refreshKey, setRefreshKey] = useState(0);
  const refresh = () => setRefreshKey((key) => key + 1);

  const product = useApi(() => api.getProduct(id), [id, refreshKey], onUnauthorized);
  const readiness = useApi(() => api.getReadiness(id), [id, refreshKey], onUnauthorized);
  const variants = useApi(() => api.getVariants(id), [id, refreshKey], onUnauthorized);
  const assets = useApi(() => api.getAssets(id), [id, refreshKey], onUnauthorized);
  const channels = useApi(() => api.getChannels(id), [id, refreshKey], onUnauthorized);
  const tags = useApi(() => api.getTags(id), [id, refreshKey], onUnauthorized);
  const improvements = useApi(() => api.getImprovements(id), [id, refreshKey], onUnauthorized);
  const audit = useApi(() => api.getAudit(id), [id, refreshKey], onUnauthorized);
  const conflicts = useApi(
    () => api.listConflicts({ product_id: id }),
    [id, refreshKey],
    onUnauthorized,
  );

  const wixMapped = Boolean(channels.data?.some((mapping) => mapping.channel === "wix"));
  const [showWixEditor, setShowWixEditor] = useState(false);
  const [projectionVariant, setProjectionVariant] = useState("");
  const [wixProposal, setWixProposal] = useState<{ description: string; bulletPoints: string[] } | null>(null);

  // -- product Stammdaten edit form -----------------------------------------------
  const [editingProduct, setEditingProduct] = useState(false);
  const [productForm, setProductForm] = useState<{
    name: string;
    status: string;
    category: string;
    short_description: string;
    description: string;
    sku: string;
  } | null>(null);
  const [productSaving, setProductSaving] = useState(false);
  const [productError, setProductError] = useState<string | null>(null);

  function startEditingProduct(current: ProductDetail) {
    setProductForm({
      name: current.name,
      status: current.status,
      category: current.category ?? "",
      short_description: current.short_description ?? "",
      description: current.description ?? "",
      sku: current.sku,
    });
    setProductError(null);
    setEditingProduct(true);
  }

  async function handleProductSubmit(event: FormEvent, current: ProductDetail) {
    event.preventDefault();
    if (!productForm) return;
    setProductSaving(true);
    setProductError(null);
    try {
      await api.updateProduct(id, {
        expected_row_version: current.row_version,
        ...(!wixMapped ? { name: productForm.name, description: productForm.description } : {}),
        status: productForm.status,
        category: productForm.category,
        short_description: productForm.short_description,
      });
      if (!wixMapped && productForm.sku.trim().toUpperCase() !== current.sku) {
        await api.renameProductSku(id, {
          expected_row_version: current.row_version + 1,
          sku: productForm.sku,
        });
      }
      setEditingProduct(false);
      refresh();
    } catch (err) {
      if (err instanceof ConflictApiError) {
        setProductError(
          "Wurde zwischenzeitlich geändert - bitte aktuellen Stand laden und erneut versuchen.",
        );
        refresh();
      } else {
        setProductError(err instanceof Error ? err.message : String(err));
      }
    } finally {
      setProductSaving(false);
    }
  }

  // -- OpenAI description/bullet-point generator ----------------------------------
  const [provider, setProvider] = useState<ContentProvider>("openai");
  const [bulletText, setBulletText] = useState("");
  const [draft, setDraft] = useState<GeneratedContent | null>(null);
  const [generating, setGenerating] = useState(false);
  const [applyingDraft, setApplyingDraft] = useState(false);
  const [generateError, setGenerateError] = useState<string | null>(null);

  async function handleGenerateContent() {
    setGenerating(true);
    setGenerateError(null);
    try {
      const generated = await api.generateContent(id, provider);
      setDraft(generated);
      setBulletText(generated.bullet_points.join("\n"));
    } catch (err) {
      setGenerateError(err instanceof Error ? err.message : String(err));
    } finally {
      setGenerating(false);
    }
  }

  async function handleApplyDraft(current: ProductDetail) {
    if (!draft) return;
    setApplyingDraft(true);
    setGenerateError(null);
    try {
      if (draft.base_row_version !== current.row_version) {
        setGenerateError("Produktstand geändert. Bitte neuen Entwurf erzeugen.");
        return;
      }
      if (wixMapped) {
        setWixProposal({ description: draft.description, bulletPoints: bulletText.split("\n").map((line) => line.trim()).filter(Boolean) });
        setShowWixEditor(true);
        return;
      }
      await api.applyContentDraft(id, {
        expected_row_version: draft.base_row_version,
        description: draft.description,
        bullet_points: bulletText.split("\n").map((line) => line.trim()).filter(Boolean),
      });
      setDraft(null);
      refresh();
    } catch (err) {
      if (err instanceof ConflictApiError) {
        setGenerateError(
          "Wurde zwischenzeitlich geändert - bitte aktuellen Stand laden und erneut versuchen.",
        );
        refresh();
      } else {
        setGenerateError(err instanceof Error ? err.message : String(err));
      }
    } finally {
      setApplyingDraft(false);
    }
  }

  // -- sevDesk variant mapping ----------------------------------------------------
  const [sevdeskVariantId, setSevdeskVariantId] = useState("");
  const [sevdeskPartId, setSevdeskPartId] = useState("");
  const [sevdeskMappingSaving, setSevdeskMappingSaving] = useState(false);
  const [sevdeskMappingError, setSevdeskMappingError] = useState<string | null>(null);
  const [sevdeskMappingSuccess, setSevdeskMappingSuccess] = useState<string | null>(null);

  async function handleSevdeskMapping(event: FormEvent) {
    event.preventDefault();
    const partId = sevdeskPartId.trim();
    if (!sevdeskVariantId || !partId) return;
    setSevdeskMappingSaving(true);
    setSevdeskMappingError(null);
    setSevdeskMappingSuccess(null);
    try {
      await api.assignVariantSevdeskPart(id, sevdeskVariantId, { part_id: partId });
      setSevdeskPartId("");
      setSevdeskMappingSuccess("sevDesk-Part wurde der Variante zugeordnet.");
      refresh();
    } catch (err) {
      setSevdeskMappingError(err instanceof Error ? err.message : String(err));
    } finally {
      setSevdeskMappingSaving(false);
    }
  }

  async function handleRemoveSevdeskMapping(variantId: string) {
    if (!window.confirm("sevDesk-Part-Zuordnung dieser Variante entfernen?")) return;
    setSevdeskMappingSaving(true);
    setSevdeskMappingError(null);
    setSevdeskMappingSuccess(null);
    try {
      await api.removeVariantSevdeskPart(id, variantId);
      setSevdeskMappingSuccess("sevDesk-Part-Zuordnung wurde entfernt.");
      refresh();
    } catch (err) {
      setSevdeskMappingError(err instanceof Error ? err.message : String(err));
    } finally {
      setSevdeskMappingSaving(false);
    }
  }

  // -- tags ----------------------------------------------------------------------
  const [tagCode, setTagCode] = useState("");
  const [tagError, setTagError] = useState<string | null>(null);

  async function handleAddTag(event: FormEvent) {
    event.preventDefault();
    const code = tagCode.trim().toUpperCase();
    if (!code) return;
    setTagError(null);
    try {
      await api.addTag(id, code);
      setTagCode("");
      refresh();
    } catch (err) {
      setTagError(err instanceof Error ? err.message : String(err));
    }
  }

  async function handleRemoveTag(tagId: string) {
    try {
      await api.removeTag(id, tagId);
      refresh();
    } catch (err) {
      setTagError(err instanceof Error ? err.message : String(err));
    }
  }

  // -- improvements: add + resolve -------------------------------------------------
  const [newImprovement, setNewImprovement] = useState("");
  const [newSeverity, setNewSeverity] = useState<(typeof SEVERITIES)[number]>("minor");
  const [improvementError, setImprovementError] = useState<string | null>(null);

  async function handleAddImprovement(event: FormEvent) {
    event.preventDefault();
    const description = newImprovement.trim();
    if (!description) return;
    setImprovementError(null);
    try {
      await api.createImprovement(id, { description, severity: newSeverity });
      setNewImprovement("");
      refresh();
    } catch (err) {
      setImprovementError(err instanceof Error ? err.message : String(err));
    }
  }

  async function handleResolveImprovement(improvementId: string, rowVersion: number) {
    setImprovementError(null);
    try {
      await api.updateImprovement(id, improvementId, {
        expected_row_version: rowVersion,
        status: "resolved",
      });
      refresh();
    } catch (err) {
      if (err instanceof ConflictApiError) {
        refresh();
      } else {
        setImprovementError(err instanceof Error ? err.message : String(err));
      }
    }
  }

  return (
    <section>
      <p>
        <Link to="/products">&larr; zurück zur Liste</Link>
      </p>

      <AsyncState loading={product.loading} error={product.error} />

      {product.data && (
        <>
          <header className="detail-header">
            {!editingProduct ? (
              <>
                <div className="detail-header-row">
                  <h1>{product.data.name}</h1>
                  <div className="detail-header-actions">
                    {conflicts.data && conflicts.data.total > 0 && (
                      <Link to={`/conflicts/${conflicts.data.items[0].id}`}>
                        Konflikte ({conflicts.data.total})
                      </Link>
                    )}
                    {wixMapped && <button type="button" className="primary-button" onClick={() => { setWixProposal(null); setShowWixEditor(true); }}>Wix-Shop bearbeiten</button>}
                    <button type="button" disabled={channels.loading || Boolean(channels.error)} onClick={() => startEditingProduct(product.data!)}>
                      {wixMapped ? "Interne Angaben bearbeiten" : "Bearbeiten"}
                    </button>
                  </div>
                </div>
                <p className="detail-sub">
                  {product.data.sku} · {product.data.product_type}
                  {product.data.category ? ` · ${product.data.category}` : ""}
                  {product.data.brand_name ? ` · ${product.data.brand_name}` : ""}
                </p>
                {product.data.short_description && <p>{product.data.short_description}</p>}
                {existingBulletPoints(product.data).length > 0 && (
                  <ul className="bullet-points-list">
                    {existingBulletPoints(product.data).map((point, index) => (
                      <li key={index}>{point}</li>
                    ))}
                  </ul>
                )}
                <section className="content-draft-panel" aria-label="KI-Textentwurf">
                  <h3>KI-Textentwurf</h3>
                  <p>Nur bekannte Produktdaten verwenden. Kein automatisches Speichern.</p>
                  <label>KI-Anbieter
                    <select value={provider} onChange={(event) => setProvider(event.target.value as ContentProvider)} disabled={generating || applyingDraft}>
                      <option value="openai">OpenAI</option>
                      <option value="gemini">Google Gemini</option>
                    </select>
                  </label>
                  <button type="button" onClick={handleGenerateContent} disabled={generating || applyingDraft || Boolean(draft)}>
                    {generating ? "Generiere..." : "Vorschlag erzeugen"}
                  </button>
                  {generateError && <p role="alert" className="hint hint-error">{generateError}</p>}
                  {draft && <>
                    <p className="draft-source">Entwurf · {draft.model} · Basisversion {draft.base_row_version}</p>
                    <label>Beschreibung
                      <textarea rows={5} value={draft.description} disabled={applyingDraft} onChange={(event) => setDraft({ ...draft, description: event.target.value })} />
                    </label>
                    <label>Stichpunkte (ein Punkt je Zeile)
                      <textarea rows={4} value={bulletText} disabled={applyingDraft} onChange={(event) => setBulletText(event.target.value)} />
                    </label>
                    <p>Vor dem Speichern mit den Werkdaten vergleichen. Fehlende Angaben nicht erfinden.</p>
                    {draft.base_row_version !== product.data.row_version && <p role="alert">Produktstand aktualisiert. Bitte Entwurf verwerfen und erneut erzeugen.</p>}
                    <div className="edit-form-actions">
                      <button type="button" onClick={() => handleApplyDraft(product.data!)}
                        disabled={channels.loading || Boolean(channels.error) || applyingDraft || !draft.description.trim() || bulletText.split("\n").filter((line) => line.trim()).length > 5 || draft.base_row_version !== product.data.row_version}>
                        {wixMapped ? "Text im Wix-Editor prüfen" : "Geprüften Text übernehmen"}
                      </button>
                      <button type="button" className="link-button" onClick={() => setDraft(null)} disabled={applyingDraft}>Entwurf verwerfen</button>
                    </div>
                  </>}
                </section>
                {wixMapped && showWixEditor && <WixEditorWorkspace productId={id} proposal={wixProposal}
                  onTextConfirmed={() => { setDraft(null); refresh(); }} onMetadataConfirmed={refresh} onUnauthorized={onUnauthorized}/>}
              </>
            ) : (
              productForm && (
                <form
                  className="edit-form"
                  onSubmit={(event) => handleProductSubmit(event, product.data!)}
                >
                  <label>
                    Name
                    <input
                      disabled={wixMapped}
                      value={productForm.name}
                      onChange={(e) => setProductForm({ ...productForm, name: e.target.value })}
                    />
                  </label>
                  <label>
                    SKU
                    <input
                      disabled={wixMapped}
                      value={productForm.sku}
                      onChange={(e) => setProductForm({ ...productForm, sku: e.target.value })}
                    />
                  </label>
                  <label>
                    Status
                    <input
                      value={productForm.status}
                      onChange={(e) => setProductForm({ ...productForm, status: e.target.value })}
                    />
                  </label>
                  <label>
                    Kategorie
                    <input
                      value={productForm.category}
                      onChange={(e) => setProductForm({ ...productForm, category: e.target.value })}
                    />
                  </label>
                  <label>
                    Kurzbeschreibung
                    <input
                      value={productForm.short_description}
                      onChange={(e) =>
                        setProductForm({ ...productForm, short_description: e.target.value })
                      }
                    />
                  </label>
                  <label>
                    Beschreibung
                    <textarea
                      disabled={wixMapped}
                      value={productForm.description}
                      onChange={(e) =>
                        setProductForm({ ...productForm, description: e.target.value })
                      }
                    />
                  </label>
                  {productError && <p className="hint hint-error">{productError}</p>}
                  <div className="edit-form-actions">
                    <button type="submit" disabled={productSaving}>
                      Speichern
                    </button>
                    <button
                      type="button"
                      className="link-button"
                      onClick={() => setEditingProduct(false)}
                      disabled={productSaving}
                    >
                      Abbrechen
                    </button>
                  </div>
                </form>
              )
            )}
          </header>

          {readiness.data && (
            <div className="readiness-row">
              <StatusBadge label="Wix" tone={readinessTone(readiness.data.wix_ready)} />
              <StatusBadge label="B2B" tone={readinessTone(readiness.data.b2b_ready)} />
              <StatusBadge label="Print" tone={readinessTone(readiness.data.print_ready)} />
              <StatusBadge label="sevdesk" tone={readinessTone(readiness.data.sevdesk_ready)} />
            </div>
          )}

          <div className="tag-row">
            {(tags.data ?? []).map((tag) => (
              <span key={tag.id} className="tag-chip">
                {tag.label}
                <button type="button" onClick={() => handleRemoveTag(tag.id)} aria-label={`${tag.label} entfernen`}>
                  ×
                </button>
              </span>
            ))}
            <form className="tag-add-form" onSubmit={handleAddTag}>
              <input
                placeholder="Tag-Code, z. B. AMAZON"
                value={tagCode}
                onChange={(e) => setTagCode(e.target.value)}
              />
              <button type="submit">+ Tag</button>
            </form>
          </div>
          {tagError && <p className="hint hint-error">{tagError}</p>}

          <nav className="tab-bar" aria-label="Produktbereiche">
            {TABS.map((entry) => (
              <button
                key={entry.key}
                type="button"
                className={tab === entry.key ? "tab-active" : ""}
                aria-pressed={tab === entry.key}
                onClick={() => setTab(entry.key)}
              >
                {entry.label}
              </button>
            ))}
          </nav>
          <label className="mobile-product-section">Produktbereich
            <select aria-label="Produktbereich" value={tab} onChange={event=>setTab(event.target.value as TabKey)}>
              {TABS.map(entry=><option key={entry.key} value={entry.key}>{entry.label}</option>)}
            </select>
          </label>

          {tab === "variants" && (
            <>
              <div className="variant-section-heading">
                <h2>Varianten</h2>
                <Link className="primary-button" to={`/products/${id}/variants/new`}>Variante hinzufügen</Link>
              </div>
              <AsyncState
                loading={variants.loading}
                error={variants.error}
                empty={!variants.loading && !variants.error && (variants.data?.length ?? 0) === 0}
              />
              {variants.data && variants.data.length > 0 && (
                <div className="variant-table-scroll"><table className="data-table">
                  <thead>
                    <tr>
                      <th>SKU</th>
                      <th>Name</th>
                      <th>Standard</th>
                      <th>Aktiv</th>
                      <th>Bestandsführung</th>
                      <th>Geändert am</th>
                    </tr>
                  </thead>
                  <tbody>
                    {variants.data.map((variant) => (
                      <tr key={variant.id}>
                        <td>{variant.sku}</td>
                        <td>{variant.name ?? "—"}</td>
                        <td>{variant.is_default ? "ja" : "nein"}</td>
                        <td>{variant.active ? "ja" : "nein"}</td>
                        <td>{variant.stock_enabled ? "ja" : "nein"}</td>
                        <td>{formatDate(variant.updated_at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table></div>
              )}
              {wixMapped && variants.data && <WixVariantEditor productId={id} productType={product.data.product_type} variants={variants.data.filter(variant =>
                channels.data?.some(mapping => mapping.channel === "wix" && mapping.entity_type === "variant" &&
                  mapping.internal_entity_id === variant.id && mapping.external_parent_id))}
                onConfirmed={refresh} onUnauthorized={onUnauthorized}/>}
            </>
          )}

          {tab === "layout" && <ProductLayoutPanel product={product.data} assets={assets.data ?? []} onRefresh={refresh} onUnauthorized={onUnauthorized}/>}

          {tab === "assets" && (
            <>
              <AsyncState
                loading={assets.loading}
                error={assets.error}
                empty={!assets.loading && !assets.error && (assets.data?.length ?? 0) === 0}
              />
              {assets.data && assets.data.length > 0 && (
                <>
                  {assets.data.some(isWixGalleryAsset) && (
                    <section className="wix-gallery" aria-label="Wix-Galerie">
                      <h2>Wix-Galerie</h2>
                      <p>Reihenfolge und Herkunft aus Wix. Keine automatische Freigabe als Notenprobe.</p>
                      <div className="product-image-grid">
                        {assets.data.filter(isWixGalleryAsset).sort((a, b) => a.sort_order - b.sort_order).map((asset) => {
                          const url = asset.source_url || asset.uri;
                          const previewable = /^https:\/\//i.test(url) && asset.health_status !== "stale";
                          return <figure key={asset.id} className="product-image-card">
                            <figcaption>{asset.sort_order + 1}. {galleryLabel(asset)}</figcaption>
                            {previewable && asset.role === "VIDEO" ? (
                              <video controls preload="none" src={url} aria-label="Wix Produktvideo" />
                            ) : previewable && ["COVER", "GALLERY_IMAGE"].includes(asset.role) ? (
                              <img src={url} alt={galleryLabel(asset)} loading="lazy" referrerPolicy="no-referrer" />
                            ) : <div className="gallery-placeholder">Keine aktuelle Vorschau verfügbar</div>}
                            <small>Wix · {asset.health_status === "stale" ? "Nicht mehr in Galerie" : "Quellmedium"}</small>
                          </figure>;
                        })}
                      </div>
                    </section>
                  )}
                  {assets.data.some((asset) => !isWixGalleryAsset(asset)) && <section className="production-assets">
                    <h2>Layout &amp; Dateien</h2>
                    <div className="asset-table-scroll">
                  <table className="data-table">
                  <thead>
                    <tr>
                      <th>Rolle</th>
                      <th>Speicherart</th>
                      <th>Pfad / URI</th>
                      <th>Zustand</th>
                      <th>Zuletzt geprüft</th>
                    </tr>
                  </thead>
                  <tbody>
                    {assets.data.filter((asset) => !isWixGalleryAsset(asset)).map((asset) => (
                      <tr key={asset.id}>
                        <td>{asset.role}</td>
                        <td>{asset.storage_kind}</td>
                        {/* Plain text only, never a link - uri may be a network path or
                            internal storage key, not a public URL. */}
                        <td className="mono-cell">{asset.uri}</td>
                        <td>
                          <StatusBadge label={asset.health_status} tone={healthTone(asset.health_status)} />
                        </td>
                        <td>{formatDate(asset.last_checked_at)}</td>
                      </tr>
                    ))}
                  </tbody>
                  </table>
                    </div>
                  </section>}
                  <MarketingApprovalPanel assets={assets.data} onChange={refresh} onUnauthorized={onUnauthorized}/>

                </>
              )}
            </>
          )}

          {tab === "channels" && (
            <>
              {(wixMapped || channels.data?.some(mapping=>mapping.channel === "sevdesk")) && <ProviderLinksPanel key={`${id}:${refreshKey}`} productId={id} onUnauthorized={onUnauthorized}/>}
              {wixMapped && <section className="content-draft-panel sevdesk-projection" aria-label="sevDesk Variante auswählen">
                <h3>Artikelstammdaten abgleichen</h3>
                <label>Verknüpfte Variante<select value={projectionVariant} onChange={event => setProjectionVariant(event.target.value)}>
                  <option value="">Variante auswählen</option>
                  {(variants.data ?? []).filter(variant => channels.data?.some(mapping => mapping.channel === "sevdesk" && mapping.entity_type === "variant" && mapping.internal_entity_id === variant.id)).map(variant => <option key={variant.id} value={variant.id}>{variant.sku} · {variant.name ?? ""}</option>)}
                </select></label>
                {!projectionVariant && <p>Wähle einen bereits zugeordneten sevDesk-Artikel aus.</p>}
              </section>}
              {wixMapped && projectionVariant && channels.data?.some(mapping => mapping.channel === "sevdesk" && mapping.entity_type === "variant" && mapping.internal_entity_id === projectionVariant) && <SevdeskProjectionPanel key={projectionVariant} variantId={projectionVariant} onUnauthorized={onUnauthorized}/>}
              <form className="tag-add-form" onSubmit={handleSevdeskMapping}>
                <select
                  aria-label="Hub-Variante fuer sevDesk-Part"
                  value={sevdeskVariantId}
                  onChange={(event) => setSevdeskVariantId(event.target.value)}
                  disabled={sevdeskMappingSaving || variants.loading}
                >
                  <option value="">Variante waehlen</option>
                  {(variants.data ?? []).map((variant) => (
                    <option key={variant.id} value={variant.id}>
                      {variant.sku}{variant.name ? ` - ${variant.name}` : ""}
                    </option>
                  ))}
                </select>
                <input
                  aria-label="sevDesk Part-ID"
                  placeholder="sevDesk Part-ID"
                  value={sevdeskPartId}
                  onChange={(event) => setSevdeskPartId(event.target.value)}
                  disabled={sevdeskMappingSaving}
                />
                <button type="submit" disabled={sevdeskMappingSaving || !sevdeskVariantId || !sevdeskPartId.trim()}>
                  {sevdeskMappingSaving ? "Wird gespeichert ..." : "sevDesk-Part zuordnen"}
                </button>
              </form>
              <p className="hint">Aendert keine sevDesk-Daten. Eine alte Produkt-Zuordnung wird nur auf die ausgewaehlte Variante umgehaengt.</p>
              {sevdeskMappingError && <p className="hint hint-error">{sevdeskMappingError}</p>}
              {sevdeskMappingSuccess && <p className="hint hint-success">{sevdeskMappingSuccess}</p>}
              <AsyncState
                loading={channels.loading}
                error={channels.error}
                empty={!channels.loading && !channels.error && (channels.data?.length ?? 0) === 0}
              />
              {channels.data && channels.data.length > 0 && (
                <div className="asset-table-scroll"><table className="data-table">
                  <thead>
                    <tr>
                      <th>Kanal</th>
                      <th>Objekt</th>
                      <th>Externe ID</th>
                      <th>Sync-Status</th>
                      <th>Zuletzt erfolgreich</th>
                      <th>Letzter Fehler</th>
                      <th>Aktion</th>
                    </tr>
                  </thead>
                  <tbody>
                    {channels.data.map((channel) => {
                      const variant = channel.entity_type === "variant"
                        ? variants.data?.find((item) => item.id === channel.internal_entity_id)
                        : undefined;
                      return (
                      <tr key={channel.id}>
                        <td>{channel.channel}</td>
                        <td>{variant ? `Variante ${variant.sku}` : channel.entity_type}</td>
                        <td>{channel.external_id}</td>
                        <td>
                          <StatusBadge label={channel.sync_status === "catalog_missing" ? "Wix-Entfall bestätigt" : channel.sync_status} tone={syncTone(channel.sync_status)} />
                        </td>
                        <td>{formatDate(channel.last_success_at)}</td>
                        <td>{channel.last_error ?? "—"}</td>
                        <td>
                          {channel.channel === "sevdesk" && channel.entity_type === "variant" && (
                            <button
                              type="button"
                              disabled={sevdeskMappingSaving}
                              onClick={() => handleRemoveSevdeskMapping(channel.internal_entity_id)}
                            >
                              Entfernen
                            </button>
                          )}
                        </td>
                      </tr>
                      );
                    })}
                  </tbody>
                </table></div>
              )}
            </>
          )}

          {tab === "improvements" && (
            <>
              <form className="improvement-add-form" onSubmit={handleAddImprovement}>
                <input
                  placeholder="+ Verbesserung hinzufügen"
                  value={newImprovement}
                  onChange={(e) => setNewImprovement(e.target.value)}
                />
                <select
                  value={newSeverity}
                  onChange={(e) => setNewSeverity(e.target.value as (typeof SEVERITIES)[number])}
                >
                  {SEVERITIES.map((severity) => (
                    <option key={severity} value={severity}>
                      {severity}
                    </option>
                  ))}
                </select>
                <button type="submit">Hinzufügen</button>
              </form>
              {improvementError && <p className="hint hint-error">{improvementError}</p>}

              <AsyncState
                loading={improvements.loading}
                error={improvements.error}
                empty={
                  !improvements.loading && !improvements.error && (improvements.data?.length ?? 0) === 0
                }
              />
              {improvements.data && improvements.data.length > 0 && (
                <ul className="improvement-list">
                  {improvements.data.map((item) => (
                    <li key={item.id}>
                      <StatusBadge
                        label={item.severity}
                        tone={item.severity === "critical" || item.severity === "major" ? "bad" : "warn"}
                      />
                      <strong>{item.title ?? item.description}</strong>
                      <span className="hint"> · {item.status} · {item.source}</span>
                      {item.title && <p>{item.description}</p>}
                      {item.status === "open" && (
                        <button
                          type="button"
                          className="link-button"
                          onClick={() => handleResolveImprovement(item.id, item.row_version)}
                        >
                          Als gelöst markieren
                        </button>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </>
          )}

          {tab === "audit" && (
            <>
              <AsyncState
                loading={audit.loading}
                error={audit.error}
                empty={!audit.loading && !audit.error && (audit.data?.length ?? 0) === 0}
              />
              {audit.data && audit.data.length > 0 && (
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Zeitpunkt</th>
                      <th>Aktion</th>
                      <th>Quelle</th>
                      <th>Akteur</th>
                      <th>Geänderte Felder</th>
                    </tr>
                  </thead>
                  <tbody>
                    {audit.data.map((entry) => (
                      <tr key={entry.id}>
                        <td>{formatDate(entry.created_at)}</td>
                        <td>{entry.action}</td>
                        <td>{entry.source}</td>
                        <td>
                          {entry.actor_type}
                          {entry.actor_id ? ` (${entry.actor_id})` : ""}
                        </td>
                        <td>{entry.changed_fields.join(", ") || "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </>
          )}
        </>
      )}
    </section>
  );
}
