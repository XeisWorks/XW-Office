# 13 · Research-Ergebnisse und Übergabe

Stand 17.12.2026. Diese Ergänzung zum [Research-Plan](00_overview.md) dokumentiert die freigabefähigen Ergebnisse. Alle Änderungen in diesem Ordner betreffen die Planung. Die eigentliche Implementierung und Produktabnahme stehen aus.

## Bestätigte Zuständigkeiten

- Der separat betriebene Outlook-Mailassistent und sein KI-Dienst bleiben im freigegebenen privaten Repository. Die Zuordnung zum aktiven Quellrepository, Branch und Build wurde zusätzlich direkt über die Railway-Verbindung bestätigt. Der letzte Deploymentstatus des Maildienstes war SUCCESS. Den aktuell installierten Outlook-Client und sein Manifest vor der Implementierung erneut abgleichen.
- XW-Office verantwortet die fachlichen Schnittstellen, die Verwaltungsoberfläche, die bestehende Bestellmail und den START-Prozess. Architekturvariante C bleibt die Empfehlung.
- Das historische Archiv bleibt unverändert. Neuere Funktionen sind gezielt gegen den aktiven Stand zu prüfen.
- Private Betriebskennungen, konkrete private Implementierungen, Sicherheitsbefunde, persönliche Beispiele und private Designlinks werden nur im autorisierten Arbeitskontext weitergegeben.

## Design

Die [HTML-Demo](XW-CoPilot_Prototyp.html) lokal im Browser öffnen. Sie erlaubt den Vergleich dreier Konzepte, fünf Breiten, zweier Höhen, beider Farbschemata und der verschiedenen Zustände. Sie verwendet synthetische Daten, simuliert sämtliche Aktionen und stellt keine Netzwerkverbindung her. Die Breitenmessung läuft im Browser beim Öffnen.

Das [Vektorblatt](XW-CoPilot_Taskpanes.svg) enthält 16 Ansichten, darunter Lesen, Schreiben, neue Nachricht, Kontext, persönlicher Stil, Lade- und Fehlerzustände und No-reply. Alle fünf Zielbreiten sind als Vektorgruppen mit Text und Symbolen angelegt. Die SVG-Datei wurde gerendert und visuell kontrolliert. Für die spätere Figma-Abnahme die geschützte Designreferenz und die autorisierte Entwurfsdatei verwenden. Das Anlegen der nativen Figma-Frames ist noch offen.

Bevorzugt wird Konzept A mit direkt sichtbarem Antworteditor. Zusätzliche Informationen und selten benötigte Aktionen folgen bei Bedarf. Die Entwurfshöhen sind Designannahmen. Die Browser- und Hostmessungen bleiben Teil der Pilotabnahme.

## Abnahme und CI

- 11 isolierte Tests mit Playwright Test zur Zustandslogik des Prototyps bestanden. Die eigentliche Browserdarstellung wurde in diesen Tests durch ein DOM-Modell ersetzt. Die lokale Chromium-Installation und der alternative lokale WebKit-Start standen für Layouttests nicht zur Verfügung.
- Die Bestandstests der Windows-CI für [Dokumentationscommit 5d3b0564](https://github.com/XeisWorks/XW-Office/commit/5d3b05648b360bc96525ec8e3aebb5d75de497f2) ergaben 27 bestandene CoPilot- und vier bestandene Bestellmail-Tests. Web-E2E und Ruff erfolgreich.
- [Windows-CI](https://github.com/XeisWorks/XW-Office/actions/runs/50058769755) insgesamt 2.934 bestanden, neun übersprungen und vier fehlgeschlagen. Dieselben vier Test-IDs schlugen schon im [Ausgangsstand](https://github.com/XeisWorks/XW-Office/actions/runs/50012910895) fehl. Die Themen sind Cover-Designer, offene Sendungen, Rechnungsansicht und OSS. Kein vollständig grüner Gesamtstand.
- Die ausführliche private Regression der Mailübergabe und ihre reproduzierbaren Testfälle werden dem autorisierten Implementierungsagenten getrennt übergeben. Die erste Arbeitseinheit bleibt XWC-02.
- BrowserStack, echtes OWA, klassische und neue native Outlook-Clients, native visuelle Qt-Abnahme, Staging, PostgreSQL-Vertragstests und Live-KI-Benchmarks stehen aus. Die Release-Abnahme darf diese Ergebnisse nicht als bestanden behandeln.

## Implementierungsbeginn

Starte mit dem [öffentlichen Goal](12_implementation_goal.md), der freigegebenen privaten Übergabe und den maschinenlesbaren Dateien [Plan](implementation_plan.yaml), [Backlog](feature_backlog.yaml) und [Testmatrix](test_matrix.yaml). Verwende den HTML-Prototyp und das Vektorblatt für den UI-Vergleich. Behalte die aktuellen Repository-Regeln bei. Keine unverifizierten Produktivumschaltungen oder Änderungen an bestehenden Railway-Konfigurationsentwürfen.

Die Reihenfolge gemäß [Roadmap](11_implementation_roadmap.md) bleibt bestehen. Die dokumentierten Regressionsbefunde und Entwürfe sind Vorschläge für die Umsetzung. Alle Akzeptanzkriterien sind anhand des dann aktuellen Codes erneut zu überprüfen.
