# 07 · Outlook-Kompatibilität und Werkzeuge

**Pilot-Reihenfolge.** Classic unter Windows zuerst wegen der bestehenden Desktop-Entwürfe. Parallel OWA als reproduzierbarer Referenzhost, dann neues Outlook. Das ist eine begründete Priorisierung. Die tatsächlich eingesetzten Builds und Postfacharten sind separat zu erheben.

## Hostmatrix für Exchange Online

| Funktion | Classic Windows | Neues Outlook | Outlook im Web |
|---|---|---|---|
| Add-in-only XML | bevorzugter Pilotpfad | ja | ja |
| Unified Manifest | Microsoft-365-Abo ab 2307, Build 16626.20132, Featuregrenzen beachten | grundsätzlich ja | grundsätzlich ja |
| Read / Compose | beide unabhängig testen, Inline und eigenes Fenster | beide, Wechsel und Pop-out | beide, Browser-Fokus prüfen |
| Pinnen und ItemChanged | Mailbox 1.5, unterstützte Abo-Builds | ja | modernes OWA |
| Shared Folder / Shared Mailbox | ab 1.8 bzw. 1.13, Einbindung prüfen | Delegation, Öffnungsart und Zielpostfach testen | Ordner und eigenes Fenster getrennt erproben |
| Antwortdialog mit Callback | `displayReplyFormAsync` ab 1.9, Classic ab 2008 | zur Laufzeit prüfen | zur Laufzeit prüfen |
| Event-Aktivierung / Smart Alerts | Ereignis abhängig, Send-Events ab 1.12 / 2206 | abhängig von Ereignis und Verteilung | abhängig von Ereignis und Verteilung |
| NAA | M365 Windows ab 2409, Build 18025.20000, Laufzeitprüfung | unterstütztes Konto prüfen | unterstütztes Konto prüfen |
| COM | bestehende Desktop-Brücke isoliert | entfällt | entfällt |

Quellen für die Matrix: [Mailbox-Versionen](https://learn.microsoft.com/en-us/javascript/api/requirement-sets/outlook/outlook-api-requirement-sets?tabs=xmlmanifest&view=common-js-preview), [Unified Manifest](https://learn.microsoft.com/en-us/office/dev/add-ins/develop/unified-manifest-overview), [Pinning](https://learn.microsoft.com/en-us/office/dev/add-ins/outlook/pinnable-taskpane), [Delegation](https://learn.microsoft.com/en-us/office/dev/add-ins/outlook/delegate-access?tabs=windows%2Cxmlmanifest), [Mailbox 1.9](https://learn.microsoft.com/en-us/javascript/api/requirement-sets/outlook/outlook-requirement-set-1-9), [Ereignisse](https://learn.microsoft.com/en-us/office/dev/add-ins/develop/event-based-activation), [Smart Alerts](https://learn.microsoft.com/en-us/office/dev/add-ins/outlook/onmessagesend-onappointmentsend-events?tabs=windows), [NAA-Matrix](https://learn.microsoft.com/en-us/javascript/api/requirement-sets/common/nested-app-auth-requirement-sets?view=common-js-preview), [Windows-Varianten](https://learn.microsoft.com/microsoft-365-apps/outlook/overview-new-outlook). Updates und serverseitige Grenzen können die tatsächliche Verfügbarkeit einschränken. Auf Outlook.com und Gmail kein NestedAppAuth 1.1 voraussetzen. Manifestminimum, `isSetSupported`, vorhandene Methode und Ergebnisstatus separat prüfen. Bei fehlender Funktion verständlichen manuellen Weg anbieten.

## Technische Entscheidungen

1. **XML behalten.** Eine ID pro tatsächlich unterschiedlichem Add-in. Bei Updates ID bewahren, Version anheben und bereitgestellte URLs prüfen. Keine doppelte Verteilung. Unified nur bei belegtem Zusatznutzen und nach Prüfung aller benötigten Erweiterungspunkte. [Parallele Manifestpflege](https://learn.microsoft.com/en-us/office/dev/add-ins/concepts/duplicate-legacy-metaos-add-ins).
2. **Office.js ausdrücklich laden.** [Microsoft-CDN](https://learn.microsoft.com/en-gb/office/dev/add-ins/develop/referencing-the-javascript-api-for-office-library-from-its-cdn) im Einstieg und `Office.onReady` vor Nutzung. Kein stiller Demo-Modus bei fehlendem Host. Beim Anheften vorheriges Item sofort entwerten, `item === null` behandeln, Handler nicht mehrfach registrieren. Lese- und Schreibmodus werden getrennt angeheftet.
3. **Schreiben.** In Read eine explizite Antwort öffnen, Text für den erwarteten HTML-Kontext escapen. In Compose Format und Auswahl ermitteln, Cursor bevorzugen. Voranstellen nur als erkennbare Alternative. `setAsync` kann mehr Text ersetzen als beabsichtigt. Ohne eindeutige Bindung oder passenden Host nur manuelles Kopieren anbieten. [Nachrichtenkörper](https://learn.microsoft.com/office/dev/add-ins/outlook/insert-data-in-the-body?tabs=get), [MessageRead](https://learn.microsoft.com/en-us/javascript/api/outlook/office.messageread?view=outlook-js-preview), [Berechtigungen](https://learn.microsoft.com/en-us/outlook/add-ins/understanding-outlook-add-in-permissions).
4. **Identität.** MSAL mit NAA für die eigene API im unterstützten Host. Nutzergesteuertes Login als Rückweg. Graph hat eine andere Audience. Für freigegebene Ordner delegierte Berechtigung und tatsächliche Exchange-Freigabe verlangen. Für den Nachrichtentext ist Mail.ReadBasic unzureichend. [MSAL/NAA](https://learn.microsoft.com/en-us/office/dev/add-ins/develop/enable-nested-app-authentication-in-your-add-in), [Outlook-Authentifizierung](https://learn.microsoft.com/en-us/office/dev/add-ins/outlook/authentication), [Shared Mail](https://learn.microsoft.com/en-us/graph/outlook-share-messages-folders), [Graph-Rechte](https://learn.microsoft.com/graph/permissions-reference?view=graph-rest-1.0).
5. **Keine Sendesperre im Pilot.** Ein Qualitätsgate vor Übernahme vermeidet Eingriffe in alle Outlook-Sendungen. Smart Alerts nur später nach Administratorprüfung mit klarer Ausfallstrategie. Native globale Tastenkürzel nicht voraussetzen. [Unterstützte Tastenkürzel](https://learn.microsoft.com/en-us/office/dev/add-ins/design/keyboard-shortcuts).

## Werkzeugmatrix

Stand dieser Analyse. „Geplant“ bedeutet keine erfolgreiche Ausführung in diesem Lauf. Einsatz und Ersatz sind nach Oberfläche zu wählen.

| Werkzeug | Integration und Verfügbarkeit | Nutzen und Einrichtung | Grenze oder Ersatz |
|---|---|---|---|
| GitHub und Actions | Quellbaum, Historie, Status gelesen | Commitbasis prüfen, Windows-CI getrennt auswerten | Git-Status belegt keine Hostabnahme |
| Figma | Remote-Anbindung vorhanden, Referenz gelesen | freigegebenen Frame zuerst lesen, editierbare Varianten und Vergleich | Inter im Entwurf, Segoe UI im Host, [Workflow](../../docs/FIGMA.md) |
| Microsoft Playwright | Runner verfügbar, eingeschränkter Browserzugriff | isolierte Mocks plus getrenntes authentifiziertes OWA-Projekt | kein nativer Clientnachweis |
| BrowserStack | Konfiguration im Webprojekt, hier kein nutzbarer dev-Zugang | Windows 11 Edge/Chrome mit Mock, Android nur für separat relevante Webansichten | ausschließlich Windows und Android, keine Produktivkonten |
| Doppler | [Betriebsdoku](../../docs/DOPPLER.md), hier kein CLI-Zugriff | explizit `xw-office/dev`, `--no-fallback` und minimale Auswahl | keine Werte ausgeben, Offline-Fixtures |
| Railway und PostgreSQL | Deployment-Status über GitHub, kein DB-Test | isolierte Testumgebung, Schema-/Rollbackprüfung, zwei parallele Transaktionen | keine Produktionsänderung, SQLite reicht für Sperren nicht aus |
| pytest, pytest-qt, Ruff, mypy | in Desktop-Projekt bzw. CI vorgesehen, hier ohne vollständige Windows-Umgebung | repository-lokale `.venv`, Qt bei mehreren DPI real rendern | Screenshot und Interaktion erforderlich |
| Vitest und Node | Web-Suite vorhanden, Node-Tests ausgeführt | Host-Adapter und Zustandsautomat, lockfile-basierte Installation | Mock ersetzt keine Microsoft-Anmeldung |
| Gitleaks und CodeScene | keine lokalen CLIs im Projektlauf | vor Commit redigierten Scan, Risikomodule und Komplexitätsänderung prüfen | Regelprüfung und Review als begrenzter Ersatz, kein CLI-Nachweis |
| OpenAI und optionale Übersetzer | kein Live-Benchmark | synthetische Stichprobe mit Projektbudget, modellgenaue Abrechnung | deterministischen Lauf getrennt halten |
| [Microsoft 365 Agents Toolkit](https://learn.microsoft.com/office/dev/add-ins/develop/teams-toolkit-overview) für VS Code | geplant | vorhandenes Projekt auf Importfähigkeit prüfen, Testprofil und Sideload vereinfachen | kein automatisches Überschreiben des Manifests |
| [Graph Explorer](https://learn.microsoft.com/en-us/graph/graph-explorer/graph-explorer-overview) und [SDK](https://learn.microsoft.com/en-us/graph/sdks/sdk-installation?context=graph%2Fapi%2F1.0&view=graph-rest-1.0) | geplant, kein Testkonto | im Testtenant lesende Referenzanfrage, SDK nur bei Gewinn bei Paging und Typen | bestehende HTTP-Clients weiterverwenden |
| [office-addin-mock](https://learn.microsoft.com/en-us/office/dev/add-ins/testing/unit-testing) | geplant | einfache Office-Objekte isolieren, Events und asynchrone Fehler ergänzen | komplexe Hostabläufe separat simulieren |
| [Office-Addin-Scripts](https://github.com/OfficeDev/Office-Addin-Scripts) | geplant | `office-addin-manifest` validiert, `office-addin-dev-certs` für lokales HTTPS, `office-addin-debugging` und `office-addin-dev-settings` für unterstützte lokale Hosts | je Client Unterstützung prüfen, sonst [manuelles Sideloading](https://learn.microsoft.com/en-us/office/dev/add-ins/outlook/sideload-outlook-add-ins-for-testing?tabs=windows) |
| Edge DevTools, WebView2, [Runtime Logging](https://learn.microsoft.com/en-us/office/dev/add-ins/testing/runtime-logging) | Windows erforderlich | [Debugger](https://learn.microsoft.com/en-us/office/dev/add-ins/testing/debug-add-ins-using-devtools-edge-chromium) für Initialisierung und Add-in-Runtime, Diagnose nur mit synthetischen Testdaten | Protokollierung nach Test abschalten |
| [Windows UI Automation](https://learn.microsoft.com/en-us/windows/desktop/WinAuto/uiauto-uiautomationoverview) und [Playwright WebView2](https://playwright.dev/docs/webview2) | geplant | UIA für Fenster und Ribbon, WebView2 nur bei freigegebenem Debugziel im Testprofil | kein allgemeiner Zugriff auf den Outlook-Prozess vorausgesetzt |
| [Microsoft 365 Developer Program](https://learn.microsoft.com/en-us/office/developer-program/microsoft-365-developer-program-faq) | Berechtigung offen | Sandbox nur bei Berechtigung, sonst dediziertes Testpostfach mit Delegation | keine Zusage eines kostenlosen Tenants |
| [Microsoft Learn MCP](https://learn.microsoft.com/en-us/training/support/mcp-get-started), [offizielles NAA-Beispiel](https://learn.microsoft.com/en-us/samples/officedev/office-add-in-samples/outlook-add-in-sso-naa/) | Doku geprüft | Hostgrenzen und aktualisierte Beispiele in VS Code nachschlagen | keine zusätzlichen Mailrechte erforderlich |

[Manifest validieren](https://learn.microsoft.com/en-us/office/dev/add-ins/testing/troubleshoot-manifest) und bei jeder relevanten Änderung die [Projektregeln](../../AGENTS.md) und [Testvorgaben](../../docs/TEST_TOOLS.md) prüfen.
