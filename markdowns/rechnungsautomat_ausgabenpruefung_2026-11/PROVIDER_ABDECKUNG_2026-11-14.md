# Anbieter- und Toolabdeckung

## Amazon Business: ausführbarer API-Pilot für XeisWorks (22.12.2026)

### Abrufgrenze und Duplikate

XeisWorks hat die Rechnungen bis einschließlich 30.11.2026 manuell abgerufen.
Der automatische Amazon-Abruf beginnt deshalb fest am **01.12.2026**.
Beim Öffnen des XeisWorks-Collectors ist dieser Beginn mit dem heutigen Tag
als Ende vorbelegt. Die Factory begrenzt auch einen früher gewählten Zeitraum
für Amazon auf diesen Stichtag. Der manuelle PDF-/ZIP-Import früherer Monate bleibt möglich.

Der Abruf fragt zusätzlich zu den Transaktionen die offiziellen Rechnungsnummern,
Ausstellungsdaten und Typen der Bestell-/Versandpositionen über die Reconciliation
API ab. Eine Bestellung mit vollständig bekannten Belegen vor dem Stichtag
benötigt keinen PDF-Bericht. Für relevante Rechnungen und Gutschriften entsteht
aus Marketplace, Bestell- beziehungsweise Konsolidierungsidentität, Rechnungsnummer,
Datum und Typ eine gehashte, stabile Beleg-ID. Die ID wird nach Abgleich der
expliziten Rechnungsnummer und des Datums im PDF im Journal und als Hash im
Archivdateinamen verwendet.

Sind sämtliche relevanten Beleg-IDs einer Bestellung bereits vorhanden und die PDFs
im OneDrive-Archiv bestätigt, wird kein neuer Amazon-Bericht und kein neuer
PDF-Download angefordert. Das gilt auch bei einem neuen lokalen Journal auf einem
zweiten PC mit demselben synchronisierten Archiv. Fehlende Dateien werden erneut
abgerufen, widersprüchliche Dateien als Konflikt gemeldet.

Bei fehlenden oder mehrdeutigen Rechnungsmetadaten sowie bei einer neu ausgestellten
Rechnung/Gutschrift zu einer bestehenden Bestellung bleibt der vollständige
Order-only-Bericht nötig. Amazon kann dabei ältere PDFs erneut übertragen.
Die Datumsgrenze, die bekannte Beleg-ID und der PDF-Inhaltshash verhindern
die erneute Archivierung erkannter Duplikate. PDFs mit ungeklärtem Datum bleiben
in der Prüfablage. Eine nachträgliche Inhaltsänderung bei derselben unveränderten
Rechnungs-ID ist ohne erneuten Providerabruf nicht erkennbar. Gleichzeitige Abrufe
auf mehreren PCs vor erfolgter OneDrive-Synchronisierung können dieselbe
Provideranfrage auslösen.

[Reconciliation-Rechnungsdetails](https://docs.business.amazon.com/docs/retrieving-invoice-details),
[EU Document API](https://docs.business.amazon.com/docs/downloading-invoices-in-eu-and-jp-regions).

### Implementierung und Bedienung

Die Bestandsaufnahme am 22.12. ergab einen vollständigen lokalen PDF-/ZIP-Import,
einen CLI-Piloten für eine bekannte Bestellnummer und eine gesperrte API-Route ohne
Factory. Die automatische Ermittlung der Bestellungen und der Abruf im Desktopdialog
haben gefehlt. Beide sind jetzt implementiert.

**Bedienung**

1. Ausgabenprüfung → XeisWorks → Rechnungen öffnen. Amazon Business ist vorbelegt,
   eine vorhandene aktive Amazon-Verbindung wird ausgewählt.
2. OneDrive-Ziel und Rechnungszeitraum prüfen. Die Route **Amazon API – Pilot:
   Rechnungen und Gutschriften** auswählen und die Verbindung einmal speichern
   beziehungsweise einen vorhandenen Entwurf aktivieren.
3. **Alle abrufen** starten. Der zentrale, für XeisWorks autorisierte LWA-Zugang wird
   über SecretService beziehungsweise die Doppler-Umgebung aufgelöst. Die drei
   benötigten Variablennamen sind unten dokumentiert. Fehlende Werte führen zu
   `AUTH_REQUIRED` und einer wiederholbaren Route. Der Benutzer autorisiert die
   Business-Anwendung in Amazon und hinterlegt ihre OAuth-Daten geschützt.

Die Reconciliation API ermittelt alle Seiten und eindeutige Marketplace-/Bestellpaare.
Der Suchbereich für Feed-Zeitstempel umfasst zusätzlich 31 Tage vor und nach dem
gewählten Zeitraum (maximal bis jetzt), um verspätet gemeldete Transaktionen
einzubeziehen. Ausschlaggebend für die Ablage ist das Rechnungsdatum im PDF.
Der Order-only-Aufruf der EU Document API lädt pro Bestellung die verfügbaren
Rechnungen und Gutschriften einschließlich Marketplace und Invoice Document Upload.
ZIP-Inhalte werden berichtsweise im Speicher gehalten. Die bestehende Pipeline
prüft, dedupliziert und archiviert die PDFs. Eindeutige Überschriften kennzeichnen
Rechnungen und Gutschriften. Mehrdeutige Belegarten oder Daten landen in der Prüfablage.
Zusätzliche Nicht-PDF-Einträge, fehlende Bestelldaten oder fehlgeschlagene Berichte
werden als Fehler angezeigt. Bereits ermittelte Bestellungen bleiben bei einem
teilweise fehlgeschlagenen Transaktionsabruf abrufbar.
Der Abruf zeigt den Bestellfortschritt und kann abgebrochen sowie erneut gestartet
werden. Die Default-Quote von 15 initialen Berichtserstellungen und ca. einer
weiteren pro Minute wird berücksichtigt. Bei umfangreichen Zeiträumen kann der Abruf
entsprechend dauern.

**Reifegrad und Vollständigkeit:** Die Registry führt die implementierte Amazon-Route
als `experimental`. Die explizite Aktivierung erlaubt den persönlichen Pilotlauf.
Der Dev-Doppler-Zugang enthält keine der drei erforderlichen LWA-Variablen. Ein
Live-Abruf und der Abgleich der Beleganzahl/Marktplätze/Datumsgrenzen/Gutschriften
mit dem echten Konto stehen aus. Die Reconciliation API liefert Feed-Daten, sodass
auch der 31-Tage-Puffer keine absolute Vollständigkeit für Rechnungsmonate garantiert.
Digitale Bestellungen sind von der EU Document API ausgenommen und müssen über
den Portalexport beziehungsweise PDF-Import ergänzt werden. Der manuelle
Monats-ZIP-Import ist weiterhin verfügbar. Cloud-Synchronisierung und der Abgleich
mit einem bestehenden separaten Fetcher sind offen.

Offizielle Spezifikation:
[Reconciliation API](https://docs.business.amazon.com/docs/reconciliation-api-v1-reference),
[EU Document API](https://docs.business.amazon.com/docs/downloading-invoices-in-eu-and-jp-regions),
[Berichtsquote](https://docs.business.amazon.com/reference/createreport).

## Amazon Business und Monatsabruf (Ausgangsstand 16.12.2026)

Der Dialog **Ausgabenprüfung → Rechnungen abrufen** hat einen Providerkatalog mit
18 Einträgen, Mandant und Rechnungszeitraum, eine gemeinsame PDF-Prüfung mit
Duplikaterkennung, lokale OneDrive-Ablage, eine Prüfablage für unklare Daten
sowie Laufverlauf und Wiederaufnahme für automatische Routen. Microsoft Graph
und Mollie haben Connector-Implementierungen. Im Katalog gibt es noch keine
als `verified` freigegebene Abrufroute. Für Graph zuerst ein Rechnungs-Postfach
mit bestätigten Absendern und echten PDF-Anhängen anbinden. Für Mollie einen
Zugang mit `invoices.read` prüfen. Danach die jeweils belegte Route für den
Monatsabruf freigeben.

Für den ersten Amazon-Monat in den **Beschaffungsanalysen → Berichte →
Bestelldokumente herunterladen** den gewünschten Zeitraum wählen und den
Export mit Umsatzsteuerrechnungen aus dem Download-Verlauf laden. In XW-Office
**Amazon Business – Käufe einschließlich Marketplace**, Mandant, Rechnungszeitraum
und OneDrive-Ziel wählen. Über **PDF / ZIP importieren** das ZIP direkt öffnen.
Die Anwendung prüft das Rechnungsdatum im PDF, überspringt Datumswerte außerhalb
des gewählten Monats und legt Belege mit unklarem Datum zur Prüfung ab.
Gutschriften separat exportieren und als `credit_note` importieren, damit die
Typzuordnung zur Auswahl passt. Für Einzelbelege stehen der PDF-Download im
Portal und derselbe Import zur Verfügung. Beim ersten echten Lauf die
Beleganzahl und Typen mit dem Portal abgleichen.
[Amazon Business zum Massendownload](https://business.amazon.de/de/blog/bulk-download).

Der Standardordner ist kontorelativ `OneDrive - XeisWorks\00 Finanzmanagement\02 Belege`.
Der Collector findet den registrierten Syncordner dieses Kontos auf dem aktuellen
PC. Alte absolute OneDrive-Einstellungen werden beim Öffnen auf das relative
Format umgestellt. Die Ablage darunter bleibt nach Mandant, Jahr, Monat und
Anbieter strukturiert. `xw-invoice-collection doctor` zeigt den lokalen Pfad
und prüft, ob der Ordner verfügbar ist.

Für die Automatisierung zuerst den Amazon-API-Zugang mit der Rolle
**Business Purchase Reconciliation** für das tatsächliche Konto einrichten.
Danach Bestellungen und Transaktionen über die Reconciliation API ermitteln
und deren PDF-Rechnungen und Gutschriften über die EU Document API beziehen.
Die im älteren Plan genannte Invoices API liefert strukturierte Daten für
periodisch konsolidierte japanische BCA-Konten. Digitale Bestellungen brauchen
laut Amazon einen eigenen Belegweg. Erst nach Abgleich am echten Konto
Marketplace-Rechnungen, Gutschriften, Monatsgrenzen, Wiederholung und
Zugriffsfehler abnehmen. Danach lässt sich der Abruf monatlich einplanen.
Dieser Abgleich ist auch Voraussetzung für das Ablösen eines vorhandenen
separaten Invoice-Fetchers.
[Amazon EU Document API](https://docs.business.amazon.com/docs/downloading-invoices-in-eu-and-jp-regions),
[Invoices API](https://docs.business.amazon.com/docs/invoices-api-overview).

### API-Zugang beantragen und ersten PDF-Abruf prüfen

Im [Amazon-Onboarding-Formular](https://pulse.amazon/application/JJBFV1ON?p=0)
den internen Buchhaltungsfall für **EU / Deutschland** angeben und **Reconciliation
API** sowie **Invoice / Document API** auswählen. Amazon prüft den Antrag und
weist die Rolle zu. Nach der Zusage einen privaten App-Client im Solution Provider
Portal einrichten und den Zugriff durch den Amazon-Business-Administrator
autorisieren. Das offizielle Amazon-MCP stellt technische Dokumentation bereit.
[Amazon-Onboarding](https://docs.business.amazon.com/docs/onboarding-overview),
[Autorisierung](https://docs.business.amazon.com/docs/step-1-authorize-your-amazon-business-api-apps),
[Amazon-MCP](https://docs.business.amazon.com/docs/amazon-business-integrations-mcp-server).

Nach der Autorisierung in Doppler `xw-office/prd` für den CLI-Abruf
`AMAZON_BUSINESS_LWA_CLIENT_ID`, `AMAZON_BUSINESS_LWA_CLIENT_SECRET` und
`AMAZON_BUSINESS_LWA_REFRESH_TOKEN` hinterlegen. Der Auftrag für eine
deutsche Bestellnummer nutzt direkt die Document API. Das PDF wird über
dieselbe Pipeline wie ein Portalimport geprüft und in denselben OneDrive-
Monatsordner geschrieben. `--month JJJJ-MM` begrenzt die Ablage auf den
angegebenen Rechnungsmonat. `--credits` ruft Gutschriften ab.

```powershell
doppler run --no-fallback --project xw-office --config prd --only-secrets AMAZON_BUSINESS_LWA_CLIENT_ID,AMAZON_BUSINESS_LWA_CLIENT_SECRET,AMAZON_BUSINESS_LWA_REFRESH_TOKEN -- .\.venv\Scripts\python.exe -m xw_office.services.invoice_collection.cli amazon-invoice --order-id 123-1234567-1234567 --tenant xw --month 2026-11
```

Der Abruf lässt den in Amazons EU-Dokumentation gezeigten CloudFront-Host zu.
Falls der produktive Report auf einem anderen Host liegt, muss dessen exakte
CloudFront-Adresse bestätigt und über `AMAZON_BUSINESS_DOCUMENT_HOST` an den
CLI-Prozess übergeben werden. Der CLI-Abruf ist mit simulierten Amazon-Antworten
geprüft. Die Monatsauswahl über alle Bestellungen und der Abruf im Dialog
setzen die Abnahme am echten Konto voraus.

`AMAZON_BUSINESS_MAIL` und `AMAZON_BUSINESS_PASSWORD` sind in `xw-office/prd`
vorhanden. Der Collector verwendet diese Werte derzeit nicht. Für die
automatische Route fehlen die freigegebene Anwendung und deren
Autorisierung für das Business-Konto. Die Registry kennzeichnet API- und
Browserroute weiterhin als `planned`.

## Stand der ursprünglichen Bestandsaufnahme

Stand: 14.11.2026. Diese Matrix erfasst Katalogeinträge und technische Reife. Sie belegt weder, dass der Benutzer alle genannten Konten besitzt, noch, dass ein Anbieter Dokumente für das aktuelle Abrechnungsfenster ausgestellt hat. „Verbindung unbekannt“ bedeutet: Keine nutzbare Konto-/Mailbox-Verbindung wurde aus Repository-Konfiguration oder Tests belegt.

## Vom Benutzer ausdrücklich genannte Abos

| Anbieter | Katalog / Konto | Offiziell dokumentierter Weg | Status im Collector | Nächster Nachweis |
| --- | --- | --- | --- | --- |
| BrowserStack | Katalogeintrag vorhanden; Kontoinhaber und Mailbox unbekannt | Anbieter sagt: Rechnung nach erfolgreicher Zahlung per E-Mail; zusätzlich Download unter Billing & Invoices (nur Account Owner). | Mail und Browser `planned`; kein Connector live verifiziert. | Mailroute mit geprüftem Absender und echter PDF; alternativ sichtbarer Owner-Login, Download und idempotenter Wiederholung. |
| Figma | Neu in Registry; Plan/Mandant unbekannt | Admin Billing enthält Invoice History; Figma beschreibt PDF-Download der Einzelrechnung. | Mailroute `planned`; keine Figma-spezifische Portalautomation. | Plan/Adminrechte feststellen; echte Rechnungs-PDF und Datum prüfen, Mail zuerst bevorzugen. |
| Slack | Neu in Registry; Workspace/Owner unbekannt | Billing History zeigt und lädt Billing Statements; jährliche berechtigte Workspaces können auf Rechnung umstellen. | Mailroute `planned`; Dokumentart noch zu prüfen. | Workspace und Owner bestimmen; klären, ob Beleg Rechnung, Kartenabrechnung oder Statement ist. |
| CodeScene | Neu in Registry; Produkt/Plan unbekannt | CodeScene dokumentiert Billing-Kontoseite; beim CodeHealth MCP wird Stripe Customer Portal mit E-Mail-Link für Invoice History verwendet. | Keine automatisierte Route; manueller Import. | Produktvariante und echter Belegtyp feststellen. Magic-Link nicht automatisieren; echten Download manuell importieren. |

## Bestehende Kataloganbieter

Alle unten genannten Konten bleiben bis zur lokalen Einrichtung und Liveprüfung „unbekannt“. Für jede aufgelistete Route ist die Registry-Maturity weiterhin `planned`; leere oder nicht implementierte Mailregeln dürfen nicht als abruffähig erscheinen.

| Anbieter-ID | Anbieter | Katalogrouten | Status |
| --- | --- | --- | --- |
| `mollie_fees` | Mollie Gebühren | Graph-Mail, Mollie API | `planned`; Advanced Access Token oder OAuth mit `invoices.read`; kein Sandbox-Testmodus für Invoices API |
| `google_cloud` | Google Cloud | Graph-Mail | `planned`; Konto/Billing-Export prüfen |
| `anthropic_api` | Anthropic API | Graph-Mail, Browser | `planned` |
| `anthropic_subscription` | Claude / Claude Code | Graph-Mail, Browser | `planned` |
| `stripe_fees` | Stripe eigene Gebühren | Browser | `planned` |
| `railway` | Railway | Browser | `planned` |
| `github` | GitHub | Graph-Mail, Browser | `planned` |
| `perplexity` | Perplexity | Graph-Mail, Browser | `planned` |
| `openai_chatgpt` | ChatGPT Abo | Graph-Mail, Browser | `planned` |
| `openai_api` | OpenAI Platform | Graph-Mail, Browser | `planned` |
| `google_ai_subscription` | Google AI / Gemini / Google One | Graph-Mail | `planned`; Google Login nicht automatisieren |
| `adsense_youtube` | AdSense / YouTube | keine | Einnahmen-/Auszahlungsnachweise; nicht als Ausgabe behandeln |
| `microsoft365` | Microsoft 365 | Graph-Mail, Browser | `planned`; Produkt- und Abrechnungsart prüfen |
| `amazon_business` | Amazon Business | API, Browser | `planned`; bestehendes Invoice-Fetcher-Verhalten bis Parität erhalten |

## Tools und Abonnements als Testmittel

Figma ist fuer diesen Backend-/PySide6-Task ohne Designreferenz kein notwendiges Implementierungswerkzeug. BrowserStack eignet sich nicht fuer die native PySide-Oberflaeche und wurde nicht eingebunden. Die aktuelle oeffentliche Slack-Suche und GitHub-MCP-Issue-/PR-Suche scheiterten am Start-Handshake des `codex_apps`-Servers; die lokale `gh`-Issue-/PR-Suche fuer `invoice collector` ergab keine passenden Treffer. Eine private Slack-Suche wurde nicht ausgefuehrt; keine Slack-Nachricht wurde gesendet. Fuer CodeScene ist in der verfuegbaren Toolliste keine Integration vorhanden. CodeScene und BrowserStack koennen bei einer spaeteren passenden Web-/Portal-Teststrecke erneut geprueft werden. Railway-MCP ist verfuegbar; der Collector bleibt eine lokale PySide6-App mit DPAPI-geschuetztem OAuth-Cache, lokalem Browserprofil und OneDrive-Syncordner. Ein Railway-Deployment ist nicht Teil des spezifizierten Desktop-Releases und ersetzt keine Live-Routenverifikation.

Die vorhandenen `portal_hosts` sind im Dialog als HTTPS-Portalmenue nutzbar. Das hilft beim manuellen Fallback fuer die im Katalog gefuehrten Abos einschliesslich Figma, Slack, BrowserStack und CodeScene; es ersetzt weder dokumentbezogene Routen noch Live-Verifikation.

## Verifikationsregeln

- Mail: konkrete Absenderdomain, Mailbox/Alias und PDF-Anhang am echten Konto belegen. Leere Sender-Allowlist muss ablehnen. Eingangszeit ist Provenienz und kein Rechnungsdatum. Der Collector parst derzeit genau ein explizit beschriftetes Datum aus den ersten drei PDF-Textseiten; fehlendes/mehrdeutiges Datum landet unter `_needs_review`, bekannte Daten außerhalb des gewählten Zeitraums werden übersprungen. Vor `verified` muss diese Erkennung mit echten Anbieterbelegen geprüft werden.
- API: dokumentierter Read-Scope, zugelassener Host, echte PDF-Antwort, Account-/Dokumenttyp und wiederholbarer Lauf.
- Browser: Anbieterbedingungen und erlaubte sichtbare Anmeldung prüfen; echter Download ohne CAPTCHA-/MFA-/Bot-Umgehung.
- Pro Route: echtes Dokument, korrekte Mandantenzuordnung, Datumstyp, idempotenter Wiederholungslauf, Auth-Fehlerverhalten und redigierte Logs belegen, bevor `verified` gesetzt wird.
- Pro gespeichertem PDF aus dem Syncordner nur `SYNC_PENDING` anzeigen, bis ein echter Remote-Nachweis vorliegt.

## Quellen

- [BrowserStack: Invoices for payments](https://www.browserstack.com/support/faq/plans-pricing/billing/can-i-get-invoices-for-my-payments)
- [Figma: Manage payment and invoice details](https://help.figma.com/hc/en-us/articles/360040532093-Manage-payment-and-invoice-details)
- [Slack: Manage plan and billing details](https://slack.com/help/articles/218915087-Manage-your-Slack-plan-and-billing-details)
- [CodeScene: Manage or cancel MCP subscription](https://helpcenter.codescene.com/help/articles/8654612-how-to-manage-or-cancel-your-mcp-subscription)
- [CodeScene: Update billing and payment information](https://helpcenter.codescene.com/help/articles/8583447-how-to-update-your-billing-and-payment-information)
