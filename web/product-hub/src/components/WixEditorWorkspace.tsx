import { useEffect, useRef, useState } from "react";
import WixShopEditor from "./WixShopEditor";
import WixMetadataEditor from "./WixMetadataEditor";

import WixCategoryEditor from "./WixCategoryEditor";
import WixGalleryEditor from "./WixGalleryEditor";

type Mode = "text" | "metadata" | "categories" | "gallery";
interface Props {
  productId: string;
  proposal: {description: string; bulletPoints: string[]} | null;
  onTextConfirmed: () => void;
  onMetadataConfirmed: () => void;
  onUnauthorized: () => void;
}

export default function WixEditorWorkspace({productId, proposal, onTextConfirmed, onMetadataConfirmed, onUnauthorized}: Props) {
  const [mode, setMode] = useState<Mode>("text");
  const [dirty, setDirty] = useState(false);
  const [target, setTarget] = useState<Mode | null>(null);
  const lastProposal = useRef(proposal);
  // A newly applied AI proposal opens text without silently discarding metadata.
  useEffect(() => {
    if (lastProposal.current === proposal) return;
    lastProposal.current = proposal;
    if (proposal && mode !== "text") {
      if (dirty) setTarget("text");
      else setMode("text");
    }
  }, [proposal, mode, dirty]);

  function choose(next: Mode) {
    if (next === mode) {setTarget(null); return;}
    if (dirty) setTarget(next);
    else {setMode(next); setTarget(null);}
  }
  return <div className="wix-editor-workspace">
    <nav className="wix-editor-tabs" aria-label="Wix Bearbeitungsbereich">
      <button type="button" aria-pressed={mode === "text"} onClick={() => choose("text")}>Shoptext &amp; Sichtbarkeit</button>
      <button type="button" aria-pressed={mode === "metadata"} onClick={() => choose("metadata")}>Marke, Kategorie &amp; Infos</button>
      <button type="button" aria-pressed={mode === "categories"} onClick={() => choose("categories")}>Kategorien</button>
      <button type="button" aria-pressed={mode === "gallery"} onClick={() => choose("gallery")}>Medien</button>
    </nav>
    {target && <div className="wix-operation" role="alert">
      <strong>Nicht gespeicherte Änderungen verwerfen?</strong>
      <p>Speichere den geprüften Auftrag vor dem Wechsel, wenn du den Entwurf behalten möchtest.</p>
      <div className="wix-metadata-actions">
        <button type="button" onClick={() => setTarget(null)}>Im Editor bleiben</button>
        <button type="button" onClick={() => {setMode(target); setDirty(false); setTarget(null);}}>Wechseln und Entwurf verwerfen</button>
      </div>
    </div>}
    {mode === "text" ? <WixShopEditor productId={productId} proposal={proposal} onConfirmed={onTextConfirmed}
      onUnauthorized={onUnauthorized} onDirtyChange={setDirty}/> :
      mode === "metadata" ? <WixMetadataEditor productId={productId} onConfirmed={onMetadataConfirmed} onUnauthorized={onUnauthorized} onDirtyChange={setDirty}/> : mode === "categories" ? <WixCategoryEditor productId={productId} onConfirmed={onMetadataConfirmed} onUnauthorized={onUnauthorized} onDirtyChange={setDirty}/> : <WixGalleryEditor productId={productId} onConfirmed={onMetadataConfirmed} onUnauthorized={onUnauthorized} onDirtyChange={setDirty}/>}
  </div>;
}
