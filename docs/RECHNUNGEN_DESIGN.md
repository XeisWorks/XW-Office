# Rechnungen — Desktop-Designstandard „Graphit & Messing“

**Stand:** 06.12.2026 · Windows / PySide6 · Rechnungen und gemeinsame Desktop-Designgrundlage

Die gemeinsame Farbquelle ist [`design_tokens.py`](../src/xw_office/ui/design_tokens.py); rechnungsbezogene Komponenten stehen in
[`design.py`](../src/xw_office/ui/modules/rechnungen/design.py). Die globale Einführung folgt dem [Desktop-Rolloutplan](DESKTOP_DESIGN_ROLLOUT.md).
Die [editierbare Figma-Standardvorlage](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo)
enthält eine Dark-Variablenkollektion, Farbpalette, 14 Buttonvarianten, Icons,
drei Tabellenzeilenzustände, Produktzeile und die beiden Zustände des
Analysepanels. Die Vorlage ist eine lokale Designbibliothek, nicht als
Team-Library oder Code Connect veröffentlicht. Figma und die Screenshots
enthalten ausschließlich synthetische Beispiele.

## Vergleich und Entscheidungen

| Vorbild | Beobachtung | Konsequenz für XW-Office |
|---|---|---|
| [Linear, UI-Refresh 2026](https://linear.app/now/behind-the-latest-design-refresh) | Neutrale, leicht warme Grautöne, leichtere Trennungen, weniger visuelles Rauschen, konsistent platzierte Aktionen. | Graphit statt stark gesättigtem Navy; Gold bleibt als bewusster XW-Akzent; keine dominanten Rahmen oder Vollflächen für normale Aktionen. |
| [Atlassian Design, Color](https://atlassian.design/foundations/color) und [Tokens](https://atlassian.design/components/tokens/) | Semantische Farbrollen und Zustände statt individuell eingefärbter Widgets; Textkontrast ist Bestandteil der Gestaltung. | Eine Palette in Python und Figma, Amber für offene Aufgaben, Mint für Erfolg, Rot für kritische Aktionen, neutrale Zeilenauswahl. |
| [IBM Carbon, Data table](https://www.carbondesignsystem.com/building-blocks/core/components/data-table/guidelines) | Dichte Tabellen, getrennte globale/zeilenbezogene Aktionen, konsistente Zeilenhöhen. | 28 logische Pixel als Kompromiss zwischen Carbon XS (24) und S (32); Zahlen rechts; kleine feste Spalten und Kunde als flexible Restbreite. |
| [Microsoft Fluent, Button](https://learn.microsoft.com/en-us/fluent-ui/web-components/components/button) | Akzent-, neutrale und leichtgewichtige Aktionen; unterschiedliche Priorität statt einer gleich gewichteten Reihe. | START als einzige primäre globale Aktion. Neutral für Navigation, Warnstil für offene Arbeitsvorräte, STOP rot nur wenn verfügbar. |

Das Erscheinungsbild ist eigenständig und für die täglich sehr dichte
Windows-Arbeitsoberfläche ausgelegt; keine fremde Oberfläche wird nachgebaut.

## Farbrollen

| Rolle | Hex | Verwendung |
|---|---|---|
| Canvas | `#17191D` | Arbeitsfläche, normale Tabellenzeilen |
| Surface | `#1E2126` | Nebenpanel, abwechselnde Zeile, Toolbar |
| Raised | `#272B32` | Header, neutrale Buttons, Menüs |
| Border | `#363C45` | feine Grenzen |
| Text | `#EEF0F3` | Primärtext |
| Muted | `#AEB7C4` | Sekundärtext, Beschriftungen |
| Brass | `#E1BF76` | Markenakzent, START, Fokus |
| Selection | `#3E3D3A` | durchgehende ausgewählte Tabellenzeile |
| Success | `#79D6AA` | bezahlt/erledigt/tatsächliches Versanddatum |
| Warning | `#EFC478` | offen/geplant/Handlungsbedarf |
| Danger | `#F39A9A` | kritische Aktion bzw. Störung |

Rechnerischer Kontrast (WCAG-Formel, Vorder-/Hintergrund): Primärtext auf
Canvas 15,42:1; Sekundärtext auf Surface 7,97:1; ausgewählter Text 9,51:1;
START-Text auf Brass 9,69:1; Warnbutton 8,17:1; STOP 6,63:1.
Deaktivierter Text auf Surface ca. 4,50:1. Das ist eine Prüfung ausgewählter
Farbpaare, keine umfassende Barrierefreiheitszertifizierung. Statusfarben
werden durch Symbole, Texte, Tooltips und vorhandene Statusbeschreibungen
ergänzt; Farbänderungen verändern keine fachlichen Status.

## Buttons und Menüs

- Einheitliche 30 px Schaltflächen, 5 px Radius, 16 px selbst gezeichnete
  skalierbare Linienicons, kurze Beschriftung, Tooltip mit genauer Funktion.
  Roboto wie im vorhandenen Qt-Material-Theme. Neutrale, primäre, Warn- und
  Gefahr-Rollen mit Hover-, Fokus-, Pressed- und Disabled-Zustand.
- Globale Aktionen (Aktualisieren, Entwurf, Statistik, Sonderauftrag,
  START, STOP) bleiben direkt. Arbeitsvorräte werden in einer separaten,
  ruhigen Zeile mit Anzahl gezeigt. Keine Funktionsänderung an START/STOP.
- **Labels:** Menü, da Adresslabel und PLC-Label zwei verschiedene,
  bewusst auszuwählende Vorgänge sind.
- **Drucken:** Menü bleibt; kein versehentlicher Druck durch einen
  voreingestellten Standard. Rechnung, Versandlabel, PLC-Label, archivierte
  Packlisten und Noten/Produkte bleiben verfügbar.
- **PDF:** Split-Button — Hauptfläche öffnet direkt die Rechnungs-PDF;
  Pfeil öffnet die übrigen Dokumente und Paketnachweise. Häufige lesende
  Aktion ohne Umweg.
- **sevDesk**, **Wix**, **Kundenmail**, **Senden**, **Stornos & Gutschriften**:
  direkte Aktionen mit Icon und kurzer Beschreibung. Wix bleibt an einen
  bestätigten Order-Kontext gebunden; vorhandene Versandbestätigung bleibt.
- **Sendungen & Packlisten:** Menü mit bestehenden Untergruppen für mehrere
  archivierte Labels/Packlisten. Keine zusätzlichen künstlichen Klicks.
- Zeilenaktionen bleiben direkt, icon-only als begründete Ausnahme in
  sehr dichten Symbolspalten; vollständige Bedeutung über bestehende
  Tooltips. Status-Chips verwenden zurückhaltende farbige Konturen.

## Rechnungsliste und Analysepanel

| Spalte | Startbreite (logische Pixel) |
|---|---:|
| sevDesk | 99 |
| Wix | 62 |
| Datum | 76 |
| Status | 48 |
| Betrag | 90 |
| Kunde | flexibel; verbleibende Breite |
| Hinweise | 88 (bis fünf Symbole) |
| Aktionen | 80 |
| Fulfillment | 138 |
| START | 51 |

Keine teure inhaltsbasierte Neuberechnung über große Datenmengen.
Kundennamen werden bei Bedarf abgeschnitten und bleiben vollständig im
Tooltip sichtbar. Alle Symbolspalten folgen der Zeilenauswahl.

Das rechte Panel ist 350–560 logische Pixel breit, mit 5 px Splittergriff.
Der Rechnungskopf enthält Nummer, Betrag, Datum, Status und **Versand**.
Weitere Informationen können bei Bedarf ausgeklappt werden; die
Versandadresse wächst bis zu sechs Zeilen und bleibt auch bei längeren
Adressen scrollbar. Aktionen sind im 3-Spalten-Raster gruppiert.
Die laufende Kundentabelle bemisst ihre Höhe am tatsächlichen Qt-Textdokument. Die Produktliste belegt nur die Höhe vorhandener Produkte, bis zu fünf
Zeilen ohne inneres Scrollen. Die offene Analyse zeigt sechs Kennzahlen in
drei Zeilen statt sechs, die Historie behält ihre Tabs, und leere
Kundenbereiche benötigen weniger Höhe.

**Versanddatum:** bewusst keine zusätzliche Rechnungsspalte. Die
Versand-Historie enthält tatsächliche und geplante Daten, aber nicht
zwingend lückenlos für jede (insbesondere historische) Rechnung. Eine
Spalte würde bei vielen Altbelegen leer bleiben und den Kundenplatz
verringern. Im immer sichtbaren Kopf wird das tatsächlich erfasste Datum
bevorzugt, andernfalls das geplante, andernfalls „Nicht erfasst“ angezeigt.
Es wird kein Rechnungs-/Lieferdatum als Versanddatum ausgegeben.
Die bestehende Eingabe/Korrektur in der START-Historie bleibt erhalten.

## Native Vorschau

Mit synthetischen Testdaten, tatsächlichem Qt-Material-Theme und Windows-DPI:

- [Ausgewählte Rechnung, 1366 × 860 logische Pixel](rechnungen-design/rechnung.png)
- [Kompaktes Fenster, 1280 × 720 logische Pixel](rechnungen-design/kompakt.png)
- [Offene Analyse, alle Warteschlangen sichtbar](rechnungen-design/uebersicht.png)

## Testwerkzeuge und Abnahme

Siehe [TEST_TOOLS.md](TEST_TOOLS.md). Für diese Änderung ist die native
Qt-Prüfung maßgeblich. BrowserStack und Playwright werden nicht als Ersatz
für eine native Windows-Oberfläche eingesetzt; keine Cloud-Testsession,
keine produktiven Logins, keine schreibenden externen Aktionen. CodeScene
war weder als verbundenes Tool noch als lokal verfügbares Kommando
vorhanden; stattdessen gezielte statische Prüfung mit Ruff und mypy sowie
die UI-/Funktionsregressionstests.

Die neue pytest-qt-Prüfung rendert die wirklich verwendeten Widgets:
1366 × 860 und 1280 × 720 logische Pixel; lange Adressen/Produkt- und
Kundennamen, alle neun Warteschlangen mit dreistelligen Zählern,
Scrollbarkeit, sichtbare Versandstatus einschließlich geplant/tatsächlich/
nicht erfasst, direkte PDF-Aktion per Klick und Tastatur, Druckmenü,
deaktivierte Aktionen, Symbol- und Spaltenbreiten. DPI-Prüfung mit
125 % regulär sowie 150 % über `QT_SCALE_FACTOR=1.2` auf dem Windows-Host.
Screenshots wurden lokal visuell geprüft.

Reproduktion:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/ui/test_rechnungen_view_smoke.py -k invoice_desktop_layout_dark -q
$env:QT_SCALE_FACTOR = '1.2'
$env:XW_INVOICE_SCREENSHOT_SUFFIX = '-150'
.\.venv\Scripts\python.exe -m pytest tests/ui/test_rechnungen_view_smoke.py -k invoice_desktop_layout_dark -q
```

Die Testbilder werden in `.tmp/invoice-desktop-*.png` erzeugt; die
Referenzbilder oben wurden aus diesem Lauf übernommen.

**Abnahme vom 06.12.2026:** 195 Tests über Rechnungen, Suche,
Download-Links, Warteschlangen/Badges, DataTable, sevDesk-Client und
Versand-/Druck-/Überweisungs-/Vorkasse-Dialoge bestanden. Der zusätzliche
native Screenshot-/Layouttest bei 150 % bestand ebenfalls. Ruff und
gezielte strikte mypy-Prüfung der fünf betroffenen Quellmodule ohne Fehler.

## Desktop-Feinschliff – 06.12.2026

- Rechnungs- und Versanddatum sind benachbarte, kompakte Spalten mit eigenen SVG-Header-Icons, Tooltip und zugänglicher Bezeichnung. Die Hinweis-Spalte entfällt; die bisherigen Fachhinweise und Datenquellen wurden nicht gelöscht.
- Versanddatum im Run: Ein Klick auf das angezeigte Datum bestätigt exakt dieses Datum (nicht pauschal heute). ± verändert das Datum um einen Kalendertag. Vor der Bestätigung wird damit der vorgeschlagene Termin angepasst; danach wird der bestätigte Versandtermin geändert. Änderungen laufen im Hintergrund über den atomaren Versanddatums-Ledger und aktualisieren Run-Historie, Rechnungsliste und Detailpanel erst nach Erfolg. Das Wort „geplant“ wird nicht dargestellt. START-Auswahl allein bestätigt keinen tatsächlichen Versand; die bisherige Ausland-Sammellogik bleibt erhalten.
- In der Detailansicht stehen kleine ±-Buttons und bei noch unbestätigtem Termin eine Bestätigungsaktion zur Verfügung. Mint = bestätigt, Amber = noch zu bestätigen, Strich = kein Datum. Beim Aktualisieren werden Versanddaten erneut gelesen.
- Aktionen: vier Spalten / zwei Zeilen bei breitem Panel, drei Spalten bei schmalem Panel. `STORNO` ersetzt die lange Bezeichnung, `WIX` öffnet die echte Order-Dashboard-URL bei bestätigter Wix-Referenz. Bei noch nicht aufgelöstem bzw. fehlendem Wix-Bezug bleibt der Button sichtbar, aber deaktiviert. sevDesk nutzt das vorhandene Logo aus `icons/`. Direkte Aktionen und bestehende Druck-/PDF-Menüs bleiben getrennt. Produktliste oben ausgerichtet.
- Die drei Listenaktionen besitzen Post-Markenlogo, kontrastreiche Zoll- und Nachlieferungs-Glyphen; jedes Symbol hat einen eigenen Tooltip. Fulfillment: sechs unterscheidbare Symbole mit individuellen Status-Tooltips, inklusive Rechnung als Drucker und Produktbereitstellung als Paket statt irreführendem Drucker.
- Druckstatus-Befund: Im lokalen `xw_office.log` wurden rein lesend 134 erfolgreiche Rechnungs-, 115 Produkt-, 133 Adresslabel- und 16 weitere Labeldruck-Dispatches gezählt (zusätzlich 5 Adresslabel-Fehler). Die aggregierten Job-Metriken sind kein Einzelnachweis je Rechnung. Der bisherige Produktstatus `product_ready` ist kein physischer Drucknachweis; außerdem verdeckte die Darstellung bestätigte Flags ohne Run-Zeitstempel. Erledigte Flags werden nun als bestätigt angezeigt, fehlende Nachweise bleiben neutral und werden nicht als gescheitert oder nie gedruckt interpretiert. Keine nachträgliche Erfindung von Druckstatus, kein produktiver Druck oder Versand ausgelöst.
- Startseite: 14 unterschiedliche, skalierbare modulbezogene Linienicons (26 logische Pixel) aus dem bestehenden gemeinsamen SVG-System. Keine zusätzliche Icon-Font-/Drittbibliothek notwendig. Figma-Referenz mit editierbaren Glyphen und Komponenten: [09 · Dashboard-Icons & Rechnungen](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=23-403).

### Prüfung

415 UI-Tests (vollständige native Suite), 195 gezielte Unit-Tests bestanden. Vier gezielte UI-/DPI-Prüfungen bei 100 und 150 % zusätzlich bestanden; danach die erweiterte Bildprüfung mit schmalem und breitem Panel und Run-Ansicht bei allen drei effektiven DPI-Stufen wiederholt. 125-%-Host mit Qt-Skalierungsfaktor 0,8/1,2. Ruff und striktes mypy der sechs geänderten Quellmodule ohne Fehler. Native Qt-Screenshots, ausschließlich synthetische Daten. Kein BrowserStack/Playwright-Ersatz für PySide6.

- [Startseite kompakt](design-rollout/refinement-2026-12-06/home-1060.png), [groß](design-rollout/refinement-2026-12-06/home-1380.png)
- [Rechnungen breit](design-rollout/refinement-2026-12-06/invoice-desktop-wide.png), [kompakt](design-rollout/refinement-2026-12-06/invoice-desktop-compact.png), [150 %](design-rollout/refinement-2026-12-06/invoice-desktop-compact-150.png), [Run-Datum](design-rollout/refinement-2026-12-06/invoice-desktop-run.png)
- [Figma-Ansicht](design-rollout/refinement-2026-12-06/figma.png)
