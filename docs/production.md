# Privater Produktionsbetrieb (Kandidat)

Der eigene Django-Fachkern läuft in einem getrennten Compose-Projekt mit
PostgreSQL 17, Gunicorn über Unix-Socket und Caddy für statische Dateien und
normalisierte Proxy-Header. Der einzige Host-Port ist HTTP auf 127.0.0.1.
Er ist **kein** direkt für Nutzer freigegebener HTTP-/TLS-Endpunkt.
Keine Datenbankports, kein Yuvomi, keine Änderung an Commonthing.

## Voraussetzungen vor tatsächlicher Freigabe

- Eigener privater, browserseitig vertrauenswürdiger HTTPS-Hostname; kein
  gemeinsam mit fremden Diensten oder öffentlichem Funnel genutzter Cookie-Host.
- Bestehender autorisierter TLS-Eingang leitet ausschließlich diesen Host
  an den festgelegten freien Loopback-Port weiter. Kein Funnel, keine
  öffentliche Portfreigabe. TLS muss tatsächlich am Eingang terminiert
  werden; das interne Caddy setzt HTTPS-Scheme für Django und ist nur lokal
  erreichbar. Nutzerzugang von einem zweiten Gerät prüfen.
- Vor echten Familieninformationen unabhängiger verschlüsselter Backup-Pfad
  mit Restore und frischer Anmeldung nachweisen. Die bereits vorhandene
  Restic-Infrastruktur nutzen, nicht einen neuen Schlüssel-/Backup-Dienst
  erfinden. Host-Recovery und Zugangsdaten müssen ohne Heim-PC funktionieren.
- Tatsächliche Benutzer werden über den bestehenden interaktiven
  `enroll_member`-Befehl angelegt. Keine Initialpasswörter im Git, Chat oder
  in Task-Argumenten. Login-Drosselung und TLS-Zugang vor Freigabe abnehmen. Die App begrenzt
  Login-POSTs pro normalisiertem Namen auf 6 und insgesamt auf 30 je Minute.
  Ein einzelner Gunicorn-Worker teilt die Grenze über seine Threads; Neustart
  setzt sie zurück. Keine zusätzliche Datenbank oder Netzwerkidentität.

## Installation des geprüften Release

Aus einem unveränderten Checkout der freigegebenen Main-Revision arbeiten.
Benutzerrechte und Dateieigentum müssen dem vorhandenen administrativen
Betriebsweg entsprechen. Separates Compose-Projekt `familiengewebe`.
Die private Konfiguration liegt **außerhalb** des Checkouts (z. B.
`/etc/familiengewebe/runtime.env`, Eigentümer root, Modus 0600), mit:

```text
FAMILIENGEWEBE_HOST=<eigener privater TLS-Hostname>
FAMILIENGEWEBE_PORT=<freier Loopback-Port>
FAMILIENGEWEBE_SECRET_KEY=<lokal erzeugtes Django-Secret, mindestens 50 Zeichen>
FAMILIENGEWEBE_DB_PASSWORD=<lokal erzeugtes starkes Datenbankpasswort>
```

Die beiden vom Fachkern und PostgreSQL benötigten Geheimnisse nur auf dem
Zielhost erzeugen und nicht ausgeben. Nicht über `docker compose config`
oder `docker inspect` in Logs/Chat projizieren. Bestehende Werte bei
gewöhnlichen Updates unverändert lassen. Keine reale Testfamilie oder
Demo-Fallback in dieser Konfiguration.

```sh
docker compose -p familiengewebe --env-file /etc/familiengewebe/runtime.env build
docker compose -p familiengewebe --env-file /etc/familiengewebe/runtime.env up -d
docker compose -p familiengewebe --env-file /etc/familiengewebe/runtime.env ps
```

Die Images und Basis-Image-Digests sind an die Revision gebunden;
die Anwendung startet erst nach erfolgreichen Migrationen. Ein bestehender
Datenbestand erfordert vor einem Update ein erfolgreiches logisches Backup,
einen überprüften Restore-Weg und einen migrationsverträglichen Rückfall.
Niemals `down --volumes` auf dem produktiven Projekt verwenden.

Für die erste Mitgliedschaft (interaktive, autorisierte Sitzung auf dem Host):

```sh
docker compose -p familiengewebe --env-file /etc/familiengewebe/runtime.env exec app \
  python manage.py enroll_member <username> --new-household <haushalt>
```

Weitere Mitglieder mit `--household-id <ID>` hinzufügen. Passwort nur an
der interaktiven, nicht protokollierten Eingabe.

## Backup und Wiederherstellung

Ein logischer Custom-Format-Dump wird im bestehenden privaten Backup-Staging
erzeugt, bevor das verschlüsselte Off-host-Backup startet. Die Shell, die die
Datei schreibt, muss Zugriff auf das private Staging besitzen; `umask 077`.
Nicht in Git/Task-Logs schreiben.

```sh
docker compose -p familiengewebe --env-file /etc/familiengewebe/runtime.env exec -T db \
  pg_dump -U familiengewebe -Fc familiengewebe > /privates/staging/familiengewebe.dump
```

Den Dump **nicht** über die laufende Produktionsdatenbank restaurieren.
Eine getrennte, leere PostgreSQL-Instanz mit kompatibler Major-Version
bereitstellen, den Dump mit `pg_restore --exit-on-error --no-owner --no-acl`
einspielen und Migrationen der zugehörigen Release-Revision prüfen.
Die wiederhergestellte Datenbank muss vor jeder erneuten Freigabe mit
`python manage.py invalidate_restored_access --confirm-restored-database`
bearbeitet werden. Dies löscht sämtliche wiederhergestellten Sitzungen und
widerruft alle noch aktiven CalDAV- und Widget-Gerätezugänge atomar. Erst danach Geräte
neu anmelden; niemals alte Zugangsdaten aus einer Sicherung reaktivieren.
Die gerätebezogenen Lesekopien sind unabhängig davon spätestens bei der nächsten Berechtigungsprüfung zu verwerfen.

Der Restore ist erst erfolgreich nach unabhängigem Datenabgleich und
frischer authentifizierter Nutzeranmeldung. Die Backup-Infrastruktur und
das off-host Restore sind noch nicht installiert oder abgenommen.

## Synthetische Prüfung

```sh
python3 -m tests.production_compose_probe
```

Der Probe-Runner baut die tatsächlichen Images, startet ein zufällig
benanntes, isoliertes Compose-Projekt mit synthetischen Konten, prüft
Hostbindung, statische Inhalte, Scheme-Normalisierung, sichere Cookies,
CSRF, Anmeldung, Neustart und einen logischen Restore in eine zweite
Datenbank. Er löscht ausschließlich sein eigenes Probe-Projekt.
Dieser lokale HTTP-Backend-Test simuliert die extern terminierte HTTPS-
Anfrage; er beweist keinen echten TLS-Eingang und keine externe Recovery.

## CalDAV

Der gleiche Gunicorn-Prozess bedient `/dav/` und `/.well-known/caldav`. Anmeldung über
Kalendergeräte in der Haushaltsansicht; nur gemeinsame Termine, ausschließlich lesend.
Der private TLS-Hostname bleibt zwingend. Keine öffentliche Freigabe oder DAV-Mirror.
Radicale ist eine separat bezogene GPLv3-Laufzeitabhängigkeit; kein kombiniertes Image
öffentlich verteilen, bevor die Lizenzpflichten des Gesamtwerks geklärt sind. Native
Apple-Kalender-/DAVx5-Abnahme und unabhängiger produktiver Restore bleiben erforderlich.
