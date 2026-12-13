# Familiengewebe

Eigenständige, selbst betriebene Familienorganisation mit Kalender, Aufgaben,
Einkauf und künftig NABU sowie nativen Widgets. Öffentlich ist der Quellcode,
nicht die Anwendung oder ihre Daten. Kein obligatorischer Yuvomi-Dienst.

## Aktueller eigener Fachkern

Privat betriebener Fachkern mit Django 5.2 LTS: Haushalte und Mitglieder, gemeinsame
und private Ganztags-, Uhrzeit- und Serientermine, Aufgaben, Einkaufsartikel, revisionsgebundenes
Abhaken, responsive Tages-, Wochen- und Monatsübersicht und gemeinsamer Widget-Snapshot (JSON) sowie authentifizierter ICS-Zeitraumexport.
[Privater Betrieb und Wiederherstellung](docs/production.md) · [PWA mit begrenzter Offline-Synchronisation](docs/offline-pwa.md) · [Lesender CalDAV-Zugang](docs/caldav.md) · [Native Widgets](docs/native-widgets.md)

Die Anwendung unterstützt wiederkehrende Aufgaben und einen Tagesplan aus den sichtbaren Daten. Persönliche Standardfarben sind frei wählbar. Themen liefern wiederverwendbare Farbwerte. Eine Einzelfarbe hat Vorrang. Beim persönlichen Scriptable-Widget kann der Eigentümer seine privaten Termine pro Zugang ausdrücklich freigeben. Gemeinsame Zugänge erhalten sie nie. Sichtbare Titel auf dem Startbildschirm sind auch für Umstehende lesbar.

Eine Aktualisierung zum Warnbeginn ist ein Wunsch an iPadOS. Bei einem verspäteten Aufruf kann ein kurzes Fenster entfallen. Die mobile Offline-Nutzung, Sprachintegration und signierten nativen Clients haben jeweils eigene Abnahmekriterien. Der Betrieb eines Scriptable-Widgets deckt diese Wege nicht ab.

### Optionale Kalenderintegration

[Google Kalender](docs/google-calendar.md) kann nach ausdrücklicher lokaler
Freigabe die gemeinsame CalDAV-Projektion in einen dedizierten privaten
Google-Kalender spiegeln. Keine private oder automatische Datenübertragung,
kein zweiter Fachkern, kein Zugriff auf den Google-Hauptkalender. Die App
bleibt ohne Google vollständig nutzbar.

### Alltag ab Schema 0016

Das Briefing führt zum angezeigten Tag mit den aktuell offenen Listen. Vor der
nächsten Zusammenfassung relevante Warnfenster und offene Zusagen erscheinen
als Anzahlen. Die Seite kennzeichnet laufende und nächste Termine und klappt
Vergangenes ein. Das ist keine zusätzliche Push-Zustellung.

Eine gemeinsame Aufgabe kann für das aktuelle Vorkommen übernommen und vom
Zuständigen oder Ersteller wieder freigegeben werden. Ein Wechsel zu Privat
entfernt die Zusage. Als weitere Regeln stehen alle zwei Wochen, Montag bis
Freitag, erster Sonntag und sieben Tage ab tatsächlichem Abschluss zur Wahl.
Einzeltermine erlauben Vorbereitungen mit 0 bis 365 Tagen Vorlauf. Die Frist
folgt dem Startdatum, solange die Aufgabe offen und nicht separat bearbeitet
ist. Sichtbarkeitswechsel lösen die Bindung ohne private Inhalte zu veröffentlichen.
Beim Entfernen bleibt die offene Vorbereitung privat. Vor dem Rückfall auf
ältere Software neue Regeln, Zusagen und Bindungen prüfen. Keine Rückmigration
unter Datenverlust.

Der Schalter „Im Laden“ vergrößert Häkchen und blendet Bearbeitungsfelder aus.
Nur diese Darstellungswahl bleibt im Tab gespeichert. Erledigte Artikel können
wieder geöffnet werden. Für gemeinsame Sprachgeräte ist am Widget-Endpunkt
`scope=shared` vorgesehen. Persönliche Geräteschlüssel werden dabei abgewiesen.

### Lokal mit synthetischen Daten

```sh
nix develop
umask 077
export FAMILIENGEWEBE_LOCAL_DEMO=1
export FAMILIENGEWEBE_PLANNER_DB="$(mktemp -d)/family.sqlite3"
python manage.py migrate
python manage.py enroll_member demo --new-household "Testfamilie"
python manage.py runserver --insecure 127.0.0.1:8765
```

Das Passwort wird interaktiv eingegeben. Browser: http://127.0.0.1:8765/login/.
Nur lokale Testdaten. Die Entwicklungs-Sitzung wird bei neuem Prozess ohne
explizit konfigurierte private Signaturbasis ungültig. `--insecure` dient
ausschließlich lokaler statischer Auslieferung im Django-Entwicklungsserver.
Keine Freigabe über LAN/Internet, keinen Reverse Proxy für diese Demo.
Der Django-Demoserver ist nicht der DAV-Endpunkt; dafür die dokumentierte
isolierte WSGI-/Compose-Probe verwenden.

Tests in der Nix-Entwicklungsumgebung:

```sh
python -W error::ResourceWarning -m unittest discover -s tests -v
python manage.py makemigrations --check --dry-run
python manage.py test familiengewebe.planner
python -m tests.planner_http_probe
```

[Masterplan / Architekturentscheidung](docs/sovereign-plan.md) ·
[Historische Architektur](docs/architecture.md) ·
[Yuvomi-Vergleich](docs/yuvomi-acceptance.md).

Der frühere lokale HTTP-Prototyp (`python -m familiengewebe`) und die
Yuvomi-Adapterproben sind eingefrorene Vergleichsreferenzen. Sie sind keine
Laufzeitabhängigkeit des eigenen Fachkerns.

### Privater ChatGPT-MCP-Adapter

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
Details und Eigentümergrenzen: [Assistenten-API](docs/api.md).

`nix build .#family-mcp` erzeugt das native Programm
`result/bin/family-mcp`. Für den vorhandenen Secure MCP Tunnel dessen
stdio-Profil mit diesem Programm als Befehl verwenden. Nur den diesem
Mitglied persönlich zugeordneten Assistentenzugang und Tunnel verbinden;
keine generischen Operator-Tools. Das Tunnelprofil braucht keine
Familiengewebe-Zugangsdaten.

Die produktive Abnahme setzt das aktualisierte Backend (für
`personal_full` mindestens Migration 0011) voraus. Nach regulärem
Deployment gemäß [Produktionsdokumentation](docs/production.md), persönlicher
Ausstellung und Verbindung die vier Werkzeuge im ChatGPT-Katalog und die
Sichtbarkeit eigener privater gegenüber fremden privaten Einträgen prüfen.
Ein erfolgreicher lokaler Build oder eine gemeinsame Familienübersicht
belegt diese persönliche Anbindung noch nicht.

Widerruf erfolgt in Familiengewebe; Tunnel- und Plugin-Verbindung sind
separat einzurichten.