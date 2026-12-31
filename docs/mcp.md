# Privater ChatGPT-MCP-Adapter


Der optionale stdio-Adapter greift über die berechtigungsgeschützte
Assistenten-API auf den Fachkern zu, nicht direkt auf die Datenbank.
Er öffnet keinen öffentlich erreichbaren HTTP-Server.

In der angemeldeten Geräteverwaltung nach dem Deployment einen separaten,
dem jeweiligen Mitglied zugeordneten Assistentenzugang für ChatGPT erstellen.
Der Umfang wird bei der Ausstellung ausdrücklich gewählt und muss zur
Adapterkonfiguration passen:

| Scope | Umfang |
| --- | --- |
| `assistant` (Standard) | Gemeinsame Termine, Aufgaben und Einkäufe lesen und anlegen; Aufgaben und Einkäufe erledigen |
| `personal_assist` | Zusätzlich eigene private Termine lesen und anlegen |
| `calendar_assist` | Gemeinsame und eigene private Termine lesen; eigene Termine und Serien anlegen, bearbeiten und löschen |
| `personal_full` | Kalenderassistenz plus gemeinsame und eigene private Aufgaben und Einkäufe lesen; eigene Listeneinträge anlegen, bearbeiten und löschen sowie sichtbare Listeneinträge erledigen |

Für die persönliche Vollassistenz einschließlich privater Aufgaben und
Einkäufe ausdrücklich einen neuen Zugang **Persönliche Vollassistenz
(Kalender, Aufgaben, Einkauf)** ausstellen. Alte Gerätezugänge werden
nicht automatisch erweitert. Fremde private Einträge bleiben unzugänglich.

Zugangsdaten ausschließlich in einer privaten Datei mit Modus 0600
hinterlegen (nicht in Git, Chat, Kommandozeile oder Tunnelprofil):
`~/.config/familiengewebe/mcp.json` mit den Schlüsseln
`origin` (privater HTTPS-Ursprung ohne Pfad), `login`, `password`
und für die Vollassistenz `"scope": "personal_full"`.
Optional kann `FAMILIENGEWEBE_MCP_CONFIG` auf eine andere private Datei zeigen.

Bei `personal_full` registriert der Adapter die vier Grundwerkzeuge
`kalender_lesen`, `kalender_bearbeiten`, `liste_lesen` und
`liste_bearbeiten`. Lesen mit `scope="visible"` schließt die eigenen
privaten Einträge ein; `scope="shared"` beschränkt die Suche auf gemeinsame
Einträge. Für private Neuanlagen `visibility="private"` ausdrücklich setzen.
`kalender_bearbeiten` ändert bei eigenen Terminen auch Ort, Programm,
Beschreibung, Organisation und Teilnehmer (nur Notiz, kein Versand);
`kalender_lesen` zeigt sie in der Definition. Nicht genannte Angaben bleiben.
Bei unklarem Schreibergebnis zunächst die Operations-ID mit dem jeweiligen
Lesewerkzeug (`action="operation"`) prüfen; nicht blind erneut schreiben.
Details und Eigentümergrenzen: [Assistenten-API](api.md).

`nix build .#family-mcp` erzeugt das native Programm
`result/bin/family-mcp`. Für den vorhandenen Secure MCP Tunnel dessen
stdio-Profil mit diesem Programm als Befehl verwenden. Nur den diesem
Mitglied persönlich zugeordneten Assistentenzugang und Tunnel verbinden;
keine generischen Operator-Tools. Das Tunnelprofil braucht keine
Familiengewebe-Zugangsdaten.

Die produktive Abnahme setzt das aktualisierte Backend (für
`personal_full` mindestens Migration 0011) voraus. Nach regulärem
Deployment gemäß [Produktionsdokumentation](production.md), persönlicher
Ausstellung und Verbindung die vier Werkzeuge im ChatGPT-Katalog und die
Sichtbarkeit eigener privater gegenüber fremden privaten Einträgen prüfen.
Ein erfolgreicher lokaler Build oder eine gemeinsame Familienübersicht
belegt diese persönliche Anbindung noch nicht.

Widerruf erfolgt in Familiengewebe; Tunnel- und Plugin-Verbindung sind
separat einzurichten.

## Einladungen aus Gmail übernehmen

Mit `personal_full` (Fähigkeit `invitations`, Entscheidung des Eigentümers
vom 21.12.2026) registriert der Adapter zusätzlich `einladung_suchen` und
`einladung_uebernehmen`, sofern auf dem Rechner ein Gmail-Lesezugang
eingerichtet ist. Ein Auftrag wie „Übernimm die Einladung zur goldenen
Hochzeit“ läuft so: Suche (nur Betreff, Absender, Datum) → `preview`
(Originalmail mit allen Anhängen wird privat gespeichert; Text, Anhänge,
Vorschläge und lokal per OCR gelesener Kartentext) → nach Bestätigung
`create`. Bereits übernommene Mails und Antworten darauf melden
`known`/`followup` und legen keinen zweiten Termin an. Neue Anhänge bleiben privat.
Für einen gemeinsamen Termin nur bestätigte Anhang-IDs der Vorschau in
`share_ids` auswählen. Die Sichtbarkeit gilt für das Dokument an allen
Verknüpfungen. `share_card=true` erfordert genau ein Bild und keine ID-Liste.
Ein erneuter Import ändert Freigaben und manuell gepflegte Angaben nicht.
`reply` speichert den Status (leer, open, replied, yes, maybe, no), `zone`
die IANA-Zeitzone. Bei `open_end=true` ist der Endzeitpunkt unbekannt.
Gleiche Start- und Endzeit dienen älteren Clients als Platzhalter. Keine Antwortmail, keine Benachrichtigung.

Bei Schemaänderungen den gebauten Adapter aktivieren und den Tunnel neu laden.
Im angemeldeten ChatGPT unter Plugins die bestehende Verbindung aktualisieren.
In einer neuen Unterhaltung Katalog und lesenden Aufruf prüfen. Ein lokales
`tools/list` allein belegt keine Synchronisierung.

Bestehende Gmail-Konfiguration weiterverwenden. Vor einer nötigen
Neuanmeldung `FAMILIENGEWEBE_GMAIL_BROWSER_PROFILE` auf das vorhandene
persönliche Chrome-Benutzerdatenverzeichnis setzen. Ohne Angabe verwendet
der Client das vorhandene persönliche Grabowski-Profil. Der Standardbrowser
wird nur auf Rechnern ohne dieses Profil verwendet. Bei externen Projekten im Testmodus gilt für
Gmail eine Frist von sieben Tagen ab Zustimmung. Die Warnung „ungeprüft“
allein sagt nichts über diesen Status aus. [Google-Dokumentation](https://developers.google.com/identity/protocols/oauth2#expiration)

Ersteinrichtung für neue Installationen

1. In der Google Cloud Console ein **neues** Projekt anlegen und bei der
   Einrichtung der Zielgruppe (Audience) **„Persönlich“/Personal** wählen.
   Nur dieser Modus vermeidet Prüfung, Warnseite und den 7-Tage-Ablauf
   von Test-Apps; er lässt sich später nicht nachträglich setzen.
2. Gmail API aktivieren, OAuth-Client vom Typ **Desktop-App** erstellen
   und die Client-JSON herunterladen.
3. Auf dem Rechner mit dem Familienweber:
   `family-mcp gmail-setup ~/Downloads/client_secret_….json`
   und im Browser „Gmail-Nachrichten lesen“ zulassen. Gespeichert wird
   `~/.config/familiengewebe/gmail.json` (0600) mit genau dem Scope
   `gmail.readonly`; ein breiterer oder fehlender Scope wird abgelehnt.
4. Optional lokale Kartenerkennung: `~/.config/familiengewebe/ocr.json`
   mit `{"command": ["python3", "<heim-pc>/scripts/document_text_engine.py", "extract"]}`.
   Bilder werden nur für den Lauf in ein privates Verzeichnis geschrieben.

Zum Widerruf in den Google-Kontoeinstellungen den Drittanbieter-Zugriff
entfernen. Vorher Auswirkungen auf weitere Clients desselben Projekts prüfen.
Lokales Entfernen von `gmail.json` und Neustart trennen nur diesen Adapter.
