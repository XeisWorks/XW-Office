import { useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import DraftSalesPanel from "../components/DraftSalesPanel";
import { api, ApiError, ConflictApiError } from "../api/client";
import type { CoverConfiguration, CoverFontReadiness, CoverTemplate, OneDriveBrowseItem, ProductDraft, ProductDraftTemplate } from "../api/types";

function suggestedEditionFromSelectedVariant(draft: ProductDraft): string {
  const variant = draft.variants.find((item) => item.selected);
  const ensemble = draft.options.find((option) => option.name.toLocaleLowerCase("de-AT").includes("besetzung"));
  if (!variant || !ensemble) return "";
  const value = variant.option_values[ensemble.id] ?? variant.option_values[ensemble.name];
  return typeof value === "string" ? value : "";
}

export default function ProductDraftWizardPage({ onUnauthorized }: { onUnauthorized: () => void }) {
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const draftId = params.get("draft");
  const [recent, setRecent] = useState<ProductDraft[]>([]);
  const [draftLoading, setDraftLoading] = useState(false);
  const [templates, setTemplates] = useState<ProductDraftTemplate[]>([]);
  const [draft, setDraft] = useState<ProductDraft | null>(null);
  const [title, setTitle] = useState("");
  const [message, setMessage] = useState("");
  const [oneDriveItems, setOneDriveItems] = useState<OneDriveBrowseItem[]>([]);
  const [oneDriveTrail, setOneDriveTrail] = useState<OneDriveBrowseItem[]>([]);
  const [oneDriveLoading, setOneDriveLoading] = useState(false);
  const [coverTemplates, setCoverTemplates] = useState<CoverTemplate[]>([]);
  const [coverConfig, setCoverConfig] = useState<CoverConfiguration | null>(null);
  const [coverFontReadiness, setCoverFontReadiness] = useState<CoverFontReadiness | null>(null);
  const [coverThumbnailUrls, setCoverThumbnailUrls] = useState<Record<string, string>>({});
  const [coverLoading, setCoverLoading] = useState(false);
  const [coverError, setCoverError] = useState("");
  const [coverComposer, setCoverComposer] = useState("");
  const [coverArranger, setCoverArranger] = useState("");
  const [coverEdition, setCoverEdition] = useState("");
  const [coverPreviewUrl, setCoverPreviewUrl] = useState("");
  const [coverPreviewing, setCoverPreviewing] = useState(false);

  useEffect(() => { api.listDraftTemplates().then(setTemplates).catch((e: unknown) => {
    if (e instanceof ApiError && e.status === 401) onUnauthorized(); else setMessage("Vorlagen konnten nicht geladen werden.");
  }); }, [onUnauthorized]);

  useEffect(() => {
    let cancelled = false;
    if (draftId) {
      setDraftLoading(true);
      api.getDraft(draftId).then(next => {
        if (!cancelled) { setDraft(next); setTitle(String(next.data.title_full ?? "")); }
      }).catch(e => { if (!cancelled) setMessage(e instanceof Error ? e.message : "Entwurf nicht gefunden."); })
        .finally(() => { if (!cancelled) setDraftLoading(false); });
    } else {
      setDraft(null); setTitle(""); setDraftLoading(false);
      api.listDrafts().then(next => { if (!cancelled) setRecent(next); }).catch(e => {
        if (!cancelled && e instanceof ApiError && e.status === 401) onUnauthorized();
      });
    }
    return () => { cancelled = true; };
  }, [draftId, onUnauthorized]);

  async function loadOneDriveFolder(itemId?: string, trail: OneDriveBrowseItem[] = []) {
    setOneDriveLoading(true);
    try {
      setOneDriveItems(await api.listOneDriveChildren(itemId));
      setOneDriveTrail(trail);
      setMessage("");
    } catch (e) {
      setMessage(e instanceof Error ? `OneDrive konnte nicht geladen werden: ${e.message}` : "OneDrive konnte nicht geladen werden.");
    } finally { setOneDriveLoading(false); }
  }

  useEffect(() => {
    if (draft && !draft.submission?.product_id) void loadOneDriveFolder();
    // A new draft begins at the configured server root. Folder navigation calls
    // loadOneDriveFolder explicitly and does not get reset by autosave.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [draft?.id]);

  useEffect(() => {
    if (!draft?.id || draft.submission?.product_id) return;
    let cancelled = false;
    const generatedUrls: string[] = [];
    async function loadCoverSetup() {
      setCoverLoading(true);
      try {
        const [configuration, templates, fontReadiness] = await Promise.all([
          api.getCoverConfiguration(), api.listCoverTemplates(), api.getCoverFontReadiness(),
        ]);
        const entries = await Promise.all(templates.map(async (template) => {
          const url = URL.createObjectURL(await api.getCoverTemplateThumbnail(template.item_id));
          generatedUrls.push(url);
          return [template.item_id, url] as const;
        }));
        if (cancelled) return;
        setCoverConfig(configuration);
        setCoverTemplates(templates);
        setCoverFontReadiness(fontReadiness);
        setCoverThumbnailUrls(Object.fromEntries(entries));
        setCoverError("");
      } catch (e) {
        if (e instanceof ApiError && e.status === 401) onUnauthorized();
        else setCoverError(e instanceof Error ? e.message : "Cover-Vorlagen konnten nicht geladen werden.");
      } finally {
        if (!cancelled) setCoverLoading(false);
      }
    }
    void loadCoverSetup();
    return () => { cancelled = true; generatedUrls.forEach((url) => URL.revokeObjectURL(url)); };
  }, [draft?.id, draft?.submission?.product_id, onUnauthorized]);

  useEffect(() => {
    if (!draft) return;
    setCoverComposer(String(draft.data.cover_composer ?? ""));
    setCoverArranger(String(draft.data.cover_arranger ?? ""));
    setCoverEdition(String(draft.data.cover_edition ?? "") || suggestedEditionFromSelectedVariant(draft));
    // Draft changes from a save must not discard text currently being edited.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [draft?.id]);

  useEffect(() => () => { if (coverPreviewUrl) URL.revokeObjectURL(coverPreviewUrl); }, [coverPreviewUrl]);

  async function start(templateCode = "") {
    try {
      const next = await api.createDraft({ template_code: templateCode, data: title ? { title_full: title } : {} });
      setDraft(next); setTitle(String(next.data.title_full ?? "")); setParams({draft:next.id}); setMessage("Entwurf gespeichert. Du kannst ihn später auf jedem Gerät fortsetzen.");
    } catch (e) { setMessage(e instanceof Error ? e.message : "Entwurf konnte nicht angelegt werden."); }
  }
  async function save(step: number, additions: Record<string, unknown> = {}) {
    if (!draft) return;
    try {
      setDraft(await api.saveDraft(draft.id, {
        expected_row_version: draft.row_version,
        current_step: step,
        completed_steps: [...new Set([...draft.completed_steps, step])],
        data: { ...draft.data, ...additions, title_full: title },
      }));
      setMessage("Gespeichert.");
    } catch (e) {
      if (e instanceof ConflictApiError) {
        const current = e.current as ProductDraft;
        setDraft(current); setTitle(String(current.data.title_full ?? ""));
        setMessage("Der Entwurf wurde anderswo geändert; der aktuelle Stand wurde geladen.");
      } else setMessage(e instanceof Error ? e.message : "Speichern fehlgeschlagen.");
    }
  }
  async function selectOneDriveFile(item: OneDriveBrowseItem) {
    await save(2, { source_asset: {
      provider: "onedrive", drive_id: item.drive_id, item_id: item.item_id,
      etag: item.etag, original_filename: item.name, size_bytes: item.size,
    } });
  }
  async function selectCoverTemplate(template: CoverTemplate) {
    await save(3, { cover_background: {
      provider: "onedrive", item_id: template.item_id, etag: template.etag,
      original_filename: template.name, size_bytes: template.size,
    } });
  }
  async function saveCoverText() {
    await save(3, {
      cover_composer: coverComposer,
      cover_arranger: coverArranger,
      cover_edition: coverEdition,
    });
  }
  async function previewCover() {
    if (!selectedCoverId) return;
    setCoverPreviewing(true);
    try {
      const nextUrl = URL.createObjectURL(await api.previewCover({
        template_id: selectedCoverId, composer: coverComposer, title, arranger: coverArranger, edition: coverEdition,
      }));
      setCoverPreviewUrl((current) => { if (current) URL.revokeObjectURL(current); return nextUrl; });
      setCoverError("");
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) onUnauthorized();
      else setCoverError(e instanceof Error ? e.message : "Cover-Vorschau konnte nicht erstellt werden.");
    } finally { setCoverPreviewing(false); }
  }

  const selectedSource = draft?.data.source_asset;
  const selectedName = typeof selectedSource === "object" && selectedSource !== null
    ? String((selectedSource as Record<string, unknown>).original_filename ?? "") : "";
  const parentTrail = oneDriveTrail.slice(0, -1);
  const parentId = parentTrail.length ? parentTrail[parentTrail.length - 1].item_id : undefined;
  const selectedCover = draft?.data.cover_background;
  const selectedCoverId = typeof selectedCover === "object" && selectedCover !== null
    ? String((selectedCover as Record<string, unknown>).item_id ?? "") : "";
  const suggestedEdition = draft ? suggestedEditionFromSelectedVariant(draft) : "";

  if (draftLoading) return <p role="status">Entwurf wird geladen …</p>;
  if (draft?.submission?.product_id) return <section className="onboarding-page onboarding-jobs">
    <p className="eyebrow">PRODUCT HUB · PRODUKTENTWURF</p><h1>{String(draft.data.title_full ?? "Produktentwurf")}</h1>
    <article className="job-card"><h2 className="job-state">Entwurf übergeben</h2><p>Die geprüfte Version wurde unveränderlich in Anlageaufträge überführt.</p>
      {(draft.submission.event_ids ?? []).map((eventId, i) => <Link key={eventId} className="primary-button job-action" to={`/onboarding-jobs/${eventId}`}>Auftrag {i + 1} öffnen</Link>)}
      <Link className="job-action job-secondary" to={`/products/${draft.submission.product_id}`}>Produkt im Hub öffnen</Link>
      <Link className="job-action job-secondary" to="/products/wizard">Alle Entwürfe</Link></article></section>;
  return <section className="onboarding-page wix-onboarding draft-wizard"><div className="onboarding-heading"><div><p className="eyebrow">Gemeinsamer Wizard</p><h1>{draft && title ? title : "Produktentwurf"}</h1><p className="hint">Unvollständige Angaben werden sicher gespeichert. Die Anlage erfolgt erst nach Prüfung und bleibt im Shop verborgen.</p></div><div className="wizard-actions"><button className="link-button" onClick={() => navigate("/onboarding-jobs")}>Anlageaufträge</button><button className="link-button" onClick={() => navigate("/products/new")}>Schnellanlage</button><button className="link-button" onClick={() => navigate("/products")}>Zurück</button></div></div>
    {!draft ? <><div className="wizard-card"><label>Arbeitstitel <input value={title} onChange={(e) => setTitle(e.target.value)} /></label><div className="wizard-actions"><button className="primary-button" onClick={() => start()}>Leer beginnen</button>{templates.map((item) => <button key={item.code} onClick={() => start(item.code)}>{item.name}</button>)}</div></div>{recent.length>0 && <div className="wizard-card"><h2>Gespeicherte Entwürfe</h2><ul className="wizard-list">{recent.map(item => <li key={item.id}><button type="button" onClick={() => setParams({draft:item.id})}>{String(item.data.title_full || "Unbenannter Entwurf")} · {item.submission?.product_id ? "übergeben" : `Version ${item.row_version}`}</button></li>)}</ul></div>}</> : <><div className="wizard-card"><p>Gespeicherter Entwurf · Version {draft.row_version}</p><label>Vollständiger Titel <input value={title} onChange={(e) => setTitle(e.target.value)} /></label><div className="wizard-actions"><button type="button" onClick={() => document.getElementById("draft-sales")?.scrollIntoView({block:"start"})}>Zu Verkauf und Freigabe</button><button className="primary-button" onClick={() => save(draft.current_step)}>Jetzt speichern</button></div></div><details className="wizard-card draft-optional"><summary>Noten-PDF aus OneDrive {selectedName && <span> · {selectedName}</span>}</summary><p className="hint">Es werden nur Metadaten aus dem freigegebenen Produkt-Ordner angezeigt. Es gibt keinen öffentlichen PDF-Link.</p>{oneDriveTrail.length > 0 && <button onClick={() => { void loadOneDriveFolder(parentId, parentTrail); }}>Ordner zurück</button>}<p className="hint">{oneDriveTrail.map((item) => item.name).join(" / ") || "Stammordner"}</p>{oneDriveLoading ? <p>Lade OneDrive…</p> : <ul className="wizard-list">{oneDriveItems.map((item) => <li key={item.item_id}><button onClick={() => item.is_folder ? void loadOneDriveFolder(item.item_id, [...oneDriveTrail, item]) : void selectOneDriveFile(item)}>{item.is_folder ? "Ordner: " : "PDF: "}{item.name}</button>{!item.is_folder && <span className="hint"> ({Math.ceil(item.size / 1024)} KB)</span>}</li>)}</ul>}{selectedName && <p className="hint">Ausgewählt: {selectedName}. Die stabile OneDrive-Referenz wird beim Produktabschluss übernommen.</p>}</details></>}
    {draft && <details className="wizard-card draft-optional"><summary>Coverhintergrund {selectedCoverId && <span> · ausgewählt</span>}</summary><p className="hint">Vorlagen und Miniaturen bleiben im angemeldeten Wizard privat. Schild, Schatten und Balken werden nicht neu gezeichnet.</p>{coverLoading ? <p>Lade Cover-Vorlagen…</p> : <div className="wizard-actions">{coverTemplates.map((item) => <button key={item.item_id} onClick={() => void selectCoverTemplate(item)} className={selectedCoverId === item.item_id ? "primary-button" : ""}>{coverThumbnailUrls[item.item_id] && <img src={coverThumbnailUrls[item.item_id]} alt="" width={72} height={96} style={{ objectFit: "contain", verticalAlign: "middle", marginRight: 8 }} />}{item.name}</button>)}</div>}{coverConfig && <p className="hint">Ausgabe: {coverConfig.output_width_px} × {coverConfig.output_height_px} px, proportional skaliert.</p>}{coverFontReadiness && !coverFontReadiness.export_ready && <p className="error-message">Coverexport blockiert: Schrift fehlt ({coverFontReadiness.missing_families.join(", ")}). Der Entwurf bleibt speicherbar.</p>}{selectedCoverId && <><div className="wizard-actions"><label>Komponist:in <input value={coverComposer} onChange={(e) => setCoverComposer(e.target.value)} /></label><label>Arrangeur:in <input value={coverArranger} onChange={(e) => setCoverArranger(e.target.value)} /></label><label>Edition <input value={coverEdition} onChange={(e) => setCoverEdition(e.target.value)} /></label></div>{suggestedEdition && <p className="hint">Vorschlag aus ausgewählter Besetzung: {suggestedEdition} <button onClick={() => setCoverEdition(suggestedEdition)}>als Edition übernehmen</button></p>}<div className="wizard-actions"><button onClick={() => void saveCoverText()}>Covertext speichern</button><button className="primary-button" disabled={!coverFontReadiness?.export_ready || coverPreviewing} onClick={() => void previewCover()}>{coverPreviewing ? "Erstelle Vorschau…" : "Private Vorschau erstellen"}</button></div>{coverPreviewUrl && <img src={coverPreviewUrl} alt="Private Covervorschau" style={{ display: "block", maxWidth: 300, width: "100%", height: "auto" }} />}</>}{coverError && <p className="error-message">{coverError}</p>}</details>}
    {draft && <DraftSalesPanel key={draft.id} draft={draft} titleSaved={title.trim()===String(draft.data.title_full??"").trim()} onChange={setDraft} onUnauthorized={onUnauthorized} />}
    {draft && <button type="button" className="link-button" onClick={() => setParams({})}>Alle Entwürfe</button>}
    {message && <p className="hint">{message}</p>}</section>;
}
