import { useEffect, useState } from "react";
import { api, ApiError } from "../api/client";
import type { WixEditOperation, WixMetadataPreview } from "../api/types";
import {
  buildMetadataChanges, freshMetadataDraft, metadataHasChanges, rebaseMetadataDraft, reconcileAuthoredSections,
  restoreMetadataDraft, type MetadataDraft, type MetadataSectionDraft,
} from "../utils/metadataReview";

interface Props {
  productId: string;
  onConfirmed: () => void;
  onUnauthorized: () => void;
  onDirtyChange: (dirty: boolean) => void;
}

const labels: Record<string, string> = {
  queued: "Stammdatenauftrag gespeichert", dispatching: "Wix-Antwort ausstehend",
  confirmed: "Wix bestätigt", conflict: "Wix wurde geändert", needs_review: "Ausgang nicht bestätigt",
};
const pendingStates = ["queued", "dispatching", "needs_review"];

export default function WixMetadataEditor({productId, onConfirmed, onUnauthorized, onDirtyChange}: Props) {
  const [preview, setPreview] = useState<WixMetadataPreview | null>(null);
  const [draft, setDraft] = useState<MetadataDraft | null>(null);
  const [operation, setOperation] = useState<WixEditOperation | null>(null);
  const [sectionConflict, setSectionConflict] = useState(false);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  const [reviewed, setReviewed] = useState(false);
  const [stale, setStale] = useState(false);

  useEffect(() => {
    let active = true;
    api.getWixMetadataPreview(productId).then(source => {
      if (!active) return;
      const restored = restoreMetadataDraft(source);
      setPreview(source); setDraft(restored.draft); setOperation(source.pending); setSectionConflict(restored.sectionConflict);
    }).catch((reason: unknown) => {
      if (!active) return;
      if (reason instanceof ApiError && reason.status === 401) onUnauthorized();
      setError(reason instanceof Error ? reason.message : String(reason));
    }).finally(() => { if (active) setBusy(false); });
    return () => { active = false; };
  }, [productId, onUnauthorized]);

  const pending = !!operation && pendingStates.includes(operation.state);
  const changes = preview && draft ? buildMetadataChanges(draft, preview) : null;
  const disabled = busy || pending || !preview?.can_write;
  const dirty = Boolean(!pending && preview && draft && (sectionConflict || metadataHasChanges(draft, preview)));
  useEffect(() => onDirtyChange(dirty), [dirty, onDirtyChange]);

  function reportError(reason: unknown) {
    if (reason instanceof ApiError && reason.status === 401) onUnauthorized();
    setError(reason instanceof Error ? reason.message : String(reason));
  }

  async function load(keepDraft: boolean) {
    setBusy(true); setError(""); setReviewed(false);
    try {
      const source = await api.getWixMetadataPreview(productId);
      const confirmedOwnOperation = source.pending?.metadata_edit && source.pending.state === "confirmed" &&
        source.pending.event_id === operation?.event_id;
      const restored = keepDraft && preview && draft && !confirmedOwnOperation &&
        !(source.pending?.metadata_edit && pendingStates.includes(source.pending.state))
        ? rebaseMetadataDraft(draft, preview, source, sectionConflict) : restoreMetadataDraft(source);
      if (keepDraft && confirmedOwnOperation) onConfirmed();
      setPreview(source); setDraft(restored.draft); setSectionConflict(restored.sectionConflict); setOperation(source.pending);
      setStale(false);
    } catch (reason) { reportError(reason); setStale(true); }
    finally { setBusy(false); }
  }

  function change(next: MetadataDraft) {
    setDraft(next); setReviewed(false);
  }

  function editSection(key: string, patch: Partial<MetadataSectionDraft>) {
    if (!draft) return;
    change({...draft, sections: draft.sections.map(row => row.key === key ? {...row, ...patch} : row)});
  }
  function move(key: string, direction: -1 | 1) {
    if (!draft) return;
    const sections = [...draft.sections];
    const index = sections.findIndex(row => row.key === key);
    let target = index + direction;
    while (target >= 0 && target < sections.length && sections[target].removed) target += direction;
    if (index < 0 || target < 0 || target >= sections.length) return;
    [sections[index], sections[target]] = [sections[target], sections[index]];
    change({...draft, sections});
  }
  function addSection() {
    if (!draft) return;
    change({...draft, sections: [...draft.sections, {key: crypto.randomUUID(), retained: false, title: "", text: ""}]});
  }
  function removeSection(row: MetadataSectionDraft) {
    if (!draft) return;
    if (row.source || row.retained) editSection(row.key, {removed: true});
    else change({...draft, sections: draft.sections.filter(item => item.key !== row.key)});
  }
  function reconcile(keepAuthored: boolean) {
    if (!preview || !draft) return;
    change(keepAuthored ? reconcileAuthoredSections(draft, preview) : {...draft, sections: freshMetadataDraft(preview).sections});
    setSectionConflict(false);
  }

  async function submit() {
    if (!preview || !draft || !changes || !reviewed || disabled || stale || sectionConflict || !Object.keys(changes).length) return;
    setBusy(true); setError(""); setReviewed(false);
    try {
      const result = await api.submitWixMetadata(productId, {
        expected_row_version: preview.row_version, base_token: preview.base_token, changes,
      });
      setOperation(result); setStale(true);
      if (result.state === "confirmed") { onConfirmed(); await load(false); }
    } catch (reason) { reportError(reason); setStale(true); }
    finally { setBusy(false); }
  }

  async function recheck() {
    setBusy(true); setError(""); setReviewed(false);
    try {
      const result = await api.recheckWixEdit(productId);
      setOperation(result);
      if (result?.state === "confirmed") { onConfirmed(); await load(!result.metadata_edit); }
      else if (result?.state === "conflict") { await load(true); }
    } catch (reason) { reportError(reason); }
    finally { setBusy(false); }
  }

  const activeSections = draft?.sections.filter(row => !row.removed) ?? [];
  const hasSectionIssue = sectionConflict || preview?.values.info_sections === null;
  const sectionDisabled = disabled || hasSectionIssue;

  return <section className="wix-metadata-editor" aria-label="Wix Stammdatenbearbeitung">
    <p className="wix-variant-eyebrow">WIX · STAMMDATEN</p>
    <h2>Marke, Kategorie &amp; Infos</h2>
    <p>Aktuelle Wix-Daten prüfen. Nur gewählte Änderungen werden als Auftrag gespeichert.</p>
    {error && <p role="alert" className="hint-error">{error}</p>}
    {operation && <div className={`wix-operation wix-operation-${operation.state}`} role="status">
      <strong>{operation.metadata_edit ? labels[operation.state] : "Anderer Wix-Auftrag · " + labels[operation.state]}</strong>
      <p>{operation.state === "confirmed" ? "Lokale Lesekopie aktualisiert." :
        operation.state === "conflict" ? "Wix-Stand prüfen und erneut freigeben." :
        operation.state === "needs_review" ? "Kein automatischer neuer Schreibversuch. Rückbestätigung prüfen." :
        "Erfolg erst nach vollständiger Wix-Rückbestätigung."}</p>
      {operation.state !== "confirmed" && <button type="button" className="wix-refresh-button" disabled={busy} onClick={recheck}>Status prüfen</button>}
    </div>}
    {preview && draft ? <form className="wix-variant-review-form" onSubmit={event => {event.preventDefault(); void submit();}}>
      <p className="wix-variant-source">Wix {preview.catalog_version.toUpperCase()} · {preview.revision ? `Revision ${preview.revision}` : "ohne Revisionssperre"}</p>
      {!preview.can_write && <p>Wix-Schreibzugriff ist deaktiviert.</p>}
      <label className="wix-variant-field">
        <strong>Marke</strong><small>Wix aktuell: {preview.values.brand?.name ?? "Keine Marke"}</small>
        {preview.catalog_version === "v3" ?
          <select aria-label="Marke" value={draft.brand} disabled={disabled || preview.brands === null}
            onChange={event => change({...draft, brand: event.target.value})}>
            <option value="" disabled={Boolean(preview.values.brand)}>Keine Marke / auswählen</option>
            {draft.brand && !preview.brands?.some(row => row.id === draft.brand) && <option value={draft.brand}>Aktuelle oder nicht verfügbare Marke</option>}
            {(preview.brands ?? []).map(row => <option key={row.id} value={row.id}>{row.name}</option>)}
          </select> :
          <input aria-label="Marke" maxLength={50} value={draft.brand} disabled={disabled} onChange={event => change({...draft, brand: event.target.value})}/>}
        {preview.catalog_version === "v3" && preview.brands === null && <small>Markenauswahl nicht verfügbar; Wix-Berechtigung prüfen.</small>}
      </label>
      {preview.catalog_version === "v3" && <>
        <label className="wix-variant-field">
          <strong>Hauptkategorie</strong>
          <small>Wix aktuell: {preview.categories?.find(row => row.id === preview.values.main_category_id)?.name ?? (preview.values.main_category_id || "Keine Hauptkategorie")}</small>
          <select aria-label="Hauptkategorie" value={draft.category} disabled={disabled || !preview.categories?.length}
            onChange={event => change({...draft, category: event.target.value})}>
            <option value="" disabled={Boolean(preview.values.main_category_id)}>Keine Hauptkategorie / auswählen</option>
            {draft.category && !preview.categories?.some(row => row.id === draft.category) && <option value={draft.category}>Aktuelle oder nicht verfügbare Kategorie</option>}
            {(preview.categories ?? []).map(row => <option key={row.id} value={row.id}>{row.path?.join(" / ") ?? row.name}{!row.visible ? " (verborgen)" : ""}</option>)}
          </select>
          {preview.categories === null && <small>Kategorieauswahl nicht verfügbar; Wix-Berechtigung oder Zuordnung prüfen.</small>}
        </label>
        <p>Nur bereits zugeordnete Kategorien; Mitgliedschaften bleiben unverändert.</p>
      </>}
      <h3>Infoabschnitte</h3>
      <p>{preview.catalog_version === "v3" ? "Verknüpfte Abschnitte bleiben erhalten. Bearbeiten erstellt eine Kopie nur für dieses Produkt." :
        "Zusätzliche Infoabschnitte dieses Produkts. Änderungen werden vor und nach dem Senden geprüft."}</p>
      {preview.values.info_sections === null && <p role="alert">Wix hat die Infoabschnitte nicht vollständig geliefert. Bearbeitung ist gesperrt.</p>}
      {sectionConflict && <div className="wix-operation" role="alert">
        <strong>Wix-Infoabschnitte wurden seit dem Entwurf geändert.</strong>
        <p>Aktuelle Liste: {(preview.values.info_sections ?? []).map(row => row.title).join(" · ") || "Keine Abschnitte"}</p>
        <p>Der Entwurf bleibt unten erhalten. Beim Abgleich bleiben alle aktuellen Wix-Verknüpfungen bestehen; nur neue Textentwürfe werden angehängt. Reihenfolge und Ablösungen erneut prüfen.</p>
        <div className="wix-metadata-actions">
          <button type="button" disabled={disabled || preview.values.info_sections === null} onClick={() => reconcile(true)}>Textentwürfe abgleichen</button>
          <button type="button" disabled={disabled || preview.values.info_sections === null} onClick={() => reconcile(false)}>Wix-Liste übernehmen</button>
        </div>
      </div>}
      {draft.sections.map((row) => {
        const index = activeSections.findIndex(item => item.key === row.key);
        return <article key={row.key} className="wix-variant-field wix-info-section" aria-label={row.title || "Neuer Infoabschnitt"}>
          <p className="wix-variant-eyebrow">{row.removed ? "WIRD GELÖST" : `${String(index + 1).padStart(2, "0")} · ${row.retained ? "VERKNÜPFT" : row.source ? "NEUE KOPIE" : "NEUER ENTWURF"}`}</p>
          {row.removed ? <><strong>{row.title}</strong><p>Wird nur vom Produkt gelöst; keine globale Löschung.</p>
            <button type="button" disabled={sectionDisabled} onClick={() => editSection(row.key, {removed: false})}>Wiederherstellen</button></> : <>
            {row.retained ? <><strong className="wix-info-title">{row.title}</strong><p className="wix-info-text">{row.text}</p></> :
              <><label>Titel<input aria-label="Infoabschnitt Titel" maxLength={50} value={row.title} disabled={sectionDisabled}
                onChange={event => editSection(row.key, {title: event.target.value})}/></label>
              <label>Text<textarea aria-label="Infoabschnitt Text" rows={3} maxLength={12000} value={row.text} disabled={sectionDisabled}
                onChange={event => editSection(row.key, {text: event.target.value})}/></label>
              {row.source && <small>Die Kopie ersetzt die Formatierung nur in diesem Produkt.</small>}</>}
            <div className="wix-metadata-actions">
              {index > 0 && <button type="button" disabled={sectionDisabled} onClick={() => move(row.key, -1)}>Nach oben</button>}
              {index < activeSections.length - 1 && <button type="button" disabled={sectionDisabled} onClick={() => move(row.key, 1)}>Nach unten</button>}
              {row.retained ? <button type="button" disabled={sectionDisabled || !row.source} onClick={() => editSection(row.key, {retained: false})}>
                {preview.catalog_version === "v3" ? "Als Kopie bearbeiten" : "Bearbeiten"}</button> :
                row.source && <button type="button" disabled={sectionDisabled} onClick={() => editSection(row.key, {
                  retained: true, title: row.source?.title, text: row.source?.text,
                })}>Zurücksetzen</button>}
              <button type="button" disabled={sectionDisabled} onClick={() => removeSection(row)}>
                {row.source || row.retained ? "Verknüpfung lösen" : "Entwurf entfernen"}</button>
            </div>
          </>}
        </article>;
      })}
      {!draft.sections.length && preview.values.info_sections !== null && <p>Noch keine Infoabschnitte.</p>}
      <button type="button" className="wix-metadata-secondary" disabled={sectionDisabled || activeSections.length >= 20} onClick={addSection}>+ Infoabschnitt hinzufügen</button>
      {!changes && !sectionConflict && <p className="hint-error" role="alert">Bitte gültige Auswahl, Titel und Texte prüfen (max. 20 Abschnitte, Titel 50 Zeichen).</p>}
      <div className="wix-variant-field">
        <label className="wix-variant-confirm"><input type="checkbox" checked={reviewed}
          disabled={disabled || stale || sectionConflict || !changes || !Object.keys(changes).length}
          onChange={event => setReviewed(event.target.checked)}/> Änderungen geprüft</label>
        <small>Erst die vollständige Rückbestätigung aktualisiert den Hub.</small>
      </div>
      <button type="submit" className="primary-button wix-variant-submit" disabled={disabled || stale || sectionConflict || !reviewed || !changes || !Object.keys(changes).length}>
        Geprüften Stammdatenauftrag speichern
      </button>
    </form> : busy && <p role="status">Lade Wix-Stand …</p>}
    <button type="button" className="link-button wix-variant-reload" disabled={busy} onClick={() => load(true)}>Wix-Stand neu laden</button>
  </section>;
}
