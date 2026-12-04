# Entwicklungs- und Testwerkzeuge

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
- **BrowserStack:** `BROWSERSTACK_USERNAME` und `BROWSERSTACK_ACCESS_KEY` sind bereits in `xw-office-desktop/dev` vorhanden. Der MCP-Start mit `doppler run --project xw-office-desktop --config dev --only-secrets BROWSERSTACK_USERNAME,BROWSERSTACK_ACCESS_KEY --no-fallback` injiziert nur diese beiden Variablen. Kein Kopieren nach `prd`. Der BrowserStack-Account wurde per lesendem API-Aufruf verifiziert; kein Tokenwert, kein Auth-Header und keine privaten Sitzungsdaten in Logs oder Quellen.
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
