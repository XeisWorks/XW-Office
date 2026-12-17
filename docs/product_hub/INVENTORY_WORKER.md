# Inventory-Worker

Der Worker aktualisiert den Drei-Monats-Alarmbestand und verarbeitet externe sevDesk-Rechnungen/Gutschriften idempotent. Er benötigt dieselben Laufzeitvariablen wie der Webdienst (`DATABASE_URL`, `SEVDESK_API_TOKEN` und die vorhandene sevDesk-Konfiguration).

Railway startet den Service `xw-inventory-worker` täglich um 12:35 UTC (13:35 MEZ beziehungsweise 14:35 MESZ) mit der Neustartregel `NEVER`:

```text
python -u -m xw_office.services.product_hub.inventory_worker_cli --once
```

Der Rechnungsfeed überlappt standardmäßig 30 Tage, damit Neustarts und verspätete sevDesk-Freigaben keine Position auslassen. Ledger- und Legacy-Mirror-Schlüssel sind idempotent. Der Prozess beendet sich nach einem Durchlauf. Er gibt bei Fehlern oder fachlich zu prüfenden Belegen Exit-Code 1 zurück. Der nächste geplante Lauf verarbeitet das überlappende Zeitfenster erneut.

Laufstatus und Dauer stehen in `railway cron list --service xw-inventory-worker --environment production --json`. `Inventory cycle finished forecast=0 sync=0` bestätigt beide Arbeitsschritte im Laufprotokoll. Bei `sync=1` zuerst die offenen Prüffälle auswerten. Vor einer Wiederholung den Status des laufenden Jobs prüfen. `railway cron run --service xw-inventory-worker --environment production --yes` startet einen produktiven Einmallauf außerhalb des Zeitplans.

Für einen Einmallauf mit lokaler Testkonfiguration:

```text
PYTHONPATH=src python -m xw_office.services.product_hub.inventory_worker_cli --once
```

Der Worker aktiviert niemals `inventory_master_enabled`; der bestehende Cutover-Gate bleibt maßgeblich.

Am 17.12.2026 bestanden die vier Tests für den Einmallauf. Der erste auf Railway ausgelöste Cron-Lauf beendete sich nach 202 Sekunden. Der Forecast meldete `0`. Der sevDesk-Abgleich meldete wie vor der Umstellung `1`, unter anderem wegen fehlendem Bestand sowie uneindeutigen oder fehlenden Artikelzuordnungen. Railway führt diesen Lauf daher als `CRASHED`.
