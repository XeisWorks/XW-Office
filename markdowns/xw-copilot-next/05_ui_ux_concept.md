# 05 · Die Antwort zuerst

## Drei Entwürfe für dieselbe Mail

| Konzept | Reihenfolge | Stärke | Nachteil |
|---|---|---|---|
| A · Direkt zum Text | Betreff, Bestellzeile, Editor, Werkzeuge, Prüfung, Hauptaktion | Ohne Ansichtswechsel schreiben und prüfen | Bei vielen Fragen zusätzliche Detailansicht nötig |
| B · Zuerst die Fragen | Zahlung und Versand einzeln klären, dann Text | Gut für Reklamationen und widersprüchliche Quellen | Bei einfachen Antworten nimmt die Liste dem Editor Höhe |
| C · Text, Fakten und Stil | Drei Reiter über einem Arbeitsbereich | Klare Trennung bei langen Details | Fakten können aus dem Blick geraten, zusätzlicher Wechsel |

**A als Standard.** Bei mehrdeutigen Treffern die betroffenen Fragen aus B einblenden. Bei langen Belegen eine Detailansicht wie in C öffnen. Nach dem Schließen Cursor, Auswahl und Text erhalten. Die Arbeitsfläche ist auch ohne KI benutzbar. Zum Vergleich stehen die [isolierte HTML-Demo](XW-CoPilot_Prototyp.html) und das [Vektorblatt mit 16 Ansichten](XW-CoPilot_Taskpanes.svg) bereit. Die HTML-Demo simuliert alle Aktionen. Die native Figma-Abnahme steht aus.

## Konkreter Fall

„Ist das Geld da und wurde das Heft verschickt?“ Die Zeile **#12345 · Versand offen** öffnet die beiden Nachweise mit Zeitstand. „Zahlung eingegangen“ ist eine bestätigte Information aus dem Belegsystem. „Keine Versandbestätigung“ lässt den tatsächlichen Versandzeitpunkt offen.

> Hallo Anna,
>
> deine Zahlung ist bei uns eingegangen. Für dein Heft liegt noch keine Versandbestätigung vor.
>
> Soll ich für dich nachfragen?
>
> Viele Grüße

Die Signatur gehört genau einmal in die fertige Antwort. „2 von 2 Fragen geklärt“ bedeutet, dass auch eine offen benannte Unsicherheit sachgerecht beantwortet wurde. Bei fehlender Prüfung steht dort „Text prüfen“. Ein leerer Entwurf bleibt gesperrt.

## Aktionen und Platzbedarf

| Aktion | Fluent-Symbol | Verhalten |
|---|---|---|
| Antwort öffnen | Arrow Reply | Read, nur Antwort an den geprüften Absender, kein Senden |
| Einfügen | Clipboard Paste | Compose am Cursor, andere Strategie vorher anzeigen |
| Entwurf öffnen | Edit | neue Mail mit bestätigtem Betreff und Empfänger |
| Kürzer | Text Collapse | eine neue Version, Zahlen und Einschränkungen bewahren |
| Ton | Edit | Du, Sie oder bisherige Anrede nur für diesen Fall |
| Sprache | Translate | Zieltext sichtbar machen und erneut prüfen |
| Rückgängig | Arrow Undo | nur die lokale Textversion zurückholen |
| Verlauf, Vorgaben, Mehr | Clock, Settings, More Horizontal | Tooltip, zugänglicher Name und sichtbarer Fokus |
| Zuordnung ansehen | Link | Vorschau vor `Zuordnen`, unabhängig vom Antworttext |

Keine Senden-Schaltfläche und kein Versandpfeil für die Übergabe. Die Hauptaktion bleibt im Fußbereich. Ein eigener Klick reicht bei geprüftem automatischem Vorschlag, zwei bei manuellem Start. Klickpfade sind Entwurfsziele. Für Aktionen mit Nebenwirkung entfällt keine Bestätigung.

## Layoutvertrag bei 640 px Höhe

| Breite | Nutzbreite nach 2 × 12 px | Werkzeugleiste | Geschätzte Mindestbreite der Leiste |
|---:|---:|---|---:|
| 280 | 256 | Kürzer, Ton ohne Symbol, Zurück, Mehr | 195 |
| 320 | 296 | Kürzer, Ton, Zurück, Mehr | 218 |
| 360 | 336 | zusätzlich Sprache | 311 |
| 400 | 376 | gleiche Reihenfolge, mehr Abstand | 311 |
| 480 | 456 | breiteres Textfeld, einspaltig | 311 |

Mindestbreiten sind rechnerische Vorprüfungen mit Inter Bold 12 px, Symbolen und Abständen. Sie ersetzen keinen Screenshot im Host. Die eigentliche Abnahme misst per DOM den sichtbaren Anteil des Textfeldes sowie die Unterkante der Hauptaktion. Vor Festlegung eines numerischen Leistungsziels den **Bestand bei gleichen Breiten** messen. Unter geringer Höhe nur den Inhaltsbereich scrollen, bei vergrößerter Schrift Leiste umbrechen und Details nach „Mehr“ verschieben. Lange Fehlermeldungen mit lesbarem Volltext und neuem Versuch. Kein Abschneiden von Nummern, Zielen oder Sperrgründen.

## Zustände und Bedienung

- **Keine Auswahl, Laden, Fehler.** Neue Mail anbieten, eine laufende Anfrage abbrechbar anzeigen, bei Ausfall Text bewahren. Gesperrte Antworten nennen den Grund. Bei einem Wechsel keine alten Texte unter neuem Betreff zeigen.
- **Bearbeiten.** Schnellaktionen arbeiten auf der sichtbaren Version. Nach manueller Änderung eine neu ankommende Variante separat anbieten. Vor der Übernahme den tatsächlichen Zieltext prüfen. Keine doppelte Signatur, keine doppelte Anrede. Ganze Mail ersetzen nur nach zusätzlicher Vorschau.
- **Profil.** In Outlook nur fallbezogene Vorgaben und Automatikschalter. Versionen, freigegebene Beispiele, Widerruf, Vorlagen und Zuständigkeiten zentral verwalten. Eine gemeinsame private API beliefert die Verwaltungsansicht und den Editor.
- **Tastatur.** Normale Tab-Reihenfolge, Enter oder Leertaste am fokussierten Button, Escape schließt das Menü und stellt den Fokus wieder her. Enter im Editor bleibt Zeilenumbruch. Keine globalen Sendekombinationen. Statusänderungen über `aria-live`, Fehler mit Fokusziel, keine reine Farbcodierung.
- **Gestaltung.** Graphit, warmes Weiß, Messing als Akzent und Mint ausschließlich bei positiver Prüfung, angelehnt an [Desktop](../../docs/DESKTOP_DESIGN_ROLLOUT.md). Heller Modus mit dunklem Primärbutton, dunkler Modus mit hellem Messingbutton. Segoe UI im Host, Inter als Designersatz. Hoher Kontrast und Systemfarben separat testen. [Microsoft-Designregeln](https://learn.microsoft.com/office/dev/add-ins/design/add-in-design) und [Fluent UI](https://learn.microsoft.com/en-us/office/dev/add-ins/quickstarts/fluent-react-quickstart) selektiv nutzen. Einzelne [Fluent-SVGs](https://github.com/microsoft/fluentui-system-icons/blob/main/packages/svg-icons/README.md) mit MIT-Hinweis genügen. Ein Frameworkwechsel benötigt einen messbaren Vorteil.
