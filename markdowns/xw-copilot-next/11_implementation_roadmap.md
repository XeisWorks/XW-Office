# 11 · Umsetzungsreihenfolge

Die Kennungen führen zu den jeweiligen Einträgen in [Arbeitsplan](implementation_plan.yaml), [Backlog](feature_backlog.yaml) und [Testmatrix](test_matrix.yaml). Die ersten zehn Pakete bilden den Pilot. P0 schützt korrekte Zuordnung und Betrieb, P1 bringt den täglichen Nutzen, P2 ergänzt Fachfälle, P3 bleibt ein Experiment. Die Aufwandsspannen sind Planungsannahmen für eine Person mit vorhandenen Zugängen. Schätzungen überlappen sich und enthalten keine Wartezeiten auf Konten oder Freigaben.

| Reihenfolge | Aufgabe | Ergebnis für die tägliche Arbeit |
|---|---|---|
| 1 · XWC-01 | Laufende und installierte Version identifizieren | Änderungen erreichen den richtigen Client. |
| 2 · XWC-02 | Ziel und Sprache nach jedem asynchronen Schritt prüfen | Wechsel zwischen zwei Mails bleibt sicher. |
| 3 · XWC-03 | Office-Start und Nutzerrechte verifizieren | Klarer Zustand bei fehlendem Host oder abgelaufener Sitzung. |
| 4 · XWC-04 | Simulation und echte Fakten trennen | Eine Vorschau kann nie zur Kundenzusage werden. |
| 5 · XWC-05 | Antworteditor mit einer sichtbaren Hauptaktion | Die häufigste Aktion benötigt weniger Suche. |
| 6 · XWC-06 | Gezielte Fachauskünfte mit Zeitstand | Weniger Wechsel zu Bestellung und Rechnung. |
| 7 · XWC-07 | Alle Fragen am finalen Text prüfen | Keine vergessene Teilfrage oder ungeprüfte Übersetzung. |
| 8 · XWC-08 | Bestätigte Beispiele und Profilversion | Persönlicher Ton bleibt über mehrere PCs konsistent. |
| 9 · XWC-09 | Bestellzuordnung als eigene Fachaktion | START erhält genau die geprüfte Nachricht. |
| 10 · XWC-10 | Pilot mit Rückweg abnehmen | Nachweis je Client und abschaltbare Neuerungen. |

## Erste lieferbare Schritte

- **Absicherung zuerst.** Reproduzierbare Tests der Zielbindung vor Änderung schreiben. Finale Zielsprache explizit anzeigen, „Ausstehend“ und „bereit“ nie gleichzeitig darstellen. Möglichkeit zum direkten Antworten erst nach erfolgreicher Prüfung aktivieren. Vorhandene Fehler im Ausgangsstand getrennt erfassen.
- **Oberfläche unabhängig vorbereiten.** Mit synthetischen Daten die drei Konzepte vergleichen. Nach den Schutzmaßnahmen den bevorzugten Entwurf hinter einem Flag einführen. Der Integrationspfad kann parallel rein lesend entstehen. Den Umfang nicht von einer noch fehlenden Staginganmeldung abhängig machen.
- **Erster vollständiger Durchstich.** Eine Testmail fragt nach Zahlung und Lieferung. Eindeutige Zuordnung, verifizierter Beleg, offener Versand, Entwurf mit beiden Antworten, kontrollierte Übergabe. Danach Mehrdeutigkeit, Sprachwechsel und Quellenausfall. Die Identität direkt vor der Übergabe erneut prüfen.
- **Fachlicher Ausbau.** Nach der Abnahme des Lesepfads XWC-11 für digitale Ausgaben und Nachlieferung sowie XWC-12 für Wiedervorlagen bewerten. XWC-13 nur bei nachweisbarem Mehrwert. Keine Freischaltung von Finanzaktionen über diesen Plan.

## Stopp und Rückweg

Falsche Mail, falscher Mandant, falsche Sprache ohne Warnung, verlorene Änderungen, unklare Nebeneffekte oder ungeschützte Daten stoppen den betroffenen Rollout. Automatik, Fremdkontext und Zuordnung separat deaktivierbar halten. Frühere sichere Version und bisherigen Bestellmail-Einstieg verfügbar lassen. Bei einer unsicheren Vorgängerversion auf manuelle Übergabe zurückfallen. Keine destruktive Rückmigration. Bei Ausfall externer Werkzeuge einen konkreten Blocker und Ersatzbeleg hinterlegen.
