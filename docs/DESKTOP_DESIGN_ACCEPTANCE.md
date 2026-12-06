# Gesamtabnahme – XW-Office Desktop »Graphit & Messing«

**Geltung:** Native Windows-Desktop-App (PySide6), Stand Dezember 2026.
Die Standarddarstellung ist dunkel, die vorhandene optionale Light-Einstellung
bleibt erhalten. Der Plan in [DESKTOP_DESIGN_ROLLOUT.md](DESKTOP_DESIGN_ROLLOUT.md)
ist die verbindliche Übersicht der Phasen und Einzelentscheidungen.

## 1. Abnahmeumfang und Nachweise

| Teil | Geprüftes Ergebnis | Code-Stand / Belege |
|---|---|---|
| 0 – Basis | Graphit-Tokens, native Qt-Palette, neutraler App-Rahmen, Rechnungen, Navigation, Tabs und Statusleiste | `8361cee7`, [Hauptfenster](design-rollout/phase5/graphite-main-window.png), [kompakt](design-rollout/phase5/graphite-main-window-compact.png) |
| 1 – Komponenten | Gemeinsame Buttons/Icons, Rollen und Zustände, Dashboard, Einstellungen, Felder, Tabellen, Dialoge | `f3089a98`, [Phase 1](design-rollout/phase1/) |
| 2 – Geschäft | Gutscheine, Produkte/CRM, Rechnungs-/Versanddialoge, Print Center | `4d806461`, [Phase 2](design-rollout/phase2/) |
| 3 – Finanzen | Ausgabenprüfung, Steuern, Clearing, Mollie, Statistik, Provisionen | `81a0661e`, [Phase 3](design-rollout/phase3/) |
| 4 – Medien/Tools | Layout (11 Tabs), WuedaraMusi (3), Marketing, Notensatz, Copilot (5) | `4c2120d1`, [Phase 4](design-rollout/phase4/) |
| 5 – Konsolidierung | Dialoge, semantische Status, Lade-/Fehlerzustände, Retry, kompakte Tabellen und Listen, finale Token- und Figma-Abnahme | Commit dieses Reports, [Phase 5](design-rollout/phase5/) |

Die zwischen Phase 3 und 4 integrierte separate Änderung `18c19554` an Start,
Updates und Prozess-Shutdown ist erhalten. Die gemeinsame Qt-Testanwendung
muss in passiven UI-Tests weiterlaufen; `tests/ui/conftest.py` isoliert deshalb
nur den erzwungenen Prozess-Exit von Widget-Testteardowns. Die beiden Tests mit
echtem Haupt-Event-Loop und die Quit-Veto-Prüfung sind explizit ausgenommen und
laufen mit unverändertem Produktions-Shutdown. Keine Geschäftsfunktionen
wurden für grüne UI-Tests abgeschaltet.

### Gestaltungsvertrag

- Canvas `#17191D`, Surface `#1E2126`, Raised `#272B32`, Border `#363C45`,
  Auswahl `#3E3D3A`, Akzent `#E1BF76`. Ehemaliges Navy ist keine
  Hintergrundrolle und wurde auch aus der letzten PLC-Abdunklung entfernt.
- Standard 30 px Buttons, 16 px SVG-Symbole und 5 px Radius; Text kompakt,
  Tooltips bzw. Accessibility-Bezeichnung für verdichtete Aktionen. Menüs
  nur für echte Auswahl; sichere Direkt-/Split-Aktionen abhängig vom Kontext.
- Standardtabellen 28–32 px, Beträge rechts, Spalten kompakt bzw. flexible
  Textspalte, vollständiger Text in Tooltip oder Detail. Keine teure
  automatische Inhaltsvermessung großer Rechnungs-Datenmengen.
- Statusfarben für Bedeutung, nicht als Dekoration; Text/Symbol ergänzt die
  visuelle Farbcodierung. Kontrastverhältnis der Dark-Textrollen gegen Surface:
  Text 14,14:1, Muted 7,97:1, Akzent 9,16:1, Erfolg 9,23:1,
  Warnung 9,87:1, Gefahr 7,61:1. Die Light-Statusfarben gegen die Light-
  Hintergrundfläche `#EEF2F7` liegen zwischen 5,68:1 und 6,38:1.
- Zentrale Python-Tokens, QSS, Qt-Material-XML und Figma gegeneinander geprüft.
  [Figma (editierbare Vorlage)](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo)
  dokumentiert alle Phasen; [27 Dark-Variablen](design-rollout/phase5/figma-token-audit.json)
  einschließlich Buttons, Status und Maße ohne Abweichung. [Finales Figma-Muster](design-rollout/phase5/figma.png).
  Figma ist eine Dark-Standardvorlage, kein veröffentlichter Library-/Code-Connect-Export.

## 2. Windows-Prüfmatrix

Die Prüfungen rendern tatsächliche Qt-Widgets und Dialoge unter Windows, nicht
Browser-Mockups. 1600×1000 und 1280×720 logische Hauptfensterpixel (Arbeitsflächen
1380×960 und 1060×680); Fachdialoge auf ihrer sinnvollen kompakten Größe bzw.
Mindestgröße. Host-DPI 125 %; 100 % und 150 % wurden effektiv mit
`QT_SCALE_FACTOR=0.8` bzw. `1.2` geprüft (kein Wechsel des physischen Monitors).

| Oberfläche | Prüfmuster / native Bilder |
|---|---|
| Start, Navigation, Einstellungen | [Start](design-rollout/phase1/), [kompaktes Hauptfenster](design-rollout/phase5/graphite-main-window-compact.png), [Ladezustand](design-rollout/phase5/module-loading.png), [Fehler und Retry](design-rollout/phase5/module-error.png) |
| Rechnungen, Versand, Nachlieferungen, Sonderauftrag | [Details](design-rollout/phase5/invoice-desktop-dark.png), [Versand](design-rollout/phase2/sendungen-1280.png), [Nachlieferungen](design-rollout/phase5/nachlieferungen.png), [Sonderauftrag](design-rollout/phase5/sonderauftrag-digital.png), [Vorkasse](design-rollout/phase5/vorkasse.png), [Stornos](design-rollout/phase5/stornos.png), [PLC-Erfolg](design-rollout/phase5/plc-success.png) |
| Gutscheine, Produkte, CRM, Print Center | [Gutscheine](design-rollout/phase2/gutscheine-1060.png), [Produkte](design-rollout/phase2/produkte-1060.png), [CRM](design-rollout/phase2/crm-1060.png), [Print Center](design-rollout/phase2/print-center-1060.png), [Nachdruck](design-rollout/phase5/reprint.png), [Product-Hub-Starter](design-rollout/phase5/product-hub-launcher.png) |
| Ausgabenprüfung, Steuern, Clearing, Mollie, Statistik, Provisionen | [Phase 3 mit Detailbildern](design-rollout/phase3/), [Steuer-Fehlerdetails](design-rollout/phase5/steuer-fehler-details.png) |
| Layout, WuedaraMusi, Marketing, Notensatz, Copilot | [Phase 4 inkl. Tabs und QR-Dialogen](design-rollout/phase4/) |
| Dialoge, Status, Lade-/Abbruchzustände | [Bestätigung](design-rollout/phase5/confirm.png), [Fortschritt](design-rollout/phase5/progress.png), [Overlay](design-rollout/phase5/loading.png), [Dark](design-rollout/phase5/status-dark.png), [Light](design-rollout/phase5/status-light.png) |
| DPI und Fensterbreite | [100 %](design-rollout/phase5/graphite-main-window-compact-100.png), [150 %](design-rollout/phase5/graphite-main-window-compact-150.png), weitere Varianten im [Phase-5-Verzeichnis](design-rollout/phase5/) |

Alle registrierten Modulrouten (inkl. Einstellungen und Mollie), Lazy-Loading,
Fehler/Retry, Navigation, Sidebar-Scrollen/Einklappen und Badge-Verhalten sind
mit echten Qt-Signalen getestet. Für den routingweiten Test wurden
Service-freie Ersatzseiten genutzt; die tatsächlichen Module wurden separat
in den jeweiligen Phasentests mit synthetischen Daten gerendert. Die geprüften
Flächen erlauben Tastatursteuerung, Fokus, Escape/Abbruch, Scrollen und Zugriff
auf lange Beschriftungen. Disabled-Zustände, Hover und die direkten, Menü- bzw.
Split-Button-Rollen sind mit gemeinsamen UI- und Rechnungs-Tests abgedeckt.

## 3. Fachlich begründete Ausnahmen

- Technische Links, Produkt-/Versand-/Zollsymbole und fachliche Dashboard-Akzente
  dürfen weiterhin Blau/Violett enthalten. Beispiel `#062F63` ist eine kleine
  Konturlinie im Website-Globus der Ausgabenprüfung und kein App-Hintergrund.
  Die dunkle Schrift `#111827` auf der Messing-Kopierbestätigung und im
  kleinen Link-Icon-Badge ist ebenfalls keine Navy-Fläche.
- Warnung/Fehler/Erfolg verwenden Amber/Rot/Mint. Die vorhandenen fachlichen
  Unterscheidungen (z. B. Lager, Versand, Druck, Buchung, unbezahlte Belege)
  bleiben erhalten. PDF-, Cover-, QR- und andere Dokumenten-/Artworkfarben
  sind Inhalt, nicht UI-Chrome; keine Umfärbung. Es wurden keine neuen
  Diagramme oder Geschäftskennzahlen eingeführt.
- Vorkasse-Aktionschooser: 38 px Höhe statt 30 px für lange fachliche
  Beschriftungen; Tabellen mit eingebetteten 30-px-Buttons (Stornos) haben
  36-px-Zeilen. Datumsauswahl mit zweizeiligen Datumsbuttons sowie spezielle
  Delegates bleiben sinnvoll größere Bedienflächen.
- Im kompakten Rechnungs-Master-Detail ist horizontales Scrollen bei allen
  gleichzeitig sichtbaren Status-/Aktionsspalten notwendig. Die flexible
  Kundenspalte hat nun eine sinnvolle Mindestbreite; Volltext über Detail und
  Tooltip. Die bereits vor Phase 0 lokal dunkle Rechnungs-Arbeitsfläche bleibt
  das dunkle Rechnungsvorbild; die optionale Light-Einstellung steuert den
  allgemeinen App-Rahmen und themeabhängige Komponenten ohne Änderung der
  Nutzerkonfiguration.
- Das nicht navigierbare Altmodul Reisekosten wird nicht reaktiviert. Der
  native Product-Hub-Starter öffnet wie zuvor die Browseroberfläche; Web/PWA
  und mobile Ansichten sind bewusst außerhalb des Auftrags.

## 4. Sicherheits- und Testgrenzen

Die Test-Fixtures isolieren Credentials und externen Netzwerkzugriff; lokale
Mocks, temporäre Stores und synthetische Rechnungen sind die Datenbasis.
Keine realen Kundendaten, Zahlungen, Versand-/Druckjobs oder externen
Schreibaktionen werden für die Screenshots oder Figma verwendet. Die operativen
API-, Daten-, Berechtigungs- und Schutzpfade wurden nicht umgebaut. Die
Content-Studio-Zielarchitektur ist unverändert; der geschützte historische
Originaltext wurde durch den vorhandenen SHA-Vertragstest und Git-Vergleich
verifiziert.

CodeScene ist nicht als autorisiertes Tool/CLI verfügbar. Ersatz: gezielte
strikte Typprüfung, Ruff, echte Qt-Regression und Screenshot-Audit. BrowserStack
und Playwright sind keine native Windows-Qt-Testumgebung und wurden hierfür
entsprechend `docs/TEST_TOOLS.md` nicht gestartet. Die optionalen
PostgreSQL-Race-Tests brauchen `XW_TEST_POSTGRES_URL` zu einer isolierten
Testdatenbank; kein lokaler PostgreSQL-Server bzw. laufender Docker-Daemon
stand zur Verfügung. Acht Tests sind deshalb wie vorgesehen übersprungen;
kein Zugriff auf eine produktive DB.

## 5. Abschlusstests

| Prüfung | Ergebnis |
|---|---:|
| Gesamtes `tests/ui` im letzten Windows-Lauf | **414 bestanden** |
| Zusätzlich im gleichen Lauf: Token-Vertrag und Legacy-Navy-Quellscan | **2 bestanden** (416 gesamt, 65,55 s) |
| Gesamtes `tests/unit`, ohne Flow-Clearing-Web-Fassade | **2176 bestanden**, 1 Warnung |
| Die zuvor problematische Flow-Clearing-Web-Fassade im eigenen Prozess | **4 bestanden**, 1 Warnung |
| `tests/integration` mit isolierten Mocks | **24 bestanden**, 8 PostgreSQL-Opt-in-Tests übersprungen |
| Deutsche Langtexte und native DPI-Render-/Interaktionstests | **20 bestanden bei 100 %**, **20 bei 150 %**; 125 % im vollständigen UI-Lauf |
| Letzte gezielte Unit-Nachprüfung nach Dialogkonsolidierung | **72 bestanden** (Teilmenge der Unit-Suite) |
| Letzte Modulstatus-Textprüfung | **5 MainWindow-Tests**, zusätzlich je 1 Retry-Test bei 100/150 % |
| Ruff | **86 betroffene Quellmodule + 20 Testdateien**, keine Befunde |
| `mypy --strict` | **86 betroffene Quellmodule**, keine Befunde |
| Native Screenshot-Pixelprüfung | **351 Bilder**, je 117 bei 100/125/150 %, **0 Treffer** der fünf früheren Navy-/Auswahlfarben |
| Figma Dark-Tokenvergleich | **27/27 identisch**, keine Abweichung |

Zusammen **2.618 verschiedene bestandene UI-, Unit- und Integrationstestfälle**;
wiederholte DPI-, Token- und Teilmengenprüfungen nicht doppelt gezählt.
Die Performance-Regressionsabdeckung enthält u. a. GUI-Heartbeat während
Inventar-/SevDesk-Abfragen, schnelle Zeilenwechsel, Coalescing, Sortierung,
Lazy Loading, asynchrone Refund-, Sonderauftrag- und Nachlieferungsaktionen
sowie kontrollierten Shutdown. Der UI-Lauf hält den bestehenden Worker- und
Schutzpfad intakt; es wird kein Live-Geschäftsworkflow zur Abnahme ausgeführt.

Die native Screenshotprüfung wurde aus den gerenderten PNGs der letzten Läufe
rekonstruiert, einschließlich Pixelmaßen, SHA-256 und Trefferzahlen je Bild:
[maschinenlesbarer Audit](design-rollout/phase5/native-screenshot-audit.json).
Auch die zuvor hart codierte Navy-RGBA-Fläche ist durch den Quellvertrag gesperrt.
Die verkleinerten DPI-Kontaktbögen dienen zur visuellen Gesamtübersicht;
Einzelbilder wurden zur Prüfung von Details herangezogen:
[100 % I](design-rollout/phase5/audit-dpi-100-0.png),
[100 % II](design-rollout/phase5/audit-dpi-100-1.png),
[150 % I](design-rollout/phase5/audit-dpi-150-0.png),
[150 % II](design-rollout/phase5/audit-dpi-150-1.png).

**Abnahme:** Alle Rollout-Phasen und vereinbarten Desktop-Gates sind umgesetzt
und dokumentiert. Die übersprungenen Opt-in-Datenbanktests und beschriebenen
Darstellungs-/Toolgrenzen sind keine Produktionszugriffe oder ungetesteten
Geschäftslogikänderungen. Die Repository-Freigabe erfolgt über einen normalen
Commit auf `main` und Fast-forward-Push zu `origin/main`.
