# Graphit & Messing — Rolloutplan für XW-Office Desktop

**Stand: 06.12.2026 · Windows / PySide6 · Ziel: eine durchgängige Gestaltung**

## Entscheidung

Das frühere Navy ist kein Marken- oder Statussignal und wird als
Hintergrundfarbe vollständig aus der gemeinsamen dunklen Grundgestaltung
entfernt. Graphit ist die Basis, Anthrazit die zweite Ebene, Messing der
selektive Markenakzent. Blau darf weiterhin als **funktionale** Farbe
vorkommen, z. B. bei Dokument-Links, Zollsymbolen oder Diagrammreihen.
Auch die Auswahlfläche ist nun ein neutrales warmes Grau (`#3E3D3A`).
Rot, Amber und Mint behalten ihre fachliche Bedeutung.

Die Dark-Theme-Einstellung `dark_gold` behält ihren Namen; keine Nutzer-
oder Konfigurationsmigration nötig. Das optionale Light-Theme bleibt
verfügbar und wird bei späteren Komponentenänderungen mitgeprüft.
Web/PWA und mobile Oberflächen sind **nicht** Teil dieses Rollouts.

## Phase 0 — Gemeinsame Grundlage und App-Rahmen (umgesetzt)

- Gemeinsame semantische Python-Tokens in [design_tokens.py](../src/xw_office/ui/design_tokens.py),
  anstelle einer exklusiven Rechnungspalette.
- `resources/themes/dark_gold.xml` und `dark.qss` an die Palette
  angeglichen; auch die native Qt-Palette verwendet Graphit.
- Navigation, Scrollflächen, leerer Tab-Bereich, Menüs, Statusleiste und
  Toasts ohne altes Navy; gemeinsame Tabellen-/Listenauswahl harmonisiert.
- Rechnungen: alte blau-graue Produktbutton-Flächen korrigiert und
  Kundenbereich mit realer Texthöhe statt geschätzter Zeilenhöhe.
- Eingeklappte Navigation bleibt lesbar und Bedienbuttons sichtbar;
  Badge-Anzahl bleibt beim erneuten Ausklappen erhalten.
- [Figma-Vorlage](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo)
  aktualisiert (Auswahl- und Hover-Tokens; bestehende Bindungen bleiben erhalten).
- Vertragstest vergleicht die XML-Farbwerte mit den Code-Tokens.

**Abgrenzung:** Die gemeinsame Grundgestaltung wirkt bereits global.
Die individuellen Layouts, Dialoge, Tabellen und lokalen fachlichen
Styles der anderen Module sind noch nicht vollständig migriert. Diese
werden bewusst modulweise geprüft, nicht per globalem Suchen/Ersetzen
umgefärbt.

## Geplante Ausbauphasen

| Phase | Umfang | Ziel und Abnahme |
|---|---|---|
| **1 – Gemeinsame UI-Bausteine** | `ui/widgets`, Start/Dashboard, Einstellungen, Navigation, allgemeine Dialoge | Button-Helfer und Icon-System aus Rechnungen in gemeinsam nutzbare Komponenten überführen; neutrale Standard-, Primär-, Warn-, Gefahr- und deaktivierte Zustände. Standard für Eingaben, Suchleiste, Tabellenheader, Toolbar, Statuschips, leere/loading/error-Zustände und Paneelüberschriften. Dashboard-Karten harmonisieren, aber fachliche Akzente behalten. Figma-Komponenten und Qt-Implementierung gegeneinander abnehmen. |
| **2 – Tägliches Geschäft** | Gutscheine, Produkte, CRM; Rechnungs- und Versanddialoge als Referenz; Print Center | Gleiche kompakte Tabellen, Spaltenbreiten, direkte Aktionen vs. Menüs, Analyse-/Detailpanel. Produkt- und Kundenansicht zuerst als Master-Detail-Muster. Druck-, Versand- und Lagerstatus unterscheidbar lassen. Druckfunktionen ausschließlich gemockt testen; keine realen Aufträge auslösen. |
| **3 – Finanzen und Reporting** | Ausgabenprüfung, Steuern, Zahlungsclearing, Mollie, Statistik, Provisionen | Kontrast und Zahlendarstellung zuerst; Beträge rechtsbündig, Währungen und Kontierungsstatus unverkürzt. Bestätigungen, Buchungen, Korrekturen und irreversible Aktionen erhalten ihre bestehende Schutzlogik. Diagrammpalette als eigener semantischer Satz; keine Farbcodierung ohne Legende/Text. Keine produktiven Zahlungstests. |
| **4 – Medien und Werkzeuge** | Layout, WuedaraMusi, Marketing, Notensatz, XW-Copilot | Einheitlicher Rahmen und Toolbar, Panels und Formulare, ohne Dokumentenvorschauen, Artwork, Noten oder inhaltliche Farben zu verfälschen. Bei Marketing/Content Studio gilt die bestehende Zielarchitektur, das geschützte historische Archiv bleibt unangetastet. |
| **5 – Konsolidierung und Abschluss** | Modulübergreifend, gemeinsame Dialoge, Print Center, Fehlermeldungen, Ladezustände | Restliche lokale Styles inventarisieren, begründete Ausnahmen dokumentieren, doppelte Styles abbauen. Figma und Code auf gleiche Rollen/Größen prüfen. Windows-Abnahme in Vollgröße und kompaktem Fenster, inkl. Theme-Wechsel und 100/125/150 % DPI soweit verfügbar. Nicht navigierbare Altmodule (z. B. Reisekosten) nur dann einbeziehen, wenn tatsächlich reaktiviert. |

### Empfohlene Reihenfolge innerhalb einer Phase

1. Betroffene Fenster, Zustände und lokale Styles inventarisieren; UX-
   und Funktionsgrenzen festlegen.
2. Entwurf mit bestehenden Figma-Variablen und Komponenten, nur bei
   Bedarf neue Bausteine ergänzen.
3. In Qt vorhandene Widgets und Signalverbindungen beibehalten.
   Wiederverwendbare Elemente in gemeinsame UI-Helfer überführen.
4. Mit synthetischen Daten im echten Qt-Theme bei zwei Fenstergrößen
   prüfen. Lange deutsche Beschriftungen, Fokus/Tab, Scrollen, Menüs,
   Hover, Disabled, Fehler und Abbruch sowie Statuskontrast kontrollieren.
5. Relevante pytest-qt-/Funktionstests, Ruff und mypy ausführen;
   Screenshots und Ergebnisse dokumentieren.
6. Jede abgenommene Phase auf aktuellem `main` committen und zu
   `origin/main` pushen. Kein großer ungetesteter Sammelumbau;
   Rollback ist ein normaler Git-Revert, keine neue dauerhafte Theme- oder
   PC-Branch-Konfiguration.

## Einheitliche Regeln für jedes Modul

- Hintergrundrollen: nur Canvas, Surface und Raised. Grenzen dezent;
  Farbe für Bedeutung statt Dekoration.
- 30 px Standardbutton, 16 px Icon, 5 px Radius. Kurzer Text plus
  Tooltip; Icon-only nur in dichten Tabellen/Navigationskontrollen
  mit beschrifteter Accessibility-/Tooltip-Alternative.
- Ein primärer Button pro Arbeitskontext. Dropdowns nur bei echter
  Auswahl, Split-Buttons nur bei sicherem und häufigem Standard.
- Tabellen standardmäßig 28–32 px Zeilen, gut lesbare Header,
  flexible Textspalte und feste kompakte Datums-/Betrag-/Statusspalten.
  Lange Inhalte nicht unauffindbar abschneiden (Tooltip/Detail).
- Details möglichst als kompakter, scrollbaren Kontext; primäre
  Metadaten sichtbar, seltene Informationen aufklappbar.
- Keine Änderungen an Geschäftsregeln, Datenpersistenz, Berechtigungen,
  externen APIs oder Zahlung/Druck als Nebenwirkung eines Redesigns.
- Figma bleibt die editierbare Designreferenz, die native Qt-
  Implementierung die operative Quelle. Kein automatisches
  Code-Connect- oder Library-Publish ohne bewusste Freigabe.

## Freigabekriterien

- Neue gemeinsame Oberflächen verwenden die Tokens, keine erneuten
  fest codierten Navy-Flächen; fachliche Farb-Ausnahmen begründet.
- Kein abgeschnittener Text oder unzugängliche Aktion in den geprüften
  Desktop-Größen; Scroll-/Tastaturbedienung, Statuskontrast und
  deaktivierte Zustände geprüft.
- Relevante Funktionsregressionen bestanden; Originaldaten und externe
  Operationen unverändert. Native Qt-Screenshots visuell geprüft.
- Figma-Bezug und Testresultate im Repository dokumentiert;
  Arbeitsbaum sauber, Commit auf `origin/main`.

## Referenzen

- [Rechnungen – Designstandard und Testhistorie](RECHNUNGEN_DESIGN.md)
- [Figma-Standardvorlage](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo)
- [Testwerkzeuge und Plattformgrenzen](TEST_TOOLS.md)
- [Vorschau: komplettes Hauptfenster](rechnungen-design/graphit-hauptfenster.png)
- [Vorschau: kompaktes Hauptfenster](rechnungen-design/graphit-hauptfenster-kompakt.png)

## Abnahme Phase 0

- **428 Tests bestanden:** gesamtes `tests/ui` plus Design-Token-Vertrag,
  OSS-Darstellung und sevDesk-Invoice-Client.
- Native Windows-Hauptfensterprüfung bei 1600 × 1000 und 1280 × 720
  logischen Pixeln, zusätzlich bisherige Rechnungs-Detailprüfung.
  Tests auf 100 %, 125 % und 150 % effektiver Skalierung bestanden.
  100/150 % wurden auf dem 125-%-Host mit `QT_SCALE_FACTOR=0.8/1.2`
  reproduziert; die Screenshots wurden visuell geprüft.
- Pixelprüfung des echten Hauptfensters: keine alten Navy-Farbwerte
  (`#12172B`, `#16213E`, `#1E2746`, `#2A2A4A`) und keine alte
  blaugraue Auswahlfarbe. Einzelne Kundenzeile vollständig sichtbar,
  Menü ein-/ausklappbar, Badge erhalten, Light-/Dark-Wechsel geprüft.
- Ruff und gezielte strikte mypy-Prüfung der sieben geänderten
  Quellmodule ohne Fehler. Figma-Variablen erfolgreich aktualisiert.
- BrowserStack und Playwright sind kein Ersatz für native Qt-Tests;
  keine Cloud-Testsession oder produktiven externen Aktionen.


## Phase 1 — gemeinsame Komponenten

- Die bisher rechnungsbezogenen SVG-Icons und Buttonrollen sind in
  `ui/widgets/actions.py` ausgelagert. `ActionButton`, verwaltete
  Standarddialog-Buttons und die Toolbar können sie mit Dark-/Light-Rollen
  verwenden; die Rechnungsansicht nutzt dieselbe Implementierung.
- Gemeinsame Karten mit Tastaturfokus, kompakter Tabellen-Dichte (opt-in),
  Formular-/Filterhilfen, Statuschips, Detailpanel, Suchfeedback und
  aufklappbaren Bereichen. Alte blaue Suchbanner entfernt.
- Startseite verwendet eine responsive Kartenstruktur; Gutscheine,
  Ausgabenprüfung und XW-Copilot sind zusätzlich direkt erreichbar.
- Einstellungen: vertikal scrollbare Tabs, kompakte Formpanels, unabhängige
  Systemspalten, semantische Statuschips und Mail-Vorlage mit separaten
  Aktionen für Vorschau/Speichern/Test. Die Eingabe- und Preview-Bereiche
  sind ohne horizontales Überlaufen erreichbar.
- Generische Bestätigungs-, Fortschritts- und Textdialoge verwenden
  gemeinsame Aktionen; lange Bestätigungstexte scrollen. Unreleased-Dialoge
  nutzen die gemeinsamen Buttons, bestehende Rollen und Signalverbindungen
  bleiben. PDF-Vorschau wird mit unverändertem synthetischen Dokument geprüft.
- Figma: [04 · Gemeinsame Desktop-Komponenten](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=11-240)
  ergänzt die bestehende Vorlage um Karten, Formularfeld, Statusfeedback
  und Dialogbeispiel. Bestehende Rollen und Variablen bleiben gebunden.

### Phase-1-Prüfung

Native Testfälle: `tests/ui/test_desktop_phase1.py` (Startseite,
Einstellungen, gemeinsame Komponenten, Dialoge und PDF-Vorschau).
Die Größen 1380×960 und 1060×680 sind die Inhaltsflächen der Zielgröße
1600×1000 bzw. 1280×720 nach Abzug Navigation/Statusleiste. Geprüft werden
Tastaturnavigation, lange Texte, Scrollen, Disabled, Theme-Wechsel,
Abbruch/Schließen und PDF-Dokumentintegrität. Die Screenshots sind
synthetisch; keine produktiven Anmeldungen oder Schreibaktionen.

**Abnahme Phase 1:** 432 Tests bestanden (gesamte Desktop-UI-Suite,
Design-Token-Vertrag, OSS-Darstellung und sevDesk-Invoice-Client).
Die vier nativen Phase-1-Prüfungen bestanden zusätzlich bei 100 %
und 150 % effektiver DPI-Skalierung (125-%-Host mit Faktor 0,8/1,2).
Ruff ohne Fehler, strikte gezielte mypy-Prüfung von 24 Quellmodulen
ohne Fehler. Der native Screenshot-Test deckt Theme-Wechsel, lange
Bestätigungstexte, Abbruch und PDF-Integrität ab.
BrowserStack/Playwright sind für diese native Qt-Aufgabe kein Ersatz;
keine Cloud-Tests. Weiterer modulinterner Dialogumbau folgt in Phase 2–5.

Screenshots (Windows, 125 %):

- [Startseite kompakt](design-rollout/phase1/home-1060.png)
  und [groß](design-rollout/phase1/home-1380.png)
- [System](design-rollout/phase1/settings-0-1060.png),
  [START-Daten](design-rollout/phase1/settings-1-1060.png),
  [Mail-Templates](design-rollout/phase1/settings-2-1060.png),
  [Light](design-rollout/phase1/settings-light.png)
- [Bestätigung](design-rollout/phase1/dialog-confirm.png),
  [Fortschritt](design-rollout/phase1/dialog-progress.png),
  [Text](design-rollout/phase1/dialog-text.png),
  [PDF](design-rollout/phase1/dialog-pdf.png)

**Status: Phase 1 abgeschlossen. Phase 2 folgt.**

## Phase 2 — tägliches Geschäft

- Gutscheine: kompakte 28-px-Zeilen und 30-px-Header, Betrag rechts,
  flexible Kunden-/Hinweis-Spalten, vollständige Werte per Tooltip und
  schließbares, scrollbar aufgebautes Detailpanel zur ausgewählten Zeile.
- CRM: klare Direktaktionen mit gemeinsamen Icons, schmale ID-/UID-/Telefon-
  und flexible Name-/Mail-Spalten; Duplikat-Scan und Zusammenführen bleiben
  getrennt, die bestehende Master-Auswahl und Bestätigung bleiben erhalten.
- Produkte: drei getrennte Aktionsgruppen (Quellen/Abgleich, Datenpflege,
  Druck/Bestand); Druck ohne Buchung und Produktion mit Buchung sind
  ausdrücklich getrennte Direktaktionen. Kurze Tabellenspaltenbeschriftungen
  sind von den internen Feldschlüsseln entkoppelt, damit die Zeilenaktionen
  unverändert funktionieren. Lange Namen und IDs sind vollständig im Tooltip.
  Inventur- und Massenänderungsdialoge nutzen dieselben Aktionsrollen.
- Offene Sendungen, Käufernotizen, Nachsendungen, offene Drucke, PLC, offene
  Überweisungen, Lageralarme, Käufernotiz-Lieferschein, Zusatzrechnung und
  Kunden-Nachbetreuung, digitale Lizenzen, Sonderauftrag, QR, Druck- und
  Erstattungsdialoge verwenden gemeinsame Icon-Aktionen bzw. Dialogbuttons.
  Bestätigungen/Abbruch, Signalverbindungen und bestehende Schutzlogik bleiben.
  In der Versand-Produktliste sind Zusatzspalten horizontal scrollbar.
- Print Center: kompakter 40-px-Zeilenstandard als begründete Ausnahme für
  eingebettete Mengeneingabe und Druckaktionen. PDF, Einstellungen und Druck
  sind getrennte, explizite Aktionen; Favoriten und sichtbare Controls bleiben
  erhalten. Druckartikel- und Druckdetailsdialoge nutzen gemeinsame Buttons.
- Neutrale Auswahlfarbe gilt auch für aktive QListWidget-Zeilen. Die
  fachliche Status-/Präsenzfarbcodierung bleibt unverändert.
- Figma: [05 · Tägliches Geschäft · Desktop](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=12-250)
  ergänzt die Vorlage mit Master-Detail, separaten Direktaktionen und
  Drucksteuerung; bestehende Farbvariablen und Buttoninstanzen wiederverwendet.
  Keine Library- oder Code-Connect-Veröffentlichung.

### Phase-2-Prüfung

**402 UI-Tests bestanden**, einschließlich neuer nativer Tests für die
Arbeitslisten, Print Center, Druckartikel, offene Sendungen und Käufernotiz.
**106 gezielte Unit-Tests bestanden** (Tokenvertrag, CRM, Produktfelder/Brand,
Inventur, Print Center, PLC, Käufernotiz, Erstattung, Kunden-Nachbetreuung).
Ruff sauber; striktes gezieltes mypy für 31 Quellmodule ohne Fehler.
Die zwei neuen nativ gerenderten Prüfungen bestanden auch bei 100 und 150 %
effektiver DPI-Skalierung (125-%-Windows-Host mit QT_SCALE_FACTOR 0,8/1,2).
Die Screenshot-Daten sind synthetisch; keine produktiven Versand-, Druck-,
Zahlungs- oder Bestandsschreibaktionen. Der Versanddialog benötigt eine
scrollbare Zusatzspaltenansicht; Print- und Inventurzeilen mit eingebetteten
Editiercontrols sind absichtlich höher. Spezialcontrols (Datumswahl,
mehrstufige Warnbestätigung, native Tabellen-Editoren) behalten ihre Funktion
und werden in Phase 5 nochmals auf allgemeine Konsistenz überprüft.
BrowserStack/Playwright wurden nicht als Ersatz für native Qt verwendet.

**Visuelle Belege (Windows, 125 % sofern nicht angegeben):**

- [Gutscheine](design-rollout/phase2/gutscheine-1060.png), [CRM](design-rollout/phase2/crm-1060.png)
- [Produkte kompakt](design-rollout/phase2/produkte-1060.png), [groß](design-rollout/phase2/produkte-1380.png), [Light](design-rollout/phase2/produkte-light.png), [150 %](design-rollout/phase2/produkte-1060-150.png)
- [Print Center](design-rollout/phase2/print-center-1060.png), [Druckartikel](design-rollout/phase2/druckartikel-1060.png)
- [Sendungen](design-rollout/phase2/sendungen-1280.png), [100 %](design-rollout/phase2/sendungen-1280-100.png), [Käufernotiz](design-rollout/phase2/kaeufernotiz-1280.png)
- [Figma-Ansicht](design-rollout/phase2/figma.png)

**Status: Phase 2 umgesetzt und getestet; Phase 3 folgt.**

## Phase 3 — Finanzen und Reporting

- Ausgabenprüfung: die mandantenspezifischen Navy-Flächen und übergroßen
  Bildbuttons sind entfernt. Zeitraum, Filter und Belegaktionen bilden
  getrennte Zeilen. Die Tabelle nutzt 32-px-Zeilen (Beleg-/Kategorie-Delegates),
  flexible Verwendungszweck-Spalte und numerische Betragssortierung;
  gespeicherte Spaltenbreiten bleiben beim Laden erhalten. Manuelle und
  gemeinsam finanzierte Ausgaben verwenden die gleiche semantische Betragsfarbe.
  Rechnungsabruf: scrollbares Formular und drei getrennte Aktionsgruppen
  (Verbindung/Portal, Abruf/Verlauf/Abbruch, manueller Import); Provider-Menü
  bleibt ein Menü für echte Alternativen. Der manuelle Ausgabendialog ist kompakt.
- Zahlungsclearing: Analyse, Buchung und Korrektur sind explizite Aktionen;
  Monatsreset bleibt als Gefahr-Aktion abgesetzt. Warnung und Fehler sind
  auf Betrag/Status begrenzt, statt helle Flächen über dunklen Tabellen zu legen.
  Auswahl, Filter, Freigabe und Abbruch bleiben funktional unverändert.
- Der gemeinsame DataTable-Delegate stellt semantischen Text mit Theme-Tokens
  dar, auch wenn Qt-QSS sonst die Foreground-Rolle überschreibt. Dunkel/hell
  haben kontrastgerechte Varianten; Statuswerte und Beträge bleiben lesbar,
  auch ohne Farbwahrnehmung. Keine neuen fachlichen Statuswerte.
- Mollie und Gutscheine nutzen denselben `DailyQueueView` mit kompaktem
  Master-Detail, unveränderten Datenquellen und Service-Schlüsseln.
- Steuern: neutraler UVA-Betragsbereich mit Warnakzent; Berechnen, sevDesk,
  UVA und ZM sind klar beschriftete, getrennte Aktionen. EU-OSS hat eigene
  Export-/Zahlungsauftrag-/Abgabebestätigungs-/Portal-Aktionen. Die bestehenden
  Bestätigungen sowie Blocker vor Export/Abgabe bleiben unverändert. Bei kleinen
  Fenstern liegen die Aktionszeilen oben, weitere Details sind scrollbar.
- Statistik: sichtbare KPI-Karten, rechtsbündige Zahlen und einheitliche
  Euro-/Dezimalformate. Die drei vorhandenen Statistikdarstellungen sind
  Tabellen, keine neuen Diagramme oder fachlichen Kennzahlen wurden eingeführt.
- Provisionen: kompakte Navigation, getrennte Filter-/Export-/Kopieraktionen,
  flexible Textspalten, scrollbarer Abrechnungsbereich mit weiterhin sichtbaren
  Übersichts-/Produktlisten; Berichte, Berechnung und Export unverändert.
- Figma: [06 · Finanzen & Reporting · Desktop](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=13-296)
  ergänzt die Standardvorlage um die KPI-Darstellung, semantische Finanzstatus,
  UVA-Betragskarte und getrennte Buchungs-/Korrekturaktionen. Die vorhandenen
  Farbvariablen und Buttons wurden wiederverwendet, keine Library veröffentlicht.

### Phase-3-Prüfung

- 366 gezielte Unit-Tests (Steuern, Clearing, Ausgaben, Statistik, Provisionen,
  Tokenvertrag) bestanden. Vier zusätzliche Flow-Clearing-Web-Fassadentests
  bestanden isoliert; der kombinierte Lauf hatte zweimal einen nativen
  Windows-Zugriffsfehler im unveränderten SQLite-/Web-Worker. Keine Web-Änderung;
  diese Tests wurden deshalb in einem isolierten Prozess wiederholt.
- 40 neueste gezielte Tests zu nativen Finanzoberflächen, Rechnungsabruf
  und Wüdara-Ausgaben bestanden. Die zwei nativen Phase-3-Screenshot-Tests
  bestanden zusätzlich bei 100 und 150 % effektiver DPI-Skalierung (125-%-Host,
  QT_SCALE_FACTOR=0,8/1,2). Die Arbeitsflächen wurden bei 1380×960 bzw.
  1060×680 logischen Pixeln gerendert (Hauptfenster 1600×1000 / 1280×720);
  Rechnungsabruf 950×680, manuelle Ausgabe 600×430. Scrollen, lokale Auswahl,
  Tastaturfokus, Disabled und Dark-/Light-Statusfarben sind geprüft.
- Ruff und striktes gezieltes mypy (17 Quellmodule) ohne Fehler. Es wurden
  ausschließlich isolierte Testdaten benutzt und keine produktiven Abgaben,
  Zahlungsbuchungen, Portalabrufe oder Datenänderungen ausgeführt.
- CodeScene ist weder als autorisiertes verfügbares Tool noch als CLI
  vorhanden; lokale statische Prüfung, pytest-qt und Windows-Screenshots
  wurden verwendet. BrowserStack/Playwright waren für native Qt nicht geeignet.

**Visuelle Belege (Windows, 125 % sofern nicht angegeben):**

- [Ausgabenprüfung](design-rollout/phase3/ausgaben-1060.png), [Rechnungsabruf](design-rollout/phase3/rechnungsabruf.png), [Neue Ausgabe](design-rollout/phase3/ausgabe-neu.png)
- [Zahlungsclearing](design-rollout/phase3/clearing-1060.png), [Light](design-rollout/phase3/clearing-light.png), [150 %](design-rollout/phase3/clearing-1060-150.png), [Mollie](design-rollout/phase3/mollie-1060.png)
- [UVA](design-rollout/phase3/steuern-1060.png), [100 %](design-rollout/phase3/steuern-1060-100.png), [EU-OSS](design-rollout/phase3/steuern-1-1060.png)
- [Statistik](design-rollout/phase3/statistik-1060.png), [Webshop](design-rollout/phase3/statistik-1-1060.png), [PLC](design-rollout/phase3/statistik-2-1060.png), [Provisionen](design-rollout/phase3/provisionen-1060.png)
- [Figma-Ansicht](design-rollout/phase3/figma.png)

**Abnahme Phase 3: 404 UI-Tests bestanden (gesamte native UI-Suite, finaler Stand).**
Phase 3 ist umgesetzt und getestet; Phase 4 folgt.

## Phase 4 — Medien und Werkzeuge

- Layout: alle elf Tabs sind im kompakten Fenster erreichbar. Dateinamen-Generator
  mit getrenntem Editor und Scan, aufklappbaren Erkennungsregeln und kompakten
  Tabellen; Cover und Beispielseiten mit eindeutigen Aktionen und unveränderter
  Dokumentvorschau. QR-Serien und QR-Einstellungen nutzen scrollbare Formulare,
  kompakte Tabellen und semantische Link-/Fehlerfarben. ISBN-Status als Statuschip.
- Marketing und Notensatz teilen den `IdeaWorkspace` mit kompakter Liste,
  Detailformular und getrennten Stores. Keine Änderung der Content-Studio-
  Zielarchitektur, kein Eingriff in das geschützte historische Archiv.
- WuedaraMusi: kompakter Master-Detail-Arbeitsplatz und gemeinsame Aktionen.
- XW-Copilot: kompakte Historie, getrennte Outlook-/Ingress-Konfiguration,
  Scroll-Fallback und semantische Fehler-/Erfolgstexte; Serviceverhalten unverändert.
- Figma: [07 · Medien & Werkzeuge · Desktop](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=16-333)
  verwendet die bestehenden Variablen, Buttons und Formularbausteine. Dokumente,
  Vorschau und Artwork behalten ihre Eigenfarben; keine Library-Veröffentlichung.

### Phase-4-Prüfung

- 136 gezielte Unit-Tests bestanden (Layout, PDF/Cover, QR, Dateinamen,
  Ideen-Stores, Copilot, Content-Archiv und Tokenvertrag); eine Warnung.
- 16 gezielte UI-Tests bestanden, einschließlich echter isolierter Ideen-Stores,
  Tab-Erreichbarkeit, Scrollen, Light-Theme und unveränderter Test-PDF.
- Drei native Phase-4-Tests jeweils bei 100 %, 125 % und 150 % effektiver DPI;
  Arbeitsflächen 1380×960 und 1060×680 logische Pixel (Hauptfenster 1600×1000
  bzw. 1280×720); QR-Dialoge 1280×720. Skalierung 100/150 % per Qt-Faktor auf
  125-%-Windows-Host. Ausschließlich synthetische Daten und lokale Vorschauen.
- Ruff und striktes mypy für 16 Quellmodule erfolgreich. CodeScene nicht
  autorisiert verfügbar; BrowserStack/Playwright sind kein Ersatz für native Qt.

**Visuelle Belege (Windows, 125 % sofern nicht angegeben):**

- [Layout-Dateinamen](design-rollout/phase4/layout-4-1060.png), [100 %](design-rollout/phase4/layout-4-1060-100.png), [Beispielseiten](design-rollout/phase4/layout-5-1060.png), [Cover](design-rollout/phase4/layout-8-1060.png), [ISBN](design-rollout/phase4/layout-9-1060.png), [QR-Serien](design-rollout/phase4/qr-batch.png), [QR-Einstellungen](design-rollout/phase4/qr-settings.png)
- [Marketing](design-rollout/phase4/marketing-1060.png), [Light](design-rollout/phase4/marketing-light.png), [Notensatz](design-rollout/phase4/notensatz-1060.png), [WuedaraMusi](design-rollout/phase4/wuedara-0-1060.png), [150 %](design-rollout/phase4/wuedara-0-1060-150.png), [Copilot](design-rollout/phase4/copilot-0-1060.png), [groß](design-rollout/phase4/copilot-0-1380.png)
- [Figma-Ansicht](design-rollout/phase4/figma.png); weitere Tab-Screenshots im [Phase-4-Verzeichnis](design-rollout/phase4/).

**Abnahme Phase 4: 407 UI-Tests bestanden (gesamte native UI-Suite, finaler Stand).**
Phase 4 ist umgesetzt und getestet; Phase 5 folgt.

## Phase 5 — Konsolidierung und Abschluss

- Der gemeinsame Tokenvertrag umfasst nun auch logische Button-, Icon-, Radius-,
  Zeilen- und Headergrößen. `set_text_role` stellt neutrale und semantische
  Inline-Texte im Dark- und Light-Theme ohne wiederholte lokale Farb-QSS bereit.
- Die gemeinsame Fortschrittsanzeige und der Lade-Overlay verwenden Messing
  und eine neutrale Abdunklung. Der PLC-Erfolgsoverlay hat keine alte Navy-Fläche
  oder helle Karte im Dark-Theme mehr; die Erfolgsmeldung bleibt semantisch mint.
- Das Hauptfenster unterscheidet Laden und einen fehlgeschlagenen Modulaufbau.
  Fehler zeigen verständliche Modulnamen und eine explizite Wiederholungsaktion;
  keine automatische Wiederholung von Schreibaktionen.
- Vorkasse, Nachlieferungen, Nachdrucke, Stornos und Sonderauftrag sind konsolidiert:
  gemeinsame Aktionsrollen, kurze Icon-Beschriftungen, semantische Beträge/Status,
  kompakte Tabellen und Scroll-Fallback. Der Sonderauftrag passt jetzt in 820×600
  logische Pixel mit dauerhaft erreichbarem Aktionsfooter. Fachliche Freigaben,
  Warnungen und Abbruch-/Schutzregeln bleiben erhalten.
- Rechnungen: Kundenname im kompakten Hauptfenster nicht mehr auf wenige Zeichen
  zusammengeschoben; mindestens 128 logische Pixel, sofern erforderlich mit
  horizontalem Scrollen zu den übrigen Aktionen. Bei ausreichend Platz bleibt
  die Kundenspalte flexibel. Vollständiger Name weiterhin über Tooltip/Detail.
- Print Center bleibt eine native Qt-Oberfläche mit gemeinsamen Buttons und
  Tabellen; der alternative native Product-Hub-Starter ist ebenfalls geprüft.
  Die Weboberfläche selbst wurde nicht verändert.
- [Figma · 08 · Konsolidierung](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=18-387)
  mit editierbaren Dialog-/Statusbeispielen, vorhandenen Komponenten und
  gebundenen Variablen. Die 27 vorhandenen Dark-Variablen stimmen mit den
  Code-Rollen und Standardmaßen überein; keine Library-Veröffentlichung.

### Visuelle Belege der Konsolidierung

- [Fehler mit Wiederholung](design-rollout/phase5/module-error.png), [Ladezustand](design-rollout/phase5/module-loading.png), [Progress](design-rollout/phase5/progress.png), [Overlay](design-rollout/phase5/loading.png), [Bestätigung](design-rollout/phase5/confirm.png).
- [Vorkasse](design-rollout/phase5/vorkasse.png), [Nachlieferungen](design-rollout/phase5/nachlieferungen.png), [Nachdruck](design-rollout/phase5/reprint.png), [PLC-Erfolg](design-rollout/phase5/plc-success.png), [Stornos](design-rollout/phase5/stornos.png), [Sonderauftrag](design-rollout/phase5/sonderauftrag.png), [Digital](design-rollout/phase5/sonderauftrag-digital.png), [Produktprüfung](design-rollout/phase5/produkt-pruefung.png), [Steuerfehler](design-rollout/phase5/steuer-fehler-details.png).
- [Status Dark](design-rollout/phase5/status-dark.png), [Light](design-rollout/phase5/status-light.png), [Product-Hub-Starter](design-rollout/phase5/product-hub-launcher.png), [Figma](design-rollout/phase5/figma.png).
- [Gesamtabnahme](DESKTOP_DESIGN_ACCEPTANCE.md) enthält Testzahlen, visuelle
  Prüfmatrix, begründete Ausnahmen und die geprüften Rollout-Commits.

**Abnahme Phase 5:** 414 UI-Tests und zwei Token-Tests im letzten vollständigen Lauf bestanden; 2180 Unit-Tests, 24 Integrationstests und je 20 DPI-Prüfungen bei 100/150 %. 351 native Screenshots ohne alte Navy-Pixel. Alle Phasen abgeschlossen; siehe Gesamtabnahme.

## Nachtrag – Feinschliff Startseite & Rechnungen (06.12.2026)

Die native Detailverbesserung mit Dashboard-Icons, Versanddatum-Spalte,
verbindlichem Datums-Klick im Run, ±-Korrektur, responsiven Analysepanel-Aktionen
und differenziertem Druck-/Fulfillmentstatus ist in [RECHNUNGEN_DESIGN.md](RECHNUNGEN_DESIGN.md)
inklusive der Test- und Screenshotbelege dokumentiert. Die Gesamtabnahme oben bleibt
historischer Nachweis; der Feinschliff baut auf ihrem Designstandard auf.
