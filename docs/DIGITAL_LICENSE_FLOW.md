# Digitale Noten – START und Lizenzversand

Stand: 16.12.2026. Website-Code: `XeisWorks/XW-Website_v2`. Desktop-Code:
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

Die **Digital-Alternative** im Wix-Checkout öffnet dieselbe veröffentlichte
Notenseite mit vorausgewählten Titeln. Der Zahlungslink und die daraus
entstehende Wix-Bestellung verwenden denselben Vertrag wie die manuelle
Titelauswahl. Der ursprüngliche physische Warenkorb ist eine separate
Bestellungsmöglichkeit.

`wix-sevdesk-api` lädt nach dem Wix-Webhook die aktuelle Bestellung per ID.
Bei einem offenen Digitalnoten-Zahlungslink wartet der Worker auf `PAID`.
Danach erstellt er aus Rechnungsadresse, Noten und Handlingpositionen einen
einzigen sevDesk-Entwurf. Die Positionen übernehmen die bestellten Wix-Titel
und SKUs auch bei einem zugeordneten sevDesk-Artikel mit anderem Namen.
Bei Wiederholung findet der Worker den vorhandenen Entwurf
über die Wix-Bestellnummer in `customerInternalNote`. XW-Office verwendet
dieses Feld für die Wix-Zuordnung auch bei einer separaten Kundenreferenz.
Die Lizenzwarteschlange liest Titel und Empfänger direkt aus Wix. Für
`XW-033` wird keine Lizenz-PDF erzeugt.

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
3. START speichert den Lizenzfall mit der Rechnungs-ID und der Wix-Referenz
   vor der Rechnungsfreigabe. Damit bleibt er nach einem unterbrochenen START
   in der Lizenzwarteschlange auffindbar. START finalisiert die Rechnung ohne
   Papier- oder automatischen Mailversand und öffnet direkt das Popup.
   Bestehende offene Fälle und Entwürfe erscheinen ebenfalls. Ein Datenladefehler
   bleibt als gesperrter Fall sichtbar.
4. Das Popup zeigt Bestellnummer, Rechnung, Lizenznehmer, Mailadresse und
   alle Notenpositionen. Nur eindeutig bestätigte Zahlung (Wix PAID/APPROVED
   oder sevDesk bezahlt) und finalisierte Rechnung erlauben die Erstellung.
   Unveröffentlichte Titel werden einzeln über die Titel-/Alias-Auflösung
   gesucht; ein generischer XW-010-Druckpfad wird nie blind verwendet.
   Für veröffentlichte Noten übernimmt der Dialog den PDF-Pfad aus der
   Druckkonfiguration für SKU und bestellten Titel. Eine im Product Hub für
   die Variante hinterlegte Druck-PDF hat Vorrang vor der Produktdatei.
   Fehlt eine ausdrücklich
   hinterlegte Titel-PDF, bleibt die Position bis zur neuen Zuordnung offen.
   Das Original ist als Quell-PDF in der Vorschau gekennzeichnet. Die
   Lizenzprüfung beginnt erst mit den erzeugten personalisierten PDFs.
   Bei Ambiguität oder fehlender Quelle wählt man die Position und ordnet
   eine PDF zu. Generische/individuell korrigierte Quellen werden nur für
   diesen Fall gespeichert. Die OneDrive-Notenablage ist der Startordner.
   Bei einem in Wix für Druckversand vorgesehenen Adressland zeigt das
   Popup das Länderkürzel und sperrt die Erstellung. **Wix-Bestellung öffnen**
   führt zur manuellen Klärung direkt zur Bestellung.
5. Sind alle Quellen vorhanden, erstellt das START-Popup die personalisierten
   PDFs im Hintergrund automatisch. Auf beiden Seitenrändern steht neben dem
   Lizenznehmer die Lizenz-ID. Sie enthält die Wix-Bestellnummer und eine
   Kennung für den Titel und bleibt bei einer Neugenerierung für dieselbe
   Bestellung und denselben Titel gleich. Die integrierte Vorschau zeigt die
   tatsächlich erzeugte PDF mit Seitenwechsel, Zoom und Scrollen. Jede
   Position muss einmal in der Vorschau geöffnet sein; anschließend
   **Geprüft · Outlook-Entwurf erstellen**. Die Dateien werden anhand von
   Quell- und Ausgabehash, Lizenznehmer und Lizenz-ID geprüft. Geänderte oder nicht
   lesbare Dateien können nicht als unverändert geprüfte Anhänge verwendet
   werden. Originale bleiben unverändert.
6. Outlook Classic erhält Empfänger, Betreff, vorhandenen englischen
   Mailtext mit Signatur, finalisierte sevDesk-Rechnung und alle
   lizenzierten Noten-PDFs. Die Verbindung verwendet denselben Weg wie
   **KUNDENMAIL**. XW-Office verbindet sich zunächst mit dem laufenden Classic.
   Ist die Instanz noch nicht über COM sichtbar, ruft es Outlook mit
   `/recycle` auf und verbindet sich mit dem bereitstehenden Profil.
   Der vollständige Entwurf und seine Outlook-ID werden vor dem separaten
   Öffnen des Fensters gespeichert. Schlägt das Öffnen fehl, bleibt
   **Outlook-Entwurf erneut öffnen** verfügbar.
   Bei einem unklaren Speicherversuch sucht **Outlook-Entwurf prüfen** den
   exakten Bestellbetreff in Entwürfe, Postausgang und Gesendet des
   Absenderkontos. Ein passender gespeicherter Entwurf wird übernommen.
   Bei bestätigter Suche ohne Treffer kann der Benutzer die Vorbereitung
   wieder freigeben. Treffer im Postausgang oder in Gesendet, mehrere
   Entwürfe und abweichende Anhänge erfordern einen manuellen Abgleich.
7. In Outlook kontrollieren und **Senden**. Im Popup erst danach
   **Versand bestätigen · Wix abschließen**. Das bleibt eine bewusste
   Bestätigung und löst keinen weiteren Mailversand aus. Wix wird ohne
   zusätzliche Kundenbenachrichtigung erfüllt. Ist das Ergebnis unklar
   oder fehlen erfüllbare Positionen, bleibt der Fall nach bestätigtem
   Versand im Wix-Abschlussstatus offen, nicht im Mailversandstatus.
   Wenn Wix den Abschluss später bestätigt, übernimmt **Wix-Abschluss erneut
   prüfen** den bestätigten Status. Der Statusabgleich bleibt lesend und
   erzeugt keinen weiteren Fulfillment-Aufruf. Bei weiteren Fällen folgt der
   nächste, sonst schließt das Popup.
   Bei bereits bestätigtem Wix-Status **Erfüllt** zeigt das Popup
   **Mailversand bestätigen**. Die Bestätigung dokumentiert den separaten
   Mailversand, und ein erneuter Statusabruf prüft den Wix-Abschluss.
8. **Später / Schließen** belässt offene Fälle in der Warteschlange.
   Der Digital-Button und ein späterer START ermöglichen Wiederaufnahme.

Für ausdrücklich freigegebene Altbestellungen enthält
`digital_licenses.approved_legacy_wix_order_ids` die jeweilige Wix-ID.
Aktuell gilt die Freigabe für Bestellung 22051, die vor der Ländersperre
gekauft wurde. Wix muss den Auftrag weiterhin als genehmigt und bezahlt
bestätigen. XW-Office prüft das aktuell vor der PDF-Erstellung und dem
Outlook-Entwurf. Mit finalisierter Rechnung startet die PDF-Erstellung für
diesen Fall auch beim Öffnen über **Digital** automatisch.

## Produktivabnahme

Der Office- und Website-Code werden auf `origin/main` integriert. Die
Website-Live-Veröffentlichung ist ein separater Wix-Editor/CLI-Publish
nach dem Website-Publish-Runbook; Git-Push allein ist keine Live-Freigabe.
Die Abnahme verwendet synthetische PDFs, simulierte Wix/sevDesk-Antworten
und Outlook-COM-Mocks. Keine echten Bestellungen, Mail-, Zahlungs-,
Druck- oder Fulfillment-Aktionen zur Prüfung.

Die Suche, die Checkout-Übernahme und der Abschluss verwenden die gleichen
Freigaberegeln für Blechhauf'n und Mnozil Brass. Der Checkout prüft auch
Warenkörbe mit mehr als 25 unterschiedlichen Artikeln in Gruppen. Die
Bestellseite übernimmt bis zu 25 digital verfügbare Titel und zeigt die
Handlinggebühr bei der Übernahme an.

## Nachprüfung am 12.12.2026

- Ein synthetischer Wix-Timeout mit später bestätigtem Status schließt den
  offenen Fall beim nächsten Statusabgleich. Das ist auch nach Aufbau eines
  neuen Services mit derselben persistenten Vorgangskennung getestet.
- Personalisierte PDFs erhalten jetzt vollständige internationale Namen.
  Die Prüfung liest beide Wasserzeichen aus einer echten PDF aus. Lange
  Namen werden an die Seitenhöhe angepasst. Bereits vorbereitete Dateien
  aus früheren Versionen werden bei erneuter Vorbereitung regeneriert.
- Der Outlook-Helfer erhält Namen und Dateipfade als JSON, das sich über die
  Windows-Codepage verlustfrei übertragen lässt. COM wurde mit synthetischen
  Anhängen und Rückgabewerten geprüft.
- Native Qt-Sichtprüfung im Dark-Gold-Theme bei 1040 × 680 und 850 × 620
  logischen Pixeln, gemessenes DPR 2,5. Die PDF-Vorschau ist scrollbar und
  die Aktionen bleiben sichtbar. Screenshots in `.tmp/digital-licenses-audit/`.

## Outlook-Wiederaufnahme für Bestellung 22051 am 16.12.2026

- Das lokale Protokoll enthält um 13:20:17 einen Timeout nach 120 Sekunden.
  Outlook Classic lief ohne sichtbares Hauptfenster und antwortete weder auf
  den COM-Zugriff noch auf `/recycle`. Nach dem freigegebenen Neustart war der
  Outlook-Abgleich erfolgreich. Das Absenderkonto enthielt zum exakten
  Bestellbetreff keinen Treffer in Entwürfe, Postausgang oder Gesendet.
  Der Abgleich über `/recycle` nutzte danach erneut denselben Outlook-Prozess.
- 83 fokussierte pytest-/pytest-qt-Tests und acht Smoke-Tests für Outlook,
  KUNDENMAIL und START bestanden. Ruff und gezieltes mypy bestanden. Die
  Tests prüfen die Wiederaufnahme nach einem Timeout, den Schutz vor einem
  zweiten Entwurf und den gespeicherten Entwurf bei gestörter Fensteranzeige.
- Durchsicht des nativen Dialogs bei 850 × 620 und 1040 × 680 logischen
  Pixeln (DPR 1,5625) mit synthetischen Daten, Seitenwechsel, Zoom und
  Scrollen. Screenshots in `.tmp/outlook-22051/`. Der tatsächliche Test am
  Outlook-Postfach blieb lesend. Der Kundenversand steht aus.
