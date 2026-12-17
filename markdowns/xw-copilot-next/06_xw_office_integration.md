# 06 · Welche Daten eine Antwort tatsächlich braucht

## Fachliche Verantwortung

| Anfrage | Bestehender Einstieg unter src/xw_office/services | Zulässige Antwort oder Übergabe |
|---|---|---|
| „Wo ist meine Bestellung?“ | [WixOrdersClient.resolve_order](../../src/xw_office/services/wix/client.py), [Bestellreferenzen](../../src/xw_office/services/invoice_processing/order_mail.py), [PLC-Polling](../../src/xw_office/services/plc/polling.py) | Nummer auf stabile Wix-ID und passenden Käufer prüfen. „Beauftragt“, „Etikett erstellt“ und „übergeben“ getrennt halten. Tracking nur bei passendem Versand. |
| „Ist die Rechnung bezahlt?“ | [InvoiceClient.search_by_invoice_number](../../src/xw_office/services/sevdesk/invoice_client.py), [Suchindex](../../src/xw_office/services/sevdesk/invoice_search_index.py) | Index für Kandidaten, exakte Belegnummer und aktuellen Beleg final prüfen. Bei Teilzahlung, Widerspruch oder Gutschrift keine pauschale Bestätigung. |
| „Gibt es die Stimme in B?“ | [Katalogvarianten](../../src/xw_office/services/product_hub/catalog_list.py), [Provider-Links](../../src/xw_office/services/product_hub/provider_links.py), [Wix-Lesedienst](../../src/xw_office/services/wix/catalog_reads.py) | Titel, Artikelnummer, Instrument, Stimmung und Format unterscheiden. Nur öffentliche Storefront-Links aus geprüftem Katalog. Interne Bearbeitungslinks ausschließen. |
| „Wo ist mein Download?“ | [Digitale Lizenzen](../../src/xw_office/services/digital_licenses/service.py) | Nur Berechtigung und Lieferstatus abfragen. Vorhandene Funktionen zur Dateierstellung oder Mailvorbereitung bleiben außerhalb des Lesepfads. Kein Link aus Produktname, Mailtext oder Bestellnummer konstruieren. Keine Versandzusage. |
| „Das Paket ist unvollständig“ | [Nachlieferung](../../src/xw_office/services/customer_aftercare/redelivery.py), [Fälligkeiten](../../src/xw_office/services/customer_aftercare/trigger_service.py) | Offene Positionen, Frist und bestehenden Fall zeigen. `prepare_from_invoice` und `check_due_cases` auf Nebenwirkungen prüfen, für Vorschau eine reine Projektion verwenden. |
| Absender oder Firma | [CRM](../../src/xw_office/services/crm/service.py), [Matching](../../src/xw_office/services/crm/matching.py) | E-Mail-Adresse als Hinweis, Name allein genügt nie. Bei Händler, abweichendem Rechnungsempfänger oder Weiterleitung nachfragen. |
| Reklamation, Gutschein, Erstattung | [Erstattung](../../src/xw_office/services/sevdesk/refund_client.py), [bestehender Adapter](../../src/xw_office/services/flow_api/refunds.py) | Storno, Gutschrift, Gutschein und Auszahlung unterscheiden. Nur strukturierte Vorschau und Verweis an berechtigten Bediener. |
| Wiedervorlage | vorhandene Aufgabenverwaltung, optional XW-Flow | Nur Titel, Fälligkeit, Referenz und Rücksprung nach Vorschau. Bei Ausfall keine Behauptung, eine Aufgabe sei erstellt. Keine Kopie des Mailtexts. |

## Vorgeschlagener Lesevertrag

`POST /api/v1/mail-context/resolve` ist ein **Entwurf**. POST hält sensible Suchangaben aus URL und Verlauf heraus. Body-Logging deaktivieren. Nur explizit zulässige Felder. Mandant, Rolle und Postfach serverseitig aus autorisierter Identität und verifizierter Delegation bestimmen.

```json
{
  "version": 1,
  "intent": ["order_status", "payment_status"],
  "references": [{"kind":"order_number","value":"12345"}],
  "case_ref": "demo-case-01"
}
```

```json
{
  "resolution": "unique",
  "case_ref": "demo-case-01",
  "revision": 4,
  "facts": [
    {"id":"f1","field":"payment","value":"paid","source":"invoice","as_of":"2026-12-17T09:00:00Z"},
    {"id":"f2","field":"shipping","value":"unconfirmed","source":"order","as_of":"2026-12-17T09:02:00Z"}
  ],
  "unknown": ["dispatch_date"],
  "permitted_actions": ["preview_assignment"]
}
```

**Regeln.** Version und unbekannte Felder strikt prüfen. Bei `ambiguous` höchstens maskierte Treffer zur Auswahl, bei `none` eine konkrete Rückfrage, bei `partial` ausschließlich bestätigte Teilfakten. Bei fremdem Zugriff keine Existenzbestätigung. 401 neu anmelden, 403 abbrechen, 409 Zustand neu laden, 422 Eingabe korrigieren, 429/503 sichtbar degradieren. Fehlercodes plus Korrelations-ID, keine Providertexte. Eigentümergleichheit vor jeder einzelnen Auskunft prüfen. Fachwerte bleiben von KI-Vorschlägen getrennt.

## Aufwand reduzieren

- Zuerst aktuelle Nachricht und explizite Eingabe auswerten. Nur bei fehlender Referenz wenige passende Verlaufsauszüge nachladen. Rechnungspräfixe normalisieren. Namen, Betreff, freie Zahlen, Dateinamen und OCR bleiben Hinweise.
- Bei einer Referenz nur einen Resolver aufrufen. Bei mehreren nur unabhängige Leseoperationen mit begrenzter Parallelität. Innerhalb einer Anfrage gleiche Abfragen zusammenfassen. Eigenes Deadline-Budget je Anbieter und gesamter Antwort. Auswahl anhand gemessener p95.
- [WixOrderCache](../../src/xw_office/services/wix/order_cache.py) arbeitet lokal mit SQLite und Lock. Für mehrere PCs ist das kein gemeinsamer Aktualitätsbeweis. Führende Quellen bleiben Wix und sevdesk. Gemeinsamen Cache nur mit Schlüssel aus Mandant, Berechtigung, Ressource und Version sowie fachlichem Ablaufdatum. Änderungen und Sperren invalidieren. Kritische Fakten vor einer Aktion frisch prüfen.
- Die heutige Assistenz für Bestellmails bleibt im Pilot verfügbar. Im neuen Pane zuerst nur die Zuordnung anzeigen. Separater Dialog zeigt Nachricht, Ziel, interne Notiz und Konflikte. Nach Bestätigung die bestehende Zuordnungslogik verwenden, erwartete Revision mitführen. Im Maildienst keine zweite `order_mail`-Tabelle anlegen.
- Anhänge nur nach bewusster Auswahl, Typ- und Größenprüfung, isolierter Extraktion und Seitenlimit. Keine aktiven Inhalte, externen URLs oder Zahlungsanweisungen daraus ausführen. Quellenstelle vor Übernahme zeigen.
