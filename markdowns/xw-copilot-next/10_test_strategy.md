# 10 · Abnahme ohne Scheinsicherheit

## Nachweise vom 17. Dezember 2026

| Prüfung | Ergebnis | Aussagegrenze |
|---|---|---|
| `node --test tests/unit/outlook_order_mail.test.cjs` | 2 von 2 bestanden | simulierter Host für mehrere Kandidaten und Mailwechsel |
| [Sicherheitsfunktionen](../../tests/unit/test_xw_copilot_security.py) | 7 von 7 direkt ausgeführt | isoliertes Modul, Paketinitialisierung ohne DB umgangen. Kein vollständiger pytest-Lauf. |
| Ausgeliefertes Bestellmail-XML | ID, Version, Quelle, Berechtigung und Read-Oberfläche mit Vorlage abgeglichen | kein Microsoft-Schemavalidator und keine Installation |
| Playwright Test am isolierten UX-Prototyp | 10 von 10 Kombinationen aus Breitenparameter und Farbschema, jeweils drei Konzepte und neun Ansichten | Zustandslogik mit DOM-Ersatz, keine Bildschirmmessung |
| Beschriftungen | rechnerischer Platzbedarf in [05](05_ui_ux_concept.md) | Schriftmetriken, kein gerendertes Browserlayout |
| Bestands-CI | Windows-Pytest-Schritt am Ausgangsstand fehlgeschlagen | Ursache gesondert untersuchen. Kein grüner Gesamtstand behauptet. |

Die vertrauliche Abnahmeakte enthält die getrennten Ergebnisse des Mailclientvergleichs. Eine vollständige visuelle Baseline aller Breiten, die native Outlook- und Qt-Abnahme, externes BrowserStack, PostgreSQL-Staging und ein Live-KI-Benchmark stehen aus. Die lokale Chromium-Installation war nicht verwendbar. Die öffentliche Oberfläche ließ sich separat lesend inspizieren.

## Vier getrennte Testspuren

1. **Mock.** Vitest prüft Zustandswechsel und Fehler. Playwright rendert die kompilierte Taskpane mit Office.js-Mock, synthetischen Antworten und gesperrtem Restnetz. Bei 280, 320, 360, 400, 480 px jeweils Read/Compose, hell/dunkel, 640 und 480 px Höhe. Auf Windows 11 mit Edge/Chrome in BrowserStack wiederholen. Keine anderen Cloud-Plattformen außer Android für eine begründete zusätzliche Webansicht.
2. **Outlook im Web.** Dedizierter Testtenant und echte Sideload-Installation. Sign-in, Delegation, Anheften, schnelle Mailwechsel, Antwort und Inline-Compose. Nie echte Login-Daten in Artefakten. Screenshots nach Bereinigung. BrowserStack-Mock zählt hierfür nicht.
3. **Native Windows-Clients.** Classic und neues Outlook einzeln mit Build, Updatekanal, DPI und Postfachtyp erfassen. UI Automation öffnet Fenster und Ribbon, soweit stabil. WebView2 nur bei unterstütztem Debugziel. Manuell Empfänger, Thread, Zitat, Signatur, Zwischenablage und Fokus prüfen. Kein Versand.
4. **Native Qt-Oberfläche.** Lokale Windows-`.venv`, pytest-qt, echte Dialoggrößen, 100/125/150 % DPI, Light/Dark, längste deutsche Meldung, visuelle Prüfung eines lokal gerenderten Screenshots. START nach Testprüfung vor Verarbeitung abbrechen. Keine Live-Buchung und kein physischer Druck.

## Messprotokoll

- Identische synthetische Mail, gleicher Host, Zoom, Zustand und Hardware vor und nach Änderung. Je fünf Wiederholungen pro Klickpfad und mindestens 30 Zeitmessungen je Warm-/Kaltgruppe für eine erste Verteilung. Langsame Ausreißer einschließlich Fehler ausweisen.
- Pro Fall Klicks bis zum bearbeitbaren Outlook-Entwurf, Zahl der Scrollvorgänge, sichtbare Texthöhe als Schnitt von Editor- und Viewport-Rechteck, Sichtbarkeit der Hauptaktion, horizontale Differenz `scrollWidth − clientWidth`, Zeit bis zur geprüften Fassung, Abbruch und Wiederholungen erfassen.
- Grenzwerte für Wartezeit und Textfläche erst aus der passenden Baseline festlegen. Unverhandelbar bleiben null falsche Zielnachrichten, null automatische Sendungen, null unbelegte Zusagen auf dem Pflichtkorpus, keine abgeschnittenen Sicherheitsinformationen, kein horizontaler Überlauf. Bei zu wenig Höhe bewussten vertikalen Scrollbereich prüfen.
- Vorab DB- und Provider-Doubles, dann Vertragsvergleich, zwei parallele PostgreSQL-Sitzungen, isolierter Staging-Test und Rollback. [Testmatrix](test_matrix.yaml) enthält die Fälle. Ein fehlender Beleg bleibt offen. Status nur im [Arbeitsplan](implementation_plan.yaml) fortschreiben.
