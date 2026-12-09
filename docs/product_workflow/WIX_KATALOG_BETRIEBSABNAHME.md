# Product Hub — gemeinsame Betriebsabnahme

Stand 09.12.2026. Diese Checkliste ist keine Freigabe für produktive Änderungen.
Der Katalog ist Wix-geführt; Lager, Belege und Druck bleiben im bisherigen Vertrag.

## 1. Nachgewiesener Iststand (nur lesend)

- Wix OAuth Site-Kontext: XeisWorks, `https://www.xeisworks.at/`, veröffentlicht, EUR, **Catalog V3**. Nicht EDU Test oder Händlerportal.
- Direkte V3 Query-Produkte: 409 Eltern auf 5 Seiten, 269 physisch und 140 digital, 396 sichtbar und 13 verborgen. Separate Hidden-Query ergibt dieselben 13 Eltern. V3 Query-Varianten: 464 eindeutige zusammengesetzte Identitäten, null abweichende Variantenanzahlen pro Elternprodukt, null verwaiste Eltern. 3 Varianten ohne SKU, 8 Gruppen mehrfach verwendeter SKU, 12 Nullpreise, keine fehlenden Preise und keine fremde Währung. 140 digitale Varianten mit Datei-ID; keine eindeutige Aussage über Downloadbarkeit oder Zugriffsrechte. Keine Datei-ID, private URL, Kunden- oder Belegdaten gespeichert. Drei Detailproben (physisch mit drei Varianten, digital, verborgen) lieferten Revision, korrekte Identität, Variantenzahl, Texte und Kategorien; bei zwei Proben Medien vorhanden. Direkter Lesezugriff via OAuth ist belegt, die identische Railway-API-Key-Berechtigung noch nicht.
- Railway OAuth: Projekt XW-Office, Umgebung production. XW-Product-Hub und xw-inventory-worker SUCCESS auf `9644e18b96ffb4019824e7bdb3dd705fece72611`. Öffentliches `/health` meldete denselben SHA, `/app/` HTTP 200, anonymes `/api/v1/products` HTTP 401. Zwei PostgreSQL-Services vorhanden; welcher DB-Verweis tatsächlich zum Hub gehört, muss vor Worker-Freigabe verifiziert werden. Kein eigener Katalogworker vorhanden. Keine Registry-/Servicekonfiguration oder Providerdaten verändert.
- Doppler `xw-office-desktop/dev` enthält BrowserStack-Zugänge, keine für diese produktive Abnahme nutzbaren Provider-/DB-/Bootstrap-Zugänge. Railway-Variablennamenprüfung zeigte fehlende neue Schalter, Gemini- und sevDesk-Zuordnungsparameter. Geheimnisse werden ausschließlich in autorisierter Secret-Verwaltung hinterlegt, niemals im Repo, Screenshots oder Logs.

Quellen: [Wix Query Products](https://dev.wix.com/docs/api-reference/business-solutions/stores/catalog-v3/products-v3/query-products), [Query Variants](https://dev.wix.com/docs/api-reference/business-solutions/stores/catalog-v3/read-only-variants-v3/query-variants), [Get Product](https://dev.wix.com/docs/api-reference/business-solutions/stores/catalog-v3/products-v3/get-product).

## 2. Vorbereitete Worker-Betriebsdefinition

`Dockerfile.catalog-worker` enthält dieselben Python-Laufzeitabhängigkeiten wie das API-Image, aber keinen Web-Build oder öffentlichen Port. Default-CMD ist **provider-lesend**. Für neue Railway-Services kein neues veraltetes Config-as-Code-TOML: Railway hat die Altform abgekündigt. [Build-Konfiguration](https://docs.railway.com/builds/dockerfiles), [Start Command](https://docs.railway.com/deployments/start-command), [Config-as-Code-Hinweis](https://docs.railway.com/config-as-code).

Nach Freigabe:
1. Backup des tatsächlichen Hub-DB-Services und Restore-Test in separater DB. Alembic-Head und bestehende Revision abgleichen. Kein Downgrade, keine produktive Seed-Routine. Zwei PostgreSQL-Services nicht verwechseln.
2. Separater Service `xw-catalog-worker` aus demselben Repo/Branch `main`, eine Replik, `RAILWAY_DOCKERFILE_PATH=Dockerfile.catalog-worker`; kein öffentlicher Domain-/HTTP-Healthcheck. Start-Command zunächst `python -m xw_office.services.product_hub.catalog_worker_cli` (kein `--apply`), Restart `ON_FAILURE`. Bestehende API- und Inventory-Services nicht ersetzen. Keine Migrationen aus dem Worker parallel zum API-Start.
3. `DATABASE_URL` als Railway-Referenz auf exakt dieselbe Hub-DB wie die API; keine Kopie im Repo. Autorisierte Wix-/sevDesk-Connectivity und später Graph/R2 ausschließlich als Secret-Referenzen. Die Web-API behält ihren Bootstrap-Token; der Worker benötigt diesen nicht. Worker-Log enthält aggregierte Zykluscounts, nicht Nutzdaten.
4. Vor regulärem Start: in autorisierter Laufzeit `python -m xw_office.services.product_hub.catalog_worker_cli --audit-outbox` ausführen. Nur DB-SELECT, keine Provider-Verbindung. Klassifiziert `reviewed_wix`, `reviewed_sevdesk`, `onboarding`, `asset_render`, `legacy_compare_only`, `legacy_requires_new_review`, `other_not_catalog` mit `due`, `deferred`, `claimed`, `exhausted`, `settled`. Alte generische Ereignisse sind Vergleich, nicht Write; alte Konfliktanträge benötigen neue Prüfung. Kein Löschen oder pauschales Wiederholen. Eine Übernahme in den neuen Pfad ist eine explizite neue Freigabe, nicht ein Requeue alter Payloads.
5. Optional einmalige **provider-lesende** Probe: `python -m xw_office.services.product_hub.catalog_worker_cli --once`. Diese aktualisiert lokale Snapshots/Konflikte (nicht DB-read-only!). Erst nach Backup-/Importfreigabe. Danach dauerhaften Dienst starten. Authentifizierte Dashboard-Operations-Karte: Build-SHA, DB-Revision, Heartbeat online und erfolgreich, API-/Worker-SHA gleich. `--once` setzt absichtlich keinen Dauerworker-Heartbeat.

## 3. Freigaben getrennt, kein globaler Doppelwrite

| Freigabe | Prüfung vor Aktivierung | Parameter (API und Worker konsistent) |
|---|---|---|
| Hub-Entwürfe/Metadaten | Authentifizierter Zugriff, lokale Versionierung, Rollen | `XW_PRODUCT_HUB_EDIT_ENABLED`, `XW_PRODUCT_HUB_CONFLICT_WIZARD_ENABLED`, `XW_PRODUCT_HUB_CONFLICT_SCAN_ENABLED` |
| Lesemodell | Wix Site-ID, Hidden-Rechte, 409/464 als zeitgebundener Vergleich, vollständige Scanabdeckung | `XW_PRODUCT_HUB_CATALOG_READ_ENABLED`, `WIX_API_KEY`, `WIX_SITE_ID` |
| Geprüfte Wix-Aufträge | V3-Testparent verborgen; Revision vor/nach; Titel, Galerie, Variantenpreise, Medien; Timeout ohne Wiederholung | `XW_PRODUCT_HUB_SYNC_PUSH_ENABLED=true`; Worker-Start zusätzlich `--apply` |
| sevDesk-Projektion | Mandant, Kategorien und Einheit anhand vorhandener Parts; Brutto-EUR/Steuersatz und Belegtext prüfen; Bestand, Einkaufspreis und Belege unverändert | `SEVDESK_API_TOKEN`, `XW_PRODUCT_HUB_SEVDESK_TENANT_ID`, `XW_PRODUCT_HUB_SEVDESK_UNITY_ID`, `XW_PRODUCT_HUB_SEVDESK_PROJECTION_ENABLED`, `XW_PRODUCT_HUB_SEVDESK_GROSS_PRICE_VERIFIED`, `XW_PRODUCT_HUB_SEVDESK_RECEIPT_TEXT_VERIFIED` |
| Anlagejobs | Digital und physisch getrennt; eigener Part je eindeutiger SKU; Jobstatus über Geräte; private Datei separat | `XW_PRODUCT_HUB_ONBOARDING_ENABLED=true` zusätzlich zu beiden Provider-Freigaben |
| Automatische sevDesk-Korrektur | Erst lokale Zuordnungen einzeln prüfen; keine Steuer/Einheits/Kategorie-Autokorrektur; zweiter Lauf null Writes | `XW_PRODUCT_HUB_SEVDESK_AUTO_CORRECT=true`, Worker `--apply --auto-correct` |
| Asset-Rendering | Private Graph/R2-Berechtigung, kommerzielle Fonts lokal erkannt, Coverreferenz kalibriert | `MS_GRAPH_CLIENT_ID`, `MS_GRAPH_CLIENT_SECRET`, `MS_GRAPH_TENANT_ID`, `XW_ONEDRIVE_ROOT`, `XW_R2_ACCESS_KEY_ID`, `XW_R2_SECRET_ACCESS_KEY`, `XW_R2_ACCOUNT_ID`, `XW_R2_BUCKET`, `XW_PRODUCT_HUB_ASSET_WORKER_ENABLED=true`, Worker `--apply --render-assets` |
| KI | Testentwurf ohne Datenänderung, kein PDF-Upload, keine erfundenen Musikdaten | `OPENAI_API_KEY`, `GEMINI_API_KEY` |

Die jeweils nicht freigegebenen Schalter bleiben false bzw. ungesetzt. Ein vorhandener Schlüssel allein ist keine Freigabe. Produktiv keine synthetischen Testartikel ohne ausdrückliche Freigabe; isolierter Testmandant zuerst. API und Worker mit zuständigen Gate-Variablen konsistent halten. Worker verarbeitet nur registrierte neue Ereignistypen. Webprozess kann gezielte geprüfte Aufträge bearbeiten; globale Altereignisse führen keine Provider-Writes aus.

## 4. Einmalige gemeinsame manuelle Abnahme

- Bestandsvorschau auf produktivem Hub: Zuordnungen der 8 SKU-Duplikatgruppen und 3 SKU-losen Varianten fachlich klären. Keine automatische Umbuchung, Umbenennung, Löschung oder Zusammenführung. Unmapped sevDesk-Prüfliste inkl. unbekannter Historie exportieren und jede Bereinigung separat entscheiden.
- Isolierte realistische Testartikel (Cabernet zwei Besetzungen sowie zwei digitale Ausgaben): Anlage verborgen, getrennte SKU/Preise/Cover, Revision/Readback, private PDF/TUS und echter autorisierter Käuferdownload. Kein Live-Kauf, echte Rechnung, Versand oder Zahlung im automatischen Test. Wix-/sevDesk-Editorlink mit echter ID im berechtigten Browser prüfen.
- LAYOUT: echte Book Antiqua/Deneane und Hintergrundvorlage privat bereitstellen; 1/2/3 Titelzeilen visuell gegen Cabernet-Referenz kalibrieren; JPG/Vorschau vergleichen. Private Quelle, Deckblatt, Cover, Beispielseiten und Verkaufsdatei getrennt prüfen. Echte Windows-Profile und Druckpfade jeweils im No-Print-Preview abnehmen; physischen Druck nur bewusst auslösen.
- Büro-PC aus, WebUI am Android-Gerät öffnen, Entwurf beginnen, Browser schließen/neu öffnen, im Büro-PC und anderem Profil wieder aufrufen, Status und dieselbe UUID kontrollieren. Android-Dateisystemdownload manuell prüfen; BrowserStack verifiziert Browser-Klick/Blob, nicht Betriebssystem-Dateiablage. Authentifizierte Operations-Karte kontrollieren.
- Nach Backup/Freigabe einen vollständigen Snapshot/gezielten Import ausführen, letzte bestätigte Werte auch bei Netzstörung erhalten. Den neuen Master-Modus erst umstellen, wenn Altzuordnungen, Graph/R2, Providerrechte und Worker-Restart bestätigt sind. Lager-Cutover separat.

## 5. Rückfall

Neue Jobs zunächst nicht annehmen: betroffene Gates in API **und** Worker abschalten, `--apply`, `--auto-correct` und/oder `--render-assets` entfernen. Neue Provider-Writes stoppen; offene Claims als `needs_review` behandeln und nur lesend abgleichen. Worker auf lesenden Modus oder aus (Heartbeat zeigt fehlend/veraltet); Inventory-Worker bleibt unverändert. Keine alten Writer einschalten, keine Outbox löschen, keine neuen Produkte oder Datenbanktabellen automatisch zurückrollen. Vorherigen geprüften API-Code nur nach Prüfung der additiven DB-Migrationen zurückrollen; Restore in isolierter DB zuerst testen. Den genauen letzten bestätigten SHA und die verbleibenden Auftragscounts dokumentieren.

Navigation: öffentliche Wix-URL für Scent of Summer wurde tatsächlich per OAuth gelesen und mit HTTP 200/Titel verifiziert. Das ist kein Nachweis für einen berechtigten Dashboard-Editor. Die neue Hub-Kanalnavigation bietet Wix-Editor/Übersicht nach GUID-Prüfung, Live-Shop-Link nach Sichtbarkeitsreadback und sevDesk Login/SKU-Fallback. Direkte sevDesk-Part-URL bleibt unbestätigt und wird nicht geraten.


**Freigegebene Betriebsabnahme 09.–10.12.2026:** Aktuelle tatsächlich durchgeführte Schritte sowie noch nicht freigabefähige Datenkonflikte und externe Zugangshindernisse siehe [Abschlussbericht](WIX_KATALOG_ABSCHLUSS.md#nachtrag-freigegebene-desktop--und-betriebsabnahme). Die ursprüngliche Checkliste bleibt der Rückfall- und Nachweisvertrag.
