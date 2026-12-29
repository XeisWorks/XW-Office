# RECHNUNGEN · Packlisten und Paketinhalt

Entscheidungsvorlage vom 29.12.2026 · Windows / PySide6 · Ist-Stand `f6e48b54`

[Analyse und Quellen](Analyse.md) · [Umsetzung und Abnahmetests](Umsetzung.yaml)

**Eine Packliste soll direkt aus der Rechnung möglich sein, auch für genau ein Paket.** Beim Nachschauen muss eine Suche nach einem Stück sofort alle zugehörigen Pakete zeigen, einschließlich späterer Lieferungen. Wenn Daten fehlen, soll klar sein, was noch geprüft werden muss.

## Einstieg ohne Umwege

Im Detail der ausgewählten Rechnung den bisherigen bedingten Platz „Sendungen & Packlisten“ als festen Einstieg **Pakete & Versand** verwenden. Bei schmaler Ansicht in die vorhandene Aktionsgruppe umbrechen. START bleibt die globale Hauptaktion. Kein zusätzliches Dashboard und keine neue Navigationsebene.

| Aufgabe | Weg ab ausgewählter Rechnung | Ziel |
|---|---|---|
| Erste Liste | Pakete & Versand → Packliste drucken | Zwei Klicks bei vollständigem, eindeutigem Auftrag und voreingestelltem Druckziel. Kein Label. |
| Nachsehen | Pakete & Versand | Ein Klick öffnet bei vorhandenen Belegen den Verlauf. Inhalt und Zeitpunkt des ausgewählten Pakets sind sichtbar. |
| Weitere Lieferung | Verlauf → Rest packen | Nur nachweislich noch frei verfügbare Mengen vorfüllen. Eine neue Sendung mit eigener Referenz anlegen. |
| Nur ein Dokument | PDF ▾ → Paketinhalt & Tracking oder Archivierte Packlisten | Bestehende Wege führen in denselben Verlauf bzw. direkt zum Original. Der Hauptklick auf PDF öffnet weiter die Rechnung. |
| Nur Label | Drucken → PLC-Label | Bestehende Sicherheitsabfrage und Schnellweg erhalten. Bei bereits geöffnetem Packentwurf genau diesen übernehmen. |

Bei unbekanntem Ladestand zunächst den Rahmen mit Rechnung und „Pakete werden geladen …“ anzeigen. Früh gewählte Ansicht und eingegebene Mengen bei späteren Antworten beibehalten. Bei Ladefehler **Erneut laden** anbieten. Ein Fehler ist keine leere Bestellung. Für nachweislich rein digitale Rechnungen genügt der Hinweis „Keine versandfähigen Artikel“. Vorhandene historische Belege bleiben erreichbar.

## 1 · Packen

![Vorgeschlagene Ansicht mit zwei Paketen, acht zugeteilten Stück und zwei Stück Rest](packen.png)

**Normalfall mit einem Paket.** Eine einzige Mengenspalte „Paket 1“ enthält alle sicher offenen physischen Stücke. Die Liste ist sofort prüfbar. Die rechte Seite nennt Stückzahl, Gewicht und Papierbedarf. Die vollständige Adresse, E-Mail, Transport, Tarife und Zoll erscheinen erst bei **Weiter zum PLC-Label**. Zurück erhält die Aufteilung. Eine fehlende Wiegung verhindert das Label, während eine eigenständige Liste bei eindeutiger Zuordnung „Gewicht nicht erfasst“ ausgeben darf. Keine Null- oder Fantasiegewichte.

**Mehrere Pakete.** „＋ Paket“ ergänzt eine leere Spalte. Eine Zeile lässt sich mit „Verschieben nach …“ samt Teilmenge umpacken. Mengen und Bonus bleiben bei einem Wechsel von zwei auf ein Paket erhalten oder die Änderung wird abgebrochen. Keine still verworfenen Spalten. Vor einer Neuverteilung steht eine Vorschau mit **Übernehmen** und **Abbrechen**. Bei fehlenden Gewichten gezielt betroffene Zeilen nennen. Die bisherigen Vorschläge mit zusammengehörigen SKUs, 11,2 kg Warenziel und 0,8 kg Reserve behalten. Zu schwere Gruppen manuell teilen. Tatsächliches Bruttogewicht inklusive Gratisware und Verpackung prüfen. Die heutige 12-kg-Prüfung für Mehrpakete ist eine lokale Regel und keine allgemeine Post-Tarifgrenze.

**Mengen direkt erklären.** „Offen“ bezeichnet die Basismenge vor diesem Entwurf. „Rest“ ist offen abzüglich aller zugeteilten Basisstücke. „Bestellt“, bisher zugeteilt und Quelle sind per Zeilendetail sichtbar. B2B-Eingabe `10+1` ergibt 10 angerechnete und 11 physische Stück. Für große Aufträge einen expliziten Befehl „Gratisstücke vorschlagen“ erst nach Prüfung der geltenden Bonusregel ergänzen. Keine automatische Zugabe.

| Situation | Verhalten im Entwurf |
|---|---|
| Vollständig | Kein Bestätigungsdialog. Eine Hauptaktion „Packliste drucken“. |
| Absichtliche Teilmenge, auch in Paket 1 | „2 × Alpenmarsch bleiben offen“ mit „Rest in Paket 1“ oder „Teillieferung bestätigen“. Bestätigung an die konkrete Verteilung binden. |
| Übermenge, leeres Zusatzpaket, ungültiger Bonus | Erste betroffene Zelle fokussieren. Ausgabe und Label sperren, Korrektur oder „Leeres Paket entfernen“ anbieten. Enter übergeht keine Warnung. |
| Historie unklar | Keine automatische Restverteilung. „Belege prüfen“ öffnet den Artikelabgleich. |
| Bereits gedruckt, unverändert | Beim Labelschritt „Packliste bereits eingereiht“ anzeigen. Kein zweiter automatischer Listenauftrag. Bewusster Nachdruck bleibt möglich. |
| Inhalt nach Druck geändert | „Packliste veraltet“ mit Versionsvergleich. Vor dem Label aktuelle Fassung prüfen. Frühere Version im Archiv belassen. |

**Druckregeln.** Vorschau erzeugt keinen Archivstand. Speichern und Drucken verwenden dieselbe geprüfte PDF-Version. Im bisherigen direkten Labelweg bleibt die Einzelpaketliste optional und der Mehrpaketdruck bei noch fehlender Liste automatisch. Die Beschriftung des letzten Schritts sagt genau, was ausgelöst wird, z. B. „Label erstellen und drucken“ mit ausgewiesener Packlistenoption. Nur eine explizite Aktion sendet an PLC. Status „eingereiht“ bis eine echte Druckbestätigung vorliegt.

**Auf Papier.** A5 quer mit zwei A6-Hälften, Schnittlinie und deutlich sichtbarer Paketnummer beibehalten. Oben „Paket 2 von 4“ und Referenz, darunter Rechnung, Gewicht und bei Fortsetzungen „Blatt 1 von 2“. Je Zeile Menge, vollständige SKU und umbrochener Titel, einschließlich Sondertiteln. Bei Platzmangel einen weiteren Abschnitt für dasselbe Paket beginnen. Vor dem Druck alle Seiten und jede Position prüfen. Zwei Seiten eines Pakets bleiben aufeinanderfolgend. Bei ungerader Abschnittszahl bleibt die letzte Hälfte frei. Keine internen Prüfhinweise, Preise oder fremden Paketpositionen auf der Beilage.

## 2 · Verlauf

![Drei Pakete aus zwei Sendungen mit Artikelinhalt, Code und belegten Zeiten](verlauf.png)

Links steht die neueste Sendung zuerst. Jede Gruppe zeigt Referenz, datierten Vorgang und Lieferart, soweit sicher bekannt. Paketzeilen nennen Nummer, Stückzahl, Inhaltsvorschau und letzten belegten Zustand. Rechts stehen alle Artikel, Gewicht, Code, Quellen und Zeiten **dieses** Pakets. Bei mehreren Paketen öffnet „Packliste der Sendung“ das gemeinsame PDF möglichst an der passenden Seite. „Label ansehen“ zeigt bei unklarer Zuordnung ausdrücklich das Sammeldokument. Ein Nachdruck verändert weder Inhalt noch Mengen.

Die erste Zeile beantwortet die Frage nach dem Versandzeitpunkt mit dem stärksten verfügbaren Beleg, etwa „Post-Annahme am 09.11. um 15:13 · XML“. Liegt nur eine elektronische Ankündigung vor, lautet sie „Angekündigt · Übergabe nicht belegt“. Bei einer Zustellung ohne bekannte Annahmezeit steht „Zugestellt am 10.11. · Annahmezeit unbekannt“. Ein einzelnes zugestelltes Paket setzt die übrigen Pakete derselben Sendung nie auf zugestellt.

- Suche innerhalb der Rechnung über vollständige SKU, Titel, Referenz oder Code. Bei mehreren Treffern alle Pakete erhalten, passende Artikel hervorheben. Beispiel „Bergklang“ findet beide Pakete der Teillieferung. Eine Suche nach einem unzugeordneten Code zeigt nur die Sendung.
- Filter „Alle“, „Zuordnung offen“, „Annahme offen“, „Zugestellt“, „Nur Archiv“. „Annahme offen“ heißt, dass ein Beleg fehlt. Daraus folgt keine Aussage über den tatsächlichen Transport. Ein zugestelltes Paket ohne Annahmeereignis bleibt zugestellt.
- Code fehlt bei mehreren Paketen. Direkt am ausgewählten Paket „Labelcode scannen“ anbieten. Paketnummer und Kurzinhalt bleiben sichtbar. Scanner oder Tastatur, dann bewusst bestätigen. Danach zum nächsten offenen Paket derselben Sendung springen. Fehler lassen das Eingabefeld fokussiert. Bestätigte Pakete aus der normalen Zuordnung entfernen.
- „Alle Ereignisse“ zeigt Rohcode, Grund, Ort, Dateinachweis und Herkunft. XML-Import meldet neue, bereits bekannte und nicht zugehörige Ereignisse getrennt. Nur Ereignisse passender Codes speichern. Zuordnungen, Auswahl, Suchbegriff und Scrollposition nach Aktualisierung erhalten.
- „Versanddatum laut Rechnung“ und Planung nur einmal am Rechnungskopf anzeigen. Nie auf alle Pakete übertragen. Empfang durch die Post, Annahme im Ausland und Zustellung sind getrennte Ereignisse. Eine elektronische Ankündigung genügt für keines davon. Ohne Import bleiben „Keine Postdaten“ und der offizielle Trackinglink bei sicher zugeordnetem Code.

## 3 · Artikelabgleich für Altbestellungen

![Synthetischer Altfall mit 50 dokumentierten und 50 ungeklärten Basisstücken](altfall.png)

**„Ohne Zuordnung“ ist kein Versandauftrag.** Der Einstieg „Belege prüfen“ gruppiert alle Dokumente der Rechnung, auch bei nur einem sichtbaren Label oder fehlendem Paketdatensatz. Ein historisches PDF lässt sich immer separat öffnen. In der ersten Ausbaustufe genügen Originale und „Historie lückenhaft“. Erst danach folgt der dargestellte manuelle Abgleich.

1. Beleg wählen und mit der Bestellung vergleichen. Daten aus älteren Listen nur als Vorschlag erfassen. Das vollständige SKU-Format einschließlich Punkten und führender Nullen erhalten. Bei mehreren passenden Positionen eine Auswahl verlangen.
2. Je Beleg Seite, Abschnitt, Paketnummer, Basis, Bonus und Bezug auf die Auftragszeile prüfen. Versionen desselben Belegs sind keine zusätzlichen Pakete. Zwei unterschiedliche PDFs können dieselbe Lieferung betreffen.
3. Bestätigte Dokumentzuordnung separat mit Quelle und Änderungsverlauf speichern. Reine Dateinamen, Reihenfolge, ähnliche Mengen oder nah beieinanderliegende Uhrzeiten beweisen keine Zuordnung. Kein automatischer Import alter Logs und keine rückwirkende Erzeugung von Postereignissen.
4. Eine tatsächlich erforderliche weitere Lieferung separat mit ausgewählten Mengen und Begründung freigeben. Der Abgleich allein bucht keinen Bestand, verändert keinen Wix-Status und löst weder PLC noch Druck aus.

## Darstellung und Bedienung

Die drei Bilder zeigen eigene Vorschläge mit fiktiven Daten. Basis sind der [Figma-Frame Rechnungen](https://www.figma.com/design/TgtMml4UAgu8oFstZKbAYo?node-id=23-403), der [Desktopstandard](../../docs/RECHNUNGEN_DESIGN.md) und die [Qt-Farbrollen](../../src/xw_office/ui/design_tokens.py). Den vorhandenen Qt-Stil für Dark Gold und Light Gold einsetzen. Messing markiert Hauptaktion und Fokus, Mint bestätigte Sachverhalte, Amber Prüfbedarf. Jede Bedeutung zusätzlich als Text. Keine rohen Datenbankstatus in der Hauptansicht.

- Zielgröße 1180 × 680 logische Pixel. Kopf und Aktionen bleiben sichtbar. Ab 960 × 600 Nebenspalte bei Platzmangel einklappen, Summen und Fehler oberhalb der Aktionen lassen. Bei noch kleinerer verfügbarer Arbeitsfläche die Fenstergröße begrenzen und Inhalte gezielt scrollen.
- Für zwei Pakete müssen Artikel, Offen, beide Pakete und Rest bei Zielgröße gleichzeitig sichtbar sein. Weitere Paketspalten scrollen unabhängig von Artikel und Rest. Zahlen rechts, Tabellengrundhöhe 28 px, Buttons 30 px gemäß Designstandard. Lange Titel in der Detailansicht vollständig lesbar. Keine zweite permanente Liste aller Titel unter der Tabelle.
- Tab wechselt Gruppen, Pfeile navigieren, Enter übernimmt die Zelle, Strg+F aktiviert die Suche, Esc verwirft zunächst die laufende Eingabe. Keine Standardtaste für PLC oder Nachdruck. Jede Zelle benennt Artikel, Paket und Menge für Screenreader.
- Zielwerte sind Abnahmekriterien, keine gemessenen Zeitersparnisse. Testpersonen sollen im synthetischen Beispiel nach einer SKU suchen, Paket und Zeitpunkt mit Quelle nennen und danach eine Teilmenge packen können. Falsche Zuordnung oder unbeabsichtigter Druck bedeutet Durchfallen.
