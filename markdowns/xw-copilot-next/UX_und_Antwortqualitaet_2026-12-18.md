# XW-CoPilot · kompakter Outlook-Arbeitsplatz und Antwortqualität

## Anlass und Ziel

Der installierte Stand zeigt im Taskpane einen zweiten Produkttitel, den Mailbetreff, Absender und Kontoadresse, eine große Sprachauswahl und mehrere erklärende Texte. Bei schmalen Breiten beginnt die eigentliche Antwortarbeit erst nach langem Scrollen. Das Pilotlayout war beim produktiven Build deaktiviert. Ziel ist eine unmittelbar produktiv sichtbare kompakte Oberfläche, dunkel unabhängig vom Office-Farbschema, mit deutscher Lesefassung oben und einem editierbaren Entwurf aus kurzen Stichworten. Die bestehenden Sicherheits- und Fachverträge gelten weiter.

## Recherche und Entscheidungen

- [MailMaestro Quickstart](https://www.maestrolabs.com/tips/quickstart-guide-on-using-mailmaestros-ai-email-assistant) und [MailMaestro Zusammenfassung](https://www.maestrolabs.com/ai-email-summary) zeigen den Nutzen einer dauerhaft erreichbaren Navigation und einer fokussierten Schnellantwort. XW-CoPilot verwendet eine eigene dunkle Oberfläche mit den vorhandenen XW-Flow-Farben, drei kurzen Tabs und einem kompakten Eingabefeld. Eine Zusammenfassung ist für den aktuellen Auftrag optional; eine vollständige einklappbare Lesefassung unterstützt die konkrete Antwort besser.
- [Microsoft Taskpane-Design](https://learn.microsoft.com/en-us/office/dev/add-ins/design/task-pane-add-ins) und [Navigation](https://learn.microsoft.com/en-us/office/dev/add-ins/design/navigation-patterns) empfehlen schmale, leicht auffindbare Navigation, kurze Bezeichnungen und Tests bei 320 CSS-px. Die Outlook-Titelleiste trägt bereits den Add-in-Namen. Antwort, Fall und Aktionen erhalten getrennte, dauerhaft auffindbare Ansichten. Ein Zahnrad öffnet Einstellungen und das Buch Antwortwissen. Die Tabs bleiben bei einem Mailwechsel nutzbar; eine Antwortaktion öffnet wieder den Editor.
- [WAI-ARIA Tabs](https://www.w3.org/WAI/ARIA/apg/patterns/tabs/) und [WCAG 2.2](https://www.w3.org/TR/wcag22/) liefern das Tastatur- und Fokusmodell sowie Mindestzielgröße und Kontrast. Prüfung bei 280–480 CSS-px, mit heller und dunkler Hostvorgabe sowie kurzen und langen Übersetzungen. Der Editor bleibt unabhängig von der Länge der Lesefassung erreichbar.
- XW-Flow-Figma, Datei `lkfNPfNcrT4s5cNJ1vPwiw`, Node `3:293`, am 18.12.2026 erneut visuell gelesen. Dunkler Hintergrund, neutrale Flächen, dezente Trennlinien, violetter Primärbutton, kompakte Navigation. Die Referenz ist eine Flow-Aufgabenansicht; die Mailoberfläche wird passend zum Outlook-Kontext gestaltet.
- [Goethe-Institut zu beruflichen E-Mails](https://www.goethe.de/prj/mwd/ta/deu/tzs/email/ber.html) und [Du/Sie](https://lernen.goethe.de/deutschonline/A1/PDF/DE/deutschonline_Redemittel_und_Grammatik_1-18.pdf#page=2) stützen knappe, höfliche, situationsgerechte Anrede, Pronomen und Gruß. Explizites Du/Sie hat Vorrang; Titel und Nachname nur bei gesicherter Zuordnung, sonst neutrale Anrede. Der Absendername wird intern verwendet. Fehlende Geschlechtsinformation darf nicht zu einer erfundenen Anrede führen.
- [Microsoft Office.js Body](https://learn.microsoft.com/en-us/office/dev/add-ins/outlook/insert-data-in-the-body) und [ReplyFormData](https://learn.microsoft.com/en-us/javascript/api/outlook/office.replyformdata) unterstützen gezielte Übergabe in den Outlook-Entwurf. Outlook übernimmt die vorhandene Signatur. Der gemeinsame serverseitige Mail-Assistant behält für Web/Graph seinen bisherigen Signaturvertrag; Outlook erhält explizit einen signaturfreien Ausgabemodus. Der Server prüft den exakt einzufügenden Text. Kein automatischer Versand.
- [DeepL Translate API](https://developers.deepl.com/api-reference/translate/request-translation) unterstützt automatische Quellsprachenerkennung und registerabhängige Übersetzung über `prefer_less`/`prefer_more` mit Fallback auf den Standard. Der tatsächliche deutsche Entwurf bestimmt die Anredeform der Ausgangsübersetzung. Der alternative OpenAI-Übersetzungspfad erkennt bei fehlender lokaler Sprache die Quelle in strukturierter Form. Sehr kurze oder gemischte Mails bleiben bewusst korrigierbar.

## Umsetzung und Abnahme

1. Standardoberfläche ohne Produktdoppelung, Mailbetreff, Absender/Kontoadresse, Statusfloskeln oder unnötige Überschriften. Übersetzung erscheint automatisch für fremdsprachige Nachrichten am Anfang des Antworttabs; bewusst korrigierbare Sprache, kein stilles Deutsch bei Unsicherheit. Kurzes Eingabefeld, Enter zum Erzeugen, gut sichtbarer Primärbutton und editierbarer Entwurf. Nur Fehler, laufende Vorgänge und relevante Warnungen anzeigen.
2. Fallkarte und Fachaktionen bleiben über Tabs erreichbar. Bereits erstellte Entwürfe bleiben bei Tabwechsel erhalten. Kontextwechsel invalidiert Schreiboperationen; vorhandene fallbezogene Schreibfreigaben bleiben separat abgesichert.
3. Signaturmodus in Prepare, Revise und Check ergänzen. Kontextgerechte Anrede, Ton und Länge, explizite Stichwortabsicht vor Standardbaustein. Eine Ablehnung beantwortet die konkrete Frage, ohne neue Gründe, Termine, Behauptungen oder Zusagen. Für Outlook keine starre, sprachabhängige Überschreibung der Modellantwort mit einem PDF-Prüftext. Identische Anforderungen für die Überarbeitung und Übersetzung.
4. Reproduzierbare lokale Qualitätsfälle mit kurzen Eingaben, deutschsprachiger formeller und vertrauter Kommunikation, internationalen Anfragen, unbekannten/generischen Namen, Signatur, inkompatiblen Modellausgaben, Mehrfachfragen und Mailwechsel. Provider nur mit synthetischen Testdaten und autorisierten Dev-Zugängen. Einschränkungen echter Outlook-Abnahme offen dokumentieren.
5. Backend kompatibel testen und ausrollen, danach UI. Vitest, Playwright, schmale Screenshots, Build, Typen und Lint. Main/CI/Railway-Build prüfen. Ergebnisse und offene Live-Prüfungen folgen unten.

## Ergebnis

Die neue Navigation ist die reguläre Standardoberfläche. Das frühere Pilotlayout-Flag ist für die visuelle Oberfläche entfallen. Dark Design gilt bereits ab dem Laden des Dokuments, auch wenn Outlook selbst hell eingestellt ist. Der bestehende Add-in-Titel in der Outlook-Titelleiste bleibt erhalten; im Taskpane gibt es keinen zweiten Titel. Die Fallansicht und unabhängige Aktionen schließen den Antworteditor nicht, dessen DOM und Inhalt beim Tabwechsel erhalten bleiben. Das Antwortwissen ist über das Buch und die Diagnose über das Zahnrad erreichbar. Im Compose-Modus ist sicheres Voranstellen des Antworttexts Standard; vollständiges Ersetzen des Bodys ist in der Oberfläche entfallen. Der Read-Reply-Hostaufruf erhält HTML-kodierten Klartext mit expliziten Zeilenumbrüchen. Signaturblock durch Outlook, kurze Grußformel als Bestandteil der freigegebenen Antwort.

### Gemessener Vorher-/Nachher-Vergleich

In derselben synthetischen Testmail, Chromium 320 × 640 CSS-px, helles Hostschema. Der alte Standard stammt aus dem bisherigen Rollback-Testbuild. Die neue Oberfläche wurde mit identischen API-Fixtures gerendert.

| Element (Y-Koordinate ab Taskpane-Oberkante) | Vorher | Nachher |
|---|---:|---:|
| Beginn der deutschen Übersetzung | 561 px | 90 px |
| Stichwort-Eingabe | 725 px | 245 px |
| Beginn des Antworteditors | 809 px | 328 px |
| Unterkante der Antwortaktion | 1136 px | 630 px |

Die Stichwort-Eingabe beginnt 480 px früher, der Editor 481 px früher. Die Antwortaktion ist innerhalb des 640-px-Sichtbereichs dauerhaft sichtbar. Bei sehr langen Lesefassungen bleibt das Übersetzungsfeld intern scrollbar und einklappbar. Fünf Breiten bis 480 CSS-px, auch bei 480 px Höhe, wurden geprüft. Die Sprachwahl ist kompakt, normalerweise automatisch gesetzt und bei Bedarf manuell änderbar. Eine verspätete Providererkennung gewinnt gegen eine provisorische Modellannahme. Die Übergabe wartet auf diese Erkennung; bewusst korrigierte Sprache und manuelle Entwurfsänderungen bleiben erhalten.

**Bildbelege mit ausschließlich synthetischen Daten**

- [Identische Testmail vorher](ux-2026-12-18/before-320-foreign.png) und [nachher](ux-2026-12-18/after-320-foreign.png).
- [Tatsächlich öffentlich ausgelieferter Build, mit synthetischem Entwurf](ux-2026-12-18/production-320-foreign.png).
- [280 px, deutsche Mail](ux-2026-12-18/local-280-de.png) und [320 px, lange Lesefassung](ux-2026-12-18/local-320-en-long.png).
- [BrowserStack Windows 11 / Edge 280 px](ux-2026-12-18/edge-280-light.png) und [420 px](ux-2026-12-18/edge-420-dark.png).

### Antwortqualität und Tests

Ein explizites „nein“ bleibt eine Ablehnung auch bei einem fehlerhaften Modellvorschlag. Die frühere sprachabhängige Überschreibung eines englischen/tschechischen PDF-Entwurfs durch einen pauschalen Prüftext ist im Outlook-Modus entfallen. Ein korrekt passender Modelltext mit Anrede „Lieber Dominik,“ bleibt erhalten. Bei einem tatsächlich bekannten `Herr Muster` lautet der formelle Ersatz „Sehr geehrter Herr Muster,“. Mehrdeutige Namen erhalten eine neutrale Anrede. Überarbeitungen behalten eine Ablehnung und bereinigen doppelte Anreden. Registerkonflikte werden als kurze Prüfwarnung angezeigt. Outlook-Anfragen tragen in Prepare, Revise und Check den expliziten Modus `signature_mode: outlook`. Der Web-/Graph-Standard mit serverseitiger Signatur hat weiterhin seine ursprünglichen Tests. Die Qualitätsprüfung verweigert den kanonischen Signaturblock im Outlook-Ausgabemodus. Kein generierter Entwurf enthält dadurch den automatischen Firmen-Signaturblock.

Zwei geprüfte synthetische Antworten für die Stichworteingabe `nein` bei einer PDF-Notenanfrage. Die vertraute Fassung stammt aus einer kontrollierten Modellantwort, die formelle Fassung aus dem deterministischen Rückfallpfad.

> Lieber Dominik,
>
> leider kann ich dir die Noten nicht als PDF schicken.
>
> Viele Grüße

> Sehr geehrter Herr Muster,
>
> leider können wir Ihnen die angefragten Noten nicht in digitaler Form zur Verfügung stellen.
>
> Mit freundlichen Grüßen

| Prüfung | Tatsächliches Ergebnis |
|---|---|
| Python | 212 fokussierte Mail-Assistant-, Graph-Reply-, Signatur-, Flagged-Mail- und Business-Action-Tests bestanden. Neue Outlook-Ton-/Anrede-Suite 33/33 nochmals separat. Sie enthält sieben Quellsprachen, formelle und vertraute Fälle, Ablehnung, Modellwiderspruch, generische Namen, falsche Anrede, Revision und exakte Signaturprüfung. |
| Provider-Fixtures | DeepL-Register in beide Richtungen des Formalitätsparameters und OpenAI-Quellsprachenermittlung bei unklarer lokaler Erkennung geprüft. Testdaten synthetisch und Provideraufrufe abgefangen. |
| Add-in | `npm ci`, 52/52 Vitest, 17/17 Playwright seriell. Darunter zehn Kombinationen aus fünf Breiten und zwei Hostschemata, Sprache vor/nach verspäteter Erkennung, Enter mit „nein“, Tabwechsel mit Entwurf, exakte Freigabe, unveränderter Empfänger, Fallkarte und interne Aktionen. TypeScript, ESLint, Vite-Build erfolgreich. |
| BrowserStack | Windows 11 / Edge, 280/320/360/420 CSS-px jeweils mit hellem und dunklem Hostschema. Zweiter Lauf auf finalem Commit 8/8, kein horizontaler Überlauf, 175 CSS-px sichtbare Mindesteditorhöhe bei langer Lesefassung, fixierte Antwortaktion, stets dunkles Design. Lokaler, portbeschränkter Tunnel mit Doppler `xw-office/dev` beendet. |
| Update, Office.js und DPI | Bestehendes reproduzierbares Skript `review-2026-12-18/checks/rollback-and-host-fixtures.cjs` erneut vollständig erfolgreich. Gleiches Origin mit v1-v2-v1, Eingabeschutz, DPR 1/1,25/1,5/2, Fokus/Escape, getrennte Fenster, Shared-Mailbox-Sperre und Offline-Diagnose. |
| Manifest und Abhängigkeiten | Vorhandene Produktiv-XML und lokale XML validiert, unveränderte ID und Version. `npm audit --omit=dev` 0 Schwachstellen. `npm ci` meldet wie im Ausgangsstand 27 Hinweise in den Dev-Abhängigkeiten. Die Abhängigkeiten wurden unverändert verwendet. |
| Repository | Ruff, geänderte Python-Zeilen, OpenAPI/Frontend-Vertragsprüfung (5 Interfaces), Markdown-/Quellencheck und staged Gitleaks redacted erfolgreich. |

Die vollständige CI des finalen Codes [Flow `d32fcd2`](https://github.com/XeisWorks/XW-Flow/actions/runs/50293416613) ist erfolgreich. Backend (1550 bestanden, 5 übersprungen; 95 PostgreSQL-Fälle bestanden), Add-in (17 Browserjourneys), Secret-Scan, Docs-Contracts und PWA inklusive 92 Browserjourneys in 24,3 Minuten sowie separatem Offline-/Reconnect-Test sind grün. Eine Live-Qualitätsmessung des LLM erfordert autorisierte Testschlüssel. In Doppler `xw-office/dev` sind die BrowserStack-Zugänge vorhanden. OpenAI-/DeepL-Testschlüssel fehlen. Die Modellantworten in den gezielten Tests sind kontrollierte Fixtures. Der vorhandene allowlist-Graph-Livecheck verlangt einen echten Seed-Versand und blieb für diese UX-Prüfung aus. Es wurden weder echte Mails gesendet noch Kundendaten in Tests verwendet. Ein echter Outlook-Classic-Hosttest mit Benutzerpostfach und Outlook-Signatur ist weiterhin ein eigener Abnahmeschritt.

### Auslieferung

- Backend-Grundlage `77e5c980bb09c6046d661c5692ad2af1007b8de3` vor der UI ausgeliefert, Railway SUCCESS und HTTP 200 geprüft.
- Finaler Flow-Commit `d32fcd265c1ff1c6ebd1edd79f699de0ca42cc5d` auf `origin/main`, Railway SUCCESS für Add-in, Backend und Frontend. Der öffentliche Endpunkt `https://copilot.xeisworks.at/build.json` lieferte genau diesen SHA. Die API- und PWA-Adresse lieferten HTTP 200. Die unmittelbar folgenden Error-Level-Deploy-Logs zeigten 0 Add-in- und PWA-Einträge, 10 Flow-API-Einträge mit INFO-Präfix ohne weitere Fehlerzeilen.
- Der öffentlich ausgelieferte Einstieg `/` wurde mit einer synthetischen Office.js-Fixture und komplett abgefangenen API-Aufrufen geprüft. Hell eingestellter Host, tatsächlich dunkle Oberfläche, keine doppelten Titel, keine sichtbare Konto- oder Absenderadresse, automatisch Englisch, sichtbare Antwortaktion und korrekter Outlook-Signaturmodus im Request. Referenzbild oben. Keine echte Anmeldung oder Schreiboperation in Produktion.
- Die vorhandene Installation bleibt gültig. Taskpane schließen und erneut öffnen oder Outlook neu starten. Zahnrad zeigt `Build d32fcd265c1f`. Der visuelle Standard benötigt keine Pilotfreigabe. Die fachlichen Schreibfreigaben (interne Aufträge, Nachsendung, Remote-Druck) bleiben unabhängig von der Oberfläche konfiguriert.

### Bedienfolge im Arbeitsalltag

1. Mail in Outlook wählen. Bei Fremdsprache erscheint automatisch die deutsche Lesefassung oben.
2. `nein` oder andere Stichwörter eingeben und Enter drücken. Der deutsche Entwurf erscheint darunter, bereit zur Bearbeitung.
3. „Antwort öffnen“ wählen. Bei einer Fremdsprache den exakten übersetzten Text bestätigen. Outlook öffnet den Antwortentwurf mit seiner eigenen Signaturkonfiguration, der Versand bleibt beim Nutzer.
4. Bei Bedarf über „Fall“ die Fachinformationen oder über „Aktionen“ die übrigen Funktionen öffnen. Zur Antwort zurückkehren, der Entwurf derselben Mail bleibt erhalten.

## Stilpräzisierung und persönlicher Abschluss · 18.12.2026

Der Benutzer wünscht grundsätzlich eine freundliche, persönliche und etwas herzlichere Kommunikation. Bei einer passenden Anfrage oder Info beginnt der Entwurf mit einem natürlichen Dank. Bei einer Absage wird Bedauern ausgedrückt. Für eine abgelehnte Bitte um nachträglichen PDF-Versand von Noten gilt die vom Betreiber vorgegebene Unternehmensauskunft über die rechtlichen Gründe. Bei bereits lizenzierten Digitalprodukten, Downloadberechtigungen oder anderen PDF-Dokumenten wird diese Begründung nicht pauschal verwendet.

Der Outlook-Entwurf endet mit „Mit musikalischen Grüßen“ und dem passenden persönlichen Namen. Die Auswahl orientiert sich an der Originalnachricht.

| Ton der eingehenden Mail | Persönlicher Abschluss |
|---|---|
| Explizite vertraute Anrede als Berni | Berni |
| Persönliches Du und Vorname | Bernhard |
| Höfliche, geschäftliche Kommunikation | Bernhard Holl |
| Ausdrücklich formelle Anrede, etwa „Sehr geehrter Herr Holl“ | Mag. Bernhard Holl |

Der gewählte Name bleibt bei Revision und Übersetzung erhalten. Outlook übernimmt den Firmen-Signaturblock. Bei einer passenden vertrauten Absage ist auch „Sorry für die schlechten Nachrichten!“ vorgesehen; im Sie-Kontext wird das Bedauern höflich formuliert.

Flow-Commit `a694ebc1915f63922e91740b5e14813adace6608`. 219 fokussierte Backendtests bestanden, danach nochmals 57 gezielte Ton-/Prompt-/Übersetzungstests und 56 Ton-/Übersetzungs-/Signaturtests nach der abschließenden Normalisierung. 52 Vitest und 2 gezielte Playwright-Journeys bestanden. Vier Namensvarianten, rechtliche Begründung im passenden Fall, lizenziertes Digitalprodukt ohne pauschale Begründung, wärmere Formulierung, Namensbeibehaltung bei Revision und exakte fremdsprachige Übergabe sind mit synthetischen Testdaten belegt. Ruff und Geheimnisprüfung bestanden. Live-Modellprüfung in einer autorisierten Dev-Umgebung bleibt offen.

## Folgeauftrag zu Absatzstruktur, Navigation und gemeinsamem Antwortwissen

Der Benutzer meldet zusammengefallene Absätze in der freigegebenen englischen Antwort, wirkungslose Revisionsbuttons, eine zu harte Abgrenzung zum hellen Outlook und ein inaktives Stil-Labor. Diese Beobachtungen führen zu einem überarbeiteten Standardlayout und einer durchgängigen Formatprüfung.

- **Antwort:** Blaugrauer Hintergrund, leicht abgesetzte Lesefassung und gedämpfte violette Hauptaktion. Optionales dunkles Schieferschema unter Einstellungen. Übersetzung oben, Stichwörter und Entwurf direkt darunter. Der Editor wächst und schrumpft mit seinem Text; die Antwortaktion und die vier Navigationstabs bleiben erreichbar.
- **Überarbeitung:** `−` kürzt, `+` führt aus, 🙂 erhöht die Freundlichkeit und 😐 formuliert sachlicher. Beschriftung für Screenreader und Tooltip. Jede Aktion fordert eine neue Revision an. Bei ausgebliebener Modelländerung greift eine konservative Überarbeitung von Dank, Bedauern und Höflichkeitsformeln. Der Dialog meldet, wenn eine weitere sinnvolle Änderung ausbleibt. Du/Sie, Aussage, persönliche Grußformel und Entwurfsbearbeitung bleiben geschützt.
- **Übersetzung und Outlook-Übergabe:** Absätze und einzelne Zeilen werden getrennt übersetzt und anschließend mit den ursprünglichen Zeilentrennern zusammengesetzt. DeepL erhält den Gesamtzusammenhang und bis zu 50 Textsegmente je Request. Der alternative OpenAI-Pfad erwartet dieselbe Segmentanzahl. Eine Formatabweichung sperrt die Freigabe. Der Vorschautext erhält `white-space: pre-wrap`. HTML-Entwürfe verwenden maskierten Text und `<br>`; Reintext-Entwürfe verwenden CRLF. Direkt vor dem asynchronen Schreibvorgang wird die Empfänger-/Nachrichtenbindung erneut überprüft. Quellen: [DeepL Textübersetzung](https://developers.deepl.com/api-reference/translate/request-translation), [Microsoft Body-API](https://learn.microsoft.com/en-us/office/dev/add-ins/outlook/insert-data-in-the-body).
- **Vorgang:** Fall und Aktionen zusammengeführt. Fünf Icon-Kacheln für Fall, Druck, Vorlage, To-dos und Termin. Beim Öffnen der Druckansicht lädt die Druckstation automatisch. Die Fachabläufe verwenden ihre vorhandenen Schnittstellen und Freigaben.
- **Info:** Suchbare, einzeln editierbare Wissensbausteine mit Titel, Kategorie, Tags, Inhalt und Aktivstatus. Strukturierte Bausteine ermöglichen gezielte Wissensauswahl und unabhängige Revisionen. Allgemeingültige Anweisungen gehören in das persönliche Profil. Die vorhandenen zentralen Snippet-Endpunkte werden von XW-Flow und Outlook gemeinsam verwendet. Gleichzeitige Änderungen werden erkannt; lokale Eingaben bleiben beim Konflikt erhalten.
- **Einstellungen:** Allgemeine Anweisungen, Tonregeln, verbotene Formulierungen, Übersetzungsglossar und freigegebene Beispiele sind in beiden Clients editierbar. Ein Profil gehört zur angemeldeten Identität. Das Stil-Labor analysiert auch ungespeicherte Eingaben nach Klick auf „Analysieren“, zeigt die erkannte Anrede und Grußformel sowie Satzstil und Handlungsweise und speichert erst nach ausdrücklichem Speichern. Beispielantworten durch eine Zeile `---` trennen. Beide Oberflächen laden die gemeinsamen Daten erneut bei Rückkehr bzw. Fokus. Die Migration ergänzt zwei nullable Felder in Profil und Revisionshistorie. Ältere Clients dürfen diese Felder auslassen; vorhandene Werte bleiben erhalten. Die Flagged-Mail-Antworten der Flow-PWA nutzen ebenfalls das persönliche Profil.

Flow-Code `e2a9328891581f0e9341b0fa9d9205cc747caec6` auf `origin/main`.

### Gerenderte Ansichten mit synthetischen Daten

| Ansicht | Screenshot |
|---|---|
| Antwort, 360 CSS-px | [Standard](ux-2026-12-18/absatz-und-navigation/antwort-360.png) · [Dunkle Option](ux-2026-12-18/absatz-und-navigation/option-dunkel.png) |
| Übersetzungsfreigabe | [Französisch mit Absätzen](ux-2026-12-18/absatz-und-navigation/uebersetzungsfreigabe-360.png) |
| Vorgang | [Druckcenter](ux-2026-12-18/absatz-und-navigation/vorgang-druck.png) |
| Info | [Liste](ux-2026-12-18/absatz-und-navigation/info-liste.png) · [Ausgewählter Baustein](ux-2026-12-18/absatz-und-navigation/info-editor.png) |
| Einstellungen | [Stil-Labor](ux-2026-12-18/absatz-und-navigation/stil-labor.png) |
| BrowserStack Windows 11 / Edge | [320 CSS-px, helles Hostschema](ux-2026-12-18/absatz-und-navigation/edge-320.png) |
| Öffentliche Railway-Taskpane | [320 CSS-px, produktiver Build mit synthetischen API- und Office-Fixtures](ux-2026-12-18/absatz-und-navigation/production-320.png) |

### Abnahmebefunde

| Prüfung | Tatsächliches Ergebnis |
|---|---|
| Backend | 217 fokussierte Tests bestanden. Unter anderem zusammengefallene DeepL-Segmente mit strukturiertem Fallback, manuell gesetzter einfacher Umbruch vor dem Namen, vier Revisionsaktionen, Profilrevision und gemeinsame PWA-Profilverwendung. |
| Add-in | 54 Vitest und 18 Playwright-Journeys bestanden. 10 Breiten-/Hostschema-Kombinationen (280–480 CSS-px), dynamische Editorhöhe, vier tatsächlich geänderte Entwürfe mit korrektem Revisionsauftrag, Info-Konflikt, Stilvorschau, Fall-/Druckintegration, Übersetzungsfreigabe und exakter HTML-/Reintext-Writeback. TypeScript, ESLint, Vite und lokale/produktive Manifest-Validierung bestanden. |
| PWA | 7 Settings-Vitest, ein Playwright-Profilkonflikt, TypeScript, Produktionsbuild und PWA-Assetcheck bestanden. |
| BrowserStack | Windows 11/Edge, vier Breiten 280/320/360/420 CSS-px mit zwei Hostschemata, 8/8. Keine horizontale Überbreite, sichtbare Navigation und Antwortaktion, neuer Standard. Tunnel beendet. |
| Migration/Update | Isolierte SQLite-Historie upgrade/downgrade/upgrade bis `copilot_profile_rules_20261218`. Isoliertes PostgreSQL mit vorhandenen synthetischen Profil- und Historienzeilen ebenfalls vor/zurück/vor erfolgreich; die bestehenden Inhalte bleiben erhalten. Caddy-/Host-Fixture erneut bestanden: stabile URL, Hashwechsel, Rückweg, Eingabeschutz, DPR 1/1,25/1,5/2, Tastaturnavigation, Fenster- und Shared-Mailbox-Sicherheit, Offline-Diagnose. |
| Repository | Ruff, OpenAPI-/Frontend-Vertragsprüfung (5 Interfaces), Markdown-/Quellencheck und staged Gitleaks erfolgreich. |

Der erste parallele Browserlauf hatte drei Zeitüberschreitungen und einen erkannten Druckstations-Ladefehler. Der Ladefehler wurde behoben. Der vollständige serielle Lauf war anschließend zweimal erfolgreich. Der PWA-Profiltest wurde nach einer Zeitüberschreitung mit erzeugtem Dev-Bundle erneut erfolgreich ausgeführt. Die Testdaten und Providerantworten waren synthetisch; es wurden keine realen Mails, Bestell- oder Druckaufträge ausgelöst. Die produktive Classic-Installation und die tatsächliche LLM-/DeepL-Ausgabe im autorisierten Testpostfach bleiben eigene Abnahmeschritte. Die bestehenden Dev-Schlüssel für BrowserStack standen zur Verfügung; die autorisierten Dev-Modellschlüssel fehlten in der vorherigen Prüfung.

### Auslieferung des Folgeauftrags

- Railway-Backend, Flow-PWA und XW-CoPilot jeweils `SUCCESS` für `e2a9328891581f0e9341b0fa9d9205cc747caec6`. Öffentliche Add-in-Buildinformation identisch. HTTP 200 für beide Health-Endpunkte und die PWA. Die unautorisierte Profil-Konfigurationsabfrage liefert HTTP 401. Die neue Migration ist im Backend-Deploylog nachweisbar. Ein produktiver Flag-Override für persönliche Profile ist nicht gesetzt; der neue Standard aktiviert sie für authentifizierte Nutzer.
- Die öffentlich ausgelieferte Taskpane wurde mit synthetischen API- und Office.js-Fixtures erneut im Browser geöffnet. Blaugraues Schema, alle vier Fußnavigationselemente, automatische Sprache und sichtbare Antwortöffnung bestätigt. Die vorhandene Manifest-ID und HTTPS-URLs sind unverändert. Taskpane schließen und wieder öffnen. In `Einstellungen > Diagnose & Version` erscheint `Build e2a932889158`.
- Die vollständige [GitHub CI zum Code-Commit](https://github.com/XeisWorks/XW-Flow/actions/runs/50311534092) ist erfolgreich. Backend 1565 bestanden, 5 übersprungen; 95 gezielte PostgreSQL-Fälle bestanden. Add-in 18/18 Browserjourneys. PWA 91 Browserjourneys in 29,2 Minuten und separater Offline-/Reconnect-Test bestanden. Secret-Scan und Docs-Contracts sind grün. Die [XW-Office-CI](https://github.com/XeisWorks/XW-Office/actions/runs/50312285798) der Dokumentations- und Fixture-Änderungen ist ebenfalls erfolgreich.
