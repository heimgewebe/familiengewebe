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

Bei `personal_full` registriert der Adapter genau die Werkzeuge
`kalender_lesen`, `kalender_bearbeiten`, `liste_lesen` und
`liste_bearbeiten`. Lesen mit `scope="visible"` schließt die eigenen
privaten Einträge ein; `scope="shared"` beschränkt die Suche auf gemeinsame
Einträge. Für private Neuanlagen `visibility="private"` ausdrücklich setzen.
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
