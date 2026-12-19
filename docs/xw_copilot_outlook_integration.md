# XW-Copilot + Outlook Add-in Integrationsskizze (verbessert)

Basis:
- Uebernommen aus externem Plan: `copilot-ready_xw-office_plan_e4946c1d.plan.md`
- Diese Datei erweitert den Plan um konkrete Architekturentscheidungen fuer Outlook-Add-in Integration.

## Warum ein eigenes XW-Copilot Panel sinnvoll ist

Ja, das ist sinnvoll, weil:
- Add-in-Einstellungen zentral pro Firma/PC gepflegt werden koennen.
- Prompt-Bausteine und Standardtexte nicht im Code landen.
- Dry-Run und Live-Modus klar trennbar sind.
- Multi-PC Betrieb ueber DB-Settings konsistent bleibt.

## Bereits umgesetzt

- Neues Untermenue `XW-Copilot` in der Sidebar.
- Neues Modul mit drei Tabs:
  - Einstellungen (Outlook IDs, Webhook, Modus)
  - Bausteine (JSON basierte Prompt-/Mailbausteine)
  - Integration (Betriebshinweise)
- Persistenz ueber `SettingKvRepository`:
  - `xw_copilot.config`
  - `xw_copilot.templates`
- Dry-Run Contract fuer Add-in Requests:
  - Typed Request/Response Modelle (tenant, mailbox, action, payload_version)
  - Korrelation-ID Handling und strukturierte Fehlerantworten
  - Dry-Run Simulation fuer erste Actions (`crm.lookup_contact`, `invoice.read_status`, `inventory.start_preflight`)
- Dry-Run Tab im XW-Copilot Panel fuer manuelle Payload-Validierung und Vorschauantwort.

## Verbesserte Zielarchitektur

1. Add-in -> API Eingang
- Outlook Add-in sendet strukturierte Requests an einen API-Endpunkt.
- Pflichtfelder: tenant, mailbox, action, payload_version.
- Request signing (HMAC) als Mindestschutz fuer Webhook-Modus.

2. XW-Copilot Orchestrator in XW-Office
- Mapping: Action -> Service-Aufruf (Rechnungen, CRM, Produkte, etc).
- Modus-Schalter:
  - `dry_run`: nur Vorschau + Logging
  - `live`: gespeicherte Option für eine spätere authentifizierte Fachschnittstelle. Lokale Vorschau und Loopback-Eingang bleiben im Modus `dry_run`.

3. Audit & Nachvollziehbarkeit
- Unterstützte und unbekannte Vorschauaktionen erzeugen einen Audit-Eintrag mit Korrelations-ID. PostgreSQL serialisiert Änderungen an der gemeinsamen Liste pro Schlüssel und hält die letzten 100 Einträge.
- Fehlerantworten strukturiert (code/message/hint).

4. Prompt-Bausteine
- Typen: `mail`, `snippet`, `workflow`.
- Optionale Variablen: `{{kunde}}`, `{{rechnung}}`, `{{datum}}`.

## Empfohlene naechste Schritte

1. API-Vertrag definieren
- DONE: Basisschema als Pydantic-Contract in App integriert.
- Offen: formales JSON-Schema fuer externes Add-in-Paket exportieren.

2. Dry-Run Endpoint bauen
- DONE: Dry-Run Service validiert Request und liefert strukturierte Vorschauantwort.
- Der optionale HTTP-Eingang bindet an Loopback. Er verarbeitet UTF-8-JSON, wenn die Integration aktiviert ist. Der Aufrufer setzt den Unix-Zeitstempel in `X-XW-Timestamp` und signiert Zeitstempel, LF und unveränderte Request-Bytes in dieser Reihenfolge per HMAC-SHA256. Die Hex-Signatur steht in `X-XW-Signature`. Identische signierte Anfragen werden innerhalb des Zeitfensters während der Laufzeit des Dienstes abgewiesen. Eine konfigurierte IP-Allowlist gilt zusätzlich. Browsercode erhält keinen HMAC-Schlüssel.

## Lesender START-Abgleich

Die optionale CoPilot-Pilotansicht fragt über ihren Server den Bestellmail-Status ab. Der Outlook-Client übergibt die Internet-Message-ID seiner aktuellen Nachricht. Zwischen den Servern wird nur deren SHA-256-Schlüssel übertragen, gebildet aus dem normalisierten Postfach, einem Zeilenumbruch und der Message-ID ohne spitze Klammern. Der Endpunkt liefert Bestellnummer, Revision und Prüfstatus einer bestätigten Zuordnung. Die Aktion erfordert ein mit der Anmeldung übereinstimmendes Postfach.

XW-Office aktiviert die Schnittstelle mit `XW_ORDER_MAIL_STATUS_READ_TOKEN`. Das Gegenstück benötigt die HTTPS-Basisadresse und denselben Leseschlüssel in seiner Serverkonfiguration. Der Schlüssel für die Bestellmail-Zuordnung bleibt separat. START markiert weiterhin die geprüfte Revision. Ein wiederholter Abruf verändert weder Zuordnung noch Prüfstatus.

## Lesender Fallabgleich

Der produktive Office-Webdienst `XW-Product-Hub` beantwortet den Fallabgleich unter `/api/v1/copilot/case`. Der Flow-Server bestätigt die Nachricht über sein verbundenes Microsoft-Graph-Postfach und übermittelt die Bestell- oder Rechnungsnummer, den bestätigten Absender und den Nachrichtenschlüssel. Der Office-Dienst liefert bei eindeutig bestätigtem Kundenbezug Bestell-, Artikel- und verfügbare Versanddaten zurück.

Die folgenden Variablen werden dienstbezogen in Railway gepflegt. Schreibende CoPilot-Aktionen benötigen eigene Freigaben.

| XW-Product-Hub | XW-Flow Backend |
| --- | --- |
| `XW_COPILOT_CASE_READ_TOKEN` | `XW_MAIL_ASSISTANT_OFFICE_CASE_READ_TOKEN` |
| `XW_ORDER_MAIL_STATUS_READ_TOKEN` | `XW_MAIL_ASSISTANT_OFFICE_STATUS_READ_TOKEN` |
| `XW_COPILOT_ORDER_MAIL_ASSIGN_TOKEN` | `XW_MAIL_ASSISTANT_OFFICE_ORDER_MAIL_ASSIGN_TOKEN` |
| Öffentliche HTTPS-Basisadresse | `XW_MAIL_ASSISTANT_OFFICE_BASE_URL` |

Die Schlüsselpaare sind unabhängig, zufällig erzeugt und ausschließlich serverseitig hinterlegt. Das verbundene Graph-Postfach muss mit der konfigurierten Office-Mailbox übereinstimmen. Seit 18.12.2026 sind beide lesenden Schnittstellen produktiv aktiviert. Benutzer müssen für den Fallabgleich und die Bestellmail-Verknüpfung keine Schlüssel im Add-in eintragen.

Seit 19.12.2026 nutzt CoPilot die Produktsuche `/api/v1/copilot/products/search` über den synchronisierten Product Hub. Wix-Verwaltungslinks sind an die Produktzuordnung gebunden; Shop-Links werden nach Prüfung der aktuellen Sichtbarkeit geliefert. Der Fallabgleich ergänzt eine eindeutig zuordenbare sevDesk-Rechnung auch bei Suche nach Bestellnummer. Die Bestellmail-Verknüpfung nutzt die vorhandene START-Zuordnung mit einem eigenen Dienstschlüssel, Graph-bestätigten Nachrichtendaten und expliziter Bestätigung im Add-in.

Lokale Prüfung am 19.12.2026: 11 Router- und Bestellmail-Tests erfolgreich, einschließlich Produktsichtbarkeit und Zugriffsschutz. Die Schreibprüfung verwendet synthetische Testdaten.

3. Live-Aktionen schrittweise aktivieren
- Start mit risikoarmen Aktionen (z. B. CRM Lookup, Rechnung lesen).
- Danach schreibende Aktionen freischalten.

4. Security
- HMAC Signaturpruefung.
- Optional IP-Allowlist fuer Webhooks.
- Keine Secrets in Klartext im Repo.

## DoD fuer Outlook-Integration Phase 1

- Add-in Request kommt in XW-Office an und wird validiert.
- Dry-Run Antwort mit nachvollziehbarer Vorschau.
- Konfiguration komplett im XW-Copilot Panel pflegbar.
- Testabdeckung fuer Config/Bausteine + Request-Validation.
