# XW-CoPilot · Antwort und Kontext

**Entscheidungsvorlage vom 17.12.2026** · Research abgeschlossen, Produktfreigabe offen.

Der größte praktische Gewinn ist eine direkt bearbeitbare Antwort mit nachvollziehbaren Bestelldaten. Bei einer Frage nach Zahlung und Lieferung muss der Entwurf beide Punkte behandeln. Eine bestätigte Zahlung belegt keinen Versand. Fehlt der Versandnachweis, muss das im Text erkennbar sein.

XW-Office besitzt heute eine Desktop-Verwaltung und ein eigenes Add-in für Bestellmails. Für den KI-Assistenten empfehlen wir ein separat auslieferbares, zugriffsgeschütztes Frontend mit eigenem Maildienst. Die fachlichen Lesedienste und der START-Prozess bleiben in XW-Office. **Zuerst die Bindung an die richtige Mail und die endgültige Textfassung absichern.** Dann die Oberfläche verdichten und verifizierte Geschäftsdaten zuschalten.

## Wo anfangen?

| Frage | Dokument |
|---|---|
| Was ist implementiert und welche Belege fehlen? | [01 · Ist-Architektur](01_multi_repository_audit.md) |
| Welche Funktionen müssen erhalten bleiben? | [02 · Migration](02_migration_and_feature_matrix.md) |
| Wer betreibt welchen Teil? | [03 · Architekturentscheidung](03_target_architecture.md) |
| Welche Produktideen sind sinnvoll? | [04 · Marktvergleich](04_market_and_feature_research.md) |
| Wie arbeitet man auf 280 bis 480 px? | [05 · Bedienung](05_ui_ux_concept.md) |
| Welche Daten dürfen in den Entwurf? | [06 · Fachliche Integration](06_xw_office_integration.md) |
| Welche Outlook-Versionen und Werkzeuge? | [07 · Microsoft und Toolmatrix](07_microsoft_tools_and_apis.md) |
| Wie messen wir Qualität und Kosten? | [08 · KI und Benchmark](08_ai_architecture.md) |
| Welche Grenzen gelten? | [09 · Schutzmaßnahmen](09_security_and_privacy.md) |
| Was wurde geprüft? | [10 · Teststrategie](10_test_strategy.md) |
| Was hat sich am 18.12.2026 im produktiven Outlook-Taskpane geändert? | [UX und Antwortqualität · Umsetzung und Nachweise](UX_und_Antwortqualitaet_2026-12-18.md) |
| Was zuerst? | [11 · Reihenfolge und Abnahme](11_implementation_roadmap.md) |
| Was soll Codex ausführen? | [12 · Goal](12_implementation_goal.md) |
| Wo sind Research-Ergebnisse und Design-Dateien? | [13 · Übergabe](13_research_results.md) |

[Arbeitsplan](implementation_plan.yaml) ist die einzige Statusquelle für diese Initiative. [Backlog](feature_backlog.yaml) beschreibt Nutzen, Alternativen und Risiken. [Testmatrix](test_matrix.yaml) enthält reproduzierbare Prüffälle. Die Kennungen verknüpfen die drei Dateien.

## Veröffentlichung

Der öffentliche Teil beschreibt öffentlich überprüfbaren Bestand und unabhängig formulierte Ziele. Vertrauliche Quellvergleiche, Betriebszuordnungen, Designlinks, Testbefunde an privaten Komponenten und die Zuordnung zum privaten Arbeitsplan bleiben beim Betreiber. Für Änderungen außerhalb dieses Repositories zuerst die freigegebene private Übergabe lesen. Keine privaten Quellen importieren. Die Analyse ändert keine produktiven Workflows.
