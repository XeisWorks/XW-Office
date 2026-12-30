# Entwicklungs- und Testwerkzeuge

## Produktdruck ohne Bestandsführung (28.12.2026)

Der Einzelprint von XW-1201 stoppte um 15:43 Uhr wegen deaktivierter Bestandsführung. Physische Ausgaben können jetzt auch mit dieser Einstellung gedruckt werden. Der Druck wird bestätigt und die Drucksperre nach Erfolg freigegeben. Bei deaktivierter Bestandsführung unterbleiben die Bestandsbuchungen in sevDesk und im Hub. Bei bereits verknüpften Artikeln liest der Druck die aktuelle Einstellung anhand der sevDesk-ID.

242 pytest- und pytest-qt-Tests bei 125 % Skalierung, Ruff und mypy für die fünf Produktivmodule bestanden. Die Tests simulierten Einzelprint, Rechnungsdruck und Sammelauswahl mit deaktivierter Bestandsführung sowie beide Betriebsarten der Bestandsbuchung. Die native Aufnahme unter `.tmp/stock-disabled-print.png` zeigt den vollständigen Status und die aktive Druckschaltfläche. Die Tests verwendeten keine produktiven Drucker oder Bestandsbuchungen.

## Sammeldruck in Rechnungen (28.12.2026)

Der Drucklauf um 15:26 Uhr stoppte XW-7006, XW-1201 und XW-4083 vor der Übergabe an Windows. Für XW-4085 bestätigte die Warteschlange beide Teile eines Exemplars. Die Bestandsbuchung erhöhte den Bestand von 1 auf 2.

Die Sammelauswahl und der Rechnungsdruck öffnen bei fehlendem sevDesk-Artikel den Produktdialog. Nach der Entscheidung setzt der Druck bei diesem Artikel oder dem nächsten fort. Die Meldung nennt bestätigte Exemplare und die betroffenen SKUs. Der Rechnungsdruck wartet auf alle Druckziele eines Exemplars vor der Bestandsbuchung.

195 pytest- und pytest-qt-Tests bei 125 % Skalierung, Ruff und mypy für die beiden Produktivmodule bestanden. CodeScene prüfte alle vier Python-Dateien. Die Tests simulierten Druck, Artikelanlage und Buchung. Geprüft wurden auch Teilerfolg, Abbruch, Überspringen und das erneute Auffinden eines zwischenzeitlich angelegten Artikels. Die native Dialogaufnahme unter `.tmp/product-print-sevdesk.png` zeigt die Stückzahl, die schreibgeschützte SKU und die vollständigen Schaltflächen. Die lange Beschreibung ließ sich scrollen.

## Einzelner Produktdruck in Rechnungen (28.12.2026)

237 gezielte pytest- und pytest-qt-Tests bestanden. Ruff und mypy für die geänderten Module bestanden. CodeScene prüfte alle sieben Python-Dateien und gab die Änderungen frei.

Der Einzelprint prüft eine fehlende sevDesk-Zuordnung vor dem Druck anhand der exakten SKU. Der Produktdialog zeigt die Stückzahl und sperrt die SKU. Nach Bestätigung prüft der Worker erneut, ob inzwischen ein Artikel existiert. Erst nach gültiger Zuordnung und Druckfreigabe folgt der Druck mit anschließender Bestandsbuchung.

Die Qt-Prüfung mit der Test-SKU XW-7006 umfasst Schließen, Überspringen, Anlegen, zwischenzeitliche Anlage, deaktivierte Bestandsführung und Ausfall der Artikelsuche. Der native Dialog wurde bei 980 × 640 logischen Pixeln mit QT_SCALE_FACTOR=1.25, längster Schaltflächenbeschriftung und scrollbarer Beschreibung geprüft. Die lokale Aufnahme liegt unter `.tmp/product-print-sevdesk.png`. Die Tests simulieren sevDesk, Druck und Bestandsbuchung.

## CI-Testauswahl (25.12.2026)

Vor einer Freigabe den Workflow **CI** auf der Zielrevision manuell starten. Die vollständige Suite läuft auch bei gemeinsamen Modellen, geänderten Abhängigkeiten und gemischten Fachbereichen.

Bei isolierten Katalogänderungen entfallen die Tests der API für geteilte Kataloge. Bei Änderungen an Rechnungen, FinanzOnline, digitalen Lizenzen, Versand, Druck und Kundenservice entfallen die Product-Hub-Tests für Freigaben, Synchronisierung, Bearbeitung, Kataloganzeige und Entwürfe. Die Bestands-API bleibt in beiden Fällen aktiv. Für reine Desktop-Änderungen gilt die bisherige Auswahl.

Die Auswahl wurde mit synthetischen Git-Änderungen und lokaler pytest-Sammlung für die vier Varianten geprüft. In allen Varianten waren die Tests für Rechnungsverarbeitung, Versand, Nachlieferung, Bestandsbuchung und START enthalten.

## B2B-Falschlieferung und START (25.12.2026)

- 206 Unit-Tests und 35 pytest-qt-Tests bei 125 % Skalierung bestanden. Ruff und gezieltes mypy bestanden. Der native Dialog wurde bei 640 × 490 und mit Scrollbereich geprüft. Die lokale Aufnahme liegt unter `.tmp/wrong-delivery-review.png`.
- Die synthetische Erstlieferung enthält eine falsch gelieferte Ausgabe. Die Zusatzrechnung enthält nur die behaltene Ausgabe zum Artikelpreis mit dem nachgewiesenen Prozentsatz der Originalposition. Der Lieferschein enthält nur die nachzusendende Ausgabe. Die Tests prüfen abweichende Nummern, unklare Rabatte, die Zustimmung, den tatsächlichen Liefertag, die Adresszuordnung, die Sperre gegen doppelte Entwürfe und den Ausschluss aus dem erneuten Notendruck.
- START mit Druck prüft die freigegebenen Daten vor und nach der Finalisierung. Die Tests prüfen den Rechnungsdruck, den erzeugten Lieferschein, den Labeldruck, den optionalen PDF-Versand und den Wiederanlauf nach fehlendem PDF oder fehlender Mailkonfiguration. Produktive sevDesk-Aufrufe, Graph-Zustellung und physische Drucker waren nicht Teil des Tests.
- Die getrennte Ersatzlieferung orientiert sich an [SAP](https://help.sap.com/docs/SAP_ERP/78e0627c34ef43879d72718e21ea517b/8365b65334e6b54ce10000000a174cb4.html?locale=en-us) und [Dynamics 365](https://learn.microsoft.com/en-us/dynamics365/supply-chain/sales-marketing/create-item-replacement-order). Für Rabatt, Lieferdatum und den Hinweis bei Papier plus PDF gelten die [sevDesk-API](https://api.sevdesk.de/), die [Rechnungsmerkmale](https://www.usp.gv.at/themen/steuern-finanzen/umsatzsteuer-ueberblick/weitere-informationen-zur-umsatzsteuer/vorsteuerabzug-und-rechnung/formerfordernisse.html) und die [USP-Hinweise zur elektronischen Rechnung](https://www.usp.gv.at/themen/steuern-finanzen/umsatzsteuer-ueberblick/weitere-informationen-zur-umsatzsteuer/vorsteuerabzug-und-rechnung/e-rechnung.html).

## Outlook-CoPilot – SENDUNG (25.12.2026)

- 72 fokussierte pytest-Tests für Versandservice, CoPilot-Router und sevDesk-Client sowie Ruff und gezieltes mypy bestanden. Der Test prüft die getrennten Anschriften, den exakten Rechnungsbezug, die Prüfung des Rechnungskontakts bei einer Rechnung ohne Wix-Bestellung und den PDF-Abruf. Der Lieferschein enthält nur die Versanddaten und die explizite Kurznotiz.
- Ein synthetischer Posteingang prüft den ersten Snapshot mit bestätigten Nummern, die automatische Anreicherung und den erneuten Abgleich ohne doppelte Abfrage. XW-Flow prüft den direkten Versandfall und die Bedienung im Browser. Es wurden keine Kundenmails weitergeleitet und keine produktiven Belege abgerufen.

## Outlook-CoPilot – Gruppierte Produktausgaben (23.12.2026)

- Lesender Live-Abgleich von `mnosch` und `Mnoschil`: Wix zeigt zwei Produktseiten. Die erste enthält vier sichtbare, verfügbare Besetzungen (Kleine Besetzung, Böhmische Besetzung, Blasmusik Supergroup und Musikkapelle), die zweite die 5-stimmige Ausgabe. Der CoPilot hatte die vier Optionen auf eine Produktseite reduziert. Die Suche projiziert nun die einzelnen Wix-Varianten einschließlich SKU und auswählbarer Option und behält die getrennte 5-stimmige Ausgabe. Die genaue Variante wird bei erneuter ID-Auflösung erneut auf Verfügbarkeit und Shop-Link geprüft.
- 80 fokussierte Tests (CoPilot-Router und Wix-Produktdetails), Ruff und gezieltes mypy bestanden. Die neue synthetische Regression prüft die fünf Ausgaben bei Teil- und Volltitel, eindeutige Variantenidentitäten, erneute Abfrage nach geändertem Suchbegriff, versteckte und entfernte Varianten. Produktivdiagnose ausschließlich lesend über Railway OAuth. Keine Katalogänderung.

## Outlook-CoPilot – Wix-Produktsuche (23.12.2026)

- Lesende Betriebsdiagnose: `Weihnachtsmarsch` (XW-4085) ergibt im Product Hub 0 Treffer. Die lokale SKU ist ein inaktiver reservierter Platzhalter ohne Channel-Mapping. Wix Catalog V3 bestätigt den Titel, Sichtbarkeit, Shop-URL und eine verfügbare Druckvariante. Die Titelsuche ergänzt jetzt passende Wix-Produktseiten direkt, wenn kein exakt zugeordneter Hub-Treffer vorliegt. Öffentliche Links benötigen aktuelle Detaildaten; Wix-Referenzen lassen sich auch bei geänderten Suchergebnissen unabhängig vom Hub erneut verifizieren. Strukturierte Variantenanfragen behalten ihre fachlichen Prüfungen.
- 116 fokussierte Python-Tests (CoPilot, Wix-Details, Katalogliste, Katalogbearbeitung), Ruff und gezieltes mypy bestanden. Die Regression prüft die Suche über Titel und SKU ohne Hub-Mapping, fremde Suchtreffer, direkte erneute ID-Auflösung, Sichtbarkeit, unpassende Varianten und Provider-Ausfälle. Produktivdiagnose ausschließlich lesend über die autorisierte Railway-Verbindung. Keine Änderung der Katalogzuordnung oder Providerdaten.

## EDU-Rechnungsrouting (23.12.2026)

- 157 gezielte Unit-Tests für EDU-Routing, Rechnungsverarbeitung, Rechnungs-API, Auftrags- und Rechnungsmail sowie Claims bestanden. Ruff für die geänderten Python-Dateien und Gitleaks für den Commit ohne Befund. Die Tests prüfen unter anderem signierte Empfängerzuordnung, CC, Privatrechnung und gesperrten Versand bei fehlerhafter Zuordnung. Die Tests verwenden kontrollierte Fixtures, kein produktiver Rechnungsversand.

## Outlook-CoPilot – Produktreferenzen (23.12.2026)

- Die lesende Product-Hub-Schnittstelle kann eine zuvor gewählte Produkt- bzw. Varianten-ID gezielt erneut auflösen. Varianten werden weiterhin anhand von Format, Instrument, Stimmung, Stimme, Wix-Zuordnung, Sichtbarkeit, Bestand und gegebenenfalls Verkaufsdatei geprüft. Die Auswahl ist unabhängig von der Reihenfolge bzw. Vollständigkeit neuer Suchtreffer.
- 9 fokussierte Routertests bestanden, einschließlich ID-Auflösung ohne Suchtreffer, erneuter Sichtbarkeitsprüfung und Variante mit geändertem Suchtitel. Ruff erfolgreich. Synthetische Providerdaten, keine produktiven Wix- oder Mailoperationen.
- Flow-Nachweise und Hostgrenzen stehen in XW-Flow/markdowns/xw-copilot-mailflow/Umsetzung_2026-12-23.md.

## Ausgabenprüfung – Amazon-Rechnungs-ID und Startdatum (22.12.2026)

- Automatischer XeisWorks-Amazon-Abruf ab 01.12.2026, bekanntes Ausstellungsdatum und Beleg-ID über die Reconciliation-Rechnungsdetails. Eindeutige PDF-Nummer/Datum mit API-Metadaten verknüpft, OneDrive-Bestand nach Journal-SHA-256 beziehungsweise stabiler Hash-ID im gemeinsamen Archiv geprüft. Vollständig vorhandene Bestellungen und vollständig bekannte November-Belege überspringen die Report- und PDF-Anfrage. Neue Gutschrift zu bekannter Bestellung und gelöschte Archivkopie bleiben abrufbar.
- 165 fokussierte Unit-/UI-Tests bestanden. UI-Worker-Test zählt ausdrücklich Report- und PDF-HTTP-Anfragen über fünf Abrufe und einen simulierten zweiten PC mit leerem Journal/anderem Kontoalias, derselben OneDrive-Ablage und fehlender Datei. Tests mit fehlender Metadatenabdeckung bestätigen den ZIP-Fallback und die Datumsgrenze auch bei früher gewähltem Zeitraum. Ein vollständig historischer Zeitraum wird vor OAuth-Zugriff abgewiesen. Ruff, gezieltes mypy (fünf Quelldateien), YAML und diff --check erfolgreich.
- Native Windows-Screenshots bei 900 × 560 logischen Pixeln und 125 % DPI unter `.tmp/amazon-collector/amazon-cutoff-125.png` und `amazon-cutoff-guidance-125.png` visuell geprüft. Start 01.12.2026, Ende heute, langer Providername, scrollbarer Hinweis und Aktionen sichtbar. Keine BrowserStack-Sitzung für native Qt. Autorisierter Doppler-Dev-Zugang weiterhin ohne die drei LWA-Variablen, daher synthetische API-Verträge und keine produktiven Downloads.

## Ausgabenprüfung – Amazon-Business-API-Pilot (22.12.2026)

- Vorhandener Einzelbestellungs-CLI und PDF-/ZIP-Import erweitert um eine im XeisWorks-Dialog aktivierbare experimentelle API-Route. Die offizielle Reconciliation API ermittelt Marketplace-/Bestellpaare über alle Seiten, die EU Document API liefert Rechnungen und Gutschriften pro Bestellung. Feed-Zeitfenster mit 31 Tagen Puffer, PDF-Datum als Archivfilter, Fortschritt, Abbruch, Typprüfung, No-Clobber-Deduplizierung und Amazon-Berichtsquote berücksichtigt.
- 2.967 Tests bestanden, 9 übersprungen, 0 fehlgeschlagen (293,26 s, bestehende Starlette/httpx-Deprecation-Warnung). Anschließend die letzte Härtung für teilweise fehlende Bestelldaten und die genaue Fehleranzahl mit 163 fokussierten Tests inklusive Ausgabenprüfung und WüdaraMusi bei effektiven 125 % DPI erneut geprüft. Zuvor auch 163 Tests bei QT_SCALE_FACTOR=1.25 (effektiv 156,25 %). Ruff, gezieltes mypy (sieben Quelldateien), Registry-/Queue-YAML und git diff --check erfolgreich.
- Native Windows-Dark-Gold-Screenshots bei 900 × 560 und 950 × 680 logischen Pixeln mit effektiv 125 % DPI unter `.tmp/amazon-collector/` visuell geprüft. Lange Provider-/Routenbeschriftungen und Import-Belegart lesbar, Hinweis im scrollbaren Formular erreichbar, Abruf-/Importaktionen dauerhaft sichtbar. Keine BrowserStack-Sitzung für native Qt.
- HTTP-Contract und vollständiger UI-Worker-Abruf mit synthetischen Testdaten, inklusive zwei Seiten, wiederholten Bestellungen, Rechnung/Gutschrift/unklarer Art, fremdem Zeitraum, fehlenden Bestelldaten und fehlgeschlagenem Bericht, Wiederholung, fehlenden OAuth-Daten, Abbruch und Wiederfreigabe der UI. Autorisierter Doppler-Dev-Zugang enthält keine Amazon-LWA-Zugangsdaten. Live- und Portalparität stehen aus. Digitale Bestellungen sind laut EU Document API über die Portalroute zu ergänzen. Keine produktive Anmeldung, PDF-Abholung oder Buchung während der Tests.



## CoPilot-Gutscheinbedingungen (21.12.2026)

- Wix Stores v2 akzeptiert den Mindestbestellwert (`minimumSubtotal`) oder einen Produkt-Scope. Die Coupon-Schnittstelle validiert beide Eingabewege, liest ein konkretes Produkt vor der Anlage bei Wix erneut und verweigert widerspruechliche Bedingungen. Der Mindestwert wirkt auf den Warenkorb und belegt keine Auswahl bestimmter Titel.
- 11 Office-Fachtests, Ruff und gezieltes mypy bestanden. Die neue Gutscheinart, Produktbindung, Mindestvorgabe und Antwortuebernahme wurden mit synthetischen Daten in XW-Flow getestet. Keine produktive Gutscheinerstellung. Nachweise der Add-in- und Migrationspruefung stehen in `XW-Flow/docs/TECH_DECISIONS.md`.

## Outlook-CoPilot-Aktionen (21.12.2026)

- XW-Office stellt die geschuetzte Wix-Coupon-Schnittstelle im Product Hub bereit. Ausgewaehlter Rabatt, Laufzeit und Einloesungszahl werden in das dokumentierte Wix-Stores-v2-Schema uebersetzt. XW-Flow speichert die bestaetigte Aktion je Postfach und Internet-Message-ID und liefert den Code an die Antwortlogik.
- 10 Office-Fachtests, Ruff und gezieltes mypy bestanden. Die Flow-Backend-, Vitest- und Playwright-Nachweise stehen in XW-Flow unter `docs/TECH_DECISIONS.md`. Der Belegversand und die Gutscheinerstellung wurden mit synthetischen Testdaten simuliert.

## CoPilot-Produktvarianten (19.12.2026, lokal)

- Die strukturierte Leseschnittstelle berücksichtigt exakten Titel/SKU, Instrument, Stimmung, Stimme und Format. Ein öffentlicher Link benötigt eindeutige Wix-Produkt-/Variantenidentität, Sichtbarkeit, Bestand und bei Downloads eine vorhandene Verkaufsdatei. Gruppierte Varianten werden über ihre eigene SKU und Wix-Eltern-ID aufgelöst. Die Positivprobe für TEST-TP2 und die Negativproben für versteckte Variante, falsche SKU, fehlende Verkaufsdatei, Bestand und Mapping-Konflikt sind synthetisch.
- 46 Fachtests für `test_copilot_case_router.py`, `test_catalog_list.py` und `test_wix_catalog_edit.py` bestanden. Ruff und gezieltes mypy (Python 3.12) bestanden. Keine echte Wix- oder Mailoperation. Übergreifende Nachweise und Hostrestabnahmen liegen in XW-Flow unter `markdowns/xw-copilot-mailflow/Abnahme.yaml`.

## CoPilot-Fulfillment-Vertrag (19.12.2026, lokal)

- Ein synthetischer Fallabgleich prüfte doppelte Fulfillment-IDs, fehlerhafte
  Positionslisten und unbekannte Positionsreferenzen. Widersprüchliche
  Fulfillment-Daten werden jetzt als nicht verfügbar ausgewiesen; die zuvor
  unabhängig bestätigte Bestellung bleibt lesbar. Keine bestätigte Menge oder
  Postübergabe aus unvollständigen Daten.
- 39 fokussierte Python-Fachtests, Ruff und gezieltes mypy des Fallrouters mit
  Python-3.12-Typregeln bestanden. Keine native Oberfläche geändert, keine
  produktive Provideroperation, kein Rollout und kein Push.

## XW-CoPilot-Fallabgleich (18.12.2026)

- Die fehlenden Lesekonfigurationen für Fallabgleich und START auf XW-Product-Hub sowie XW-Flow ergänzt und die Dienste erfolgreich neu ausgerollt. Autorisierter lesender Abgleich einer vom Benutzer gemeldeten Bestellnummer ergab exakt einen Wix-Treffer, `matched` und Artikeldaten. Die Prüfung mit synthetischem fremdem Absender ergab `conflict` ohne Zuordnung oder Kundendaten; der unautorisierte Zugriff meldete HTTP 401. Die synthetische START-Statusanfrage ergab HTTP 200 ohne Zuordnung. Die verbundene Graph-Identität stimmt mit der konfigurierten Office-Mailbox überein. Keine produktive Mail gelesen oder versendet, kein Geschäftsdatensatz geändert.
- Sechs Office- und 20 Flow-Backend-Tests bestanden. Die eigentliche Outlook-Nachricht des Nutzers bleibt eine Betriebsprüfung beim erneuten Öffnen des Falls.

## CI- und Railway-Fehleranalyse (18.12.2026)

- Fünf wiederholt fehlgeschlagene Windows-UI-Tests auf feste logische Testgrößen, tatsächliche Scrollbereiche und abgeschlossene Qt-Layoutberechnungen abgestimmt. 38 gezielte pytest-/pytest-qt-Tests unter Windows bei `QT_SCALE_FACTOR=1.25` bestanden. Native Screenshots der Rechnungsansicht in `.tmp/invoice-desktop-*.png` und der Wasserzeichenansicht in `.tmp/watermark-preview/` mit synthetischen Testdaten kontrolliert. Die breite Rechnungsansicht zeigt die vier Aktionsspalten bei 1600 × 1000 logischen Pixeln.
- Railway behandelte normale Katalog-Worker-Meldungen auf stderr als Fehler. Der Worker schreibt strukturierte JSON-Protokolle auf stdout mit expliziter Stufe und meldet fehlgeschlagene Zyklen als Fehler. 29 gezielte Tests für Worker, sevDesk-Projektion und Content-Web, Ruff und gezieltes mypy bestanden. Die Prüfung verwendet isolierte Datenbanken und simulierte Provider.
- Die CI-Typprüfung verwendet Python-3.12-Typregeln passend zur installierten NumPy-Version. Die Callback-, Clearing-, Katalog- und Migrations-Typen sind präzisiert. Vollständiges mypy für 555 Quelldateien, Ruff und 102 gezielte Tests im Windows-Projektvenv einschließlich der fünf UI-Regressionen und der nachgezogenen Remote-Druck-Tests bestanden.
- Der vollständige anschließende GitHub-Testlauf bestätigte die fünf UI-Korrekturen (2948 bestanden, 10 übersprungen). Die verbleibende intermittierende Clearing-Regression reproduzierte sich lokal in 4 von 50 Läufen. Das Test-Setup verwendet nun eine isolierte SQLite-Datei mit getrennten Verbindungen für Polling und Worker und wartet auf dessen Abschluss. 29 Clearing-Tests und 100 von 100 wiederholten parallelen Polling-Läufen bestanden.

## CN23-Druck mit Datum, Unterschrift und Weisung bei Unzustellbarkeit (16.12.2026)

- Der direkte PLC-Druck ergänzt die A5-Druckfassung mit dem Tagesdatum und einer optionalen PNG aus `%LOCALAPPDATA%\XeisWorks\XW-Office\plc\holl_sign.png`. Die Weisung **Bei Unzustellbarkeit als preisgegeben behandeln** ist pro Dialog vorausgewählt und abwählbar. Das PLC-Original und die fertige A5-Fassung werden getrennt archiviert. Nachdrucke verwenden die vorhandene Druckfassung.
- 67 gezielte pytest-/pytest-qt-Tests unter Windows bei `QT_SCALE_FACTOR=1.25` sowie Ruff und gezieltes mypy bestanden. Der Test über **Zollerklärung erstellen** prüft beide Checkboxzustände, Datum, Testunterschrift und unveränderte Originaldatei mit simulierter PLC-Antwort und Druckwarteschlange. Weitere Tests prüfen mehrseitige PDFs, unbekannte Formulare und Nachdrucke.
- 13 vorhandene PLC-PDFs mit unterschiedlich positioniertem Unterschriftsblock im Speicher verarbeitet. Native Sichtprüfung bei 960 × 680 logischen Pixeln (DPR 1,5625) mit ein- und ausgeklappten Artikeldetails. Formularinhalt scrollbar, Druckoption und Druckschaltfläche sichtbar. Screenshots und synthetische A5-Druckansicht unter `.tmp/cn23-review/`. Kein physischer Probedruck und keine produktive PLC-Übermittlung.

## Digitalnoten-Altfall 22051 (16.12.2026)

- 201 gezielte pytest-/pytest-qt-Tests, Ruff und gezieltes mypy bestanden.
  Der Test mit synthetischen Daten verweigert die Freigabe für eine andere
  Wix-ID trotz gleicher Bestellnummer und blockiert die Entwurfserstellung
  bei Storno oder Erstattung. Die bestätigte Testmail schließt den lokalen
  Vorgang ohne erneuten Wix-Fulfillment-Aufruf ab.
- Native Sichtprüfung bei 850 × 620 und 1040 × 680 logischen Pixeln
  (DPR 1,5625) mit Zoom, Seitenwechsel, Freigabehinweis und der Aktion
  **Mailversand bestätigen**. Der simulierte Outlook-Entwurf erhielt die
  Testrechnung und die lizenzierte Test-PDF. Screenshots in
  `.tmp/digital-22051-altfall/`. Der produktive Versand steht aus.

## START bei kurzzeitigem Fehler des Labeldruckers (16.12.2026)

- Das lokale Protokoll zeigt zwei Labeldruckfehler beim Brother QL-800 mit
  Windows-Status `0x00000002`. Beim ersten hatte bPAC den Druckaufruf
  abgeschlossen und Windows einen neuen Auftrag gemeldet. Beim zweiten endete
  der Versuch vor dem Treiberaufruf. Elf Sekunden später bestätigte Windows
  das nächste Label.
- Beim Brother-Labeldruck wartet der Druckworker bei einem blockierenden
  Windows-Status bis zu zwölf Sekunden auf die Druckbereitschaft. Die
  Benachrichtigung für neue Aufträge startet nach der ersten Statusprüfung.
  Nach der Spooler-Bestätigung wird nur der Status erneut abgefragt. Die
  Fehlermeldungen zeigen, ob die Übergabe an Windows erfolgt ist.
- 311 gezielte pytest-/pytest-qt-Tests und nach den letzten Änderungen
  40 Tests für Druckwarteschlange und Druck-Backends bei `QT_SCALE_FACTOR=1.25`
  bestanden. Die Regression prüft die Erholung vor und nach dem Treiberaufruf,
  bleibende Druckerfehler und die Anzahl der bPAC-Aufrufe. Ruff, gezieltes mypy
  und die lesende Win32-Abfrage mit Benachrichtigungsregistrierung bestanden.
  Die beiden nativen Dark-Gold-Fehlermeldungen waren bei 500 × 184 logischen
  Pixeln (DPR 1,5625) vollständig lesbar. Screenshots unter `.tmp/address-label/`.
  Für die Prüfung wurde kein Papierdruck ausgelöst.

## Digitalnoten- und START-Abgleich für Wix-Bestellung 22051 (16.12.2026)

- Wix meldete lesend `APPROVED`, `PAID` und `FULFILLED` mit dem
  Rechnungsland `DE`, dem Notentitel Mnoschil (`XW-4516`) und `XW-033` als
  Handling. Die aktuelle Website-Versandregel enthält `DE`. Der lokale
  Druckcenter-Cache verweist für `XW-4516` auf `Mnoschil MNO.pdf`, die mit
  15 Seiten lokal lesbar ist. Für den konkreten sevDesk-Beleg stand kein
  autorisierter Lesezugang zur Verfügung.
- 269 gezielte pytest-/pytest-qt-Tests für den Lizenzablauf, Druckkatalog,
  Rechnungsverarbeitung und native Vorschau bestanden. Weitere 130 Tests
  für START und den Wix-Cache bestanden im Wiederholungslauf. Im vorherigen
  breiten Lauf öffnete der Wix-Cache-Nebenläufigkeitstest zwei statt eines
  Upstream-Abrufs. Ruff und gezieltes mypy bestanden.
- Nativer Windows-Dark-Gold-Dialog bei 850 × 620 und 1040 × 680 logischen
  Pixeln, gemessenes DPR 1,5625. Kontrolliert wurden die Ländersperre mit
  Quell-PDF, der Wix-Button, lange Titel, Zoom und Scrollen sowie der
  Outlook-Entwurf mit einer Rechnung und zwei lizenzierten Test-PDFs.
  Screenshots liegen in `.tmp/digital-22051/`. Die Versandaktionen wurden
  mit synthetischen Testdaten simuliert.
- `wix-sevdesk-api` auf `a01c304`: 140 Node-Tests bestanden, ein optionaler
  MySQL-Test war deaktiviert. Biome-Lint bestand. Der Webhook-Test prüft
  Zahlungssperre, Rechnungspositionen und erneute Ausführung mit demselben
  Rechnungsentwurf.

## Kontorelativer OneDrive-Ordner und Amazon-Einzelabruf (16.12.2026)

- 116 gezielte Windows-Tests für den Collector, die CLI und die Desktop-
  Oberfläche bestanden. Der simulierte Amazon-Abruf prüft LWA, die EU-
  Reportanfrage und den doppelt gepackten PDF-Report, den relativen
  Syncordner, Wiederholung ohne Duplikate sowie das Sperren fremder
  Downloadhosts. Der echte Abruf wartet auf Amazon-Freigabe und OAuth-Zugang.
- Der native Dark-Gold-Dialog wurde bei 900 × 560 und 800 × 490 logischen
  Pixeln geprüft (DPR 2,1875). Der umgeleitete Syncordner, der lange
  Anbietername, der fehlende Kontozugang und das Scrollen sind in
  `.tmp/amazon-onedrive/` dokumentiert. Die lokale Einstellung ist
  `OneDrive - XeisWorks\00 Finanzmanagement\02 Belege`. Die CLI hat die
  Existenz des tatsächlichen Zielordners lesend bestätigt.
- Ein Vorabtest verwechselte einen lokalen Testordner namens `onedrive` mit
  dem privaten Syncordner. Die drei dabei erzeugten synthetischen PDFs
  wurden nach SHA-256-Abgleich aus dem privaten Ordner entfernt. Die
  Auflösung wurde korrigiert, und die Qt-Tests nutzen isolierte Konten.
- Ruff und gezieltes mypy bestanden. Die vier Amazon-Formularseiten
  wurden für den Onboarding-Antrag begleitet. Der Antrag wird durch
  den Kontoinhaber geprüft und eingereicht. 49 weitere Tests für
  OneDrive-Pfade, Wasserzeichen und digitale Lizenzen bestanden.

## Amazon-Business-Monatsbelege und Doppler (16.12.2026)

- 144 gezielte pytest-/pytest-qt-Tests für den Collector und die Ausgabenprüfung.
  Der native ZIP-Test deckt zwei gültige Belege mit demselben Dateinamen,
  Datumsgrenzen, Prüfablage, kaputtes PDF und ZIP sowie Duplikate beim
  Wiederholen ab. Ein Windows-Test öffnet ein SQLite-Journal mit alter ACL
  erneut und liest die bestehende Providerverbindung.
  Ein bestehender Scrolltest des Lieferanten-Dialogs scheiterte in einem
  gemeinsamen Kurzlauf und bestand im gezielten Wiederholungslauf.
- Native Dark-Gold-Sichtprüfung bei 900 × 560 und 800 × 490 logischen Pixeln
  sowie 900 × 620 für die Ergebnisliste. `QT_SCALE_FACTOR=1.25`, gemessene
  DPR 2,1875. Langer Providername, sichtbare Importaktion, Formularscrollen
  und Dateiname im Tooltip geprüft. Screenshots in `.tmp/amazon-business-zip/`.
  PDF- und ZIP-Inhalte waren synthetisch. Die Abnahme mit einem echten
  Amazon-Konto und echten Belegen steht aus.
- Ruff, gezieltes mypy und Gitleaks für den vorbereiteten Commit bestanden.
  Die vier Doppler-Konfigurationen blieben unter `xw-office` erreichbar und
  enthielten keine leeren Einträge. Der
  Startvariablen-Test prüfte die vier benötigten Werte in `prd` ohne Ausgabe
  der Werte. Die BrowserStack-Variablen in `dev` wurden auf Vorhandensein
  geprüft. 15 Konfigurations- und Desktop-Starttests bestanden.

## Digitalnoten und aktive Wix-Versandländer (16.12.2026)

- 81 gezielte pytest-/pytest-qt-Tests und Ruff bestanden. Die Fälle prüfen eine
  Bestellung nach Portugal, die Sperre bei aktiviertem Druckversand und eine
  Änderung der Wix-Versandregion während eines geöffneten Falls. Der Clienttest
  prüft den erneuten Abruf, fehlende Versanddaten und die Anfrage ohne Zugangsdaten.
- Die native Qt-Suite lief unter Windows mit `QT_SCALE_FACTOR=1.25`. Die
  Typprüfung der beiden geänderten Module bestand mit Python-3.12-Typregeln,
  weil die installierten NumPy-Typen Python-3.12-Syntax verwenden.

## Lizenz-ID im Wasserzeichen (12.12.2026)

- 98 gezielte pytest-/pytest-qt-Tests, Ruff und gezieltes mypy bestanden.
  Die PDF-Prüfung liest die Lizenz-ID an beiden Rändern jeder Seite aus,
  auch bei langen und internationalen Namen. Die ID bleibt nach erneutem
  Laden und Generieren gleich, variiert je Titel und Bestellung und wird
  in den gespeicherten Dateidaten des Lizenzfalls mitgeführt. Die Prüfung deckt
  ältere Ausgaben, konkurrierende Dateinamen und veränderte PDFs ab.
- Native Windows-Sichtprüfung bei 1040 × 680 und 850 × 620 logischen Pixeln
  (DPR 2,5). Im Outlook-Mock enthielt der Entwurf die Rechnung und beide
  geprüften Noten-PDFs. Die Originale blieben unverändert. Screenshots in
  `.tmp/digital-license-id/`. Keine produktive Mail ausgelöst.

## Digital-Alternative – erneute Abnahme (12.12.2026)

- Wix Pay Links ergab lesend drei historische, bezahlte Digitalnoten-Bestellungen.
  Alle drei enthielten nicht versendbare CUSTOM-Positionen, `XW-033` und eine
  Rechnungsadresse. Der bereits dokumentierte Bridge- und sevDesk-Abgleich
  deckt dieselben historischen Bestellungen ab. Der Checkout-Einstieg wurde
  lokal mit synthetischen Daten geprüft (436 Vitest-Tests, ein Skip, und zehn
  Playwright-Fälle auf Windows-Chromium und mit Android-Viewport).
- Die Bridge verarbeitet denselben Webhook vor und nach Zahlung. Der Test
  prüft genau einen Entwurf, Titel und SKU trotz zugeordneter sevDesk-Artikel,
  beide Handlingpositionen und den Wiederholungsfall. 139 Node-Tests bestanden,
  ein optionaler MySQL-Test war in diesem Lauf deaktiviert. Biome-Lint bestand.
  Railway übernahm `d7ccc01` von `main`. Liveness und Readiness meldeten HTTP 200.
- In beiden START-Modi wurde der Fall aus einer zweiten Datenbanksitzung
  gelesen, bevor die Freigabe begann. 257 gezielte Python- und Qt-Tests,
  Ruff und gezieltes mypy bestanden. Die native Sichtprüfung bei 1040 × 680 und
  850 × 620 logischen Pixeln (DPR 2,5) prüfte lange Titel und Namen, die scrollbare
  Vorschau und die Aktionen. Zwei synthetische, mehrseitige Noten-PDFs trugen
  den Lizenznamen auf jeder Seite. Der Outlook-Mock erhielt beide Noten und
  die Rechnung. Screenshots liegen in `.tmp/digital-alternative-recheck/`.
  Für die Abnahme wurden keine echten Zahlungen und E-Mails ausgelöst.

## Digital-Alternative über Wix, sevDesk und START (12.12.2026)

- Die Website-Suite (436 Vitest-Tests, ein vorhandener Skip) und sieben
  lokale Playwright-Fälle für Checkout, Titelauswahl und unveröffentlichte
  Noten waren erfolgreich. Die Browserfälle verwenden synthetische Daten.
- Der Bridge-Test führt einen authentifizierten synthetischen Webhook mit
  zwei Notentiteln, zwei Handlingpositionen und einer US-Rechnungsadresse
  durch den Rechnungscontroller. Er prüft die Zahlungssperre, sevDesk-Kontakt,
  Rechnungsentwurf mit Wix-Bestellnummer und Wiederaufnahme ohne Duplikat.
  Die Bridge-Suite bestand mit 139 Tests. Der optionale Migrationstest
  bestand separat mit isoliertem MySQL 8.4 auf Windows. Railway übernahm
  Commit `0f216db` automatisch von `main`. Beide Health-Endpunkte meldeten
  danach HTTP 200.
- Die Office-Prüfung liest den sevDesk-Entwurf mit einer abweichenden
  Kundenreferenz über den regulären Parser und erwartet die Lizenzwarteschlange
  nach START. Ein Lauf verband Website-Webhook, Bridge-Rechnungsdaten und
  Office-Import direkt. 236 gezielte Tests, darunter native Qt-Tests bei
  `QT_SCALE_FACTOR=1.25` zu PDF-Vorschau und Outlook-Entwurf sowie die
  Wasserzeichenprüfung mit synthetischen PDFs, waren erfolgreich. Ruff und
  gezieltes mypy bestanden.
- Ein synthetischer Fall erzeugte im echten Windows-Qt-Dialog zwei
  personalisierte PDFs und übergab sie mit der Rechnung an den Outlook-Mock.
  Sichtprüfung bei 1040 × 680 und 850 × 620 logischen Pixeln (DPR 2,5).
  Screenshots liegen in `.tmp/digital-bridge-audit/`.
- Der gezielte lesende Abgleich über Wix Pay Links fand drei historische
  bezahlte Digitalnotenbestellungen mit US-Rechnungsadresse, CUSTOM-Noten
  und `XW-033`. Für alle drei meldete die Railway-Bridge `published` mit
  `PAID`. In sevDesk war je eine bezahlte Rechnung mit derselben Rechnungs-ID
  und der exakten Wix-Referenz vorhanden. Der neue Checkout-Einstieg wurde
  mit synthetischen Daten geprüft. Für die Abnahme wurden keine Zahlungen
  oder Mails ausgelöst.
- Der breitere Office-Lauf ergab 2.902 bestandene und acht übersprungene
  Tests sowie einen Fehler bei der EU-OSS-Layoutprüfung. Alle zehn Tests
  aus `test_oss_presentation.py` bestanden beim gezielten Wiederholungslauf.

## Nachprüfung digitaler Lizenzversand (12.12.2026)

- 2878 Tests der vollständigen Unit-/Qt-Suite bestanden. Der einzige Fehler
  betraf die Prüfung zur Scrollbarkeit des separaten Wasserzeichen-Tabs.
  Windows begrenzte bei hohem DPI die angeforderte Fenstergröße. Der Test
  begrenzt jetzt die Controls-Spalte direkt und prüft das tatsächliche Scrollen.
  Bei der anschließenden gezielten Prüfung bestanden alle 58 Tests.
- Synthetische Fälle decken den später bestätigten Wix-Abschluss ab. Der
  Statusabgleich wiederholt die Erfüllungsanfrage nicht. Die PDF- und
  Outlook-Tests decken lange Namen, polnische und japanische Zeichen sowie
  die ursprünglichen Dateipfade ab.
- Windows-Qt-Sichtprüfung bei 1040 × 680 und 850 × 620 logischen Pixeln
  (DPR 2,5). Screenshots in `.tmp/digital-licenses-audit/`. Ruff und
  gezieltes mypy bestanden. Outlook-COM und der Wix-Versandabschluss waren
  simuliert.


## Digitale Noten – Lizenzversand nach START (11.12.2026)

- Website- und Desktop-Verträge für veröffentlichte, unveröffentlichte und
  alte reine XW-010/XW-033-Bestellungen abgeglichen. Keine physischen
  Druckziele oder Lagerbuchung im Lizenzzweig; gemischte Altbestellungen
  werden nicht als vollständig digital behandelt. Details in
  [DIGITAL_LICENSE_FLOW.md](DIGITAL_LICENSE_FLOW.md).
- Native Windows-Qt-Kontrolle im Dark-Gold-Theme, QT_SCALE_FACTOR=1.25
  (gemessene DPR 2,5), Dialoggrößen 1040 × 680 sowie 850 × 620 logische
  Pixel. Synthetische Screenshots in `.tmp/digital-licenses/`:
  erste/alle PDF-Vorschauen, große Titel, fehlende Zuordnung, Seitenbreite,
  scrollbare Vorschau und dauerhaft sichtbare, zustandsabhängige Aktionen.
  Nach der ersten Sichtprüfung Auswahlhöhe und Footer korrigiert.
- 394 gezielte pytest-/pytest-qt-Regressionen bestanden: START, Wix-Parsing, Titelzuordnung,
  Quell-/Ausgabehash, Zahlungsfreigabe, Outlook-COM (Anhänge vor Anzeige),
  eindeutiger Entwurf-ID, persistentem Abschlussstatus und Wiederaufnahme;
  Ruff und gezieltes mypy (Python 3.14) erfolgreich.
- Website: 405 Vitest-Tests bestanden, ein vorhandener Cross-Repo-Test
  übersprungen; TypeScript-Prüfung und ESLint der geänderten Dateien
  erfolgreich. Zwei lokale Chromium-Playwright-Fälle mit realen
  DOM-Bedienelementen und gemocktem Velo (1280 × 720 sowie 393 × 852):
  Eingabevalidierung, Busy-Sperren, Fehler/Wiederholung und Weiterleitungsziel.
  Der echte Wix-Editor/Checkout und die tatsächliche Outlook-Sitzung
  bleiben separate Betriebsabnahme; keine produktive Anmeldung, Bestellung,
  Zahlung, Mail, Druck oder Fulfillment zur Prüfung, kein BrowserStack.

## Wasserzeichen – Notenquelle und PDF-Vorschau (11.12.2026)

- Die PDF-Dateiauswahl startet bei jedem Aufruf in
  `OneDrive - XeisWorks\02 XeisWorks\05 Noten` (konto-relativ, lokal aufgelöst).
  Der Ordner wurde auf diesem PC lesend als vorhanden bestätigt. Fehlende
  Konten und Ordner führen zu einer Meldung statt zur falschen Startablage.
- Native PDF-Vorschau der gespeicherten Ausgabe mit Seitenwechsel und Zoom;
  Übergabe genau dieser Ausgabe an das Standardprogramm per Qt-Datei-URL
  (gemockt). Abbruch, geänderte Eingaben, fehlgeschlagene Erstellung,
  Vorschau-/Öffnungsfehler und fehlende Ausgabedateien geprüft.
- 55 gezielte pytest-/pytest-qt-Tests unter Windows mit `QT_SCALE_FACTOR=1.25`
  bestanden. Dark-Gold-Screenshots in `.tmp/watermark-preview/` bei 1060 × 680
  logischen Pixeln und größerer Ansicht kontrolliert; lange Pfade, vertikales
  Scrollen und deaktivierte Aktionen geprüft. Ruff und mypy
  (Python 3.14, beide geänderten Quelldateien) erfolgreich. Ausschließlich
  synthetische PDF-Ausgaben, keine produktive Änderung oder BrowserStack-Sitzung.

## Wasserzeichen und OneDrive (11.12.2026)

- 54 gezielte pytest-/pytest-qt-Tests unter Windows mit `QT_SCALE_FACTOR=1.25`
  bestanden, einschließlich PDF-Ausgabe, konto-relativer Pfade, fehlendem
  OneDrive-Konto und digitalem Rechnungsanhang. Native Dark-Gold-Ansicht bei
  1060 × 680 logischen Pixeln kontrolliert. Ruff erfolgreich.
- Doppler `xw-office-desktop/dev` und die lesende Auflösung des vorhandenen
  OneDrive-Zielordners erfolgreich; kein produktiver PDF-Export. Der optionale
  Pfad-Override ist in `dev` nicht gesetzt. Mypy für die vier Quelldateien
  erfolgreich mit Python 3.14; die konfigurierte Prüfung für Python 3.11
  scheitert zuvor an einer installierten NumPy-Stubdatei mit Python-3.12-Syntax.

## Rechnungssuche und Wix-Bestellungen (11.12.2026)

- Das Desktop-Log zeigt nach einem START-Lauf einen Reload mit zwei Entwürfen. Die neueren Rechnungen wurden erst beim späteren manuellen Nachladen angehängt. Die native Regression prüft das automatische Nachladen während der Suche, das Zurücksetzen über das X, verspätete Ergebnisse und die Wiederholung nach Ladefehlern. Der Cache für die erste Seite bleibt auch bei zusätzlich angezeigten Vorkassefällen nutzbar.
- Der lesende Wix-Abgleich ergab genau einen Treffer für Bestellung #21568 und dieselbe Bestell-ID im lokalen Cache. Der Dashboard-Pfad entspricht dem Wix-Store-Navigationsleitfaden. Die Browserübergabe wurde im Qt-Test geprüft. Chrome leitete im separaten, unangemeldeten Profil zum Wix-Login um.
- Das START-Protokoll enthält 16 HTTP-422-Warnungen zum Status bereits verknüpfter oder gebuchter Transaktionen. sevDesk dokumentiert 200 als „Linked“ und 400 als „Booked“. Der Regressionstest prüft beide Zustände und das bestehende Verhalten bei Status 100 mit HTTP-Mocks.
- Native Windows-Kontrolle im Dark-Gold-Theme bei 1120 × 680 logischen Pixeln und gemessenem Qt-Skalierungsfaktor 1,5625. Synthetische Screenshots in `.tmp/rechnungen-suche/` zeigen Suchtreffer, zurückgesetzte Rechnungsliste, WIX-Aktion und Nachladen.
- 311 fokussierte pytest-/pytest-qt-Tests einschließlich schneller Ansichtswechsel, Ruff und gezieltes mypy bestanden. Die Ursache der im Log erfassten UI-Pausen bis 1,8 Sekunden während des Druckens bleibt offen. Für die Abnahme wurde kein physischer Druck ausgelöst.

## Finanzamtszahlung UVA und EU-OSS (08.12.2026)

- Offizielle BMF-Bankverbindung der Dienststelle Judenburg Liezen mit
  Doppler intern abgeglichen; Empfänger für UVA und EU-OSS konfiguriert.
  Beide getrennten Abgabenkontonummern formal gültig und unterschiedlich.
  Bereits offener UVA-Fall exakt zum bestätigten Hash geprüft und nur
  dessen Empfänger korrigiert, QR regeneriert. Keine Banktransaktion.
- PSA: Verrechnungsweisung enthält Zeitraum, ganzzahligen Centbetrag
  und Abgabenart U bzw. UU; separate Steuernummer gehört nicht hinter das
  Plus. Beide vom Anwender genannten Formate exakt reproduziert.
  82 gezielte Office-Tests, 80 Flow-Backendtests, Ruff und Office-mypy
  erfolgreich. EU-OSS-Beleg weiterhin im Portal abgeben und separates
  Abgabenkonto/Bankverbindung anhand der Portalinformation bestätigen.
- Native Dark-Gold-Ansicht der Portalreferenz-Warnung kontrolliert
  (`.tmp/oss-payment-reference-warning.png`); Flow-Build und Lint erfolgreich
  (vorbestehende Warnungen), 2 Chromium-E2E-Tests in Desktop- und
  Android-Viewport einschließlich sichtbarer Verrechnungsweisung und QR.

## UVA-Zahlungsweitergabe an XW-Flow (08.12.2026)

- Lesender Abgleich der zuletzt bestätigten produktiven UVA mit dem lokalen
  Snapshot: Berechnungshash übereinstimmend, positive Zahllast. Das
  Dispatch-Journal bestätigte beide Empfänger (sevDesk und transfer@) je einmal
  als gesendet. Keine Belegdaten, Zugangswerte oder Beträge ausgegeben.
- Neue UVA-Zahlungsdaten: separate Abgabenkontonummer mit Prüfziffer, U30/U,
  Zeitraum, Betrag und Verrechnungsweisung in Cent. Getrennte Folgeaktionen
  und wahrheitsgemäße Versandstatusanzeigen. 46 gezielte Python-/pytest-qt-
  Tests, Ruff und mypy erfolgreich. Native Dark-Gold-Screenshotprüfung
  `.tmp/uva-followup-result.png`. Kein erneuter Versand oder Bankauftrag.
- XW-Flow: 79 Backend-Tests, 6 Vitest-Tests, erfolgreicher Build und Lint
  (vorbestehende Warnungen), 2 Chromium-E2E-Tests mit Desktop- und
  Android-Viewport sowie visueller Kontrolle der Dialoge. Gitleaks über
  Historie und staged Diff ohne Findings. Backend und Frontend automatisch
  deployt (Commit `da8e21b6`, Status SUCCESS).
- Produktive, ausschließlich lesende Abnahme nach Rollout: genau ein offener
  Fall zur bestätigten UVA, Status ready; Zeitraum und Betrag stimmen mit
  der bestätigten lokalen Berechnung überein. Prüfziffer gültig. QR im
  Speicher erzeugt und dekodiert; Betrag, TAXS und Steuernummer stimmen mit
  dem Fall überein. Keine Werte, QR-Inhalte oder Zugangsdaten ausgegeben.
  Bank-App-Import der Verrechnungsweisung bleibt eine manuelle Prüfung.

## FinanzOnline-Konfiguration (08.12.2026)

- Doppler-Abgleich ausschließlich nach Namen, Belegungszustand und internem
  Gleichheitsvergleich, ohne Ausgabe von Zugangswerten. UVA-Zahlungsreferenz
  verwendet die FinanzOnline-Steuernummer, sofern kein abweichender
  `TAX_NR_UVA`-Override gesetzt ist; EU-OSS bleibt unverändert.
- 116 gezielte pytest-/pytest-qt-Tests (UVA-SOAP-Mock, UVA- und ZM-Service,
  Steuerfolgeaktionen, EU-OSS und Ergebnisdialog) bestanden; Ruff und
  gezieltes mypy erfolgreich. Keine sichtbare UI-Änderung, kein FinanzOnline-
  Login, keine echte Übermittlung oder Zahlung; kein BrowserStack erforderlich.

## Auswahl und Abnahme

| Änderung | Verbindliche Prüfung |
|---|---|
| Python-Service/DB | pytest mit Mocks, relevante Integrations-Tests, Ruff und mypy |
| Windows-Desktop/PySide6 | pytest-qt, Windows-Screenshot im tatsächlichen Theme; lange deutsche Texte, kleine Fenster, DPI, Tastatur, Scrollen, Abbruch und deaktivierte Buttons prüfen |
| React-Web/PWA | Vitest, Build und bei UI-/Flow-Änderungen Playwright; Desktop und Android-Viewport prüfen |
| Design/Figma | vorhandenen konkreten Figma-Link/Designkontext lesen; relevante Komponenten und Variablen übernehmen, dann Code testen |
| Reale Browser-/Gerätekompatibilität | BrowserStack Automate/Live bzw. App Automate, ausschließlich Windows oder Android; geeignete lokale oder Staging-Testumgebung ohne echte Kundendaten |

Vor Änderungen prüfen, welche Tools verfügbar und relevant sind. Nach Änderungen Tests, Plattform, Ergebnisse und ggf. nicht verfügbare externe Gates festhalten. Kein BrowserStack für native PySide6-Fenster: dafür ist der lokale Windows-Qt-Test zuständig. Keine Cloud-Sitzung für triviale Backend-Änderungen oder ohne geeignete Testumgebung starten.

## MCP-Verbindungen

Die versionierten Workspace-Konfigurationen `.vscode/mcp.json` und `.mcp.json` enthalten Figma Remote-MCP, BrowserStack MCP und Playwright MCP. Node.js 22+ sowie die Doppler CLI müssen lokal verfügbar sein. Die npm-Versionen der MCP-Server sind im Repository festgelegt. Bei einer neuen Installation/IDE die Workspace-MCP-Server freigeben und starten. Codex kann die Server alternativ benutzerweit registrieren; niemals Secrets direkt als CLI-Argument in die Konfiguration schreiben.

- **Figma:** OAuth im Client, bestehende Integration siehe [FIGMA.md](FIGMA.md). Für MCP ist kein PAT erforderlich. Nur wenn Code Connect bewusst veröffentlicht wird, ggf. einen separat berechtigten `FIGMA_ACCESS_TOKEN` sicher im Entwicklungs-Doppler hinterlegen; keine OAuth-Sitzungen exportieren.
- **BrowserStack:** `BROWSERSTACK_USERNAME` und `BROWSERSTACK_ACCESS_KEY` sind in `xw-office/dev` vorhanden. Der MCP-Start mit `doppler run --project xw-office --config dev --only-secrets BROWSERSTACK_USERNAME,BROWSERSTACK_ACCESS_KEY --no-fallback` injiziert nur diese beiden Variablen. Kein Kopieren nach `prd`. Der BrowserStack-Account wurde per lesendem API-Aufruf verifiziert; kein Tokenwert, kein Auth-Header und keine privaten Sitzungsdaten in Logs oder Quellen.
- **Playwright:** lokal, Chromium, isolierte Browserkontexte; kein Access Key erforderlich. Die Python-Version (Invoice Collection) und die separat lock-gepinnte Node-Version für Product Hub benötigen jeweils die zugehörigen Browser-Binaries.

## Lokale Tests ausführen (Windows)

```powershell
.\.venv\Scripts\python.exe -m pytest tests/ui/test_prepayment_action_dialog.py -q
.\.venv\Scripts\python.exe -m playwright install chromium
cd web/product-hub
npm ci
npx playwright install chromium
npm run test:e2e
npm test
npm run build
```

Playwright startet einen lokalen Vite-Build-Preview-Server auf 127.0.0.1:4173. Der Smoke-Test benutzt ausschließlich synthetische Daten, blockiert API-Aufrufe und prüft Chromium im Windows-Desktop-Viewport sowie Android-Chrome-Emulation. Emulation ist kein Test auf einem realen Android-Gerät. BrowserStack-Testjobs werden nicht automatisch auf jedem Commit gestartet (Kosten, Testumgebung, Zugang).

## BrowserStack-Plattformrichtlinie

Bei jedem Cloud-Test vor Start die angeforderte Plattform überprüfen. Erlaubt: **Windows 10/11** (Chrome/Edge/Firefox nach Bedarf) und **Android** (Chrome auf echten Android-Geräten). Keine iOS-/macOS-/Linux-Sessions, auch nicht über Standard-Matrizen oder automatische Vorschläge. Native Android-App-Tests nur, wenn eine dafür vorgesehene Test-App vorliegt. Niemals produktive API-Keys, echte B2B-Kunden oder Live-Zahlungsvorgänge in Cloud-Sessions einbeziehen. Für Playwright auf Android die mit BrowserStack aktuell kompatible Framework-Version prüfen; lokale Node-Version und Cloud-Version können unterschiedlich sein.

Offizielle Dokumentation: [BrowserStack MCP](https://www.browserstack.com/docs/browserstack-mcp-server/get-started/local-mcp), [BrowserStack Playwright-Plattformen](https://www.browserstack.com/docs/automate/playwright/browsers-and-os), [Playwright](https://playwright.dev/docs/intro), [Doppler CLI](https://docs.doppler.com/docs/cli).

## Verifikation am 04.12.2026

- BrowserStack: API-Authentifizierung aus Doppler dev HTTP 200, MCP-Protokollinitialisierung und Tool-Liste erfolgreich (50 Tools). Keine Cloud-Session gestartet.
- Playwright: Python- und Node-Chromium lokal installiert, MCP-Protokollinitialisierung und Tool-Liste erfolgreich (25 Tools); Product-Hub-E2E auf Windows-Chromium und Android-Chrome-Emulation bestanden.
- Figma: Konto über die bestehende ChatGPT-Figma-Verbindung bestätigt. Lokaler Codex-CLI-Server registriert; dessen separate OAuth-Metadaten-Erkennung meldete einen Fehler. Bei Bedarf im VS-Code-/Codex-Client erneut anmelden; keine PATs als Ersatz erfinden oder im Repo speichern.
- B2B-Popup: tatsächlicher Dark-Gold-Screenshot kontrolliert; vertikal angeordnete Aktionen, breitere Buttons, scrollbarer Text und lesbarer deaktivierter Zustand. 134 gezielte Python-Tests bestanden; Ruff und gezielte Typprüfung erfolgreich. Web: 2 Playwright-Tests, 7 Vitest-Tests, Build und Lint erfolgreich.

## Desktop-Shutdown und Neustart am 06.12.2026

- Lokale Logs: Start 21:56:53, Hauptfenster 21:57:08; Schließen 21:57:29, vollständiger Shutdown/Exit-Code 0 erst 21:59:36 (127 Sekunden). Neustarts zwischen diesen Zeitpunkten wurden korrekt von der Instanzsperre abgewiesen. Die alten Shutdown-Logs nennen keine konkreten Job-Keys, daher ist eine eindeutige Zuordnung aller wartenden Worker nicht möglich. Zuvor wurden auch DB-Verbindungsabbrüche/Timeouts beim Lageralarm und sevDesk-Index protokolliert. Kein permanenter Lock: nach Abschluss war die Sperre wieder frei.
- Abbruch: laufende Druck- und Schreibvorgänge werden nicht gewaltsam beendet; Job-Tokens, Badge-Folgeabrufe, Preload, optionale Sendungs-Prefetches und Rechnungsübersichts-Paginierung respektieren den Shutdown. Keine neuen verzögert aufgebauten Rechnungsseiten; Job-Keys und Worker-Funktionsnamen werden während des Wartens protokolliert. Lageralarm-Badge zählt mit einer SQL-Abfrage statt Detailauflösung je Alarm.
- Windows/PySide6: 165 gezielte Unit-Tests, 144 UI-Tests ohne tatsächlichen Anwendungs-Exit und 2 separate `qt_application_exit`-Tests bestanden (311 insgesamt). Die tatsächlichen Exit-Tests separat ausführen, damit der gemeinsam genutzte Qt-Testeventloop andere Tests nicht beeinflusst. Ruff und mypy der 10 geänderten Quelldateien erfolgreich.
- Native Screenshot-Abnahme: `.tmp/shutdown/shutdown-status.png` (Dark Gold, 1024 × 700 logische Pixel, 1792 × 1225 physische Pixel) visuell kontrolliert; Statusmeldung lesbar, Navigation deaktiviert. Zwei aufeinanderfolgende unabhängige Qt-Prozessstarts mit synthetischem verzögertem Worker: Sperre während des Beendens aktiv, Exit-Code 0, Sperre danach unmittelbar wieder erwerbbar. Auch die Instanzsperre des aktuellen Checkouts ist frei. Keine produktiven API-Aufrufe/Schreibtests, kein BrowserStack (native Qt-Oberfläche).


## Offene Sendungen – Adressanalyse und PDF-Anhänge (08.12.2026)

- Ursache: Der vollständige aktuelle Mailtext konnte im Conversation-Abruf untergehen; die alte Fallback-Erkennung erwartete eine explizite Adressüberschrift und getrennte Zeilen. Eine unlabeled Anschrift mit Straße/Hausnummer und PLZ/Ort in einer gemeinsamen, komma-getrennten Zeile wurde nicht zuverlässig übernommen. Zusätzlich war der Adress-Fallback fälschlich an fehlende Produkte gekoppelt.
- Aktuelle Mail als vorrangiger Kontext; vollständige, eindeutige Anschrift auch ohne Überschrift; schema version 6 invalidiert alte Analysen. KI-Prompt fordert deutsche, handlungsorientierte Zusammenfassung. PDF-Namen werden erkannt und nur bei ausdrücklichem Bezug auf Versandangaben wird Dokumenttext für die Analyse gelesen. Das PDF darf selbst das Druck-/Versandobjekt sein. Keine fingierten Katalogpositionen.
- PDF-Ansicht: lokale QPdfView-Vorschau über alle Seiten, Standardprogramm über QDesktopServices, asynchroner Abruf und temporäre Datei (max. 20 MB). Mailverlauf ohne Quellenzeile; größere scrollbare Zusammenfassung. An Flow gehen abgeleitete Fakten und authentifizierte Anhangreferenzen, keine Mailtexte oder PDF-Binärdaten.
- Live-Verifikation der aktuellen offenen shipping@-Mail über vorhandenes OAuth und Doppler dev, nur lesend; Cache ausschließlich im Speicher: vier Adresszeilen, Übereinstimmung mit der aktuellen Mail, ein erkanntes PDF, PDF heruntergeladen und im Speicher gerendert, PDF in Zusammenfassung genannt, Cache-Roundtrip erfolgreich. Keine Mail-/Kundendaten, Dateinamen oder Inhalte in Testausgaben. Dev hatte weder direkten OpenAI-Key noch konfigurierte Dev-DB/Fernet; Live-KI daher nicht verifiziert, stattdessen synthetischer Test des strikten OpenAI-Schemas/Prompts und eines Modellresultats mit fehlender Adresse. Keine Statusänderung, kein Druck/Versand, keine Live-Flow-Schreiboperation.
- 70 fokussierte Python-Tests (inkl. pytest-qt, native mehrseitige PDF-Vorschau und Standardviewer-Handoff), Ruff und gezieltes mypy bestanden. Native Dark-Gold-Screenshots bei 1100 × 700 logischen Pixeln / 125 % Skalierung und im PDF-Dialog unter `.tmp/shipping/` visuell kontrolliert; lange Dateinamen per Tooltip, Zusammenfassung scrollbar, PDF-Bedienung sichtbar. Keine BrowserStack-Session (native Qt); Flow-Webtest separat in XW-Flow.

## START – Zahlungszuordnung bei Druckfehlern (08.12.2026)

- Lokales START-Protokoll: 12 fehlgeschlagene Labeldrucke (Brother QL-800 meldete offline/angehalten/Fehler); für alle 12 wurde die Zahlungsphase ausgelassen. Die Statuskreise spiegeln den tatsächlichen sevDesk-Rechnungsstatus wider, nicht den Druckstatus.
- Nach bestätigter Rechnungsfreigabe wird die Zahlungsprüfung auch bei fehlgeschlagenem Rechnungs-, Lieferschein- oder Labeldruck im nachgelagerten START-Worker ausgeführt. Das gilt ebenso bei der Wiederaufnahme bereits finalisierter Rechnungen. Druckfehler bleiben im Journal bestehen; Wix-Fulfillment und Kundenmail werden in diesem Fehlerpfad nicht ausgelöst. Die bestehenden Zahlungsnachweis-, Vorkasse- und Transaktionsprüfungen bleiben erhalten; Entwürfe und stornierte Rechnungen werden in diesem Fehlerpfad nicht gebucht.
- 207 fokussierte Unit-/Workflow-Tests bestanden (darunter 10 neue Fälle für initialen START und Wiederaufnahme, bezahlte/unbezahlte Bestellungen, Rechnungs-/Labeldruckfehler, wiederholten START ohne Doppelbuchung, fehlgeschlagene Freigabe und Storno). 137 native pytest-qt-Tests für Rechnungen/Tagesgeschäft bestanden. Ruff und gezieltes mypy erfolgreich. Windows-Dark-Gold-Screenshots `.tmp/invoice-desktop-dark.png` und `.tmp/invoice-desktop-compact.png` bei 125 % Skalierung visuell kontrolliert (gelbe und grüne Kreise, lange Kundennamen, kompakte Ansicht). Keine produktiven Buchungen, Mail- oder Versandoperationen zu Testzwecken; kein BrowserStack für native Qt.

## START – Druckerprüfung und RUN-Historie (08.12.2026)

- Live-Windows-Queue-Abfrage (nur lesend): für START ist „Rechnungen“ erreichbar, „Brother QL-800“ meldet nicht bereit. Derselbe Spooler-Statusfilter wie beim Druck verhindert, dass eine installierte Offline-Warteschlange als bereit gilt. Vor START asynchron prüfen; „Start ohne diese Drucker“ überspringt nur die bewusst freigegebenen nicht erreichbaren Druckziele, „Drucker erneut prüfen“ führt bei Erfolg automatisch die normale START-Vorprüfung fort. Kein Löschen oder erneutes Absenden von Spooler-Aufträgen.
- Bewusst übersprungene Ausgaben bleiben offen; bestätigte Rechnung, Lagerbuchung, Zahlungsprüfung, Wix und Mail laufen wie gewohnt. Bei Wiederaufnahme nur fehlende Schritte ausführen; bestätigte Ausgaben und externe Operationen nicht wiederholen. Ein bestätigter, noch nicht gedruckter Lieferschein inklusive geprüfter Adresse bleibt bis zur Ausgabe im bestehenden Fulfillment-Journal erhalten. Unvorhergesehene Druckfehler ohne Freigabe und bestehende Bestands-/Vorkasse-Gates bleiben echte Fehler bzw. Sperren.
- AKTUELL: Kunden und aggregierte Produkte beziehen sich auf dieselbe seitenübergreifende Entwurfsmenge, unabhängig von der Tabellensuche. RUN-Historie: bestätigte Rechnungen auch bei späteren Druck-/Fulfillmentfehlern speichern; wiederaufgenommene Rechnungen bleiben beim ursprünglichen Lauf. Fehlende Wix-Positionen nicht als vollständige Produktliste ausgeben. Historische Rekonstruktion nur aus exakten IDs und bei eindeutigen lokalen START-Protokollen (bekannte Laufmitgliedschaft, Zeit, Anzahl finalisierter Rechnungen und Fehlerzahl müssen passen); anschließende Produkt-/Kundendaten-Rekonstruktion aus den verifizierten Beleg-IDs. Test der heutigen lokalen Protokolle mit synthetischer alter Snapshot-Struktur ergab 13 statt 1 Rechnungen und 12 physische Druckziele. Keine produktiven Historieneinträge zu Testzwecken geschrieben; Datenreparatur erfolgt bei der nächsten normalen Historienwiederherstellung.
- 252 fokussierte Unit-/Workflow-Tests und 143 native pytest-qt-Tests einschließlich Suchfunktion bestanden. Ruff und mypy der neun betroffenen Quelldateien erfolgreich. Native Windows-Screenshot-Abnahme `.tmp/start-printer-dialog.png` (125 %, Dark Gold): beide Druckernamen inklusive langem Warteschlangennamen lesbar; Text scrollbar, beiden Aktionen mit Icons und ausreichender Breite. Keine produktiven Druck-, Buchungs-, Mail- oder Versandoperationen; kein BrowserStack (Qt nativ).


## Ausgabenprüfung – Spalten, Zeitfenster, Belege und Zweckregeln (08.12.2026)

- Native Qt-Tabellen: inhaltsabhängige Breiten statt alter lokaler Headerzustände, vollständige Datums- und Betragsanzeige, Zweck/Referenz auf 40 Zeichen plus drei Punkte gekürzt (vollständiger Text in Tooltip und Dialog), 25 statt 28 logische Pixel für Kategoriekreise. Belegaktionen reservieren anhand der tatsächlichen Icons Platz; Belegscan-Status und fehlende Belege sind unterscheidbar.
- Monats-/Quartalsauswahl: fünf Kalendertage vor und nach dem gewählten Zeitraum in Cache, sevDesk-Synchronisierung sowie zusätzlichen und gemeinsamen Ausgaben; November 2026 = 27.10.–05.12.2026. Benutzerdefinierte Zeiträume bleiben exakt. Überlappende Konto-Zahlungen farblich markiert; die effektive Zeitspanne ist im Tooltip am Datumsfilter sichtbar. Stale-Load- und Tenant-Prüfungen verwenden den effektiven Zeitraum.
- Belegflow: einzelne sevDesk-Beleg- und Portal-Icons, zusätzliche Portale auch bei vorhandenen Links anlegbar, jedes manuelle Attachment einzeln erreichbar, Kontextmenü für Öffnen und Verwaltung. Portal-Dialog mit scrollbaren URLs, dauerhaft sichtbarer Hinzufügen-Aktion, optionaler bearbeitbarer IBAN und HTTPS-Validierung. Mehrere URLs in einer gemeinsamen Datenbanktransaktion; Mandant/Empfänger/IBAN/URL bestimmen die Zuordnung, erneutes Anlegen reaktiviert bestehende Regeln, inaktive Portale erscheinen nicht in der Tabelle.
- Zweckregeln: aktueller vollständiger Anzeigetext markierbar, Live-Vorschau mit derselben literalen, case-insensitiven Bereinigung wie im Service; vollständiges Ausblenden ergibt einen Gedankenstrich statt Rückfall auf den Originaltext. Unveränderte Bank-Originaldaten separat kopierbar. Anlegen, Bearbeiten, Aktivieren/Deaktivieren in derselben mandantenspezifischen Datenbank und mit Cache-Neuladen auch nach laufender Synchronisierung.
- 117 fokussierte pytest-/pytest-qt-Tests (Ausgabenservice, Referenzparser, XeisWorks/WüdaraMusi, Repository, Rechnungscollector) bestanden; zusätzlich native Qt-Prüfung mit QT_SCALE_FACTOR=1.25 (32 UI-Tests bestanden). Ruff und gezieltes mypy der fünf Quelldateien erfolgreich. Windows-Screenshots mit synthetischen Daten in `.tmp/expense-review/`: Dark Gold und Light Gold (Tabelle und Zweckdialog), Portal-Dialog mit scrollbaren URLs visuell kontrolliert. Bei der Screenshot-Abnahme die zusätzliche Textbreite zur vollständigen Darstellung großer Beträge/Daten korrigiert und erneut geprüft.
- Playwright/BrowserStack sind keine Ersatzprüfung für native PySide6-Dialoge; keine Cloud-Sitzung und keine produktive Anmeldung/Belegänderung während der Tests. Die echte Synchronisierung erfolgt beim regulären Öffnen beziehungsweise Aktualisieren der Anwendung.


## Ausgabenprüfung – kompakte Kategorie-, Beleg- und Portalspalten (08.12.2026)

- Banktabelle: Kategoriekreise 19 statt 25 logische Pixel, schmalere Abstände, lesbare Kürzel einschließlich PRIV/MUS; Trefferfläche rund um die Kreise bleibt erweitert. Zeilenhöhe 28 statt 32.
- Beleg: ein mittig ausgerichtetes sevDesk-Symbol bei vorhandenen Dokumenten, sonst `-`. Neue Spalte `+`: bei vorhandenem Beleg leer, sonst blaue Weltkugel bei gespeicherter URL oder einfaches Plus zum Hinzufügen. Mehrere Belege/Portale sind über ein natives Auswahlmenü einzeln erreichbar. Unvollständige Belegscans bleiben im Tooltip erkennbar. Zusätzliche Ausgaben und eingebettete Kalkulation behalten ihren Beleg-/Anhang-Workflow.
- 120 fokussierte Unit-/UI-Tests einschließlich Kalkulation bestanden; nach Anpassung der Kategorie-Trefferfläche die beiden nativen Interaktionstests bei QT_SCALE_FACTOR=1.25 erneut bestanden. Alle sechs Kategorien, leere Zellen, einzelner Beleg/Portal, Plus und Auswahlmenüs mit mehreren Dokumenten/URLs per echten Qt-Klicks geprüft. Ruff und gezieltes mypy erfolgreich. Dark-Gold-/Light-Gold-Screenshots unter `.tmp/expense-review-compact/` visuell kontrolliert. Ausschließlich synthetische Daten, keine Produktivlinks geöffnet, keine BrowserStack-Sitzung für native Qt-Ansicht.


## Notendruck CONTRA (08.12.2026)

- Lokales Protokoll: sevDesk-Artikel XW-7551 am 06.12. angelegt; am 08.12. um 10:32?10:33 zwei Spooler-Best?tigungen f?r Brosch?re (1?12) und Simplex (13?15), aber keine Bestandsbuchung protokolliert. Sechs sp?tere Vorbereitungen bis 14:59 waren erfolgreich, ohne einen Druckauftrag einzureihen. Vergleich XW-450 um 14:39: beide Druckziele und Bestandsbuchung erfolgreich. Die drei betreffenden Windows-Warteschlangen sind bei der lesenden Pr?fung bereit und leer. Die inzwischen 18-seitige Original-PDF lie? sich mit unver?ndertem Druckplan in 12 und 6 Seiten extrahieren; keine Druckausgabe ausgel?st.
- Reproduzierter Fehlerpfad: neu gespeicherte Druckkonfiguration kann ohne sevDesk-ID existieren; der alte Controller druckte trotzdem und hinterlie? einen SKU-bezogenen unknown-Claim. Wiederholungen blieben dadurch vor Dispatch gesperrt. Jetzt bleibt eine vorhandene Artikel-ID beim Konfigurationsrefresh erhalten; bei fehlender ID wird vor Claim/Dispatch der exakte sevDesk-Artikel aufgel?st. Ohne verifizierte Zuordnung kein Druck. Alte SKU-Claims werden nicht umgangen; Blockiergrund wird protokolliert und bei Einzelaktion angezeigt. Ausschlie?lich die alte Sperre nach best?tigt versendetem, nicht gebuchtem Druck kann nach bewusst best?tigtem Papier-/Warteschlangen-/Bestandsabgleich protokolliert freigegeben werden; kein automatischer Neudruck/Bestands?nderung.
- Dev-Doppler enth?lt keinen autorisierten DB-/sevDesk-Zugang: produktiver Claim und physischer Ausgabestatus folglich nicht direkt verifiziert. Keine Live-Claims oder Best?nde ver?ndert. 205 fokussierte pytest-/pytest-qt-Tests (Claims, Druckentscheidung, PDF-Plan, Catalog, Rechnungen) bei QT_SCALE_FACTOR=1.25 bestanden; Ruff und mypy der vier Quelldateien erfolgreich. Native Windows-Dark-Gold-Dialogkontrolle `.tmp/contra-claim-dialog.png`, Abbruch als Standard und Best?tigung ohne Neudruck getestet. Kein BrowserStack f?r native Qt.

### Product Hub: BrowserStack Automate (2026-12-09)

Aus `web/product-hub` mit exakt zwei Plattformen (Windows 11 Chrome 151, echtes Android 14 Galaxy S24):

```powershell
npm ci
doppler run --project xw-office --config dev --only-secrets BROWSERSTACK_USERNAME,BROWSERSTACK_ACCESS_KEY --no-fallback -- npm run test:browserstack
```

SDK/Playwright sind lock-gepinnt; keine Secrets in `browserstack.yml`. BrowserStack Local ist bewusst deaktiviert: das gebaute Bundle und synthetische API-Antworten werden mit Playwright-Routen bereitgestellt; nicht gemockter Verkehr wird blockiert. Keine produktive Anmeldung, kein Kundendatensatz, keine produktive Provideroperation. Die anfängliche SSL-Inspection-Meldung (4004) erforderte somit weder Netzwerk-Ausnahme noch Abschalten von Zertifikatsprüfung. Lokale Tests laufen weiterhin über Vite/localhost. `npx playwright test --config=playwright.browserstack.config.ts` nach `npm run build` validiert den isolierten Aufbau lokal ohne Cloud.

Erster Cloud-Satz: 7/8, zweiter vollständiger Satz: 15/20 (Windows 10/10, Android 5/10); typische Fehler Android-Remote-Pointer/Touch-Viewport und ein horizontaler Überlauf nach Vollseitenscreenshot. Android meldet den Download-Event nicht zuverlässig. Der Test prüft dort nichtleeren Blob, exakten Dateinamen und tatsächlichen Anchor-Klick; die Datei im Android-Downloads-Ordner muss zusätzlich manuell kontrolliert werden. Windows und lokale Emulation prüfen weiterhin den Download-Event. Nach mobilen Figma-/UI-Korrekturen: 20/20 lokale Playwright-Fälle, 11/11 Vitest, Build/Lint erfolgreich. Cloud-Wiederholungsnachweis separat in WIX_KATALOG_PLAN.md; keine pauschale Freigabe aus Teilresultaten.
- Nach mobilem Figma-/UI-Umbau: dritter gezielter Cloud-Lauf 9/10, vierter (Produktbereichsauswahl statt umbrechender Tabs) 8/8. Alle früheren fehlgeschlagenen Szenarien gezielt auf Windows 11 und echtem Android 14 erfolgreich wiederholt; keine Behauptung eines vollständig neuen Cloud-Gesamtlaufs. Native Android-Dateisystemprüfung und Betriebsabnahme offen.


### XW-CoPilot: bestätigte Versandreferenzen (2026-12-23)

- Offene Sendungen übernimmt eine bestätigte Wix-Bestellnummer aus der internen CoPilot-Weiterleitung und löst die Anschrift gezielt auf. Eine Rechnungsnummer ohne Wix-Bezug bleibt ein Prüfhinweis für sevDesk. Ältere Referenzen aus dem Originaltext überschreiben die bestätigte Nummer nicht. Externe Absender erhalten keinen bestätigten CoPilot-Bezug aus Betreffmarkierungen.
- 46 fokussierte pytest-Tests (`test_offene_sendungen_service.py`, `test_copilot_case_router.py`) und Ruff bestanden. Regression für eine abweichende Altbestellung im Verlauf, die Anrede an den ursprünglichen Empfänger und exakte Lieferadressauflösung. Versand ausschließlich mit synthetischen Testdaten geprüft. Die Oberfläche wurde im XW-Flow-Add-in per Playwright geprüft.

### Versandarten und START am 25.12.2026

Die Versandübersicht unterscheidet Lieferung, Falschlieferung und Nachlieferung. Die START-Liste zeigt offene Einzelaufträge, Ersatzpositionen und feste Folgebestellungen. Ein vorzeitig gewähltes Versanddatum wird bei neuen Hinweisen erneut abgefragt. Für die Zusatzrechnung zeigt die Liste nur die zu packende Ware. Der Lieferschein nutzt die bearbeitete Notiz.

Die Wix-Kontakt-ID aus `buyerInfo.contactId` entspricht dem sevDesk-Kontaktfeld `wixCustomerId` im Connector `wix-sevdesk-api`. Die erste bestätigte physische Bestellung nach Anlage des Falls wird per Bestell-ID und Bestellnummer gebunden. Bei der Ausgabe werden der sevDesk-Kontakt und die aktuelle Wix-Lieferanschrift erneut geprüft. Bei Abweichungen bleibt der Fall zur Prüfung offen. Der explizite Modus „Mit nächster Bestellung“ hat keine Frist. Die bisherige Frist bleibt als eigene Auswahl verfügbar.

Die Prüfungen umfassen 252 fachliche Tests, 60 Tests für Qt-Dialoge und Versandplanung sowie sechs gezielte Prüfungen der Rechnungsansicht. Ruff und mypy für geänderte Module bestanden. Die START-Liste wurde bei 125 % Skalierung nativ gerendert und als Screenshot kontrolliert. Die Drucktests verwenden synthetische Belege und Druckerattrappen. Sie prüfen insbesondere die abweichende Lieferadresse, widersprüchliche Kundenkennungen, wiederholte Ausführung und die Trennung von Ersatzware und Zusatzrechnung.


## RECHNUNGEN · Pakete & Versand (29.12.2026)

Windows, PySide6 und pytest-qt mit synthetischen Daten, SQLite-Testdatenbanken,
temporären Archiven und Druckattrappen. 117 Fachtests und 215 Qt-Tests in getrennten
Läufen. Im gemeinsamen Lauf traten zeitweise Timeouts beim Archivtest auf. Der
Test wartet jetzt auf das Ende des vorigen Ladevorgangs. Die neun Arbeitsplatztests
wurden separat wiederholt. Ruff und mypy für die geänderten Anwendungsdateien
bestanden. Die untypisierten Bestandstests sind vom mypy-Lauf ausgenommen.

- T01, T02, T03 und T06 · Einzelpaket ohne PLC, wiederholte Ausgabe, Teilmengen,
  Basis und Gratis, parallele Reservierung und unklarer Druckausgang. Die
  Wiederaufnahme der Nachbereitung ist an den geöffneten Dialog gebunden.
- T04 und T05 · 16 Kombinationen aus Paket- und Positionszahl, A6-Hälften
  einzeln ausgelesen, lange SKUs, Umlaute, Suffixpaare, fehlende und veränderte
  Originale. Bei Altdateien ohne gespeicherten Hash ist die Prüfsumme der
  Archivsuche lediglich ein Vergleichswert ab diesem Zeitpunkt.
- T07 bis T09 · Codezuordnung, Wiederholung, Fremdcode, Test- und Live-Modus,
  XML-Deduplizierung, Quellzeit und fehlende Annahme. Migration 042 auf SQLite
  vorwärts und rückwärts geprüft. Keine produktive Migration.
- T10 und T15 · Dokumentabgleich und Korrektur mit synthetischen Zeilen.
  590 bestellt, 280 Basis und 28 Gratis dokumentiert, 310 in sieben Zeilen ohne
  Zuordnung. Der lokale Cache wurde ausschließlich lesend geprüft. Zwei
  Einträge derselben ID, 22 Positionen, 590 Stück, Wix erfüllt.
- T11 bis T13 · 100 Zeilen, 20 Pakete, Zusammenführen inklusive Bonus, ungültiges
  Gewicht, sevDesk-Produkt und Dienstleistung, bestehende PLC- und Zolltests,
  Artikelsuche über zwei Sendungen. Kein simulierter Wechsel der Rechnung
  während einer laufenden Anfrage.
- T14 · Dark Gold und Light Gold, 960 × 600 und 1180 × 680, gemessene Faktoren
  1,0, 1,25 und 1,5. Prüfung von Scrollbereich, Paketspalten, Strg+F, nativen
  Aufnahmen und gerendertem PDF unter .tmp/shipping/. Nach Sichtprüfung
  ausgeblendete Paketspalten korrigiert. Tastaturabnahme teilweise durchgeführt.
- Figma-Referenz 23:403 und drei PNG-Entwürfe geprüft. Reine Desktopänderung.
  Kein Cloudtest, kein Live-Auftrag, kein echter Druck und keine Buchung.

CodeScene prüfte 18 Python-Dateien. Für models/plc_shipment.py lieferte die
Analyse keinen Score. Die neuen Module für Dokumente und Abgleich erreichten
10, die Mengenprüfung 8,26 und der Arbeitsplatz 7,68. Die bestehenden Dialoge
bleiben komplex. Der Labeldialog fiel von 2,05 auf 1,84, der Nachweisdialog
von 8,46 auf 7,24 und das Repository von 9,09 auf 8,43. Die Rechnungsansicht
blieb bei 1,21. Die Komplexität der Dialogintegration bleibt ein offener Punkt.
Der CodeScene-Safeguard meldet Verschlechterungen und gibt die Änderungen
nicht frei. Die Mengenprüfung, Paketgewichtsermittlung und Kontextaufbereitung
wurden daraufhin in kleinere Funktionen aufgeteilt und erneut geprüft.

Die Tests decken Teilaspekte aller 15 Fälle ab. Eine vollständige Abnahme
steht aus. Offene Punkte sind der gemeinsame Dokument- und Druckstatus über
mehrere PCs, die dauerhafte Wiederaufnahme nach Neustart, der protokollierte
Codewechsel, die manuelle Versandfreigabe bei Altaufträgen, die Anzeige von
Plan- und Rechnungsdatum, vollständige Zeit- und Quellenangaben, die
Tastaturführung sowie die feste Positionierung von Artikel und Rest beim
horizontalen Scrollen. Kein Nachweis für die Produktivumgebung.


## RECHNUNGEN · Versandarbeitsplatz, zweite Prüfung

Der Stand ergänzt die Teilumsetzung b1b2a1e9. Windows, pytest-qt, synthetische
Daten und temporäre SQLite-Datenbanken. 126 Fachtests und 218 Qt-Tests in
getrennten Läufen. Nach der letzten Änderung an der Originalprüfung und dem
Verlauf 27 gezielte Qt-Tests erneut bestanden. Ruff und mypy für geänderte
Anwendungsdateien bestanden. Keine produktive Migration, Buchung, PLC-Anfrage
oder Druckausgabe. Die Figma-Referenz 23:403 und alle drei Entwürfe wurden geprüft.

| Fall | Beobachtung | Abnahme |
|---|---|---|
| T01 | Ausgewählte Rechnung, zwei Klicks, drei Stück, Download ausgeschlossen, ein Job trotz Doppelklick, kein Fortschritt | bestanden |
| T02 | Simulierte LIVE-Antwort, 4 von 10 angerechnet, Wiederaufnahme mit gespeicherter Liste, ein Labeljob | Folgesendung über den Dialog noch prüfen |
| T03 | 10+1 ergibt 11 physisch, 10 Basis, 1 Bonus. B2C und Überbonus gesperrt | Wiegeprüfung mit Bonus offen |
| T04 | 16 Kombinationen aus Paket- und Zeilenzahl, vollständige SKUs und Umlaute je A6-Hälfte, gerenderte Fortsetzung | Fehler bei Textplatzierung noch gezielt simulieren |
| T05 | Doppelsuffix, natürliche Endung, fehlende und veränderte Dateien, gleichnamige Kopie mit anderem Inhalt | Altformat und Nachdruck gemeinsam noch prüfen |
| T06 | Zwei unabhängige Verbindungen, nur eine Reservierung, Drucksperre, Ablehnung, Timeout und Wiederanlauf nach neuem Repository | Fehler zwischen PLC-Antwort und lokaler Archivierung, PostgreSQL und CN23-Wiederanlauf offen |
| T07 | Fremdcode und Doppelbelegung abgewiesen, idempotenter Scan und begründeter Codewechsel | Scannerablauf mit P2 nach erneutem Öffnen offen |
| T08 | TEST und LIVE getrennt, fremde ID und Mandant getrennt, XML-Wiederholung ohne neue Ereignisse | XML-Kollision mit identischem Code in beiden Modi offen |
| T09 | Ungeordnete XML-Ereignisse, Quellzeit, unbekannter Code, Zustellung ohne ANA, separate PLC-Antwort | vollständige Zeitachse mit Datumswechsel offen |
| T10 | Korrekturverlauf, getrennte Freigabe, unveränderter Fortschritt, Einmalverwendung | vollständiger DEMO-91 mit widersprüchlichem Fortschritt offen |
| T11 | 100 Zeilen, 20 Pakete, Zusammenführen mit Bonus, ungültiges Gewicht abgefangen | vollständiger Ablauf für Verschieben und Rückgängig offen |
| T12 | sevDesk, Dienstleistung, Download, manuelle Labels, Polling und Zoll in Einzeltests | konsistente Teilmengen im Zollweg offen |
| T13 | Zwei Treffer für Bergklang mit getrenntem Code, Wechsel im Verlauf | Wechsel der Rechnung bei laufender Abfrage offen |
| T14 | 960 × 600 und 1180 × 680, Dark Gold und Light Gold, Faktoren 1,0, 1,25 und 1,5, 1/2/6/20 Pakete, feste Spalten, Strg+F, Escape und Enter | vollständige Tastatur- und Scannerprüfung offen |
| T15 | 22 Zeilen, sechs Vorgänge, eine Labeldatei, drei Listen mit 2/2/4 Abschnitten. 590 bestellt, 280 Basis und 28 Gratis belegt, 310 in sieben Zeilen ohne Zuordnung. Fortschritt gesperrt | Cache-Deduplizierung im kombinierten Test offen |

Prüfungen mit .venv/Scripts/python -m pytest -q und den Dateien
tests/unit/test_shipping_evidence.py, test_plc*, test_packing_list.py,
test_repositories.py, test_inventory_start_workflow.py, test_start_run_history*
sowie tests/ui/test_rechnungen_view_smoke.py, test_plc_label_dialog_feedback.py,
test_plc_evidence_dialog.py, test_shipping_workspace.py und
test_tagesgeschaeft_lieferkorrektur_badges.py. Für die native Prüfung
QT_SCALE_FACTOR auf 0.8, 1 und 1.2 bei Windows-Basisskalierung 125 % gesetzt.
Aufnahmen in .tmp/shipping, darunter review.png, history.png und packlist.png.
Die abgeschnittene Überschrift im Abgleich wurde korrigiert und erneut geprüft.

Migration 043 wurde in SQLite mit 037 und 042 installiert und zurückgenommen.
CodeScene meldete bei beiden ORM-Modellen keinen Score. Die Auslagerung von
Kontext und Paketdetails verbesserte die Dialogwerte gegenüber der ersten
Messung in diesem Durchlauf. Der Nachweisdialog und das Repository bleiben
komplex. Der Safeguard ist kein bestandener Freigabenachweis.


### Pakete & Versand · ergänzende Prüfung auf main

Die folgenden Ergebnisse ergänzen die vorstehende Tabelle. Alle aufgeführten
Teilprüfungen bestanden. Die Gesamtfreigabe bleibt offen. Die Tests verwenden
temporäre SQLite-Datenbanken, synthetische Belege und Druck- bzw. PLC-Attrappen.

| Fall | Ergänzende Beobachtung | Offene Abnahme |
| --- | --- | --- |
| T01 | Ein PDF und ein Auftrag bei wiederholtem Klick | Klickfolge ab Rechnungsliste |
| T02 | Nach 4 von 10 bleiben 6 und beide Referenzen erhalten -2. Fremdes Altlabel sperrt den Entwurf | kompletter Folgeversand im Dialog |
| T03 | Gratisstücke fließen ins Mindestgewicht ein | vollständiger B2B-Ablauf |
| T04 | Fehlgeschlagene Textplatzierung bricht Ausgabe ab | Sichtkontrolle aller Varianten |
| T05 | Altformat, Suffixpaare, Hashprüfung, veraltete Version und Nachdruck geprüft | durchgängiger Menüablauf |
| T06 | Ablehnung, Timeout, konkurrierende Reservierung, Neustart vor Archivierung und CN23 geprüft | gemeinsamer PostgreSQL-Betrieb und unklarer DB-Commit |
| T07 | Nach Wiederöffnung P2 ausgewählt. Fremdcode und Doppelcode abgewiesen, Scanner-Enter bestätigt B | vollständiger Korrekturablauf |
| T08 | Gleicher Code in TEST und LIVE getrennt | Moduswechsel im Rechnungsdialog |
| T09 | Rechnungsdaten, Quellzeit, ausländische Annahme und unbekannte Zeit geprüft | alle Quellen in einer Sendung |
| T10 | DEMO-91 mit zwei Listen ergibt 50 Basis, 5 gratis und 50 ohne Zuordnung. Kopien abgewiesen, kein Druckjob | widersprüchlicher Fortschritt im selben Datensatz |
| T11 | Verschieben, Rückgängig, lange Titel, doppelte SKU, fehlendes Gewicht, Vorschauabbruch, Übermenge geprüft | lokale Gewichtskorrektur im Dialog |
| T12 | Abweichende Zollmenge blockiert, korrigierte Teilmenge akzeptiert, NON_EU mit zwei Paketen blockiert | Gesamtweg mit CN23 |
| T13 | Verzögerte Abfrage im ersten Dialog beeinflusst den zweiten nicht | Wechsel über die Rechnungsliste |
| T14 | 6 Tests je DPI einschließlich Scanner-Enter. Light Gold bei 960 × 600 und 150 % visuell kontrolliert | vollständiger Tastaturdurchlauf in allen Dialogen |
| T15 | Cache-Abfrage über Nummer und ID ergibt genau einen Auftrag. Drei Listen, sechs Vorgänge und eine Labeldatei im selben Test. 310 ohne Zuordnung, Fortschritt gesperrt | gemeinsamer Durchlauf über die Oberfläche |

Erneut 132 Fachtests und 226 Qt-Tests bestanden. Zusätzlich je 6 bestandene
Tests mit QT_SCALE_FACTOR 0.8, 1 und 1.2 über
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_workspace.py -k t14.
Die Fachtests umfassten auch test_post_tracking*. Ruff und gezieltes mypy
mit --follow-imports=silent bestanden. Die Aufnahmen liegen lokal unter
.tmp/shipping, zuletzt light_gold-960-1.5.png.

CodeScene prüfte 12 von 12 Python-Dateien. Erfasst wurden unter services/plc
allocation, label_archive, reconciliation, recovery, service und shipment_documents,
unter ui/modules/rechnungen article_review, plc_evidence_dialog, plc_label_dialog
und shipping_workspace sowie test_shipping_workspace und test_shipping_evidence.
Nach Auslagerung von Scannerwahl, Summen, Abgleichverlauf und Antwortverarbeitung
bestand der Safeguard ohne neue Verschlechterung. Bestehende Komplexität
bleibt insbesondere in plc_label_dialog (1,93) und plc_evidence_dialog (6,61).


### Pakete & Versand · Auftragsidentität und Altfall

133 Fachtests und 227 Qt-Tests bestanden. Der anschließend ergänzte Test
test_t13_switch_invoice_during_archive_lookup bestand separat. Nach Anpassung
des gemeinsamen Testaufbaus liefen 16 Prüfungen für T02, T10, T13 und T15
erneut erfolgreich. Ruff für die neun Python-Dateien und mypy für die fünf
Produktivmodule mit --follow-imports=silent bestanden. CodeScene erfasste
alle neun Dateien einschließlich tests/shipping_history.py. Der Safeguard
bestand nach Auslagerung der Paketaufteilung im Testaufbau.

| Fall | Beobachtung | Stand |
| --- | --- | --- |
| T02 | Geänderte Auftrags-ID oder Bestellmenge sperrt die Vorbelegung. Eine Folgelieferung mit anderer Zeile bleibt möglich | Teilprüfung bestanden |
| T10 | Widersprüchliche lokale 90 Stück bei 40 bestellten sperren den Entwurf. Keine Freigabe und keine Änderung am Fortschritt | Teilprüfung bestanden, DEMO-91 mit allen Varianten gemeinsam offen |
| T11 | Stückgewicht über Artikeldetails angepasst, anschließend Verteilung bestätigt | Teilprüfung bestanden |
| T13 | Rechnungswechsel während blockierter Archivabfrage. Keine alten Dateien, Prüfsummen oder Nachdrucke | Wechsel bestanden, kombinierter Verlaufstest offen |
| T15 | Verlauf mit sechs Vorgängen und vier Dateien. Artikelabgleich zeigt 590 bestellt, 280 Basis, 28 Gratis und 310 ohne Zuordnung in sieben Zeilen. Kopie nachgeladen, Abgleich unverändert, keine Freigabe und kein Druckjob | Dialogprüfung bestanden, direkte Cache-Anbindung und manuelle Erfassung im selben Ablauf offen |

Lokale Sichtprüfung von .tmp/shipping/altfall.png mit Dark Gold bei 125 %.
Die Auswahl zeigt eine Packliste und die Summen sind vollständig lesbar.
Die Oberfläche verwendet die geladene Bestellnummer auch für kurze Referenzen.
Die übrigen offenen Kriterien der vorstehenden Tabelle gelten weiterhin.


### Pakete & Versand · PostgreSQL und manueller Abgleich

137 Fachtests einschließlich vier PostgreSQL-Integrationsprüfungen und 228
Qt-Tests bestanden. Nach Ergänzung der beiden DEMO-91-Varianten und Anpassung
des Testaufbaus liefen zehn Prüfungen für T10 und T15 erneut erfolgreich.
Ruff für die fünf geänderten Python-Dateien und mypy für article_review.py
mit --follow-imports=silent bestanden. CodeScene erfasste alle fünf Dateien
(article_review.py, shipping_history.py, test_shipping_workspace.py,
test_shipping_evidence.py, test_shipping_postgres.py). Der Safeguard bestand
nach Auslagerung der Testdaten und Dialogsteuerung.

| Fall | Beobachtung | Stand |
| --- | --- | --- |
| T06 | Zwei unabhängige PostgreSQL-Verbindungen, verschiedenes Request-Key-Paar, genau eine Reservierung. Verlorene Druckantwort sperrt auch Nachdruck. Simulierter Verbindungsfehler vor Commit hält den Auftrag gesperrt, nach Commit ist die Nachbereitung einmalig möglich | Datenbankprüfung bestanden. Fehler am Session-Rand simuliert, keine physische Netzunterbrechung |
| T10 | DEMO-91 mit frühem Label, zwei Listen und zwei Kopien. Mit und ohne widersprüchlichen lokalen Fortschritt 50 Basis, 5 Gratis und 50 ohne Zuordnung. Kein Versand, keine Anrechnung oder Druckanforderung | Beide Dialogvarianten bestanden |
| T15 | WixOrdersClient lädt aus lokalem Testcache. Manuelle Erfassung von 10 Basis und 1 Gratis auf der ausgewählten ersten PDF-Seite. Danach 590 bestellt, 280 Basis und 28 Gratis belegt, 310 in sieben Zeilen ohne Zuordnung. Kopie erneut geladen, keine Änderung | Cache und Abgleich bestanden. Die sechs simulierten Vorgänge besitzen keine automatischen Paketzuordnungen |

PostgreSQL 16 im kurzlebigen lokalen Docker-Container mit Datenbank
shipping_test. Migrationen 037, 042 und 043 auf einer minimalen Alttabelle
mit einem Datensatz ausgeführt, 043 zurückgenommen und Altwert geprüft.
Pro Test ein eigenes Schema. Der Container wurde nach dem Test entfernt.
Für die Wiederholung ausschließlich einen isolierten Testcontainer verwenden.

```powershell
docker run --rm -d --name xw-shipping-test -e POSTGRES_HOST_AUTH_METHOD=trust -e POSTGRES_DB=shipping_test -p 127.0.0.1::5432 postgres:16-alpine
docker port xw-shipping-test 5432
$env:XW_SHIPPING_TEST_PORT = (docker port xw-shipping-test 5432).Split(':')[-1]
.venv/Scripts/python -m pytest -q tests/unit/test_shipping_postgres.py
docker stop xw-shipping-test
```

Der lokale Screenshot .tmp/shipping/altfall.png zeigt den manuellen Abgleich
in Dark Gold. Die übrigen offenen Kriterien der vorstehenden Tabellen bleiben
für die Gesamtfreigabe maßgeblich.


### Pakete & Versand · Folgesendung, B2B und Betriebsmodus

133 Fachtests und 236 Qt-Tests bestanden. Die Qt-Auswahl enthält zusätzlich
tests/ui/test_shipping_dispatch.py. Der Test verwendet das echte PLC-Service
mit synthetischer Antwort, temporärem Archiv, SQLite und Druckattrappen.
Die PostgreSQL-Integration wurde in diesem Durchlauf ausgelassen.

| Fall | Beobachtung | Stand |
| --- | --- | --- |
| T02 | PDF-Speicherung für 4 von 10 ohne Anrechnung. Ein Listenjob, danach Label und 6 offen. Zweite Sendung mit einem Paket und Referenz 42-2. Insgesamt ein Listenjob und zwei Labeljobs. Enter allein löst keine Ausgabe aus, geänderter Stand verlangt neue Bestätigung | Simulierter Dialogablauf bestanden |
| T03 | 10+1 im PDF und Manifest, 11 physisch, 10 angerechnet, 1 gratis. B2C, Übermenge und zu geringes Bruttogewicht blockiert. Nach 10+2 von 20 keine weitere Zugabe. Verschieben mit Bonus und Rückgängig im Pakettest geprüft | Dialog- und Mengenprüfungen bestanden |
| T05 | Gedruckte Vorversion derselben Sendung sperrt veralteten Entwurf. Andere Folgereferenz bleibt möglich | Teilprüfung bestanden |
| T08 | LIVE und TEST mit gleichem Code und Dateinamen. In TEST ein neuer XML-Eintrag, beim zweiten Import null. LIVE ohne dieses Ereignis. Moduswechsel während Abfrage gesperrt | Moduswechsel und XML im Dialog bestanden |

Bei parallelen Qt-Läufen verfehlte Strg+F einmal den Verlauf in Light Gold
bei 960 × 600 und 150 %. Wiederholung mit QT_SCALE_FACTOR 0.8, 1 und 1.2
je sechs Tests bestanden. Beide Farbthemen bei 960 × 600 und 150 % visuell
kontrolliert, Aufnahmen unter .tmp/shipping als dark_gold-960-1.5.png und
light_gold-960-1.5.png. Die vollständige Tastaturprüfung bleibt offen.

Ruff für alle elf Python-Dateien und mypy für die acht Produktivmodule mit
--follow-imports=silent bestanden. CodeScene erfasste allocation,
shipment_documents, evidence_archive, parcel_details, plc_evidence_dialog,
plc_label_dialog, shipping_context, shipping_workspace sowie test_shipping_dispatch,
test_shipping_workspace und test_shipping_evidence. Der Safeguard bestand nach
Auslagerung der Archivabfrage und Werkzeugleiste. Die übrigen offenen Kriterien
der vorherigen Tabellen gelten weiter.


### Pakete & Versand · kombinierter Verlauf

134 Fachtests und 242 Qt-Tests bestanden. Die Qt-Auswahl enthält zusätzlich
tests/ui/test_shipping_timeline.py. Nach der Korrektur der Zeitangaben
bestanden elf gezielte Qt-Prüfungen erneut. Der Test verwendet zwei Sendungen,
drei Pakete, lokale Belege, vier simulierte Druckjobs und synthetisches XML.

| Fall | Beobachtung | Stand |
| --- | --- | --- |
| T07 | Zwei bereits bestätigte Codes nach expliziter Zustimmung getauscht. Zwei getrennte Einträge mit Grund, Zeitpunkt, altem und neuem Code. Wiederholung des gültigen Scans idempotent | Korrektur und Scanner geprüft |
| T09 | Planung, Rechnungsdatum, Reservierung, PLC-Antwort, Druck und XML gemeinsam sichtbar. Fünf Ereignisse importiert, ein fremdes abgewiesen. Zweiter Import null neue. ANI separat, ZUS ohne ANA zeigt unbekannte Annahmezeit. Gleicher Code auf zwei Rechnungen sperrt Ereigniszuordnung | Kombinierter Verlauf bestanden |
| T13 | Suche Bergklang ergibt zwei Treffer mit 1 und 3 Stück. Auswahl, Suche und Scrollposition nach Aktualisierung erhalten. Wechsel in der Rechnungsliste separat geprüft | Kombination aus Verlauf und Wechsel als Einzelprüfungen bestanden |
| T14 | Strg+F, Tab, Pfeiltaste, Bild ab, Leertaste für Originalöffnung und Escape geprüft. Je vier Verlaufstests bei 100, 125 und 150 Prozent bestanden | Verlauf bestanden, vollständige Tastaturprüfung der übrigen Dialoge offen |

Die Verlaufsprüfung lief mit QT_SCALE_FACTOR 0.8, 1 und 1.2 über
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_timeline.py -k t14.
Lokale Sichtprüfung von timeline.png, timeline-light_gold-960-1.5.png und
timeline-dark_gold-1180-1.5.png unter .tmp/shipping. Der Zeittext wurde
anschließend für fehlende Zeitzonen korrigiert und gezielt nachgeprüft.

Ruff für alle fünf Python-Dateien, gezieltes mypy und CodeScene-Safeguard
bestanden. CodeScene erfasste plc_shipment, parcel_details, plc_evidence_dialog,
test_shipping_timeline und test_shipping_evidence. Die PostgreSQL-Prüfungen
wurden in diesem Durchlauf nicht wiederholt. Die Gesamtfreigabe bleibt offen.


### Pakete & Versand · PDF- und Archivabnahme

| Fall | Beobachtung | Stand |
| --- | --- | --- |
| T04 | 1, 2, 3 und 20 Pakete mit jeweils 16, 17, 18 und 40 Positionen. Vollständiger Textvergleich jeder Hälfte einschließlich Mengen, Umlauten, Titeln, SKU und Blattnummer. Die 260 gerenderten A5-Seiten liegen innerhalb der geprüften Druckränder. Überlange Einzelpositionen tragen Forts. auf Folgehälften. Zwei simulierte Platzierungsfehler verhindern die Ausgabe | Alle 19 Prüfungen bestanden |
| T05 | Datum aus Dateinamen mit und ohne Mikrosekunden bestimmt die Reihenfolge trotz umgekehrter Dateizeit. Altname, natürliche Endung -2 und Doppelsuffix geprüft. Originalnachdruck im Rechnungsmenü einmal eingereiht. Geänderte und fehlende Datei blockieren Öffnen und Nachdruck. Hashkonflikt zwischen zwei lokalen Archivpfaden separat geprüft | Menü- und Archivprüfungen bestanden |
| T02 | Beim wiederholten Folgeversand trat eine Verzögerung zwischen Threadende und Ergebnisverarbeitung auf. Der Dialog bleibt bis zur Verarbeitung gesperrt. Schließen direkt nach dem Klick getestet | Nach Korrektur 35 PLC-Dialog- und Versandtests bestanden |

Die 137 Fachtests und 242 Qt-Tests bestanden. Für die PDF-Sichtprüfung wurden pro Variante
eine erste oder letzte Seite kontrolliert, zusammengefasst in pdf-1.png,
pdf-2.png, pdf-3.png und pdf-20.png unter .tmp/shipping. Alle Seiten wurden
zusätzlich maschinell auf ihren Inhalt und die Bildränder geprüft.

```powershell
$env:XW_SHIPPING_PDF_SCREENSHOTS = ".tmp/shipping/t04"
.venv/Scripts/python -m pytest -q tests/unit/test_shipping_evidence.py -k t04
```

Ruff für neun Python-Dateien und mypy für fünf Produktivmodule mit
--follow-imports=silent bestanden. CodeScene erfasste label_archive,
packing_list, packing_pdf, plc_label_dialog, view, test_rechnungen_view_smoke,
test_shipping_dispatch, test_plc_label_archive und test_shipping_evidence.
Der Safeguard bestand nach Auslagerung der PDF-Prüfung. Die vollständige
Tastaturprüfung der übrigen Dialoge und die Gesamtfreigabe bleiben offen.


### Pakete & Versand · Tastatur und Versandvarianten

| Fall | Beobachtung | Stand |
| --- | --- | --- |
| T12 | Simulierte Schweizer Teillieferung mit 4 Stück, Label und CN23-Druckfassung. Original unverändert, zwei Druckjobs. Polling erzeugt eine Importdatei ohne Anrechnung. Manuelles Label ohne Rechnungsbezug erzeugt nur einen Labeljob. Downloadbestellung sperrt Ausgabe | Vier neue Dialogprüfungen bestanden. sevDesk, Dienstleistung, Zollabweichung und NON_EU-Mehrpaketsperre separat geprüft |
| T14 | Tab, Pfeiltasten, F2, Enter, Leertaste, Strg+Z, Bild ab und Escape in Packen, PLC-Schritt und Artikelabgleich. 1, 2, 6 und 20 Pakete. Keine unbeabsichtigte Ausgabe bei Enter. Zusätzlich Scanner und Verlauf in den vorstehenden Läufen | 36 neue Tastaturprüfungen bestanden |

Je 12 Tests mit QT_SCALE_FACTOR 0.8, 1 und 1.2 unter Windows bei
125 % Basisskalierung. Dark Gold und Light Gold bei 960 × 600 und
1180 × 680 logischen Pixeln. Lokale Aufnahmen unter .tmp/shipping mit
den Präfixen pack-keyboard, review-keyboard und dispatch-keyboard.
Beim Wechsel zum PLC-Schritt war Paket 1 im schmalen Dialog teilweise
verdeckt. Die Anordnung wurde angepasst und die Spaltenbreite erneut
geprüft. Tab verlässt jetzt auch den Artikelabgleich und die Adressfelder.

```powershell
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_keyboard.py -k t14
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_dispatch.py -k t12
```

Ruff für alle vier Python-Dateien, mypy für die beiden Produktivmodule
und CodeScene-Safeguard bestanden. Erfasst wurden article_review,
shipping_workspace, test_shipping_dispatch und test_shipping_keyboard.
Die Datenbankprüfung mit PostgreSQL wurde in diesem Durchlauf ausgelassen.

Im abschließenden Lauf bestanden 137 Fachtests und 258 Qt-Tests.


### Pakete & Versand · fehlendes Original

138 Fachtests und 259 Qt-Tests bestanden. Der neue Test
test_t05_missing_original_reissue in tests/ui/test_shipping_timeline.py
entfernt eine synthetische Packliste und öffnet den Verlauf erneut.
Die Auswahl meldet „Nicht verfügbar“. Nach ausdrücklicher Bestätigung
entsteht eine eigene Neuausgabe. Originalhash, Sendungsbezug und vorhandene
Druckaufträge bleiben erhalten. test_t05_reissue_is_separate_and_idempotent
in tests/unit/test_packing_list.py prüft beide PDF-Hälften, falsche Rechnung,
falschen Hash, Wiederholung und den gesperrten Originalnachdruck.

T06 zeigte im ersten Lauf eine zeitabhängige Testannahme. Der zweite
Arbeitsplatz erhielt während der offenen Druckantwort die erwartete Sperre.
Der Test hält nun den ersten Auftrag gezielt an und prüft nach seiner
Freigabe die Wiederverwendung derselben Job-ID. Genau ein Auftrag wurde
eingereiht. Die Wiederholung der Fachsuite bestand.

Ruff, gezieltes mypy und CodeScene-Safeguard bestanden. Erfasst wurden
packing_list, packing_pdf, shipment_documents, evidence_archive,
plc_evidence_dialog, test_shipping_timeline, test_packing_list und
test_shipping_evidence. Die PostgreSQL-Prüfungen wurden diesmal ausgelassen.


### Pakete & Versand · begründete weitere Lieferung

T10 mit drei abgeschlossenen Altlabels ohne Inhalt und erfüllter Bestellung.
Der Artikelabgleich gab vier Basisstücke frei. Bis zum separaten Labelklick
blieben die drei alten Vorgänge und die leere Druckwarteschlange unverändert.
Die simulierte Einreichung erzeugte genau ein Label unter Referenz 42-4.
Nach Wiederöffnung war die Vorbelegung weiterhin gesperrt. Die Fachtests
prüften zusätzlich Bonus, geänderte Bestellmenge, Wiederholung, offene
Anfrage, Timeout und ausstehende Nachbereitung.

146 Fachtests und 260 Qt-Tests bestanden. Die Auswahl enthält tests/unit/test_shipping_releases.py
und die vier PostgreSQL-Tests aus tests/unit/test_shipping_postgres.py.
Der lokale PostgreSQL-16-Testcontainer wurde entfernt. Ruff, gezieltes mypy
und der CodeScene-Safeguard bestanden. Erfasst wurden plc_shipment, allocation,
reconciliation, article_review, test_shipping_dispatch, test_shipping_evidence
und test_shipping_releases.


### Pakete & Versand · Dokumentprüfung vor dem PLC-Aufruf

T05 reproduzierte eine verspätete Prüfung bei gelöschtem Original.
Die PLC-Attrappe erhielt im ersten Lauf eine Anfrage vor dem Archivfehler.
Nach der Korrektur blieben bei fehlender Datei, verändertem Hash,
geändertem Gewicht und abweichender Menge die PLC-Aufrufe, Reservierungen
und Anrechnungen bei null. Die Vorschau erzeugte keinen Archivstand.
Der Dialog zeigte Version 1 und 2. Nach dem Druck der neuen Version
wurde ausschließlich diese mit der Sendung verknüpft.

T02 mit zwei Paketen bestätigte den angekündigten automatischen Listendruck
mit einem Labeljob und einem Listenjob. Die vier PostgreSQL-Integrationsfälle
liefen erneut mit einem lokalen Container, der anschließend entfernt wurde.

Ruff, gezieltes mypy und der CodeScene-Safeguard bestanden. Erfasst wurden
service, shipment_documents, plc_label_dialog, shipping_workspace und
test_shipping_dispatch.

Im abschließenden Lauf bestanden 146 Fachtests und 266 Qt-Tests.


### Verlauf · Altlabel und Dokumentwechsel

T05/T13/T15 ergänzend mit `tests/ui/test_shipping_timeline.py` geprüft.
`test_legacy_candidate_keeps_live_lock` zeigt nur das exakte Altlabel als
Kandidat und unterdrückt es bei konkurrierender Rechnung. Die LIVE-Prüfung
sperrt in beiden Fällen. `test_switch_package_clears_foreign_document`
prüft den Wechsel von einer belegten Packliste zu einem Paket ohne Hash.
Die Vorauswahl entfällt und Öffnen ist deaktiviert.

142 Fachtests und 268 Qt-Tests bestanden. Zusätzlich je vier T14-Läufe
mit `python -m pytest -q tests/ui/test_shipping_timeline.py -k t14` bei
QT_SCALE_FACTOR 0.8, 1 und 1.2 auf Windows mit 125 Prozent. Beide Themen
und 960 × 600 sowie 1180 × 680. Sichtprüfung
`.tmp/shipping/timeline-light_gold-960-1.5.png` mit markiertem Artikel,
Packliste und XML-Zeitangaben. Ruff und gezieltes mypy bestanden.
CodeScene Baseline, Review und Safeguard für plc_shipment.py,
evidence_archive.py, plc_evidence_dialog.py und test_shipping_timeline.py.
Vier von vier geprüft. Neue komplexe Bedingung vereinfacht, Safeguard
bestanden. Bestehende Komplexitätsbefunde in Repository und Dialog bleiben.


### Nachdruck aus der Rechnung und TEST-Archiv

T05 über das Rechnungsmenü in test_t05_original_menu_reprint. Das Altformat
war für den Nachdruck gesperrt. Die geprüfte Packliste erzeugte einen
simulierten Job. Nach Hashänderung und anschließendem Löschen gab es zwei
Fehlermeldungen und keinen weiteren Job. test_t05_no_selection_or_mixed_customs_reprint
prüfte die fehlende Auswahl, fremden Sendungsbezug und veränderte A5-Datei.
Nur die zusammengehörigen Originale erzeugten einen Label- und einen Zolljob.
Die bisherigen asynchronen Nachdrucktests verwenden jetzt verifizierte
synthetische Originale. Im Rückfragedialog ist Abbrechen vorausgewählt.

T08/T12 ergänzend mit test_duplicate_uses_only_mode_archive und
test_post_plc_archiving_and_queue_do_not_block_ui_or_allow_close.
Gleichnamige TEST- und LIVE-Dateien bleiben getrennt. Das TEST-Archiv
löste zunächst einen Windows-Pfadfehler bei der Versionsdatei aus.
Mit erweitertem Windows-Pfad bestand auch der Mehrpaketlauf.

142 Fachtests und 271 Qt-Tests bestanden. Ruff und gezieltes mypy bestanden.
CodeScene-Review und Safeguard erfassten alle sechs Python-Dateien
archived_reprint, documents, plc_label_dialog, view, test_plc_label_dialog_feedback
und test_rechnungen_view_smoke. Nach Auslagerung der Dokumentprüfung und
Vereinfachung der Bedingung bestand der Safeguard. Die bestehenden
Komplexitätsbefunde der großen Dialoge bleiben sichtbar. PostgreSQL und
die DPI-Matrix wurden in diesem Durchlauf nicht wiederholt.

Offen bleibt die Gegenbuchung je betroffener Zuordnung für Korrektur oder
Storno gemäß Umsetzung.yaml. Die protokollierte Codekorrektur allein
deckt diese Mengenregel nicht ab.


### Gegenbuchung je Versandposition

Die zuvor offene Mengenregel ist umgesetzt. tests/unit/test_shipping_adjustments.py
prüft die Korrektur von 10 Basisstücken und einem Gratisstück, unveränderte
Originale, Wiederöffnung, Sperre bei doppelter und gemischter Korrektur,
fremde Rechnung, TEST, fehlenden Beleg, Timeout, offene Anfrage und
Nachbereitung. Die übrige Position bleibt angerechnet. In
test_concurrent_reversal in tests/unit/test_shipping_postgres.py erzielten
zwei unabhängige Arbeitsplätze genau eine Gegenbuchung. Die anschließende
Reservierung berücksichtigte die korrigierte Menge. PostgreSQL 16 lokal
mit temporärem Schema, Container anschließend entfernt.

test_reverse_allocation_from_history in tests/ui/test_shipping_timeline.py
prüfte Abbruch und ausdrückliche Bestätigung. Der Verlauf zeigte Beleg,
Gegenbuchung und ursprünglichen Artikel. Die vier vorhandenen Druckjobs
blieben erhalten. Der alte Entwurf war gesperrt. Die Aktion korrigiert
jeweils eine vollständige Zuordnung oder alle Positionen eines Pakets.
Ein externes Storno wird nur dokumentiert.

154 Fachtests einschließlich fünf PostgreSQL-Tests und 272 Qt-Tests bestanden.
Zusätzlich zwölf T14-Verlaufstests mit QT_SCALE_FACTOR 0.8, 1 und 1.2
unter Windows bei 125 Prozent Basisskalierung. Dark Gold und Light Gold
bei 960 × 600 und 1180 × 680. In .tmp/shipping/timeline-light_gold-960-1.5.png
sind Zuordnung korrigieren und Code korrigieren getrennt sichtbar.
Ruff und gezieltes mypy bestanden. CodeScene erfasste neun von neun
Python-Dateien. Review und Safeguard für plc_shipment, shipping_adjustments,
allocation_correction, parcel_heading, plc_evidence_dialog, shipping_workspace,
test_shipping_timeline, test_shipping_adjustments und test_shipping_postgres.
Nach Auslagerung der Verlaufsüberschrift und Vereinfachung der Berechnung
bestand der Safeguard. Die bestehenden Komplexitätsbefunde bleiben sichtbar.


### T06 · Druckabgleich und Wiederanlauf

test_t06_reopen_reconcile_and_resume in tests/ui/test_shipping_dispatch.py
prüfte zwei Pakete mit je fünf Stück. Nach erfolgreicher PLC-Antwort
ging die Rückmeldung des Labeldrucks verloren. Rechnung geschlossen,
erneut geöffnet, vorhandene Job-ID mit Beleg abgeglichen und Nachbereitung
fortgesetzt. Insgesamt eine PLC-Anfrage, ein Labeljob, ein Listenjob,
zehn Basisstücke angerechnet, keine offene Nachbereitung.
test_t06_reconcile_print_from_history prüfte den Abgleich eines Nachdrucks.
Keine erfundene Einreihzeit oder Bestätigung. Bei fehlendem Nachweis bleibt
der Auftrag gesperrt.

Die PostgreSQL-Tests test_t06_early_print_confirmation und
test_t06_reconcile_ambiguous_job prüften zwei Arbeitsplätze, eine vor der
Rückgabe der Job-ID eintreffende Bestätigung, fremden Modus, falschen Hash,
fehlende Quelle und doppelte Zuordnung. Der lokale Testcontainer wurde
entfernt. 156 Fachtests einschließlich sieben PostgreSQL-Tests sowie 275
Qt-Tests bestanden. Nach der letzten Auslagerung 13 gezielte T05/T06/T14
erneut bestanden. Ruff und gezieltes mypy bestanden.

Sechs Durchläufe mit QT_SCALE_FACTOR 0.8, 1 und 1.2 bei Windows-Basisskalierung
125 Prozent. Dark Gold und Light Gold, 960 × 600. Die erste Sichtprüfung
zeigte eine abgeschnittene Beschriftung der Nachbereitung. Nach dem Wechsel
in eine eigene Zeile sind beide Aktionen vollständig lesbar. Aufnahmen
.tmp/shipping/print-review-dark_gold-1.5.png und
.tmp/shipping/print-review-light_gold-1.5.png.

CodeScene-Review und Safeguard erfassten alle elf Dateien plc_shipment,
shipping_ledger, shipping_print, service, evidence_archive, plc_evidence_dialog,
plc_label_dialog, print_review, test_shipping_dispatch, test_shipping_timeline
und test_shipping_postgres. Nach Auslagerung der Druckprüfung und der
Dokumentaktionen bestand der Safeguard. Die bestehenden Komplexitätsbefunde
in den großen Dialogen und im PLC-Service bleiben sichtbar.


### Abgleich der YAML-Kriterien T01 bis T04

| Fall | Nachweis im aktuellen Stand | Ergebnis |
| --- | --- | --- |
| T01 | test_t01_shipping_from_selected_invoice in test_rechnungen_view_smoke.py | Ab ausgewählter Rechnung zwei Aktionen. Ein Listenjob trotz wiederholtem Klick. A5 quer, genau eine bedruckte Hälfte mit drei Stück, ohne Download. Gewicht nicht erfasst. Kein PLC-Aufruf, keine Sendung und keine Anrechnung. Bestanden. |
| T02 | test_t02_partial_live_workflow, test_t02_confirmation_per_draft und test_t02_multiple_label_print_policy in test_shipping_dispatch.py | 4 von 10, nach PDF weiterhin 10 offen. Nach dem Label 6 offen. Zwei verschiedene Sendungs-IDs mit je einem Paket, Referenzen 42 und 42-2. Ein Listenjob, zwei Labeljobs. Änderungen verlangen erneute Bestätigung. Enter allein löst keine Ausgabe aus. Bestanden. |
| T03 | test_t03_b2b_live_manifest, test_t03_consumed_bonus_blocks_followup, test_t03_bonus_weight und test_t03_distribution_preserves_partial_and_bonus | Ausdruck 10+1, Manifest 11 physisch, 10 Basis und 1 gratis. Sperre bei B2C, Überbonus, verbrauchter Zugabe und zu geringem Bruttogewicht. Verteilung mit 4+1 erhält sechs offene Stück. Bestanden. |
| T04 | test_t04_full_pdf, test_t04_oversized_position, test_t04_reject_silent_text_loss, test_t04_reject_failed_text_placement und test_t04_reject_misplaced_text | Alle 16 Kombinationen mit 1, 2, 3 und 20 Paketen sowie 16, 17, 18 und 40 Zeilen pro Paket geprüft. Titel, SKU, Mengen, Blattnummern und Fortsetzungen vollständig. Drei zunächst unerkannte Fehler bei Spalte, Zeile und ungenutzter Hälfte verhindern jetzt die PDF-Ausgabe. Alle 22 Prüfungen bestanden. |

Die 260 gerenderten Seiten liegen unter .tmp/shipping/t04. Sichtprüfung
der 16 Varianten in .tmp/shipping/t04-variants.png und einzeln
T04-01-16-001.png, T04-03-18-003.png und T04-20-40-070.png.
Die Gewichtsverteilung und der Wechsel der Paketanzahl wurden zusätzlich
mit T11 und den bisherigen PLC-Gewichtstests geprüft.

152 Fachtests und 276 Qt-Tests bestanden. PostgreSQL und die DPI-Matrix
wurden in diesem Durchlauf ausgelassen. Ruff und gezieltes mypy bestanden.
CodeScene-Review und Safeguard für alle neun Python-Dateien packing_pdf,
packing_positions, packing_distribution, plc_label_dialog, shipping_workspace,
test_rechnungen_view_smoke, test_shipping_dispatch, test_shipping_workspace
und test_packing_list. Nach Auslagerung der Positionsprüfung und
Gewichtsberechnung bestand der Safeguard. Die Bestätigung der Teillieferung
bleibt eine lange Methode im PLC-Dialog.


### Abgleich der YAML-Kriterien T05 bis T09

| Fall | Nachweis | Ergebnis |
| --- | --- | --- |
| T05 | test_t05_sort_versions_by_document_time, test_packing_list_menu_timestamp_does_not_stat_archive_file, test_t05_original_menu_reprint, test_t05_same_filename_on_two_workstations und test_t05_missing_original_reissue | Altname, Sekunden, Mikrosekunden, natürliche Endung -2 und Doppelsuffix geprüft. Fremde Paare fehlen. Menü ohne Stat, Zeit jetzt einschließlich Sekunden und Mikrosekunden. Nachdruck bei fehlender oder veränderter Datei gesperrt. Auf zweitem PC gleicher Name mit fremdem Inhalt abgewiesen, identische Kopie mit derselben Dokument-ID gedruckt. Bestanden. |
| T06 | test_t06_competing_plc_requests, test_t06_accepted_timeout_and_rejection, test_t06_lost_commit_confirmation, test_t06_cn23_restart, test_t06_reopen_reconcile_and_resume | Zwei gleichzeitige Anfragen mit verschiedenen Schlüsseln ergaben einen PLC-Aufruf und einmal zehn angerechnete Stück. Ablehnung gab frei. Timeout und verlorene Commit-Antwort führten zu keiner automatischen Wiederholung. Nach Wiederöffnung wurden fehlende Dokument- und Druckschritte fortgesetzt. Bestanden. |
| T07 | test_t14_scanner_reopen, test_t07_assignment und test_t07_correct_assigned_pair | B und A zunächst unzugeordnet. Nach Bestätigung von A für P1 war P2 vorausgewählt. Fremdcode und A änderten nichts. B per Scanner-Enter gespeichert. Wiederholung unverändert. Tausch mit zwei protokollierten Änderungen. Bestanden. |
| T08 | test_t08_mode_switch_and_xml, test_t08_identical_tracking_in_two_modes, test_t08_tenant_isolation und test_t09_same_code_on_different_invoices | Nur eindeutiges Einzelpaket automatisch zugeordnet. TEST und LIVE getrennt. Fremde Rechnungs-ID und kollidierender Archivname ausgeschlossen. Zweiter Import null neue Ereignisse. Doppelt vergebener Code jetzt ohne Trackinglink und ohne Scanfreigabe. Bestanden. |
| T09 | test_t09_timeline_sources, test_t09_t13_combined_timeline und test_t09_mixed_time_sources_and_later_exception | Planung und manuelles Datum am Rechnungskopf. PLC, Druck, AVI, ANI, ANA und ZUS mit Quellen. Unbekannter Code ausgeschlossen. Spätere Ausnahme mit Grund und Ort sichtbar. Zeitwerte ohne Offset und UTC getrennt. Zustellung ohne ANA bleibt zugestellt, Annahmezeit unbekannt. Bestanden. |

161 Fachtests einschließlich neun PostgreSQL-Tests und 277 Qt-Tests bestanden.
Lokaler PostgreSQL-16-Testcontainer entfernt. Zusätzlich zwölf T14-Verlaufstests
bei 100, 125 und 150 Prozent in Dark Gold und Light Gold, 960 × 600 und
1180 × 680. Sichtprüfung .tmp/shipping/timeline-dark_gold-1180-1.5.png und
.tmp/shipping/timeline-light_gold-960-1.5.png. Ruff und gezieltes mypy bestanden.

CodeScene-Review und Safeguard erfassten alle zwölf Python-Dateien plc_shipment,
evidence_archive, parcel_details, parcel_heading, plc_evidence_dialog, view,
test_rechnungen_view_smoke, test_shipping_dispatch, test_shipping_timeline,
test_shipping_workspace, test_shipping_evidence und test_shipping_postgres.
Safeguard bestanden. Bestehende Komplexitätsbefunde bleiben sichtbar.


### Abgleich der YAML-Kriterien T10 bis T15

| Fall | Nachweis | Ergebnis |
| --- | --- | --- |
| T10 | test_t10_demo_91_conflicting_progress, test_t10_demo_91_shared_review, test_t10_revised_same_delivery_is_not_a_second_assignment und test_t10_review_separate_approval | DEMO-91 mit frühem Label ohne Manifest, zwei Listen und Kopien. 100 bestellt, 50 Basis, 5 Gratis, 50 ohne Zuordnung. Widersprüchliche lokale 90 Stück sperren die Vorbelegung. Abgleich ohne Versand, Druck oder Anrechnung. Auch eine neu gespeicherte Version mit geänderten PDF-Metadaten wird nicht doppelt gezählt. Bestanden. |
| T11 | test_t11_full_edit_cycle, test_t11_long_names_and_missing_weight, test_t11_move_undo sowie test_t03_distribution_preserves_partial_and_bonus | 100 Zeilen, 20 Pakete, doppelte SKU mit separaten IDs. Verschieben, Löschen, Rückgängig und Reduktion auf ein Paket erhielten alle Mengen einschließlich Bonus. Fehlendes Stückgewicht lokal korrigiert. Übermenge, leeres Paket, NaN und 12,01 kg gesperrt. Bestanden. |
| T12 | test_t12_sevdesk, test_t12_non_eu_partial_checks, test_t12_live_customs_partial, test_t12_polling_import_only, test_t12_manual_label_without_invoice und test_t12_download_only | sevDesk-Liste mit physischem Artikel ohne Dienstleistung. Digitale Bestellung gesperrt. Manuelles Label ohne Rechnungspositionen. Polling nur Importdatei. Schweizer Teillieferung mit passendem Zollinhalt und CN23-Druckfassung. Abweichung und NON_EU-Mehrpaket gesperrt. Bestanden. |
| T13 | test_t13_invoice_button_uses_selected_archive, test_t09_t13_combined_timeline, test_t13_switch_while_loading und test_t13_switch_invoice_during_archive_lookup | Ein Klick öffnet den Verlauf mit zwei Sendungen und drei Paketen. Zwei Bergklang-Treffer mit Mengen, Codes und Zeitquellen. Beim Wechsel während der Abfrage keine alten Dateien oder Nachdrucke. Die erste Prüfung fand ein abweichendes Archiv im Verlauf. Das gewählte Archiv wird jetzt vor der ersten Abfrage übergeben. Bestanden. |
| T14 | tests/ui/test_shipping_keyboard.py, test_t14_native, test_t14_scanner_reopen, test_t14_keyboard_edit und test_t14_history_keyboard | Beide Themen und Größen, 100, 125 und 150 Prozent. Tab, Pfeiltasten, F2, Escape, Enter, Scanner, Strg+F, Strg+Z, Leertaste und Bild ab. 1, 2, 6 und 20 Pakete. Feste Artikel- und Restspalten. Keine unbeabsichtigte Ausgabe. Bestanden. |
| T15 | test_t15_three_lists_and_six_labels, test_t15_review_from_history und test_t15_foreign_cache_reference_stays_blocked | 22 Zeilen, zwei Cache-Referenzen derselben ID, sechs Vorgänge, ein sichtbares Label und drei Listen mit 2/2/4 Abschnitten. 590 bestellt, 280 Basis und 28 Gratis belegt, 310 in sieben Zeilen ohne Zuordnung. Kopie und Rechnung erneut geladen. Kein Versandvorschlag, keine Freigabe und keine behauptete Übergabe. Fremde Bestellreferenz sperrt den Entwurf. Bestanden. |

162 Fachtests einschließlich neun PostgreSQL-Tests und 280 Qt-Tests bestanden.
Lokaler PostgreSQL-16-Testcontainer entfernt. Zusätzlich je 22 T14-Prüfungen
unter Windows bei 125 Prozent Basisskalierung mit QT_SCALE_FACTOR 0.8, 1
und 1.2. Die Aufnahmen zeigen die gemessenen Faktoren 1.0, 1.25 und 1.5.
Sichtprüfung .tmp/shipping/pack-two-dark_gold-960-1.5.png,
.tmp/shipping/review-keyboard-light_gold-960-1.5.png und
.tmp/shipping/altfall.png. Weitere Aufnahmen mit den Präfixen pack-keyboard,
dispatch-keyboard und timeline. Die Tests verwenden ausschließlich
synthetische Daten und Druck- und PLC-Attrappen.

Ruff und gezieltes mypy bestanden. CodeScene erfasste neun von neun
Python-Dateien reconciliation, plc_label_dialog, shipping_context, view,
shipping_history, test_shipping_keyboard, test_shipping_timeline,
test_shipping_workspace und test_shipping_releases. Review und Safeguard
bestanden. Bestehende Komplexitätsbefunde in den großen Dialogen bleiben
sichtbar. Die 15 YAML-Fälle sind damit einzeln dokumentiert. Die Prüfung
der übergreifenden Anforderungen bleibt separat offen.


### Übergreifende Prüfung · Fortschritt und Reservierung

A und C wurden mit zusätzlichen Konfliktfällen geprüft.
test_changed_history_cannot_submit_stale_draft reproduzierte nachträgliche
Änderungen in SettingsKV, lokalem Fortschritt und Archiv. Der erneute
Abgleich vor der Einreichung sperrte alle drei Fälle vor der Reservierung.
test_unreadable_progress_blocks_packing prüfte defektes JSON, negative
Mengen und fehlende Positionsdaten. test_duplicate_line_in_single_package_is_ambiguous
und test_invalid_package_count_is_rejected_before_reservation prüften
doppelte Zeilen und die Grenzen 0 und 21. Der Bestandstest für ältere
Aufrufer ohne Paketdaten bestand nach separater Behandlung fehlender
Snapshots. Solche Datensätze bleiben inhaltlich unbekannt.

test_t06_competing_plc_requests prüfte mit zwei unabhängigen PostgreSQL-
Verbindungen den vollen Rest und vier von zehn Stück. Nach abgeschlossener
Nachbereitung konnte zunächst ein geändertes Produkt mit derselben Referenz
erneut eingereicht werden. Die Reservierung sperrt jetzt das bereits
verwendete Archivpaar. Genau ein PLC-Aufruf, vier Stück angerechnet.
Keine produktiven Aufträge oder Drucke.

166 Fachtests einschließlich zehn PostgreSQL-Tests und 286 Qt-Tests bestanden.
Die lokale PostgreSQL-16-Testinstanz wurde entfernt. Der Vergleich mit
f6e48b54 zeigte ausschließlich 042 und 043 im Migrationsverzeichnis.
Migration 037 blieb unverändert. Ruff, gezieltes mypy und CodeScene-Safeguard
bestanden. Review und Safeguard erfassten zehn von zehn Dateien plc_shipment,
allocation, legacy_progress, partial_fulfillment, service, plc_label_dialog,
test_shipping_dispatch, test_shipping_workspace, test_shipping_postgres
und test_shipping_releases. Bestehende Komplexitätsbefunde bleiben sichtbar.
Die DPI-Matrix wurde in diesem Durchlauf nicht wiederholt.


### Übergreifende Prüfung · Bedienung und Entwurf

D und E wurden mit tests/ui/test_packing_actions.py und
test_archive_filter_opens_selected_original ergänzt. Die Prüfungen
reproduzierten veraltete zugängliche Zelltexte, zurückgesetzte Teilmengen,
fehlenden Gratisvorschlag und eine leere Dokumentauswahl im Archivfilter.
Nach der Korrektur nennt der Zelltext Artikel, Paket und aktuelle Menge.
Ein neuer Ladevorgang mit gleicher Grundlage erhält Mengen und Gewichte.
Bei unklarer Historie lassen sich alte Mengen auch mit Strg+Z nicht
zurückholen. Der explizite B2B-Vorschlag behielt 10+1, ergänzte 20+2 und
ließ zehn Basisstücke offen. Abbruch, B2C und ungültiger Entwurf lösen
keine Ausgabe aus. Der Archivfilter öffnete das geprüfte Original über
eine Attrappe.

156 Fachtests, 291 Qt-Tests und erneut 66 T14-Prüfungen bestanden.
Drei Läufe mit QT_SCALE_FACTOR 0.8, 1 und 1.2 unter Windows bei
125 Prozent Basisskalierung. Je 22 Prüfungen in test_shipping_timeline,
test_shipping_workspace und test_shipping_keyboard. Native Sichtprüfung
.tmp/shipping/pack-two-dark_gold-960-1.5.png und
.tmp/shipping/pack-two-light_gold-960-1.5.png. Zwei Paketspalten, Offen,
Rest und neue Aktion sichtbar. PostgreSQL wurde diesmal nicht wiederholt.
Ruff, gezieltes mypy und CodeScene-Safeguard bestanden. Review und
Safeguard erfassten acht von acht Dateien allocation, packing_actions,
packing_draft, plc_evidence_dialog, plc_label_dialog, shipping_workspace,
test_packing_actions und test_shipping_timeline. Bestehende
Komplexitätsbefunde bleiben sichtbar.


### Direkter Labelweg und Seitenbezug im Verlauf

T03, T05, T11 und T13 zusätzlich über die Dialoge geprüft.
test_direct_invoice_label_checks_gross_weight sperrte die Einreichung
nach der Verteilung ohne Wiegung sowie bei 0,5 kg für 1 kg Ware.
Mit 1,2 kg genau ein simulierter Labelauftrag ohne Packlistendruck.
Der Bestandstest zur Tarifvorschau deckte den zwischenzeitlichen
Preisausfall auf. Nach der Korrektur wieder 7,21 Euro bei 4,01 kg.
test_original_page_with_archive_copy öffnete das registrierte Original
trotz identischer Kopie. Paket 2 erhielt den URL-Fragmentwert page=2.
Der Test erfasst den Aufruf an Qt. Die Seitennavigation hängt vom
lokalen PDF-Programm ab.

Windows mit isoliertem PLC_LABEL_ARCHIVE_DIR und Attrappen.
293 Qt-Tests und 156 Fachtests bestanden. Für die Wiederholung im
Verlauf je vier T14-Tests mit QT_SCALE_FACTOR 0.8, 1 und 1.2 bei
125 Prozent Basisskalierung. Alle zwölf bestanden. Sichtprüfung
.tmp/shipping/timeline-light_gold-960-1.5.png und
.tmp/shipping/timeline-dark_gold-1180-1.5.png mit sichtbarer
Dokumentauswahl, Artikeltreffer, Paketinhalt und Ereignisquellen.

```powershell
.venv/Scripts/python -m pytest -q tests/ui/test_rechnungen_view_smoke.py tests/ui/test_plc_label_dialog_feedback.py tests/ui/test_plc_evidence_dialog.py tests/ui/test_shipping_workspace.py tests/ui/test_tagesgeschaeft_lieferkorrektur_badges.py tests/ui/test_shipping_dispatch.py --tb=short tests/ui/test_shipping_timeline.py tests/ui/test_shipping_keyboard.py tests/ui/test_packing_actions.py -x
.venv/Scripts/python -m pytest -q (rg --files tests/unit | rg 'test_(plc|packing_list|repositories|inventory_start_workflow|start_run_history|shipping_evidence|post_tracking)') --tb=short tests/unit/test_shipping_releases.py tests/unit/test_shipping_adjustments.py
$env:QT_SCALE_FACTOR="0.8"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_timeline.py -k t14 --tb=short -x
```

Ruff und gezieltes mypy bestanden. CodeScene erfasste sechs von sechs
Dateien in Review und Safeguard. evidence_archive, packing_distribution,
plc_evidence_dialog, plc_label_dialog, test_shipping_dispatch und
test_shipping_timeline. Neue Komplexitätsbefunde im Archiv behoben.
Safeguard bestanden. Bestehende Befunde in den beiden Dialogen bleiben.


### Abgleich B und C · Druckaufträge und Zeitquellen

T05 und T06. test_t06_first_archive_print_before_recovery reproduzierte
auf zwei PostgreSQL-Verbindungen einen zweiten automatischen Auftrag nach
dem ersten Druck aus dem Archiv. Nach der Korrektur verwendete der zweite
Arbeitsplatz den bestehenden Auftrag. Ein expliziter Nachdruck erzeugte
genau einen weiteren Auftrag. test_t06_reuse_legacy_archive_job bestätigte
die Wiederverwendung einer alten Druckkennung. Ein ungeklärter Nachdruck
einer älteren Version sperrte die Freigabe trotz neuerer eingereihter
Packliste. Die gemeinsamen Drucktests stehen jetzt in test_shipping_print.py.

T09. test_t09_legacy_record_without_response_time zeigte die Anlage des
Datensatzes ohne behauptete Reservierung oder Antwortzeit. Die neuen
Prüfungen bestanden. Sichtprüfung unter Windows bei 150 Prozent im
Verlauf .tmp/shipping/timeline-dark_gold-960-1.5.png. Suche, Paket,
Tracking, Ereignisquellen und Aktionen sichtbar.

244 Fachtests einschließlich PostgreSQL 16, 293 Qt-Tests und zusätzlich
21 Verlaufstests bestanden. PostgreSQL ausschließlich im lokalen
Testcontainer, anschließend entfernt. Die Containerportnummer wird je
Lauf neu vergeben. Die Qt-Prüfung verwendete ein isoliertes Archiv und
Attrappen. Für T09 und T14 je sieben Prüfungen mit QT_SCALE_FACTOR 0.8,
1 und 1.2 bei 125 Prozent Basisskalierung.

```powershell
$env:XW_SHIPPING_TEST_PORT="$testPort"
.venv/Scripts/python -m pytest -q (rg --files tests/unit | rg 'test_(plc|packing_list|repositories|inventory_start_workflow|start_run_history|shipping_evidence|post_tracking)') --tb=short tests/unit/test_shipping_releases.py tests/unit/test_shipping_postgres.py tests/unit/test_shipping_print.py tests/unit/test_shipping_adjustments.py tests/unit/test_shipping_plan.py tests/unit/test_shipping_countries.py
.venv/Scripts/python -m pytest -q tests/ui/test_rechnungen_view_smoke.py tests/ui/test_plc_label_dialog_feedback.py tests/ui/test_plc_evidence_dialog.py tests/ui/test_shipping_workspace.py tests/ui/test_tagesgeschaeft_lieferkorrektur_badges.py tests/ui/test_shipping_dispatch.py --tb=short tests/ui/test_shipping_timeline.py tests/ui/test_shipping_keyboard.py tests/ui/test_packing_actions.py
$env:QT_SCALE_FACTOR="0.8"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_timeline.py -k 't09 or t14' --tb=short -x
$env:QT_SCALE_FACTOR="1"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_timeline.py -k t14 --tb=short -x
$env:QT_SCALE_FACTOR="1.2"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_timeline.py -k t14 --tb=short -x
```

Ruff, gezieltes mypy und CodeScene-Safeguard bestanden. Review und
Safeguard erfassten alle sieben Dateien shipping_ledger,
shipment_documents, parcel_heading, test_shipping_timeline,
test_shipping_evidence, test_shipping_postgres und test_shipping_print.
Die neuen Befunde zu Komplexität und Kohäsion wurden behoben.
Migration 037 ist gegenüber b1b2a1e9 unverändert.


### Abgleich E · Dokumentstelle und Korrekturverlauf

T10. test_t10_wrong_package_and_empty_half_are_rejected und
test_t10_reissue_is_not_another_delivery reproduzierten zwei Fehler.
Paket 2 auf der Hälfte von Paket 1 und eine Neuausgabe mit identischem
Inhalt wurden zunächst akzeptiert. Nach der Korrektur sind beide gesperrt.
Die passende Hälfte ist zulässig. Eine leere Hälfte oder ein Austausch
der PDF-Datei vor dem Speichern verhindert die Zuordnung. Der historisch
gespeicherte Abschnitt bleibt erhalten. Der neue Eintrag enthält auch
Dateiname und UTC-Erfassungszeit.

T15. test_t15_review_from_history über Belege prüfen mit echter
Bestätigung der Dokumentstelle. Die Vorschau zeigte SKU-line-0 auf der
ersten Hälfte. 590 bestellt, 280 Basis und 28 Gratis auf Listen, 310 in
sieben Zeilen ohne Zuordnung. Auch nach Kopie und Wiederöffnung keine
Freigabe, keine Druckaufträge und keine automatische Vorbelegung.
T14. test_t14_review_confirmation_escape prüfte lange Titel, Scrollen,
Enter und Escape. Alle genannten Prüfungen bestanden. Die nativen
Artikelabgleichtests stehen jetzt in tests/ui/test_shipping_review.py.

239 Fachtests einschließlich lokalem PostgreSQL 16, 295 Qt-Tests und
69 Wiederholungen für T14 bestanden. Die Qt-Tests liefen mit isoliertem
Archiv und Attrappen. Der Datenbankcontainer wurde entfernt. Bei
125 Prozent Windows-Basisskalierung je 23 T14-Tests für QT_SCALE_FACTOR
0.8, 1 und 1.2. Sichtprüfung .tmp/shipping/document-section.png,
.tmp/shipping/altfall.png und .tmp/shipping/review-keyboard-light_gold-960-1.5.png.
Der Bestätigungsdialog zeigt den Ausschnitt als scrollbar lesbaren Text.
Belege ohne eindeutige Paketüberschrift bleiben zur separaten Sichtprüfung
verfügbar. Die automatische Prüfung der Paketnummer erfordert eine
erkennbare Überschrift. Die Auswahl der Artikelzeile bleibt manuell.

```powershell
$env:XW_SHIPPING_TEST_PORT="$testPort"
.venv/Scripts/python -m pytest -q (rg --files tests/unit | rg 'test_(plc|packing_list|repositories|inventory_start_workflow|start_run_history|shipping_evidence|post_tracking)') --tb=short tests/unit/test_shipping_releases.py tests/unit/test_shipping_postgres.py tests/unit/test_shipping_print.py tests/unit/test_shipping_adjustments.py tests/unit/test_shipping_countries.py
.venv/Scripts/python -m pytest -q tests/ui/test_rechnungen_view_smoke.py tests/ui/test_plc_label_dialog_feedback.py tests/ui/test_plc_evidence_dialog.py tests/ui/test_shipping_workspace.py tests/ui/test_tagesgeschaeft_lieferkorrektur_badges.py tests/ui/test_shipping_dispatch.py --tb=short tests/ui/test_shipping_timeline.py tests/ui/test_shipping_keyboard.py tests/ui/test_packing_actions.py tests/ui/test_shipping_review.py -x
$env:QT_SCALE_FACTOR="0.8"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_timeline.py tests/ui/test_shipping_workspace.py tests/ui/test_shipping_keyboard.py tests/ui/test_shipping_review.py -k t14 --tb=short -x
$env:QT_SCALE_FACTOR="1"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_timeline.py tests/ui/test_shipping_workspace.py tests/ui/test_shipping_keyboard.py tests/ui/test_shipping_review.py -k t14 --tb=short -x
$env:QT_SCALE_FACTOR="1.2"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_timeline.py tests/ui/test_shipping_workspace.py tests/ui/test_shipping_keyboard.py tests/ui/test_shipping_review.py -k t14 --tb=short -x
```

Ruff, gezieltes mypy und CodeScene-Safeguard bestanden. Review und
Safeguard erfassten alle sieben Dateien reconciliation, review_section,
article_review, review_confirmation, test_shipping_workspace,
test_shipping_review und test_shipping_releases. Neue Befunde zu
Funktionskomplexität und Dateigröße durch Auslagerung behoben.


### Abgleich A bis E · Freigabe und Regression

T10. test_t10_conflicting_state_blocks_release reproduzierte eine
Freigabe trotz widersprüchlichem lokalen Fortschritt. Nach der Korrektur
blieben die Mengen bei lokalem oder gemeinsamem Konflikt, zusätzlicher
Archivdatei, offener Anfrage, Timeout und ausstehender Nachbereitung
gesperrt. Keine Freigabe gespeichert. test_t10_changed_after_release_blocks_print_and_label
prüfte geänderten lokalen Stand, Archiv und offene Nachbereitung nach
der Freigabe. Kein PDF, kein Druckauftrag und kein PLC-Aufruf.
test_t10_two_releases_on_same_history bestätigte auf zwei PostgreSQL-
Verbindungen die Sperre einer zweiten Freigabe nach der ersten Lieferung.
Eine Sendung und vier angerechnete Basisstücke. Die begründete
Ersatzlieferung nach drei leeren Altmanifesten bestand weiterhin.

247 Fachtests einschließlich PostgreSQL 16, 304 Qt-Tests und 185 weitere
Tests zu Rechnungsverarbeitung, Notendruck, Druckwarteschlange, Statistik,
Downloads, Suche und schnellem Rechnungswechsel bestanden. Der lokale
Testcontainer wurde entfernt. 27 Wiederholungen von T14 mit 100, 125
und 150 Prozent. Sichtprüfung
.tmp/shipping/review-keyboard-dark_gold-1180-1.5.png und
.tmp/shipping/pack-two-light_gold-960-1.5.png. Tabellen, Aktionsflächen
und Fokus sichtbar. Ausschließlich synthetische Daten und Attrappen.

```powershell
$env:XW_SHIPPING_TEST_PORT="$testPort"
.venv/Scripts/python -m pytest -q (rg --files tests/unit | rg 'test_(plc|packing_list|repositories|inventory_start_workflow|start_run_history|shipping_evidence|post_tracking)') --tb=short tests/unit/test_shipping_releases.py tests/unit/test_shipping_postgres.py tests/unit/test_shipping_print.py tests/unit/test_shipping_adjustments.py tests/unit/test_shipping_plan.py tests/unit/test_shipping_countries.py
.venv/Scripts/python -m pytest -q tests/ui/test_rechnungen_view_smoke.py tests/ui/test_plc_label_dialog_feedback.py tests/ui/test_plc_evidence_dialog.py tests/ui/test_shipping_workspace.py tests/ui/test_tagesgeschaeft_lieferkorrektur_badges.py tests/ui/test_shipping_dispatch.py --tb=short tests/ui/test_shipping_timeline.py tests/ui/test_shipping_keyboard.py tests/ui/test_packing_actions.py tests/ui/test_shipping_review.py -x
.venv/Scripts/python -m pytest -q tests/unit/test_invoice_processing_count.py tests/unit/test_invoice_processing_fullflow.py tests/unit/test_invoice_processing_service.py tests/unit/test_print_queue.py tests/unit/test_rechnungen_product_print.py tests/ui/test_plc_statistics_dialog.py tests/ui/test_rechnungen_download_links.py tests/ui/test_rechnungen_search.py tests/integration/test_rechnungen_rapid_switch.py --tb=short -x
$env:QT_SCALE_FACTOR="0.8"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_timeline.py tests/ui/test_shipping_workspace.py tests/ui/test_shipping_keyboard.py tests/ui/test_shipping_review.py -k 't14_review or t14_native' --tb=short -x
$env:QT_SCALE_FACTOR="1"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_timeline.py tests/ui/test_shipping_workspace.py tests/ui/test_shipping_keyboard.py tests/ui/test_shipping_review.py -k t14 --tb=short -x
$env:QT_SCALE_FACTOR="1.2"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_timeline.py tests/ui/test_shipping_workspace.py tests/ui/test_shipping_keyboard.py tests/ui/test_shipping_review.py -k t14 --tb=short -x
```

| Paket | Nachweis im aktuellen Stand |
| --- | --- |
| A | Fehler vor Korrektur reproduziert. test_t01_shipping_from_selected_invoice und test_t02_partial_live_workflow prüfen den Rechnungseinstieg und den Schutz vor zusätzlichem Einzelpaketdruck. |
| B | test_t04_full_pdf und die Platzierungsfehler prüfen den Renderer. test_t05_sort_versions_by_document_time, test_t05_original_menu_reprint, test_t05_same_filename_on_two_workstations und test_original_page_with_archive_copy prüfen Herkunft, Datum, Hash und Seitenbezug. |
| C | test_t06_competing_plc_requests, test_t06_lost_commit_confirmation, test_t06_first_archive_print_before_recovery, test_t08_tenant_isolation und test_reversal_survives_restart_and_keeps_original prüfen Reservierung, Anrechnung, Wiederanlauf und Korrektur. test_shared_migration und test_shipping_migration_postgres prüfen Upgrade und Rückbau auf SQLite und PostgreSQL. Gegenüber b1b2a1e9 nur Migration 043 geändert. |
| D | test_t11_full_edit_cycle, test_t12_live_customs_partial, test_t09_t13_combined_timeline, test_t13_switch_invoice_during_archive_lookup und test_t14_scanner_reopen prüfen Packen, Zoll, Verlauf, Rechnungswechsel und Scan. |
| E | test_t15_review_from_history, test_t10_wrong_package_and_empty_half_are_rejected, test_t10_reissue_is_not_another_delivery und die Freigabeprüfungen prüfen Belege, Korrekturen und die getrennte Freigabe. |

Die Einzelbefunde T01 bis T15 stehen in den drei Abschnitten zum
YAML-Abgleich und den anschließenden Ergänzungen. Die Bedienhinweise
stehen in PLC_PAKETNACHWEIS.md. Die Tastaturabläufe wurden automatisiert
ausgeführt. Eine separate Beobachtung von Testpersonen ist offen.

CodeScene Review und Safeguard erfassten alle zwölf geänderten Dateien
shipping_adjustments, reconciliation, release_guard, article_review,
packing_draft, plc_label_dialog, shipping_context, shipping_release,
shipping_workspace, test_shipping_review, test_shipping_postgres und
test_shipping_releases. Safeguard bestanden. Die neue Komplexität in
der Freigabeprüfung wurde reduziert. Ruff und gezieltes mypy bestanden
auch für alle 41 seit b1b2a1e9 geänderten Quelldateien unter src/xw_office.
Der zusätzliche CodeScene-Review dieser 41 Dateien lieferte 39 Scores.
models/plc_shipment.py und models/shipping_ledger.py ohne Score.
Ersatzprüfung durch Ruff, mypy und die Datenbanktests. Die bestehenden
Komplexitätsbefunde in view.py und plc_label_dialog.py bleiben sichtbar.


### T13 und T14 · Von der SKU-Suche zur Teilmenge

test_t13_rest_after_sku_search reproduzierte eine veraltete Vorbelegung
nach einer während des geöffneten Dialogs erfassten Sendung. Der Wechsel
über Rest packen zeigte zunächst zehn Stück. Nach der Korrektur lädt der
Arbeitsplatz den Stand erneut. Strg+F und BK-01 ergaben genau einen Treffer
in Paket 1 von 2. Die Post-Annahme am 10.11.2026 um 09:00 Uhr in Wien war
mit XML-Quellzeit 08:00 UTC belegt. Nach Tab und Leertaste zeigte der
Entwurf zur Referenz 42-2 sechs offene Stücke. F2, 4 und Enter ergaben
zwei Stück Rest. Die zweite Zeile blieb bei null. Keine weitere Anrechnung
oder Ausgabe. test_t13_failed_remainder_refresh_blocks_stale_draft prüfte
den Ladefehler mit deaktivierten Aktionen und Erneut laden.
test_t13_reopen_fully_shipped_invoice_has_no_remainder bestätigte die
Sperre bei vollständig dokumentierter Lieferung. test_t08_mode_switch_and_xml
prüfte die ausgeblendete Aktion im TEST-Verlauf. Alle bestanden.

310 Qt-Tests und zusätzlich 81 Prüfungen mit 27 Fällen pro Skalierung.
Windows mit 125 Prozent Basisskalierung und QT_SCALE_FACTOR 0.8, 1 und 1.2.
Native Sichtprüfung .tmp/shipping/partial-followup-dark_gold-1180-1.0.png,
.tmp/shipping/partial-followup-light_gold-960-1.25.png und
.tmp/shipping/partial-followup-light_gold-960-1.5.png. Tabellenkopf,
Artikel, Mengen, Fokus und Aktionen sichtbar.

```powershell
.venv/Scripts/python -m pytest -q tests/ui/test_rechnungen_view_smoke.py tests/ui/test_plc_label_dialog_feedback.py tests/ui/test_plc_evidence_dialog.py tests/ui/test_shipping_workspace.py tests/ui/test_tagesgeschaeft_lieferkorrektur_badges.py tests/ui/test_shipping_dispatch.py --tb=short tests/ui/test_shipping_timeline.py tests/ui/test_shipping_keyboard.py tests/ui/test_packing_actions.py tests/ui/test_shipping_review.py -x
$env:QT_SCALE_FACTOR="0.8"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_timeline.py tests/ui/test_shipping_workspace.py tests/ui/test_shipping_keyboard.py tests/ui/test_shipping_review.py -k 't14 or rest_after_sku' --tb=short -x
$env:QT_SCALE_FACTOR="1"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_timeline.py tests/ui/test_shipping_workspace.py tests/ui/test_shipping_keyboard.py tests/ui/test_shipping_review.py -k 't14 or rest_after_sku' --tb=short -x
$env:QT_SCALE_FACTOR="1.2"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_timeline.py tests/ui/test_shipping_workspace.py tests/ui/test_shipping_keyboard.py tests/ui/test_shipping_review.py -k 't14 or rest_after_sku' --tb=short -x
```

Ruff, gezieltes mypy und CodeScene-Safeguard bestanden. Review und
Safeguard erfassten alle fünf Dateien shipping_remainder, shipping_workspace,
plc_label_dialog, test_shipping_timeline und test_shipping_dispatch.
Die neue komplexe Bedingung wurde vereinfacht. Bestehende Befunde des
Labeldialogs bleiben sichtbar.

Für die noch offene Beobachtung durch Testpersonen steht der synthetische
Ablauf in test_t13_rest_after_sku_search bereit. Die Aufgabe lautet,
BK-01 zu suchen, Paket und Post-Annahme einschließlich Quelle zu nennen
und vier Stück für die nächste Sendung vorzubereiten. Erwartet werden
Paket 1, 09:00 Uhr in Wien aus der XML-Datei und zwei Stück Rest. Die
automatisierte Prüfung belegt den Ablauf und ersetzt keine Beobachtung
durch eine Person. Es wurden keine Bedienzeiten gemessen.


### Reiter Packen und Ausgabe nach Änderung des Versandstands

T13. test_t13_pack_tab_rechecks_shared_progress reproduzierte den
veralteten Rest beim direkten Klick auf den Reiter. Nach der Korrektur
wechselte der Entwurf von zehn auf sechs offene Stücke mit Referenz 42-2.
Nach erneuter Rückkehr blieben vier zugeteilte und zwei offene Stücke
erhalten. Keine zusätzliche Ausgabe.

test_changed_history_cannot_submit_stale_draft in test_shipping_review.py
reproduzierte zunächst die PDF-Ausgabe trotz geändertem lokalem oder
gemeinsamem Fortschritt und zusätzlichem Archivbeleg. Nach der Korrektur
blieben bei allen drei Konflikten und bei geänderter Auftrags-ID die
Aktionen Speichern, Drucken und PLC gesperrt. Kein Dokument, kein
Druckauftrag und keine Sendung. Der Test für separat freigegebene Mengen
verwendet dieselbe Prüfung.

311 Qt-Tests im vollständigen Lauf, anschließend 18 gezielte Prüfungen
mit dem zusätzlichen Fall der geänderten Auftrags-ID. 84 T13/T14-
Wiederholungen, je 28 bei gemessenen 100, 125 und 150 Prozent. Alle
bestanden. Native Sichtprüfung .tmp/shipping/partial-followup-dark_gold-960-1.5.png
und .tmp/shipping/timeline-light_gold-1180-1.5.png. Mengen, Fokus,
Zeitquellen und Aktionen sichtbar. Ausschließlich synthetische Daten.

```powershell
.venv/Scripts/python -m pytest -q tests/ui/test_rechnungen_view_smoke.py tests/ui/test_plc_label_dialog_feedback.py tests/ui/test_plc_evidence_dialog.py tests/ui/test_shipping_workspace.py tests/ui/test_tagesgeschaeft_lieferkorrektur_badges.py tests/ui/test_shipping_dispatch.py --tb=short tests/ui/test_shipping_timeline.py tests/ui/test_shipping_keyboard.py tests/ui/test_packing_actions.py tests/ui/test_shipping_review.py -x
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_review.py tests/ui/test_shipping_dispatch.py tests/ui/test_shipping_timeline.py -k 'changed_history or changed_after_release or conflicting_state or rest_after or pack_tab_rechecks' --tb=short -x
$env:QT_SCALE_FACTOR="0.8"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_timeline.py tests/ui/test_shipping_workspace.py tests/ui/test_shipping_keyboard.py tests/ui/test_shipping_review.py -k 't14 or rest_after_sku or pack_tab_rechecks' --tb=short -x
$env:QT_SCALE_FACTOR="1"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_timeline.py tests/ui/test_shipping_workspace.py tests/ui/test_shipping_keyboard.py tests/ui/test_shipping_review.py -k 't14 or rest_after_sku' --tb=short -x
$env:QT_SCALE_FACTOR="1.2"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_timeline.py tests/ui/test_shipping_workspace.py tests/ui/test_shipping_keyboard.py tests/ui/test_shipping_review.py -k 't14 or rest_after_sku' --tb=short -x
```

Ruff, gezieltes mypy und CodeScene-Safeguard bestanden. Review und
Safeguard erfassten alle sieben Dateien plc_label_dialog, shipping_release,
shipping_remainder, shipping_workspace, test_shipping_dispatch,
test_shipping_review und test_shipping_timeline. Neue Komplexitätsbefunde
in den Tests durch gemeinsame Konfliktprüfung behoben.


### T06 · Sperre bei offener Nachbereitung oder ungeklärtem Druck

test_t06_undecided_first_delivery_blocks_remainder reproduzierte
sechs vorbelegte Stücke trotz offener Nachbereitung oder fehlender
Druckantwort. Nach der Korrektur blieben vier Stück angerechnet und
die Vorbelegung gesperrt. Der Abgleich des Druckauftrags im Verlauf
gab anschließend sechs Stück frei. test_t06_unknown_print_blocks_other_documents_and_reservations
reproduzierte einen zweiten Druckauftrag für eine andere Version.
Nach der Korrektur sperrte der ungeklärte Auftrag sowohl den Druck als
auch die Reservierung für dieselbe Rechnung. TEST und eine andere
Rechnung blieben verfügbar. Die zweite Testrechnung hatte im ersten
Lauf dieselbe Referenz. Die Identitätsprüfung wies sie ab. Mit eigener
Referenz bestanden alle Prüfungen. Nach dem Abgleich genau ein neuer
Druckauftrag und eine Reservierung. test_t06_reopen_reconcile_and_resume
bestätigte den Wiederanlauf ohne erneuten PLC-Aufruf.

248 Fachtests einschließlich PostgreSQL 16, 314 Qt-Tests und zusätzlich
96 native Prüfungen bestanden. Je 32 bei 100, 125 und 150 Prozent.
Der lokale Testcontainer wurde entfernt. Sichtprüfung
.tmp/shipping/print-review-dark_gold-1.0.png,
.tmp/shipping/print-review-light_gold-1.25.png und
.tmp/shipping/print-review-dark_gold-1.5.png. Druckausgang unklar,
Druck abgleichen, Nachbereitung fortsetzen und deaktiviertes Rest packen
sichtbar. Nur synthetische Daten und Attrappen.

```powershell
$env:XW_SHIPPING_TEST_PORT="$testPort"
.venv/Scripts/python -m pytest -q (rg --files tests/unit | rg 'test_(plc|packing_list|repositories|inventory_start_workflow|start_run_history|shipping_evidence|post_tracking)') --tb=short tests/unit/test_shipping_releases.py tests/unit/test_shipping_postgres.py tests/unit/test_shipping_print.py tests/unit/test_shipping_adjustments.py tests/unit/test_shipping_plan.py tests/unit/test_shipping_countries.py
.venv/Scripts/python -m pytest -q tests/ui/test_rechnungen_view_smoke.py tests/ui/test_plc_label_dialog_feedback.py tests/ui/test_plc_evidence_dialog.py tests/ui/test_shipping_workspace.py tests/ui/test_tagesgeschaeft_lieferkorrektur_badges.py tests/ui/test_shipping_dispatch.py --tb=short tests/ui/test_shipping_timeline.py tests/ui/test_shipping_keyboard.py tests/ui/test_packing_actions.py tests/ui/test_shipping_review.py -x
$env:QT_SCALE_FACTOR="0.8"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_timeline.py tests/ui/test_shipping_workspace.py tests/ui/test_shipping_keyboard.py tests/ui/test_shipping_review.py tests/ui/test_shipping_dispatch.py -k 't14 or rest_after_sku or t06_reopen or undecided_first or reconcile_print_from_history' --tb=short -x
$env:QT_SCALE_FACTOR="1"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_timeline.py tests/ui/test_shipping_workspace.py tests/ui/test_shipping_keyboard.py tests/ui/test_shipping_review.py tests/ui/test_shipping_dispatch.py -k 't14 or rest_after_sku or t06_reopen or undecided_first or reconcile_print_from_history' --tb=short -x
$env:QT_SCALE_FACTOR="1.2"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_timeline.py tests/ui/test_shipping_workspace.py tests/ui/test_shipping_keyboard.py tests/ui/test_shipping_review.py tests/ui/test_shipping_dispatch.py -k 't14 or rest_after_sku or t06_reopen or undecided_first or reconcile_print_from_history' --tb=short -x
```

Ruff, gezieltes mypy und CodeScene-Safeguard bestanden. Review und
Safeguard erfassten alle neun Dateien plc_shipment, shipping_ledger,
shipping_print, release_guard, plc_evidence_dialog, plc_label_dialog,
shipping_workspace, test_shipping_review und test_shipping_postgres.
Bestehende Komplexitätsbefunde bleiben sichtbar.


### T06 · Reihenfolge von Druckabgleich und Nachbereitung

test_t06_reopen_reconcile_and_resume zeigte zunächst eine aktivierte
Nachbereitung trotz ausstehendem Druckabgleich. Nach der Korrektur
blieb die Aktion gesperrt. Der Abgleich aktivierte die Nachbereitung,
die genau den fehlenden Listenauftrag einreihte. Ein PLC-Aufruf, ein
Labelauftrag und ein Listenauftrag. Keine zweite Anrechnung.

test_t06_invoice_reprint_waits_for_recovery reproduzierte einen
Nachdruck aus dem Rechnungsmenü während einer offenen Nachbereitung.
Nach der Korrektur blockierte die Nachbereitung den Nachdruck des
zugehörigen Labels. Nach Abschluss war ein expliziter Nachdruck wieder
möglich. test_t06_ambiguous_print_prevents_recovery_side_effects
bestätigte die Sperre vor der Archivprüfung. Vier Basisstücke blieben
angerechnet. Keine zusätzliche Datei und kein Druckjob.

249 Fachtests einschließlich lokalem PostgreSQL 16, 315 Qt-Tests und
27 ergänzende DPI-Prüfungen bestanden. Der lokale Testcontainer wurde
entfernt. Je neun Prüfungen bei gemessenen 100, 125 und 150 Prozent.
Native Sichtprüfung .tmp/shipping/print-review-light_gold-1.0.png
und .tmp/shipping/print-review-dark_gold-1.5.png bei 960 × 600.
Druck abgleichen erreichbar, Nachbereitung fortsetzen und Rest packen
deaktiviert. Ausschließlich synthetische Daten und Attrappen.

```powershell
$env:XW_SHIPPING_TEST_PORT="$testPort"
.venv/Scripts/python -m pytest -q (rg --files tests/unit | rg 'test_(plc|packing_list|repositories|inventory_start_workflow|start_run_history|shipping_evidence|post_tracking)') --tb=short tests/unit/test_shipping_releases.py tests/unit/test_shipping_postgres.py tests/unit/test_shipping_print.py tests/unit/test_shipping_adjustments.py tests/unit/test_shipping_plan.py tests/unit/test_shipping_countries.py
.venv/Scripts/python -m pytest -q tests/ui/test_rechnungen_view_smoke.py tests/ui/test_plc_label_dialog_feedback.py tests/ui/test_plc_evidence_dialog.py tests/ui/test_shipping_workspace.py tests/ui/test_tagesgeschaeft_lieferkorrektur_badges.py tests/ui/test_shipping_dispatch.py --tb=short tests/ui/test_shipping_timeline.py tests/ui/test_shipping_keyboard.py tests/ui/test_packing_actions.py tests/ui/test_shipping_review.py -x
$env:QT_SCALE_FACTOR="0.8"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_timeline.py tests/ui/test_shipping_workspace.py tests/ui/test_shipping_keyboard.py tests/ui/test_shipping_review.py tests/ui/test_shipping_dispatch.py -k 't06_reopen or undecided_first or reconcile_print_from_history or t14_history_keyboard' --tb=short -x
$env:QT_SCALE_FACTOR="1"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_timeline.py tests/ui/test_shipping_workspace.py tests/ui/test_shipping_keyboard.py tests/ui/test_shipping_review.py tests/ui/test_shipping_dispatch.py -k 't06_reopen or undecided_first or reconcile_print_from_history or t14_history_keyboard' --tb=short -x
$env:QT_SCALE_FACTOR="1.2"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_timeline.py tests/ui/test_shipping_workspace.py tests/ui/test_shipping_keyboard.py tests/ui/test_shipping_review.py tests/ui/test_shipping_dispatch.py -k 't06_reopen or undecided_first or reconcile_print_from_history or t14_history_keyboard' --tb=short -x
```

Ruff, gezieltes mypy und CodeScene-Safeguard bestanden. Review und
Safeguard erfassten alle sieben Dateien shipping_ledger, shipping_print,
recovery, plc_evidence_dialog, test_rechnungen_view_smoke,
test_shipping_dispatch und test_shipping_print. Neue Testkomplexität
durch Auslagerung der Screenshot-Prüfung behoben.


### T07, T13 und T14 · Suche nach unzugeordnetem Code

test_t07_unassigned_code_opens_only_collective_label reproduzierte
einen fehlenden Treffer im Filter Zuordnung offen. Paket 1 hatte bereits
Code A, Paket 2 war offen und Code B noch unzugeordnet. Nach der Korrektur
zeigte die Suche nach B genau die Sendung 42. Auch nach Auswahl einer
anderen Datei öffnete Sammellabel das geprüfte Label der Sendung 42.
Scanner und Bestätigungsaktion waren im Suchtreffer ausgeblendet.
Die Codes blieben A, leer und C. Eine Suche ohne Treffer zeigte keine
veraltete Scanaktion. test_archive_filter_opens_selected_original
bestätigte die Auswahl derselben Datei nach Aktualisierung im Filter
Nur Archiv. Beide Prüfungen bestanden.

316 Qt-Tests und zusätzlich 90 Wiederholungen bestanden. Windows mit
125 Prozent Basisskalierung und QT_SCALE_FACTOR 0.8, 1 und 1.2.
Je 30 Tests. Sichtprüfung .tmp/shipping/timeline-dark_gold-960-1.5.png
und .tmp/shipping/timeline-light_gold-1180-1.5.png. Zwei Treffer für
Bergklang, markierter Artikel, Zeitquellen und Aktionen sichtbar.
Synthetische Daten und Attrappen. Keine Änderung der Datenbankstruktur.

```powershell
.venv/Scripts/python -m pytest -q tests/ui/test_rechnungen_view_smoke.py tests/ui/test_plc_label_dialog_feedback.py tests/ui/test_plc_evidence_dialog.py tests/ui/test_shipping_workspace.py tests/ui/test_tagesgeschaeft_lieferkorrektur_badges.py tests/ui/test_shipping_dispatch.py --tb=short tests/ui/test_shipping_timeline.py tests/ui/test_shipping_keyboard.py tests/ui/test_packing_actions.py tests/ui/test_shipping_review.py -x
$env:QT_SCALE_FACTOR="0.8"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_timeline.py tests/ui/test_shipping_workspace.py tests/ui/test_shipping_keyboard.py tests/ui/test_shipping_review.py -k 't14 or rest_after_sku or unassigned_code or archive_filter or t09_t13_combined' --tb=short -x
$env:QT_SCALE_FACTOR="1"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_timeline.py tests/ui/test_shipping_workspace.py tests/ui/test_shipping_keyboard.py tests/ui/test_shipping_review.py -k 't14 or rest_after_sku or unassigned_code or archive_filter or t09_t13_combined' --tb=short -x
$env:QT_SCALE_FACTOR="1.2"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_timeline.py tests/ui/test_shipping_workspace.py tests/ui/test_shipping_keyboard.py tests/ui/test_shipping_review.py -k 't14 or rest_after_sku or unassigned_code or archive_filter or t09_t13_combined' --tb=short -x
```

Ruff, gezieltes mypy und CodeScene-Safeguard bestanden. Review und
Safeguard erfassten alle drei Dateien evidence_search, plc_evidence_dialog
und test_shipping_timeline. Die neue Komplexität in der Suche wurde
reduziert. Bestehende Befunde des Nachweisdialogs bleiben sichtbar.


### T15 · Historische Labelvorgänge ohne Paketmanifest

Die frühere Testvorbereitung erzeugte leere Paketzeilen. Ohne diese
fehlten zunächst alle sechs Labelvorgänge im Verlauf. Der korrigierte
Test verwendet sechs Vorgänge mit elf Codes und drei unabhängige
Packlisten mit 2, 2 und 4 Paketen. Alle sechs Vorgänge erscheinen mit
unbekanntem Inhalt. Die Suche nach DEMO-5-3 findet den Vorgang mit
geprüftem Sammellabel. Keine Paketauswahl, kein Scan, keine automatische
Zuordnung. Altfall zeigt 280 Basisstücke und 28 Gratisstücke auf Listen
sowie 310 ohne Zuordnung. T15 bestanden.

249 Tests einschließlich PostgreSQL 16, 316 Qt-Tests und je 29
Skalierungsprüfungen bestanden. Sichtprüfung .tmp/shipping/altfall.png
und .tmp/shipping/legacy-labels.png. Nach Ergänzung des ersten PLC-Codes
je Vorgang erneut T07 und T15 bei allen drei Skalierungen bestanden.
Die sechs Einträge sind unterscheidbar. Windows 125 Prozent Basisskalierung.
Nur synthetische Daten und Attrappen.

```powershell
$env:XW_SHIPPING_TEST_PORT="$testPort"
.venv/Scripts/python -m pytest -q (rg --files tests/unit | rg 'test_(plc|packing_list|repositories|inventory_start_workflow|start_run_history|shipping_evidence|post_tracking)') --tb=short tests/unit/test_shipping_releases.py tests/unit/test_shipping_postgres.py tests/unit/test_shipping_print.py tests/unit/test_shipping_adjustments.py tests/unit/test_shipping_plan.py tests/unit/test_shipping_countries.py
.venv/Scripts/python -m pytest -q tests/ui/test_rechnungen_view_smoke.py tests/ui/test_plc_label_dialog_feedback.py tests/ui/test_plc_evidence_dialog.py tests/ui/test_shipping_workspace.py tests/ui/test_tagesgeschaeft_lieferkorrektur_badges.py tests/ui/test_shipping_dispatch.py --tb=short tests/ui/test_shipping_timeline.py tests/ui/test_shipping_keyboard.py tests/ui/test_packing_actions.py tests/ui/test_shipping_review.py -x
$env:QT_SCALE_FACTOR="0.8"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_timeline.py tests/ui/test_shipping_workspace.py tests/ui/test_shipping_keyboard.py tests/ui/test_shipping_review.py -k 't14 or t15_review_from_history or t07_unassigned or t13_rest_after_sku' --tb=short -x
```

Für 125 und 150 Prozent QT_SCALE_FACTOR auf 1 bzw. 1.2 setzen.
Für die letzte Wiederholung mit -k 't15_review_from_history or t07_unassigned'
filtern. Ruff, gezieltes mypy und CodeScene-Safeguard bestanden. Baseline,
Review und Safeguard erfassten plc_shipment, evidence_search, parcel_details,
parcel_heading, plc_evidence_dialog, shipping_history und test_shipping_review.


### Praxistest mit Testperson · offen

Der lokale Versuch mit .tmp/shipping/test_manual.py::test_manual öffnete
den nativen Demo-Dialog bei 1180 × 680 in Dark Gold mit temporärer SQLite
und Attrappen für Versand und Druck. Nach 300 Sekunden lief die Wartezeit
auf das Schließen des Fensters ab. Die abschließenden Prüfungen dieser
Sitzung wurden deshalb nicht erreicht. Die Rückmeldung einer Testperson
zu Paket, Zeitpunkt, Quelle und Teilmenge fehlt. Als Ersatzprüfung liegt
der grüne automatisierte Tastaturablauf test_t13_rest_after_sku_search vor.


### Reproduzierbare Beobachtung am Windows-PC

Den Praxistest im Repository ausdrücklich starten. Er läuft außerhalb
der regulären Testsuite mit einer temporären Datenbank, einem temporären
Archiv und Attrappen für Versand und Druck.

```powershell
.venv/Scripts/python -m pytest -q tests/ui/shipping_practice.py --tb=short
```

Die Testperson sucht im Verlauf BK-01 und nennt Paket, Post-Annahme
und Quelle. Anschließend über „Rest packen“ vier Stück eintragen und
mit Esc schließen. Die Beobachtung und das Ergebnis festhalten.
Nach spätestens fünf Minuten endet die Sitzung. Der Test prüft beim
Schließen zwei Stück Rest, unveränderten Versandstand und keine
Druck- oder Versandversuche. Die mündliche Zuordnung separat prüfen.

24 Verlaufstests und ein automatisierter Probelauf mit den T13-Tasten
bis zum Schließen bestanden. Die Beobachtung durch eine Person bleibt
offen. Ruff und gezieltes mypy für plc_label_dialog und shipping_practice
bestanden. CodeScene-Baseline für test_shipping_timeline, Review und
Safeguard für test_shipping_timeline und shipping_practice bestanden.
Beide Dateien erhielten im Review den Wert 10.


### T15 · Vollständiger Altfall in der T14-Matrix

Alle zwölf Kombinationen bestanden. Der Artikelabgleich zeigt bei
960 × 600 und 1180 × 680 in Dark Gold und Light Gold alle fünf Spalten
ohne horizontales Scrollen. Nach dem Scrollen bis zur letzten Zeile
bleiben die Summe von 310 ohne Zuordnung und beide Aktionen sichtbar.
Der Verlauf zeigt sechs Vorgänge ohne Paketmanifest. Die Prüfung umfasst
auch den Abgleich, die Kopie und das erneute Öffnen der Rechnung.

Windows mit 125 Prozent Basisskalierung. Qt meldete 1.0, 1.25 und 1.5.
Sichtprüfung unter .tmp/shipping für altfall-rest-light_gold-960-1.0.png,
legacy-labels-light_gold-960-1.0.png, altfall-rest-dark_gold-1180-1.5.png
und legacy-labels-dark_gold-960-1.5.png. Die Screenshots tragen jetzt
Thema, Breite und Skalierung im Namen.

```powershell
$env:QT_SCALE_FACTOR="0.8"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_review.py -k 't15_review_from_history' --tb=short -x
$env:QT_SCALE_FACTOR="1"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_review.py -k 't15_review_from_history' --tb=short -x
$env:QT_SCALE_FACTOR="1.2"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_review.py -k 't15_review_from_history' --tb=short -x
```

Ruff bestanden. CodeScene für test_shipping_review vor der Änderung 10.
Nach Wiederverwendung der gemeinsamen Darstellungsfixture erneut 10,
Review ohne Befunde und Safeguard für die geänderte Datei bestanden.
Die Beobachtung durch eine Testperson bleibt offen.


### T07, T13 und T14 · Auswahl und Scrollposition bei neuen Sendungen

test_t13_refresh_preserves_list_position fügt bei 20 Treffern eine
neuere Sendung ein. Vor der Korrektur sprang die oberste sichtbare
Zeile bei der Artikelsuche von demo-12 auf demo-14. Bei der Suche nach
unzugeordneten Codes wechselte die Auswahl von demo-10 zu demo-11.
Der Verlauf stellt jetzt beide Zeilen anhand der Sendungs-ID und bei
Pakettreffern zusätzlich anhand der Paketnummer wieder her. Beide
Varianten bestanden mit unverändertem Suchbegriff, korrekten Details
und ohne Druckjob.

96 Qt-Tests und zusätzlich je acht Wiederholungen bei 100, 125 und
150 Prozent bestanden. Windows mit 125 Prozent Basisskalierung.
Sichtprüfung .tmp/shipping/timeline-light_gold-960-1.5.png und
.tmp/shipping/timeline-dark_gold-1180-1.0.png. Beide Bergklang-Treffer,
Auswahl, Quellen und Aktionen sichtbar.

```powershell
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_timeline.py tests/ui/test_plc_evidence_dialog.py tests/ui/test_shipping_workspace.py tests/ui/test_shipping_review.py tests/ui/test_shipping_dispatch.py --tb=short -x
$env:QT_SCALE_FACTOR="0.8"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_timeline.py tests/ui/test_shipping_workspace.py -k 'refresh_preserves_list_position or t14_history_keyboard or t07_unassigned or t14_scanner_reopen' --tb=short -x
$env:QT_SCALE_FACTOR="1"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_timeline.py tests/ui/test_shipping_workspace.py -k 'refresh_preserves_list_position or t14_history_keyboard or t07_unassigned or t14_scanner_reopen' --tb=short -x
$env:QT_SCALE_FACTOR="1.2"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_timeline.py tests/ui/test_shipping_workspace.py -k 'refresh_preserves_list_position or t14_history_keyboard or t07_unassigned or t14_scanner_reopen' --tb=short -x
```

Ruff und gezieltes mypy bestanden. CodeScene erfasste evidence_search,
plc_evidence_dialog und test_shipping_timeline. Nach Korrektur der neuen
Komplexitätsbefunde wieder die Ausgangswerte 10, 9.05 und 10.
Safeguard für alle drei bestanden. Die Bedienbeobachtung bleibt offen.


### T09 · Zeitumstellung und getrennte XML-Zeitbezüge

test_t09_dst_fallback_preserves_xml_order reproduzierte zunächst die
falsche Reihenfolge ZUS vor ANA. Die XML-Annahme am 25.10.2026 um
02:55:00+02:00 liegt zehn Minuten vor der Zustellung um 02:05:00+01:00.
Nach der Korrektur stehen beide Ereignisse in zeitlicher Reihenfolge
mit unveränderten Quellwerten. test_t09_dst_fallback_in_history prüft
die Kennzeichnung CEST und CET. Bei gemischten Quellen prüft
test_t09_mixed_time_sources_and_later_exception die getrennten Gruppen
mit und ohne Zeitzone. T09 bestanden.

250 Fachtests einschließlich PostgreSQL 16 und 322 Qt-Tests bestanden.
Testcontainer entfernt. Nach Anpassung der Gruppenüberschriften
27 betroffene Qt-Tests und je 13 Wiederholungen bei 100, 125 und
150 Prozent bestanden. Windows mit 125 Prozent Basisskalierung.
Sichtprüfung .tmp/shipping/timeline-dark_gold-960-1.5.png und
timeline-light_gold-1180-1.0.png mit Gruppen, Zeitangaben und Quellen.

```powershell
$env:XW_SHIPPING_TEST_PORT="$testPort"
.venv/Scripts/python -m pytest -q (rg --files tests/unit | rg 'test_(plc|packing_list|repositories|inventory_start_workflow|start_run_history|shipping_evidence|post_tracking)') --tb=short tests/unit/test_shipping_releases.py tests/unit/test_shipping_postgres.py tests/unit/test_shipping_print.py tests/unit/test_shipping_adjustments.py tests/unit/test_shipping_plan.py tests/unit/test_shipping_countries.py
.venv/Scripts/python -m pytest -q tests/ui/test_rechnungen_view_smoke.py tests/ui/test_plc_label_dialog_feedback.py tests/ui/test_plc_evidence_dialog.py tests/ui/test_shipping_workspace.py tests/ui/test_tagesgeschaeft_lieferkorrektur_badges.py tests/ui/test_shipping_dispatch.py --tb=short tests/ui/test_shipping_timeline.py tests/ui/test_shipping_keyboard.py tests/ui/test_packing_actions.py tests/ui/test_shipping_review.py -x
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_timeline.py tests/ui/test_plc_evidence_dialog.py tests/ui/test_shipping_workspace.py -k 't09 or t07 or t13 or t14_history_keyboard or t14_scanner or evidence_dialog' --tb=short -x
$env:QT_SCALE_FACTOR="0.8"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_timeline.py tests/ui/test_shipping_workspace.py -k 't09 or t14_history_keyboard or t13_rest_after_sku' --tb=short -x
$env:QT_SCALE_FACTOR="1"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_timeline.py tests/ui/test_shipping_workspace.py -k 't09 or t14_history_keyboard or t13_rest_after_sku' --tb=short -x
$env:QT_SCALE_FACTOR="1.2"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_timeline.py tests/ui/test_shipping_workspace.py -k 't09 or t14_history_keyboard or t13_rest_after_sku' --tb=short -x
```

Ruff und gezieltes mypy bestanden. CodeScene erfasste post_tracking,
plc_shipment, parcel_details, test_shipping_evidence und
test_shipping_timeline. Nach Aufteilung der Paketdetails stieg deren
Bewertung von 9.66 auf 10. Übrige Werte unverändert. Safeguard für alle
fünf bestanden. Die Beobachtung durch eine Testperson bleibt offen.


### T05 · Druckhinweis während der Bearbeitung im Labelschritt

test_t05_changed_weight_while_checking_printed_list reproduzierte
einen veralteten Hinweis nach Änderung des Bruttogewichts während der
Hintergrundabfrage. Für ein und zwei Pakete wurde die erste Antwort
gezielt verzögert. Nach der Korrektur erscheint beim Ändern sofort
„Packliste wird geprüft …“, anschließend „Packliste veraltet“. Beim
Zurücksetzen erscheint wieder die eingereihte Version. Eine geänderte
Referenz löst erneut die Prüfung aus. Zurück zum Packen beendet die
Prüfung. Genau ein Listenjob und keine Sendung. T05 bestanden.

142 Qt-Tests bestanden. Nach Anpassung des Rückwegs weitere 31 gezielte
Prüfungen bestanden. 24 Wiederholungen mit zusätzlicher Screenshotaufnahme
in .tmp/shipping/test_print_status.py, je acht bei 100, 125 und 150 Prozent.
Windows mit 125 Prozent Basisskalierung. Sichtprüfung unter .tmp/shipping
für outdated-2-light_gold-960-1.0.png und queued-1-dark_gold-1180-1.5.png.
Druckhinweis und Aktionen sichtbar.

```powershell
.venv/Scripts/python -m pytest -q tests/ui/test_plc_label_dialog_feedback.py tests/ui/test_shipping_workspace.py tests/ui/test_shipping_dispatch.py tests/ui/test_shipping_keyboard.py tests/ui/test_packing_actions.py tests/ui/test_shipping_review.py tests/ui/test_shipping_timeline.py --tb=short -x
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_workspace.py tests/ui/test_shipping_dispatch.py tests/ui/test_shipping_keyboard.py -k 't05 or t02 or t08 or t13_switch or t14_dispatch or t03 or t06_reopen or t12 or t10_authorized' --tb=short -x
$env:QT_SCALE_FACTOR="0.8"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_workspace.py -k t05_changed_weight --tb=short -x
$env:QT_SCALE_FACTOR="1"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_workspace.py -k t05_changed_weight --tb=short -x
$env:QT_SCALE_FACTOR="1.2"
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_workspace.py -k t05_changed_weight --tb=short -x
```

Die letzte Befehlsgruppe wiederholt den Test ohne die lokale
Screenshot-Erweiterung. Ruff und gezieltes mypy bestanden. CodeScene
erfasste shipping_workspace, plc_label_dialog, test_shipping_dispatch
und test_shipping_workspace. Nach Wiederverwendung des verzögerten
Testaufrufs lagen alle vier Bewertungen wieder auf dem Ausgangswert.
Safeguard bestanden. Die Bedienbeobachtung bleibt offen.


### T11 und T14 · Lange Artikeltitel im Packdialog

Die frühere Meldungsbox erreichte mit dem synthetischen Titel bei
150 Prozent 500 × 789 logische Pixel ohne Scrollbereich. Die neue
Detailansicht ist 680 × 420 groß. test_t14_article_details öffnet sie
mit Strg+I aus der Mengenzelle, blättert bis zum Titelende und prüft
den vollständigen Text samt Zeilen-ID und Quelle. Escape lässt Gewicht
und Entwurf unverändert. test_t11_long_names_and_missing_weight prüft
die separate Gewichtskorrektur mit Eingabeattrappe.

97 Qt-Tests und je neun Wiederholungen bei 100, 125 und 150 Prozent
bestanden. Windows mit 125 Prozent Basisskalierung. Sichtprüfung unter
.tmp/shipping für article-light_gold-960-1.5.png und
article-dark_gold-1180-1.0.png. Titelende, Mengen, Quelle und Aktionen
sichtbar. Kein Druckauftrag.

```powershell
.venv/Scripts/python -m pytest -q tests/ui/test_packing_actions.py tests/ui/test_shipping_workspace.py tests/ui/test_shipping_keyboard.py tests/ui/test_shipping_dispatch.py tests/ui/test_plc_label_dialog_feedback.py --tb=short -x
$env:QT_SCALE_FACTOR="0.8"
.venv/Scripts/python -m pytest -q tests/ui/test_packing_actions.py tests/ui/test_shipping_keyboard.py tests/ui/test_shipping_workspace.py -k 't14_article_details or t14_pack_keyboard or t11_long_names' --tb=short -x
$env:QT_SCALE_FACTOR="1"
.venv/Scripts/python -m pytest -q tests/ui/test_packing_actions.py tests/ui/test_shipping_keyboard.py tests/ui/test_shipping_workspace.py -k 't14_article_details or t14_pack_keyboard or t11_long_names' --tb=short -x
$env:QT_SCALE_FACTOR="1.2"
.venv/Scripts/python -m pytest -q tests/ui/test_packing_actions.py tests/ui/test_shipping_keyboard.py tests/ui/test_shipping_workspace.py -k 't14_article_details or t14_pack_keyboard or t11_long_names' --tb=short -x
```

Ruff und gezieltes mypy bestanden. CodeScene erfasste packing_actions,
test_shipping_workspace und test_packing_actions. Ausgangswerte 10,
9.68 und 10 im Review bestätigt. Safeguard für alle drei bestanden.
Die Bedienbeobachtung durch eine Testperson bleibt offen.


### T06 · Bearbeitung während der Ausgabe

test_t06_edit_during_output reproduzierte eine weiterhin aktivierte
Mengentabelle während des Listenauftrags und der PLC-Einreichung.
Die korrigierte Oberfläche sperrt Bearbeitung und Reiterwechsel während
Vorschau, PDF-Speicherung, Druck, Einreichung und Nachbereitung. Die fünf
Varianten prüfen mit verzögerten Antworten F2, Strg+Z, Strg+F, Gewichte
und Aktionen. Die Menge bleibt zehn. Die Oberfläche wird nach Abschluss
wieder bedienbar. Vorschau und Speichern erzeugen keinen Druckauftrag.
Listenauftrag und simuliertes Label erzeugen je einen Auftrag. Nur der
Labelweg rechnet zehn Stück an. T06 bestanden.

333 Qt-Tests bestanden. Zusätzlich je acht Prüfungen bei 100, 125 und
150 Prozent mit der lokalen Screenshot-Erweiterung
.tmp/shipping/test_write_screen.py für Listenauftrag und Label.
Windows mit 125 Prozent Basisskalierung. Sichtprüfung unter .tmp/shipping
für busy-label-light_gold-960-1.0.png und busy-print-dark_gold-1180-1.5.png.
Der laufende Vorgang ist unterhalb der gesperrten Eingaben lesbar.

```powershell
.venv/Scripts/python -m pytest -q tests/ui/test_rechnungen_view_smoke.py tests/ui/test_plc_label_dialog_feedback.py tests/ui/test_plc_evidence_dialog.py tests/ui/test_shipping_workspace.py tests/ui/test_tagesgeschaeft_lieferkorrektur_badges.py tests/ui/test_shipping_dispatch.py --tb=short tests/ui/test_shipping_timeline.py tests/ui/test_shipping_keyboard.py tests/ui/test_packing_actions.py tests/ui/test_shipping_review.py -x
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_workspace.py -k t06_edit_during_output --tb=short
```

Ruff und gezieltes mypy bestanden. CodeScene erfasste plc_label_dialog,
shipping_workspace und test_shipping_workspace mit unveränderten
Bewertungen 2.02, 9.24 und 9.68. Safeguard bestanden. Die bestehenden
Komplexitätsbefunde im PLC-Dialog bleiben sichtbar. Die Beobachtung
durch eine Testperson bleibt offen.


### T02 und T10 · Geänderte Bestellposition bei gleicher Zeilen-ID

test_t02_changed_position_needs_new_draft reproduzierte eine weiterhin
gültige Teilmengenbestätigung nach Änderung der SKU. Der gemeinsame
Positionsvergleich berücksichtigt jetzt auch Titel und Sondertitel.
Die drei Varianten setzen Bestätigung und Rückgängig-Verlauf zurück.
Die neue Aufteilung verwendet die erneut geladene Bestellmenge.
test_late_context_preserves_existing_draft bestätigt die Übernahme bei
unveränderter Bestellung.

test_changed_history_cannot_submit_stale_draft zeigte bei einer geänderten
Cache-Position zunächst eine gemeinsam genutzte Artikelliste. Mit einer
eigenen Arbeitskopie erkennt die Ausgabeprüfung die Änderung zuverlässig.
Bei verändertem Titel wurden Speichern, Druck und PLC-Einreichung gesperrt.
Keine Dokumentversion, kein Druckauftrag und keine Sendung.

337 Qt-Tests bestanden. Nach Anpassung des Fehlertexts erneut neun
gezielte Prüfungen bestanden.

```powershell
.venv/Scripts/python -m pytest -q tests/ui/test_rechnungen_view_smoke.py tests/ui/test_plc_label_dialog_feedback.py tests/ui/test_plc_evidence_dialog.py tests/ui/test_shipping_workspace.py tests/ui/test_tagesgeschaeft_lieferkorrektur_badges.py tests/ui/test_shipping_dispatch.py --tb=short tests/ui/test_shipping_timeline.py tests/ui/test_shipping_keyboard.py tests/ui/test_packing_actions.py tests/ui/test_shipping_review.py -x
.venv/Scripts/python -m pytest -q tests/ui/test_packing_actions.py tests/ui/test_shipping_review.py -k 'changed_position or changed_history or late_context' --tb=short -x
```

Ruff und gezieltes mypy bestanden. CodeScene erfasste packing_draft,
shipping_context, shipping_release, test_packing_actions und
test_shipping_review. Nach Auslagerung der Testvorbereitung wieder die
Ausgangswerte 10, 9.09, 10, 10 und 10. Safeguard für alle fünf bestanden.
Die Bedienbeobachtung durch eine Testperson bleibt offen.


### T05 und T06 · Dokumentidentität in der Druckwarteschlange

test_t05_queue_rejects_mixed_document_identity reproduzierte für
Erst- und Nachdruck die Annahme einer fremden PDF mit passender
Dateiprüfsumme und falscher Dokument-ID. Der gemeinsame Datensatz
wird jetzt vor der Auftragserstellung und vor der Wiederverwendung
einer vorhandenen Job-ID geprüft. Fremde PDF, falsche Version und
abweichender Archivname wurden abgewiesen. Keine Druckanforderung
und keine neue Sperre. Das gültige Original ließ sich einreihen.
Die identische Kopie am gleichen relativen Pfad auf dem zweiten
Arbeitsplatz blieb im PostgreSQL-Test verwendbar.

252 Fachtests einschließlich PostgreSQL 16 und 68 gezielte Qt-Tests
bestanden. Testcontainer entfernt. Ruff und gezieltes mypy bestanden.
CodeScene erfasste shipping_ledger und test_shipping_print. Baseline
und Review 9.38 und 10. Safeguard für beide bestanden.
Die Bedienbeobachtung durch eine Testperson bleibt offen.

```powershell
$env:XW_SHIPPING_TEST_PORT="$testPort"
.venv/Scripts/python -m pytest -q (rg --files tests/unit | rg 'test_(plc|packing_list|repositories|inventory_start_workflow|start_run_history|shipping_evidence|post_tracking)') --tb=short tests/unit/test_shipping_releases.py tests/unit/test_shipping_postgres.py tests/unit/test_shipping_print.py tests/unit/test_shipping_adjustments.py tests/unit/test_shipping_plan.py tests/unit/test_shipping_countries.py
.venv/Scripts/python -m pytest -q tests/ui/test_rechnungen_view_smoke.py tests/ui/test_plc_label_dialog_feedback.py tests/ui/test_plc_evidence_dialog.py tests/ui/test_shipping_workspace.py tests/ui/test_tagesgeschaeft_lieferkorrektur_badges.py tests/ui/test_shipping_dispatch.py --tb=short tests/ui/test_shipping_timeline.py tests/ui/test_shipping_keyboard.py tests/ui/test_packing_actions.py tests/ui/test_shipping_review.py -k 't01 or t02 or t03 or t05 or t06 or t08 or t10 or t12 or reprint or packlist or packing_list or archived or packing_lists' -x
```


### T08 · Mandantentrennung bei Druckbestätigung

test_t08_foreign_tenant_print_confirmation reproduzierte in PostgreSQL
vier fehlerhafte Bestätigungen durch einen fremden Mandanten. Geprüft
wurden TEST und LIVE jeweils vor und nach Rückgabe der Auftrags-ID.
Der gemeinsame Dokumentstatus prüft vor der Änderung den Mandanten
anhand von Rechnungs-ID, Betriebsmodus und gespeichertem Kontext.
Der fremde Aufruf lässt Auftrags-ID und Bestätigungszeit unverändert.
Der berechtigte Aufruf bestätigt den Druck. Die frühe Bestätigung
des eigenen Auftrags in test_t06_early_print_confirmation besteht ebenfalls.

256 Fachtests einschließlich PostgreSQL 16 und 39 Qt-Tests bestanden.
Testcontainer entfernt. Ruff und gezieltes mypy bestanden. CodeScene
erfasste shipping_ledger, service im PLC-Modul und test_shipping_postgres
mit unveränderten Werten 9.38, 8.63 und 10. Safeguard für alle drei
bestanden. Die Bedienbeobachtung durch eine Testperson bleibt offen.

```powershell
$env:XW_SHIPPING_TEST_PORT="$testPort"
.venv/Scripts/python -m pytest -q (rg --files tests/unit | rg 'test_(plc|packing_list|repositories|inventory_start_workflow|start_run_history|shipping_evidence|post_tracking)') --tb=short tests/unit/test_shipping_releases.py tests/unit/test_shipping_postgres.py tests/unit/test_shipping_print.py tests/unit/test_shipping_adjustments.py tests/unit/test_shipping_plan.py tests/unit/test_shipping_countries.py
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_timeline.py tests/ui/test_shipping_dispatch.py tests/ui/test_plc_label_dialog_feedback.py tests/ui/test_shipping_workspace.py -k 't06 or t08 or t09 or t13 or print' --tb=short -x
```


### T13 · Reiterwechsel während einer Korrektur

test_t13_reversal_blocks_rest_entry reproduzierte den Wechsel zum
Packen während einer noch laufenden Gegenbuchung. Bei verzögerter
Antwort bleiben jetzt „Rest packen“, der Reiterwechsel und die Ausgabe
gesperrt. Nach Abschluss ist die Gegenbuchung sichtbar. Der Packreiter
bleibt bis zum erneuten Öffnen der Rechnung gesperrt. Die zwei bereits
vorhandenen synthetischen Druckaufträge blieben unverändert.

106 Qt-Tests und nach Auslagerung der Codetausch-Bestätigung und
gemeinsamen Testvorbereitung weitere 32 gezielte Prüfungen bestanden.
Nach Ergänzung des Speicherhinweises erneut zwölf Kombinationen mit
der lokalen Screenshot-Erweiterung .tmp/shipping/test_reversal_screen.py.
Windows 125 Prozent Basisskalierung, Qt 1.0, 1.25 und 1.5, beide Themen,
960 × 600 und 1180 × 680. Sichtprüfung unter .tmp/shipping für
correction-busy-light_gold-960-1.5.png und
correction-complete-dark_gold-1180-1.0.png. Der Hinweis erscheint im
Kopf und verschwindet nach Abschluss.

```powershell
.venv/Scripts/python -m pytest -q tests/ui/test_plc_evidence_dialog.py tests/ui/test_shipping_timeline.py tests/ui/test_shipping_review.py tests/ui/test_shipping_workspace.py tests/ui/test_shipping_dispatch.py --tb=short -x
.venv/Scripts/python -m pytest -q tests/ui/test_plc_evidence_dialog.py tests/ui/test_shipping_timeline.py tests/ui/test_shipping_review.py tests/ui/test_shipping_workspace.py tests/ui/test_shipping_dispatch.py -k 't13_reversal or t07 or t10 or t15 or t06_reopen or t06_reconcile or t14_scanner or reverse_allocation or t09_t13 or rest_after_sku' --tb=short -x
```

Ruff und gezieltes mypy bestanden. CodeScene erfasste plc_evidence_dialog,
shipping_remainder, shipping_workspace, allocation_correction,
test_shipping_review und test_shipping_timeline. Nach den Auslagerungen
wieder die Ausgangswerte 9.05, 10, 9.24, 10, 10 und 10.
Safeguard für alle sechs bestanden. Die Bedienbeobachtung bleibt offen.


### T10 · Artikelabgleich während der Speicherung

test_t10_save_correction_keeps_selected_line reproduzierte aktive
Eingaben bei verzögertem Speichern und den Sprung von Zeile 3 auf
Zeile 1. Der Dialog sperrt jetzt Tabelle, Dateiauswahl, Aktionen
und Schließen bis zum Abschluss. Die korrigierte Zeile bleibt
ausgewählt. Der Grund steht im Verlauf der Dokumentstelle. DEMO-91
zeigt weiterhin 100 bestellt, 50 Basis, 5 Gratis und 50 ohne Zuordnung.
Keine Freigabe, Anrechnung oder Druckausgabe.

Die erste Prüfung des Altfalls zeigte eine zu niedrige Summenanzeige
nach dem einzeiligen Speicherhinweis. Beide Zustände verwenden jetzt
zwei Zeilen. 116 Qt-Tests und je neun Darstellungsprüfungen bei 100,
125 und 150 Prozent bestanden. Nach Anpassung von „Schließen“ erneut
25 Qt-Tests und zwölf Darstellungsprüfungen bestanden. Windows mit
125 Prozent Basisskalierung. Lokale Screenshot-Erweiterung
.tmp/shipping/test_review_save.py. Sichtprüfung unter .tmp/shipping für
review-saving-light_gold-960-1.5.png und review-corrected-light_gold-960-1.5.png.

```powershell
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_review.py tests/ui/test_shipping_keyboard.py tests/ui/test_shipping_dispatch.py tests/ui/test_shipping_workspace.py tests/ui/test_shipping_timeline.py --tb=short -x
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_review.py tests/ui/test_shipping_keyboard.py tests/ui/test_shipping_workspace.py tests/ui/test_shipping_dispatch.py -k 't10 or t15 or t14_review' --tb=short -x
```

Ruff und gezieltes mypy bestanden. CodeScene erfasste article_review
und test_shipping_review. Nach Auslagerung der Aktionsfreigabe wieder
die Ausgangswerte 8.81 und 10. Safeguard für beide bestanden.
Die Bedienbeobachtung durch eine Testperson bleibt offen.


### T10 · Geänderte Seitenaufteilung einer Lieferung

test_t10_revised_package_moves_to_another_page reproduzierte eine
erneute Erfassung ohne Korrekturgrund. Ein längerer Titel verschob
Paket 2 von Seite 1 rechts auf Seite 2 links. Die korrigierte Fassung
enthält drei statt vier Stück. Bei gleicher Lieferungs-ID, Paketnummer
und Auftragszeile wird jetzt ein Korrekturgrund verlangt. Beide
Dokumentstellen bleiben im Verlauf erhalten. In der Summe zählen
drei Stück in Paket 2 plus zwei in Paket 1. Keine Doppelzählung.

257 Fachtests einschließlich PostgreSQL 16 und 25 Qt-Tests bestanden.
Testcontainer entfernt. Ruff und gezieltes mypy bestanden. CodeScene
erfasste reconciliation und test_shipping_releases mit unveränderten
Werten 8.4 und 10. Safeguard für beide bestanden.
Die Bedienbeobachtung durch eine Testperson bleibt offen.

```powershell
$env:XW_SHIPPING_TEST_PORT="$testPort"
.venv/Scripts/python -m pytest -q (rg --files tests/unit | rg 'test_(plc|packing_list|repositories|inventory_start_workflow|start_run_history|shipping_evidence|post_tracking)') --tb=short tests/unit/test_shipping_releases.py tests/unit/test_shipping_postgres.py tests/unit/test_shipping_print.py tests/unit/test_shipping_adjustments.py tests/unit/test_shipping_plan.py tests/unit/test_shipping_countries.py
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_review.py tests/ui/test_shipping_workspace.py tests/ui/test_shipping_dispatch.py tests/ui/test_shipping_keyboard.py -k 't10 or t15 or t14_review' --tb=short -x
```


### T07 und T14 · Scanner, Paketfilter und Fokus

test_t14_scanner_reopen reproduzierte einen ausgeblendeten Scanner bei
offenem Paket. Qt fand die neu gebildete Paketkennung im Auswahlfeld
nicht. Die Zuordnung verwendet jetzt Sendungs-ID und Paketnummer direkt.
Bei Suche nach BK-01 erscheint nur das passende Paket. Nach einer Suche
ohne Treffer, Aktualisierung und Zurücksetzen sind beide Pakete wieder
erreichbar. Der Fokus bleibt nach Fremdcode und Doppelbelegung im
Eingabefeld. Der nächste Scan ersetzt die markierte Eingabe. Nach
Bestätigung von A wechselt der Fokus zu Paket 2. B wird per Enter
bestätigt. Ein erneuter identischer Scan ändert die Zuordnung nicht.

340 Qt-Tests bestanden. Zusätzlich je acht Darstellungsprüfungen für
100, 125 und 150 Prozent mit der lokalen Screenshot-Erweiterung
.tmp/shipping/test_scanner_screen.py. Windows 125 Prozent Basisskalierung.
Sichtprüfung unter .tmp/shipping für scanner-open-light_gold-960-1.0.png
und scanner-done-dark_gold-1180-1.5.png. Scanner und Paketinhalt
sichtbar. Nach Abschluss stehen die beiden bestätigten Codes im Verlauf.

```powershell
.venv/Scripts/python -m pytest -q tests/ui/test_rechnungen_view_smoke.py tests/ui/test_plc_label_dialog_feedback.py tests/ui/test_plc_evidence_dialog.py tests/ui/test_shipping_workspace.py tests/ui/test_tagesgeschaeft_lieferkorrektur_badges.py tests/ui/test_shipping_dispatch.py --tb=short tests/ui/test_shipping_timeline.py tests/ui/test_shipping_keyboard.py tests/ui/test_packing_actions.py tests/ui/test_shipping_review.py -x
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_workspace.py -k t14_scanner_reopen --tb=short
```

Ruff und gezieltes mypy bestanden. CodeScene erfasste plc_evidence_dialog,
test_shipping_workspace und allocation_correction. Nach Auslagerung der
Testschritte und der Suche nach dem Tauschpartner wieder die Ausgangswerte
9.05, 9.68 und 10. Safeguard für alle drei bestanden.
Die Bedienbeobachtung durch eine Testperson bleibt offen.

### T14 · Scanner bei Paketwechsel und Schließen des Verlaufs

Ein unbestätigter Barcode blieb beim Paketwechsel stehen. Der Scanner
leert die Eingabe jetzt bei geänderter Sendungs- oder Paket-ID. Der
Tastaturtest wechselt per Pfeiltaste von Paket 1 zu Paket 2 und über
die SKU-Suche zurück. Beide Wechsel leeren den Code vor der Bestätigung.
Ein verspätetes Worker-Signal griff im ersten Lauf nach 29 bestandenen
Tests auf eine bereits gelöschte Qt-Auswahl zu. Der Abschluss prüft
jetzt die Gültigkeit des Dialogs vor dem Zugriff.

```powershell
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_workspace.py tests/ui/test_plc_evidence_dialog.py tests/ui/test_shipping_timeline.py --tb=short -x
```

63 bestanden. Ruff und gezieltes mypy bestanden. CodeScene meldete
zunächst Größen- und Komplexitätsgrenzen. Nach Auslagerung der
Scannerauswahl und Testschritte erreichten plc_evidence_dialog,
test_shipping_workspace und test_plc_evidence_dialog wieder 9.05,
9.68 und 10. Das neue parcel_scanner erreichte 10. Safeguard 4/4
bestanden. Die Bedienbeobachtung durch eine Testperson bleibt offen.

### T13 und T14 · Artikelsuche bei gleicher SKU

test_t13_highlights_each_matching_article zeigte zunächst nur die
erste Fundstelle im Paket. Zwei getrennte Zeilen mit BK-01 sind jetzt
gleichzeitig markiert. Die Suche nach dem zweiten Titel markiert nur
dessen Treffer. Leeren entfernt die Markierungen. Fokus und sichtbarer
Zeitnachweis bleiben erhalten. Die Suche nach BK-01 mit anschließendem
Packen von vier Stück und die Tastaturbedienung des Verlaufs liefen mit.

```powershell
foreach ($scale in "0.8", "1", "1.2") {
    $env:QT_SCALE_FACTOR = $scale
    .venv/Scripts/python -m pytest -q tests/ui/test_shipping_keyboard.py tests/ui/test_shipping_timeline.py -k 'highlights_each or rest_after_sku or t14_history_keyboard' --tb=short -x
}
```

Je 12 bestanden bei gemessenen 100, 125 und 150 Prozent auf Windows
mit 125 Prozent Basisskalierung. Dark Gold und Light Gold bei 960 × 600
und 1180 × 680. Sichtprüfung unter .tmp/shipping für
sku-matches-light_gold-1180-1.0.png, sku-matches-dark_gold-960-1.25.png
und sku-matches-dark_gold-960-1.5.png. Zwei markierte SKUs, Code und
XML-Zeit sichtbar. Ruff und gezieltes mypy bestanden. CodeScene erfasste
plc_evidence_dialog (9.05), test_shipping_keyboard (10) und das neue
parcel_highlights (10). Safeguard 3/3 bestanden. Die Beobachtung durch
eine Testperson bleibt offen.

### T05 und T13 · Paketwechsel während der Originalprüfung

test_t13_stale_original_after_parcel_switch hielt die PDF-Prüfung an.
Beim Wechsel per Suche auf AM-02 öffnete die alte Antwort zunächst das
PDF der vorherigen Sendung. Der Verlauf prüft vor der Übergabe an den
PDF-Betrachter jetzt Sichtbarkeit, Dokumentauswahl und Paket. Bei Wechsel
der Sendung, Wechsel innerhalb desselben PDF und Schließen des Dialogs
blieb der Aufruf aus. Ein neuer Klick öffnete das richtige Original.

```powershell
.venv/Scripts/python -m pytest -q tests/ui/test_plc_evidence_dialog.py tests/ui/test_shipping_timeline.py --tb=short -x
.venv/Scripts/python -m pytest -q tests/ui/test_rechnungen_view_smoke.py tests/ui/test_shipping_workspace.py tests/ui/test_shipping_keyboard.py -k 't01 or t05 or t13 or t14' --tb=short -x
```

33 und 32 bestanden. Ruff und gezieltes mypy bestanden. CodeScene erfasste
plc_evidence_dialog (9.05) und test_plc_evidence_dialog (10) vor und nach
der Änderung. Safeguard 2/2 bestanden. Die Beobachtung durch eine
Testperson bleibt offen.

### T10 · Korrektur während einer Freigabe

test_t10_correction_invalidates_other_workstation_approval reproduzierte
eine noch verwendbare Freigabe nach einer Korrektur am zweiten PC.
Zwei unabhängige SQLite-Verbindungen nutzten dieselbe Testdatenbank.
Nach der Korrektur von vier auf drei Stück verwirft die Reservierung
die alte Freigabe. Die alte Ansicht kann keine weitere Freigabe erteilen.
Erst nach erneutem Lesen und neuer Begründung gelang die Reservierung.
Bis dahin keine Sendung, Anrechnung oder Druckaufträge. Die ursprüngliche
Zuordnung bleibt im Protokoll. test_t10_conflicting_state_blocks_release
prüft die veraltete Ansicht zusätzlich am Qt-Dialog.

```powershell
.venv/Scripts/python -m pytest -q tests/unit/test_shipping_releases.py tests/unit/test_shipping_postgres.py tests/unit/test_shipping_evidence.py tests/ui/test_shipping_review.py --tb=short -x
```

97 bestanden einschließlich PostgreSQL 16 im lokalen Testcontainer mit
XW_SHIPPING_TEST_PORT. Container entfernt. Ruff und gezieltes mypy
bestanden. CodeScene erfasste reconciliation (8.4), release_guard (10),
test_shipping_releases (10) und test_shipping_review (10). Nach Rücknahme
des zusätzlichen Methodenarguments wieder Ausgangswerte. Safeguard 4/4
bestanden. Die Beobachtung durch eine Testperson bleibt offen.

### T10 · Gemeinsamer Abgleich ohne lokale Packliste

test_t10_remote_review_without_local_pdf zeigte bei DEMO-91 zunächst
100 vorbefüllte Stück trotz gespeichertem Abgleich mit 50 Basis und
5 Gratis. Die direkte Reservierung war ebenfalls möglich. Jetzt bleiben
Vorbelegung und Reservierung gesperrt. Der Abgleich zeigt weiterhin 50
ohne Zuordnung. Kein Versand, Druck oder Fortschritt. Bei übereinstimmendem
Manifest erlaubt test_t10_confirmed_manifest_allows_only_the_actual_remainder
nach vier Stück genau sechs weitere. Eine widersprüchliche Korrektur sperrt
beide Wege bis zur Klärung.

```powershell
.venv/Scripts/python -m pytest -q tests/unit/test_shipping_releases.py tests/unit/test_shipping_postgres.py tests/unit/test_shipping_evidence.py --tb=short -x
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_review.py tests/ui/test_shipping_dispatch.py --tb=short -x
.venv/Scripts/python -m pytest -q tests/unit/test_shipping_releases.py tests/ui/test_shipping_review.py tests/ui/test_shipping_dispatch.py tests/unit/test_shipping_evidence.py --tb=short -x
```

Der erste kombinierte Lauf brach bei der Speicherbereinigung in einem
BackgroundWorker mit einem Windows-Zugriffsfehler ab. Ursache ungeklärt.
Die getrennten Läufe bestanden mit 72 Fachtests einschließlich PostgreSQL
16 und 47 Qt-Tests. Der identische kombinierte Wiederholungslauf bestand
mit 102 Tests. Lokaler PostgreSQL-Testcontainer entfernt. Ruff und gezieltes
mypy bestanden. CodeScene erfasste plc_shipment (8.84), reconciliation
(8.4), release_guard (10), test_shipping_review (10) und
test_shipping_releases (10). Safeguard 5/5 bestanden. Die Beobachtung
durch eine Testperson bleibt offen.

### T13 · Schließen während laufender Leseabfragen

test_t13_close_during_pending_reads hielt Bestell- und Archivabfrage an.
Nach Schließen des Fensters zeigte der Verlauf zunächst noch eine Warnung
und die Bestellabfrage änderte den Status. Die Lesevorgänge werden beim
Schließen jetzt abgebrochen. Der Test bestätigt den unveränderten Status
und das Ausbleiben der Warnung.

```powershell
.venv/Scripts/python -m pytest -q tests/ui/test_plc_evidence_dialog.py tests/ui/test_shipping_review.py tests/ui/test_shipping_dispatch.py --tb=short -x -o faulthandler_timeout=35
.venv/Scripts/python -m pytest -q tests/unit/test_shipping_releases.py tests/ui/test_shipping_review.py tests/ui/test_shipping_dispatch.py tests/unit/test_shipping_evidence.py --tb=short -x -o faulthandler_timeout=35
```

54 Qt-Tests und 102 kombinierte Tests bestanden. Beim lokalen Versuch mit
zusätzlicher Beobachtung der Objektfreigabe blieb ein T15-Lauf nach dem
ersten Screenshot stehen und wurde beendet. Die vier T15-Varianten liefen
anschließend regulär und mit Beobachtung erfolgreich. Der frühere
Windows-Zugriffsfehler trat erneut nicht auf. Die Ursache bleibt ungeklärt.
Ruff und gezieltes mypy bestanden. CodeScene erfasste shipping_workspace
(9.24) und test_plc_evidence_dialog (10). Safeguard 2/2 bestanden.

### T13 und T15 · Bedienablauf und lokaler Bestellabgleich

Der lokale Wix-Cache wurde mit SQLite mode=ro und query_only gelesen.
Zwei Einträge derselben ID enthielten dieselben 22 Zeilen mit 590 Stück
und Status erfüllt. Die drei lokalen Packlisten wurden separat lesend
ausgewertet. Die 18 Artikelzeilen wurden je A6-Hälfte anhand der
vollständigen SKU und der Zeilenlage mit den Mengen verglichen. Die
Abschnitte ergaben 80 + 8, 70 + 7 und 130 + 13 Stück (Basis + Gratis).
Alle 15 zugeordneten SKUs stimmen in der Basismenge mit der Bestellung
überein. Für sieben Zeilen mit 310 Stück fehlt die Paketzuordnung.

Für die Qt-Prüfung wurden ausschließlich die synthetischen Fälle genutzt.
Der Praxistest prüft beim Betätigen von „Rest packen“ jetzt auch die Suche,
den einzelnen Treffer, Paket 1, die Annahmezeit und den XML-Nachweis.
Der automatisierte Tastaturtest nutzt dieselbe Prüfung. Vier Stück im
Entwurf, zwei Rest, keine Änderung der Anrechnung. T15 zeigte 310 Stück
in sieben Zeilen ohne Zuordnung.

```powershell
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_timeline.py tests/ui/test_shipping_review.py -k 'rest_after_sku or t15_review_from_history' --tb=short -x
```

Acht bestanden bei 125 Prozent in beiden Themen und Dialoggrößen.
Ruff und CodeScene bestanden. shipping_practice und test_shipping_timeline
je 10 vor und nach der Änderung, Safeguard 2/2. Die mündliche Zuordnung
durch eine Testperson bleibt offen.

### T15 · Widersprüchliche Wix-Cache-Einträge

test_t15_conflicting_wix_aliases zeigte zunächst zehn vorbefüllte Stück,
obwohl derselbe Auftrag unter seiner ID als erfüllt gespeichert war.
Die PLC-Abfrage vergleicht jetzt die vorhandenen Cache-Einträge für
Bestellnummer und ID innerhalb desselben Site- und Kontokontexts.
Abweichungen bei Status, Menge oder ID sperren Vorbelegung, Druck,
Einreichung und Freigabe. Der Vergleich umfasst den gesamten gespeicherten
Auftrag. Identische Einträge bleiben einmalig nutzbar. Keine Netzabfrage
im Konfliktfall.

```powershell
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_review.py tests/unit/test_wix_order_cache.py tests/unit/test_wix_orders_client.py --tb=short -x
```

85 bestanden. Ruff und gezieltes mypy bestanden. CodeScene erfasste
order_cache (7.86), client (1.95) und test_shipping_review (10).
Ausgangswerte erhalten, bestehende Komplexitätsbefunde in den Wix-Modulen.
Safeguard 3/3 bestanden. Die Bedienbeobachtung bleibt offen.

### T15 · Cache-Frist und Konflikte

Bei abgelaufenen Cache-Einträgen erreichte der erste Test die Attrappe für
den Wix-Abruf. Die Konfliktprüfung berücksichtigt nun vor dem Abruf auch
abgelaufene Einträge. Deren Mengen dienen ausschließlich dem Vergleich.
Bei widersprüchlichem Status, Mengen oder IDs bleibt der Versand gesperrt.

```powershell
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_review.py tests/unit/test_wix_order_cache.py tests/unit/test_wix_orders_client.py --tb=short -x
.venv/Scripts/python -m pytest -q tests/ui/test_shipping_review.py -k conflicting_wix_aliases --tb=short -x
```

88 bestanden. Nach Zusammenfassung der Testparameter erneut alle sechs
Konfliktvarianten bestanden. Ruff und gezieltes mypy bestanden. CodeScene
erfasste order_cache (7.86), client (1.95), test_shipping_review (10).
Safeguard 3/3 bestanden. Die Bedienbeobachtung bleibt offen.

### Abschließender gemeinsamer Regressionstest

Am Stand 22a02f09 wurden die drei Testgruppen aus dem Abschnitt
„Nachweis im aktuellen Stand“ erneut ausgeführt. Die Testdaten waren
synthetisch. Der lokale PostgreSQL-16-Testcontainer wurde entfernt.

```powershell
$env:XW_SHIPPING_TEST_PORT="$testPort"
.venv/Scripts/python -m pytest -q (rg --files tests/unit | rg 'test_(plc|packing_list|repositories|inventory_start_workflow|start_run_history|shipping_evidence|post_tracking)') --tb=short tests/unit/test_shipping_releases.py tests/unit/test_shipping_postgres.py tests/unit/test_shipping_print.py tests/unit/test_shipping_adjustments.py tests/unit/test_shipping_plan.py tests/unit/test_shipping_countries.py -x
.venv/Scripts/python -m pytest -q tests/ui/test_rechnungen_view_smoke.py tests/ui/test_plc_label_dialog_feedback.py tests/ui/test_plc_evidence_dialog.py tests/ui/test_shipping_workspace.py tests/ui/test_tagesgeschaeft_lieferkorrektur_badges.py tests/ui/test_shipping_dispatch.py --tb=short tests/ui/test_shipping_timeline.py tests/ui/test_shipping_keyboard.py tests/ui/test_packing_actions.py tests/ui/test_shipping_review.py -x -o faulthandler_timeout=45
.venv/Scripts/python -m pytest -q tests/unit/test_invoice_processing_count.py tests/unit/test_invoice_processing_fullflow.py tests/unit/test_invoice_processing_service.py tests/unit/test_print_queue.py tests/unit/test_rechnungen_product_print.py tests/ui/test_plc_statistics_dialog.py tests/ui/test_rechnungen_download_links.py tests/ui/test_rechnungen_search.py tests/integration/test_rechnungen_rapid_switch.py --tb=short -x
```

259 Fachtests einschließlich PostgreSQL, 356 native Qt-Tests und 185
weitere Regressionstests bestanden. Die drei Läufe decken T01 bis T15
und die angrenzenden Bestandsfunktionen ab. Der zuvor beobachtete
Windows-Zugriffsfehler trat nicht erneut auf. Die Ursache bleibt offen.
Die mündliche Zuordnung durch eine Testperson steht weiterhin aus.

### T09 und T13 · Zeitquelle beim Wechsel zum Packen

Die native Aufnahme vor dem Wechsel zeigte die XML-Quelle bei der
Zustellung, bei der Post-Annahme erst in der Ereignisliste. Jetzt steht
XML direkt bei jeder belegten Annahme, Auslandsannahme und Zustellung.
Der Test prüft die Quelle neben der Zeit und zusätzlich den Dateinachweis.

```powershell
.venv/Scripts/python -m pytest -q tests/ui/test_plc_evidence_dialog.py tests/ui/test_shipping_timeline.py --tb=short -x
foreach ($scale in "0.8","1","1.2") {
  $env:QT_SCALE_FACTOR=$scale
  .venv/Scripts/python -m pytest -q .tmp/shipping/test_followup_screen.py --tb=short -x
}
```

34 bestanden. Der lokale Screenshot-Test verwendet den bestehenden
test_t13_rest_after_sku_search und erfasst zusätzlich den Suchtreffer.
Je vier bestanden bei 100, 125 und 150 Prozent in beiden Themen und
Dialoggrößen. Sichtprüfung unter .tmp/shipping für partial-search-dark_gold-960-1.5.png
sowie die vorherigen Aufnahmen partial-search-light_gold-960-1.0.png
und partial-followup-light_gold-960-1.0.png. Paket 1, vier Stück,
Annahmezeit und Quelle sichtbar. Im Packentwurf sechs offen, vier
zugeteilt, zwei Rest. Ruff und gezieltes mypy bestanden. CodeScene
erfasste parcel_details, shipping_practice, test_shipping_timeline
und test_plc_evidence_dialog mit je 10. Safeguard 4/4 bestanden.
Die Bedienbeobachtung bleibt offen.

### Abnahme am 30.12.2026 · Pakete & Versand

Ausgangspunkt war main mit 1da047f2. Die erneute technische Abnahme
erfolgte auf ausdrücklichen Wunsch durch den Assistenten. Die früheren
Vermerke zur ausstehenden Testperson beschreiben den damaligen Stand.
Die Bedienfolge wurde mit Qt-Tastatur- und Mausereignissen durchgeführt
und anhand der gerenderten Fenster beurteilt. Es gab keine zusätzliche
menschliche Bedienbeobachtung.

**Bedienfolge.** In RE-DEMO-42 führte Strg+F zur Suche nach BK-01.
Ein Treffer in Sendung 42, Paket 1 von 2, vier Stück Bergklang, Code A.
Die Post-Annahme war am 10.11.2026 um 09:00 Uhr Wien (CET) belegt.
Die XML-Quellzeit 08:00 UTC und die Prüfsumme waren im Detail sichtbar.
Die Zustellung am 12.11. um 13:00 Uhr war ohne Zeitzone gekennzeichnet.
Nach Klick auf Rest packen, F2, Eingabe 4 und Enter zeigte die Folgesendung
42-2 sechs Stück offen, vier zugeteilt und zwei Rest. Esc schloss den
Dialog. Unveränderte Anrechnung, zwei vorhandene Testjobs, kein neuer
Versand- oder Druckversuch. Der aktive Mengenwert war zunächst weiß auf
Messing und ist nach der Korrektur in Graphit lesbar.

**Quick-Fix.** Geprüft wurden 7ea03051 (CoPilot, Rechnungsanhänge und
Übergabemengen) und 1da047f2 (SQLAlchemy 2.0 für die Typprüfung).
test_case_distinguishes_handed_over_quantity_and_digital_workflow zeigte
bei gleichem Trackingcode zunächst eine falsche Annahme am 01.07. statt
02.07. Der CoPilot berücksichtigt jetzt ausschließlich LIVE im selben
Wix-Konto und derselben Website wie der Desktop. Bei fehlendem passendem
Nachweis bleiben Zeitpunkt und Übergabemenge leer. Ein bestätigtes Stück
bei zwei erfüllten Stücken bleibt genau ein übergebenes Stück.

**Historie.** Der lokale Cache wurde im SQLite-Lesemodus und mit query_only
geprüft. Zwei Einträge derselben ID, erfüllt, 22 Zeilen mit 590 Basisstücken.
Drei lokale PDFs mit acht Abschnitten und 18 Artikelzeilen wurden je Hälfte
über vollständige SKU und vertikale Position der Mengen abgeglichen.
15 zugeordnete SKUs ergeben 280 Basis und 28 Gratis. Sieben Zeilen mit
310 Stück bleiben ohne Zuordnung. Der synthetische T15 blockierte die
Vorbelegung. Keine produktiven Versand-, Buchungs-, Migrations- oder
Druckvorgänge. Migration 037 unverändert, nur 043 im Vergleich zu b1b2a1e9.

**Nachweise.** Die Einzelbefunde und Abnahmestatus T01 bis T15 stehen in
den drei Abschnitten zum YAML-Abgleich. Die nachfolgenden Ergänzungen
dokumentieren die Fehlerkorrekturen. Die Referenz 23:403 und die drei
Entwürfe waren Grundlage des UI-Abgleichs. Die native Prüfung umfasst
Dark Gold und Light Gold, 960 × 600 und 1180 × 680 logische Pixel, 1, 2,
6 und 20 Pakete. Windows-Basisskalierung 125 Prozent. Je 40 Prüfungen
bei gemessenen 100, 125 und 150 Prozent. Nach der Kontrastkorrektur je
12 Wiederholungen für Packen, Tastatur und Teilmenge. Lokale Aufnahmen
unter .tmp/shipping, darunter acceptance-search-dark_gold-1180-1.25.png,
acceptance-pack-dark_gold-1180-1.25.png, partial-followup-light_gold-960-1.5.png,
pack-two-dark_gold-1180-1.0.png, scanner-open-dark_gold-960-1.0.png
und altfall-light_gold-960-1.0.png. Die lokalen Hilfsskripte für die
zusätzlichen Aufnahmen sind außerhalb des Git-Bestands. Die regulären Tests
enthalten die fachlichen Prüfungen.

T04 erzeugte 260 gerenderte Seiten unter .tmp/shipping/acceptance-pdf.
Visuell geprüft wurden T04-01-16-002.png, T04-03-17-001.png und
T04-20-40-080.png mit Fortsetzungen, langen SKUs und Schnittlinie.
Die Extraktion prüfte alle Hälften einschließlich Mengen und Blattfolge.

```powershell
$env:XW_SHIPPING_TEST_PORT="$testPort"
$env:XW_SHIPPING_PDF_SCREENSHOTS=".tmp/shipping/acceptance-pdf"
.venv/Scripts/python -m pytest -q (rg --files tests/unit | rg 'test_(plc|packing_list|repositories|inventory_start_workflow|start_run_history|shipping_evidence|post_tracking)') --tb=short tests/unit/test_shipping_releases.py tests/unit/test_shipping_postgres.py tests/unit/test_shipping_print.py tests/unit/test_shipping_adjustments.py tests/unit/test_shipping_plan.py tests/unit/test_shipping_countries.py -x tests/unit/test_wix_order_cache.py tests/unit/test_wix_orders_client.py tests/unit/test_copilot_case_router.py tests/unit/test_copilot_case_verification.py
.venv/Scripts/python -m pytest -q tests/ui/test_rechnungen_view_smoke.py tests/ui/test_plc_label_dialog_feedback.py tests/ui/test_plc_evidence_dialog.py tests/ui/test_shipping_workspace.py tests/ui/test_tagesgeschaeft_lieferkorrektur_badges.py tests/ui/test_shipping_dispatch.py --tb=short tests/ui/test_shipping_timeline.py tests/ui/test_shipping_keyboard.py tests/ui/test_packing_actions.py tests/ui/test_shipping_review.py -x -o faulthandler_timeout=45
.venv/Scripts/python -m pytest -q tests/unit/test_invoice_processing_count.py tests/unit/test_invoice_processing_fullflow.py tests/unit/test_invoice_processing_service.py tests/unit/test_print_queue.py tests/unit/test_rechnungen_product_print.py tests/ui/test_plc_statistics_dialog.py tests/ui/test_rechnungen_download_links.py tests/ui/test_rechnungen_search.py tests/integration/test_rechnungen_rapid_switch.py --tb=short -x
foreach ($scale in "0.8","1","1.2") {
  $env:QT_SCALE_FACTOR=$scale
  .venv/Scripts/python -m pytest -q tests/ui/test_shipping_keyboard.py tests/ui/test_shipping_timeline.py tests/ui/test_shipping_workspace.py tests/ui/test_shipping_review.py .tmp/shipping/test_scanner_screen.py -k 't14 or t15_review_from_history or rest_after_sku' --tb=short -x -o faulthandler_timeout=45
  if ($LASTEXITCODE) { exit $LASTEXITCODE }
}
foreach ($scale in "0.8","1","1.2") {
  $env:QT_SCALE_FACTOR=$scale
  .venv/Scripts/python -m pytest -q tests/ui/test_shipping_keyboard.py tests/ui/test_shipping_timeline.py tests/ui/test_shipping_workspace.py -k 't14_pack_keyboard or t14_native or rest_after_sku' --tb=short -x -o faulthandler_timeout=45
  if ($LASTEXITCODE) { exit $LASTEXITCODE }
}
$env:QT_SCALE_FACTOR="1"
.venv/Scripts/python -m pytest -q .tmp/shipping/test_self_acceptance.py --tb=short -x
```

Ruff und gezieltes mypy bestanden. CodeScene erfasste config (8.24),
bootstrap (6.71), web/app (6.58), copilot_case (3.24),
test_copilot_case_router (9.44) und packing_table (10). Die Ausgangswerte
wurden erhalten. Nach Aufteilung der Übergabeprüfung und Anpassung des
Router-Aufrufs bestand der Safeguard für alle sechs Dateien. Die früher
dokumentierte fehlende Bewertung der zwei ORM-Modelle bleibt bestehen.

**Ergebnis.** T01 bis T15 in der selbst durchgeführten technischen
Abnahme bestanden. Abschlusslauf nach beiden Korrekturen mit 331
Fachtests einschließlich PostgreSQL 16, Wix und CoPilot, 356 Qt-Tests
und 185 weiteren Regressionstests. Der lokale Testcontainer wurde
entfernt. Die Warnung zu Starlette TestClient und httpx blieb bestehen.
Der frühere Windows-Zugriffsfehler trat im Abschlusslauf nicht auf.
Seine Ursache bleibt ungeklärt.
