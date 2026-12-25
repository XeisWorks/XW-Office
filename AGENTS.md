# Repository- und Branch-Regel

- `origin/main` ist der einzige dauerhafte gemeinsame Code-Stand fuer alle PCs.
- Vor Arbeiten immer `main` verwenden und mit `git pull --ff-only origin main` aktualisieren.
- Fertige, getestete Aenderungen muessen in `main` integriert und zu `origin/main` gepusht werden.
- Temporaere Arbeitsbranches wie `agent/*` sind erlaubt, duerfen aber nicht als dauerhafter
  Betriebs- oder Synchronisationsbranch eines PCs verbleiben.
- Einen abweichenden Branch nie durch `git pull origin main` mit `main` vermischen. Stattdessen
  die Arbeit bewusst in `main` integrieren und danach wieder auf `main` wechseln.
- Branchwechsel, Merge und Pull nur mit sauberem Arbeitsbaum durchfuehren. Lokale Aenderungen
  vorher committen oder gezielt stashen.
- Kein Force-Push auf `main`.

# Geschuetztes Architekturarchiv

- `markdowns/XeisWorks_Content_Studio_Originalkonzept_2026-07-19_UNVERAENDERT.md` ist eine
  unveraenderliche historische Quelle. Diese Datei weder bearbeiten noch umbenennen.
- Fuer Content-Studio-Entscheidungen gilt stattdessen
  `markdowns/XeisWorks_Content_Studio_Zielarchitektur_und_Umbauplan_2026-07-20.md`.
- Eine beabsichtigte Aenderung des Archivs erfordert eine ausdrueckliche Benutzeranweisung und
  eine bewusste Aktualisierung der zugehoerigen SHA-256-Pruefung.

# Figma und LLMs

- Die versionskontrollierte MCP-Konfiguration liegt in `.vscode/mcp.json`; Details und der
  verbindliche Workflow stehen in `docs/FIGMA.md`.
- Bei Aufgaben mit Figma-Link, Design-to-Code, Design-System oder expliziter Figma-Aenderung
  diese Integration verwenden. Bei reinen Backend- oder fachlichen Aufgaben nicht unnötig laden.
- Keine Figma-PATs, OAuth-Daten oder exportierte Sitzungsdaten in Dateien, Logs oder Commits
  aufnehmen. Code-Connect-Veröffentlichungen bleiben ein bewusst ausgelöster Schritt.


# Verbindliche Tool- und Testregel

- Vor Umbauten die relevanten Werkzeuge anhand der betroffenen Oberfläche und Schnittstellen auswählen; nach Umbau passende Tests tatsächlich ausführen und Ergebnisse dokumentieren. Details: `docs/TEST_TOOLS.md`.
- Native Windows-/PySide6-UI: `pytest-qt`, echte Dialoggrößen, längste Beschriftungen, Scrollbarkeit und DPI prüfen; bei sichtbaren Änderungen zusätzlich einen lokalen Screenshot der gerenderten Oberfläche kontrollieren. Playwright/BrowserStack ersetzen keine native Qt-Prüfung.
- Web/PWA: vorhandene Vitest-Tests ergänzen, bei sichtbaren oder interaktiven Änderungen zusätzlich Playwright gegen lokale/staging Testdaten verwenden; relevante Figma-Referenzen mit der Figma-Integration lesen.
- BrowserStack-Tests ausschließlich **Windows und Android**; niemals macOS, iOS, Linux oder andere Cloud-Plattformen auswählen. Keine produktiven Logins, echten Kundendaten oder schreibenden Zahlungs-/Versand-Tests im Cloud-Test.
- Tool-Zugänge ausschließlich über autorisierte OAuth-Verbindungen bzw. Doppler (`xw-office/dev`) laden. Keine Produktionsgeheimnisse an gerendertes UI, Dritttool, Logs oder Git übergeben. Nicht jedes Tool für jeden Umbau erzwingen; wenn ein relevanter Test nicht möglich ist, konkreten Grund und Ersatzprüfung dokumentieren.

# CodeScene CodeHealth MCP

- For changes to supported source code, use the local CodeScene MCP. Skip documentation-only changes. On first use or connection problems, run `verify_installation` in the repository. Reuse an existing login and keep credentials out of Git and logs.
- Before editing existing files, capture their baseline with `code_health_score`. Run `code_health_review` on affected files after editing and `pre_commit_code_health_safeguard` before committing. Check which files were actually covered.
- Fix new maintainability problems within scope and recheck. Keep existing tests and release checks in force. If CodeScene is unavailable or skips relevant files, report the gap and the checks run instead. Never count an unchecked change as a pass.
