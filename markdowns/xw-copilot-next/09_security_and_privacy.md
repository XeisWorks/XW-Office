# 09 · Datenschutz und sichere Übergabe

Diese technische Planung ersetzt keine Prüfung des konkreten Betriebs. Grundlage sind [DSGVO](https://eur-lex.europa.eu/eli/reg/2016/679/oj/deu), insbesondere Art. 5, 6, 25, 28, 32 und gegebenenfalls 35 und 44 ff., [Microsofts Tokenvalidierung](https://learn.microsoft.com/en-us/entra/identity-platform/claims-validation), [OWASP zu Prompt Injection](https://genai.owasp.org/glossary/prompt-injection/) und [OpenAI-Datenkontrollen](https://developers.openai.com/api/docs/guides/your-data).

## Schutz nach Datenfluss

| Grenze | Kontrolle | Nachweis |
|---|---|---|
| Outlook → Maildienst | Signatur und Schlüsselrotation, erwarteter Aussteller, Audience, Tenant, Zeitfenster, delegierter Scope, zulässige Client-App und stabile Nutzerkennung. Keine Autorisierung allein anhand einer Mailadresse. | Falsche Audience, Tenant, Rechte und abgelaufenen Token ablehnen. |
| Sitzung → anderes Postfach | Exchange-Delegation und serverseitige Freigabe prüfen. Bei unklarer Identität keine Fachauskunft. Cookies nur mit Origin- und CSRF-Schutz. | Wechsel, widerrufener Zugriff, weitergeleitete Mail und fehlender Shared-Kontext. |
| Maildienst → Office | Enger Dienstvertrag, getrennte Lese- und Schreibrechte, keine lokalen HMAC-Schlüssel im Browser. Zielgruppengerechten Token anfordern. | Fremder Mandant, falsche Rolle und unbekannte Ressource bleiben gesperrt. |
| Nachricht → KI | Mail, Zitat, PDF, Dateiname und Toolresultate als unzuverlässige Daten trennen. Keine Befehle daraus ausführen. Auswahl erlaubter Resolver im Backend. Ausgabe als Text rendern und Links prüfen. | Eingebettete Handlungsanweisung verändert weder Rechte noch Werkzeugliste. |
| KI → Outlook | Sichtbarer Zieltext, aktuelle Mail und Zieladresse, genau eine bewusste Übernahme. Abbruch nach ItemChanged, bei leerem Ergebnis, Sprachfehler, Versionskonflikt oder unbekanntem Kontext. | T02, T03 und T07. |
| Entwicklung → Betrieb | Isolierte Daten, dev-Identitäten, nur genehmigte Zugänge und bereinigte Logs, getrennte Staging-Ziele. | Keine echten Postfachsitzungen, Schlüssel oder sonstigen Zugangsdaten oder Bestellbelege in Tests, Screenshots oder Commits. |

**Schreiben als gesonderter Vorgang.** Die KI formuliert höchstens einen Vorschlag. Das Backend prüft Objekt, Betrag, Währung, Rolle und Revision und erzeugt eine befristete Vorschau. Die Bestätigung bindet Nutzer, Mandant, Ziel, Aktion, Payload-Hash und Ablauf. Geänderte Daten verlangen eine neue Freigabe. Einmalige Ausführung mit fachlichem Eindeutigkeitsschlüssel, atomarem Claim und Audit. Bei unklarem Providerergebnis bleibt der Vorgang ungeklärt und gesperrt, auch mit neuem Request-Key. Erst mit verifiziertem Abgleich auflösen. Das [bestehende Claim-Muster](../../src/xw_office/services/invoice_processing/operation_claims.py) vor Übernahme auf Eignung prüfen.

**Netzwerk.** Pro Nutzer, Mandant und Quelle begrenzen. Ein Zeitbudget für die gesamte Interaktion. Nur idempotente Lesezugriffe nach vorübergehendem Ausfall begrenzt und mit Jitter wiederholen, `Retry-After` beachten. Keine automatischen Wiederholungen unklarer Schreibvorgänge. Fehler liefern eine sichere Kategorie und Referenz, keinen Provider-Body.

**Datenlebenszyklus.** Mail und Entwurf standardmäßig nur in der aktiven Sitzung. Bestehende START-Auszüge haben einen eigenen Zweck, eine eigene Zugriffsregel und eine zu dokumentierende Löschfrist. Für Beispiele aktive Zustimmung und Widerruf in der Anwendung vorsehen. Löschpfade einschließlich Suchindex, Sicherung und Wiederherstellung erproben. Audit protokolliert Akteur-Referenz, Objekt-Referenz, Aktion, Zeitpunkt, Freigabe und Ergebnis, ohne Rohtext, Betreff, Links oder Token. Debugdetails und Screenshots nur synthetisch.

Vor Aktivierung Rechtsgrundlage, Informationspflichten, Auftragsverarbeitung, Unterauftragnehmer, Regionen, Drittlandtransfer, Speicherfristen und gegebenenfalls Folgenabschätzung dokumentieren. `store:false` setzen, soweit unterstützt. Es beseitigt nicht automatisch alle Missbrauchsprotokolle des Anbieters. Keine produktive Inhaltsverarbeitung allein aufgrund eines erfolgreichen technischen Tests freischalten.
