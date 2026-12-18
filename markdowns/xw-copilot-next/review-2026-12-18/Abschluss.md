# XW-CoPilot · technische Abnahme vom 18.12.2026

## Stand und Betriebszuordnung

Beide Repositories auf `main` geprüft, aktualisiert, getestet und gepusht. Die Codeschnitte sind in [Nachweise.yaml](Nachweise.yaml) einzeln referenziert. Der Review-Snapshot, das Goal und das historische Architekturarchiv bleiben erhalten. Die Abnahmeliste enthält für alle 30 Prüffälle einen Status und den verbliebenen Nachweis.

| System | Tatsächliche Quelle | Öffentliche Adresse | Feststellung |
|---|---|---|---|
| XW-CoPilot | Railway-Projekt XW-CoPilot, Dienst XW-CoPilot, `XeisWorks/XW-Flow`, `main`, Root `/outlook-addin` | https://copilot.xeisworks.at | Auto-Deploy aus GitHub, Check Suites nicht vorgeschaltet |
| XW-Flow API | Railway-Projekt XW-Flow, Dienst backend, `main`, Root `/backend` | https://xw-assistant-api.up.railway.app | API-Host auch im ausgelieferten Add-in-Bundle gefunden |
| XW-Flow PWA | Dienst frontend, `main`, Root `/frontend` | https://flow.xeisworks.at | Dashboard und Antwortwissen |
| Office-Fach-API | Railway-Projekt XW-Office, Dienst XW-Product-Hub, `XeisWorks/XW-Office`, `main` | https://products.xeisworks.at | Dienst namens XW-Office ist ein PostgreSQL-Image |

Produktive Healthchecks aller drei API-/Add-in-Adressen lieferten HTTP 200. Beim Ausgangsstand war XW-Flow-SHA `d186cb9bf45dad8abbbc58c57ce3f930ec3e426a` deployed. Die Zwischenstände `007e268`, `40e728a` und `6bf8bb0` wurden erfolgreich automatisch ausgerollt. Abschließend lieferten Add-in, Backend und Frontend für `f9ac01912006de8615cd72c317515f19916cdaa8` Railway SUCCESS. Der öffentliche Build-Endpunkt lieferte denselben SHA, das Bundle `/assets/index-DSOu-qaS.js` enthielt beide erwarteten Flow-Origins und den unveränderlichen Asset-Cache-Header. Der Office-Fachdienst rollte `61a5e39bfbb7d8e5dba5ec28fee3768f424d0add` erfolgreich aus. Healthchecks erneut HTTP 200.

Die produktiven Namen für `VITE_XW_COPILOT_PILOT`, persönliche Profile, neuen Fallabgleich, Auftrags- und Druckwege waren bei der Prüfung nicht vorhanden. Auch die Build-Time-NAA-Client-ID war nicht vorhanden. Die Add-in-Konfiguration zeigte eine fremde, bereits vorgemerkte Variable im Railway-Staging-Patch. Dieser Patch wurde nicht angenommen oder verändert. Der produktive Standardpfad bleibt dadurch mit den abgesicherten Backend- und Hostfunktionen kompatibel, während der erweiterte Pilot eine ausdrückliche Betriebsfreigabe benötigt.

Eine lokale Chromium-Prüfung hat das tatsächlich ausgelieferte öffentliche Bundle mit synthetischer Office.js-Fixture und abgefangenen API-Aufrufen gerendert. Überschrift `XW-Flow Mail Assistant`, Zahnrad `Build f9ac01912006 · Standard`, Generierung ohne Sitzung deaktiviert. Der lokale Testparameter `?layout=pilot` hat den Produktionseintrag nicht umgeschaltet. In den letzten bis zu 50 als Error-Level eingestuften Railway-Deploy-Logs fanden sich beim Add-in und PWA keine Einträge, bei Flow API 10 und Office-Fach-API 4 Einträge ausschließlich mit INFO-Präfix (stderr-Klassifikation), ohne Fehler-/Traceback-Muster. Es wurden nur Zählwerte ausgewertet.

Das XML-Template in Flow hat die ID `2f6b6a3e-9c4a-4e3a-8f3f-6a9d3d3b8e7c`, Version `1.0.0.0`, `ReadWriteItem`, HTTPS und Pinning für Lesen/Verfassen. Kein ItemSend-Ereignis. `npm run build:manifest` und `npm run validate:manifest` mit `https://copilot.example.test` und lokalem HTTPS waren gültig. Im WEF-Registry-/Cache-Abgleich fand sich keine zugängliche installierte CoPilot-XML-Datei. Microsoft 365 Apps x64 Version `16.0.20625.20232` ist lokal installiert. Classic, New Outlook und OWA haben jeweils weiterhin einen offenen echten Hostnachweis. Ein angemeldetes Produktionspostfach wurde nicht für Testoperationen verwendet.

## Umgesetzte Änderungen

| Bereich | Ergebnis |
|---|---|
| Mail-/Kontobindung | Hostobjekt, ID, Postfach, Body und Compose-Empfänger vor Übergabe erneut prüfen. Späte Bereitstellung, Änderung der Sprache, des Falls und Doppelklick sperren. Bestehende Signatur wird bei sicherer Einfügung berücksichtigt. |
| Antwortworkflow | Kundensprache explizit und sieben unterstützte Sprachen. Deutscher, editierbarer Entwurf aus Stichworten und Antwortwissen. Bei Fremdsprache Freigabedialog mit genau dem einzusetzenden Text. URL, Referenz, Zahlen, Währung und Negation geprüft; Anbieterfehler sperren Übergabe. |
| Fallkarte | Getrennte Bestell-/Rechnungskandidaten, exakter Kunden- und START-Abgleich. Artikel, Varianten, SKU, Mengen (Fulfillment vs. belegte Übergabe), Zahlung, Pakettracking und Post-Annahmescan, wenn dokumentiert. Digitaler Lizenzworkflow nur als Status. Wix, sevdesk, Post und Gutscheinverwaltung direkt erreichbar. |
| Antwortwissen | Dashboard-Kachel und Buch öffnen dieselben persönlichen Anweisungen, Ton und genehmigte Beispiele. Gemeinsame Firmeninformationen/Bausteine zentral im Flow-Editor. Eigentümerbezogene Revisionen, Konfliktvergleich und Wiederherstellung als neue Revision. Zahnrad mit Konfigurationsdiagnose und Build. |
| Interne Aufträge | print/shipping/transfer mit serverseitig bestimmtem Empfänger, ausgewählten geprüften PDFs, persistenter Reservierung, eindeutiger Korrelation und dauerhaftem Status. Nachsendung ist eine bestätigte Lieferkorrektur mit Teilmenge, Adresse und Grund, die Office im bestehenden manuellen Versandprozess übernimmt. |
| Katalogdruck | Station per Registry-Rolle, Heartbeat, ID/Version und Token. SKU-Auswahl, Menge, Druckprofil aus Office und expliziter Offlineauftrag. Einmalige Freigabe vor lokalem Spooleraufruf, dauerhafter Beleg, Abbruch/unklarer Ausgang. Keine Client-Dateipfade. Native Stückzahlanzeige bei hohem DPI repariert. |

### Marken und Gestaltung

Die Figma-Flow-Referenz `lkfNPfNcrT4s5cNJ1vPwiw`, Node `3:293`, wurde gelesen und das dunkle/violette Pilotlayout gegen die vorhandenen Zustände geprüft. Die Primäraktion ist im bisherigen Standardlayout bei den fünf getesteten Breiten unterhalb des ersten Sichtbereichs, im Pilot in allen zehn lokalen Hell-/Dunkel-Kombinationen vollständig sichtbar. Der Editor bleibt mindestens 270 CSS-px hoch, Stichwörter sind direkt erreichbar. Unter BrowserStack Windows 11 / Edge bestehen 280/320/360/420 CSS-px jeweils hell und dunkel, Editor 275 px, kein horizontaler Scroll, sichtbare Fußleiste. Die cloudbasierte Prüfung nutzte ausschließlich synthetische Fixtures und einen temporären, auf localhost/Port beschränkten BrowserStack-Local-Tunnel über Doppler `xw-office/dev`. Der Tunnel wurde beendet.

Zusätzlich wurden vier lokale Chromium-DPR-Emulationen 1/1,25/1,5/2 bei 320 × 480 CSS-px bestanden. Keine horizontale Überbreite, Primäraktion sichtbar, Buch per Tastatur geöffnet, Escape gab den Fokus zurück. Die 280-px-Sichtprüfung führte zur kürzeren sichtbaren Beschriftung „Entwurf“ bei unverändertem zugänglichem Namen und breiterem Stichwortfeld. Die komplette BrowserStack-Matrix wurde danach erneut erfolgreich ausgeführt.

Offizielle unveränderte Wix-PNGs in Schwarz und Weiß wurden aus dem zum Download angebotenen [Wix-Brandkit](https://www.wix.com/about/design-assets) lokal übernommen. Die Quelle erlaubt den unveränderten Logo-Download. Für die [Post-Presselogos](https://www.post.at/pr/c/multimedia-archiv-logos) wird Berichterstattung genannt, und für sevdesk wurde keine ausdrückliche Freigabe für diese Verwendung gefunden. Daher stehen zugängliche Textbuttons für diese beiden Anbieter gemäß Review zur Verfügung. Originalasset-Freigaben sind noch offen. Die Post-Statuszuordnung verwendet die veröffentlichte [Event-/Reason-Liste](https://secure.post.at/downloads/EventReasonList.xlsx) der [Post-Geschäftskundenschnittstelle](https://www.post.at/en/g/c/parcel-shipping-software-for-business-clients) (ANA mit geeigneten physischen Annahmegründen). AVI allein ergibt kein Versanddatum.

Synthetische Bildbelege (keine Kundendaten): [Ausgang Standard](screenshots/baseline-320-dark.png), [Pilot 320 px](screenshots/pilot-320-dark.png), [Pilot 280 px mit breiterem Stichwortfeld](screenshots/pilot-280-dark.png), [Fallkarte](screenshots/case-320-dark.png), [Nachlieferungsbestätigung](screenshots/redelivery.png), [Katalogdruck](screenshots/catalog-print.png), [Auftragsstatus](screenshots/internal-order.png), [BrowserStack 280 dunkel](screenshots/edge-280-dark.png), [420 hell](screenshots/edge-420-light.png), [Qt DPR 1,56](screenshots/print-center-dpi156.png), [Qt DPR 2,5](screenshots/print-center-dpi250.png).

## Testprotokoll

Die Zahlen sind bestandene Läufe, keine addierten Gesamtzahlen über sich überlappende Suites.

| Umgebung | Ausgang / Ergebnis |
|---|---|
| Office baseline | 76 gezielte Python-/Qt-Tests bestanden |
| Flow baseline | 25 Backendtests, 41 Vitest; initial 9/12 Chromium (drei Navigationstimeouts), nach serieller Fixture-Ausführung 12/12 |
| Flow Backend `40e728a` | 225 pytest (Mail Assistant, Business Actions, Graph Client, Auth/Entra, Aufträge, Druck), bestanden. Nach Mengenprojektion gezielt 60 bestanden. Ruff bestanden. |
| Add-in | `npm ci`; zuletzt 51/51 Vitest, 16/16 Playwright mit `--workers=1`, `npx tsc --noEmit`, ESLint und Vite-Build erfolgreich. Beide Manifestvalidierungen erfolgreich. `npm audit --omit=dev` 0 Schwachstellen. Die anfängliche Installation meldete 27 Dev-Dependency-Hinweise. |
| Flow PWA | 6 Vitest-Settings-Tests, Dashboard-Kachel-Playwright 1/1, TypeScript/Vite/PWA-Build erfolgreich. Vorhandene Sourcemap-/Chunk- und Lint-Hinweise ohne Buildfehler. |
| Office Fachtests | Erst 64 Wix-/Falltests, nach den jüngsten B04-/Nachlieferungsänderungen 19 fokussierte Fall-, Nachlieferungs- und Order-Mail-Tests. Ruff und mypy für geänderte Module bestanden. |
| Office Druck | 40 fokussierte Tests inkl. Qt vor Nachbesserung, 31 Druck-/Qt-/Remote-Agent-Tests nach Stückzahlfix bei `QT_SCALE_FACTOR=1.25` bestanden. Reale Qt-Renderings bei DPR 1.5625 und 2.5 kontrolliert. |
| Migrationen | PostgreSQL 17.12 isoliert, Office 041 und Flow Profile/Orders vor-zurück-vor bestanden; neue Profile-History auf separater lokaler PostgreSQL-Instanz bei `PostgresqlImpl` vor-zurück-vor bestätigt. Ein Vorlauf mit falschem Umgebungsvariablennamen verwendete die lokale SQLite-Dev-DB, danach korrigiert auf `XW_DATABASE_URL`. Keine Railway-DB für Migrationstests verwendet. |
| Virtueller Windows-Druck | `Microsoft Print to PDF`, explizit gewähltes virtuelles Gerät, isolierter synthetischer Text. Bestehender Spooler-Watcher bestätigte Job 84, PDF genau eine Seite verifiziert. Job 85 abgebrochen, kein fertiges PDF. Native physische End-to-End-Abnahme des Remote-Agenten bleibt getrennt offen. |
| Golden Mails | 32 synthetische Fälle gegenüber ursprünglich 7. 50 Wiederholungen vollständig bestanden. Heuristische Gesamtsatzdauer p50 3,707 ms / p95 5,707 ms ohne HTTP/LLM/Übersetzungsaufruf. |
| Gitleaks | Vor allen Code-Commits staged redacted erfolgreich, zusätzlich historischer Flow-Scan und Rebase-Scan. Keine Zugangsdaten in Commits. |

CI-Zwischenstände: [Flow `7b5141a` vollständig erfolgreich](https://github.com/XeisWorks/XW-Flow/actions/runs/50255085215), [Office `1212799e` vollständig erfolgreich](https://github.com/XeisWorks/XW-Office/actions/runs/50258431500). Ein zwischenzeitlicher Office-CI-Lauf `f76796f7` scheiterte am vollständigen mypy-Schritt. Parallel eingetroffene Folgecommits `4f5e4927` und `2507d9ea` reparierten die Typprüfung und isolierten Clearing-Tests. Beide CI-Läufe anschließend erfolgreich. Für [Flow `40e728a`](https://github.com/XeisWorks/XW-Flow/actions/runs/50260279045) und [`6bf8bb0`](https://github.com/XeisWorks/XW-Flow/actions/runs/50260925812) sind Backend, Outlook-Add-in, Geheimnisscan und Docs-Contracts erfolgreich, die längeren PWA-Browserläufe werden weiter beobachtet. Letzte Code-CI: [Flow `f9ac019`](https://github.com/XeisWorks/XW-Flow/actions/runs/50261983066), [Office `61a5e39b`](https://github.com/XeisWorks/XW-Office/actions/runs/50260733293).

Der virtuelle PDF-Beleg liegt lokal unter `.tmp/copilot-next/virtual-*.pdf`. Der Remote-Print-Fake testet exakt gewählte SKU, Menge, Plan und einen wiederholbaren Statusabgleich. Der reale virtuelle Beleg prüft den Windows-Spooler-Watcher, die GDI-Job-ID und den Abbruch. Die bestehenden Office-Receipts speichern lokale Queue-IDs und signalisieren Spoolerannahme; der vollständige Remote-Pfad mit numerischer Windows-Job-ID und physischen Geräten ist noch nicht live abgenommen.

## Rückweg und sichere Aktivierung

Der lokale Caddy-Test mit zwei synthetischen 40-stelligen SHAs hat v1 → v2 → v1 auf demselben Origin bestätigt. HTML und `build.json` revalidieren (`no-cache, must-revalidate`), gehashte Assets verwenden `public, max-age=31536000, immutable`. Bei beibehaltenen Altdateien sind beide Hashes erreichbar. Ein sauberer Imagewechsel ohne Altdatei liefert für den alten Hash 404. Der tatsächlich geöffnete Playwright-Entwurf blieb beim Serverwechsel erhalten, Reload war gesperrt. Nach Auflösen der Eingabe lud der Browser v2 und beim Rückweg wieder v1. Der Add-in-Build hat einen Haupt-JavaScript-Bundle. Dauerhafte Altasset-Retention über Railway-Imagewechsel und echte Staging-Rückfallabnahme erfordern eine freigegebene Betriebsumgebung. Manifest-ID und Produktionsdomain bleiben stabil.

Für die spätere isolierte Freigabe gelten einzeln schaltbare Konfigurationen (Namen, keine Werte):

- Add-in `VITE_XW_COPILOT_PILOT=1` beim Build; Backend `XW_MAIL_ASSISTANT_PROFILES_ENABLED`, Fallabgleich `XW_MAIL_ASSISTANT_OFFICE_BASE_URL`, `XW_MAIL_ASSISTANT_OFFICE_CASE_READ_TOKEN`; Office `XW_COPILOT_CASE_READ_TOKEN` und freigegebenes Postfach.
- Interne Aufträge `XW_COPILOT_INTERNAL_ORDERS_ENABLED` mit bestehendem Alias-Domain-Vertrag und autorisierter Graph-Mailbox. Nachlieferung getrennt über Flow `XW_COPILOT_REDELIVERY_ENABLED`, `XW_MAIL_ASSISTANT_OFFICE_REDELIVERY_TOKEN`, Office `XW_COPILOT_REDELIVERY_ENABLED`, `XW_COPILOT_REDELIVERY_TOKEN`.
- Katalogdruck Flow `XW_COPILOT_CATALOG_PRINT_ENABLED`, `XW_MAIL_ASSISTANT_OFFICE_PRINT_TOKEN`; Office `XW_COPILOT_PRINT_ENABLED`, `XW_COPILOT_PRINT_USER_TOKEN`, `XW_COPILOT_PRINT_STATION_TOKENS`. Auf der freigegebenen Station zusätzlich PC-Registry-Druckrolle sowie `XW_COPILOT_PRINT_AGENT_ENABLED`, `XW_COPILOT_PRINT_AGENT_ORIGIN`, `XW_COPILOT_PRINT_AGENT_STATION_ID`, `XW_COPILOT_PRINT_AGENT_TOKEN`. Keine dieser Produktionsfreigaben wurde gesetzt.
- Im Fehlerfall das isoliert getestete Flag zurücknehmen und mit unverändertem Manifest neu bauen. Sofern erforderlich letztes kompatibles Railway-Deployment wiederherstellen (`007e268` oder früher `9a63af8` für die Add-in-Auslieferung). Office und Flow bleiben rückwärtskompatibel mit den additiven Tabellen. Migrationen im Betriebsrollback nicht herunterfahren, damit Profile, Revisionen, Auftragsschlüssel und Audits erhalten bleiben. Unklare interne Aufträge und Druckjobs erst abgleichen.

## Offene echte Abnahmen und verbleibende Grenzen

- Classic Windows mit WebView2, New Outlook und OWA jeweils per freigegebenem Testpostfach. Tatsächliches Manifest, Kontotyp, Pinning, Pop-out, Mailwechsel, Shared Mailbox/NAA, Signatur/Empfänger und Neuladen mit Entwurf. BrowserStack/Playwright sind synthetische Webnachweise.
- Autorisierte Dev-Graph-Mailbox und isolierte Wix-/sevdesk-/Post-/Office-Testquellen für echte Kunden-/Fallbindung, Providerfehler, Versandscan, Lizenzberechtigung, Original-PDF-Ingestion und Korrelation. Geschützte Dokumente (Rechnung-PDF, Lieferschein, Packliste, CN23, vorhandene Labels) bleiben im verifizierten Fachprozess erreichbar; direkter Abruf oder Nachdruck aus CoPilot ist mangels geprüfter Berechtigungs-/Dokumentenverträge offen. Keine Gutschein-/Zahlungs-/Erstattungs-/Labelerstellung in Tests.
- Autorisierte Druckstation mit lokaler Profil-/Dateiquelle, realer Remote-Agent-Verbindung, kontrolliertem Test-PDF und Abgleich nach Abbruch. Virtueller Spooler geprüft; keine physische Ausgabe durchgeführt.
- Modellvergleich nur mit autorisierten Dev-Schlüsseln. Doppler Dev hatte bei Prüfung BrowserStack-Zugänge, aber keine nutzbaren freigegebenen OpenAI-, Gemini-, DeepL- oder Wix-Testschlüssel. Gleiche 32 synthetische Eingaben mit identischem Prompt/Fallfakten/Stichworten, gleiche Übersetzungspipeline, randomisierte A/B-Reihenfolge, Bewertung der Fakten und Negation, Fragenabdeckung, Stil, Bearbeitungszeit in Sekunden sowie Provider-Usage/Preis pro akzeptiertem Entwurf und p50/p95 erfassen. Ohne belegten Mehrwert und null kritische Fehler erfolgt keine Gemini-Freigabe. Der bestehende Graph-Live-Check sendet synthetische Seed-Mails und war daher für diese Abnahme ausgeschlossen.

## Bedienung nach freigegebenem Pilotstart

1. Im Classic-Lesemodus CoPilot öffnen und anheften. Mail auswählen, gegebenenfalls Kundensprache/Kandidaten auswählen.
2. Stichwörter eingeben (z. B. „leider nein, kein Termin“), Entwurf erzeugen und bearbeiten. Fallkarte und Buch bei Bedarf öffnen.
3. „Antwort öffnen“ bzw. „Übernehmen“ klicken, fremdsprachige Endfassung bestätigen. Der Nutzer sendet anschließend selbst.
4. Bei Bedarf verifizierte Anbieterlinks öffnen, Nachlieferung mit Position/Menge/Adresse/Grund bestätigen oder einen freigegebenen lokalen Katalogdruckauftrag anlegen. Nur bestätigte Fall- und Druckstatus als Erfolg behandeln.

Verbindliche Einzelprüfung und offene Live-Gates siehe [Nachweise.yaml](Nachweise.yaml).
