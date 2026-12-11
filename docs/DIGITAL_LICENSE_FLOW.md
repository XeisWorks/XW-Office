# Digitale Noten – START und Lizenzversand

Stand: 11.12.2026. Website-Code: `XeisWorks/XW-Website_v2`; Desktop-Code:
`XeisWorks/XW-Office`.

## Analyse des Ausgangsstands

| Einstieg | Bestellvertrag | Bisheriger START-Ablauf |
|---|---|---|
| `src/pages/Digitale Noten.cs5n0.js` | Auswahl von Katalogartikeln, serverseitiger Preis, nicht versendbare CUSTOM-Zahlungslinkpositionen plus Digital Delivery Handling pro Stück | Spezialzweig für manuelle Lizenzierung: Rechnung per VPDF finalisieren, Zahlung verarbeiten, weder Rechnung/Label/Noten drucken noch automatische Rechnungsmail/Wix-Erfüllung auslösen. |
| `src/pages/Digitale Noten Unveröffentlicht.hyuxw.js` | Früher normaler Wix-Warenkorb mit XW-010 (Freitext „Name des Stückes / der Stücke“) und XW-033 (Digital Delivery Handling) | Ein echter Katalogwarenkorb war kein CUSTOM-Zahlungslink und konnte daher als physische Bestellung verarbeitet werden. Der generische SKU-Druckpfad ist zudem nicht automatisch die PDF des bestellten Werks. |

Auch im korrekten Spezialzweig gab es mehrere unnötige Dialoge: Angebot
zur digitalen Lieferung, Fallauswahl, externe PDF-Fenster, Kontrollfrage,
Outlook-Information, Versandbestätigung. Fehlende PDFs wurden nur anhand
der ersten fehlenden Position ausgewählt. Aufgeschobene Fälle wurden
nicht zwingend mit dem nächsten START wieder angeboten.

## Neuer Ablauf

1. Beide Website-Einstiege verwenden den bestehenden Modus
   `digital_sheet_music`. Bei unveröffentlichten Noten übermittelt die Seite
   einen 3–50 Zeichen langen Titel; der Server liest Preis und SKU des
   unveröffentlichten Katalogartikels, legt genau eine Notenposition und
   eine Handlingposition an und gibt einen nicht versendbaren Zahlungslink
   zurück. Kein Vermischen mit einem physischen Warenkorb. Der frühere
   Warenkorb-Rabattmechanismus „Handling nur einmal pro gemeinsamem
   Warenkorb“ gilt jetzt als eine Gebühr pro eigenständigem Lizenzauftrag.
2. Desktop erkennt sowohl den neuen Zahlungslink als auch alte reine
   XW-010/XW-033-Warenkörbe. Gemischte Altbestellungen müssen bewusst
   manuell geklärt werden, bevor START sie verarbeitet. Normale physische
   und automatisch gelieferte Wix-Digitalartikel bleiben getrennt.
3. START finalisiert die Rechnungen ohne Papier- oder automatischen
   Mailversand. Die exakten Rechnungs-IDs werden in die persistente
   Lizenzwarteschlange übernommen; bestehende offene Fälle und Entwürfe
   erscheinen ebenfalls. Ein Datenladefehler bleibt als gesperrter
   Fall sichtbar. Das Popup erscheint direkt, ohne separate Ja/Nein-Frage.
4. Das Popup zeigt Bestellnummer, Rechnung, Lizenznehmer, Mailadresse und
   alle Notenpositionen. Nur eindeutig bestätigte Zahlung (Wix PAID/APPROVED
   oder sevDesk bezahlt) und finalisierte Rechnung erlauben die Erstellung.
   Unveröffentlichte Titel werden einzeln über die Titel-/Alias-Auflösung
   gesucht; ein generischer XW-010-Druckpfad wird nie blind verwendet.
   Bei Ambiguität oder fehlender Quelle wählt man die Position und ordnet
   eine PDF zu. Generische/individuell korrigierte Quellen werden nur für
   diesen Fall gespeichert. Die OneDrive-Notenablage ist der Startordner.
5. Sind alle Quellen vorhanden, erstellt das START-Popup die personalisierten
   PDFs im Hintergrund automatisch. Die integrierte Vorschau zeigt die
   tatsächlich erzeugte PDF mit Seitenwechsel, Zoom und Scrollen. Jede
   Position muss einmal in der Vorschau geöffnet sein; anschließend
   **Geprüft · Outlook-Entwurf erstellen**. Die Dateien werden anhand von
   Quell- und Ausgabehash und Lizenznehmer geprüft. Geänderte oder nicht
   lesbare Dateien können nicht als unverändert geprüfte Anhänge verwendet
   werden. Originale bleiben unverändert.
6. Outlook Classic erhält Empfänger, Betreff, vorhandenen englischen
   Mailtext mit Signatur, finalisierte sevDesk-Rechnung und alle
   lizenzierten Noten-PDFs. Der vollständige Entwurf wird **vor** Anzeige
   gespeichert. Die gespeicherte Outlook-ID und ein dauerhafter Claim
   verhindern einen zweiten Entwurf bei einem erneuten Klick. Ein
   unklarer Ausgang erfordert Abgleich in Outlook; keine automatische
   Wiederholung.
7. In Outlook kontrollieren und **Senden**. Im Popup erst danach
   **Versand bestätigen · Wix abschließen**. Das bleibt eine bewusste
   Bestätigung und löst keinen weiteren Mailversand aus. Wix wird ohne
   zusätzliche Kundenbenachrichtigung erfüllt. Ist das Ergebnis unklar
   oder fehlen erfüllbare Positionen, bleibt der Fall nach bestätigtem
   Versand im Wix-Abschlussstatus offen, nicht im Mailversandstatus.
   Bei weiteren Fällen folgt der nächste; sonst schließt das Popup.
8. **Später / Schließen** belässt offene Fälle in der Warteschlange.
   Der Digital-Button und ein späterer START ermöglichen Wiederaufnahme.

## Produktivabnahme

Der Office- und Website-Code werden auf `origin/main` integriert. Die
Website-Live-Veröffentlichung ist ein separater Wix-Editor/CLI-Publish
nach dem Website-Publish-Runbook; Git-Push allein ist keine Live-Freigabe.
Die Abnahme verwendet synthetische PDFs, simulierte Wix/sevDesk-Antworten
und Outlook-COM-Mocks. Keine echten Bestellungen, Mail-, Zahlungs-,
Druck- oder Fulfillment-Aktionen zur Prüfung.

Unverändert bleibt die bestehende serverseitige Sortimentfreigabe für
veröffentlichte Noten (Blechhauf'n und Mnozil Brass). Die bestehende Seite
sucht zusätzlich in Artist Collection, deren digitale Verkaufserlaubnis
nicht aus dem Code abgeleitet werden kann; keine unbestätigte
Sortimentserweiterung vorgenommen.
