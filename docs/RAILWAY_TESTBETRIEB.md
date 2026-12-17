# Railway-Testumgebungen bei Bedarf starten

Im Workspace XeisWorks läuft Railway Hobby. Die E-Mail-Verbrauchswarnung liegt bei 55 USD. Das Skript [railway_test_runtime.ps1](../scripts/railway_test_runtime.ps1) steuert mit der angemeldeten Railway CLI die vorhandenen Deployments dieser Testumgebungen.

| `-Scope` | Railway-Projekt und Umgebung |
| --- | --- |
| `MusikHeroes-Staging` | MusikHeroes-App / staging |
| `EDU-Staging` | XW-EDU-Staging / staging |
| `Flow-Restore-Drill` | XW-Flow-Restore-Drill / production (isoliertes Restore-Projekt) |
| `TravelCalc-E2E` | TravelCalc / e2e |
| `TravelCalc-Staging` | TravelCalc / staging |

```powershell
.\scripts\railway_test_runtime.ps1 -Scope MusikHeroes-Staging -Action Status
.\scripts\railway_test_runtime.ps1 -Scope MusikHeroes-Staging -Action Resume
.\scripts\railway_test_runtime.ps1 -Scope MusikHeroes-Staging -Action Pause -WhatIf
.\scripts\railway_test_runtime.ps1 -Scope MusikHeroes-Staging -Action Pause
```

`Resume` startet die Datenbanken vor den abhängigen Diensten mit dem zuvor erfolgreichen Deployment. `Pause` stoppt in umgekehrter Reihenfolge. Die Volumes bleiben an ihre Dienste gebunden. `Stopped=True` weist einen gestoppten oder schlafenden Prozess aus. Ein neues Deployment kann einen Dienst wieder starten. Deshalb nach automatischen Deploys prüfen, ob die Umgebung weiter pausieren soll. Falls ein Dienst während einer Aktion fehlschlägt, `Status` erneut abfragen und dieselbe Aktion für die verbleibenden Dienste wiederholen.

Nach `Resume` die zum Test passende Readiness-Prüfung ausführen. Für MusikHeroes verwenden die bestehenden Skripte `infrastructure/railway/deploy-scripts/verify-staging.sh` und `verify-staging-worker.sh` ihre üblichen Testdaten. Wenn die Staging-Login-Datenbank gestoppt war, startet `Resume` auch Keycloak neu. Für XW-Flow gilt der Restore-Ablauf in `XW-Flow/docs/betrieb/BACKUP_UND_RESTORE.md`.

## Nachweis vom 17. Dezember 2026

Der Stopp und Neustart desselben MusikHeroes-Deployments wurden am Telemetrie-Collector und an der Staging-Login-Datenbank geprüft. Die Login-Datenbank meldete vor und nach dem Neustart 101 Tabellen. Sicherungen von Staging-PostgreSQL, beiden Staging-MySQL-Datenbanken und Redis wurden unter `%LOCALAPPDATA%\XeisWorks\RailwayBackups\2026-12-17\MusikHeroes-Staging` verschlüsselt abgelegt. Das Windows-Benutzerkonto, das die Backups erstellt hat, kann sie mit DPAPI entschlüsseln. Prüfsumme, Archivformat und entschlüsselter Lesezugriff wurden geprüft. Die Wiederanlaufprobe nutzte das vorhandene Volume.

Bei der anschließenden Pause meldete Keycloak im Log einen abgeschlossenen Shutdown und lieferte danach weder RAM-Messwerte noch einen SSH-Zugang. Railway meldete für dieses Deployment weiterhin eine laufende Instanz. Für die anderen elf Staging-Dienste bestätigte die API den Stopp.
