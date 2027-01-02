# Railway-Testumgebungen bei Bedarf starten

Im Workspace XeisWorks läuft Railway Hobby. Die E-Mail-Verbrauchswarnung liegt bei 55 USD. Das Skript [railway_test_runtime.ps1](../scripts/railway_test_runtime.ps1) steuert mit der angemeldeten Railway CLI die vorhandenen Deployments dieser Testumgebungen.

| `-Scope` | Railway-Projekt und Umgebung |
| --- | --- |
| `MusikHeroes-Staging` | MusikHeroes-App / staging |
| `EDU-Staging` | XW-EDU-Staging / staging |
| `Flow-Restore-Drill` | XW-Flow-Restore-Drill / production (isoliertes Restore-Projekt) |
| `TravelCalc-E2E` | TravelCalc / e2e |
| `TravelCalc-Staging` | TravelCalc / staging |

Die private Inventardatei kommt aus dem aktuellen Betreiber-Checkout. Sie enthält die
erwarteten Dienst-IDs und Quellen. Für Schreibzugriffe müssen Projekt, Umgebung,
Dienstliste, Quellen und Deployment-Generation übereinstimmen. Verwendet wird
ausschließlich das aktuelle Deployment. Ein alter Erfolg aus der Historie reicht
für den Neustart nicht aus.

```powershell
$runtime = '.\scripts\railway_test_runtime.ps1'
$inventory = '..\XW-Flow\docs\railway-kosten\inventory.json'
$scope = 'TravelCalc-Staging'
& $runtime -Scope $scope -Action Status -Inventory $inventory
& $runtime -Scope $scope -Action Check -Inventory $inventory
& $runtime -Scope $scope -Action Resume -Inventory $inventory -WhatIf
```

`Status` prüft ohne Inventar die festen Projekt- und Umgebungspaare. Mit Inventar
prüft es zusätzlich Dienste und Quellen. `Check` warnt bei Ablauf oder laufenden
Diensten ohne lokales Fenster. `Sleeping` und `Unknown` sperren Schreibzugriffe.
Ein Stopp erfordert den Stopp-Flag und ausschließlich beendete Instanzen.
Bei widersprüchlichem Status die RAM-Zeit und die Plattform prüfen.

### Testfenster

Die Bedienung erfolgt auf einem vereinbarten Rechner. Die lokale Dateisperre
koordiniert nur Prozesse desselben Windows-Kontos. Vor jedem Fenster andere
Nutzer, laufende Jobs, Importe, Restore-Termine und Deployments abklären.
Die Fenster-ID für jeden Lauf neu erzeugen und bis zum Abschluss aufbewahren.
Der Prüfer muss für jeden Dienst erst nach bestätigter fachlicher Bereitschaft
genau einen booleschen Wert liefern. Datenbanken mit einer echten Abfrage
prüfen. Bei MusikHeroes gehören OIDC, Keycloak, Gateway und privater Adminzugang
zur Abnahme. Den Gateway nur mit geklärter redaktioneller Nutzung pausieren.

```powershell
$window = @{
    Scope = $scope
    Inventory = $inventory
    Owner = 'Testverantwortliche Person'
    WindowId = [guid]::NewGuid().ToString()
}
$until = [DateTimeOffset]::UtcNow.AddMinutes(45).ToString('yyyy-MM-ddTHH:mm:ssZ')
# $probe ist der vorab geprüfte lokale Scriptblock mit Parametern Dienst und Deployment.
& $runtime @window -Action Resume -UntilUtc $until -ReadinessProbe $probe -WhatIf
& $runtime @window -Action Resume -UntilUtc $until -ReadinessProbe $probe
& $runtime @window -Action Extend -UntilUtc ([DateTimeOffset]::UtcNow.AddHours(1).ToString('yyyy-MM-ddTHH:mm:ssZ'))
# Erst nach erneuter Prüfung auf aktive Nutzer, Jobs und Deployments.
& $runtime @window -Action Pause -InactiveConfirmed -WhatIf
& $runtime @window -Action Pause -InactiveConfirmed
```

Die Ablaufzeit liegt höchstens 24 Stunden in der Zukunft. Das Journal unter
`%LOCALAPPDATA%\XeisWorks\RailwayTestWindows` bleibt bei Abbruch erhalten.
Mit derselben ID und demselben Verantwortlichen den Status prüfen und den
unterbrochenen Schritt wiederholen. Bereits laufende Dienste bleiben bei
Fensterende aktiv. `Pause -AdoptRunning -InactiveConfirmed` ist für die
ausdrücklich bestätigte Übernahme eines bereits laufenden, ungenutzten
Testbereichs mit neuer Fenster-ID vorgesehen. Bei einem neuen Deployment zuerst
den Zustand manuell klären. `Check` warnt bei geänderter Generation, fremden
Zustandswechseln oder einem ungültigen Journal. `Extend` prüft die aktuelle
Generation erneut. Ein bereits laufender Client bei gestoppter Datenbank
sperrt den regulären Start. Nach Ablauf oder Rechnerausfall gibt es eine Warnung.
Eine automatische Abschaltung erfordert einen verlässlichen Nutzungsnachweis
und eine gemeinsame Sperre über alle Rechner hinweg.

`Resume` prüft Datenbank und Cache vor den Clients. `Pause` arbeitet in umgekehrter
Reihenfolge. Für MusikHeroes die bestehenden Staging-Verifikationen verwenden.
Für den isolierten Flow-Restore-Drill gilt der Restore-Ablauf in XW-Flow.
Die Prüfung mit simulierten Antworten läuft über
`powershell -NoProfile -File tests/railway_test_runtime.ps1`.

## Nachweis vom 17. Dezember 2026

Der Stopp und Neustart desselben MusikHeroes-Deployments wurden am Telemetrie-Collector und an der Staging-Login-Datenbank geprüft. Die Login-Datenbank meldete vor und nach dem Neustart 101 Tabellen. Sicherungen von Staging-PostgreSQL, beiden Staging-MySQL-Datenbanken und Redis wurden unter `%LOCALAPPDATA%\XeisWorks\RailwayBackups\2026-12-17\MusikHeroes-Staging` verschlüsselt abgelegt. Das Windows-Benutzerkonto, das die Backups erstellt hat, kann sie mit DPAPI entschlüsseln. Prüfsumme, Archivformat und entschlüsselter Lesezugriff wurden geprüft. Die Wiederanlaufprobe nutzte das vorhandene Volume.

Bei der anschließenden Pause meldete Keycloak im Log einen abgeschlossenen Shutdown und lieferte danach weder RAM-Messwerte noch einen SSH-Zugang. Railway meldete für dieses Deployment weiterhin eine laufende Instanz. Für die anderen elf Staging-Dienste bestätigte die API den Stopp.
