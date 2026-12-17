# 03 · Zielarchitektur und Entscheidung

**Empfehlung C.** Den bestehenden privaten Mailclient und seinen Dienst als Einheit weiterentwickeln. XW-Office liefert kleine, authentifizierte Fachauskünfte. Der Windows-Client kann geschlossen bleiben. Das ist eine Architekturentscheidung für den Pilot, keine Freigabe zur Verlagerung privater Quellen.

| Kriterium | A · Alles in Office, getrennte Artefakte | B · Dünnes Add-in, Office steuert | C · Private Maildomäne, Office-Fachdienste | D · Eigener privater Vermittlungsdienst |
|---|---|---|---|---|
| Wartung und Wiederverwendung | ein Baum, hoher Prüfaufwand je Änderung | wenig Clientcode, Mailregeln wandern nach Office | bestehende Mail- und Geschäftslogik behalten | zusätzlicher Dienst, explizite Adapter |
| Sichtbarkeit | vorab jede Übernahme freigeben, private Inhalte auslagern | Frontend privat, Backend-Sichtbarkeit prüfen | klare Trennung der Quellen und Daten | klare Trennung, dritter Zugriffspunkt |
| Leistung | direkte Aufrufe möglich | eine API, Gefahr großer Antworten | zusätzlicher interner Abruf nur bei Bedarf | weiterer Netzsprung, Caching möglich |
| Deployment und Regression | gemeinsame Pipeline kann Nebenwirkungen haben | Office-Release beeinflusst alle Nutzer | unabhängig, Vertragstests erforderlich | unabhängige Releases, mehr Betriebsarbeit |
| Auth und Sicherheit | gemeinsame Fehlerdomäne | zentrale Entra-Prüfung | Entra am Maildienst, enger Office-Zugriff | separate Gateway-Policy und Rotation |
| Verfügbarkeit | ohne Desktop bei sauberem Importschnitt | an Office gebunden | Textarbeit bei Office-Ausfall möglich | zusätzliche Ausfallstelle |
| Offline | lokale Sitzung, keine Live-Fakten | eingeschränkt | lokaler Text und manuelle Übernahme, keine veralteten Zusagen | wie C |
| Kosten und Wachstum | geringe Grundlast, breitere CI | klein, gemeinsame Skalierung | vorhandene Dienste bevorzugen, getrennt skalieren | zusätzliche Grundlast, erst bei mehreren Konsumenten |

**Wechselkriterium.** D lohnt sich bei mehreren unabhängigen Clients mit abweichenden Freigabe- oder Lastprofilen. Für B müsste die gesamte Mailorchestrierung ohne Verlust und ohne Veröffentlichung ins Office-Backend passen. A erfordert zunächst eine geklärte Sichtbarkeitsstrategie. Keine zusätzliche Datenbank oder Queue allein für den Pilot.

## Anfrage vom Klick bis zum Outlook-Fenster

1. Der Hostadapter erstellt eine Sitzung mit monotoner Generation, Modus, Konto, Zielpostfach, stabiler Item-ID soweit verfügbar und lokaler Entwurfskennung. Jede Änderung entwertet offene Operationen.
2. Der Maildienst prüft die Benutzeridentität und relevante Rollen. Er liest das private Profil revisionsgebunden. Ein lokaler Parser liefert mögliche Referenzen, der Server entscheidet über erlaubte Sucharten.
3. Der Dienst fragt nur die für diese Mail benötigten Auskünfte aus [06](06_xw_office_integration.md) an. Keine Weitergabe fremder Audience-Tokens. Ein authentifizierter Dienstaufruf delegiert nur den geprüften Nutzer- und Postfachkontext. Die Ziel-API autorisiert ihn nochmals.
4. Eine Textantwort enthält Quellenverweise, offene Fragen und die Profilrevision. Der Editor verwirft veraltete Resultate. Jede Bearbeitung, Übersetzung oder Empfängeränderung entwertet die Prüfung.
5. Die sichtbare Endfassung und der aktive Host werden unmittelbar vor dem Office.js-Aufruf abgeglichen. Der Nutzer sendet in Outlook. Eine fachliche Zuordnung benötigt ihren eigenen expliziten Schritt.

## Betrieb

- **PostgreSQL.** Mailprofil, Beispiele und Versionen privat am Maildienst. Office besitzt Zuordnung, START-Prüfung und fachliche Projektionen. Pro Dienst eigene DB-Rechte, keine gegenseitigen Tabellenzugriffe. Fachdatensätze per stabiler Referenz nutzen. Keine zweite Kundendatenbank.
- **Deployment.** Das Mail-Frontend darf unabhängig vom Office-Image gebaut werden. Die Fach-API zuerst additiv bereitstellen und alte Verbraucher während des Piloten weiter unterstützen. Lesbarkeit der vorherigen Vertragsversion und Rollback mit deaktiviertem Kontext prüfen. [Railway dokumentiert Monorepo-Root und Watch Paths](https://docs.railway.com/deployments/monorepo). Vor einer Einschränkung alle gemeinsam verwendeten Pfade ermitteln.
- **Betriebsnachweis.** Getrennte Health- und Readiness-Signale, Build-Kennung und API-Version ohne Konfigurationswerte. Fehlende optionale Quelle bedeutet eingeschränkte Funktion. Fehlende Authentifizierung sperrt den Zugriff. Keine Qt-, COM-, Druck- oder Scanner-Imports beim Web-Start.
- **Offline.** Bei bereits geladener Oberfläche den eigenen Text im Speicher bewahren und Kopieren nach Nutzeraktion anbieten. Keine Hintergrundwarteschlange für spätere Writes. Für den Kaltstart ohne Internet keine Funktionszusage.
