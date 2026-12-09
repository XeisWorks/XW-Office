# Product Hub – Abschluss und gemeinsame Abnahme

Stand: 09.12.2026. Geprüfter Funktionsstand: `1577f5e084882b2851b3cd3f5709b3ade19f11f1` (main). Dieser Bericht bewertet die Implementierung getrennt von der noch nicht autorisierten produktiven Umschaltung.

## Ergebnis aus Sicht des Musikverlags

Ein Produkt wird einmal als Werk mit verkaufbaren Varianten bearbeitet. Der Hub speichert Entwürfe, Zusatzdaten, Produktionsbeziehungen und Freigaben; Wix bleibt verbindlich für bestätigte Shopfelder. Die bestätigte Kopie ist auch bei einem Provider-Ausfall nutzbar. sevDesk erhält nur freigegebene Artikelstammdaten; Lager, Rechnungen, Gutschriften und Druck werden nicht durch den Katalogwriter ersetzt.

| Arbeitsablauf | Implementierung und überprüfbare Abnahme |
|---|---|
| Katalog übernehmen | Strikter, Hidden-inkludierender Wix-Index; atomare Elternimporte und nachträgliche Variantenübernahme; SKU-lose Identitäten; Kollisionen, historische Produkte und interne Bestände getrennt. K01–K03. |
| Werk anlegen | Dauerhafter Entwurf mit Vorlagen/Kopie, Variantenauswahl und Preisen, Wix-first-Auftrag, Readback, Wiedereinstieg und kontrollierter Retry. K04, K07. |
| Werk bearbeiten | Geprüfte Wix-Revision, exakte Matrix, Preise, Gewicht, Sichtbarkeit, Marke, Kategorie, Infobereiche und Medien; getrennte private Verkaufsdatei und öffentlicher Shop. K05/K06. |
| Redaktion und KI | OpenAI oder Gemini, überprüfbare Fakten und offene Angaben, editierbarer Entwurf, explizite Übernahme; Konflikt-Wizard mit Basis/Wix/Entwurf und dauerhaftem Auftrag. K06/K10. |
| sevDesk | Zielmandant, SKU/Part-ID, Steuerbasis und Artikeltext prüfen; Vorschau, Korrektur und Readback; Nutzungshistorie und Prüfliste für nicht benötigte Artikel. Kein unbewiesenes Löschen. K08/K09. |
| LAYOUT | Produktbezogene Auswahl privater OneDrive-Quellen, Deckblatt, Cover und Beispielseiten; dauerhafte Renderaufträge, Vorschau und getrennte Freigaben. K11. |
| Export | Konfigurierbare Auswahl, Spalten und Reihenfolge, Preisbasis, Vorschau, CSV/XLSX/JSON, gespeicherte Profile und freigegebene Marketing-ZIP. K12. |
| Alltag und Betrieb | Gemeinsame WebUI/Windows-Launcher mit SKU-Suche und Deep-Link; native Druckfunktionen beibehalten; serverseitige Worker-, Konfigurations- und Revisionsanzeige. K13/K14. |

Die detaillierte Zuordnung der K01–K14-Nachweise steht in [WIX_KATALOG_ABNAHME.yaml](WIX_KATALOG_ABNAHME.yaml). Architekturentscheidungen und Abweichungen sind in [WIX_KATALOG_PLAN.md](WIX_KATALOG_PLAN.md) dokumentiert. Die [Task-Queue](../../markdowns/unifying%20product%20flow/TASK_QUEUE.yaml) bleibt der einzige Aufgabenbestand; [PROGRESS.md](../../markdowns/unifying%20product%20flow/PROGRESS.md) dokumentiert die einzelnen Testläufe.

## Zusätzlicher Nutzen und kritische Bewertung

- Statt Doppelpflege: eine verifizierte Katalogidentität pro Wix-Eltern-/Variantenpaar; neue Geschwister brauchen kein zweites Werk. Historische Referenzen bleiben erhalten.
- Statt unkontrollierter Wiederholungen: dauerhaft gespeicherte Aufträge mit Review, Readback und Fehlerstatus. Unklarer Remoteausgang verlangt Prüfung vor einem erneuten Schreibversuch.
- Statt Vermischung von Verkaufs-PDF, Druckmaster und Werbung: unterschiedliche Rollen und Freigaben; private Daten sind aus Marketingexporten ausgeschlossen.
- Statt pauschaler Bereinigung: nachvollziehbare Nutzungsabdeckung und konkrete Artikelentscheidungen; historische Belege und keine falsche Sicherheit bei unvollständigen Daten.
- Statt lokaler Pflege auf mehreren PCs: gleiche Produkt-UUIDs, geräteübergreifende Entwürfe und Exportprofile. Windows-Druck bleibt bewusst nativ, WebUI für redaktionelle und katalogbezogene Arbeit.
- Verbleibende ergonomische Kompromisse: getrennte Freigaben sind bei digitalem Verkauf, öffentlichen Medien und Buchhaltung bewusst zusätzliche Schritte; nicht jede externe Zuordnung oder API-Einschränkung lässt sich seriös automatisieren. Bei einem kleinen Bildschirm stehen Aktionen untereinander. Eine fehlende direkte sevDesk-Part-URL wird nicht geraten; die UI bietet belegten Einstieg und kopierbare Identität.

## Figma und gerenderter Stand

[Product Hub – Figma-Designsystem und Entwürfe](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo). Graphite Brass, konsistente semantische Farbvariablen, Roboto, sichtbarer Tastaturfokus und responsive Karten/Tabellen. Die featurebezogenen Desktop-/Mobil-Frames sind mit den jeweiligen Implementierungsabschnitten verlinkt. Beispiele:

- [Betriebsstatus Desktop](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=54-1085) / [Mobil](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=54-1134)
- [Variantenübernahme Desktop](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=61-1123) / [Mobil](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=61-1143)
- [Private Digitaldatei Desktop](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=52-1079) / [Mobil](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=52-1099)

Der abschließende Figma-Lesezugriff bestätigt 27 lokale Variablen, 67 Komponenten/Komponentensätze und 572 Instanzen im gemeinsamen Desktop-/Web-Designfile. Die visuelle Iteration erfolgte anhand gerenderter Windows-/Android-Ansichten und nativer Qt-Screenshots. Die Screenshot-Ausgaben der Playwright-Suite verwenden ausschließlich synthetische Daten.

## Aktueller Betriebsnachweis (lesend)

Railway bestätigt API und Inventory-Worker am 09.12.2026 als SUCCESS mit demselben Code-SHA `1577f5e0`. `https://products.xeisworks.at/health` liefert ok und denselben vollständigen SHA; `/app/` 200, anonyme Produkt-API 401. Kein eigener Katalogworker vorhanden, keine Produktivkonfiguration geändert.

Wix OAuth bestätigte 409 Eltern (396 sichtbar, 13 verborgen), 464 Varianten, davon 3 ohne SKU, 8 SKU-Duplikatgruppen und 12 Nullpreise. V3/EUR. Dies ist der zeitgebundene lesende Nachweis des Shops, weder Importnachweis der Hub-DB noch Freigabe eines produktiven Schreibvertrags.

## Tests und Freigabe

- Aktueller vollständiger WebUI-Lauf: 54 Playwright-Fälle (27 Windows-Chromium, 27 Android-Emulation), 19 Vitest, Lint und Build erfolgreich.
- Letzter zusätzlicher BrowserStack-Lauf: Variantenübernahme 2/2, Windows 11 Chrome 151 und echtes Galaxy S24 Android 14, Build `6bc129f6082bf70132ee4cc55576311b85d6c2fc`. Die früheren funktionsbezogenen Cloud-Läufe sind in PROGRESS.md dokumentiert.
- 1196 Python-/API-Tests in 180 s bestanden (Product Hub, Wix, sevDesk, Lager, Druck, Rechnungen/Gutschriften und einschlägige Export-/Layout-/KI-Dienste). Ein bekannter Starlette/httpx-Deprecation-Hinweis. Nach abschließender Typkorrektur weitere 56 Import-/Snapshot-/Konflikt-Tests; Ruff und mypy ohne Befund.
- 194 gezielte native Windows-/pytest-qt-Tests bei 125 % DPI bestanden: Product-Hub-Launcher, gemeinsamer Desktop-Standard, Cover, Beispielseiten, Druckzentrum, Inventur und Lagerwarnungen, Sendungen, offene Drucke, Rechnungen, Rückerstattung, unveröffentlichte Titel und Preflight. Beide Launcher-Screenshots bei 125 % (kompakt mit Scrollbar, normal mit vollständigem Langtitel) kontrolliert.
- Einschränkung der Gesamt-Desktop-Suite: ein zusätzlicher Lauf über alle 433 UI-Tests wurde nach mehreren Fehlern abgebrochen und wird nicht als bestanden ausgewiesen. Der erste Fehler wurde einzeln reproduziert: test_desktop_phase3.py::test_phase3_finance_workspaces patcht ein nicht mehr vorhandenes QSettings-Attribut in der Ausgabenprüfung. Genau dieser veraltete Patch und das fehlende Attribut waren bereits im Ausgangscommit 3ee70fe7 vorhanden. Die übrigen Fehler des abgebrochenen Laufs sind nicht einzeln klassifiziert; deshalb gilt nur der ausdrücklich genannte zielgerichtete grüne Lauf als Produktworkflow-Nachweis. Kein Finanz-/Bankcode als Nebenwirkung geändert.

## Gemeinsame Freigabesitzung

Die genaue Reihenfolge, Parameter, Zuständigkeiten, Rückfallregeln und Testfälle stehen in [WIX_KATALOG_BETRIEBSABNAHME.md](WIX_KATALOG_BETRIEBSABNAHME.md). Die wesentlichen Entscheidungen sind:

1. Produktiven DB-Service identifizieren; Backup und isolierten Restore bestätigen; Alt-Outbox lesen und Zuordnungs-/Katalogvorschau prüfen.
2. Acht Duplikatgruppen, drei SKU-lose Varianten, interne Altbestände und sevDesk-Kandidaten bewusst entscheiden. Keine pauschale Löschung.
3. Separaten Katalogworker mit demselben bestätigten DB-Verweis zunächst lesend bereitstellen; API-/Worker-Gates und Provider-/Mandantenrechte prüfen. Erst danach geprüfte Einzelwrites, dann gegebenenfalls automatische Korrektur.
4. Isolierte reale Wix-/sevDesk-Testprodukte (physisch und digital) inklusive Privatdatei und autorisiertem Käuferdownload, angemessenem Steuer-/Artikelvertrag, Wiederanlauf und echten Editorlinks abnehmen.
5. Private OneDrive/R2-Berechtigungen, echte Fonts, Cabernet-Coverreferenz, drei Windows-Profile und No-Print-Preview; Büro-PC-aus und echtes Android-Dateisystem prüfen. OpenAI und Gemini mit freigegebenen Testdaten verifizieren.
6. Erst nach den vorherigen Punkten den produktiven Katalogimport und die Master-Umschaltung in der vereinbarten Reihenfolge freigeben; Lager-Cutover separat. Geprüfte Rollback-Schritte verwenden.

Die Arbeiten am Programmsystem berechtigen nicht zum produktiven Bereinigen, Löschen, Verkaufen, Drucken oder Ändern der Providerkonfiguration. Die Freigabe dieser Schritte bleibt ausdrücklich beim Anwender.


## Nachtrag: freigegebene Desktop- und Betriebsabnahme

- Vollständiger nativer Testlauf: **433/433 bei 125 % DPI**, 128,61 s. Der veraltete Ausgaben-QSettings-Testpatch wurde entfernt; echte QApplication-Exit-Tests laufen zuletzt, damit sie die folgenden verschachtelten Qt-Ereignisschleifen nicht beenden. Keine Produktions-UI- oder Finanzlogik geändert. Ruff bestanden.
- Autorisierter Railway-CLI-Vergleich ohne Ausgabe von Zugangsdaten: API und Inventory-Worker nutzen exakt dieselbe Datenbank wie Service `Postgres` (nicht `XW-Office`). Railway Hobby unterstützt keine manuelle Volume-Sicherung. Alternative: konsistenter PostgreSQL-18.6-Custom-Dump via SSH, 4.238.595 Bytes, lokal im Windows-Benutzerkontext DPAPI-verschlüsselt, SHA-256 `ed158f566a1ced00c5961dd776b5e63993fedf4963140611cd9c3206be5c21cd`. Kein Klartextdump im Repository, kein Transfer an Dritttool. Isolierter lokaler PostgreSQL-18.6-Restore erfolgreich: Revision 038, 915 Produkte/915 Varianten/266 Zuordnungen. Separater Restore und Upgrade 039/040 erfolgreich, identische Counts.
- Produktive Migration über die API-Laufzeit erfolgreich: `040_draft_submission (head)`. Outbox-Audit: 432 fällige Ereignisse außerhalb des Katalogworkers, keine neuen katalogbezogenen Altaufträge. Keine alten Ereignisse gelöscht oder wiederholt.
- Produktiver provider-lesender Einmallauf erfolgreich: 409 Wix-Eltern indexiert, 263 Details, 0 Fehler; 3 bestätigte Katalogentfälle, 385 Felder übernommen, 195 Medien neu, 757 aktualisiert, 8 doppelte Wix-SKU-Gruppen. Die lokale Katalogkopie und Konflikte wurden aktualisiert, nicht Wix selbst.
- Katalog-Abgleich via authentifizierter API: 264 offene Eltern, 318 Varianten; 10 eindeutig importierbare Eltern gewählt und 10/10 erfolgreich übernommen. 925 lokale Produkte/926 Varianten, 274 Wix-Elternzuordnungen/13 Varianten-Mappings. Mehrdeutige Positionen bleiben zur Prüfung; kein Duplikat durch blinden Neuimport.
- sevDesk: vollständige lesende Inventur von 533 Parts im selben Mandanten, 516 mit Einheit Stk, 15 pauschal, 2 Std. 530 von 533 Brutto-/Netto-/Steuerwerten mathematisch konsistent (2 Cent Toleranz); 3 Abweichungen. Tenant/Einheit Stk konfiguriert; globaler Brutto- und Belegtext-Schreibvertrag bewusst noch nicht freigegeben.
- Separater Railway-Katalogservice angelegt, exakt dieselbe DB per Referenz, Provider-Secrets ausschließlich als Service-Referenzen, Branch main, eigenes Worker-Dockerfile, eine Replik, ausschließlich provider-lesend. Deployment-/Heartbeat-Prüfung folgt. Keine aktive Provider-Schreibautomatik und kein Lager-Cutover.


### Weitere produktive Abnahme am 10.12.2026

- 33 zusätzliche bestehende Playalong-Produkte eindeutig über globale SKU, identische geordnete Titelbestandteile (ausschließlich Marker Playalongs versetzt), Werknummer, Instrument, V3-Detail, Eltern-/Variantenidentität und lokalen Einzelvariantentyp verbunden. Beide Mappings atomar, keine externen Writes. 41 Python-Regressionsfälle.
- Reale separate Site XeisWorks EDU Test, neues synthetisches verborgenes physisches Produkt erfolgreich erstellt und Titel/Revision sowie zwei Varianten mit 12,34 und 21,45 EUR bestätigt; Elternprodukt verborgen, zweite Variante intern sichtbar wie vorgesehen. Digitale Neuanlage ohne Datei vom realen V3-Provider abgelehnt; korrigierter File-first-Workflow als dauerhafter Auftrag mit expliziter privater SALES_PDF. Synthetische private Test-PDF hochgeladen, READY/privat/Größe bestätigt. Nach Deployment beide digitalen Varianten mit getrennten bestätigten privaten Dateien und Preisen im EDU-Testshop erfolgreich angelegt, beide verborgen. Kein öffentlicher Verkauf oder Kauf ausgelöst. Die isolierten Testobjekte verbleiben eindeutig benannt verborgen.
- 132 Python/API/Worker, 8 lokale Playwright, 19 Vitest, Build/Lint/mypy/Ruff, BrowserStack 2/2 Windows 11 und Galaxy S24 Android 14 (Build e5a06f10416c865d9f7f2f53c0ad72f290158e07); Figma 62, Desktop-/Mobilscreens geprüft. Der digitale Anlageauftrag verlangt die Verkaufsdatei vor der tatsächlichen Wix-Anlage. Keine ungeprüfte Wiederholung bei unbekanntem Uploadausgang.
- Reales sevDesk-API-Testobjekt mit eindeutig synthetischer SKU, inaktiv (Status 50), ohne Bestand: Anlage, Brutto-EUR, Steuer, Einheit, Standard-Kategorie, Text und anschließende Feldkorrektur mit Readback bestanden. Geschützte Felder unverändert; keine Belege, Zahlung oder Lagerbewegung. Testartikel bleibt inaktiv. 105 eindeutige Dreifach-Matching-Kandidaten (Wix, Hub, sevDesk) im Preview; sichere lokale Zuordnung wird getrennt ausgeführt.
- Private R2-Testdatei (nur synthetischer Inhalt) erfolgreich geschrieben/gelesen und exakt eigenes Testobjekt entfernt. Reale OpenAI-Schemaantwort (gpt-4.1-mini) für rein synthetischen Entwurf erfolgreich, keine Datenänderung. Gemini-Konfiguration fehlt; Microsoft Graph App-Token fehlgeschlagen mit invalid_client / AADSTS7000215. Daher OneDrive/Cover/Fonts/Rendering produktiv noch nicht testbar, Graph-Secret muss erneuert werden. Kein Ersatz durch öffentliche Datei oder falsche Schrift.
- Private lokale CSV-Prüflisten unter `%LOCALAPPDATA%/XeisWorks/ProductHubAcceptance`: 16 doppelte SKU-Zeilen (8 Gruppen), 3 fehlende SKU, 221 Eltern mit 274 offenen Varianten, konkrete Titel/SKUs/IDs. Keine dieser fachlich mehrdeutigen SKU-Zuordnungen blind geändert. sevDesk Nutzungsprüfung: Parts/lokale Referenzen/Wix vollständig, Dokumentpositionsabdeckung für InvoicePos/CreditNotePos/OrderPos unvollständig; 399 geschützt, 133 verwendet, 1 ungeklärt (Testartikel); keine zulässige Deaktivierung. Keine realen Artikel gelöscht.
- Railway: eigener Katalogworker aus main deployed, gleiche DB, keine Domain. API und Worker SUCCESS auf cd6d9f58; authentifizierter Operations-Endpunkt HTTP 200 mit Revision 040, vor Umschaltung frischer erfolgreicher Heartbeat. Nach tatsächlicher Providerprobe die **geprüften Einzelaufträge**, Onboarding, Brutto-/Textvertrag auf API und Worker aktiviert; Worker-Prozess mit --apply verifiziert; Auto-Korrektur, Asset-Worker und Lager-Cutover weiterhin deaktiviert. Bei 432 offenen fremden Outbox-Ereignissen keine katalogbezogenen Altereignisse; nichts gelöscht oder wiederholt.

- Alle 105 zuvor geprüften sevDesk-Dreifachzuordnungen lokal erfolgreich angelegt, keine Providerdaten geändert. Reale anschließende API-Prüfung: 105/105 Varianten gelesen, 121 Feldabweichungen, 0 Fehler. Diese liegen zur gezielten Review/Korrektur vor; automatische Massenkorrektur bleibt aus. Aktuelle Hub-Counts: 925 Produkte, 926 Varianten, 307 Wix-Parent- und 46 Wix-Varianten-Mappings, 105 sevDesk-Varianten-Mappings. Reale XLSX-Ausgabe (222 bestätigte Varianten, exakt 5 Spalten) aus Preview/Download geparst und privat gespeichert; mehrdeutige/unverknüpfte Varianten werden nicht als bestätigter Katalog ausgegeben.
- Gesamter WebUI-Retest: 56/56 lokale Playwright-Fälle nach dem File-first-Umbau. Worker im produktiven --apply-Modus, authentifizierter Operations-Endpunkt zeigte online, erfolgreiche Scanzeit, DB-Revision 040 und identischen SHA 1ef6ddb8 für API/Worker. Kein Legacy-Writer neu aktiviert.
- Private tatsächliche lokale OneDrive-Quellen aufgefunden: `02 XeisWorks/29 Web-Grafiken/Cover-Hintergründe/Cover_Blasmusik.jpg`, `02 XeisWorks/14 Schriftarten/Cover Renderer`. Beide vorgesehenen Familien anhand Font-Metadaten verifiziert (Bookman Old Style, Deneane). Echter 746×1000-Render mit 1/2/3 Titelzeilen ausgeführt; bei Sichtprüfung Unterstreichungskorrektur vorgenommen und alle drei Render erneut geprüft. Aktuelle öffentlich sichtbare Cabernet-Wix-Grafik verwendet ein anderes Artwork, die lokale Cabernet-Deckblattreferenz bestätigt jedoch Titeltypografie und schwarze Editionsleiste. Keine fremde oder ersatzweise Fontdatei verwendet. Server-Graph-Zugriff weiterhin durch ungültigen App-Secret blockiert. 14 Cover/Layout-Tests, zusätzlicher 79er Cover/Wix-Client-Lauf bestanden. Lokale Vergleichsbilder außerhalb Git.
- Reale TUS-Probe im EDU-Testshop stellte einen 3520 Zeichen langen vom Anbieter ausgestellten Upload-Token fest, den die bisherige 2000-Zeichen-Grenze fälschlich ablehnte. Begrenzung auf 8192 angepasst, Mock-Test reproduziert reale Tokenlänge; Wiederholung ausschließlich am isolierten Testobjekt nach Deployment.

- **10.12.2026: Reale TUS-Wiederholungsprobe bestanden.** API und Katalogworker auf `845d975a` SUCCESS; im isolierten EDU-Testshop eine neue synthetische private PDF mit 12.584.152 Bytes hochgeladen. Anbieter-Descriptor best?tigt exakt Dateigr??e, Identit?t, Privatheit, Dokumenttyp und Bereitschaft. Kein produktiver Medienwrite und kein K?uferdownload.
- Zweite lokale DPAPI-Sicherung nach der Betriebsabnahme: 4.833.282 Bytes, SHA-256 `7fa08c08930c3badb504fbaf4123383a4c89c29219632bc1a97895a8aef3000b`. Entschl?sselungs-Roundtrip und Custom-Dump-Signatur gepr?ft; der isolierte Restore-Nachweis bezieht sich auf die erste Sicherung.
- Die 121 sevDesk-Feldabweichungen (103 Texte, 8 Namen, 10 Bruttopreise) wurden zus?tzlich als private CSV `sevDesk-Feldabweichungen.csv` exportiert. Fachliche Freigabe der konkreten Sollwerte bleibt erforderlich, ebenso Entscheidungen ?ber SKU-Kollisionen und fehlende SKU. Graph invalid_client und fehlende Gemini-Konfiguration sind weiterhin externe Zugangshindernisse; echte K?uferberechtigung und weitere physische Ger?te nicht verf?gbar.
