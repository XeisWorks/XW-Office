# Bestellmails in Outlook und RECHNUNGEN

**Aktueller Outlook-Zugang:** Die Bestellzuordnung ist als Aktion **ZUORDNEN** in XW-CoPilot verfügbar. Das eigenständige Bestellmail-Add-in ist für diese Verwendung abgelöst; die darunter dokumentierte Schnittstelle bleibt für die Zuordnung in XW-Office relevant. Am 23.12.2026 wurde die Exchange-Add-in-Liste des Postfachs `office@xeisworks.at` sowie die Organisationsbereitstellung geprüft. Das eigenständige Bestellmail-Add-in war in beiden Listen bereits abwesend.


**Mit Bestellung verknüpfen** liest die geöffnete Nachricht und den von Outlook
bereitgestellten Verlauf. Beim Lesen in Outlook im Web und im neuen Outlook
fragt das Add-in den vollständigen Text an. Im klassischen Outlook umfasst die
Suche den Text der geöffneten Mail samt ihren zitierten Antworten. Die
Wix-Bestellnummer oder sevDesk-Rechnungsnummer kann auch direkt eingegeben werden.
XW-Office prüft die Bestellung in Wix und speichert die Zuordnung nach Bestätigung.

Beim **START** prüft XW-Office die seit dem letzten erfolgreichen Abgleich
eingegangenen Nachrichten, unabhängig vom Gelesen-Status. Beim ersten Mal
geht der Abgleich drei Tage zurück. Eindeutige Referenzen aus Betreff und Text
werden mit den Rechnungen des konkreten Laufs abgeglichen. Der Prüfdialog zeigt
die Mail intern neben einer vorhandenen Wix-Käufernotiz. Auch offene
Fortsetzungen bereits freigegebener Rechnungen gehen in diese Prüfung ein.
Übersprungene Fälle
bleiben offen. Nach erfolgreicher Abarbeitung gilt die angezeigte Nachricht
als geprüft. Neu zugeordnete Nachrichten erscheinen beim nächsten passenden
Lauf. Bei einem fehlgeschlagenen Postfachabruf bietet START eine Wiederholung
oder eine bewusste Freigabe mit den bereits gespeicherten Zuordnungen an.

Über **MAIL** im START-Prüfdialog lässt sich auch ohne Wix-Käufernotiz ein
Outlook-Classic-Entwurf an den Absender einer Kundenmail öffnen. Der Entwurf
übernimmt den Antwortbetreff und zitiert den gespeicherten Mailauszug unter
der Outlook-Signatur; interne Hinweise werden nicht übernommen. Bei mehreren
Nachrichten oder einer zusätzlichen Käufernotiz kann das Antwortziel gewählt
werden. Der Versand erfolgt ausschließlich manuell in Outlook. START bleibt
bis zur ausdrücklichen Entscheidung im Prüfdialog offen. Für eine Antwort im
ursprünglichen Outlook-Nachrichtenverlauf steht weiterhin der Link
**Original in Outlook öffnen** zur Verfügung. Fehlt der gespeicherte Absender,
öffnet MAIL stattdessen dieses Original, sofern der Link verfügbar ist.

## Einrichten

1. Auf der gemeinsamen Office-Datenbank die Migration `038_order_mail` über
   `alembic upgrade head` anwenden. Desktop und Webdienst verwenden dieselbe
   Office-Datenbank.
2. Im Doppler-Projekt `xw-office/prd` für die Desktop-App
   `MS_GRAPH_ORDER_MAILBOX=office@xeisworks.at` setzen. Falls Outlook-Regeln
   neue Mails direkt in andere Ordner verschieben, deren Graph-Ordner-IDs als
   kommagetrennte Liste in `MS_GRAPH_ORDER_MAIL_FOLDERS` ergänzen. Der
   Posteingang wird immer einbezogen.
3. Den Lesezugriff mit dem Microsoft-Konto prüfen, das das Postfach verwenden
   darf. Bei einem freigegebenen Postfach sind die Exchange-Delegation
   und die delegierte Berechtigung `Mail.Read.Shared` erforderlich.

   ```powershell
   doppler run --no-fallback -- .\.venv\Scripts\python.exe scripts/check_order_mail_graph.py --sign-in
   ```

   Per Geräteanmeldung am jeweiligen Windows-Profil anmelden, wenn der
   vorhandene Cache keinen passenden Graph-Token enthält. Das Prüfskript
   ruft nur Metadaten ab.
4. Am XW-Office-Webdienst `XW_CONTENT_PUBLIC_URL` auf dessen öffentliche
   HTTPS-Basisadresse setzen. `MS_GRAPH_ORDER_MAILBOX` wie auf dem Desktop
   einstellen. Der Webdienst benötigt die vorhandenen Wix-Lesezugangsdaten
   (`WIX_API_KEY`, `WIX_SITE_ID`) und `SEVDESK_API_TOKEN` für die Nummernsuche.
   Für `XW_ORDER_MAIL_ADDIN_TOKEN` einen eigenen zufälligen Zugangsschlüssel
   mit mindestens 32 Zeichen hinterlegen. Dieser Schlüssel gilt für die
   Bestellmail-Schnittstelle und wird bei Bedarf in der Outlook-Seitenleiste
   eingegeben. Die Seitenleiste merkt ihn sich für die Sitzung.
5. Historischer Installationsweg des eigenständigen Add-ins: `/outlook/bestellmail/manifest.xml` vom konfigurierten Webdienst als
   XML-Datei laden und für das betreffende Outlook-Konto installieren.
   In einer geöffneten Nachricht den Button **Mit Bestellung verknüpfen**
   im Menü **Apps** oder der Gruppe **XW-Office** suchen. Bei einem
   freigegebenen Postfach hängt die Anzeige von seiner Einbindung im
   Outlook-Client ab. [Outlook-Add-in aus Datei installieren](https://learn.microsoft.com/en-us/office/dev/add-ins/outlook/sideload-outlook-add-ins-for-testing?tabs=xmlmanifest) · [Freigegebene Postfächer in Outlook](https://learn.microsoft.com/en-us/office/dev/add-ins/outlook/delegate-access)

Zum Pilotcheck eine Testmail mit einer Bestellnummer im zitierten Verlauf
und eine zweite passende Eingangsmail ohne manuelle Zuordnung verwenden.
Im START-Dialog die Einträge ansehen und **CANCEL** wählen, um den Test
vor der Verarbeitung zu beenden.
