# PLC-Paketnachweis

## Ablauf in RECHNUNGEN

1. Beim Erstellen eines PLC-Labels erfasst XW-Office die zum Zeitpunkt des Aufrufs zugeordneten physischen Artikel je Paket. Digitale Artikel werden ausgeschlossen. Die Daten werden vor dem Webservice-Aufruf dauerhaft gespeichert und erst nach erfolgreicher PLC-Antwort als erstellte Sendung angezeigt.
2. **Pakete & Versand** und **PDF ▾ → Paketinhalt & Tracking** öffnen den Versandarbeitsplatz. Packlisten sind ab einem Paket verfügbar. Bei einem Paket bleibt der automatische Listendruck aus.
3. Bei genau einem Paket und genau einem PLC-Code ist die Zuordnung eindeutig. Bei mehreren Paketen bleibt sie offen, bis der Code vom tatsächlichen Paketlabel im Nachweisdialog gescannt oder eingegeben und bestätigt wurde. Die Reihenfolge der PLC-Antwort ist kein Zuordnungsbeleg.
4. Liegt eine originale TrackingData-v2-XML-Datei der Österreichischen Post vor, kann sie im Nachweisdialog importiert werden. Der Import speichert nur Ereignisse zu PLC-Codes der ausgewählten Rechnung, ist anhand von Ereignis-ID und Code wiederholbar und hält den SHA-256-Fingerabdruck der Quelldatei fest.

Die lokale Label-Erstellung oder ein Druckauftrag beweisen keine Übergabe an die Post. Annahme und Zustellung werden anhand importierter Post-Ereignisse und der offiziellen Sendungsverfolgung geprüft. Laut offizieller Event-/Reason-Liste steht `ANA` für Annahme, `ZUS` für Zustellung und `ANI` für Annahme im Ausland; `AVI` bedeutet nur elektronische Ankündigung. Die Ereigniszeit wird im Format der Post-Datei angezeigt. Ohne importierte Post-Daten verweist der Dialog auf die offizielle Sendungsverfolgung.

## Neue und spätere Lieferungen

Eine spätere Teillieferung erhält eine neue PLC-Sendung mit eigenem Label, Packliste und Trackingcode. Ein zusätzliches Packstück innerhalb einer bereits erzeugten Sendung ist kein verlässlicher Weg, um eine zeitlich spätere Übergabe mit eigener Packliste und Annahme nachzuweisen. Der lokale Dialog erstellt dafür wie bisher eine weitere Sendung mit Referenzsuffix.

Artikel in `ColloArticleList` werden im aktuellen Webservice nur dort übertragen, wo die Zollabwicklung sie benötigt. Das Feld ist laut PLC-API beschrieben, sein Verhalten für inländische Sendungen ist jedoch im Post-Testsystem noch nicht bestätigt. Die strukturierte lokale Zuordnung und die Packlisten funktionieren ohne diese Annahme.

## Inbetriebnahme

Vor dem Einsatz auf einer vorhandenen Datenbank `alembic upgrade head` ausführen. Die Migration `037_plc_parcel_evidence` legt die Paket- und Trackingtabellen an und erweitert `plc_shipment`. Frühere Labels haben keinen rückwirkend erzeugbaren strukturierten Paketinhalt; ihre archivierten PDFs bleiben einsehbar. Für automatische Trackingdaten ist ein Trackingdaten-Vertrag bzw. Zugang der Post erforderlich. Der Dateiimport funktioniert ohne direkte Schnittstellenfreischaltung, sobald eine originale XML-Datei vorliegt.

Quellen: [PLC How-tos](https://www.post.at/-/media/dokumente/de/geschaeftlich/versenden/paket/howtos_plc_de.pdf), [Trackingdaten v2](https://assets.post.at/-/media/Dokumente/De/Geschaeftlich/Versenden/Paket/Trackingdaten_Kundeninfo_V2.pdf), [Event-/Reason-Liste](https://secure.post.at/downloads/EventReasonList.xlsx?modal=0), [Sendungsstatus](https://www.post.at/p/c/hilfe-sendungsstatus), [Post-API](https://customerservices.post.at/).


## Pakete & Versand

In RECHNUNGEN die Rechnung auswählen und **Pakete & Versand** öffnen.
Der Reiter **Packen** zeigt die aktuelle Aufteilung. **Vorschau** erstellt
eine temporäre Datei. **PDF speichern** archiviert die Fassung. **Packliste
drucken** reiht die Liste ein. Das Erstellen eines Labels ist ein eigener
Schritt über **Weiter zum PLC-Label**. Bei einem Paket bleibt der automatische
Listendruck aus. Bei mehreren Paketen wird die identische, bereits eingereihte
Version wiederverwendet. Während einer Ausgabe oder Nachbereitung sind
die Eingaben und der Reiterwechsel gesperrt. Der Status unter dem
Packbereich zeigt den laufenden Vorgang.

**Verlauf** zeigt Paketinhalt und Tracking. Strg+F führt zur Suche. Die
Auswahl der offenen Pakete dient der Codezuordnung. Die Auswahl folgt
der Suche und dem Filter. Nach einem ungültigen Code ersetzt der nächste
Scan die markierte Eingabe. Enter bestätigt den Code für das ausgewählte
Paket und führt zum nächsten sichtbaren offenen Paket derselben Sendung.
Ein XML-Ereignis belegt
nur den gemeldeten Vorgang. Eine elektronische Ankündigung ist keine Annahme.
Bei lückenhafter Historie bleibt die automatische Zuordnung gesperrt.
**Belege prüfen** dokumentiert die ausgewählte Auftragszeile und die Stelle
im Original. Die Differenz ist eine fehlende Zuordnung. Der Abgleich
verändert keine Liefermengen.

Ab Migration 043 führt die gemeinsame Datenbank die Dokumentversionen,
Prüfsummen, Drucksperren, Auftragskennungen und Änderungen. Die PDFs bleiben
im jeweiligen Archiv. Bei einem anderen Arbeitsplatz muss das Original am
gleichen relativen Archivpfad verfügbar sein. Altdateien ohne verbindlichen
Hash sind Kandidaten für den Abgleich. Der Nachdruck aus dem Rechnungsmenü
verlangt eine hinterlegte Prüfsumme. Vor der Ausgabe prüft die Warteschlange
Dokument-ID, Version, Archivschlüssel und Hash im gemeinsamen Speicher.
Die Spooler-Bestätigung wird nur im Mandanten des Dokuments übernommen.
Ein unklarer Druckstatus sperrt weitere Aufträge bis zur Klärung.

**Verlauf → Nachbereitung fortsetzen** verwendet die gespeicherte PLC-Antwort
und die geprüften Originale. Bei fehlendem Original oder unklarem Druckausgang
bleibt der Schritt gesperrt. Der Codewechsel benötigt eine Begründung.
**Belege prüfen → Weitere Lieferung freigeben** erfordert explizite Mengen
und eine Begründung. Eine Freigabe ist nur einmal für die angegebenen
Basisstücke verwendbar. Die Freigabe selbst erzeugt keinen Auftrag.

Migration 043 ergänzt den Mandantenkontext anhand von Wix-Konto und Website.
Für bisher ungebundene Datensätze bleibt eine manuelle Prüfung erforderlich.
Alte XML-Einträge ohne Betriebsmodus bleiben als LEGACY erhalten und sind
im modusspezifischen Verlauf ausgeblendet.


Auch bei bereits dokumentierten Teilmengen prüft **RECHNUNGEN → Pakete & Versand**
die gefundenen Labels und Packlisten gegen den gemeinsamen Nachweis. Bei einem
zusätzlichen oder abweichenden Original bleiben Vorbelegung und Einreichung
gesperrt. Unter **Verlauf → Belege prüfen** lässt sich die Zuordnung prüfen.

Nach einer PLC-Antwort legt die lokale Nachbereitung die Originale zunächst
unter .pending im Archiv ab. Das Dateisystem muss Hardlinks unterstützen.
Beim Fortsetzen prüft die Anwendung die Prüfsummen vor der weiteren Ausgabe.
Bei einem fehlenden Original muss die Datei auf dem bearbeitenden PC verfügbar
gemacht werden. Die Nachbereitung verwendet die bestehende Antwort.


**Verlauf → Belege prüfen** zeigt bestellte, dokumentierte und ungeklärte
Mengen. Die Dokumentauswahl enthält Packlisten. Bei geänderter Auftrags-ID
oder Bestellmenge hält die Vorbelegung an. Für eine lokale Gewichtskorrektur
im Packbereich den Artikel doppelt anklicken und Stückgewicht ändern wählen.


Beim Öffnen des Artikelabgleichs ermittelt die Anwendung für Archivkandidaten
die Prüfsumme im Hintergrund. Vor dem Speichern der Dokumentstelle zeigt sie
den Dateinamen und SHA-256 zur Bestätigung an. Wird die Datei zwischenzeitlich
ersetzt, schlägt die Prüfung fehl. Den Abgleich dann neu öffnen und die
Dokumentstelle erneut prüfen. Während des Speicherns sind die Eingaben
und das Schließen gesperrt. Anschließend bleibt die korrigierte Zeile
ausgewählt.


Im Tab **Packen** steht B2B oder B2C neben den Werkzeugen. Die Anzahl
verfügbarer Gratisstücke berücksichtigt bereits vergebene Zugaben.
Unter **Verlauf** wechselt die Auswahl LIVE oder TEST die Archivansicht
und das Ziel für Tracking-XML. Während einer Abfrage bleibt die Auswahl
gesperrt. Artikelabgleich und Nachbereitung sind im LIVE-Verlauf verfügbar.


Unter **Verlauf → Code korrigieren** den neuen Code und den Grund eingeben.
Ist der Code bereits einem anderen Paket derselben Sendung zugeordnet,
fordert der Dialog die Bestätigung des Tauschs an. Beide Änderungen werden
mit den bisherigen und neuen Codes protokolliert. Eine zwischenzeitlich
geänderte Zuordnung sperrt den Vorgang.

Der Verlauf zeigt die XML-Quellzeit zusätzlich zur Zusammenfassung. Zeiten
mit Offset werden in der Zusammenfassung auf Wien umgerechnet. Fehlt die
Zeitzone, bleibt die Uhrzeit erhalten und wird entsprechend gekennzeichnet.
Die Wiener Zeit trägt die Kennzeichnung CET oder CEST. Der Verlauf sortiert
die Ereignisse mit Zeitzone nach dem tatsächlichen Zeitpunkt. Beim Wechsel
zur Winterzeit kann die angezeigte Uhrzeit dabei zurückspringen. Ereignisse
ohne Zeitzone stehen in einer eigenen Gruppe in der Reihenfolge ihrer
übermittelten Uhrzeiten.
Ein mehrfach verwendeter Trackingcode im selben Mandanten und Betriebsmodus
sperrt die automatische Zuordnung der Postereignisse.


Bei **RECHNUNGEN → PDF → Pfeil → Archivierte Packlisten** und **Drucken →
Archivierte Packlisten** bestimmt der Zeitstempel im Namen die Reihenfolge.
Die neueste Version steht zuerst. Für den Nachdruck braucht die Datei eine
gültige hinterlegte Prüfsumme. Die Packliste hält Artikel zusammen, soweit
sie auf eine Hälfte passen. Bei längeren Artikeln kennzeichnet Forts. die
Fortsetzung. Die Ausgabe prüft den Text jeder Hälfte vor dem Speichern.


Mit Tab zwischen den Feldern, Tabellen und Aktionen wechseln. Innerhalb
der Tabelle mit Pfeiltasten navigieren, mit F2 die Menge bearbeiten und
mit Enter übernehmen. Escape verwirft die laufende Bearbeitung. Eine
fokussierte Aktion mit der Leertaste auslösen. Im schmalen PLC-Schritt
stehen Adressdaten und Paketinhalt untereinander. Die Ansicht ist scrollbar.


**Verlauf → Dokumentauswahl → Neuausgabe** ist für eine fehlende Packliste
mit gesichertem Stand verfügbar. Nach Bestätigung entsteht ein eigenes PDF
mit dem Hinweis NEUAUSGABE auf jeder Hälfte. Die Sendung behält den Bezug
zum Original. Die Neuausgabe löst weder Druck noch Anrechnung aus.


Bei **Belege prüfen → Weitere Lieferung freigeben** gilt die Freigabe
einmalig für die ausgewählten Basisstücke und die erfassten Bestellmengen.
Ein abgeschlossenes Altlabel ohne Inhalt bleibt im Verlauf ungeklärt.
Die begründete Ersatzlieferung kann separat eingereicht werden. Offene
Anfragen, unklare Antworten und ausstehende Nachbereitung sperren die
Einreichung weiterhin. Bei geänderten Mengen oder Gratisstücken ist die
Freigabe ungültig. Nach erneutem Öffnen bleibt die Restverteilung gesperrt.


**Weiter zum PLC-Label** zeigt den Stand der Packliste. Bei Änderungen
an Gewichten, Mengen oder Referenzen prüft der Dialog die Fassung erneut.
Währenddessen steht „Packliste wird geprüft …“ im Status. Bei einer
veralteten Druckfassung nennt der Dialog die gedruckte und die aktuelle
Version, soweit die aktuelle Fassung bereits gespeichert ist. Zum Packen
zurückkehren, die geänderte Aufteilung prüfen und die neue Fassung drucken.
Vor der Reservierung prüft der PLC-Service die vorhandene passende Version
und ihre Prüfsumme. Fehlende oder veränderte Dateien sperren die Einreichung.
Bei einem Paket bleibt der Listendruck optional. Bei mehreren Paketen weist
die Aktion auf den Listendruck hin. Polling verwendet „Importdatei erstellen“.


Im **Verlauf** erscheint bei genau einem historischen Datensatz ohne
Rechnungs-ID das Label mit exakt passender Referenz und Rechnungsnummer
als Archivkandidat. Bei konkurrierenden Treffern entfällt dieser Hinweis.
Die LIVE-Sperre bleibt bestehen. Beim Paketwechsel wählt der Verlauf die
eindeutig belegte Packliste oder das belegte Label. Fehlt beides, ist die
Dokumentauswahl leer. Archivkandidaten lassen sich gezielt auswählen.


**RECHNUNGEN → Drucken → Archivierte Packlisten** bietet den Nachdruck
für geprüfte Originale der ausgewählten Rechnung an. Bei PLC-Label und
Zollformular prüft XW-Office die Originale und die A5-Druckfassung vor
dem ersten Druckjob. Die Dokumente müssen zur selben Sendung gehören.
Im Rückfragedialog ist Abbrechen vorausgewählt. TEST-Dateien liegen im
Unterordner TEST. Auch die Suche bei einer doppelten Anfrage bleibt dort.


**RECHNUNGEN → Pakete & Versand → Verlauf → Zuordnung korrigieren**
steht bei belegten LIVE-Paketinhalten zur Verfügung. Die betroffene
Position oder das ganze Paket wählen, den Korrektur- oder Stornobeleg
und die Begründung angeben und die negativen Mengen prüfen. Abbrechen
ist vorausgewählt. Nach Bestätigung erscheint je Position eine Gegenbuchung
mit Zeit, Zeilen-ID, Basis, Gratisstücken, Beleg und Begründung im Verlauf.
Das ursprüngliche Manifest bleibt erhalten. Die Korrektur betrifft nur
die Versandmengen in XW-Office. Sie löst weder PLC-Storno noch Druck,
Lagerbuchung oder Wix-Änderung aus. Während der Speicherung zeigt der
Kopf „Änderung wird gespeichert …“. Die Reiter sind vorübergehend
gesperrt. Danach die Rechnung neu öffnen.
Der alte Packentwurf ist gesperrt. Unbekannte Inhalte, ausstehende
Nachbereitung und doppelte Gegenbuchungen bleiben gesperrt.


**Verlauf → Dokument auswählen → Druck abgleichen** erscheint bei
unklarem Druckausgang. Die Auftrags-ID und die Quelle aus einem belegten
Druckauftrag eingeben. Dateiname und Prüfsumme vor der Bestätigung prüfen.
Der Abgleich ordnet den vorhandenen Auftrag zu und protokolliert den
Zeitpunkt der Prüfung. Ohne Nachweis bleibt die Sperre bestehen. Der
Abgleich erzeugt keinen weiteren Job und behauptet keine Druckbestätigung.
Anschließend kann **Nachbereitung fortsetzen** fehlende Schritte erledigen.


**Packen → Nach Gewicht verteilen** gruppiert die bereits zugeteilten
Mengen einschließlich Gratisstücken. Der Rest bleibt offen. Die Vorschau
zeigt Warengewicht und Reserve. Erst Übernehmen ändert die Aufteilung.
Das vorgeschlagene Bruttogewicht erscheint als Platzhalter. Für das Label
die tatsächlichen Paketgewichte eingeben. Eine Liste ohne Wiegung trägt den
Hinweis „Gewicht nicht erfasst“. Geänderte Stückgewichte erfordern bei
Teillieferungen eine erneute Bestätigung.


Im **Verlauf** erscheinen mehrfach vergebene Codes als Konflikt.
Solche Codes sind für Scan, Korrektur und XML-Zuordnung gesperrt.
Der Abgleich gilt je Mandant und Betriebsmodus. Die Annahme- und
Zustellzeiten aus der XML bleiben getrennt nach Zeitbezug sichtbar.
Der Filter „Annahme offen“ schließt zugestellte Pakete aus, auch wenn
für sie die Annahmezeit unbekannt ist. Das Packlistenmenü zeigt die
Zeit aus dem Dateinamen einschließlich Sekunden und, sofern vorhanden,
Mikrosekunden.


Beim **Artikelabgleich** prüft XW-Office die ausgewählte Dokumentstelle
zusätzlich anhand ihres Textinhalts. Eine erneut gespeicherte PDF-Version
mit unverändertem Abschnitt lässt sich für dieselbe Auftragszeile nicht
als zweite Lieferung erfassen. Bei abweichender Bestellreferenz im Cache
bleibt der Entwurf gesperrt. Der Rechnungseinstieg übergibt das ausgewählte
Archiv vor dem Laden an Packen und Verlauf.


Vor dem Versand eines regulären Entwurfs prüft XW-Office die lokalen und
gemeinsamen Fortschrittsdaten, die bekannten Sendungen und das Archiv
erneut. Bei zwischenzeitlichen Änderungen die Rechnung neu öffnen und die
Belege prüfen. Für eine separat freigegebene Ersatzlieferung gilt die
gebundene Freigabe. Bereits verwendete Referenzpaare sind für neue
archivierte Aufträge gesperrt. Eine Folgesendung erhält ein eigenes Paar.


**Packen → Gratisstücke vorschlagen** berücksichtigt die bereits zugeteilte
Basismenge, vorhandene Gratisstücke und die verbleibende B2B-Grenze.
Die Änderungen je Paket und Artikel erscheinen vor der Bestätigung.
Abbrechen ist vorausgewählt. Mit Strg+I oder Doppelklick auf den Artikel
öffnet sich die Detailansicht. Mit Bild ab lässt sich der Titel bis zur
Zeilen-ID durchblättern. Bestellmenge, zugeteilte Menge und Quelle bleiben
sichtbar. „Stückgewicht ändern“ öffnet die lokale Gewichtskorrektur.
Bei gleicher Auftragsgrundlage bleibt ein bearbeiteter Entwurf beim
erneuten Laden erhalten. Bei geänderten Mengen, SKUs, Titeln oder
Sondertiteln werden die Rückgängig-Liste und die Teilmengenbestätigung
zurückgesetzt. Ändert sich eine Bestellposition vor der Ausgabe, die
Rechnung neu öffnen. Unter **Verlauf → Nur Archiv**
ist das gewählte Original direkt erreichbar.


**RECHNUNGEN → Drucken → PLC-Label** zeigt für ein ungewogenes Einzelpaket
die Tarifvorschau zum Auftragsgewicht. Die Grundlage steht im Tooltip.
Für die Einreichung das gemessene Bruttogewicht eintragen. Nach einer
Gewichtsverteilung bleiben Vorschläge als Platzhalter sichtbar.
Die Vorschau übernimmt erst nach Bestätigung die eingegebenen Mengen.

**Pakete & Versand → Verlauf** wählt bei einer identischen Archivkopie das
registrierte Original. Nach der Hashprüfung erhält die PDF-Anwendung den
Seitenhinweis zur ersten Seite des gewählten Pakets. Ob sie direkt dorthin
springt, hängt vom installierten PDF-Programm ab.


**RECHNUNGEN → Pakete & Versand → Verlauf → Belege prüfen**. Artikelzeile
und Packliste auswählen. Unter **Dokumentstelle erfassen** Seite, Hälfte
(1 links, 2 rechts), Paket, Basis und Gratis angeben. Bei einer Korrektur
den Grund ergänzen. Bei mehreren PDF-Versionen derselben Lieferung die
gleiche Lieferungs-ID verwenden. Für dieselbe Auftragszeile im selben
Paket zählt die letzte bestätigte Korrektur, auch wenn sie auf einer
anderen Seite oder Hälfte steht. Die früheren Dokumentstellen bleiben
im Verlauf sichtbar. Ohne Lieferungs-ID gilt die jeweilige Prüfsumme
als Bezug.

Die Vorschau zeigt den Text der gewählten Hälfte, die Auftragszeile,
Dateiname und SHA-256. Die Paketnummer im Kopf muss zur Eingabe passen.
Die Artikelnummer, Mengen und die richtige Auftragszeile vor der
Bestätigung vergleichen. Bei fehlender eindeutiger Paketüberschrift bleibt
die Zuordnung gesperrt. Escape bricht ab. Beim Speichern wird die Datei
erneut geprüft. Der Tooltip der Spalte **Auf Listen** zeigt den Verlauf
mit Dokumentstelle, Mengen und Gründen. Neue Einträge enthalten auch
Dateiname und Erfassungszeit. Eine gekennzeichnete Neuausgabe desselben
Abschnitts zählt für dieselbe Auftragszeile nur einmal.


**Weitere Lieferung freigeben** prüft die Auftragsdaten vor der Freigabe
und erneut vor Speichern, Druck und Versand. Offene Anfragen, ungeklärte
Druckaufträge, ausstehende Nachbereitung sowie widersprüchliche lokale
oder gemeinsame Fortschrittsdaten sperren die Freigabe. Zusätzliche oder
abweichende Archivbelege müssen zuerst geklärt werden. Eine abgeschlossene
Altsendung ohne Inhaltsdaten kann bei sonst eindeutigem Stand Anlass für
eine begründete Ersatzlieferung sein. Die Freigabe gilt für den geprüften
Versandstand. Bei zwischenzeitlichen Änderungen die Rechnung neu öffnen
und die Belege prüfen. Frühere Freigaben ohne gesicherten Versandstand
müssen vor der Verwendung erneut erteilt werden.


**Verlauf → Rest packen** lädt den aktuellen Auftrags- und Versandstand
erneut. Währenddessen sind die Packaktionen gesperrt. Bei einem Ladefehler
zeigt **Erneut laden** den Weg zurück zur Prüfung. Ohne offene Stücke
bleibt die Aktion deaktiviert. Im TEST-Verlauf ist sie ausgeblendet.
Bei unverändertem Stand bleibt der Entwurf erhalten. Nach dem Wechsel
steht der Fokus in der ersten Mengenspalte. Mit F2 bearbeiten und mit
Enter übernehmen.


Auch der Wechsel vom Verlauf direkt auf den Reiter **Packen** prüft
die offenen Mengen erneut. Bei gleicher Auftragsgrundlage bleibt die
bearbeitete Teilmenge erhalten. Vor **PDF speichern**, **Packliste
drucken** und der PLC-Einreichung prüft die Anwendung erneut die
Auftrags-ID, Zeilen und Mengen, den Versandstand und die Archivbelege.
Bei einer Änderung die Rechnung neu öffnen und die Belege prüfen.


Nach einer erfolgreichen PLC-Antwort sind die Basisstücke angerechnet.
Solange die Nachbereitung offen ist, bleibt **Rest packen** gesperrt.
Ein ungeklärter Druckauftrag sperrt weitere Druckaufträge und neue
Reservierungen derselben Rechnung im selben Betriebsmodus und Mandanten.
Im Verlauf das betreffende Dokument wählen und den Druckauftrag anhand
des Warteschlangenbelegs abgleichen. Nach dem Abgleich und gegebenenfalls
**Nachbereitung fortsetzen** prüft XW-Office die noch verfügbaren Mengen
erneut. Die Prüfung erzeugt keinen weiteren Auftrag.


Bei **Druckausgang unklar** zuerst **Druck abgleichen**. Die Schaltfläche
**Nachbereitung fortsetzen** bleibt bis zum Abgleich deaktiviert. Für
Dokumente einer Sendung mit offener Nachbereitung ist auch der Nachdruck
aus dem Rechnungsmenü gesperrt. Nach Abschluss lässt sich ein Original
wieder bewusst nachdrucken.


**Verlauf → Zuordnung offen** findet auch den unbestätigten Code einer
Sendung, wenn Paket 1 bereits bestätigt ist. Der Treffer zeigt die
Sendung und öffnet über **Sammellabel** das geprüfte Label dieser
Sendung. Für die Zuweisung die Suche löschen und das offene Paket
auswählen. Die Suche selbst ändert keine Zuordnung. Unter **Nur Archiv**
bleibt die ausgewählte Datei beim Aktualisieren erhalten, solange sie
weiterhin im Archivverzeichnis aufgeführt ist.


### Labelvorgänge ohne Paketmanifest

Unter RECHNUNGEN → Pakete & Versand → Verlauf steht bei alten Vorgängen
ohne Paketzeilen „Paketinhalt unbekannt“. Der erste PLC-Code hilft beim
Wiederfinden. Die Suche erfasst alle Codes des Vorgangs. Die Details zeigen
die Codes der Sendung und das Sammellabel bei geprüftem Original. Die
Paketzuordnung bleibt offen. Über „Belege prüfen“ lassen sich die
unabhängigen Packlisten abgleichen.

Eine neue Zuordnung oder Korrektur im Artikelabgleich macht eine bereits
erteilte Freigabe ungültig. Das gilt auch bei Änderungen auf einem anderen
PC. Bei „Artikelabgleich geändert“ den Dialog schließen, **Belege prüfen**
erneut öffnen und die geänderten Mengen kontrollieren. Für eine weiterhin
erforderliche Lieferung die Freigabe neu erteilen. Frühere Freigaben ohne
Prüfsumme des Abgleichs müssen ebenfalls erneut erteilt werden.

Ein gemeinsamer Artikelabgleich bleibt auch sichtbar, wenn die betreffende
Packliste nur auf einem anderen PC liegt. Die automatische Vorbelegung und
Reservierung setzen voraus, dass die Zuordnung mit genau einem gespeicherten
Paket übereinstimmt. Geprüft werden PDF-Prüfsumme, Paketnummer, Zeilen-ID,
Basis und Gratisstücke. Bei Abweichungen **Belege prüfen** und eine tatsächlich
erforderliche Lieferung separat freigeben. Die Zuordnung verändert den
Versandstand allein durch das Erfassen nicht.

### Übergaben im CoPilot

Der CoPilot wertet die Post-Annahme nur für LIVE im selben Wix-Konto
und auf derselben Website wie der Versandarbeitsplatz aus. Bei fehlendem
passendem Ereignis bleiben Übergabezeit und übergebene Stückzahl leer.
Der CoPilot zählt nur die Auftragszeilen der belegten Pakete. Ein
erfüllter Wix-Auftrag allein belegt keine Übergabe an die Post.
