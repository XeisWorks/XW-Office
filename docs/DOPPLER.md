# Doppler fuer XW-Office auf Windows-PCs

XW-Office und das Druckcenter laden ihre Desktop-Umgebung beim Start aus dem
Doppler-Projekt `xw-office`, Config `prd`. Das Startmenue und die
Konsolen-Startskripte verwenden `doppler run --no-fallback`. In der Repository-Kopie ist
keine `.env` erforderlich.

Nach der Projektumbenennung am 16.12.2026 auf jedem weiteren PC zuerst
`git pull --ff-only origin main` und dann im Repository `doppler setup`
ausführen. Bereits laufende Prozesse behalten ihre beim Start geladene Umgebung.

## Einmalig je PC

1. Doppler CLI installieren: `winget install --id Doppler.doppler --exact --source winget`.
2. Ein neues Terminal oeffnen und `doppler login` ausfuehren. Die Anmeldung
   erfolgt im Browser. Zugang auf `xw-office/prd` muss freigeschaltet sein.
3. Im Repository-Stamm `doppler setup` ausfuehren. Die versionierte
   `doppler.yaml` waehlt `xw-office/prd` vor; die lokale Zuordnung
   speichert Doppler ausserhalb des Repositorys. Danach funktionieren auch
   `doppler run --no-fallback -- ...` und `doppler secrets get NAME`
   ohne Projekt- und Config-Flags aus dem Repository heraus.
4. Die virtuelle Python-Umgebung und Startmenue-Verknuepfungen wie im
   [Multi-PC-Leitfaden](multi_pc_betriebsleitfaden.md) einrichten.
5. `doppler run --no-fallback --project xw-office --config prd --
   .\.venv\Scripts\python.exe scripts\verify_doppler_import.py`
   prueft nur das Vorhandensein der Startwerte und gibt sie nicht aus.

Die normale Startmenue-Verknuepfung startet `scripts/xw_doppler_bootstrap.pyw`
ohne Konsolenfenster. Der Debug-Start nutzt `run_xw_office_debug.cmd` und zeigt
Doppler-Fehler im Terminal. Fuer direkte Python-Aufrufe muss der Befehl ebenfalls
mit `doppler run --no-fallback --project xw-office --config prd --` beginnen.
Bei Doppler-Starts liest `load_config()` keine lokale `.env`.

## Geheimnisse verwalten

- Eine lokale `.env` nicht automatisch nach Doppler hochladen. Die zentralen
  Desktop-Werte sind die verbindliche Quelle; abweichende lokale Werte zuerst pruefen.
- Gemeinsame Desktop-Startwerte wie `DATABASE_PUBLIC_URL` und
  `FERNET_MASTER_KEY` in Doppler pflegen. Der Fernet-Schluessel muss zur
  bestehenden verschluesselten Datenbank passen; ein Austausch ohne
  Umschluesselung macht die gespeicherten Tokens unlesbar.
- API-Tokens, die in XW-Office-Einstellungen gespeichert wurden, liegen
  verschluesselt in PostgreSQL. `SecretService` liest diese **vor** Doppler-
  Umgebungswerten. Diese Tokens deshalb bis zu einer expliziten Migration in
  den Einstellungen rotieren. Doppler-Werte gelten nur, wenn kein DB-Wert
  vorhanden ist. Nach einer Aenderung neu starten, damit Prozesswerte und
  der Secret-Cache aktualisiert werden.
- Railway-Dienstvariablen bleiben dienstbezogen in Railway. GitHub Actions
  benoetigt aktuell keine Produktions-Secrets. Eine spaetere Doppler-Railway-
  Synchronisierung braucht eine eigene Config mit nur den jeweiligen
  Dienst-Secrets.

Die Desktop-Starts verwenden `--no-fallback`: Sie lesen die aktuelle Doppler-
Konfiguration bei jedem Start und schlagen bei fehlendem API-Zugriff fehl.
Die Doppler-Anmeldung pro PC ist weiterhin erforderlich.

## Wasserzeichen und digitale Lizenzen

Der gemeinsame Ausgabeordner steht konto-relativ in `digital_licenses.output_dir`,
z. B. `OneDrive - XeisWorks\02 XeisWorks\24 Digitale Lizensierung`. Optional
überschreibt `XW_DIGITAL_LICENSES_OUTPUT_DIR` aus der beim Start geladenen
Doppler-Umgebung diesen Wert. Keine PC-spezifischen `C:\Users\...`-Pfade in
Doppler hinterlegen. Das angegebene OneDrive-Konto muss auf jedem PC
synchronisiert sein; fehlt es, wird ein Fehler angezeigt statt ein fremdes
Profil oder einen Ordner im Programmverzeichnis anzulegen. Ein im Dialog
ausgewählter lokaler Ordner gilt nur für die aktuelle Sitzung.

## FinanzOnline (Steuern)

In `xw-office/prd` werden für UVA (U30) und ZM (U13) die folgenden
Einträge benötigt:

- `FON_TEILNEHMER_ID`, `FON_BENUTZER_ID`, `FON_PIN`: Zugang des in
  FinanzOnline angelegten Webservice-Benutzers (nicht der persönliche Portalzugang).
- `FINANZONLINE_UID`: UID des Softwareherstellers für die Session-Anmeldung.
- `FON_STEUERNUMMER`: neunstellige Steuernummer des meldenden Unternehmens.
- `FON_SOAP_TEST_MODE`: `true` für Testübermittlung, `false` für echte Abgabe.
  Nach Änderungen an Doppler die Desktop-App vollständig neu starten.

Die WSDL-Adressen sind bereits in der Standardkonfiguration enthalten. Eine
zweite UVA-Steuernummer (`TAX_NR_UVA`) ist nicht nötig, sofern die Zahlungs-
und Abgaben-Steuernummer übereinstimmen; der Zahlungszweck verwendet dann
die FinanzOnline-Steuernummer. Ein abweichender expliziter Zahlungswert bleibt
als optionaler Override unterstützt. Die separaten IBANs und die
EU-OSS-Zahlungsnummer bleiben erhalten; EU-OSS wird im Portal eingereicht.

Für Finanzamtszahlungen gilt `TAX_PAYMENT_RECIPIENT` für beide Meldearten,
sofern kein spezifischer `XW_UVA_PAYMENT_RECIPIENT` bzw.
`XW_OSS_PAYMENT_RECIPIENT` gesetzt ist. Bankverbindungen und
Abgabenkontonummern getrennt pflegen (`TAX_IBAN_UVA`, `TAX_IBAN_EUOSS`,
`TAX_NR_EUOSS`, ggf. `TAX_NR_UVA` als abweichender Override).
Die Verrechnungsweisung wird pro Meldung ausschließlich aus Zeitraum und
Zahllast in Cent gebildet (UVA: YYMM+BetragU; EU-OSS: YYMM/MM+BetragUU).
Das separate EU-OSS-Abgabenkonto und die vom Portal ausgewiesene
Bankverbindung sind maßgeblich. Abweichende feste Portalreferenzen führen
zur Prüfung statt zu einem automatischen Zahlungsauftrag.
