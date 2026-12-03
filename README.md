# Familiengewebe

Eigenständige, selbst betriebene Familienorganisation mit Kalender, Aufgaben,
Einkauf und künftig NABU sowie nativen Widgets. Öffentlich ist der Quellcode,
nicht die Anwendung oder ihre Daten. Kein obligatorischer Yuvomi-Dienst.

## Aktueller eigener Fachkern

Entwicklungsschnitt mit Django 5.2 LTS: Haushalte und Mitglieder, gemeinsame
und private Ganztags-, Uhrzeit- und Serientermine, Aufgaben, Einkaufsartikel, revisionsgebundenes
Abhaken, responsive Tages-, Wochen- und Monatsübersicht und gemeinsamer Widget-Snapshot (JSON) sowie authentifizierter ICS-Zeitraumexport.
[Private Produktionskonfiguration (Kandidat)](docs/production.md); noch kein produktiver Betrieb, keine abgenommenen nativen Widgets,
NABU-Laufzeitintegration. [Lesender CalDAV-Gerätezugang](docs/caldav.md) ist als integrierter Kandidat vorbereitet; native Client-Abnahme steht aus. [Native Widgets](docs/native-widgets.md): gemeinsamer Gerätezugang, Android-Glance- und iPad-WidgetKit-Kandidaten; Geräteabnahme offen. [Installierbare PWA und gemeinsamer Offline-Lesemodus](docs/offline-pwa.md).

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
