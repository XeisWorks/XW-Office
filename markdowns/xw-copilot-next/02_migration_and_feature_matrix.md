# 02 · Erhaltungs- und Migrationsmatrix

Die Tabelle dokumentiert den Nachweis **im öffentlichen Zielbaum** und den empfohlenen Verantwortungsbereich. Für B gelten die privaten Herkunfts- und Vergleichsbelege. „Offen“ bezeichnet fehlenden Gleichwertigkeitsnachweis, auch wenn anderswo bereits Code existiert. Aufwand in Personentagen für Anpassung und lokale Tests, ohne Freigabewartezeiten. Die Schätzungen überschneiden sich mit dem Arbeitsplan.

| Funktion | Nachweis in Office | Ziel und Wiederverwendung | Aufwand | Risiko und Abnahme |
|---|---|---|---:|---|
| Einstellungen | A, JSON | Office als Verwaltungsansicht, persönliches Profil separat | 1–2 | Konflikt zweier PCs, T08 |
| Bausteine | A, JSON und Platzhalter | Fachvorlagen exportierbar, persönliche Auswahl privat | 1–2 | Versionskonflikt, T08 |
| Lokaler Eingang | A, optional | isolieren, nur lokale Diagnose | 1 | Signatur und Modus, T04 |
| Outlook-Lesen | C, Betreff und Nachrichtenkörper | gemeinsamer Hostvertrag, eigener B-Adapter | 1–2 | Postfachwechsel, T02 |
| Antwort oder Einfügen | D, Classic-Entwurf | Office.js im Mailclient, COM für Desktop erhalten | 2–3 | Verlust der Signatur, T03 |
| Automatischer Vorschlag | B offen | privater Maildienst, pro Nutzer aktivierbar | 1–2 | veraltetes Ergebnis, T02 |
| Persönliche Beispiele | B offen | privates Profil mit Revision, selektive Freigabe | 2–3 | Fremddaten, T08 |
| Stil, Übersetzung und Verlauf | B offen | Editor mit temporären Versionen | 2–3 | falsche Zielsprache, T03 |
| Abschlussprüfung und No-reply | B offen | letzte Textversion und Empfänger prüfen | 2 | veraltetes Prüfergebnis, T07 |
| Graph-Verlauf | D, zweckgebundene Leser | minimaler Mailkontext, getrennte Autorisierung | 2 | Delegation, T05 |
| Wix-Zuordnung | C, Router und Repository | Office führt, B zeigt und verlinkt | 2–3 | Mehrdeutigkeit, T06 |
| START und Notizen | C/D, revisionsgebunden | unverändert in Office | 1 | Parallelbearbeitung, T09 |
| Rechnung und Zahlung | A, C, Fachclients | gezielte Leseprojektion in Office | 2 | offene Gutschrift, T06 |
| Produkt und Verfügbarkeit | Product Hub, Wix | bestehende Variantenlogik und frische Quellen | 2 | falsche Ausgabe, T06 |
| Digitale Lizenz | Desktop-Fachworkflow | freigegebener Status, Übergabe an Fachdialog | 2 | unzulässiger Link, T06 |
| Nachlieferung | Aftercare | Status und Fälligkeit lesend | 1 | zweite Erfüllung, T09 |
| Reklamation, Gutschrift und Gutschein | Fachmodule nur teilweise deckungsgleich | getrennte Vorschläge, keine automatische Ausführung | 3–6 | Doppelbuchung, T12 |
| Aufgaben und Termine | kein Gleichwertigkeitsnachweis in C | optionaler Adapter mit Vorschau | 1–2 | Doppelanlage, T12 |
| Evaluation und UI | Fachtests für A/C/D | separate private Regression und Hostmatrix | 2–4 | Scheinsicherheit durch Mock, T10–T16 |

**Übernahmeregel.** Vor jeder Ablösung dieselben synthetischen Eingaben auf Bestand und Kandidat anwenden. Mit Abweichung, Begründung und Rückweg protokollieren. Erst wenn die unverzichtbaren Pfade gleichwertig oder sicherer sind, den alten Einstieg im Pilot ausblenden. Bei Fehlschlag Flag zurücksetzen. Keine automatischen Schreibtests gegen Produktivsysteme und keine Löschung historischer Quellen.
