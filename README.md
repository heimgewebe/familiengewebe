# Familiengewebe

Selbst betriebene Familienorganisation: Kalender, Aufgaben und Einkauf für
einen Haushalt, mit gemeinsamen und privaten Einträgen. Öffentlich ist der
Quellcode, nicht die Anwendung oder ihre Daten.

## Was es kann

- Ganztags-, Uhrzeit- und Serientermine (ohne Ende, bis zu einem Datum oder mit fester Anzahl)
- Aufgaben mit Wiederholungsregeln, Zuständigkeit und Vorbereitungen zu Terminen
- Einkaufsliste mit Laden-Modus und Zuständigkeit
- Tages-, Wochen- und Monatsansicht, Tagesplan, Farben und Wichtigkeit
- PWA mit begrenzter Offline-Synchronisation
- Gerätezugänge mit festen Fähigkeiten: CalDAV, Widgets, Assistenten ([API](docs/api.md), [MCP](docs/mcp.md))

Details und Verhaltensregeln: [docs/funktionen.md](docs/funktionen.md).

## Lokal starten (synthetische Daten)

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

## Tests

In der Nix-Entwicklungsumgebung:

```sh
python -W error::ResourceWarning -m unittest discover -s tests -v
python manage.py makemigrations --check --dry-run
python manage.py test familiengewebe.planner
python -m tests.planner_http_probe
```

`ruff check .` läuft in der CI als Gate (Komplexität höchstens 20 pro Funktion).

## Dokumentation

| Thema | Dokument |
| --- | --- |
| Betrieb, Backup, Wiederherstellung | [docs/production.md](docs/production.md) |
| Offline-PWA | [docs/offline-pwa.md](docs/offline-pwa.md) |
| Lesender CalDAV-Zugang | [docs/caldav.md](docs/caldav.md) |
| Google-Kalender-Spiegel (optional) | [docs/google-calendar.md](docs/google-calendar.md) |
| Native Widgets (iOS, Android, Scriptable) | [docs/native-widgets.md](docs/native-widgets.md) |
| Familienchat, Gesprächs-Widget und Butler | [docs/familienchat-butler.md](docs/familienchat-butler.md) |
| Briefings und Änderungshinweise | [docs/briefings.md](docs/briefings.md) |
| Assistenten-API | [docs/api.md](docs/api.md) |
| ChatGPT-MCP-Adapter | [docs/mcp.md](docs/mcp.md) |
| Architekturentscheidung | [docs/sovereign-plan.md](docs/sovereign-plan.md) |
| Archiv (Prototyp, Yuvomi) | [docs/archiv/README.md](docs/archiv/README.md) |
