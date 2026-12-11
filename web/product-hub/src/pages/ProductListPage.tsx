import { Fragment, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api/client";
import AsyncState from "../components/AsyncState";
import StatusBadge from "../components/StatusBadge";
import { channelStateSymbol, channelStateTone } from "../components/tone";
import { useApi } from "../hooks/useApi";
import { compareNatural } from "../utils/naturalSort";
import type { CatalogScope, ChannelState, ParentProductListItem, ProductListFilters, ProductVariantSummary } from "../api/types";

interface ProductListPageProps {
  onUnauthorized: () => void;
}

// Backend caps at 2000 (see products.py) — comfortably above this catalog's size, so
// every product fits on one page/one request; no offset-based pagination needed.
const FETCH_LIMIT = 2000;
const STATUS_OPTIONS: Record<string,string> = {live:"Live", review:"Zur Prüfung", draft:"Entwurf", active:"Aktiv", discontinued:"Eingestellt", archived:"Archiviert"};
const SCOPES: Record<CatalogScope,string> = {wix_linked:"Wix-verknüpfter Katalog", historical:"Historisch · in Wix nicht mehr vorhanden", unlinked:"Ohne Wix-Zuordnung", internal_audit:"Interne Datenprüfung · alle Produkte"};

type ColumnKey =
  | "name"
  | "title_short"
  | "category"
  | "brand_name"
  | "product_type"
  | "variant_count"
  | "formats"
  | "ensembles"
  | "scorings"
  | "instruments"
  | "isbns"
  | "asins"
  | "price_gross"
  | "price_net"
  | "stock_total"
  | "tags"
  | "wix_state"
  | "sevdesk_state"
  | "amazon_state"
  | "content_status"
  | "review_required"
  | "status"
  | "active"
  | "updated_at";

type SortKey = "sku" | ColumnKey;
type SortDirection = "asc" | "desc";

function formatPriceRange(min: string | null, max: string | null): string {
  const minNum = min !== null ? Number(min) : null;
  const maxNum = max !== null ? Number(max) : null;
  const fmt = (n: number) => n.toLocaleString("de-DE", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  if (minNum !== null && maxNum !== null) {
    return minNum === maxNum ? `${fmt(minNum)} €` : `${fmt(minNum)}–${fmt(maxNum)} €`;
  }
  if (minNum !== null) return `${fmt(minNum)} €`;
  if (maxNum !== null) return `${fmt(maxNum)} €`;
  return "—";
}

function formatSinglePrice(value: string | null): string {
  if (value === null) return "—";
  return `${Number(value).toLocaleString("de-DE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} €`;
}

function ChannelBadge({ state, label }: { state: ChannelState; label: string }) {
  return (
    <StatusBadge label={`${label} ${channelStateSymbol(state)}`} tone={channelStateTone(state)} />
  );
}

const COLUMNS: { key: ColumnKey; label: string; defaultVisible: boolean }[] = [
  { key: "name", label: "Name", defaultVisible: true },
  { key: "title_short", label: "Kurzname", defaultVisible: false },
  { key: "category", label: "Kategorie", defaultVisible: true },
  { key: "brand_name", label: "Marke", defaultVisible: true },
  { key: "product_type", label: "Typ", defaultVisible: false },
  { key: "variant_count", label: "Varianten", defaultVisible: true },
  { key: "formats", label: "Formate", defaultVisible: false },
  { key: "ensembles", label: "Besetzung", defaultVisible: false },
  { key: "scorings", label: "Scoring", defaultVisible: false },
  { key: "instruments", label: "Instrument", defaultVisible: false },
  { key: "isbns", label: "ISBN", defaultVisible: false },
  { key: "asins", label: "ASIN", defaultVisible: false },
  { key: "price_gross", label: "Preis brutto", defaultVisible: true },
  { key: "price_net", label: "Preis netto", defaultVisible: false },
  { key: "stock_total", label: "Bestand", defaultVisible: false },
  { key: "tags", label: "Tags", defaultVisible: false },
  { key: "wix_state", label: "Wix", defaultVisible: false },
  { key: "sevdesk_state", label: "sevdesk", defaultVisible: false },
  { key: "amazon_state", label: "Amazon", defaultVisible: false },
  { key: "content_status", label: "Content-Status", defaultVisible: false },
  { key: "review_required", label: "Review", defaultVisible: false },
  { key: "status", label: "Hub-Status", defaultVisible: true },
  { key: "active", label: "Hub aktiv", defaultVisible: true },
  { key: "updated_at", label: "Geändert am", defaultVisible: false },
];

const ALL_COLUMN_KEYS = COLUMNS.map((column) => column.key);
const DEFAULT_VISIBLE_COLUMNS = COLUMNS.filter((c) => c.defaultVisible).map((c) => c.key);
const VISIBLE_COLUMNS_STORAGE_KEY = "xw_product_hub_visible_columns_v2";

const CELL_RENDERERS: Record<ColumnKey, (item: ParentProductListItem) => ReactNode> = {
  name: (item) => item.name,
  title_short: (item) => item.title_short ?? "—",
  category: (item) => item.category ?? "—",
  brand_name: (item) => item.brand_name ?? "—",
  product_type: (item) => item.product_type,
  variant_count: (item) => item.variant_count,
  formats: (item) => (item.formats.length > 0 ? item.formats.join(", ") : "—"),
  ensembles: (item) => (item.ensembles.length > 0 ? item.ensembles.join(", ") : "—"),
  scorings: (item) => (item.scorings.length > 0 ? item.scorings.join(", ") : "—"),
  instruments: (item) => (item.instruments.length > 0 ? item.instruments.join(", ") : "—"),
  isbns: (item) => (item.isbns.length > 0 ? item.isbns.join(", ") : "—"),
  asins: (item) => (item.asins.length > 0 ? item.asins.join(", ") : "—"),
  price_gross: (item) => formatPriceRange(item.price_gross_min, item.price_gross_max),
  price_net: (item) => formatPriceRange(item.price_net_min, item.price_net_max),
  stock_total: (item) => (item.stock_total !== null ? item.stock_total : "—"),
  tags: (item) => (item.tags.length > 0 ? item.tags.join(", ") : "—"),
  wix_state: (item) => <ChannelBadge state={item.wix_state} label="Wix" />,
  sevdesk_state: (item) => <ChannelBadge state={item.sevdesk_state} label="sevdesk" />,
  amazon_state: (item) => <ChannelBadge state={item.amazon_state} label="Amazon" />,
  content_status: (item) => item.content_status ?? "—",
  review_required: (item) =>
    item.review_required ? <StatusBadge label="Review" tone="warn" /> : "—",
  status: (item) => item.status,
  active: (item) => (
    <StatusBadge label={item.catalog_membership === "historical" ? (item.active ? "intern aktiv" : "intern inaktiv") : item.active ? "aktiv" : "inaktiv"} tone={item.catalog_membership === "historical" ? "neutral" : item.active ? "ok" : "neutral"} />
  ),
  updated_at: (item) => new Date(item.updated_at).toLocaleString("de-DE"),
};

function sortValue(item: ParentProductListItem, key: SortKey): string | number {
  switch (key) {
    case "active":
    case "review_required":
      return item[key] ? 1 : 0;
    case "variant_count":
    case "stock_total":
      return item[key] ?? -1;
    case "price_gross":
      return item.price_gross_min !== null ? Number(item.price_gross_min) : -1;
    case "price_net":
      return item.price_net_min !== null ? Number(item.price_net_min) : -1;
    case "formats":
    case "ensembles":
    case "scorings":
    case "instruments":
    case "isbns":
    case "asins":
    case "tags":
      return (item[key] as string[]).join(", ").toLocaleLowerCase("de-DE");
    case "wix_state":
    case "sevdesk_state":
    case "amazon_state":
    case "updated_at":
    case "name":
    case "title_short":
    case "category":
    case "brand_name":
    case "product_type":
    case "content_status":
    case "status":
      return (item[key] ?? "").toString().toLocaleLowerCase("de-DE");
    case "sku":
      return item.display_sku;
    default:
      return "";
  }
}

// Per-viewer convenience only (never shared, never read back by us) - a blocked or
// cleared storage just falls back to the documented defaults, which is always safe.
function loadVisibleColumns(): ColumnKey[] {
  try {
    const raw = localStorage.getItem(VISIBLE_COLUMNS_STORAGE_KEY);
    if (!raw) return DEFAULT_VISIBLE_COLUMNS;
    const parsed: unknown = JSON.parse(raw);
    if (Array.isArray(parsed)) {
      const valid = parsed.filter((key): key is ColumnKey => ALL_COLUMN_KEYS.includes(key as ColumnKey));
      if (valid.length > 0) return valid;
    }
  } catch {
    // ignore — fall back to the defaults
  }
  return DEFAULT_VISIBLE_COLUMNS;
}

function VariantRow({ variant }: { variant: ProductVariantSummary }) {
  const dimension = [variant.format, variant.ensemble].filter(Boolean).join(" · ") || "—";
  return (
    <tr className="variant-row">
      <td className="mono-cell">{dimension}</td>
      <td className="mono-cell">{variant.sku}</td>
      <td>{formatSinglePrice(variant.price_net)}</td>
      <td>{formatSinglePrice(variant.price_gross)}</td>
      <td>{variant.stock ?? "—"}</td>
      <td>
        <ChannelBadge state={variant.wix_state} label="Wix" />
      </td>
      <td>
        <ChannelBadge state={variant.sevdesk_state} label="sevdesk" />
      </td>
      <td>
        <ChannelBadge state={variant.amazon_state} label="Amazon" />
      </td>
      <td>
        <StatusBadge label={variant.active ? "aktiv" : "inaktiv"} tone={variant.active ? "ok" : "neutral"} />
      </td>
    </tr>
  );
}

export default function ProductListPage({ onUnauthorized }: ProductListPageProps) {
  const navigate = useNavigate();
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("");
  const [scope, setScope] = useState<CatalogScope>("wix_linked");
  const [offset, setOffset] = useState(0);
  const [sortKey, setSortKey] = useState<SortKey>("sku");
  const [sortDirection, setSortDirection] = useState<SortDirection>("asc");
  const [visibleColumns, setVisibleColumns] = useState<ColumnKey[]>(loadVisibleColumns);
  const [columnPickerOpen, setColumnPickerOpen] = useState(false);
  const [expandedIds, setExpandedIds] = useState<Set<string>>(() => new Set());
  const [selectedIds, setSelectedIds] = useState<Set<string>>(() => new Set());
  const [compact, setCompact] = useState(() => window.matchMedia("(max-width: 640px)").matches);
  const columnPickerRef = useRef<HTMLDivElement | null>(null);

  const filters: ProductListFilters = {
    search: search || undefined,
    status: status || undefined,
    limit: FETCH_LIMIT,
    offset,
    catalog_scope: scope,
  };

  const requestKey = JSON.stringify(filters);
  const response = useApi(
    async () => ({key: requestKey, page: await api.listProducts(filters)}),
    [search, status, scope, offset],
    onUnauthorized,
  );
  const data = response.data?.key === requestKey ? response.data.page : null;
  const error = response.error;
  const loading = response.loading || (!data && !error);

  useEffect(() => {
    const query = window.matchMedia("(max-width: 640px)");
    const handle = () => setCompact(query.matches);
    query.addEventListener("change", handle);
    handle();
    return () => query.removeEventListener("change", handle);
  }, []);

  useEffect(() => {
    if (!columnPickerOpen) return;
    function handleClickOutside(event: MouseEvent) {
      if (columnPickerRef.current && !columnPickerRef.current.contains(event.target as Node)) {
        setColumnPickerOpen(false);
      }
    }
    document.addEventListener("mousedown", handleClickOutside);
    return () => document.removeEventListener("mousedown", handleClickOutside);
  }, [columnPickerOpen]);

  function handleSort(key: SortKey) {
    if (key === sortKey) {
      setSortDirection((direction) => (direction === "asc" ? "desc" : "asc"));
    } else {
      setSortKey(key);
      setSortDirection("asc");
    }
  }

  function toggleColumn(key: ColumnKey) {
    setVisibleColumns((current) => {
      const isVisible = current.includes(key);
      const next = isVisible ? current.filter((k) => k !== key) : [...current, key];
      try {
        localStorage.setItem(VISIBLE_COLUMNS_STORAGE_KEY, JSON.stringify(next));
      } catch {
        // see loadVisibleColumns — a blocked store just means the choice won't persist
      }
      return next;
    });
  }

  function toggleExpanded(productId: string) {
    setExpandedIds((current) => {
      const next = new Set(current);
      if (next.has(productId)) next.delete(productId);
      else next.add(productId);
      return next;
    });
  }

  const items = data?.items ?? [];
  const total = data?.total ?? 0;
  const shownColumns = COLUMNS.filter((column) => visibleColumns.includes(column.key));
  const columnCount = shownColumns.length + 3; // + selection, expand toggle, pinned SKU
  function membershipBadge(item: ParentProductListItem) {
    if (item.catalog_membership === "historical") return <StatusBadge label="Wix-Entfall bestätigt" tone="warn"/>;
    return <><StatusBadge label={item.catalog_membership === "parent_linked" ? (item.catalog_mapping_review ? "Wix-Zuordnung prüfen" : "Wix-Produkt verknüpft") : item.catalog_membership === "variant_linked" ? "Nur Varianten verknüpft · prüfen" : "Ohne Wix-Zuordnung"} tone={item.catalog_mapping_review ? "warn" : item.catalog_membership === "parent_linked" ? "ok" : item.catalog_membership === "variant_linked" ? "warn" : "neutral"}/>{!!item.historical_variant_count && <small className="hint">{item.historical_variant_count} historische Variante(n) im Produktdetail</small>}</>;
  }
  function selectProduct(id: string, checked: boolean) {
    setSelectedIds(current => {const next = new Set(current); if (checked) next.add(id); else next.delete(id); return next;});
  }
  function selectShown(checked: boolean) {
    setSelectedIds(current => {const next = new Set(current); for (const item of items) {if (checked) next.add(item.id); else next.delete(item.id);} return next;});
  }

  const sortedItems = useMemo(() => {
    const sorted = [...(data?.items ?? [])];
    sorted.sort((a, b) => {
      if (sortKey === "sku") {
        const cmp = compareNatural(a.display_sku, b.display_sku);
        return sortDirection === "asc" ? cmp : -cmp;
      }
      const left = sortValue(a, sortKey);
      const right = sortValue(b, sortKey);
      if (left < right) return sortDirection === "asc" ? -1 : 1;
      if (left > right) return sortDirection === "asc" ? 1 : -1;
      return 0;
    });
    return sorted;
  }, [data, sortKey, sortDirection]);

  return (
    <section className="catalog-list-workspace">
      <section className="content-draft-panel catalog-scope-panel" aria-label="Katalogquelle">
      <div className="list-toolbar">
        <h1>Produktkatalog</h1>
        <div className="list-toolbar-actions">
          <button type="button" className="primary-button" onClick={() => navigate("/products/wizard")}>
            Neues Produkt
          </button>
          <button className="projection-secondary" type="button" onClick={() => navigate("/onboarding-jobs")}>Anlageaufträge</button>
          <a
            className="projection-secondary physical-duplicate-link"
            href="https://www.xeisworks.at/duplicateproductasphysical"
            target="_blank"
            rel="noopener noreferrer"
            title="Öffnet das Tool zum Duplizieren eines Produkts als physisches Produkt."
          >
            Produkt physisch duplizieren
          </a>
          <button className="projection-secondary" type="button" disabled={loading || Boolean(error)} onClick={() => navigate("/products/export", {state: {search, status, scope, selectedIds: [...selectedIds], total}})}>Exportieren{selectedIds.size ? ` (${selectedIds.size})` : ""}</button>
          {!compact && <div className="column-picker" ref={columnPickerRef}>
          <button
            type="button"
            className="icon-button"
            aria-label="Sichtbare Spalten auswählen"
            title="Sichtbare Spalten auswählen"
            onClick={() => setColumnPickerOpen((open) => !open)}
          >
            👁
          </button>
          {columnPickerOpen && (
            <div className="column-picker-menu">
              <label>
                <input type="checkbox" checked disabled />
                SKU
              </label>
              {COLUMNS.map((column) => (
                <label key={column.key}>
                  <input
                    type="checkbox"
                    checked={visibleColumns.includes(column.key)}
                    onChange={() => toggleColumn(column.key)}
                  />
                  {column.label}
                </label>
              ))}
            </div>
          )}
          </div>}
        </div>
      </div>

        <p>Wix ist führend. Die Übersicht zeigt den gespeicherten Lesestand, keinen Live-Shop-Status.</p>
        <label>Datenbasis<select aria-label="Datenbasis" value={scope} onChange={event=>{setScope(event.target.value as CatalogScope);setOffset(0);setSelectedIds(new Set());setExpandedIds(new Set());}}>{Object.entries(SCOPES).map(([key,label])=><option key={key} value={key}>{label}</option>)}</select></label>
        <p>{scope === "wix_linked" ? "Verknüpfte Wix-Produkte und vorhandene Varianten-Zuordnungen; fehlende Zuordnungen im Katalogabgleich prüfen." : scope === "historical" ? "Bestätigter Katalogentfall. Interne Zuordnungen, Preise, Lager- und Belegreferenzen bleiben erhalten. Bei unvollständigem Abgleich wird kein Eintrag verschoben." : scope === "unlinked" ? "Interne Entwürfe und Produkte ohne bestätigte Wix-Zuordnung. Nicht Teil des Wix-Katalogs." : "Interner Gesamtbestand zur Prüfung, einschließlich historischer und nicht verknüpfter Einträge."}</p>
        <Link className="catalog-scope-link" to="/conflicts/reconciliation/wix-only">Wix-Katalog abgleichen</Link>
      <div className="filter-bar">
        <input
          type="search"
          placeholder="Suche nach SKU, Alias oder Name…"
          aria-label="Produkte suchen"
          value={search}
          onChange={(event) => {setSearch(event.target.value);setOffset(0);}}
        />
        <select aria-label="Produktstatus" value={status} onChange={(event) => {setStatus(event.target.value);setOffset(0);}}>
          <option value="">Alle Status</option>
          {Object.entries(STATUS_OPTIONS).map(([option,label]) => (
            <option key={option} value={option}>
              {label}
            </option>
          ))}
        </select>
      </div>
      </section>

      <AsyncState loading={loading} error={error} empty={!loading && !error && items.length === 0} />
      {selectedIds.size > 0 && <p className="hint">{selectedIds.size} ausgewählt, auch über Filter hinweg. <button type="button" onClick={() => setSelectedIds(new Set())}>Auswahl aufheben</button></p>}

      {items.length > 0 && (
        <>
          <p className="hint">{total} Produkte in dieser Datenbasis{total > FETCH_LIMIT ? ` · ${offset+1}–${offset+items.length} · Sortierung je Seite` : ""}</p>
          {total > FETCH_LIMIT && <div className="list-toolbar-actions"><button type="button" disabled={offset===0 || loading} onClick={()=>setOffset(value=>Math.max(0,value-FETCH_LIMIT))}>Zurück</button><button type="button" disabled={offset+FETCH_LIMIT>=total || loading} onClick={()=>setOffset(value=>value+FETCH_LIMIT)}>Weiter</button></div>}
          {compact ? <div className="catalog-mobile-list">
            <div className="catalog-mobile-controls"><label><input type="checkbox" aria-label="Alle angezeigten Produkte auswählen" checked={items.every(item=>selectedIds.has(item.id))} onChange={event=>selectShown(event.target.checked)}/> Alle angezeigt auswählen</label>
            <label>Sortierung<select aria-label="Sortierung" value={sortKey} onChange={event=>setSortKey(event.target.value as SortKey)}><option value="sku">SKU</option>{COLUMNS.map(column=><option key={column.key} value={column.key}>{column.label}</option>)}</select></label><button type="button" onClick={()=>setSortDirection(value=>value==="asc"?"desc":"asc")}>{sortDirection==="asc"?"Aufsteigend":"Absteigend"}</button></div>
            {sortedItems.map(item=><article className="catalog-mobile-card" key={item.id}>
              <label className="catalog-mobile-select"><input type="checkbox" aria-label={`${item.display_sku} auswählen`} checked={selectedIds.has(item.id)} onChange={event=>selectProduct(item.id,event.target.checked)}/><span>{item.display_sku}</span></label>
              <Link className="catalog-mobile-title" to={`/products/${item.id}`}>{item.name}</Link>
              <div>{membershipBadge(item)}</div><p>{item.variant_count} {item.variant_count===1?"Variante":"Varianten"} · {formatPriceRange(item.price_gross_min,item.price_gross_max)}</p>
              {item.review_required && <StatusBadge label="Prüfung erforderlich" tone="warn"/>}
              {item.variant_count>1 && <button type="button" aria-expanded={expandedIds.has(item.id)} onClick={()=>toggleExpanded(item.id)}>{expandedIds.has(item.id)?"Varianten einklappen":"Varianten ausklappen"}</button>}
              {expandedIds.has(item.id) && <ul className="catalog-mobile-variants">{item.variants.map(v=><li key={v.id}><strong>{v.name || v.sku}</strong><span>{v.sku} · {formatSinglePrice(v.price_gross)}</span><ChannelBadge state={v.wix_state} label="Wix"/></li>)}</ul>}
            </article>)}
          </div> : <div className="asset-table-scroll"><table className="data-table">
            <thead>
              <tr>
                <th><input type="checkbox" aria-label="Alle angezeigten Produkte auswählen" checked={items.length > 0 && items.every(item => selectedIds.has(item.id))} onChange={event => selectShown(event.target.checked)}/></th>
                <th className="expand-th" aria-hidden="true" />
                <th className="sortable-th">
                  <button type="button" className="sortable-header" onClick={() => handleSort("sku")}>
                    SKU
                    {sortKey === "sku" && (
                      <span className="sort-indicator">{sortDirection === "asc" ? " ▲" : " ▼"}</span>
                    )}
                  </button>
                </th>
                {shownColumns.map((column) => (
                  <th key={column.key} className="sortable-th">
                    <button
                      type="button"
                      className="sortable-header"
                      onClick={() => handleSort(column.key)}
                    >
                      {column.label}
                      {sortKey === column.key && (
                        <span className="sort-indicator">
                          {sortDirection === "asc" ? " ▲" : " ▼"}
                        </span>
                      )}
                    </button>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {sortedItems.map((item) => {
                const expandable = item.variant_count > 1;
                const expanded = expandable && expandedIds.has(item.id);
                return (
                  <Fragment key={item.id}>
                    <tr
                      className="row-clickable"
                      tabIndex={0}
                      onClick={() => navigate(`/products/${item.id}`)}
                      onKeyDown={(event) => {
                        if (event.key === "Enter") navigate(`/products/${item.id}`);
                      }}
                    >
                      <td><input type="checkbox" aria-label={`${item.display_sku} auswählen`} checked={selectedIds.has(item.id)} onClick={event => event.stopPropagation()} onKeyDown={event => event.stopPropagation()} onChange={event => selectProduct(item.id,event.target.checked)}/></td>
                      <td className="expand-cell">
                        {expandable && (
                          <button
                            type="button"
                            className="expand-toggle"
                            aria-label={expanded ? "Varianten einklappen" : "Varianten ausklappen"}
                            aria-expanded={expanded}
                            onClick={(event) => {
                              event.stopPropagation();
                              toggleExpanded(item.id);
                            }}
                            onKeyDown={(event) => event.stopPropagation()}
                          >
                            {expanded ? "▾" : "▸"}
                          </button>
                        )}
                      </td>
                      <td className="mono-cell">
                        {item.display_sku}
                        {expandable && <span className="hint"> · {item.variant_count} Varianten</span>}
                        <div className="catalog-membership">{membershipBadge(item)}</div>
                      </td>
                      {shownColumns.map((column) => (
                        <td key={column.key}>{CELL_RENDERERS[column.key](item)}</td>
                      ))}
                    </tr>
                    {expanded && (
                      <tr className="variant-subtable-row">
                        <td />
                        <td colSpan={columnCount - 1}>
                          <table className="variant-subtable">
                            <thead>
                              <tr>
                                <th>Format / Besetzung</th>
                                <th>SKU</th>
                                <th>Netto</th>
                                <th>Brutto</th>
                                <th>Bestand</th>
                                <th>Wix</th>
                                <th>sevdesk</th>
                                <th>Amazon</th>
                                <th>Aktiv</th>
                              </tr>
                            </thead>
                            <tbody>
                              {[...item.variants]
                                .sort((a, b) => compareNatural(a.sku, b.sku))
                                .map((variant) => (
                                  <VariantRow key={variant.id} variant={variant} />
                                ))}
                            </tbody>
                          </table>
                        </td>
                      </tr>
                    )}
                  </Fragment>
                );
              })}
            </tbody>
          </table></div>}
        </>
      )}
    </section>
  );
}
