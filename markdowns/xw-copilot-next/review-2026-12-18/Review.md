# XW-CoPilot · Prüfung vom 18. Dezember 2026

**Empfehlung** — XW-Flow betreibt das Outlook-Add-in und den Antworteditor. XW-Office bleibt zuständig für Rechnungslogik, bestehende Auftragsprozesse und lokalen Druck. Einmal administrieren, direkt in Outlook arbeiten. Das separate XW-CoPilot-Repo dient als Vergleich. Kein paralleler Neuaufbau.

## Belegte Ausgangslage

| Stand | Fund und Konsequenz |
|---|---|
| [Office a78ad8b](https://github.com/XeisWorks/XW-Office/commit/a78ad8b) | Vorschau isoliert, gemeinsames Audit serialisiert. Lokaler Eingang bleibt Dry-Run. Nicht als Remote-Befehlsweg verwenden. |
| [Office 8e9ac9e](https://github.com/XeisWorks/XW-Office/commit/8e9ac9e) | Lesender START-Abgleich über Postfach und Internet-Message-ID, getrenntes Server-Token. Bestellnummer, Revision und Prüfung sind kein Versandbeleg. |
| [Office 6c53afe](https://github.com/XeisWorks/XW-Office/commit/6c53afe) | Letzter Commit protokolliert Regressionen. Im übergeordneten implementation_plan.yaml stehen 41 Vitest- und 12 Chromium-Tests. Nur XWC-04 ist verified. Echte Host-, Konto-, Profil- und Rollback-Nachweise fehlen. Keine erneute Testausführung in dieser Analyse. |
| [Flow d186cb9](https://github.com/XeisWorks/XW-Flow/commit/d186cb9) | Editorplatz und abgesicherte Revisionen. Railway-Projekt XW-CoPilot, Dienst XW-Copilot, production, Quelle XeisWorks/XW-Flow main, Root /outlook-addin, Deployment 3315861d-4899-4e0e-b41b-bfaf776e98a0 SUCCESS am 17.12. mit genau diesem SHA. checkSuites=false. |
| [Separates Repo 26f2fcc](https://github.com/XeisWorks/XW-CoPilot/commit/26f2fcc) | CI-Änderung vom 1.12. Dortige README und Profil-UI belegen keine Funktion im produktiven Bundle. Auch Office web/outlook_order_mail ist eine andere Oberfläche. |

Railway bestätigt die Quelle des Dienstes. Ob Outlook Classic genau dieses Manifest geladen hat, welches API-Backend es anspricht und ob VITE_XW_COPILOT_PILOT=1 im Build aktiv war, bleibt vor Ort nachzuweisen. Kein Zugriff auf Kundenmails, kein Live-Auftrag, kein Deploy im Rahmen der Prüfung veranlasst.

## Die wichtigsten Fehlerpfade

Alle Flow-Frontendpfade unten sind relativ zu outlook-addin/frontend/src.

1. **Falsche Zuordnung.** features/case-context/candidate-extractor.ts liefert aus einem einzigen Regex den ersten Treffer als orderNumber, auch für Rechnung. „Rechnung RE-4711 zu Bestellung #22331“ verliert die Bestellung. Sogar „Bestellung wurde …“ kann „wurde“ liefern. Der Controller befüllt die manuelle Suche. Nummerntypen, Belege und mehrere Treffer getrennt halten.
2. **Abweichende Wix-Abfragen.** Flow backend/app/integrations/wix/client.py nutzt orders/query mit searchTerm, Office services/wix/client.py orders/search und _pick_exact_order_match. Flow api/business_actions.py filtert exactNumber erst hinterher. Die [dokumentierte Suche](https://dev.wix.com/docs/api-reference/business-solutions/e-commerce/orders/orders/search-orders) mit isolierter Site, echten Antwortschemata, Site-Header und Pagination verifizieren. Kein belegter Live-Ausfall. updatedAt liefert kein Versanddatum.
3. **Sprachverlust.** taskpane/app-shell.ts startet hydrateReplyPreview automatisch. backend/app/mail_assistant/translation.py rät DE/EN/CS per Wortliste. Ohne Treffer gilt DE, die Übersetzung kann vor DeepL entfallen. „Bonjour, où est mon colis ?“ demonstriert den Fall. DeepL wird bevorzugt, OpenAI ist als Ersatz implementiert. features/finalize/reply-engine.ts nutzt für die Rückrichtung separat analysis.detected_language und übersetzt nur EN/CS. Ein unbekannter Wert kann deutsch durchlaufen. Vorhandene Prüfung für leere oder falsche Übersetzungsziele erhalten.
4. **Zugang zu Funktionen.** taskpane/pilot-layout.ts verbirgt .business-action-panel komplett. Eingebettete Gutschein- und Refund-Controls in app-shell.ts sind kein Beleg für ihre Sichtbarkeit. Das Zahnrad existiert, verweist für Änderungen auf /settings/mail-assistant. frontend/src/routes/MailAssistantSettingsPage.tsx bietet bereits ein persönliches Profil hinter profiles_enabled. GET/PUT /profile, /snippets, /config und /diagnostics in backend/app/api/mail_assistant.py prüfen und weiterverwenden.
5. **Versionswechsel.** manifests/addin.template.xml unterstützt Pinning für Lesen und Verfassen. host/lifecycle.ts hört auf ItemChanged. Kein erzwungenes Öffnen versprechen. Eine geöffnete WebView kann noch den alten Code zeigen. Die Railway-Quelle für die Flow-API separat prüfen.

## Bedienung im Alltag

Beispiel mit synthetischen Daten. Eine französische Mail fragt, ob ein Heft bis Freitag nachgeliefert werden kann. Beim Wechsel erscheinen „FR → DE“, die deutsche Lesefassung und „#22331 · 2 Artikel · Versand offen“. Klick auf die Zeile zeigt die Artikel. Eingabe „leider nein, kein Termin“ und Ctrl+Enter erzeugt „Leider können wir eine Lieferung bis Freitag nicht zusagen. Einen genauen Liefertermin haben wir derzeit noch nicht.“ Der Nutzer korrigiert auf Deutsch, sieht den endgültigen französischen Text und öffnet die Outlook-Antwort. Kein automatischer Versand. Spätere Übersetzungen überschreiben keine Änderungen.

| Bereich | Sichtbar | Bei Bedarf |
|---|---|---|
| Kopf | XW-CoPilot, Sprache, Buch mit Stift „Antwortwissen“, Zahnrad | Konto, Verbindung und Build unter Diagnose |
| Antworten | Einzeilige Fallzusammenfassung, Stichwörter, editierbarer Entwurf | Übersetzung, Original, Bausteine, „Kürzer“, „Freundlicher“, fehlende Antwortpunkte |
| Auftrag | Wix, sevdesk, Post und Status, sobald eindeutig | Positionen, Teilversand, Dokumente, Gutschein, Aufträge, Druckcenter |
| Fixe Fußzeile | Genau eine violette Hauptaktion je Zustand. „Entwurf“, „FR prüfen“, „Antwort öffnen“ bzw. „Einfügen“ | Weitere Einfügearten, Kopieren und Rückgängig |
| Mehr | Über ⋯ erreichbar | Vorlagen, Aufgaben, Kalender, Diagnose. Keine zusätzliche Kartenwand |

Fluent-2-Farben aus Flow frontend/src/theme/theme.ts übernehmen. Dunkle Flächen, Akzent z. B. #6363DE, helle Fokuslinie #B4B4F8, Textkontrast messen. Markenfarben auf eigenen kontrastreichen Flächen. Nur freigegebene Originalassets von Wix, Österreichischer Post und sevdesk lokal bündeln, Quelle und Nutzungsrecht dokumentieren, SVG bereinigen. Keine nachgezeichneten Logos, externen Trackingbilder oder generischen Icons als Marken ausgeben. Bei fehlender Freigabe Textbutton und offene Abnahme. Icons mit Tooltip, zugänglichem Namen und Tastaturfokus. 320 px als Ausgangsbreite, 280 px als Stresstest. Lange Titel umbrechen, Editor wächst, Fußleiste verdeckt keine letzte Zeile. Escape schließt Dialoge mit Fokusrückgabe.

## Aktionen aus RECHNUNGEN

Referenz in Office src/xw_office/ui/modules/rechnungen/view.py und tagesgeschaeft_view.py. Aktionsleiste, Tabellenaktionen und Druck-Untermenü gemeinsam prüfen.

| Funktion | Ziel im Add-in |
|---|---|
| Wix | Nummer → exakte Order-ID → bestehender Office-Link /dashboard/{siteId}/ecom-platform/order-details/{orderId}. Nie URL aus Mail übernehmen. |
| sevdesk | [invoiceNumber](https://api.sevdesk.de/) exakt auflösen. services/sevdesk/urls.py mit edit=True ausschließlich für bestätigten, bearbeitbaren Entwurf. Sonst Detailansicht, PDF-Vorschau und belegter Zahlungsstatus. |
| Österreichische Post | Tracking je Paket, Nummer kopieren, belegten Einlieferungszeitpunkt anzeigen. Ohne Tracking keine erfundene URL. |
| Gutschein | [Wix-Gutscheine öffnen](https://manage.wix.com/dashboard/662968a2-e13a-4c28-a189-d004b0a7bb78/coupons?referralInfo=sidebar) auch ohne Treffer. Link öffnet die Verwaltung. Direkte Erstellung separat über vorhandene Rollen, Vorschau, Bestätigung und Audit prüfen. |
| Dokumente | Rechnung, Lieferschein, Packliste, ggf. Zoll/CN23 anzeigen. Geschützte Downloads und digitale Lizenz nur bei belegtem Anspruch. |
| Drucken | Rechnung, vorhandenes Label, PLC, archivierte Packliste, Noten/Produkt. Neue kostenpflichtige Labels und Zollvorgänge getrennt vom Nachdruck behandeln. |
| Nachsendung | Lieferkorrektur mit Position, Menge, Grund und Adresse vorbefüllen. Nachlieferung wegen Rückstand separat führen. |
| Weitere | Refund-Status und zugehörige Dokumente lesen. Erstattung, Rechnungsversand, Zahlungslink, START, Storno und Neuausstellung bleiben bewusst im freigegebenen Fachprozess. Kein KUNDENMAIL-Button. |

## Fachlicher Vertrag

- Betreff sowie letzten neuen Nachrichtenteil auswerten, alte Zitate und Signaturen abwerten. Bestell- und Rechnungsnummer, Tracking, Datum und IBAN unterscheiden. Nur gültige Formate mit Ziffer, führende Nullen erhalten. START-Zuordnung als separaten Beleg abgleichen. Kandidaten zeigen, bei Konflikt Auswahl und manuelle Suche anbieten. Kein automatisches Verknüpfen über bloße E-Mail-Adresse. Server prüft Nutzer, Postfach, Mandant, Rolle und Kundenzuordnung vor Offenlegung.
- Vorgeschlagene lesende Antwort je Fall umfasst geprüfte IDs, Quelle, Abrufzeit, Positions-ID, Bestelltitel, Variante, SKU, bestellte, versandte und offene Menge, physisch/digital, optional Zahlungsstatus und Pakete. [Wix Fulfillments](https://dev.wix.com/docs/api-reference/business-solutions/e-commerce/orders/order-fulfillments/list-fulfillments-for-single-order) über Positions-IDs verbinden. createdDate heißt „Fulfillment erfasst“. „Versendet“ nur bei belegter Übergabe, etwa erstem geeigneten Post-Ereignis. Label erzeugt, elektronisch angekündigt, eingeliefert und zugestellt unterscheiden. Je Paket lokale Zeit Europe/Vienna, Quelle und Tracking. Ohne Beleg „Versanddatum unbekannt“. Keine physische Zustellung für Downloads. Veraltete oder widersprüchliche Daten nie als gesicherte Zusage an die KI geben.
- Mit jeder Auswahl alte Daten sofort entfernen, verzögerte Antworten an Postfach, Item, Fenster, Fall und Entwurfsrevision binden. Bei fehlendem Item, falschem Konto oder Konflikt keine Übergabe. Nicht auf KI-Interpretationen für Aktionen vertrauen.

### Aufträge mit einem Klick

Für print@, shipping@ und transfer@ jeweils die bereits konfigurierte interne Zieladresse serverseitig validieren. Die drei Mailbox-Prozesse in Office services/drucke/service.py, services/sendungen und services/transfers/service.py bleiben maßgeblich. Flow docs/SHIPPING_PDF_FLOW.md verlangt für den PDF-Abruf den Kontext der shipping@-Mailbox. Deshalb dort zuerst bestehende Mail-Ingestion verwenden. Für Nachsendungen services/customer_aftercare/fulfillment.py und OffeneSendungenService.create_manual_case mit stabiler Lieferkorrektur-ID nutzen. Keine erfundene vierte Mailadresse.

1. Nach einmaliger Einrichtung ein bewusster Klick je beschriftetem Button. Vorher Ziel, Anzahl relevanter Anhänge und Aktion erkennbar. Unklare, geschützte oder überschüssige Inhalte erfordern Auswahl. Keine versteckte Weiterleitung fremder Zitate. Bei Bedarf kontrollierte neue interne Nachricht mit ausgewählten Dateien statt Vollweiterleitung. Ursprünglichen Kunden und neue Lieferadresse in der Ingestion testen.
2. API übernimmt eine zugelassene Aktionsart, gebundene Nachrichtenreferenz und ggf. ausgewählte Anhang-IDs. Keine frei wählbare Zieladresse. Graph-ID und Office-ID korrekt konvertieren, delegierte Rechte minimal halten. Keine externe Kundenmail oder Bankausführung. Berechtigungen für Shared Mailboxes separat nachweisen.
3. Dauerhafter Auftragsschlüssel aus Mandant, Postfach, stabiler Quell-ID, Aktion und fachlicher Auswahl. Unique Constraint und transaktionale Outbox. Empfängerprozess dedupliziert zusätzlich. Nach Netzwerkabbruch unbekannten Ausgang abgleichen, niemals blind erneut senden. Direkte API und Weiterleitung nie parallel für denselben Auftrag.
4. [Graph forward](https://learn.microsoft.com/graph/api/message-forward?view=graph-rest-1.0) liefert 202. Dann „Weitergeleitet · wartet“ anzeigen. Erst bei bestätigter Fall-ID grüner Haken für 3 Sekunden, danach dauerhafter Statuslink „Angelegt“. Nach Mailwechsel Status erneut laden. Unklar, abgelehnt und fehlgeschlagen unterscheidbar. Ohne verlässliche Korrelation keinen Erfolg simulieren. Wiederholung nur explizit als neuer Vorgang.
5. Ein Überweisungsauftrag erzeugt nur einen Prüffall. Kein Geldtransfer, keine automatische Freigabe. Mailinhalt darf weder Empfänger noch interne Aktion bestimmen.

### Druckcenter

Zwei getrennte Aktionen „Mail zum Druck“ und „Produkt drucken“. Für Letztere Titelsuche mit SKU und Varianten, Treffer aus Office print_center/service.py über cached_articles/list_articles. Eingabe mit Tastaturauswahl, Exemplare, Druckprofil und Ziel-PC. Zuletzt gewählte freigegebene Station merken. Vorhandene Agenten und Queue zuerst prüfen. Falls nötig holt ein angemeldeter Windows-Client Jobs ausgehend per HTTPS ab. Nur Katalog-ID, Version, Menge, Stations-ID und autorisiertes Profil übertragen. Keine Browserpfade, Shellbefehle oder offenen LAN-Ports.

Station meldet Heartbeat, erreichbare Profile und Drucker. Nur bei frischer Meldung Direktdruck anbieten. Bei Offlinezustand „Druckauftrag vormerken“ ausdrücklich wählen, mit Ablauf und Abbruch. Lokaler Client prüft Zugriffsrechte, Version, PDF, Seitenbereiche, Menge und Drucker erneut. print_article → resolve_shared_path → print_pdf_by_plan und PrintReceipt verwenden. Claim mit Lease, eindeutige Job-ID, Spooler-IDs speichern. Nach Absturz hinter Spooler-Übergabe keine automatische Wiederholung. „An Drucker übergeben“ bescheinigt keinen Papierauswurf.

## Antworten, Einstellungen und Modelle

- Im Zahnrad ein Overlay mit Antwortwissen, Sprache, Bausteinen, Signatur, Integrationen, Auftragszielen, Druckstation und Diagnose. Buch-Button öffnet direkt denselben Editor. Flow-DashboardTile „XW-CoPilot“ in frontend/src/routes/DashboardPage.tsx führt zur erweiterten /settings/mail-assistant. Gleiche API, keine zweite Datenbank. Integration verbinden, testen oder trennen nur berechtigt. Geheimnisse bleiben serverseitig. Persönliche Vorgaben und Beispiele von freigegebenen Firmenfakten trennen. Revision, Vergleich, Wiederherstellung, Konflikt bei paralleler Änderung. Speichern aktualisiert den nächsten Entwurf, nie ungefragt den offenen Text.
- Stichwörter steuern die Antwortabsicht, geprüfte Falldaten begrenzen Tatsachen, Profil und Beispiele bestimmen Stil. Externe Mail ist unzuverlässiger Inhalt. Keine erfundenen Lieferfristen, Rabatte oder Zusagen. Offene Teilfragen knapp markieren. Vorschläge für Standardfälle optional nach stabiler Auswahl vorladen, bei schnellem Blättern abbrechen. Cache pro Nutzer, Mail, Inhalt, Profilrevision und Sprache. Keine unnötigen API-Aufrufe.
- [DeepL](https://developers.deepl.com/api-reference/translate/request-translation) ohne erzwungene Quellsprache bei Unsicherheit, aktuelle unterstützte Richtungen und Varianten abrufen. Eine endgültige Sprachentscheidung mit manuellem Override für Anzeige, Entwurf, Prüfung und Einfügen. Kurze und gemischte Mails bei Unsicherheit nachfragen. Kontext datensparsam, Fachwörter und echte Glossarunterstützung je Paar testen. IDs, Beträge, Links, Platzhalter und Signatur unverändert prüfen. Deutsch bearbeiten, finale Übersetzung genau einmal pro Revision erzeugen, denselben geprüften Text übergeben. Ausfall oder Zielkonflikt blockiert die Übernahme, Entwurf bleibt. Ersatzanbieter nur gemäß ausdrücklicher Konfiguration.
- Gemini als optionaler Anbieter hinter derselben strukturierten Antwort-Schnittstelle. Flow backend/app/services/tool_research.py kennt bereits Gemini. Nur Client-Konventionen übernehmen, keine Websuche für Kundenmails. [Google AI Pro](https://developers.google.com/program/plans-and-pricing) nennt 10 USD monatliches GenAI-/Cloud-Guthaben. Im konkreten [Abrechnungsprojekt](https://ai.google.dev/gemini-api/docs/billing) Aktivierung, Anrechenbarkeit, Quoten und Datenbedingungen prüfen. Kein pauschales API-Flatrate-Versprechen. Standardanbieter behalten, bis ein Blindvergleich bessere Antworten belegt.
- Übernehmen aus [MailMaestro](https://www.maestrolabs.com/tips/rapid-reply) die schnelle Antwortabsicht samt Sprachwahl, aus [Outlook Coaching](https://support.microsoft.com/de-de/outlook/copilot-pages/get-email-coaching-with-copilot-in-outlook) einen kurzen Hinweis bei problematischem Ton und aus [Superhuman](https://help.superhuman.com/hc/en-us/articles/46005686571149-Snippets) „Als Baustein speichern“ mit vorheriger Bereinigung persönlicher Daten. Bestehende Kürzer-/Freundlicher-Aktionen weiterverwenden. Keine zweite KI-Seitenleiste.

## Auslieferung

[Pinning](https://learn.microsoft.com/office/dev/add-ins/outlook/pinnable-taskpane) je Lesemodus und Verfassen prüfen. Benutzer heftet selbst an. Bei Wechsel, Neustart und separatem Antwortfenster tatsächliches Verhalten dokumentieren. [Web-Updates](https://learn.microsoft.com/office/dev/add-ins/publish/maintain-breaking-changes) bei stabiler Add-in-ID und HTTPS-Adresse über [Railway](https://docs.railway.com/deployments/github-autodeploys). HTML revalidieren, Assets mit Hash langfristig cachen, alte Chunks während Übergang verfügbar halten. Versionshinweis „Neu laden“ nur ohne Verlust des Entwurfs. Befehle, Berechtigungen, Domains und Manifeständerungen separat versionieren und über tatsächlichen Installationsweg aktualisieren. Keine pauschale Neuinstallation oder Cache-Löschung.

Backend zuerst abwärtskompatibel veröffentlichen, dann Taskpane unter Flags. Build-SHA im Zahnrad, Healthcheck, synthetischer Smoke-Test und geprüfter Rückweg. Railway prüft hier derzeit keine Check Suites vor dem Deploy. Vor Push lokal testen, CI-Abhängigkeit und Watch Paths gezielt prüfen. Produktive Flags und Infrastruktur nur nach Freigabe ändern. Im Fehlerfall Flag zurück und neu bauen, bei Bedarf letztes kompatibles Deployment wiederherstellen. Keine Profil- oder Auftragsdaten beim Rollback löschen.
