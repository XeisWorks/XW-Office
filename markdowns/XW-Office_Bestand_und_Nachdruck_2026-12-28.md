# XW-Office · Bestand und Nachdruck ohne sevdesk Inventar

**Entscheidungsvorlage und Umsetzungsplan für die Desktop-App** · 28.12.2026 · [Analysierter Stand auf main](https://github.com/XeisWorks/XW-Office/commit/5d9a2a14406624a63b3a17c93f85d30dd4523608)

**Empfehlung** — Der vorhandene Product Hub soll den Bestand je Ausgabe führen. XW-Office zeigt dann nach START eine Packliste im bestehenden Tab **LAST RUN**. Für jeden Eigendruck schlägt die App anhand der tatsächlichen sevdesk-Verkaufszahlen je SKU automatisch die passende Mindestdruckmenge vor. Drei Exemplare sind ein möglicher Vergleichswert. Für Druckereiware meldet sie rechtzeitig, was nachzubestellen ist.

**Erstbestand** — 150 Stück je regulärer Lager-SKU. Eigendrucke sind ∞ herstellbar. Der physische Vorrat wird getrennt geführt. Nach bestandenen Tests ist das selbständige Railway-Deployment mit Live-Prüfung freigegeben.

Dieser Plan beschreibt den Sollzustand. Die Prüfung umfasst Quellcode, Tests als Spezifikation und isolierte Mengenberechnungen. Produktivschalter, reale Lagerzahlen, Absatz und Druckkosten wurden nicht erhoben. Die Startwerte 150 und ∞ sowie die Freigabe für Railway in P5 sind Vorgaben für die Umsetzung. Die übrigen Rechenbeispiele dienen der Veranschaulichung. Für die Umsetzung gelten die Fachregeln in Abschnitt 5, die Arbeitspakete in Abschnitt 6 und die Abnahme in Abschnitt 7. Das kopierbare Goal steht am Ende.

## 1. So soll ein RUN am Packtisch aussehen

**AKTUELL** zeigt die Vorschau. **START** berechnet nach Auswahlliste, Vorkasse, Käufernotizen und übersprungenen Belegen den gültigen Bedarf neu. Ist alles da, läuft der gewohnte Vorgang ohne Zusatzdialog durch. Fehlt bei druckbereiten Eigendrucken etwas, erscheint einmal für den ganzen RUN die Aktion **Fehlmengen drucken & fortsetzen** mit Mengen und Überschuss. Optional lässt sich diese Freigabe auf einem Druck-PC für geprüfte Eigenproduktionen dauerhaft aktivieren. Voreinstellung aus. Keine automatische Produktion aufgrund eines Lageralarms. Bei geänderten Mengen vor der Ausgabe nochmals zur Freigabe vorlegen. Ein manuell gewählter Mehrdruck muss als solcher erkennbar sein.

**LAST RUN · 4 Stück für den Versand · 2 aus dem Regal · 2 vom Drucker · 1 einlagern**

| Ausgabe und Fach | Bestellt | Aus dem Regal holen | Vom Drucker nehmen | Einlagern | Ergebnis |
|---|---:|---:|---:|---:|---|
| Heft A · Trompete 1 · A3 | 1 | 1 | – | – | Lager |
| Titel B · Posaune · B2 | 3 | 1 | 2 | 1 | Druck bestätigt 3/3 |
| Spielbegleitung als Download | – | – | – | – | Digital |

Die drei gedruckten Exemplare von B teilen sich auf zwei für den Versand und eines für Fach B2 auf. **Einlagern** ist bereits als Produktion gebucht. Auch **Geholt** oder **Gepackt** darf den Bestand kein zweites Mal ändern. Bei reinem Lagerbezug genügt „3 aus dem Regal · kein Produktdruck“. Ein reiner Digital-RUN meldet „Keine Lagerentnahme, kein Produktdruck“.

- Eine kompakte Zeile je Ausgabe mit Kurzname, Stimme, SKU, optionalem Fach und Mengen. Nach Fach sortieren, Zuordnung zu den einzelnen Rechnungen aufklappbar halten. Zahlen und Verben bleiben auch ohne Farbe eindeutig.
- Probleme zuerst, etwa **1 fehlt · Druckerei nachbestellen**, **Druck unklar · Ablage prüfen** oder **Druck bestätigt · Buchung offen**. Offene Belege getrennt von versandfertigen zeigen. Rechnungs- und Etikettendruck sind kein Notendruck.
- „Druck bestätigt“ bedeutet, dass für alle Teile eines Exemplars eine positive Rückmeldung vorliegt. Der Windows-Spooler garantiert kein fehlerfreies Papier. Im Detail „Warteschlange bestätigt“ und **Fehldruck melden** anbieten. Ersatzdruck nur bewusst auslösen.
- Vorschau, letzter Lauf und ältere RUNs haben dieselbe Darstellung. Vergangene Ergebnisse bleiben eingefroren. **Erneut drucken** ist eine eigene, bestätigungspflichtige Produktion. Eine fehlende Buchung lässt sich ohne erneuten Papierausstoß nachholen.

## 2. Wann sich mindestens drei lohnen

Für jede **exakte verkaufsfähige Variante** zuerst den freien Bestand einsetzen. Bestellungen desselben Titels mit gleicher Stimme und Ausgabe pro RUN zusammenfassen. Die Zuordnung zu Beleg und Position bleibt erhalten. Verschiedene Stimmen, Auflagen mit abweichendem Druckinhalt oder verschiedene Werke unter einer Sammel-SKU sind nicht austauschbar.

| Profil | Wenn zu wenig da ist | Nachdruckalarm als Startwert |
|---|---|---|
| Regelmäßig verkaufter Eigendruck (POD) | Vorschlag je SKU, z. B. mindestens 3, darüber exakt die Fehlmenge | Bei 0, Ziel 3, als Sammelvorschlag |
| Selten, teuer, umfangreich oder bald neue Auflage | Genau die Fehlmenge, Mindestmenge 1 | Aus, akute Fehlmengen bleiben sichtbar |
| Häufiger Eigendruck mit Vorrat | Empfohlene Mindestmenge je SKU, optional auf Ziel auffüllen | Beispiel 2, Ziel 6, separat freigeben |
| Druckereiware, etwa extern produzierte Hefte | Offene Menge melden, kein automatischer Hausdruck | Fixwert oder Absatzprognose, Ziel je Ausgabe |
| Individuelle Anfertigung ohne eigenen Lagerartikel | Nur freigegebene Auftragsmenge | Aus, kein Sammelbestand |
| Digital, Lizenz, Porto, Rabatt, Dienstleistung | Keine physische Disposition | Aus |

**Mindestmenge 3** gilt nur, wenn wirklich gedruckt werden muss. Bei einer Fehlmenge von 1, 2, 3, 4 oder 5 entstehen 3, 3, 3, 4 oder 5 Exemplare. Bei ausreichendem Lagerbestand entstehen null. Nur bei echtem Produktionszwang oder bewusst gewählter Altregel auf volle Dreierlose aufrunden. Die [November-Spezifikation](rechnungen_inventur_bestand_5_6_luna_umbauspezifikation_2026-11-08.md) sah volle Dreierlose vor. Bestehende Regeln explizit übernehmen, die neue Empfehlung als wählbares Profil einführen.

### Vergleich mit denselben Bestellungen

Je Zelle stehen **Druckstarts / produzierte Exemplare / Rest**. Jede Zahl links ist ein eigener RUN für dieselbe Ausgabe. Anfangsbestand 0, vollständiger Druck, keine freiwillige Auffüllung.

| Bedarf je RUN | Nur Bedarf | Mindestens 3 | Volle Dreierlose | Fehlmenge plus 3 |
|---|---:|---:|---:|---:|
| 1 | 1 / 1 / 0 | 1 / 3 / 2 | 1 / 3 / 2 | 1 / 4 / 3 |
| 1, 1, 1 | 3 / 3 / 0 | 1 / 3 / 0 | 1 / 3 / 0 | 1 / 4 / 1 |
| 1, 1, 1, 1, 1, 1 | 6 / 6 / 0 | 2 / 6 / 0 | 2 / 6 / 0 | 2 / 8 / 2 |
| 4 | 1 / 4 / 0 | 1 / 4 / 0 | 1 / 6 / 2 | 1 / 7 / 3 |
| 4, 1, 1 | 3 / 6 / 0 | 2 / 7 / 1 | 1 / 6 / 0 | 1 / 7 / 1 |

Bei sechs Einzelverkäufen entfallen im Beispiel vier Druckstarts. Der [Druckplan](../src/xw_office/services/printing/planned_pdf_printer.py) übergibt weiterhin jedes Exemplar an jedes Druckziel. Eingespart wird vor allem das wiederholte Einrichten, Kontrollieren und Nachbearbeiten. Bei 4, 1, 1 schneidet das volle Dreierlos besser ab. Bei einem einmaligen Verkauf verursacht schon die Mindestmenge zwei zusätzliche Exemplare.

### Automatische Mindestdruckmenge je SKU

**Pflichtfunktion ab der ersten Version.** Der vorhandene Inventory-Worker ermittelt beim ersten vollständigen Lauf und danach regelmäßig aus den tatsächlichen sevdesk-Verkäufen für jede aktive SKU einen Vorschlag oder einen begründeten Status. Der Bediener muss keine Verkaufslisten exportieren. Die folgenden Startwerte und das Rechenverfahren dürfen nach einem nachvollziehbaren Vergleich verbessert werden.

**Beispiel in Produkte → Lager & Druck**

> **Mindestdruck 1 → Vorschlag 3** · 6 Stück in 6 RUNs · 12 Monate
>
> Mit 3 wären 2 statt 6 Druckstarts nötig gewesen. Kein Rest am Ende.
>
> **Übernehmen** · **Fixieren** · **Vergleich anzeigen**

Die App berechnet Vorschläge automatisch. Eine Übernahme ändert nur die Regel für künftige Planungen. Es entstehen weder Druckaufträge noch Lagerbewegungen. Meldepunkt und Zielbestand bleiben unabhängig. Unter **Neue Vorschläge** lassen sich mehrere Änderungen nach Vorschau gemeinsam übernehmen. Fixierte Werte bleiben geschützt. Eine bewusst gewählte Losrundung oder ein Wechsel des Druckmodus muss ausdrücklich bestätigt werden.

#### Welche Daten zählen

- Den vorhandenen [Abruf der sevdesk-Historie](../src/xw_office/services/product_hub/inventory_forecast_refresh.py) gemeinsam mit der Alarmprognose nutzen. Die letzten 12 abgeschlossenen Kalendermonate einschließlich der Monate ohne Verkauf auswerten. Bei saisonalen Titeln möglichst das Vorjahr zum Vergleich anzeigen. Bei neuen Ausgaben nur den belegten Verkaufszeitraum berücksichtigen. Keine Abfrage pro SKU oder beim Öffnen eines RUNs.
- Ganze Stückzahlen finaler Rechnungspositionen je exakter Variante verwenden. [Status- und Mengenprüfung](../src/xw_office/services/product_hub/sevdesk_feed_validation.py) wiederverwenden. Der heutige Ausschluss von Entwürfen allein reicht dafür nicht. Unbekannte Belegzustände oder Bruchteile markieren, keinesfalls abrunden. Belegart, Beleg-ID und Positions-ID gegen Doppelzählung nutzen. Eine korrigierte Position ersetzt die frühere Fassung. Keine zusätzliche Addition aus Wix oder dem Lagerjournal.
- Eindeutige mengenbezogene Stornos und Gutschriften genau einmal auf den Ursprungsverkauf anrechnen. Reine Wertgutschriften und Nebenkosten zählen nicht. Bereits abgezogene Retouren in der Simulation nicht nochmals als Zugang einspielen. Bei ungeklärtem Bezug Datenqualität kennzeichnen. Sammel-SKUs wie `XW-010` nur nach eindeutiger Werkzuordnung auswerten.
- Für jede lokal gedruckte Lagerausgabe einen eigenen Wert berechnen. Bei vollständig erfasster Historie ohne Verkäufe, neuen Titeln oder nur einem Bestellereignis vorläufig **1 · wenig Daten** anzeigen. Ein einzelner Großauftrag rechtfertigt keinen Vorrat. Bei Druckereiware, Digitalartikeln und individuellen Anfertigungen ohne Lagerbezug „nicht anwendbar“ mit Grund anzeigen. Bei fehlender Zuordnung „Prüfen“.

#### Wie der Vorschlag entsteht

1. **Nachfrage nachspielen.** Pro SKU die finalen Nettomengen in zeitlicher Folge durchspielen. Belegte RUN-Zuordnung verwenden, sonst nach Verkaufstag bündeln und die Näherung ausweisen. Mehrere Positionen im selben RUN ergeben einen Bedarf. Für alle getesteten Mindestmengen einer SKU denselben Anfangsbestand und dieselben unabhängigen Zugänge ansetzen. Bei unbekanntem Anfangsbestand 0 als Annahme kennzeichnen. Historische Eigenproduktionen durch die simulierten Drucke ersetzen.
2. **Alternativen vergleichen.** Die aktuelle Regel, bedarfsgenauen Druck und ganzzahlige Mindestmengen von 1 bis zunächst 10 prüfen. Bei häufigen Verkäufen und gutem Ergebnis am oberen Rand den Vergleich sinnvoll erweitern. Bestätigte Produktionsgrenzen beachten. Bei Bedarf aus dem Lager bedienen, nur im Engpass `max(Fehlmenge, Mindestmenge)` produzieren. Je Kandidat Druckstarts, Gesamtproduktion, durchschnittlichen Bestand, Rest und Liegedauer der zusätzlichen Exemplare berechnen.
3. **Überbestand begrenzen.** Als nachvollziehbare Startregel ohne Kostendaten nur Mengen über 1 empfehlen, wenn sie gegenüber bedarfsgenauem Druck Starts sparen und mindestens 80 % der zusätzlich gedruckten Exemplare binnen 90 Tagen verbraucht wurden. Für diese Quote nur Mehrdrucke mit vollen 90 Tagen Beobachtungszeit einbeziehen und ältere Exemplare zuerst verbrauchen. Fehlt diese Grundlage, keine Erhöhung empfehlen. Unter geeigneten Mengen gewinnt die mit den wenigsten Starts, bei Gleichstand der niedrigere Durchschnittsbestand und danach die kleinere Menge. Bei belastbaren Kosten dürfen Rüstzeit, Material, Lagerdauer und veraltete Auflagen in die Bewertung eingehen. Keine unbelegten Einsparungen in Euro ausweisen.
4. **Erklären und prüfen.** Aktive Regel und Empfehlung getrennt speichern. Zeitraum, Nettoabsatz, Zahl unabhängiger Bestellereignisse, erwartete Änderung gegenüber der aktiven Regel, Rest, Datengüte, Berechnungsstand und Regelversion anzeigen oder in Details anbieten. Das Ergebnis ist ein historischer Vergleich. Nach 8–12 Wochen tatsächlich eingesparte Starts und liegen gebliebene Mehrdrucke kontrollieren.

**Aktualität** — Beim regulären Hintergrundlauf nach erfolgreichem vollständigem Datenabruf neu bewerten, insbesondere bei Monatswechsel, Korrekturen und geänderter SKU-Zuordnung. Gleiche Eingaben ergeben denselben Vorschlag. Bei unvollständigem Abruf den letzten gültigen Vorschlag mit Stand und „veraltet“ behalten, sonst „Daten fehlen“. Veraltete Werte aus der Sammelübernahme ausschließen. Keine personenbezogenen Daten für die Empfehlung speichern oder in Tests und Logs ausgeben.

## 3. Was der aktuelle Code bereits leistet und wo er auseinanderläuft

Die folgenden Links verweisen auf den geprüften Commit. Er ist maßgeblich für diese Befunde, auch wenn ältere Pläne einzelne Funktionen bereits als abgeschlossen beschreiben.

| Bereich | Befund auf main | Konsequenz |
|---|---|---|
| Bestand | [InventoryStock und Bewegungsjournal](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/src/xw_office/models/product_hub_inventory.py#L51-L131) mit Ist, reserviert, Meldepunkt, Ziel, Version und unveränderlichen Bewegungen. Das [Repository](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/src/xw_office/repositories/product_hub_inventory.py#L189-L271) sperrt und schützt vor Duplikaten sowie Negativbestand. | Das vorhandene PostgreSQL-Journal und Lager `MAIN` verwenden. Keine weitere Bestandsdatei. |
| START | Der [normale START](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/src/xw_office/ui/modules/rechnungen/tagesgeschaeft_view.py#L575-L582) setzt `include_product_print=False`. Bei aktiver Prüfung [stoppt eine Unterdeckung](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/src/xw_office/ui/modules/rechnungen/tagesgeschaeft_view.py#L1794-L1816). [START-Buchung](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/config/default.yaml#L145-L149) und [Hub-Schalter](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/config/default.yaml#L211-L220) stehen im ausgelieferten Standard auf aus. | Der sichtbare START braucht einen durchgängigen Weg bis zur Packliste. Ein Schalter allein genügt nicht. Die lokalen Einstellungen können abweichen. |
| Offene Druckliste | [Die Ansicht](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/src/xw_office/ui/modules/rechnungen/view.py#L3718-L3751) setzt die Menge bewusst wieder auf „bestellt“. [Sammeldruck](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/src/xw_office/ui/modules/rechnungen/view.py#L5063-L5072) verwendet die sichtbare editierbare Menge. Das ist durch [UI-Tests](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/tests/ui/test_rechnungen_view_smoke.py#L2333-L2455) abgesichert. | Im geführten Modus Bestellmenge und Druckmenge trennen. Die sichtbare freigegebene Druckmenge ausführen. Manuellen Druck und den bisherigen Modus erhalten. |
| Verlauf | [PrintRunSnapshot](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/src/xw_office/ui/modules/rechnungen/view.py#L3912-L3939) entsteht nach dem Lauf. [Das gespeicherte Produkt](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/src/xw_office/ui/modules/rechnungen/print_run_history.py#L61-L72) enthält keine Entnahme, Produktionsbestätigung oder Restmenge. [Fünf Läufe](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/src/xw_office/services/invoice_processing/run_history.py#L9-L20) bleiben sichtbar. | RUN-ID vor der ersten Aktion vergeben. Ist-Ergebnis dauerhaft speichern. Nach Neustart aus dem damaligen Ergebnis anzeigen. |
| sevdesk-Abhängigkeit | Der [Druckabschluss](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/src/xw_office/services/products/print_decision.py#L396-L428) kehrt bei `stock_enabled=False` vor der Hub-Buchung zurück. Der [Druck-Claim](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/src/xw_office/services/products/print_decision.py#L437-L471) hängt an der Part-ID, der [Controller](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/src/xw_office/ui/modules/rechnungen/product_print_controller.py#L219-L246) prüft sie nochmals. [Der Katalog](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/src/xw_office/services/products/catalog.py#L388-L412) kann ein deaktiviertes Bestandsmerkmal weiterhin als „digital“ interpretieren. | Physisch/digital, lokale Lagerführung, Druckbarkeit und sevdesk-Merkmal unabhängig führen. Freigegebener lokaler Druck muss bei ausgeschaltetem Add-on funktionieren. |
| **Doppelabgang möglich** | [Die Finalisierung](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/src/xw_office/services/invoice_processing/service.py#L3351-L3389) kann zwei Pfade ausführen. [Der Master-Zweig](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/src/xw_office/services/inventory/service.py#L499-L510) geht trotz `mirror_sales_to_hub=False` in die [SKU-Buchung](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/src/xw_office/services/inventory/service.py#L649-L677) mit `start-invoice:…`. Parallel nutzt [die Positionsbuchung](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/src/xw_office/services/product_hub/invoice_inventory.py#L245-L287) `invoice-line:…`. | Höchste Priorität. Bei paralleler Aktivierung kann derselbe Verkauf zweimal abgehen oder die zweite Buchung scheitern. Ein Risiko aus dem Code, kein Nachweis eines realen Fehlbestands. |
| Alarme | [Dialog mit Fixwert, Automatik und Task](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/src/xw_office/ui/modules/rechnungen/inventory_alerts_dialog.py#L42-L80), [Schwellenpflege](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/src/xw_office/services/product_hub/inventory.py#L290-L342) und [geführte Inventur](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/src/xw_office/services/product_hub/inventory_count.py#L58-L100) gibt es. [Der Prognoselauf](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/src/xw_office/services/product_hub/inventory_forecast_refresh.py#L38-L59) trennt Eigendruck und Druckerei noch nicht. | Vorhandene Oberfläche erweitern. Regeln auch ohne aktiven Alarm pflegbar machen. |
| Worker | [Der Worker](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/src/xw_office/services/product_hub/inventory_worker_cli.py#L30-L48) kann bei Master und erfolgreichem Sync `--write` für [beide Kanäle](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/src/xw_office/services/product_hub/inventory_projection_cli.py#L40-L51) aufrufen. [Der Belegimport](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/src/xw_office/services/product_hub/inventory_sync_cli.py#L47-L101) bindet zusätzlich den Legacy-Spiegel ein. | Externe Bestandsübertragung separat abschalten. Rechnungen und Gutschriften weiter abgleichen. Im Hub-Betrieb keine Rückschreibung in alte JSON-Bestände. |

### Vier Mengenberechnungen für denselben Eigendruck

Isoliert geprüft mit den Python-Funktionen des verlinkten Stands, einfachen Ersatzobjekten und 220 Kombinationen aus Lager 0–10 und Bedarf 1–20. Keine Reservierungen, Standardwert 3. Der Test betrachtet Rechenwege, keinen echten START oder Drucker.

| Rechenweg | Regel bei positiver Fehlmenge | 1 fehlt | 4 fehlen |
|---|---|---:|---:|
| [PieceBlock.print_qty](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/src/xw_office/services/products/print_decision.py#L92-L105) | mindestens 3 | 3 | 4 |
| [build_print_plan](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/src/xw_office/services/product_hub/inventory_policy.py#L36-L70) | auf Dreierlos runden | 3 | 6 |
| [plan_open_print_products](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/src/xw_office/ui/modules/rechnungen/open_invoice_overview.py#L36-L86) | auf Dreierlos runden | 3 | 6 |
| [build_start_preflight](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/src/xw_office/services/inventory/service.py#L263-L304) | Fehlmenge plus `buffer_quantity` | 4 | 7 |

Dazu verwendet [REPRINTS](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/src/xw_office/services/inventory/service.py#L306-L345) eine feste Schwelle von 5 und den globalen Puffer. **Eine gemeinsame Rechenfunktion** in `inventory_policy.py` soll künftig START, Vorschau, Einzel- und Sammeldruck sowie freiwilliges Auffüllen versorgen. Der heutige reine Planer ist ein guter Ausgangspunkt.

## 4. Welche Verfahren sich übernehmen lassen

Herstellerdokumentation, abgerufen am 28.12.2026. Die rechte Spalte ist die Empfehlung für XW-Office.

| Quelle | Bewährtes Verfahren | Umsetzung in XW-Office |
|---|---|---|
| [sevdesk · Bestand aktualisieren und buchen](https://hilfe.sevdesk.de/de/articles/9373930-bestand-aktualisieren-und-buchen) | Die Bestandsverwaltung benötigt das Add-on. Automatische Änderungen erfolgen über Lieferscheine. Meldebestand und manuelle Korrekturen sind möglich. | Die vorhandene XW-Regel zur finalen Rechnung beibehalten. Ein Lieferschein darf keinen weiteren Abgang auslösen. |
| [Shopify · Inventarstatus](https://help.shopify.com/de/manual/inventory-and-locations/fundamentals/inventory-states) | Physisch vorhanden, gebunden, verfügbar und eingehend werden getrennt. | Für neue Aufträge nur freie Exemplare zählen. Eine Druckereibestellung erhöht erst bei Wareneingang den Bestand. |
| [Microsoft Dynamics 365 Business Central · Planungsparameter](https://learn.microsoft.com/de-at/dynamics365/business-central/design-details-planning-parameters) | Mindestlosgröße, Losgrößenrundung und Wiederbeschaffungsverfahren sind eigene Parameter. | Mindestdruck 3 und Vielfache von 3 getrennt modellieren. |
| [Odoo 19 · Nachbestellregeln](https://www.odoo.com/documentation/19.0/applications/inventory_and_mrp/purchase/products/reordering.html) | Meldepunkt, Auffüllziel und Mengenvielfache sind getrennt konfigurierbar. | Der Meldepunkt warnt, das Ziel bestimmt die freiwillige Menge. Druck nur bei Auftrag oder Freigabe. |
| [Zoho Inventory · Reorder Levels](https://www.zoho.com/inventory/help/items/additional-features.html) | Artikelbezogene Meldewerte und bevorzugte Lieferanten erleichtern die Nachbestellung. | Ein Alarmkorb mit getrennter Aktion für Hausdruck und Druckerei, wahlweise nach Lieferant sortiert. |

## 5. Verbindliche Regeln für die Umsetzung

### Erstbestand im Produktivbetrieb

Beim ersten Start der neuen Bestandsführung im Lager `MAIN` die folgenden Werte einmal je eindeutig zugeordneter aktiver Variante anwenden. Das ist der freigegebene Startwert für die laufende Arbeit. Eine vollständige körperliche Inventur vor dem Start ist dafür nicht erforderlich.

| Artikelart | Erstbestand in XW-Office | Behandlung im RUN |
|---|---|---|
| Regulärer Lagerartikel, auch extern produzierte Druckereiware | **150 Stück je SKU** | Zuerst aus dem Regal entnehmen. Nach dem ersten Verkauf von 1 bleiben 149. |
| Eigendruck / Print-on-Demand (`pod`) | **∞ herstellbar · 0 im Regal** bei fehlendem Vorrat | Den realen Vorrat nutzen und nur die Fehlmenge gemäß Druckregel herstellen. |
| Digital, Lizenz, Porto, Dienstleistung oder reine Auftragsanfertigung ohne Lagerartikel | Keine Lagerbuchung | Bestehende Sonderregeln beibehalten. |
| Unklare Variante oder Artikelart | **Prüfen** | Keine automatische Zuordnung aufgrund eines PDF-Pfads oder des sevdesk-Lagermerkmals. |

**∞** kennzeichnet die Nachproduzierbarkeit. Als eigene Eigenschaft speichern und in Produkte, AKTUELL und LAST RUN neben dem echten Vorrat anzeigen. Für Bestandsjournal, Reservierungen, Lageralarme und Packliste ausschließlich mit endlichen Stückzahlen rechnen. Kein Zahlenersatz für ∞. Bei fehlender Druckdatei, ungeklärtem Druckausgang oder nicht verfügbarem Drucker die betroffene Position offen lassen. Beispiel für Mindestmenge 3, eine Bestellung über 1 Stück und ein leeres Regal. Die App plant 3 Exemplare, davon 1 für den Versand und 2 zum Einlagern. Danach steht dort **∞ herstellbar · 2 im Regal**.

**Einmalige Anlage und Abgleich**

- Startliste zum Umstellungszeitpunkt festhalten. Die 150 gelten für jede einzelne Lager-SKU dieser Liste, auch für mehrere Stimmen desselben Werks. Spätere Neuanlagen erhalten keinen fiktiven Zugang. Die 150 sind weder Meldepunkt noch Auffüllziel. Im UI als „Startwert · ungeprüft“ kennzeichnen, bis gezählt wurde. Durch tatsächliches Zählen lässt sich jederzeit nur die Differenz korrigieren.
- Eine bestätigte Zählung einschließlich 0, vorhandene Buchungen und belegte Vorräte haben Vorrang. Offene Reservierungen und widersprüchliche Altdaten abgleichen. Eine ausschließlich durch Schwellenpflege erzeugte leere Bestandszeile gilt noch nicht als Erstbestand. Bereits bestehende Werte niemals pauschal überschreiben oder um 150 erhöhen.
- Zuerst Vorschau mit Anzahl pro Kategorie und Konflikten erstellen. Die berechtigten Erstbestände danach transaktional und wiederholsicher über das vorhandene Hub-Journal mit `import_baseline` anlegen. Stabiler eindeutiger Schlüssel je Einführung, Lagerort und Variante, unabhängig von Deploy-ID, Datum eines Wiederholungsversuchs oder PC. Bei POD mit 0 die Initialisierung dauerhaft kennzeichnen. Jeder weitere Durchlauf belässt bereits verarbeitete Positionen unverändert, auch nach Verkauf bis auf 0.
- Den Startzeitpunkt und bereits berücksichtigte Belege eindeutig festhalten. Alte sevdesk-Verkäufe bleiben für die Empfehlung verfügbar. Kein rückwirkender Abgang vom Startwert durch den überlappenden Import. Spätere Verkäufe genau einmal buchen. Startwerte und ∞ bleiben intern, ohne Bestandsänderung bei Wix oder sevdesk.

### Bestand und Pflege

- **Eine Bestandsquelle.** Nach geprüfter Umstellung führt der Hub das Lager. Wix bleibt für bestätigte Shopfelder zuständig, sevdesk für Artikel- und Rechnungsabläufe. Der lokale Lagerweg benötigt keine sevdesk-Bestandsabfrage und keine externe Bestandsänderung. Belegabfragen und erforderliche Artikelzuordnungen für die Rechnungsstellung bleiben erhalten.
- **Eine Identität.** Primär `variant_id + location_id`, exakte SKU für die Suche. Artikelart aus freigegebenen Variantendaten lesen, inklusive `attributes.article_kind` wie bei der Inventur. Ein gemeinsamer Resolver für Katalog, Druck, Zählung, Belegimport und Prognose. Lokales `ProductVariant.stock_enabled` von `Part.stock_enabled` entkoppeln. Fehlendes Mapping, widersprüchliche Angaben oder eine ausstehende Initialisierung ergeben **Prüfen**. Der freigegebene Startwert ist bis zur ersten Zählung verwendbar. Ein bestätigter Nullbestand ist ein eigener gültiger Zustand. Titel aus `XW-010` einzeln auflösen, bis dahin keine Lagerverrechnung über die Sammel-SKU.
- **Eine Pflegeansicht.** Unter Produkte die bestehende Auswahl um **Lager & Druck** erweitern. Suchbar nach SKU, Werk und Stimme, Filter „Ungezählt“, „Knapp“, „Druckerei“, „Prüfen“. Sichtbar sind frei/gesamt, Fach, Schwelle und Profil. Je Variante oder per Mehrfachauswahl Profil, Mindestmenge, Alarm, Ziel und optional Fach ändern. Vor dem Speichern die betroffenen Varianten und eine Beispielrechnung zeigen. Individuelle Ausnahmen bei Sammeländerungen schützen.
- **Vorhandene Felder nutzen.** `InventoryStock.reorder_point`, `reorder_mode`, `automatic_reorder_point` und `target_stock` für Alarme. `PrintRule.reprint_batch_qty` für die Produktionsmenge mit expliziter Bedeutung „Mindestmenge“ oder „Vielfaches“. Modus „exakt“ entspricht Mindestmenge 1. `InventoryStock.default_reprint_qty` und `PrintRule.min_stock_target` auf abweichende Altdaten prüfen, Unterschiede zur Klärung anzeigen und danach nur noch aus der verbindlichen Regel ableiten. Nur einen editierbaren Grenzwert anbieten. `0`, „Aus“ und „nicht gesetzt“ getrennt speichern. Alte `or 5`-Vorgaben dürfen Fixwert 0 nicht überschreiben.
- **Schnellkorrektur.** „Zählen“, „Wareneingang +“, „Retoure +“, „Fehldruck/Schaden −“ und „Muster/Entnahme −“. Nur Menge und bei Bedarf kurze Referenz abfragen. Vorherigen und neuen Bestand, Änderung und letzte Bewegungen anzeigen. Jede Korrektur mit Grund, Zeitpunkt, Auslöser und eindeutiger Operation buchen. Für Wareneingang und Muster zunächst `manual_adjustment` mit typisierter Quelle verwenden. Rückgängig erzeugt eine Gegenbewegung. Eine schon per Gutschrift gebuchte Rückkehr darf nicht erneut eingehen.

### Mengen, Reservierung und Produktion

Pro Variante und identischem Druckinhalt ein Plan. `B` ist der numerische Bestand laut Journal einschließlich freigegebenem Erstbestand, `R` die für andere Vorgänge reservierte Menge, `D` der noch unversorgte Bedarf dieses RUNs. Alle Werte ganzzahlig und nicht negativ. Bei `R > B`, unklarer Zuordnung oder unbekanntem Bestand anhalten und klären.

~~~text
frei             = B − R
aus_Regal        = min(D, frei)
Fehlmenge        = D − aus_Regal
Druckvorschlag   = 0 bei Fehlmenge 0 oder bei externer Produktion
                   sonst max(Fehlmenge, Mindestmenge) im Mindestmodus
                   sonst auf das nächste volle Los aufrunden im Vielfachmodus
vom_Drucker      = min(Fehlmenge, vollständig_bestätigte_Exemplare)
noch_offen       = Fehlmenge − vom_Drucker
einlagern        = vollständig_bestätigte_Exemplare − vom_Drucker
Bestand_danach   = B + tatsächlich_gebuchte_Produktion − tatsächlich_gebuchter_Abgang
~~~

Die Aufteilung gilt für einen vollständig verarbeiteten Bedarf. Bei Abbruch, Teilfreigabe oder fehlgeschlagener Rechnung die Packliste aus den tatsächlich zugeordneten Mengen bilden. Bestätigte, weiterhin reservierte Exemplare als **zurückgelegt** ausweisen. Restliche freie Exemplare einlagern. In einem späteren RUN bereits gedruckte Mengen nur einmal berücksichtigen. Ein separat vorproduzierter Vorrat ist beim nächsten START vorhandener Bestand. Soll regulär vor START für konkrete Rechnungen gedruckt werden, die Herkunft am zugehörigen Auftrag speichern und beim RUN übernehmen. Eine bestätigte Produktion für denselben laufenden Auftrag behält ihre Herkunft.

1. **Vorschau** liest gesammelt und ohne Buchung. Reihenfolge der ausgewählten Rechnungen stabil halten. Bedarf erst nach Freigabe der tatsächlich berücksichtigten Positionen bündeln. Bei zwei Rechnungen mit je einem Stück und leerem Lager genau einmal drei drucken, zwei vom Drucker nehmen, eines einlagern. Kein geplanter Überschuss wird als bereits im Regal ausgegeben.
2. **RUN starten** und den Bedarf pro Beleg und Position fest zuordnen. In einer kurzen DB-Transaktion verfügbare Menge und Version erneut prüfen, fremde Reservierung abziehen, eigene wiederverwenden. Vor dem Druck je Variante auch den Produktionsauftrag exklusiv beanspruchen. Der zweite PC wartet auf dessen Ergebnis und plant neu. Keine DB-Sperre während Druck oder API-Aufruf halten. Reservierungen müssen einem Vorgang zuordenbar sein. Erfolg verbraucht sie, sicherer Abbruch gibt sie frei, unklarer Ausgang bleibt prüfbar.
3. **Drucken** über den bestehenden Druckplan mit `wait=True`, [Claims und Teilerfolg](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/src/xw_office/ui/modules/rechnungen/product_print_controller.py#L178-L217). Nur vollständige Exemplare einschließlich aller Ziele als `print_run` buchen, pro Druckoperation genau einmal. Bei zwei von drei nur +2 buchen. Reichen diese bereits für den Auftrag, darf die fehlende Reserve den Versand nicht blockieren. Unterdeckung sperrt die betroffene Rechnung vor Freigabe. Unabhängige vollständige Rechnungen können weiterlaufen. Bei unklarem Ausgang kein automatisches Wiederholen. Alte offene SKU- und Part-Sperren beim Wechsel auf Varianten beachten.
4. **Rechnung finalisieren** und die zugehörigen Mengen in einer lokalen Transaktion per `InvoiceInventoryBookingService` als `sale` genau einmal abziehen. Identität über stabile finale Beleg-ID, Positions-ID und Bewegungsart. Bei abweichenden Entwurfs-IDs vor Buchung eindeutig auf endgültige Positionen abbilden. Den Fallback auf die Reihenfolge der Positionen nicht ungeprüft gegen die ID des Workers verwenden. Zweite Position derselben Variante bei der Verfügbarkeitsprüfung mitrechnen. Bei bereits finalisiertem Beleg und DB-Fehler nur die ausstehende Buchung nachholen. Keine erneute Rechnungsfreigabe, Mail, Lieferung oder Produktion.
5. **Status einfrieren.** Stabile RUN-ID, Beleg-/Positionsbezug, Ausgabe, Fach, Plan, bestätigte Menge, Entnahme, Überschuss, offene Menge, Buchungsstatus und Operationsreferenz speichern. Das operative Journal überlebt den Wechsel der fünf sichtbaren Tabs. Korrekturen als nachvollziehbare Ergänzungen. Bei fehlenden Altinformationen „damals nicht erfasst“ anzeigen. Auch ein Abbruch vor der ersten Rechnung mit bestätigtem Druck braucht ein wiederauffindbares Ergebnis.

**Sonderfälle** — Bei Vorkasse Abgang zur finalen Rechnung beibehalten, Packauftrag erst bei Versandfreigabe. Gebundene Ware bis dahin separat kennzeichnen. Bei späterer Bezahlung, Nachlieferung, erneutem Label, Fortsetzung oder direktem Wix-Fulfillment keinen zweiten Verkauf buchen. Mengenbezogene Stornos und Gutschriften gemäß bestehender November-Regel automatisch, höchstens bis zur ursprünglichen Verkaufsmenge, zurückbuchen. Die reine Wertgutschrift bewegt null Stück. Schäden oder fehlende Rücksendung getrennt korrigieren. Ist die Zuordnung unklar, bleibt ein offener Prüffall.

### Individuelle Alarme ohne Meldungsflut

**Aus / Fix / Automatik** je Variante. Bei initialisiertem freien Bestand `≤ Meldepunkt` einen Fall je Variante und Lagerort anzeigen, bei 0 auf „leer“ wechseln. Oberhalb der Schwelle automatisch schließen. Kurzfristige Reservierungen im RUN sofort für die Vorschau berücksichtigen, Benachrichtigungen erst nach stabilem Abschluss auslösen. Auch nach Regeländerung, Korrektur und Wareneingang neu bewerten. Statuswechsel aktualisieren denselben Fall ohne doppelte Aufgabe. Keine Alarmierung aus einem fehlenden Bestandswert oder einem historischen RUN. Bei einem initialisierten Eigendruck zählt auch für den Alarm der tatsächliche Vorrat von 0, sofern der Alarm aktiv ist.

- **Eigenproduktion** bekommt keine automatische 50er-Schwelle. Einen fixen Wert oder „Aus“ vorschlagen. Auch bei deaktiviertem Alarm bleibt ein konkreter Auftragsmangel immer sichtbar.
- **Druckerei** kann die [Drei-Monats-Prognose](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/src/xw_office/services/product_hub/inventory_forecast.py#L29-L95) aus bis zu 60 vollständigen Monaten behalten. Den bestehenden Startwert 50 nur für diese Artikel und als vorläufigen Wert bei weniger als sechs vollen Verkaufsmonaten oder fehlendem Startdatum kenntlich machen. Fixwert inklusive 0 und „Aus“ bei jedem Worker-Lauf erhalten. Bei bekanntem Lieferzeitraum später Bedarf während Lieferzeit plus Sicherheitsbestand anbieten.
- **Auffüllen** separat nach der Auftragsplanung. Für ein gepflegtes Ziel oberhalb des Meldepunkts gilt `max(0, Ziel − frei nach RUN − verbindlich offene Zugänge)`. Bereits berücksichtigte Produktion nicht noch einmal abziehen. Bei 2 frei, Ziel 6 und 3 bestellt bleibt 1 vorzuschlagen. Ohne Ziel „Menge festlegen“ anbieten. Bestellte Menge und erwartete Lieferung nur als Vermerk bis zum Wareneingang führen.
- **Bedienung** über die bestehende Schaltfläche „Lageralarme (n)“. Fehlmenge vor niedrigem Bestand, dann Fach. **Markierte nachdrucken** oder **Bestellung vormerken**, Mengen vor Ausführung zeigen. Während eine Bestellung offen ist, diese im selben Fall anzeigen. Graph-Aufgabe nur auf Klick, vorhandene Outbox und Aufgabenkennung gegen doppelte Meldungen absichern. Keine neue automatische Mail.

## 6. Arbeitspakete für Codex

Ziel ist die funktionierende native PySide6-App mit kleinem Pflegeaufwand. Die automatische, verkaufsbasierte Empfehlung je SKU aus Abschnitt 2 gehört zum ersten Ausbau. Neue Shop-Synchronisierung, zusätzliche Lager, Web-Redesign und automatische Lieferantenbestellungen liegen außerhalb dieses Auftrags.

**Entscheidungsspielraum für GPT-6.2** — Untersuche den aktuellen Code und setze eigene sinnvolle Verbesserungen innerhalb des Auftrags selbständig um. Du darfst Architektur, Rechenverfahren, Parameter, UI, Tests und Reihenfolge der Arbeitspakete anpassen, wenn das Ergebnis dadurch leichter zu pflegen, verlässlicher oder einfacher zu bedienen ist. Vergleiche bei Änderungen am Vorschlagsverfahren die Ergebnisse mit der beschriebenen Startregel. Dokumentiere wesentliche Abweichungen und deren Nutzen kurz. Die fachlichen Ziele, einmalige Buchungen, Schutz manueller Entscheidungen, geprüfte Migration und Grenzen für Produktivaktionen bleiben verbindlich.

### P0 · Ausgangslage absichern

- [ ] [AGENTS.md](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/AGENTS.md), [Testregeln](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/docs/TEST_TOOLS.md) und aktuellen Stand lesen. Mit sauberem Arbeitsbaum `main` per Fast-Forward aktualisieren. Vor Codeänderungen CodeScene nach Repo-Regel einsetzen. Bestehende Tests für manuellen Druck und deaktivierte Bestandsführung als Kompatibilitätsfälle erhalten.
- [ ] Mit Testdaten zuerst die Widersprüche aus Abschnitt 3 reproduzieren. Alle Lagerleser und -schreiber einschließlich Wiederaufnahme, Vorkasse, direktem Fulfillment, Worker, Produkten und Druckcenter erfassen. Dem bestehenden Dienst eine einheitliche Betriebsart geben. Widersprüchliche Schalter dürfen keine parallelen Buchungen erlauben.

### P1 · Eine Buchung je Vorgang und Unabhängigkeit vom Add-on

- [ ] Im internen Betrieb ausschließlich die Positionsbuchung für endgültige Rechnungen nutzen. Auch [Resume](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/src/xw_office/services/invoice_processing/service.py#L2878-L2914), [Vorkasse](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/src/xw_office/services/invoice_processing/service.py#L4182-L4186), [Nachlauf](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/src/xw_office/ui/modules/rechnungen/tagesgeschaeft_view.py#L2393-L2426), [direktes Wix-Fulfillment](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/src/xw_office/services/inventory/service.py#L1046-L1078) und den externen Belegimport abdecken. Im Nachlauf nur berichten oder fehlende Positionsbuchungen mit derselben Identität reparieren. Vorhandene historische Schlüssel erkennen und vor einer erneuten Buchung abgleichen.
- [ ] Lokale Druckclaims über die eindeutige Hub-Variante ermöglichen. Bestandspflege und Produktion dürfen ohne sevdesk-Lagerfunktion laufen. Kein externes Anlegen eines Artikels allein für einen lokalen Druck. Eigenständige Druckcenter-Artikel ohne Lagerbezug bleiben ungebucht. **Drucken + Bestand** ist eine eindeutige Produktionsaktion. Test- und Probedrucke bleiben getrennt.
- [ ] Interne Bestandsführung und Kanalprojektionen unabhängig absichern. Im internen Modus keine sevdesk-Stock-GETs/-PUTs, kein Wix-Bestandswrite und kein Legacy-Spiegel. Auch CLI, Worker, Abgleich, Alarmberechnung und Artikelimport berücksichtigen. Ausgehende Projektionen müssen zusätzlich je Kanal ausdrücklich aktiviert sein. Die bestehende Belegintegration bleibt funktionsfähig.

### P2 · Regeln, automatische Mindestdruckmenge und Pflege

- [ ] Gemeinsamen Planer mit Mengeninvarianten und Belegzuordnung implementieren. Bestehende Adapter als dünne Aufrufer behalten. Erst nach gemeinsamer Planung auf Positionen verteilen. Den globalen Puffer im neuen Modus nicht zusätzlich anwenden. Verfügbarkeits- und Reservierungsprüfung bei konkurrierenden PCs absichern.
- [ ] Produkte, Schnellkorrektur, Mehrfachpflege und Alarmdialog aus Abschnitt 5 umsetzen. Vorhandene Tabellen zuerst nutzen. Nur erforderliche additive, rückwärtskompatible Migrationen ab dem tatsächlichen Alembic-Head erstellen. Altdatenkonflikte im lesenden Probelauf ausweisen. Keine Bestandsänderung durch das Speichern von Regeln.
- [ ] Die Empfehlung aus Abschnitt 2 im bestehenden Worker mit dem echten sevdesk-Belegabruf verbinden. Mit denselben normalisierten Eingaben einen rein lesenden Probelauf ermöglichen. Vorschläge unabhängig von der Alarmprognose aktualisieren. Weder ein aktives Inventar-Add-on noch ein ausgelöster Lageralarm dürfen Voraussetzung sein.
- [ ] Vergleich, Begründung und Datenstand in der Produktpflege anzeigen. Einzelübernahme, Sammelvorschau, Fixierung und Schutz vor veralteten Vorschlägen implementieren. Nach Übernahme die aktive Mindestmenge in allen künftigen Druckwegen berücksichtigen.

### P3 · START und LAST RUN verbinden

- [ ] In `tagesgeschaeft_view.py` den Start nach endgültiger Auswahl mit dem Plan und dem vorhandenen bestätigten Druckpfad verbinden. Sicheren Teilerfolg auch für Sammeldruck und Nachdruck umsetzen. `print_products` ist eine Absicht. Erst das Ergebnis je Ausgabe ist ein Drucknachweis.
- [ ] In `rechnungen/view.py`, `print_run_history.py` und `services/invoice_processing/run_history.py` die Packliste aus Abschnitt 1 umsetzen. Das aktuelle Schema 4 kompatibel erweitern. Ein älterer PC oder verzögertes Neuladen darf neuere Ergebnisse nicht überschreiben. Für parallele Schreibvorgänge Versionen und Lebenszyklus testen.
- [ ] Keine blockierenden Netz- oder Datenbankaufrufe im Qt-Hauptthread. Varianten und Bestände gesammelt laden, nach Buchung gezielt aktualisieren. Dialoge nur für Entscheidungen oder Fehler.

### P4 · Umstellung testen und absichern

- [ ] [Betriebscheckliste](../docs/product_hub/INVENTORY_OPERATIONS_CHECKLIST.md), [Worker](../docs/product_hub/INVENTORY_WORKER.md) und [Readiness-CLI](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/scripts/product_hub/check_inventory_cutover.py) für den internen Betrieb ergänzen. Die Worker-Doku nennt am 17.12. offene Abgleichfälle. Vor einer Umstellung neu erheben. Bei ausgeschalteten Projektionen deren Nichtausführung testen. Die freigegebene Erstbelegung gemäß Abschnitt 5 ersetzt die bisher vorgesehene vollständige Eröffnungszählung. Echte Belegkonflikte und unklare Varianten bleiben für die betroffenen Positionen gesperrt. Weder alte sevdesk-Lagerzahlen noch eine Zählung sämtlicher Titel sind Voraussetzung für den Start.
- [ ] [Manuelle Prüfpunkte](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/src/xw_office/services/product_hub/inventory.py#L779-L809) können heute `eligible` dauerhaft auf falsch halten. Die Freigabe für P5 liegt vor. Backup, Wiederherstellbarkeit, Vergleichslauf und Rückweg mit überprüfbaren Nachweisen dokumentieren. Keinen Prüfpunkt pauschal auf grün setzen.
- [ ] Geführte Inventur mit bestätigter Null, unveränderlicher Zuordnung und Abgleich konkurrierender Bewegungen testen. Bei Bewegung seit Zählung neu zählen oder nachvollziehbar fortschreiben. Der [heutige Feedbeginn am Folgetag](https://github.com/XeisWorks/XW-Office/blob/5d9a2a14406624a63b3a17c93f85d30dd4523608/src/xw_office/services/product_hub/inventory_count.py#L182-L193) benötigt einen abgestimmten Tagesabschluss. Bei untertägigem Start die Lücke bis Mitternacht explizit schließen. Einen Teil-Recount nie zum neuen globalen Stichtag machen.
- [ ] Lokaler Probelauf mit Testdaten für einen vollständigen Bestandstag samt Neustart, Wiederholung, Abbruch, Worker und Wiederherstellung. Danach kurze Betriebsanleitung mit Bestandsquelle, aktivierten Schaltern, Erstbelegung, späterer Zählung und Rückweg ergänzen. Bei Rücknahme zuerst neue Buchungen anhalten, seit dem Stichtag erfolgte Änderungen sichern und abgleichen. Keine alte Kopie über neue Bewegungen schreiben.

### P5 · Railway produktiv ausrollen und live prüfen

**Freigabe erteilt.** Nach erfolgreichen Tests darf und soll GPT-6.2 den geprüften Stand selbständig auf Railway in `production` bereitstellen, die benötigten kompatiblen Migrationen und die Erstbestände aus Abschnitt 5 anwenden, den internen Lagerbetrieb aktivieren und das Ergebnis live überprüfen. Dafür ist keine weitere Freigaberunde vorgesehen.

1. **Ziel und Rückweg sichern.** Im bestehenden Railway-Projekt `XW-Office` die Zuordnung von `XW-Product-Hub` und `xw-inventory-worker` zu `XeisWorks/XW-Office` auf `main` sowie ihre gemeinsame Datenbank verifizieren. Nur betroffene Dienste ausrollen. Vor Änderungen bisherigen funktionierenden Stand, DB-Revision und Schalter festhalten. Vor Produktivmigration oder Erstanlage ein aktuelles Backup und einen geprüften Wiederherstellungsweg sicherstellen. Keine fremden ausstehenden Änderungen übernehmen.
2. **Getesteten Commit ausrollen.** Vor dem Push prüfen, ob `main` automatisch deployt. In diesem Fall den identischen Commit vorab testen und die schreibende Umstellung bis zum erfolgreichen Abschluss der relevanten CI-Prüfungen getrennt halten. Auf `main` ohne Force pushen, Commit und CI prüfen. Den automatischen Deploy des geprüften Commits überwachen oder ihn bei Bedarf gezielt auslösen. Keine doppelten Deployments. Die native PySide6-App separat mit demselben Stand prüfen. Ein Web-Deploy aktualisiert keine Windows-Installation.
3. **Bestand umstellen.** Migration und Erstinitialisierung genau einmal koordiniert ausführen. Beim Übergang alte Schreiber und überlappende Worker-Läufe ausschließen. Nach den Prüfungen aus P4 die gemeinsame interne Bestandsführung für kompatible Clients aktivieren. Wenn ein PC noch nicht aktualisiert ist, den alten Schreibweg gegen parallele Buchungen absichern. Kanalprojektionen ausgeschaltet lassen. Den Worker mit seinem bestehenden Zeitplan und Startkommando erhalten.
4. **Live-Nachweis führen.** Deployment-Status und Commit beider betroffener Dienste kontrollieren. Auf der bestätigten Hub-Domain [Healthcheck](https://products.xeisworks.at/health) mit HTTP 200, `status=ok` und passender `build_sha` prüfen. Authentifiziert die [Inventar-API](../src/xw_office/web/routers/inventory.py) über `GET /api/v1/inventory/summary` und repräsentative Varianten abfragen. Initialisierungsbericht mit Journal und aktuellem Saldo abgleichen. Bei einem zweiten Probelauf müssen für bereits initialisierte Varianten null neue Buchungen anstehen. ∞, Regalmenge, Empfehlungen und Alarme überprüfen. Den produktiven Worker mit einem rein lesenden Prüflauf derselben Version oder einem regulären abgeschlossenen Lauf nachweisen. Ein erfolgreicher Build allein belegt keinen erfolgreichen Worker-Lauf. Fehlende Nachweise offen benennen.
5. **Fehler beheben und nachprüfen.** Logs auf neue Fehler kontrollieren. Bei einer Regression betroffene Schreibwege anhalten, Ursache beheben, erneut testen, ausrollen und nachprüfen. Falls nötig zur letzten kompatiblen Version zurückkehren. Bereits gebuchte Bewegungen erhalten. Keine echte Testrechnung, Bestellung, Druckausgabe, Kundenmail oder externe Bestandsänderung erzeugen. Im Abschlussbericht Commit, CI, Deployments, Live-Prüfungen, Anzahl je Startwert, erhaltene Bestände, offene Fälle und ggf. noch erforderliche Desktop-Updates nennen. Keine Zugangsdaten oder Kundendaten ausgeben.

## 7. Abnahme

| Prüffall | Erwartung im internen Modus |
|---|---|
| Neue reguläre Lager-SKU im Startbestand, zwei gleichzeitige Initialisierungen | Genau eine Eröffnung über 150. Nach Verkauf von 1 und erneutem Deploy bleiben 149. Ein späterer Abverkauf auf 0 löst keine neue Eröffnung aus. |
| Neue POD-SKU ohne Vordrucke und mit Mindestmenge 3 | Anzeige ∞ und Regal 0. Bei Bedarf 1 werden 3 gedruckt. Danach ∞ und Regal 2. Kein unbegrenzter Wert im Journal. |
| Bereits gezählte 0, 17 belegte Stück, leere Zeile nur durch Schwellenpflege, Digitalartikel | 0 und 17 bleiben erhalten. Leere reguläre Bestandszeile erhält einmalig 150. Digital bleibt ohne Lagerbewegung. |
| Historie vor dem Start und neue Verkäufe nach dem Stichtag | Historie fließt in die Vorschläge ein. Der Worker zieht nur neue, noch nicht gebuchte Verkäufe ab. |
| Deployment und Live-Kontrolle | Geprüfte Version läuft, API erreichbar, Worker-Funktion belegt, Eröffnungen mit Journal abgeglichen. In isolierter Umgebung auch Abbruch, Wiederanlauf und Rückweg testen. |
| 0 im Regal, 1 bestellt, Mindestmenge 3 | +3 Produktion, −1 Verkauf, 1 vom Drucker, 2 einlagern. Die nächsten zwei Einzelverkäufe drucken nichts. |
| 1 im Regal, 3 bestellt | 1 holen, 3 drucken, davon 2 versenden, 1 einlagern. Endbestand 1. |
| 0 im Regal, 4 bestellt | Im Mindestmodus 4 drucken, im Vielfachmodus 6. Manuelle Eingabe bleibt sichtbar. |
| 3 vorhanden, 2 fremd reserviert, 2 bestellt | 1 frei, 1 fehlt. Keine doppelte Zuteilung bei zwei PCs. |
| 1 Druckereiheft vorhanden, 2 bestellt | Kein lokaler Druck. 1 fehlt, betroffene Rechnung bleibt offen. Andere vollständig versorgte Belege laufen weiter. |
| Gleiche SKU auf zwei Positionen, mehrere Belege, START SELECTED | Nur die freigegebene Auswahl bündeln. Ein Druckvorgang pro identischer Ausgabe. Varianten und unterschiedliche `XW-010`-Titel getrennt halten. |
| Entwurf, gesperrte Vorkasse, Digitalartikel, fehlendes Mapping | Keine unberechtigte Bewegung. Unklare physische Position sichtbar klären. |
| `stockEnabled=false` in sevdesk, lokal aktiv | Interne Produktion und Verkauf funktionieren. Ohne lokale Führung bleibt manueller Druck ohne Buchung möglich. Keine externen Lageraufrufe. |
| 2 von 3 Exemplaren bestätigt, dann Fehler | +2, Rest offen. Nur vollständige Hefte zählen. Bei Bedarf 1 ist der Auftrag gedeckt, bei Bedarf 3 bleibt 1 offen. |
| Druck erfolgreich, Buchung oder Rechnungsfreigabe scheitert | Keine erneute Ausgabe auf Retry. Offene Arbeit bleibt nach Neustart sichtbar. Kein Verkauf bei nicht finaler Rechnung. |
| START, Vorkasse, Wiederaufnahme, Worker-Replay, direktes Fulfillment | Pro Belegposition genau ein Nettoabgang. Auch bei zwei PCs, gedoppelten Events und späterem Labeldruck. |
| 6 Verkäufe zu je 1 an den Tagen 0, 40, 80, 120, 160, 200 im vollständigen Jahr, Startbestand 0 | Referenzregel aus Abschnitt 2 ergibt Mindestmenge 3, zwei statt sechs Starts, Rest 0. Ein einzelner Verkauf von 6 Stück ergibt vorläufig 1. |
| Zwei Stimmen desselben Werks, doppelter Import, Teilgutschrift, Entwurf, Wertgutschrift | Getrennte Vorschläge, nur eindeutige finale Nettostückzahlen. Keine Doppelzählung oder Veränderung des Lagerjournals. |
| Neuanlage, echter Nullabsatz, Ausfall der Quelle, nachgereichte Korrektur | Wenig Nachfrage von fehlenden Daten unterscheiden. Keine Überschreibung bei Teilausfall. Nach erfolgreicher Korrektur neu berechnen. |
| Fixierte 2, Vorschlag 3, Sammelübernahme, Neustart | Fixwert bleibt 2. Nur bestätigte freie Varianten ändern sich. Erst ein künftiger Engpass nutzt die neue Regel. Keine automatische Produktion. |
| Alarm 2, Bestand 3 → 2 → 0 → 3 | Ein Fall, Schwere wechselt, dann geschlossen. Fix 0 und Aus bleiben nach Prognoselauf erhalten. Keine doppelte Task. |
| Inventur, Wareneingang, Fehldruck, Teilgutschrift, Wertgutschrift | Nur bestätigte Differenz einmal buchen. Rückmenge begrenzen, Wertkorrektur ändert den Bestand nicht. |
| Neustart, alte Snapshots, sechster RUN, verspätete Antwort | Historische Herkunft bleibt korrekt. Keine Neuberechnung aus heutigem Bestand. Offene Ausnahmen bleiben erreichbar. |

**Prüfprogramm** — Repository-lokale `.venv` verwenden. Vorhandene Tests in `tests/unit` zu `inventory*`, `invoice_inventory*`, `invoice_processing*`, `open_print_plan`, `print_decision*`, `rechnungen_product_print`, `sevdesk*inventory*`, `product_hub_inventory*`, `print_jobs`, `spooler_confirmation` und `start_run_history_recovery` gezielt erweitern. Echte Parallelität mit `tests/integration/test_invoice_inventory_postgres.py` in isoliertem PostgreSQL prüfen. Native `pytest-qt`-Tests in `tests/ui/test_rechnungen_view_smoke.py`, `test_inventory_alerts_dialog.py` und `test_inventory_count_dialog.py` ergänzen. Kompakte Fenster, lange Titel, Tastatur, Scrollen und 100/125/150 % DPI mit lokalen Screenshots kontrollieren. Ruff, mypy, CodeScene und Repo-Freigabeprüfungen durchführen. Ausgelassene Prüfungen mit Grund und Ersatznachweis kennzeichnen.

## 8. Goal für die Codex-Extension

~~~text
Setze in XeisWorks/XW-Office den Plan
markdowns/XW-Office_Bestand_und_Nachdruck_2026-12-28.md
vollständig um (P0–P5 und Abnahme). Beachte AGENTS.md.

Nutze das Hub-Journal ohne sevdesk Inventar. Sichere genau eine
Buchung je Vorgang, individuelle Alarme, manuellen Druck und
die Packliste in LAST RUN. Ermittle je SKU automatisch die
optimale Mindestdruckmenge aus echten sevdesk-Verkäufen.
Erkläre die Vorschläge und schütze manuelle Regeln.

Initialisiere einmalig 150 Stück je regulärer Lager-SKU.
Eigendrucke sind ∞ herstellbar, der Regalbestand zählt separat
und startet ohne vorhandenen Vorrat bei 0. Bewahre bestehende
Bestände einschließlich gezählter Null.

Eigene sinnvolle Verbesserungen darfst du selbständig umsetzen.
Teste mit isolierten Daten, PostgreSQL und nativer Qt-Oberfläche.
Nach erfolgreichen Tests auf main committen, ohne Force pushen
und die CI prüfen.

Du hast die ausdrückliche Freigabe, nach erfolgreichen Prüfungen
selbständig auf Railway production zu deployen, nach Backup
die nötigen kompatiblen Migrationen und Erstbestände anzuwenden
und die interne Bestandsführung zu aktivieren. Prüfe live
Commit, Healthcheck, API, Worker und Bestände. Behebe Fehler,
teste erneut und berichte kurz. Keine echten Testdrucke, Mails,
Bestellungen oder externen Bestandsänderungen auslösen.
~~~
