# Cover-Hintergründe (LAYOUT → COVER)

Hier können textfreie JPG-, PNG- und WebP-Vorlagen für den Desktop-Cover-Designer
abgelegt werden. Der Designer bietet zusätzlich die Originalvorlagen aus dem
synchronisierten OneDrive-Unterordner `02 XeisWorks/29 Web-Grafiken/Cover-Hintergründe`
an. Die OneDrive-Wurzel wird kontobezogen auf dem jeweiligen PC ermittelt.

- Hochformat etwa 746 × 1000 px; höher aufgelöste Dateien sind möglich.
- Das weiße Schriftfeld, Schlagschatten, Logo und Artwork gehören zur Vorlage.
  Keine Beispieltexte in die Vorlage einbrennen.
- Linkes Schriftfeld (wie Blasmusik/Astronaut) oder mittiges Schriftfeld
  (wie Mnozil/Blechhaufn) im Designer wählen. Der schwarze Editionsbalken ist
  fest 192 × 20 px bezogen auf 1000 px Höhe – keine variablen Balken in neue
  Vorlagen einbauen.
- Die Originalschriften **Deneane** und **Book Antiqua** müssen lokal installiert
  oder als lizenzierte Dateien im privaten OneDrive-Ordner
  `02 XeisWorks/14 Schriftarten/Cover Renderer` vorhanden sein. Keine Fontdateien
  ins Repository einchecken.
- Private bzw. lizenzierte Hintergründe nicht ohne entsprechende Freigabe
  committen. Das Originalmaterial ist bereits über OneDrive verfügbar;
  dieses Verzeichnis eignet sich für zusätzlich freigegebene Repo-Vorlagen.

Die Positionen basieren auf dem vorhandenen 746 × 1000 px Astronaut-Original.
Die Titelgröße ist 40 px (eine Zeile) bzw. 34 px (zwei Zeilen), bei langen
Titeln wird innerhalb des festen Titelbereichs verkleinert. Alle weiteren
Textanker sind unveränderlich; die Beschriftung „ARRANGEUR:“ ist fest.
Der alte sevDesk-Designer zeichnete die Karte und den Balken neu und verwendete
teilweise Ersatzschriften. Der eigenständige Desktop-Designer erhält das
Original-Artwork und prüft die tatsächlichen Schriftfamilien. Die getrennte
Product-Hub/Web-Cover-Pipeline und ihre COVER_SPEC.yaml bleiben unverändert.

Export: JPG (95 % Qualität) oder PNG, proportional auf 1000 px Höhe.
