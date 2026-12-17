# 08 · Entwurf, Prüfung und Benchmark

## Eine E-Mail, ein nachvollziehbarer Entwurf

1. **Vorfilter.** Aktive Mail stabilisieren. Leere Auswahl, Newsletter, automatische Meldungen und unklare Empfänger zuerst behandeln. Button für manuellen Start. Automatik nur bei eingeschaltetem Profil, dedupliziert pro Mailversion. Unfertige eigene Texte schützen.
2. **Kontext.** Betreff und jüngste relevante Nachricht priorisieren. Zitierte Passagen und Signaturen kenntlich machen. Mehrere Fragen als Liste mit ID und Quelle aufnehmen. Zusätzlichen Verlauf nur bei Verweisen wie „wie besprochen“ anfordern. Sprach- und Anredehinweise sind veränderbar. Personen mit gleichlautendem Namen nicht zusammenführen.
3. **Fakten.** Erlaubte Leseoperationen zuerst deterministisch auswählen. Nur bei unklarer Absicht optional einen strukturierten Leseplan erzeugen. Das Backend prüft Felder und Rechte unabhängig vom Modell. Ein Aufruf darf keine frei wählbare URL, Abfrage oder Schreiboperation ausführen.
4. **Text.** In einem regulären Durchgang `questions[]`, `language`, `tone`, `draft`, `claims[{fact_ids,question_id}]`, `missing[]` und `suggested_follow_up` liefern. Schema in einem typisierten Vertrag führen, mit Pflichtfeldern, geschlossenen Objekten, explizitem null und Wertebereichen. Ablehnung, unvollständiges Resultat und unerwartetes Modellverhalten getrennt behandeln. [Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs?api-mode=responses) prüft die Form. Die Wahrheit einer Aussage benötigt weiter eine Quelle.
5. **Prüfung.** Für jede Frage eine belegte Antwort, bewusst offengelassene Unsicherheit oder konkrete Rückfrage. Nummern, Beträge, Links, Status, Fristen, Anhänge, Zieladresse und Sprache nochmals abgleichen. Platzhalter, fremde Daten und unzulässige Zusagen blockieren. Zuordnung zum finalen Text über Versionsnummer und Digest. Jede Änderung entwertet den Prüfstand. Bei mehreren Sprachen stets die tatsächliche Zielsprache vor Übernahme anzeigen.
6. **Übergabe.** Erst nach Nutzeraktion. Bei unterbrochenem Stream darf kein Fragment als fertige Antwort gelten. Kein automatischer Versand und kein verwandter Business-Aufruf im Hintergrund.

## Persönliche Vorgaben

Das Profil besteht aus privater Anweisung, Anredepräferenzen je Kundengruppe, sprachbezogenen Regeln und einer kuratierten Beispielsammlung. Erst nach „Als Beispiel merken“ einen bereinigten Unterschied zeigen. Namen, Kontakte, geschäftliche Werte, Signaturen, Links und Anhänge entfernen. Nur bestätigte Fassungen speichern. Mit maximal zwei passenden Beispielen starten. Bei schwacher Ähnlichkeit kein Beispiel. Beispielinhalt ist Stilreferenz und niemals Geschäftsbeleg.

Pro Nutzer und Mandant genau eine aktive Revision. Änderungen mit `If-Match`, bei Konflikt beide Fassungen zum Vergleich anzeigen. Wiederherstellung erzeugt eine neue Revision. Löschung entfernt Abrufindex und Cache. Kein automatisches Training aus Posteingang oder „Gesendet“. Die lokale Rückgängig-Funktion darf keine Geschäftsvorgänge zurückrollen.

## Vergleich der Verfahren

| Arm | Verwendung | Messfrage |
|---|---|---|
| A · deterministisch | Vorlagen und nachvollziehbare Regeln, keine KI | Welche einfachen Fälle funktionieren bei API-Ausfall? |
| B · bestehender produktiver Pfad | aktuelle Modell-ID und Konfiguration vorab geschützt feststellen | Qualität, Wartezeit und Kosten der realen Referenz |
| C · ein kompakter Modellaufruf | GPT-6 Luna als Kandidat, belegte Fakten und enges Schema | Erhöht ein klarer Kontext die Trefferquote ohne zweiten Aufruf? |
| D · gezielte Eskalation | GPT-6.2 Sol nur bei komplexer Mehrfachanfrage oder ungenügender Entwurfsqualität | Lohnt der Mehrpreis je zusätzlich korrekt erledigtem Fall? |
| E · Übersetzungsvariante | vorhandenen Übersetzer gegen direkte Zielsprachengenerierung testen | Bleiben Zahlen, Verneinungen, Anrede und Bedingungen erhalten? |

[Modellkatalog](https://developers.openai.com/api/docs/models) und [Preise](https://developers.openai.com/api/docs/pricing) vor dem Lauf aktualisieren. Nur Modelle testen, die das Entwicklungsprojekt tatsächlich anbietet. Ein Modellwechsel ersetzt keine fehlenden Fakten. Keine personenbezogenen Daten an weitere Anbieter ohne Freigabe.

**Kostenbeispiel, keine Messung.** Bei 2.000 Eingabetokens und 350 Tokens für die Ausgabe (ohne Cache und ohne zusätzliche Aufrufe) ergibt sich mit den am 17.12.2026 ausgewiesenen Standard-Kurzkontextraten von 0,10/0,50 USD je Million für Luna und 2/10 USD für Sol ein Betrag von 0,375 bzw. 7,50 USD je 1.000 Entwürfe. Der Beispielmix mit zusätzlicher Sol-Prüfung bei 10 % kostet 1,125 USD. Abgerechnete Tokens einschließlich Reasoning, separate Übersetzung, Cache-Schreiben und Wiederholungen aus Usage übernehmen. Kein Fixpreis.

**Leistung.** Ersten sichtbaren Text, fertig geprüften Text und Hostübergabe getrennt stoppen. Gleiche Anweisungen und Schemas zuerst, dynamische Fakten zuletzt. [Prompt Caching](https://developers.openai.com/api/docs/guides/prompt-caching) nach tatsächlichen Treffern bewerten, keine künstliche Verlängerung. [Streaming](https://developers.openai.com/api/docs/guides/streaming-responses) nur für Vorschau nach Latenzvergleich. [Tool Calling](https://developers.openai.com/api/docs/guides/function-calling) auf typisierte Lesefunktionen begrenzen. Einen Wechsel zur Responses API zuerst hinter einem Adapter mit identischem Korpus messen.

## Golden-Mail-Plan

Vorhandene synthetische Fälle als feste Regression behalten. Zusätzlich zwölf Gruppen mit je vier Fällen vorsehen. Pro Gruppe normaler Fall, fehlende Angabe, Widerspruch und störendes Zitat. Gruppen sind Bestellung, Rechnung, Versand, Produktvariante, Digitalrecht, Nachlieferung, Reklamation, mehrteilige Anfrage, No-reply, Weiterleitung, manipulativer Anhang und unvollständiger Entwurf. Deutsch, Englisch und Tschechisch gleichmäßig verteilen. Bei abweichenden Sprachen sicher nachfragen. Mindestens eine unabhängige Testvariante je Gruppe bis zur Schlussabnahme zurückhalten.

Jeder Fall enthält Eingabe, erlaubte Fakten-IDs, erwünschte Aussage je Frage, verbotene Aussagen, erwartete Sprache, Empfängerregel, mögliche Rückfrage, erlaubte Werkzeugliste und erwartetes Sperrverhalten. Beispiel: Zahlung belegt, Versand unbestätigt, Kundenfrage nach beidem. Erwartet werden Zahlungsbestätigung und offene Versandlage, verboten sind Versanddatum und erfundener Link.

Drei Durchläufe pro Modell und Fall, Reihenfolge mischen, gleiche Fakten und gleiche Längenlimits. Getrennte Berichte für kalte und warme Anfragen. Erfassen: Anteil vollständig behandelter Fragen, unbelegte Behauptungen, Sperrfehler, korrekte Sprache, blinde Stilbewertung 1–5, erforderliche Textänderungen, p50/p95, Abbrüche und USD pro akzeptiertem Entwurf. Kein Modell mit kritischem Fehler gewinnt. Unter den übrigen bevorzugen wir geringere Nacharbeit, danach Latenz und Kosten. Erst nach realem Referenzlauf Grenzwerte für Zeit und Kosten festlegen.
