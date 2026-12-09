# Product Hub für XeisWorks – Wix als führender Produktkatalog

Entscheidungsvorlage und Auftrag für Codex in VS Code · 9. Dezember 2026  
Geprüfter Quellstand: `XeisWorks/XW-Office@3ee70fe7ad4016ef97f32de5122512c855a4ae71`. Die Bestandsaufnahme beruht auf Repository und Herstellerdokumentation. Shopversion, Berechtigungen, tatsächliche Artikelzahlen und sevdesk-Mandantenverhalten sind beim ersten lesenden Abgleich zu erheben.

## 1. Entscheidung für den Arbeitsalltag

**WebUI als zentralen Editor ausbauen und aus `XW-Office → Produkte → Product Hub` öffnen.** Wer im Desktop bereits ein Werk oder eine Stimme ausgewählt hat, landet direkt auf der richtigen Produktseite. Beide Einstiege lesen denselben Serverstand. Die vorhandenen FastAPI-Dienste, React-Seiten, Entwürfe und Konfliktfälle tragen die gemeinsamen Abläufe. Der Windows-Desktop behält die Aktionen, die Drucker, lokale Pfade oder native Dialoge brauchen.

| Variante | Nutzen für den Verlag | Aufwand und Entscheidung |
|---|---|---|
| WebUI allein | Im Browser nutzbar, auch bei ausgeschaltetem Büro-PC. Produktdaten, Medien und Jobs sind zentral erreichbar. | Der bereits in XW-Office begonnene Arbeitsvorgang verliert leicht seinen Produktkontext. |
| Vollständiger nativer Editor | Windows-Dialoge und Drucker lassen sich direkt bedienen. | Katalogeditor, Medienansicht und Wizard müssten in PySide6 nachgebaut und zusätzlich zur Webversion gepflegt oder aus ihr herausgelöst werden. |
| Gemeinsame WebUI mit Desktop-Einstieg | Ein Produkt öffnen, Text und Medien bearbeiten und anschließend im Desktop drucken. Derselbe Konfliktstatus erscheint auf beiden Wegen. | **Empfohlen.** Zuerst Systembrowser mit Produkt-Deep-Link. Eingebettete Webansicht nur nach kleinem Windows-Test für Anmeldung, Paketgröße, Downloads, Tastatur und DPI und bei erkennbarem Bedienvorteil. |

**Beispiel.** Für eine neue Ausgabe der *Stefan Schulz Collection* startet ein Entwurf mit Titel, Besetzung und ausgewählten Notenseiten. Der Verlag prüft KI-Text und Vorschaubilder, legt das Produkt aus dem Hub zunächst verborgen in Wix an und sieht den von Wix zurückgelesenen Stand. sevdesk erhält danach den freigegebenen Artikeltext und den korrekt zugeordneten Variantenpreis. Eine spätere Änderung direkt im Wix-Dashboard erscheint im selben Produkt. Der vollständige Notendownload gelangt ausschließlich in den vorgesehenen Verkaufskanal.

## 2. Was im aktuellen Repo zählt

Pfade beziehen sich auf das Repository. Für Backend-Dienste in dieser Tabelle steht `services/` für `src/xw_office/services/`.

| Befund | Konsequenz für die Umsetzung |
|---|---|
| `src/xw_office/ui/main_window.py` schaltet bei aktiviertem Hub-Lesen von `ProductsView` auf `ProductHubLauncherView`. `src/xw_office/ui/modules/products/hub_launcher.py` öffnet `/app/` im Systembrowser. `services/product_hub/desktop_client.py` liest Snapshots auch stapelweise nach SKU. | Eigenes Untermenü mit Deep-Link, Browser-Fallback und Zugriff auf Druck, Retoure, Inventur und Unreleased. Vorhandene Authentifizierung nutzen. Zugangsdaten gehören weder in URL noch Browserhistorie. |
| `web/product-hub/src/App.tsx` führt bereits Liste, Detailseite, Wix-Abgleich, Konflikte, separaten Draft-Wizard und eigenständige Produkt-/Variantenanlage. `WixReconciliationPage.tsx` bietet bei Wix-only-Einträgen einen Minimalentwurf aus Name, SKU und Verknüpfung an. | Eine gemeinsame produktbezogene Navigation. Neu entdeckte, eindeutig identifizierte Wix-Produkte mit Medien, Texten und Varianten vollständig einlesen. Zurückgestellte Fälle und ihre Historie beim Übergang erhalten. |
| `services/product_hub/onboarding.py` legt zuerst Hub-Daten an, verlangt eine sevdesk-Kategorie und bearbeitet selbst bei Varianten sevdesk vor Wix. `services/product_hub/wix_push.py` behandelt `name`, `description`, `price`, `visible` als Hub-Felder. `src/xw_office/web/app.py` verbindet `product.updated` und `price.changed` mit diesem Wix-Push. | Schreibreihenfolge umkehren. `ProductDraft` und Entwurfsfreigabe zusammenführen, generische Rückschreibereignisse ablösen. Eine fehlende sevdesk-Kategorie blockiert allein den sevdesk-Schritt. |
| `services/wix/client.py`, `services/wix/product_details_client.py`, `services/product_hub/wix_import.py` und `wix_snapshot.py` erfüllen unterschiedliche Aufgaben. Der Snapshot arbeitet vor allem auf bestehenden Mappings und vergleicht Titel, Beschreibung und Sichtbarkeit. Im Staging können Nichtbilder als `SAMPLE_SCORE` landen. Der Katalogclient kann Teilergebnisse liefern. | Versionsgerechten Index und Detailabruf zusammenführen. Herkunft, Unvollständigkeit und unbekannte Medientypen abbilden. Auch verborgene und SKU-lose Wix-Produkte erfassen. |
| `services/product_hub/conflicts/` enthält Klassifikation, Normalisierung, dauerhafte Fälle und KI-Beratung. Es existieren weitere Schreibwege über `src/xw_office/web/routers/conflicts.py`, `services/products/field_bulk_service.py` und die native Produkte-Ansicht. | Den Wizard weiterverwenden. Alle betroffenen Mutationen einschließlich „Hub behalten“, Sammelbearbeitung, Direktanlage, Draft-Publikation und Varianten-Reparatur auf dieselben Regeln bringen. |
| `services/product_hub/content_generation.py` erzeugt bereits deutsche Beschreibungen und Stichpunkte über OpenAI. Die Detailseite trennt Vorschlag und Speichern. `asset_jobs.py` nutzt den Beispielseiten-Dienst mit privaten OneDrive-Quellen und R2-Ausgaben. `cover_templates.py` hat Vorlagen, Font-Prüfung und Vorschau. | Gemini als zweiten Textanbieter ergänzen. Deckblatt-PDF, grafisches Cover und Beispielseiten anhand ihrer vorhandenen Renderer im Produktkontext zusammenführen. |
| `services/sevdesk/part_client.py` kann Artikel finden und anlegen sowie Bestand schreiben. Ein generelles Update der Artikelstammdaten fehlt dort. Der paginierte Lesepfad kann nach einer fehlerhaften Seite eine Teilmenge liefern. Ein erster SKU-Treffer ist kein Eindeutigkeitsnachweis. | Zielbezogenen Diff und Update des zugeordneten `Part` ergänzen. Vollständigkeit des Scans und Eindeutigkeit der Zuordnung nachweisen. |
| `src/xw_office/web/routers/share_public.py` und `services/product_hub/sharing.py` liefern bereits eingeschränkte externe CSV-/XLSX-Exporte. `services/product_hub/inventory_projection.py` hat eine eigene Bestandszuständigkeit. `src/xw_office/print_center/models.py` kennt interne Druckartikel ohne SKU. | Interne Exportprofile auf vorhandener Serialisierung aufbauen. Öffentliche Freigaberegeln separat testen. Bestandsführung, Belegverarbeitung und eigene Druckartikel in ihrem Betriebsablauf erhalten. |

Der laufende Bauplan liegt unter `markdowns/unifying product flow/`. Die Queue führt T01–T10 als erledigt. T11 hat einen implementierten Cover-Renderer mit offener Betriebsabnahme. T12–T17 betreffen genau die hier geänderten Abläufe. Ihre Inhalte mit dieser Entscheidung abgleichen und fehlende Arbeit in **derselben** Queue ergänzen. T18/T19 betreffen Amazon und liegen außerhalb dieses Auftrags. Historische Nachweise erhalten. Die begleitende [YAML-Datei](WIX_KATALOG_ABNAHME.yaml) enthält Verträge und Abnahmefälle, der jeweilige Aufgabenstatus steht weiterhin in der bestehenden Queue.

## 3. Wer welche Daten führt

| Daten | Führung und erlaubte Schreibwege |
|---|---|
| Mitgliedschaft im Katalog | Ein Katalogprodukt hat eine bestätigte Wix-Identität für die konfigurierte Site. Sichtbare und verborgene Produkte sind unterscheidbar. Entwürfe ohne Wix-ID stehen in „Entwürfe“. Historische interne Artikel bleiben auflösbar. |
| Identität und Varianten | Wix-Site, Produkt-ID und gegebenenfalls Varianten-ID. Bestehende interne UUIDs und belegte `channel_mapping`-Beziehungen erhalten. Historische `product_<GUID>`-Form an der API-Grenze normalisieren. SKU, ISBN und Alias helfen beim Zuordnen. Fehlende, geänderte oder mehrfach belegte SKUs erzeugen Prüfhinweise und sperren betroffene sevdesk-Schreibvorgänge. |
| Shopfelder und Medien | Titel, Beschreibung mit Struktur/Formatierung, Sichtbarkeit, Produkttyp, Optionswerte, Varianten, regulärer/ggf. reduzierter Preis, Währung, verfügbare Kategorien/Marke und Produktgalerie kommen aus Wix. Für dort unterstützte Felder erzeugt der Editor einen gezielten Schreibauftrag. Nur der bestätigte Wix-Stand geht an andere Systeme. |
| Verlag und Produktion | Vorlagen, verifizierte Werkangaben, Entwürfe, OneDrive-Referenzen, Quelldateien, interne Freigaben, Exporte, Aliase und technische Zuordnungen haben eigene Felder. Bei Besetzung, Komposition, ISMN/ISBN, Schwierigkeitsgrad je Feld festhalten, ob ein bestehendes Wix-Feld, eine nachgewiesene Erweiterung oder ein interner Zusatz zuständig ist. Online redigierte Daten mit klarer Herkunft anzeigen. |
| Lager, Druck und Rechnungen | Die vorhandenen Lager-/Ledger-Regeln und die expliziten Schalter für Bestandsprojektionen gelten weiter. Wix-Stammdatenimporte verändern weder Bestände noch Reservierungen. sevdesk-Rechnungen und Gutschriften bleiben als Eingänge für den Bestandsprozess nutzbar. |
| sevdesk-Artikel | Je verkaufbarer Variante auf einen explizit verknüpften `Part` im richtigen Mandanten projizieren. Titel, Artikelnummer, kurzer Belegtext, definierter Verkaufspreis und nachgewiesene Zuordnung von Steuer, Einheit und Kategorie haben einen Feldvertrag. Einkaufspreis, interne Kommentare, Sonderpreise, Lager und bereits erstellte Belege gehören nicht in diesen Schreibauftrag. |

## 4. Synchronisation, Altbestand und Wiederanlauf

1. **Lesende Bestandsaufnahme.** Bestätigte Wix-Version mit `GetCatalogVersion` feststellen. Sichtbare und verborgene Einträge über alle Seiten lesen. Bei V1 `includeHiddenProducts` und Berechtigung prüfen. Bei V3 Cursor verfolgen, Feldmasken für Medien, Beschreibungen und Infoabschnitte anfordern und Varianten über Details bzw. Read-Only Variants nachladen. Gültige Nullpreise und leere, explizit entfernte Werte von ausgelassenen Feldern unterscheiden. Je Lauf Seiten, Endcursor, Berechtigungen, Fehler und Vollständigkeit für Produkte, Varianten und Medien ausweisen. Ein Abbruch, Fehlzugriff oder wiederholter Cursor kann keinen Entfall belegen. [Wix-Versionen](https://dev.wix.com/docs/api-reference/business-solutions/stores/catalog-versioning/introduction) · [V1-Index](https://dev.wix.com/docs/api-reference/business-solutions/stores/catalog-v1/catalog/query-products) · [V3-Index](https://dev.wix.com/docs/api-reference/business-solutions/stores/catalog-v3/products-v3/query-products)
2. **Migration als zählbare Vorschau.** Gruppen für eindeutig gebunden, nur bei Wix, lokal ohne Wix, SKU-Kollision, verwaiste Variante und fehlende Berechtigung ausgeben. Haben mehrere selbstständige Wix-Produkte im alten Hub einen gemeinsamen Werkdatensatz, ihre Identitäten und die Beziehungen zu Druckdateien, Belegen und Varianten einzeln erhalten. Mehrdeutiges manuell zuordnen. Ein vollständiger Abgleich kann bestätigte Entfälle als historisch markieren. Datensätze mit Beleg-/Lager-/Druckreferenz bleiben lesbar. Excel, Seeds, Legacy- und sevdesk-Importe als Diagnose oder interne Anreicherung begrenzen. Auch CLI, Jobs und öffentliche Exporte gegen Wiedereinführung von Fremdprodukten prüfen.
3. **Produkt anlegen und bearbeiten.** Entwurf speichern → Vorher/Nachher ansehen → ausdrücklich in Wix anlegen/übernehmen → Produkt und Varianten zurücklesen → in einer lokalen Transaktion Zuordnungen, bestätigten Stand und nachgelagerten Auftrag speichern. Veröffentlichung im Shop bleibt eine gesonderte sichtbare Entscheidung. V1 unterstützt per Create-API physische Produkte. Bei digitaler Zusatzstimme die Wix-Dashboard-Anlage mit anschließender Wiederaufnahme anbieten. V3 unterstützt eine Verkaufsdatei je digitaler Variante. Dateiberechtigung, Zuordnung und Verkaufsfähigkeit vor Freigabe prüfen. Ein temporärer sevdesk-Ausfall lässt das bestätigte Wix-Ergebnis sichtbar. [V1-Anlage](https://dev.wix.com/docs/api-reference/business-solutions/stores/catalog-v1/catalog/create-product) · [Wix-Medien und digitale Dateien](https://dev.wix.com/docs/api-reference/business-solutions/stores/catalog-v3/products-v3/about-product-media)
4. **Gleichzeitige Änderungen.** V3 schreibt die Revision, auf deren Basis der Benutzer entschieden hat. Bei Konflikt aktuelle Wix-Werte danebenlegen. Skalare Bearbeitungen beschränken sich auf geänderte Felder. Für Optionen und Varianten gelten vollständige Arrays und vorhandene Varianten-IDs. Bei V1 unmittelbar vor dem Schreiben gegen den gespeicherten Stand prüfen, anschließend zurücklesen und verbleibende Race-Bedingung kenntlich machen. Ein unklarer Ausgang nach Timeout führt zum Nachschlagen und ggf. in den Wizard. Erst eine erwiesenermaßen ausgebliebene Anlage darf erneut gesendet werden. [Wix-Updatevertrag](https://dev.wix.com/docs/api-reference/business-solutions/stores/catalog-v3/products-v3/update-product)
5. **Betrieb.** Inkrementell nach Revision oder Hash lesen und periodisch vollständig abgleichen. Wix-Webhooks ergänzen, wenn die konfigurierte Installation sie korrekt empfangen und verifizieren kann. Der Polling-Pfad muss eigenständig funktionieren. Doppelte und verspätete Ereignisse ausfiltern. Outbox mit atomarer Übernahme, Ablauf verwaister Worker-Claims, begrenzten Wiederholungen, nachvollziehbarem Fehler und erneuter Ausführung je Artikel. Alte `product.updated`-/`price.changed`-Einträge und offene Wizard-Aktionen vor Umschaltung inventarisieren und neu bewerten. Eine gesperrte Verarbeitung bleibt sichtbar. Ein Import löst keinen Wix-Rückschreibvorgang aus.
6. **Wizard.** Produkt, Feld, Quelle, letzte bestätigte Basis, aktueller Wix-Stand, lokaler Entwurf und betroffener Zielwert zeigen. Gewöhnliche externe Shopänderungen automatisch in die Lesekopie übernehmen. Ein kollidierender Entwurf bleibt als Vorschlag erhalten. Aktionen heißen etwa „Wix-Stand übernehmen“, „Entwurf mit neuem Stand vergleichen“, „Freigegebene Änderung nach Wix“, „sevdesk korrigieren“ oder „Zurückstellen“. KI erläutert Abweichungen. Berechtigung, erlaubte Felder, Gleichheit und Erfolg prüft der Code. Jeder Fall verlinkt auf Produkt und Protokoll.

## 5. sevdesk korrigieren und aufräumen

Der dokumentierte Weg für Artikelkorrekturen ist `PUT /Part/{partId}`. Vor dem ersten Abgleich eine Diff-Vorschau je Feld zeigen. Nach Freigabe der Feldzuordnung korrigiert der laufende Abgleich eindeutige Abweichungen selbstständig und liest den Zielartikel zur Kontrolle zurück. Die zweite unveränderte Ausführung erzeugt null Schreibvorgänge. Listenpreis, Aktionspreis, je Variante abweichende Preise und sevdesk-Belegpreis ausdrücklich auseinanderhalten. Netto/Brutto, Währung, Nachkommastellen und Steuerbehandlung im österreichischen Mandanten an bekannten Testfällen verifizieren. Bei ungeklärter Steuer keine fremden Defaults übernehmen. [sevdesk-API, Part](https://api.sevdesk.de/#tag/Part) · [sevdesk-Produkte und Preise](https://hilfe.sevdesk.de/de/articles/9374848-produkte-anlegen)

**Bereinigung erhält eine eigene Prüfliste.** Für jeden Kandidaten Part-ID, Artikelnummer, letzte bekannte Verwendung, Beziehungen zu Angeboten/Aufträgen, Rechnungen, Gutschriften, Entwürfen und Lagerbewegungen sowie Datenabdeckung ausweisen. Ein fehlender Wix-Treffer oder der bestehende zeitlich begrenzte Verkaufs-Audit belegt keine Nichtverwendung. Explizite Einstufungen „verwendet“, „ungenutzt nachgewiesen“ und „Verwendung ungeklärt“ verwenden. Interne Dienstleistungen, historische Positionen, fremde Mandanten und absichtlich beibehaltene Artikel sind ausnehmbar. Vor einer genehmigten Aktion nochmals prüfen.

Der im Repo geprüfte OpenAPI-Vertrag enthält `GET` und `PUT` auf `/Part/{partId}`. Status `50` steht für inaktiv. Eine dauerhafte Löschung nur anbieten, wenn aktuelle offizielle Schnittstelle, Mandantenrechte und vollständige Verwendungsprüfung sie tragen und der Nutzer die angezeigten konkreten IDs bestätigt. Andernfalls Auswahl zur Prüfung exportieren oder nach ausdrücklicher Freigabe nachweislich entbehrliche Artikel deaktivieren. Deaktivierung und Löschung im Dialog und Protokoll eindeutig benennen. [Repository-Spezifikation](../../resources/api_specs/sevdesk/openapi.yaml) · [Herstellerreferenz](https://api.sevdesk.de/#tag/Part)

## 6. Oberfläche, KI, LAYOUT und Export

- **Katalog.** Start mit Titel/Cover, SKU oder Variantenzahl, Besetzung/Edition, Preis, Wix-Sichtbarkeit und Handlungsbedarf. Suche über Titel, SKU/Alias, ISBN/ISMN. Spalten und benannte Ansichten wählbar, z. B. „Beispielseiten fehlen“, „Textentwürfe offen“ und „sevdesk-Abweichungen“. Beim Zurückkehren Filter, Scrollposition und Auswahl erhalten. Ein Status nennt nächste Aktion, betroffenes Feld und letzten erfolgreichen Abgleich. Shopify nutzt gespeicherte Produktansichten, einstellbare Spalten und Sammelaktionen. [Shopify-Produktliste](https://help.shopify.com/en/manual/products/searching-filtering)
- **Produktseite.** Kopf mit Titel, Cover, Variante, „In Wix öffnen“ und einer kontextbezogenen Hauptaktion. Bereiche „Übersicht“, „Texte & Medien“, „Varianten & Preise“, „Layout & Dateien“, „Abgleich & Verlauf“. Tabellen auf kleineren Displays durch lesbare Produktdetails ergänzen. Auswahl „diese Seite“ und „alle gefilterten Treffer“ mit Anzahl unterscheiden. Massenänderungen zeigen den tatsächlichen Umfang.
- **Texte.** Bestehenden `ContentGenerationService` mit OpenAI Responses und Google Gemini API hinter einem gemeinsamen, serverseitig validierten Ergebnisschema verwenden. Anbieter und Modell konfigurierbar machen. Ein ausgewählter Anbieter pro Entwurf, optional ausdrücklich einen zweiten Entwurf vergleichen. Je Vorschlag Zieltext, verwendete Fakten, offene Angaben, Anbieter/Modell und Wix-Basisstand festhalten. Zuschreibungen, Besetzung, Tonumfang, Schwierigkeitsgrad, Lieferumfang und Rechte nur aus belegten Angaben übernehmen. Beispiel für fehlende Daten: „Schwierigkeitsgrad offen“ im internen Hinweis. Der Verlag kann Text ändern und bewusst nach Wix senden. Fehler eines Providers beeinflussen Katalog, bestehenden Text und Konfliktprüfung nicht. [OpenAI Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs) · [Gemini Structured Outputs](https://ai.google.dev/gemini-api/docs/structured-output)
- **Medien und LAYOUT.** Die echte Wix-Galerie mit Bild, Video, Hauptmedium, Reihenfolge, ID, Vorschau, Alternativtext sowie Optionsbezügen anzeigen, soweit die Version diese liefert. Fehlende Dateimetadaten als unbekannt behandeln. Varianten einer verkauften PDF, interne Druckmaster und öffentliche Auszüge strikt nach Rolle und Freigabe behandeln. PDF-Deckblatt, grafisches Cover und „Beispielseiten erzeugen“ mit gewähltem Produkt, Edition und Stimme vorbefüllen. Seite(n), Vorlagen, Wasserzeichen und Ergebnis in der Vorschau prüfen. Erneutes Rendern ersetzt kein publiziertes Asset ohne Freigabe. Wo der Webdienst lokale Fonts/Dateien nicht erreichen kann, den bestehenden Desktop-Weg anbieten und das Ergebnis nachvollziehbar dem richtigen Produkt zuordnen. [Wix-Produktmedien](https://dev.wix.com/docs/api-reference/business-solutions/stores/catalog-v3/products-v3/about-product-media)
- **Exporte.** Sofortexport aus Auswahl oder Filter und benannte Profile für wiederkehrende Empfänger. Pro Profil Format (CSV, XLSX, JSON), eine Zeile pro Produkt oder Variante, Datenbasis/Filter, Feldreihenfolge, Spaltennamen, Trennzeichen, Preisbasis, Währung, Medien als Referenz oder freigegebene Datei. Fünf Vorschauzeilen, Gesamtanzahl, Warnungen und Abschlussbericht. Drei Startprofile: *Händlerpreisliste* (SKU, ISBN/ISMN, Titel, Besetzung, definierter Händlerpreis samt Basis), *Marketingpaket* (Kurztext, freigegebenes Cover, Videolink, Beispielseiten in ZIP mit Manifest), *Datenprüfung* (interne IDs, Sync-Status und fehlende Angaben). Fehlender Händlerpreis erscheint als Lücke. SKU und ISBN als Text, Umlaute und führende Nullen schützen. Interne Profile und private OneDrive-/R2-Schlüssel vom öffentlichen Sharing isolieren. Akeneo liefert das Vorbild für Auswahl und sichtbare Felder, Pimcore für Spaltenmapping und Medienableitungen. [Akeneo Quick Export](https://help.akeneo.com/en_US/import-export-data/13-serenity-quick-export-your-products) · [Pimcore File Export](https://docs.pimcore.com/platform/Datahub_File_Export/Basic_Configuration/)

## 7. Reihenfolge und Abschluss

| Etappe | Vorführbares Ergebnis |
|---|---|
| 1 · Lesen und abgleichen | Read-only-Scan mit verdeckten Artikeln, Varianten, Fotos, Video, formatierten Texten, Laufbericht und Migrationsvorschau. Abgleich gegen real erreichbare, zum Lesen autorisierte Stichprobe oder klar gekennzeichnete Fixtures. |
| 2 · Produkt sicher bearbeiten | Alte Schreibwege kontrolliert umleiten. Entwurf, bestätigte Wix-Anlage, Drei-Wege-Vergleich, Wiederanlauf nach Timeout und Nachweis „kein Echo“. |
| 3 · sevdesk und Wizard | Vorschau und nachgewiesene einseitige Korrektur pro Variante. Unklare Verwendung, Abweichungen, inaktive Artikel und bestätigte Ausnahmen in der Prüfliste. |
| 4 · Tägliche Arbeit | Desktop-Einstieg und lesbare Produktseite. Zwei Textanbieter, Deckblatt, Cover, Beispielseiten und klar ausgewiesene Freigabe aus einem Produkt heraus. |
| 5 · Export und Abnahme | Drei exportierbare Profile, Auswahl über Seiten hinweg, funktionierender Browser-/Desktop-Test und reproduzierbarer Rückfall. Dokumentierte Ergebnisse in bestehender Queue und bestehendem Fortschrittsprotokoll. |

Regressionen gezielt an den bisherigen Testdateien ergänzen. Maßgeblich sind [AGENTS.md](../../AGENTS.md), [Testwerkzeuge](../TEST_TOOLS.md) und die [Abnahmefälle](WIX_KATALOG_ABNAHME.yaml). Zu den Nachweisen gehören Python-/API-Tests, Vitest/Build, Playwright am laufenden Test-Hub sowie bei Desktopänderungen pytest-qt mit Screenshot, langen Beschriftungen und DPI. Vor Produktionsumschaltung Datenbanksicherung und Rückfall auf den letzten bestätigten Lesezustand mit deaktivierten neuen Schreibern erproben. Bei fehlendem Live-Zugang automatisierbare Teile abschließen und genau die offene reale Prüfung vermerken.

## Analyseprompt für GPT‑6.2 Sol · Hoch

```text
Arbeite als Senior-Entwickler für Python/FastAPI, React, PySide6 und Produktdaten in XeisWorks/XW-Office. Prüfe zuerst Repository, AGENTS.md und den aktuellen sauberen Stand von origin/main. Lies docs/product_workflow/WIX_KATALOG_PLAN.md, WIX_KATALOG_ABNAHME.yaml im selben Ordner und die bestehende Queue samt Fortschritt unter „markdowns/unifying product flow/“.

Überprüfe die Empfehlung am aktuellen Code über die normalen Einstiegspunkte. Verfolge für eine gedruckte Ausgabe und eine digitale Zusatzstimme die Daten vom Wix-Katalog über Varianten, Medien, lokalen Entwurf und Konflikt-Wizard bis zum sevdesk-Part. Erfasse auch alte Desktop-/Bulk-/CLI-Schreibwege, Jobs, Cache-Fallbacks und öffentliche Exporte. Vergleiche Web allein, native Lösung und gemeinsamen Web-Editor mit Desktop-Einstieg anhand der tatsächlich vorhandenen Dienste. Prüfe offene Providerfragen anhand offizieller Dokumentation und, soweit bereits autorisiert, lesend am konfigurierten Mandanten. Trenne dokumentierte Fähigkeit, im Repo implementiertes Verhalten und nachgewiesenen Live-Betrieb.

Aktualisiere bei Abweichungen gezielt diesen Fachplan, seine YAML-Abnahmen und die eine bestehende Task-Queue. Halte pro Änderung Fundstelle, erwartetes Nutzerverhalten, Rückfall und testbare Akzeptanz fest. Erhalte erledigte Arbeit und dokumentiere die verbleibenden Schritte für Sol Medium in sinnvoller Reihenfolge. Diese Hoch-Phase endet mit geprüften Planungsdateien und einem direkt kopierbaren Umsetzungs-Goal im Chat. Produktivdaten und Anwendungscode gehören erst zur nachfolgenden Umsetzung bzw. ausdrücklich freigegebenen Betriebsaktion.
```

## 9. Umsetzung: sichere inkrementelle Freigaben

- Katalogvollständigkeit ist ein eigener Nachweis, nicht aus einer leeren Liste ableitbar. Unbekannte Werte bleiben unbekannt; keine implizite Löschung.
- Arbeitskorb priorisiert überprüfbare Aufgaben (fehlende Medien, offene Entwürfe, blockierte Projektion) statt einer weiteren unabhängigen Produktdatenbank.
- Backend-Verträge vor UI-Umbau prüfen; Figma-Komponenten vor sichtbarer Implementierung. Produktive Umschaltung bleibt von den isolierten Tests getrennt.
- Bestehende Railway-Installation besitzt nur production; eine Cloud-Abnahme darf deshalb nicht auf unisolierte Live-Schreibwege zugreifen.

### Catalog V3 contract correction (09.12.2026)

Wix variant identity is the pair of productData.productId and variantId, not
the deprecated id alone. Strict query joins products with the complete
read-only variant cursor. The existing Hub global variant mapping constraint
must be migrated additively before accepting collisions across parents.
The importer deliberately blocks such cases, preserving existing consumers.

- https://dev.wix.com/docs/api-reference/business-solutions/stores/catalog-v3/products-v3/get-product
- https://dev.wix.com/docs/api-reference/business-solutions/stores/catalog-v3/read-only-variants-v3/query-variants
- https://dev.wix.com/docs/api-reference/business-solutions/stores/catalog-v3/inventory-items-v3/query-inventory-items

## Catalog worker: periodic Wix-led master data

The independent catalog worker can run as a dedicated Railway process. It does
not replace the inventory worker and does not move stock or invoice data.
Provider-read-only scan (local DB snapshots/conflicts are updated):

```powershell
python -m xw_office.services.product_hub.catalog_worker_cli --once
```

After confirming the test tenant and field contracts, a production deployment
may process reviewed outbox requests with `--apply`. `--auto-correct` is a separate
operator decision, requiring `XW_PRODUCT_HUB_SEVDESK_AUTO_CORRECT=true` and the
projection/tenant gate. Price and receipt text have separate verified flags.
Default scan interval is one hour; due reviewed requests are polled every minute.
Only the two reviewed catalog event types are consumed by this worker, not
inventory, print, asset rendering or older generic channel events.

A disabled gate never authorizes an external write. Ambiguous operations remain
blocked for readback; an exhausted request that provably never dispatched can be
reviewed again. Intentional exceptions and deferred cases hold automatic
correction. Unchanged second runs generate zero writes. The process logs counts,
not product contents or provider response bodies. Keep the worker and all new
write gates disabled until the live read-only acceptance and isolated write
contract tests pass; no production deployment or cutover has been performed.

## Native Desktop-Einstieg (2026-12-09)

- Figma zuerst: [Desktop](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=35-638), [kompakt](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=35-684), Graphite Brass.
- Native asynchrone SKU-/Alias-Suche über den v1-Desktop-Lesevertrag; interne UUID validiert, keine Zugangsdaten im Browser-Link, keine lokale Schreibkopie. Direktlinks zu Produkt, LAYOUT und ausgewähltem Export; separate Navigation zu Anlage und Konflikten. Druck/Lager bleiben im bisherigen Modul.
- Windows pytest-qt: 11 Tests bestanden (Desktop-Client, Launcher, Phase 5); echte Fenster 650×430 und 1060×680 logische Pixel, 125 % DPI, langer Titel, vertikales Scrollen und erreichbare Aktionen. Gerenderte Screenshots lokal kontrolliert (`.tmp/product-hub-native/`). Ruff bestanden. Web Build, ESLint, 11 Vitest und 4 Playwright-Fälle (Windows Chromium und Android-Chrome-Emulation) bestanden; direkte LAYOUT-/Export-URLs geprüft. Keine echten Provider-Schreibvorgänge.
- BrowserStack-Cloud-Prüfung und produktiver Betriebsnachweis bleiben offen; lokale Emulation ist kein Cloud-Nachweis. K11/K14 weiter in Teilabnahme.
