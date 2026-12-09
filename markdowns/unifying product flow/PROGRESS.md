# Unified Product Flow – Fortschritt

## T08 – OneDrive (2026-09-27)

- Erledigt: serverseitiger Graph-Zugriff mit langlebigen Drive-/Item-IDs,
  Root-Grenzpruefung und privatem Ordner-Browser im fortsetzbaren Produktentwurf.
- Sicherheit: Browser und API liefern ausschliesslich Metadaten; keine Graph-Token,
  Download-URLs oder oeffentlichen PDF-Links. Elemente ausserhalb des konfigurierten
  Root-Unterbaums werden abgewiesen.
- Lokale Tests: 8 gezielte Tests fuer Graph-Client, Asset-Service und die
  geraeteunabhaengige OneDrive-Pfadauflösung; Ruff und Web-Produktionsbuild bestanden.
- Produktionschecks: Graph-Root lesbar, 24 Root-Eintraege gelistet und eine private
  Datei erfolgreich gelesen (64.844 Bytes). Es wurden keine Datei-IDs oder Inhalte geloggt.

## Offener Infrastrukturpunkt fuer T09

- Status: erledigt am 2026-09-27 durch einen neuen, bucket-spezifischen R2-Token.
- Der vorherige Zugriffsschluessel verweigerte `PutObject` und `DeleteObject`; der
  neue Token mit Object Read & Write wurde danach erfolgreich per kontrolliertem
  Schreib-/Lese-/Löschtest verifiziert. Es gibt keinen offenen R2-Blocker.

## T09 – Asset-Auftraege und Beispielseiten (2026-09-27)

- Erledigt: persistente, idempotente Sample-Page-Jobs mit Rezept-Hash aus
  OneDrive-Quellversion, Seitenauswahl, optionalem Wasserzeichen und Renderer-Version.
  Der bestehende Outbox-Worker setzt fehlgeschlagene Jobs nach einem Neustart fort.
- Ausgabe: bestehender `SamplePageExportService` rendert auf 1000 px und maximal
  200 KB; Quelldateien und Zwischenbilder liegen ausschliesslich in einem temporaeren
  Verzeichnis. Fertige JPGs liegen privat in R2.
- Zugriff: nur authentifizierte Vorschau-Endpunkte fuer erzeugte `SAMPLE_SCORE`-Bilder;
  kein Endpoint liefert eine Quelldatei, einen R2-Link oder eine PDF aus.
- Tests: 20 gezielte Tests fuer Job-Deduplizierung, Outbox, Root-Schutz,
  Renderer und R2-Pfadbegrenzung bestanden; Web-Build und Ruff bestanden.
- Produktion: R2-Schreib-/Lese-/Löschtest erfolgreich, Deploy erfolgreich,
  Datenbankmigration `019_product_asset_jobs` auf Head und Healthcheck gruen.

## T10 – Vorlagenordner und Fontverwaltung (2026-09-27)

- Erledigt: Der Product Hub liest die versionierte `COVER_SPEC.yaml` zur
  Laufzeit, validiert die feste 1527×2047-zu-746×1000-Geometrie und verweigert
  Spezifikationen, die Karte, Schatten oder schwarzen Balken neu zeichnen
  wollten. Ein Hintergrund wird ausschliesslich proportional skaliert; ein
  inkompatibles Seitenverhaeltnis wird erklaert statt gestreckt.
- Sicherheit: Die authentifizierten Cover-Endpunkte listen nur Vorlagen aus dem
  explizit konfigurierten OneDrive-Unterordner. Miniaturen werden serverseitig
  aus dem Bild abgeleitet und mit `private, no-store` ausgeliefert; weder Graph-
  Token, Download-URLs noch das Originalbild gelangen in den Browser.
- Bedienung: Der fortsetzbare Entwurf zeigt Miniaturen, speichert nur die
  stabile Vorlagen-ID, ETag und Metadaten und bleibt auch bei fehlenden
  Schriften speicherbar. Die UI erklaert dann klar, dass der Coverexport
  blockiert ist.
- Fonts: Private TTF/OTF-Dateien werden nur ueber ihre eingebettete
  Familienmetadaten geprueft. Die laut Spec verlangten Familien werden nicht
  durch Systemfonts ersetzt.
- Betrieb: `Dockerfile.web` nimmt ausschliesslich die geometrische
  `COVER_SPEC.yaml` ins Laufzeitimage auf, niemals Vorlagen oder Fontdateien.
  In Railway fehlen weiterhin die bewusst nicht versionierten Werte
  `XW_COVER_TEMPLATE_FOLDER_ID` und `XW_COVER_FONT_FOLDER_ID`; bis zu deren
  Einrichtung antwortet die Cover-API kontrolliert mit Konfigurationsfehler.
- Tests: 25 gezielte Python-Tests fuer Cover, OneDrive, Assets, Render-Jobs und
  Sample-Renderer bestanden; Ruff, Compileall, TypeScript, ESLint, Vitest
  (7 Tests) und der Vite-Produktionsbuild bestanden.
- Naechster Task: T11 – Textlayout und Vorschau. Dafuer fehlen noch die echte
  Cabernet-Referenz samt den privaten Fonts fuer den verpflichtenden visuellen
  Vergleich; es wurde kein Provider-Write und kein Produkt-Test erzeugt.

## T11 – Textlayout und Vorschau (2026-09-27, Implementierung erledigt; Abnahme offen)

- Renderer: Der Server erzeugt eine private JPG-Vorschau ausschliesslich aus
  dem gewaehlten OneDrive-Hintergrund und den per eingebetteter Familienmetadaten
  verifizierten privaten Fonts. Feste Boxen, Punkt-zu-Pixel-Konvention,
  Breiten-/Hoehenpruefung, Titelumbruch bis drei Zeilen, Unterstreichung und
  die kontrollierte Kapitaelchen-Behandlung folgen `COVER_SPEC.yaml`. Es gibt
  weder Systemfont-Fallback noch nachgezeichnete Karte, Schatten oder Balken.
- API/UI: `POST /api/v1/covers/preview` akzeptiert nur Text und eine bereits
  konfigurierte Vorlagen-ID, gibt ausschliesslich `private, no-store`-JPGs
  zurueck und blockiert bei fehlenden Fonts nachvollziehbar. Der Wizard
  speichert Komponist:in, Arrangeur:in und Edition im Draft und ruft denselben
  Renderer fuer die Browservorschau auf. Die ausgewählte Besetzung liefert nur
  einen editierbaren Editionsvorschlag und überschreibt keine manuelle Eingabe.
- Tests: 9 gezielte Cover-Tests bestanden (einschliesslich fehlender Fonts,
  realer Laufzeitfont als Testeingabe, Umlaut/Apostroph und privater
  Preview-Antwort); Ruff und Compileall sowie ESLint, TypeScript und
  Vite-Produktionsbuild bestanden.
- Abnahmeblocker: Die bereitgestellten Quellen sind lokal verifiziert, aber das
  verbundene Railway-Projekt hat aktuell keinen selektierten Service. Die
  produktiven OneDrive-Pfade können deshalb noch nicht gesetzt und der
  Server-Smoke-Test nicht ausgeführt werden. T11 bleibt `in_progress`; es
  wurden keine Provider-Writes ausgefuehrt.

## T11 – bereitgestellte lokale Quellen (2026-09-27)

- Hintergrundquelle: `29 Web-Grafiken/Cover-Hintergründe` enthält sieben
  Vorlagen, darunter `Cover_Blasmusik.jpg`; die Referenz `veilchenpolka.jpg`
  wurde als verbindlicher visueller Vergleich ausgewählt.
- Fonts: Im privaten OneDrive-Unterordner `14 Schriftarten/Cover Renderer`
  liegen jetzt `BookmanOldStyle-Regular.ttf` und `Deneane-Regular.ttf`. Ihre
  eingebetteten Familien sind `Bookman Old Style` beziehungsweise `Deneane`.
  Die angefragte Bezeichnung „Book Antiqua“ wird deshalb korrekt als
  `Bookman Old Style` in der Spec geführt, statt über den Legacy-Dateinamen zu
  raten. Fontdateien bleiben ausserhalb des Repos.
- Visueller Vergleich: Ein lokales JPG mit `Cover_Blasmusik.jpg`, den beiden
  verifizierten Fonts und den Daten aus `veilchenpolka.jpg` wurde proportional
  auf 746×1000 gerendert. Karte, Schatten und Balken stammen unverändert aus
  dem Hintergrund; die Textanker stimmen mit der 597×800-Referenz überein.
- Betrieb: Der Graph-Client kann nun sichere, slash-getrennte Ordnerpfade
  relativ zu `XW_ONEDRIVE_ROOT` in eine geprüfte Item-ID auflösen. Sobald der
  Railway-Service auswählbar ist, sind die beiden Werte (bei OneDrive-Root)
  `02 XeisWorks/29 Web-Grafiken/Cover-Hintergründe` und
  `02 XeisWorks/14 Schriftarten/Cover Renderer`; bei einem Root `02 XeisWorks`
  entfällt dieses erste Pfadsegment.

## 2026-12-09 - T20 catalog completeness and media staging

- Strict catalog scans reject missing credentials, malformed pages, missing IDs,
  duplicate IDs, repeated cursors, empty continuation pages and exhausted page
  budget. Import marks failed scans failed; snapshot falls back to detail reads.
- Staging preserves VIDEO and OTHER rather than inventing SAMPLE_SCORE; missing
  visibility is unknown. Raw provider payload remains available.
- 56 isolated pytest cases passed (Wix client, import, snapshot, import commit,
  onboarding); Ruff and targeted mypy passed. No external writes.
- K01/K02 not fully accepted: version-specific detail completeness, live
  permissions, variant/media readback and full catalog reconciliation remain open.

## 2026-12-09 - T15 text workbench

- Figma existing Graphite & Brass template inspected (local color and spacing
  variables, Roboto, desktop actions); editable component and desktop/mobile
  frames created before UI work:
  https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=25-499
  and https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=25-532.
  Action instances corrected to 44px and rendered again.
- OpenAI Responses and Google Gemini GenerateContent use a shared structured
  schema, server-side validation, provider-specific credentials and configurable
  models. No fallback to a second provider and no automatic writes. Prompt
  disallows assumptions about typical sheet music products.
- Draft carries provider/model/base row version. Editable text and bullets are
  applied in one optimistic transaction with one audit/outbox event; stale
  versions fail without partial application. Existing Wix sync still applies
  under the existing configuration; Wix-led approval is a later phase.
- Configuration: GEMINI_API_KEY, PRODUCT_HUB_GEMINI_MODEL,
  PRODUCT_HUB_OPENAI_MODEL via server environment/Doppler. Never send keys to UI.
  Real provider availability and final Wix readback remain open.
- 24 API pytest cases, targeted mypy/Ruff, 7 Vitest cases, Vite build and ESLint
  passed. Four isolated Playwright tests on Windows Chromium and Android Chrome
  emulation. Rendered screenshots in web/product-hub/test-results, visual
  comparison revealed mobile tab overflow and broken separators; both fixed
  and all four tests rerun successfully. BrowserStack real devices pending an
  isolated browser-accessible environment.
- API contract references:
  https://developers.openai.com/api/docs/guides/structured-outputs?api-mode=responses
  https://ai.google.dev/api/generate-content
- T15 remains in_progress: provider live acceptance, missing-fact review,
  Wix-confirmed readback and editor links not yet complete.

## 2026-12-09 - T12 Wix-first onboarding safety

- Direct product and variant onboarding now reserves inactive local records;
  only confirmed Wix SKU, price and identity permit the sevDesk step. Missing
  sevDesk category blocks only the projection. Default option changes wait for
  the Wix variant readback.
- Wix create POST sends once, not through the generic retry loop. Atomic
  row-version claim is persisted before dispatch. On unknown outcome, a fresh
  strict index can reconcile the exact SKU; absent evidence blocks another
  create. Confirmed mapping and local activation are committed together.
  Definitive 400/401/403/404/422 responses release the create claim.
- Fresh exact paginated sevDesk SKU lookup rejects duplicate IDs, duplicate
  SKUs, malformed responses and exhausted pagination. A durable variant claim
  precedes new Part creation, exact identity must be read back. Mapping alone
  no longer suffices on resume. Full gross-price/tax/unit readback and updates
  remain T14.
- Figma existing design extended before UI edits:
  https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=27-499
  https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=27-520
  Real desktop and Android-emulated screenshots checked. Blocked state is
  amber, not success; category can be entered on result screen; mobile actions
  full-width. No real provider or customer data.
- 120 targeted Python/API regressions passed (Wix, sevDesk, onboarding, edit,
  snapshot and push); targeted Ruff/mypy passed. 8 Vitest, 6 Playwright,
  Vite build and ESLint passed.
- Remaining: persistent workflow outbox/worker, variant mutation coordination,
  restart-resumption UI, catalog membership filter, and full readback of all
  supported fields. T12 remains in_progress; do not treat partial result as
  complete K04/K07 acceptance.

## 2026-12-09 - T20 full Wix parent import and media

- Official Wix REST contract verified: Products V3 Query omits variant data;
  Get Product accepts explicit detail fields; Read-Only Variants V3 uses
  POST /stores/v3/products/query-variants with productData.productId filter
  and cursorPaging; inventory uses POST /stores/v3/inventory-items/query.
  Strict index joins complete product and variant cursors, including SKU-less
  entries, and rejects inconsistent parent coverage. Detail reads request
  rich description, full media, currency, options, categories and other
  documented fields. No provider writes during tests.
- Catalog import now takes the whole parent and all verified variants in
  one local transaction rather than creating a disconnected minimal draft.
  Raw rich text and metadata are archived, plain text is usable in Hub,
  zero and different EUR variant prices preserved. Tax and stock are not
  invented. A stable internal storage key for a missing Wix SKU is explicitly
  flagged, its variant inactive and not eligible for projection.
  SKU/alias collisions and existing legacy parent relations block import.
- Wix IDs are scoped by product: official V3 variantId is not globally
  unique. Current legacy mapping constraint prevents safe storage of some
  repeated variant IDs across parents. Import blocks those cases instead of
  stealing a mapping. Composite-ID migration remains necessary.
- Snapshot gallery includes VIDEO (MP4 resolution where available), IMAGE and
  OTHER in original order; missing/incomplete galleries do not stale earlier
  media, grouped parents do not stale each other's media. Omitted scalar
  fields do not create fake conflicts. Raw source retains all available
  metadata; unknown media is not a sample-score asset.
- Figma draft and rendered visual review:
  https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=28-502
  https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=28-520
  Full-parent import action including SKU-less products; gallery has media
  previews, video controls, unavailable state and separate production assets.
  Initial contrast problem corrected and visual browser tests repeated.
- 164 targeted Python/API regressions passed, Ruff and mypy passed.
  8 Vitest and 10 Playwright tests (Windows Chromium, Android emulation),
  Vite build and ESLint passed; screenshots inspected using synthetic data.
- Doppler dev contains BrowserStack credential names, but no WIX/SEVDESK/
  GEMINI/OPENAI names. No actual secret values printed. Live provider
  permission/mandate checks remain pending. Real BrowserStack tests next.
- Remaining T20: complete automatic migration/batch import, membership
  filter and historical states, composite variant identity, full rich-text
  writeback, missing field/permission reporting and live read-only acceptance.

### Reviewed Wix shop editing (T12/T16)

- Wix-led name, description and visibility editor uses a reviewed exact payload,
  source fingerprint/revision and local optimistic lock. Durable outbox intent
  precedes PATCH; local shop fields change only after provider readback. Lost
  responses require read-only verification; no blind repeated PATCH. V1 has
  no equivalent provider revision guard and remains subject to a race.
- Legacy generic Wix events compare only. Mapped shop fields cannot be edited
  through generic local routes; ordinary Wix changes are adopted when the local
  value still equals the prior snapshot, otherwise reviewed conflicts remain.
  Conflict approvals retain exact before/after values. Internal metadata remains local.
- AI drafts can enter the reviewed Wix description workflow; replacing rich
  formatting with plain text requires confirmation. Multi-parent mappings blocked.
- Figma desktop/mobile: https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=29-504
  and https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=29-536.
- Verification: 99 Python/API tests passed; 8 Vitest, ESLint and Vite build passed;
  12 local Playwright tests passed on Windows Chromium and Android emulation;
  desktop/mobile rendered screenshots reviewed. No live provider writes.
- Remaining: dedicated price/variant/media workflows, publication prerequisites,
  exhausted outbox operation recovery, complete sevDesk projection and real
  BrowserStack/credentialed read-only acceptance. T16 remains in progress.

### sevDesk master projection groundwork (T16)

- Added a strict, fresh Part inventory reader: malformed/duplicate IDs, failed
  pages, and exhausted paging limits fail closed. Legacy stock cache unchanged.
- Added exact Part readback and allowlisted master-field PUT (name, text,
  priceGross only). No stock, tax, status, cost, internal comment or SKU writes.
- Projection preview resolves the explicitly mapped Wix parent/variant, requires
  fresh catalog identity and SKU agreement plus a unique sevDesk SKU and exact
  Part readback. Title differences come from Wix, not stale Hub metadata.
- Unmapped Part candidates are labeled usage unknown, not unused; historical
  invoice/stock/print references and complete Wix membership still need review.
- 16 isolated Python tests passed, Ruff and mypy passed. No live requests.
- Next: durable reviewed correction, confirmed price/text/tenant contract,
  API/UI and conflict integration, reference-aware cleanup review.

### Reviewed sevDesk corrections (T14/T16)

- Explicit preview and correction API under authenticated Hub edit gate. Exact
  desired values and source token persisted with outbox event; fresh Wix and
  sevDesk identities compared again before one PUT. Provider readback confirms
  the operation; ambiguous responses require read-only verification without
  blind repeated PUT. Variant metadata and audit trail track the operation, no
  reverse update of Wix or local catalog title, stock or invoices.
- Separate opt-in flags for write, tenant ID, EUR gross price contract and short
  receipt-text contract. All flags off by default; the tenant must match the
  Part sevClient ID before writes. Gross price zero preserved; tax not invented.
  Receipt text takes the first nonblank public Wix line <= 200 characters only.
  No automatic changes to tax/unit/category, stock, internal comments or cost.
- 23 isolated projection/Part/API tests passed after final changes; earlier
  52 targeted API/worker regressions passed. Ruff and mypy passed. No provider
  writes or live tenant claim. UI, automatic approved field-contract execution,
  durable recovery of exhausted/ambiguous operations and cleanup reference
  checks remain pending. T14/T16 not complete.

### sevDesk review UX and conflict queue (T14/T16)

- Figma design first, based on Graphite & Brass variables and button instances:
  https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=30-506
  https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=30-544
- Product detail Sync/Channels lets a user select a linked variant and compare
  Wix desired values with sevDesk actual values. Shows exact differing fields,
  gated correction, status and readback. Conflict list adds read-only mapped
  variant scan and unmapped candidate review; candidate usage is unknown.
- Scanner feeds durable Wizard cases using Wix and sevDesk observations, not
  stale Hub values. Failed reads do not resolve prior cases. Successful exact
  readback closes the low-level difference and retires the Wizard case.
- Wizard does not offer reverse sync or generic mutation for sevDesk cases;
  backend also refuses old generic decisions/plans. AI recommendation is
  constrained to the reviewed one-way workflow. No production provider writes.
- 54 targeted Python regressions passed, Ruff/mypy passed. 8 Vitest, Vite build,
  ESLint and 14 Playwright tests passed (local Windows Chromium and Android
  emulation). Compared Figma and rendered desktop/mobile panel screenshots;
  fixed mobile horizontal overflow and repeated tests.
- Remaining: periodic approved-contract correction, explicit recovery of failed
  operations, reference-aware cleanup, real BrowserStack and live read-only
  mandate/contract checks. No destructive cleanup implemented or authorized.

### Recurring catalog processing (T12/T14/T16/T17)

- Added separate catalog worker CLI with hourly source scan and minute outbox
  polling; read-only by default. `--apply` plus provider-specific gates permits
  only reviewed Wix/sevDesk requests; separate `--auto-correct` and field-contract
  approval enable recurring correction of mapped sevDesk articles. Intentional
  exceptions, deferred cases, ambiguous operations and conflicts hold automatic
  correction. Unchanged second run has zero writes.
- Outbox consumer can claim registered types only (prevents unrelated events
  starving the catalog queue); lease owner timestamp prevents stale worker
  completion from clearing a newer claim. Exhausted, never-dispatched Wix and
  sevDesk requests can be reopened after explicit check; ambiguous dispatched
  requests remain blocked until verified. No automatic retries of unknown PUTs.
- 62 isolated Python/API/worker tests passed, Ruff/mypy passed; Vite build,
  ESLint and 2 reviewed-editor Playwright regressions passed. Existing Figma
  operation-state design reused; no new visual layout. No production calls,
  flags or Railway worker deployment. Dedicated worker startup documented;
  live read-only mandate checks, production activation, durable reference-aware
  article cleanup, and other requested workflows remain open.

### Reference-aware sevDesk article review (T14)

- Strict, unbounded-in-date position inventory for InvoicePos, CreditNotePos
  and OrderPos (including draft positions, subject to provider permissions).
  Missing part references, duplicate IDs or incomplete pages fail coverage.
- Unmapped articles classified as used (document/nonzero stock), protected
  (Wix SKU or local catalog/alias/legacy print/inventory/aftercare reference),
  unknown (missing scope/tenant/stock/duplicate SKU), or review candidate
  (no reference in checked scope). Mapped articles are excluded. Historical
  stock movement and deleted-document coverage cannot be certified; no
  deactivation/delete adapter or permission is exposed.
- Figma-first coverage, search, status filter and CSV export:
  https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=31-524
  https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=31-554
  CSV contains exact displayed selection, evidence counts or unknown marker,
  coverage and no deletion authorization; provider text is formula-escaped.
- 56 Python/API tests passed, Ruff/mypy passed; 9 Vitest, Vite build, ESLint,
  2 local Windows/Android Playwright tests (including CSV) passed. Figma and
  rendered screenshots visually checked. No live provider access or writes.
  Live usage coverage/mandate validation and any productive cleanup remain
  part of the final approval; no claim of verified unused productive articles.

### Configurable internal catalog exports (T21)

- Authenticated internal export API, separate from public sharing. Explicit
  Wix-linked snapshot scope or internal audit, filter or selected product IDs,
  parent/variant grain, ordered and renamed allowlisted columns, chosen price
  list and net/gross basis, CSV delimiter, XLSX and JSON. Preview five rows with
  count and warnings; hash binds complete output and options, stale preview
  produces 409. PostgreSQL repeatable-read snapshot. No provider mutations.
- Retail never substitutes for missing dealer price; overlapping/missing
  effective price is blank, varying parent prices use min/max. Unlinked variants
  omitted from Wix-linked scope. Leading zero identifiers preserved in XLSX and
  JSON; CSV formula escaping, XLSX string cells; rejected oversized Excel cells.
  Only approved public Wix CDN references; no private asset keys or signed URLs.
- Product selection persists across filters while on list; export page supports
  Händlerpreisliste, Marketing-Links and Datenprüfung presets, custom device-local
  profiles, accessible column reordering, preview and download.
- Figma first: https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=32-536
  and https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=32-601.
  Rendered Windows and Android emulation screenshots reviewed.
- 29 Python/API tests passed, Ruff/mypy passed, 9 Vitest, build/ESLint and 2
  export Playwright tests passed. Still needed: shared server-side profile
  persistence, actual approved marketing asset ZIP, complete Wix membership
  migration and real BrowserStack/native desktop acceptance. T21 in progress.

### Shared export profiles and marketing packages (T21)

- Named profiles are stored centrally in existing SettingKV namespace with
  optimistic version checks; only configuration is persisted, never selection
  IDs or search text. Device-local prior profiles can be selected and saved
  centrally. No schema migration required.
- Marketing ZIP contains selected catalog manifest plus approved JPEG/PNG/WebP
  cover/gallery and generated sample-page images. Row references and checked
  digests in manifest, bounded files/total size, approved metadata bound by
  preview token and rechecked after fetch. Private R2 sample read requires
  verified generated provenance and checksum; no source PDF or private URI.
  Public Wix video remains an approved reference, not a large binary download.
- Explicit asset approval/revocation API and product media panel, preview and
  user confirmation. Approval resets when source, role or stale media changes.
  Also corrected existing public share path to require Wix linkage and approved
  cover URL, not any stored URI; formula-safe CSV/XLSX cells. Legacy unlinked
  or unapproved dealer entries now excluded, to be confirmed at cutover.
- Figma design first: https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=33-560
  and https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=33-593.
  Synthetic preview screenshots reviewed on desktop and mobile.
- 60 Python/API tests passed, Ruff/mypy passed; 9 Vitest, Vite build, ESLint,
  18 local Playwright tests, then 2 additional ZIP-flow regressions passed.
  No live media retrieval, public release or provider write; test ZIP actual
  archive parsed and private/print sources excluded. Live permissions and
  BrowserStack/native acceptance remain pending.

### Product-bound LAYOUT workspace (T08/T09/T11)

- Product detail has a LAYOUT tab: deck sheet PDF and raster preview using the
  existing LayoutToolsService, with title and known music metadata prefilled;
  selectable existing ISBN. Long title now wraps/fits instead of silently
  running off the page. Private cover templates/fonts and exact preview digest
  required for save; content-addressed R2 asset, idempotent duplicate save,
  separate approval for marketing package, no publication.
- OneDrive source browser and versioned attachment (PDF/PNG), complete child
  pagination under configured root, private PDF page count and one raster page
  preview only. Sample selection supports ranges, regular/watermarked pages,
  max 30, persistent job list and status. Source and watermark ETags pinned
  before/after bounded reads; changed source requires new review. Sample job
  records all derived assets and succeeded status atomically after upload;
  content-addressed private objects, no approval by default.
- Dedicated catalog worker can additionally consume sample render requests with
  explicit `--apply --render-assets` and `XW_PRODUCT_HUB_ASSET_WORKER_ENABLED`.
  No live worker activation or provider writes. Existing unpinned legacy queued
  jobs require a newly reviewed request rather than silently rendering a new
  source version. Private commercial fonts and live OneDrive/R2 still require
  permission and reference-render acceptance.
- Figma first: https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=34-584
  and https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=34-673.
  Rendered desktop/mobile UI screenshots and actual long-title PDF inspected.
- 56 Python/Qt layout, cover, sample and legacy regression tests passed;
  42 targeted tests after source/atomic-job improvements, 43 API/worker tests
  after final routing changes; Ruff/mypy passed. 11 Vitest, Vite build, ESLint,
  2 Windows/Android emulation Playwright layout scenarios passed. Native Qt
  cover/sample regressions exercised (offscreen); no native UI modifications
  in this step. T11 stays in progress until live font calibration/desktop
  integration and production worker acceptance.

## BrowserStack and mobile refinement (2026-12-09)
- Actual Windows 11 Chrome and Galaxy S24 Android 14, 7/8 first smoke and 15/20 full cloud baseline. No provider writes or production login; isolated static bundle route fixture avoids local tunnel/SSL inspection.
- Figma compact export and closed sample preview: 36:686, 36:739. Implemented collapsed profile columns, preview closure, keyboard form submission and mobile viewport resize. Build/lint/11 Vitest/20 local Playwright passed; cloud retest in progress, mobile OS filesystem download still a manual acceptance gate. T17 now in progress. See WIX_KATALOG_PLAN.md and TEST_TOOLS.md.

## Batch Wix source catalogue import (2026-12-09)
- Explicit parent selection up to 50, strict single full-index read, per-parent atomic import and partial outcomes. Existing aliases/mappings/deferred items excluded and rechecked. No Wix/sevDesk updates. Figma 39:747, 39:776; actual Windows/Android screenshots checked. Python 58 regression tests, 21 final targeted, mypy/Ruff passed; 22 local E2E, 11 Vitest, build/lint passed; actual BrowserStack new case 2/2 and preceding navigation retest 8/8. T20 remains open for source-of-truth default list, composite mapping identity and live read-only acceptance.

## Wix catalogue default scope (2026-12-09)

- Wix-linked cached catalogue now defaults in the UI; unlinked internal products and full audit remain explicit alternatives. API applies scope before pagination, retains legacy default for existing clients, flags ambiguous or incomplete mappings, and supports alias search. Export inherits selected scope; marketing ZIP remains Wix-only. Figma 40:769/40:800; actual Windows/Android screenshots checked. 93 targeted Python tests, Ruff/mypy, 11 Vitest, build/lint, 24 local E2E plus 4 final targeted cases and actual BrowserStack 4/4. No productive provider operations. T20 remains open for composite identity and live read-only acceptance.

## Composite Wix variant identity (2026-12-09)

- Migration 039 preserves existing mappings; scoped unique index for Wix variants with parent, global uniqueness elsewhere, guarded downgrade. Full import persists explicit single variants and supports reused variant IDs across parents. Conflict owner/transfer exact pair, ambiguous legacy ownership blocked; inventory projection refuses cross-parent or wrong-variant matches and subset fallback. SQLite migration tests and 105 Python/API regressions, final 18 targeted cases, Ruff/mypy passed. No productive migration; T20 remains open for PostgreSQL/live read-only tenant acceptance.

## Durable onboarding backend (2026-12-09)

- New gated 202 product/variant job APIs, status by event ID, exact payload + inactive draft in the same transaction, idempotent request replay; catalog worker handler with parent advisory lock and readback-first retry. Legacy routes blocked while the new write gate is active. 39 Python/API/worker tests and final 11 onboarding cases, Ruff/mypy passed. Feature flags not changed; UI integration, explicit dead-job review/retry, robust variant choice and sevDesk field readback remain in T12/T13/T14.

## Durable onboarding UI and reviewed retry (2026-12-09)

- Product and variant forms now enqueue immutable jobs; direct provider-write HTTP routes retired with 409. Job history across devices, stable URL, status polling, explicit reviewed retry of exhausted unclaimed event preserving payload and provider claims. Figma 42:803/830 and 43:823/844, actual Windows/Android screenshots checked. 41 Python/API regressions plus final review API test, build/lint/Ruff/mypy, 11 Vitest, 24 full local E2E + 4 final targeted, actual BrowserStack 4/4. No production writes/flags. T12 remains open for complete draft-to-job workflow and channel field readback.

## Persisted draft handoff (2026-12-09)

- Migration 040 immutable draft submission association; atomic draft-to-parent/selected variants/jobs, versioned private OneDrive source, editorial metadata retained as unconfirmed draft. SKU and late asset failures rollback everything; dependency waits for confirmed Wix parent. Shared draft list, stable URL, sale matrix, default choice, explicit saved-version review and read-only final handoff. Figma 44:863/933, visual local and real Windows/Android checks. 40 Python/API regression and 20 final targeted tests, type/lint, 11 Vitest, actual BrowserStack 2/2. No production writes. T13/T14 remain open for provider option, media and Part field contracts.

## sevDesk article field confirmation (2026-12-09)

- Read official Part API contract; configured tenant/unit witnessed by complete fresh inventory plus category lookup, verified gross contract. Exact part/SKU/tenant + seven fields required to confirm onboarding; mismatch candidate mapping conflict, no duplicate CREATE after timeout. Reviewed accounting correction only, retain gross when tax changes, full desired-field readback catches side effects; periodic scan refreshes field contract / readiness. Figma 45:959/984, actual Windows/Android screenshots checked, 64 Python/API regression and final 56 targeted, Ruff/mypy, build/lint, 11 Vitest, 28 local E2E, actual BrowserStack 6/6. No production writes. T14 remains open for legacy assignment and tenant acceptance.

## Wix option and variant matrix integrity (2026-12-09)

- Verified official [V3 option update recipe](https://dev.wix.com/docs/api-reference/business-solutions/stores/skills/update-product-with-options-catalog-v3) and [Update Product contract](https://dev.wix.com/docs/api-reference/business-solutions/stores/catalog-v3/products-v3/update-product). Full options and variant arrays are mandatory; retain existing option/choice/variant IDs, price, visibility, barcode, choice media, cost and physical properties; exclude stock and calculated price fields.
- One-dimensional physical variant addition uses confirmed EUR, parent revision, default SKU and choice, site KG/LB unit, durable exact matrix claim and one PATCH without blind retry. Fresh GET confirms all expected rows and fields before explicit default/new composite mappings or sevDesk creation. Unknown outcome blocks replay and further sibling matrix writes; V1 structural expansion is held for manual review because it requires non-revision-bound separate updates. Existing verified SKU/choice may be reused.
- Removed obsolete direct structural write helper. 72 Python unit regressions passed, Ruff and mypy passed. Pure backend change; no Qt/web visual change or cloud test required. No production writes or flags changed.
- T13 remains open: reviewed editing of existing variants, brand/category/info sections, full media assignment, digital file and live tenant acceptance.

## Reviewed existing Wix variant edits - backend (2026-12-09)

- Added GET/202 POST `/api/v1/products/{product_id}/variants/{variant_id}/wix-edit` for confirmed composite V3 mapping and exact SKU. Preview binds both local row versions and SHA-256 of the complete writable Wix matrix, currency, parent visibility/type, revision and shipping unit. Explicit EUR gross price, shipping weight and variant visibility are allowed; no implicit SKU change, stock write or sibling mutation.
- Immutable approved matrix in the existing durable catalog-edit event, common parent advisory lock, one PATCH only, complete readback or needs-review. Existing operation/recheck routes support the variant event. Conflicting structural operation is held. Local weight is converted from confirmed provider unit; new effective-dated price history retains the known tax rate; no local adoption without complete confirmed readback.
- 81 service/client regressions and 26 authenticated API tests passed; Ruff and mypy passed. Backend-only; UI/Figma/Playwright/real Windows-Android acceptance is next. No productive writes.

## Reviewed Wix variant editing - desktop and mobile UI (2026-12-09)

- Graphite Brass design first: [desktop 46:988](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=46-988), [mobile 46:1018](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=46-1018), local token-bound review field and action instances, Roboto design text verified and rendered context inspected.
- Product detail variants tab: select explicitly mapped composite identity, load fresh Wix values, review price/weight/visibility and save immutable job; comma decimal validation, only semantic changes, stale revision requires new review. Queued/outcome-unknown state stays locked across reload and different variant selection; explicit recheck refreshes confirmed cache. Digital weight is not editable. Parent ID is now exposed on channel mapping read API. Existing parent shop editor does not mix variant draft fields into product fields.
- Visual comparison of actual Windows and Android fixture screenshots passed. Fixed native select label and mobile horizontal variant table overflow; 44px form controls and keyboard submit.
- 48 Python API regressions plus one final mapping schema check, Ruff/mypy, 14 Vitest, build/lint, 30 local Playwright cases and final 2 targeted passed. BrowserStack 2/2 on Windows 11 Chrome 151 and real Galaxy S24 Android 14 (synthetic fixture, screenshots checked). Final nonvisual semantic-normalization refinement validated locally. No production changes.
- T13 remains open for single-variant onboarding mapping, brand/category/info, media/digital and tenant acceptance.

## Default Wix variant and draft creation contract (2026-12-09)

- Verified [V3 Create Product](https://dev.wix.com/docs/api-reference/business-solutions/stores/catalog-v3/products-v3/create-product), [V1 Create Product](https://dev.wix.com/docs/api-reference/business-solutions/stores/catalog-v1/catalog/create-product), [business locale](https://dev.wix.com/docs/api-reference/business-solutions/e-commerce/settings/ecommerce-settings/get-ecommerce-settings), [brand sample flows](https://dev.wix.com/docs/api-reference/business-solutions/stores/catalog-v3/brands-v3/sample-flows), and [V1 Query Product Variants](https://dev.wix.com/docs/api-reference/business-solutions/stores/catalog-v1/catalog/query-product-variants).
- Before creating a hidden Wix parent, require the site's actual EUR currency and confirmed KG/LB measurement unit if shipping weight is supplied. Pass brand (V3 name assigns existing or creates inline), physical property objects and site-unit weight. No stock write. Parent GET must confirm identity, exact approved name, type, visibility, currency, SKU, gross price, supplied brand and weight before local product/variant mappings and sevDesk. A recovered new parent must still be hidden and have exactly one default; multi-variant existing parent needs full import. V3 explicit default ID persisted immediately; V1 strict offset query if legacy variant coverage absent, explicit ID if actually returned, never invented. Ambiguous remote outcome still cannot create twice.
- V3 single variant visibility is coupled to parent; standalone variant visibility publication blocked, reviewed parent visibility edit updates the matching cached variant only after correct readback. Variant preview exposes capability; UI still needs to display the single-variant explanation. Digital creation remains a hidden draft without a sellable file/stock; product publication guard and readiness block absent file/availability evidence. Digital stock/file upload and source scan confirmation remain open.
- 156 Python service/client/API/draft/readiness regressions passed and 104 final focused tests after strict V1 query and publication guard refinements; Ruff/mypy passed. Backend-only, no Figma/Playwright change; capability UI follow-up next. No production writes or configuration changes.

## Wix brand, primary category and info sections - backend (2026-12-09)

- Official [V3 Update Product](https://dev.wix.com/docs/api-reference/business-solutions/stores/catalog-v3/products-v3/update-product), [Query Brands](https://dev.wix.com/docs/api-reference/business-solutions/stores/catalog-v3/brands-v3/query-brands), [category tree recipe](https://dev.wix.com/docs/api-reference/business-solutions/stores/skills/manage-store-categories-catalog-v3) and [V1 Update Product](https://dev.wix.com/docs/api-reference/business-solutions/stores/catalog-v1/catalog/update-product) verified. V3 update requires brand ID (unlike inline creation); primary category must already be a direct category. Strict paginated choices from the current site, including hidden category labels.
- New authenticated GET/202 POST `/api/v1/products/{id}/wix-metadata`: immutable reviewed brand, existing primary category, ordered info section attachments; V1 brand text and full additional sections supported. Preserves each retained section by ID/fingerprint; a changed section is a new product-specific unique-name Rich Content copy, not an edit to a shared section. Detaching changes only the product reference. Exact revision/choices token, common durable operation and one PATCH, no retry of ambiguous outcome, unchanged metadata and complete section readback before local adoption.
- Full import and periodic snapshots preserve available metadata cache; confirmed external brand adopts from Wix, digital file/stock evidence stored as booleans only on exact mapped variant. One fresh provider detail/inventory read per parent per scan (mapping-level report counters unchanged); variant evidence refreshes independently of unchanged parent index revision. No raw private URL in variant attributes.
- 155 Python service/client/API/import/readiness regressions passed, Ruff/mypy passed. Pure backend step; Figma-based metadata editor and single-variant visibility capability UI next. Full category membership add/remove, digital upload and media assignment still open. No production writes.

## Reviewed Wix metadata editor - desktop and mobile (2026-12-09)

- Figma Graphite Brass: [desktop 48:1009](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=48-1009), [mobile 48:1067](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=48-1067), [single variant visibility 48:1125](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=48-1125); local review-field/action components and bound style tokens reused; Roboto text and Figma screenshots checked.
- One Wix editor with accessible Shoptext/Sichtbarkeit and Marke/Kategorie/Infos sections. Explicit unsaved-draft switch protection, current brand/primary category choices, ordered read-only linked sections, separate editable copies/new text, reversible detachment, reviewed save and durable status. V1 brand and info text supported; unavailable capabilities are blocked. Coupled single-variant visibility is displayed read-only with redirect to the parent editor.
- Stale revision retains authored text. When the full info section array changes externally, submission stays blocked until the user either adopts the new list or merges only the authored text into the fresh list; unrelated new Wix attachments, order and shared content are not silently overwritten. Queue restoration and exact readback confirmed across reload.
- Build/lint passed, 19 Vitest tests, 32 full local Playwright cases, 4/4 real BrowserStack cases (Windows 11 Chrome 151, Galaxy S24 Android 14). Actual desktop/mobile and coupled-visibility screenshots inspected. No backend changes in this slice; preceding 155 service/API regressions cover the contract. No productive writes.
- T13 remains open for full category membership, Wix media assignment and secure digital sales files.

## Category membership transport (2026-12-09)
- Verified official Wix V3 category management recipe. Added strict direct-membership read, system category identity verification, and single reviewed add/remove transport without blind retries; response identity and success checked. 60 client tests passed, Ruff/mypy passed. Durable membership workflow and UI remain open; no provider writes.

## Reviewed category membership jobs (2026-12-09)
- GET/202 POST /api/v1/products/{id}/wix-categories, exact single membership action, protected system and primary category, durable shared outbox claim, full direct membership readback, no repeat on ambiguity. 94 tests passed; Ruff/mypy passed. UI integration and productive acceptance remain open.

## Reviewed Wix category membership editor (2026-12-09)
- Figma Graphite Brass: [desktop 49:1030](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=49-1030), [mobile 49:1061](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=49-1061), shared membership row, review field and action. Mobile Figma context and local desktop/mobile screenshots inspected.
- Category search by name/path/ID, hidden category indication, protected system and primary membership, one exact add/remove with explicit review. Stale rejection requires reload and fresh confirmation; unsaved selection protected when changing editor section. Durable queued status is restored after reload and confirmed by fresh provider readback.
- Build, lint, 19 Vitest, 34 local Playwright, 2 BrowserStack (Windows 11 Chrome and real Galaxy S24 Android 14), 45 Python/API tests passed. BrowserStack build 18ea3a65c71e85afd4835decb20933774c4a11a4; no live provider writes. Productive acceptance remains open.

## Wix gallery and option media editor (2026-12-09)
- Official V3 [Update Product](https://dev.wix.com/docs/api-reference/business-solutions/stores/catalog-v3/products-v3/update-product) and [About Product Media](https://dev.wix.com/docs/api-reference/business-solutions/stores/catalog-v3/products-v3/about-product-media) checked: complete ordered gallery, first item main, choice media references must point to existing gallery identities. Newer documented media.items references preferred over legacy linkedMedia.
- Authenticated GET/202 POST /api/v1/products/{id}/wix-gallery, exact revision and full gallery/option/variant readback, protected referenced media, durable shared outbox and no repeat of ambiguous dispatch. Existing media can be reordered, detached and assigned to option choices; Wix media files themselves are never deleted. Confirmed local assets follow Wix.
- Figma [desktop 50:1053](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=50-1053), [mobile 50:1084](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=50-1084). Responsive editor with explicit review, pending status and reload protection. Local screenshots inspected and mobile actions compacted; safe Wix image thumbnails.
- 50 Python/API tests, Ruff/mypy, build/lint, 19 Vitest and 36 local Playwright cases passed. BrowserStack 2/2 on Windows 11 Chrome and Galaxy S24 Android 14 prior to compact-action CSS refinement (build 68af8da8c55dfd17d0474f3b04d5176738019421). New media ingestion and private digital file attachment, production acceptance remain open. No production provider writes.


## Reviewed Wix media ingestion (2026-12-09)
- Authenticated GET/202 POST /api/v1/products/{id}/wix-upload: product-bound approved rendered JPEG, exact asset version/size/hash, max 10 MiB, private storage read and content validation. Separate reviewed public upload and gallery assignment, no upload retry after uncertain dispatch. Ready Wix file descriptor must confirm identity, size, type and privacy before gallery consumption. Duplicate reviewed source prevented; new gallery media is assigned to choices only after gallery readback.
- Figma [desktop 51:1071](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=51-1071), [mobile 51:1090](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=51-1090). Responsive review UI, explicit public-media consent, durable status and separate gallery review.
- 82 Python tests, Ruff/mypy, build/lint, 19 Vitest, 38 local Playwright and 2 BrowserStack cases (Windows 11 Chrome 151, real Galaxy S24 Android 14) passed. Build 484a3c6d287b2fcc4e3134e6a11217f470fd8354. Screenshot inspected; compact form refinement and character encoding corrected. Private digital sales files and live provider acceptance remain open; no production writes.


## Private digital sales files (2026-12-09)
- Verified [Wix V3 Update Product](https://dev.wix.com/docs/api-reference/business-solutions/stores/catalog-v3/products-v3/update-product): each digital variant references its own Media Manager file. Dedicated SALES_PDF role, explicit mapped variant and reviewed OneDrive ETag; never infer a sales file from PRINT_PDF. Generic role conversion blocked. Server validates pinned private PDF bytes before upload; no PDF or signed link returned to browser.
- Authenticated GET /products/{id}/variants/{variantId}/wix-digital and separate 202 upload/assign commands, exact source matrix, privacy/type/size readback, no blind retry. Parent and target variant must be hidden; no visibility, pricing or inventory changes. Exact full matrix readback before local confirmation. Uploaded file is never added to public gallery.
- Figma [desktop 52:1079](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=52-1079), [mobile 52:1099](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=52-1099); responsive editor at selected variant, explicit OneDrive selection and both reviews. Mobile screenshot inspected, spacing refined.
- 541 broad Product Hub/Wix Python regressions passed; build/lint, Ruff/mypy, 19 Vitest, 40 local Playwright, 2 BrowserStack (Windows 11 Chrome 151 and real Galaxy S24 Android 14), build 1e03073f9876457c18a6895a59c69bdf75d9faf5. No live provider writes. Bound to 10 MiB single upload; larger files need the verified Wix resumable upload API and separate tests. Productive purchase/download acceptance still manual.


## Large private sales PDF transport (2026-12-09)
- Verified [Generate File Resumable Upload URL](https://dev.wix.com/docs/api-reference/assets/media/media-manager/files/generate-file-resumable-upload-url) and [Resumable Upload API](https://dev.wix.com/docs/api-reference/assets/media/media-manager/files/resumable-upload-api). Private sales PDF limit increased to 80 MiB, matching existing bounded OneDrive processing; public images remain at 10 MiB. Above 10 MiB use one TUS session, 4 MiB chunks, server offset reconciliation after a transient interruption (bounded retries), one finalization. No new session or repeated finalization after unknown outcome; worker restart requires review rather than persisting signed upload credentials. Same destination-host and privacy verification; no live writes.
- Figma 52:1079/52:1099 updated; WebUI accepts a synthetic 12 MiB file and blocks 81 MiB. 92 Python regressions (including partial chunk, foreign location, unexpected offset and finalization timeout), Ruff/mypy, build/lint and 2 local Playwright passed. Real BrowserStack Windows 11 Chrome and Galaxy S24 Android 14 both passed. Productive TUS and buyer download acceptance remain manual.


## Recurring Wix authoritative variant readback (2026-12-09)
- Periodic source snapshot adopts confirmed EUR gross price, explicit boolean variant visibility and physical shipping weight only with a supported unit, exact parent/variant mapping and unique matching SKU. Missing data, foreign currencies and duplicates cannot overwrite the local copy. Price history is retained with existing tax basis; stock flags, ledger, print rules and other price lists are untouched. Price-only changes increment the variant revision.
- Serialize each local product's fresh parent reads against reviewed Wix write workers. Pending/unconfirmed operations prevent premature sales-field adoption; pending gallery edits do not update local image metadata until readback. No Wix writes from this path.
- 63 snapshot/editor/catalog-list/export regression tests passed; Ruff and mypy passed. Added coverage for zero gross price, sibling/duplicate SKU, partial fields, unknown unit, foreign currency, repeated scans and pending operation. Live read-only acceptance remains open.


## Railway operational evidence and dashboard (2026-12-09)
- Read-only Railway OAuth inventory: production XW-Office project, XW-Product-Hub and xw-inventory-worker both SUCCESS on main commit 7bed7ef736f0b351cce9a095fad03902927ea968; both one replica. Two PostgreSQL 18 services online, with warning notifications not yet adjudicated. No staged changes. Public /health returned ok, /app/ returned the current bundle, unauthenticated /api/v1/products returned 401. No service configuration changed.
- Missing dedicated catalog worker, Gemini key, sevDesk tenant/unity contract and Wix/onboarding/projection/asset worker gates on API variable-name inventory. Doppler xw-office-desktop/dev contains BrowserStack credentials only, not provider/database credentials. No production secret values accessed. Productive provider tests cannot use this dev configuration; record the manual connection and cutover gates.
- New authenticated /api/v1/product-hub/operations returns only validated build SHA, DB migration revision, worker heartbeat freshness and boolean configuration/feature gates. Public health adds validated Railway Git SHA without private configuration. Long-running catalog worker records heartbeat and scan result, retains failure across non-scan polls; one-off command does not masquerade as persistent worker. Figma [desktop 54:1085](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=54-1085), [mobile 54:1134](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=54-1134). Dashboard shows unavailable/stale/online and configured vs approved separately.
- 21 Python/API tests passed, Ruff/mypy, build/lint, 2 local Playwright and 2 real BrowserStack scenarios passed on Windows 11 Chrome and Galaxy S24 Android 14. Mobile screenshot inspected. No provider writes.


## Unified Graphite Brass WebUI (2026-12-09)
- Critical visual audit: old bright shell, default form controls and tables no longer interrupt the dark workspaces. Shared root design tokens, dark native controls, accessible gold primary actions, consistent semantic badges and focus, compact dashboard KPIs and mobile navigation. PWA theme/background match. Existing responsive product cards and workflow forms preserved.
- Figma [desktop 55:1087](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=55-1087), [mobile 55:1126](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=55-1126). Desktop and mobile screenshots checked; seven core foreground/background pairs meet 4.5:1; keyboard tab focus and no page overflow verified.
- Build/lint, 19 Vitest, 42 local Playwright regression plus 2 new shell/contrast cases, 12 real BrowserStack cases (Windows 11 Chrome 151, Galaxy S24 Android 14) passed; build 6ef1a4fde26b4051e0985e2bdca0ba8f33652728. Synthetic fixtures only.

## Reviewed Wix conflict resolution (2026-12-09)
- Wix remains authoritative. Parent title, description and visibility adoption requires fresh exact Wix readback; correction uses the same reviewed durable catalog-edit outbox, with explicit confirmation and version checks. Legacy direct Wix write and variant-to-parent paths are blocked. Unknown results can be reconciled read-only; conflicts resolve only on verified readback.
- Figma desktop 56:1117 / mobile 56:1140; mobile comparison stacks both source values without horizontal scrolling. Local screenshots inspected. 88 Python regressions, 2 local Playwright and 2 BrowserStack Windows 11 Chrome / real Galaxy S24 Android 14 passed (build 0b79237379666ca393f69adb4066e8f6c1a42639). Synthetic fixtures only.

## Existing sevDesk accounting assignment (2026-12-09)
- Already mapped legacy variants now expose a read-only candidate only when exact Wix SKU, Part, tenant, EUR gross price and complete existing accounting values are confirmed. Explicit acknowledgement binds the exact tax/category/unit/receipt-text snapshot locally, verifies category and unit inventory, re-reads the source and records an audit. No Part update in this approval. Subsequent discrepancies use the separate reviewed projection; automatic accounting corrections remain blocked.
- Figma [desktop 57:1123](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=57-1123), [mobile 57:1151](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=57-1151). Both responsive rendered screenshots checked. 18 Python/API tests, Ruff/mypy, build/lint, 19 Vitest, 2 local Playwright and 2 real BrowserStack (Windows 11 Chrome 151 and Galaxy S24 Android 14) passed; build eb44df39d19eab1957aae75e0f1044da30efdafd. No productive provider writes.


## Hidden additional digital variant (2026-12-09)
- Wix [V3 Update Product](https://dev.wix.com/docs/api-reference/business-solutions/stores/catalog-v3/products-v3/update-product) and [Options and Variants](https://dev.wix.com/docs/api-reference/business-solutions/stores/catalog-v3/about-product-options-and-variants) establish per-variant digital file and visibility. V3 addition now creates a hidden, file-less variant only, with no physical weight or internal stock tracking. Parent visibility, existing variant IDs, prices, file IDs and other writable fields are preserved. Missing visible sibling file identity blocks the operation; remote ambiguity reconciles exact stored matrix without repetition. V1 remains read-only for structural operations. File assignment, inventory and publication remain separate, and file assignment requires hidden parent and target. No productive writes.
- Figma [desktop 58:1123](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=58-1123), [mobile 58:1153](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=58-1153). Wizard explains hidden creation and separate private PDF; job status links to LAYOUT when the private PDF remains unconfirmed. Both local screenshots inspected. 6 local Playwright and 2 BrowserStack Windows 11 Chrome 151 / Galaxy S24 Android 14 passed, build 786d81301f4029333b5903a6f900ceda6c61b1a2. Build/lint and focused mypy/Ruff passed.

- Final Python regression: 125 tests covering onboarding, variant matrix, Wix editor, private upload and provider client passed.


## Live catalog and consolidated regression (2026-12-09)
- Direct authorized Wix OAuth read-only: 409 parents / 464 variants, 13 hidden, 8 duplicate SKU groups / 3 missing SKU, 12 zero prices; consistent composite identities and per-parent counts. V3 actual shop. No writes. Railway API and inventory worker previously deployed 9644e18b; public health matched, anonymous API rejected.
- Separate worker image and DB-only outbox preflight, verified with isolated SQLite and real CLI control flow. Full operating and rollback checklist in `docs/product_workflow/WIX_KATALOG_BETRIEBSABNAHME.md`; service setup and productive activation remain manual.
- Broad Python 1256 passed, additional worker suite 3 passed, 158 native Qt at 125% after fixing post-style address-height regression, 19 Vitest, 50 local Playwright, lint/build. No production test mutations.


## Channel navigation and acceptance evidence (2026-12-09)
- Shared Wix editor/overview, freshly verified visible storefront, and honest sevDesk login + SKU/Part-ID fallback in channel tab and durable onboarding results. Actual public Wix product URL Scent of Summer was read via authorized OAuth and verified HTTP 200 with title. No productive authentication or writes. Figma 59:1123/59:1145; rendered desktop/mobile inspected. 81 Python, 19 Vitest, 10 local Playwright, lint/build, Ruff/mypy.
- K01–K14 concrete evidence and remaining manual gaps entered into WIX_KATALOG_ABNAHME.yaml, all test paths validated; K03 confirmed absence vs historical internal inventory still requires dedicated code distinction.

- Final BrowserStack rerun: 4/4 passed on Windows 11 Chrome 151 and Galaxy S24 Android 14, build 84bf3979c8fbf028ad709e861f1869eda318310c. First 3/4 run had fixture bundle replaced during execution; rerun used unchanged built bundle.


## Historical Wix catalog scope (2026-12-09)
- Confirmed parent/variant absence is separated from transient error and missing mapping, using existing status storage plus audit; no local data removal. Parent absence propagates atomically to exact sibling mappings, reappearance restores same identities after fresh read. Separate historical list/export; no marketing ZIP or removed-variant stock projection. Figma 60:1123/60:1139, screenshots inspected and internal activity labels clarified. Build/lint, 19 Vitest, 6 local Playwright.

- Final regression: 187 Python/API tests including stock projection, readiness, snapshot, catalog scope and export; Ruff/mypy. 2 BrowserStack Windows 11 Chrome 151 and Galaxy S24 Android 14 passed, build 525586b88e70161727cd1007dd0b1950050e3414.

## Additive variant reconciliation (2026-12-09)
- Existing Wix parents can receive newly discovered variants without replacing local parent, IDs, prices, stock or text baseline. Exact ID/SKU, pending edit, collision and legacy default checks. UI preflight plus atomic import, single or bulk. Figma 61:1123 / 61:1143; screenshots reviewed. 34 Python/API, 6 local Playwright, 2 BrowserStack Windows 11/Android 14 (6bc129f6082bf70132ee4cc55576311b85d6c2fc), Ruff/build. No productive mutations.

## Final implementation acceptance (2026-12-09)
- Tested functional SHA 1577f5e0; Railway API and inventory worker both SUCCESS, public health exact SHA, app 200 and unauthenticated products 401. No catalog-worker or productive enablement. Figma inventory 27 variables / 67 components and sets / 572 instances.
- 1196 targeted broad Python, 194 relevant native Qt at 125% with screenshots, 19 Vitest, 54 Playwright, build/lint. Final typing corrections: 56 Python, mypy/Ruff. All-UI 433-test exploratory run stopped after failures; first reproduced baseline-stale finance QSettings fixture; other failures unclassified. Not reported as green. See consolidated WIX_KATALOG_ABSCHLUSS.md and manual WIX_KATALOG_BETRIEBSABNAHME.md.

## Authorized operational acceptance follow-up
- Full UI suite 433/433 at 125% DPI; fixed stale mock and isolated actual Qt process shutdown by running marked lifecycle tests last. PostgreSQL DPAPI backup, local restore and migration rehearsal passed, production Alembic 040 confirmed. Read-only snapshot indexed 409, zero errors; 10 eligible Wix parents imported locally. Tenant and Stk unit verified read-only. Separate catalog worker provisioned in read-only mode, deployment pending. No destructive cleanup or provider writes.

- Live acceptance found V3 requires digitalFile already on create; corrected file-first onboarding with explicit variant-bound private source and durable upload claim, Figma 62 + real screenshots, 132 Python, 8 local Playwright, 19 Vitest, BrowserStack 2/2. 33 reviewed Playalong mappings added atomically, exact ordered title and one-to-one SKU/variant; 41 regression tests.

- Real isolated Wix EDU physical and digital create/variant/private-file tests confirmed; sevDesk inactive synthetic article create/update with protected fields unchanged confirmed; OpenAI and R2 live synthetic tests passed. Graph invalid_client AADSTS7000215, Gemini key absent. Reviewed provider writes enabled; auto-correct and asset rendering remain off. Local CSV review exported. 105 exact triple sevDesk candidates dry-run, mapping helper tested (31 Python).

- 105/105 exact three-way sevDesk mappings locally linked and real scan 105 checked / 121 differences / zero errors. 56/56 final local Playwright. Authenticated worker online --apply, same SHA as API. Live XLSX preview/download parsed 222 rows. Actual local private bookman/deneane and background found, 1/2/3-line profiles rendered and underline fixed; TUS actual vendor 3520-char token required updated bounded length.

- 2026-12-10: API and catalog worker SUCCESS on 845d975a; actual private 12,584,152-byte TUS PDF upload and exact READY descriptor passed on isolated EDU shop. Second DPAPI backup after acceptance, round-trip verified; field-difference CSV exported (103 texts/8 names/10 gross prices). Remaining blockers are business decisions, Graph/Gemini access and physical device/buyer acceptance.
