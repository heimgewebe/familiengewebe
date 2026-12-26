# Privater Produktionsbetrieb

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
  Die Versuche liegen (nur als Digest des Namens) in der Datenbank; die Grenze
  gilt daher über Neustarts und mehrere Gunicorn-Worker hinweg. Die Anwendungsrolle bleibt auf die benötigten Datenzugriffe beschränkt.

## Separater privater Tailscale-Eingang (Debian-Host)

Wenn der vorhandene Tailscale-Hostname auch öffentliche Funnel-Dienste trägt,
darf Familiengewebe nicht lediglich einen anderen Port auf diesem Hostnamen
verwenden: Browser-Cookies sind nicht portgebunden. Ein eigener vertrauenswürdiger
privater Hostname ist erforderlich. Wenn kein passender bestehender TLS-Eingang
verfügbar ist, kann `deploy/familiengewebe-tailnet.service` auf einem Debian-Host
mit Tailscale unter den angegebenen Paketpfaden genutzt werden.

Die Unit startet einen separaten Userspace-Knoten mit DynamicUser, persistentem
StateDirectory und eigenem Socket. Sie nutzt weder ein zusätzliches TUN-Interface
noch einen öffentlichen HTTP-Port. Den primären Tailscale-Daemon nicht umstellen
und keine Funnel- oder ACL-Regeln für bestehende Dienste ändern.

Vor Installation die Unit gegen die tatsächliche Paketversion prüfen,
bestehende Unit-/State-/Socket-Pfade und laufende Dienste kontrollieren.
Nur bei einer echten Erstinstallation und fehlendem Ziel die geprüfte Unit
root-owned unter `/etc/systemd/system/familiengewebe-tailnet.service` installieren.
`systemd-analyze verify` vor `daemon-reload` und `enable --now` verwenden.
Bei vorhandener Unit den exakten Inhalt prüfen, nicht blind überschreiben.

Der Kontoinhaber meldet ausschließlich diese separate Identität interaktiv an:

```sh
sudo tailscale --socket=/run/familiengewebe-tailnet/tailscaled.sock up \
  --hostname=familiengewebe --accept-dns=false --accept-routes=false
```

Den tatsächlich zugewiesenen privaten DNS-Namen prüfen; der gewünschte
Name ist keine Garantie gegen Namenskollisionen. Er muss exakt mit
`FAMILIENGEWEBE_HOST` in der privaten Laufzeitkonfiguration übereinstimmen.
Danach am separaten Socket einen Tailnet-only-Serve-Eingang einrichten,
bei geeigneter Tailscale-Version beispielsweise:

```sh
sudo tailscale --socket=/run/familiengewebe-tailnet/tailscaled.sock serve \
  --bg --https=443 http://127.0.0.1:18083
```

Den tatsächlichen Loopback-Port vorher abgleichen. Nie Funnel aktivieren.
Die Serve-Konfiguration muss den privaten Host und ausschließlich den
Familiengewebe-Loopback-Backend zeigen. Vom zweiten autorisierten Gerät
HTTPS ohne Zertifikatsausnahme, Login-HTTP-Status, Hostbindung und
Secure-Cookie-Verhalten prüfen. Unberechtigten Zugriff ausschließen.
Den Hauptdaemon und seine bisherigen Serve/Funnel-Zuordnungen vor und
nach der Einrichtung vergleichen. Keine echten Familieninformationen,
bevor auch unabhängiger Backup-/Restore-Nachweis vorliegt.

Der persistente Tailscale-State kann private Identitätsdaten enthalten.
Ausschließlich verschlüsselt im autorisierten Recovery-Pfad sichern,
niemals in Git, Chat oder Klartext-Staging. Bei Host-Recovery die alte
Identität nicht gleichzeitig betreiben; falls nötig neue Identität
regulär anmelden und den tatsächlichen DNS-Namen erneut abnehmen.
Eine Dienst-Neustartprobe muss den gleichen privaten Namen, die
Serve-Konfiguration und den HTTPS-Nutzerweg erhalten.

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
FAMILIENGEWEBE_DB_PASSWORD=<bisheriges starkes Eigentümerpasswort>
FAMILIENGEWEBE_RUNTIME_PASSWORD=<eigenständiges lokal erzeugtes Zufallsgeheimnis mit mindestens 32 Zeichen>
```

Die Geheimnisse nur auf dem
Zielhost erzeugen und nicht ausgeben. Nicht über `docker compose config`
oder `docker inspect` in Logs/Chat projizieren. Bestehende Werte bei
gewöhnlichen Updates unverändert lassen. Keine reale Testfamilie oder
Demo-Fallback in dieser Konfiguration.

```sh
docker compose -p familiengewebe --env-file /etc/familiengewebe/runtime.env build
docker compose -p familiengewebe --env-file /etc/familiengewebe/runtime.env up -d
docker compose -p familiengewebe --env-file /etc/familiengewebe/runtime.env ps
```

Der einmalige Compose-Schritt `release` verwendet das App-Image und den
bestehenden Datenbankeigentümer. Er führt Migrationen aus und vergibt die
Datenrechte für `familiengewebe_runtime`. Die Webanwendung erhält allein das
separate Laufzeitpasswort. Vor dem ersten Update die neue Variable einmalig
lokal ergänzen und mit der privaten Konfiguration sichern. Bestehende
Rollen werden weder umbenannt noch automatisch mit einem neuen Passwort versehen.
Bei getrennter Aktivierung nach dem Build zuerst `run --rm --no-deps release`
im gleichen Compose-Projekt gegen die laufende Datenbank ausführen. Bei Fehler
die laufende App behalten. Nach einer Wiederherstellung ohne ACL die Rechte
auf der isolierten Zielkopie mit demselben Release-Schritt herstellen.

Der aktuelle Stand verwendet Schema 0016 (Aufgabenübernahme,
Terminvorbereitung und erweiterte Wiederholungen). Für einen App-Rückfall
die exakt geprüfte kompatible App-/Proxy-/Adapter-Revision gemeinsam
übernehmen; 7fdf9e33 und 06279f2c verwenden beide 0016. Keine pauschale
Rückmigration auf 0015. Ein Schema-Rückschritt wird bei vorhandenen
Bindungen oder neuen Wiederholungsregeln verweigert; alte Software darf
neue fachliche Zustände nicht ignorieren. Vor Rückfall die tatsächlichen
Felder und Revisionskompatibilität auf einer isolierten Sicherung prüfen.
Keine Entscheidungen oder Daten zum Zweck eines Downgrades löschen.

Schema 0022 (Serien ohne Ende) ändert keine vorhandenen Termine. Für einen
App-Rückfall auf eine 0021-Revision das Schema 0022 stehen lassen: Diese
Version blendet Serien ohne Ende aus, verliert sie aber nicht, und zeigt alle
übrigen Termine unverändert. Ändert sie die Anzahl einer Serie mit gewähltem
Enddatum, bleibt das alte Datum als Anzeigetext stehen. Die Rückmigration wird verweigert, sobald es
Serien ohne Ende oder mit gewähltem Enddatum gibt.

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

## Persönliche ntfy-Einschreibung auf dem Commonserver

Der Host-Helfer `deploy/familiengewebe-ntfy-einschreiben.py` ist für den
bestehenden nativen privaten Broker ntfy 2.38.4 und den geprüften
Familiengewebe-Hoststand `3c70c40d` bestimmt. Er ist kein neuer
Remote-Secret-Dienst. Aus dem geschützten, geprüften Commit ausschließlich
diesen Helfer als root:root mit Modus 0700 unter
`/usr/local/sbin/familiengewebe-ntfy-einschreiben` installieren.
Vorhandene abweichende Dateien nicht blind überschreiben; Quell- und
Ziel-SHA256 abgleichen. Der App-Checkout, Container, Broker und Timer
bleiben bei dieser Host-Only-Auslieferung unverändert.

Der nicht schreibende Vorabtest prüft die tatsächliche native Version,
den privaten Ursprung, den aktiven Broker, die vorhandenen Root-Dateirechte,
den gemeinsamen Deployment-Lock, den leeren Anmeldestand, den deaktivierten
Änderungstimer und die bestehende autorisierte Mitgliedschaft:

```sh
sudo /usr/local/sbin/familiengewebe-ntfy-einschreiben --check
```

Die eigentliche Anmeldung erfolgt ausschließlich durch den Eigentümer in
einem vertrauenswürdigen, nicht protokollierten interaktiven Terminal
auf dem Commonserver:

```sh
sudo /usr/local/sbin/familiengewebe-ntfy-einschreiben
```

Das Lesepasswort wird verdeckt eingegeben (mindestens 12 Zeichen, keine
vorgeschriebenen Sonderzeichen; einzigartig für diesen Zugang). Der separate
Schreibzugang wird lokal erzeugt. Nach einem ntfy-Neustart wartet der Helfer
begrenzt auf den gesunden HTTP-Endpunkt, bevor er die Identitäten prüft. Keine Passwortübergabe über Argumente, Umgebungsvariablen,
Chat, Tool-Ausgaben oder einen allgemeinen Remote-Proxy. Der Helfer
verwendet feste native Programme, den bestehenden Deployment-Lock und
`deny-all` mit getrennten Lese-/Schreibrechten. Er sendet keine Nachricht
und aktiviert den Timer nicht. Vorhandene Anmeldungen werden nicht
überschrieben. Bei einer offenen Transaktion nimmt ein erneuter lokaler
Aufruf diese zunächst zurück; erst danach darf bewusst neu eingeschrieben
werden. Nur die tatsächlich erforderlichen ntfy-Neustarts beim Ändern
oder Zurücknehmen seiner Konfiguration sind Bestandteil der Anmeldung.

Keine Freigabe des Timers bei vorhandenem Recovery- oder Staging-Marker.
Das vorhandene verschlüsselte Backup-Paar muss nach abgeschlossener
Einschreibung die zusammengehörigen ntfy-Dateien enthalten; ein Snapshot
während einer unterbrochenen Einschreibung ist kein Abnahmenachweis.
Wiederherstellung und neue persönliche Gerätebindung getrennt bestätigen.
Erst anschließend Änderungstimer regulär aktivieren und eine natürliche
tatsächliche Benachrichtigung auf dem autorisierten iPad nachweisen.

### Weiteres Mitglied einschreiben

Der Helfer oben gilt nur für den leeren Broker. Jedes weitere aktive Mitglied
des Haushalts kommt mit `deploy/familiengewebe-ntfy-mitglied.py` dazu. Er läuft
direkt aus dem root-eigenen Checkout und lässt vorhandene Konten, Topics,
Rechte, Tokens und Timer unverändert. Der nicht schreibende Vorabtest gibt nur
Anzahlen aus:

```sh
sudo python3 -I /opt/familiengewebe/deploy/familiengewebe-ntfy-mitglied.py --check
```

Die Einschreibung braucht ein nicht protokolliertes interaktives Terminal auf
dem Commonserver. Das neue Mitglied tippt sein Lesepasswort selbst verdeckt ein:

```sh
sudo python3 -I /opt/familiengewebe/deploy/familiengewebe-ntfy-mitglied.py
```

Der Broker startet dabei einmal neu, und zwar in der Pause zwischen zwei
Zustellungen. Danach prüft der Helfer alle nativen Konten und Rechte, die neue
und die bestehenden Identitäten und die gegenseitig verweigerten Topics. Erst
dann kommt das Mitglied in die Empfängermap. Bei einem Fehler stellt er beide
Dateien bytegleich wieder her. Nach einem harten Abbruch nimmt der nächste
Aufruf den offenen Vorgang zurück und schreibt noch niemanden ein. Eine
Testnachricht sendet er nicht. Bereits vorgemerkte Änderungen können aber
sofort als allgemeine Meldung ankommen.

`--entfernen` zieht einen zusätzlichen Zugang wieder ein, auch bei einem
verlorenen Gerät oder vergessenen Passwort; danach neu einschreiben. Der erste
Empfänger ist davor geschützt. Vor einem Rückfall auf eine Revision ohne diesen
Helfer die Zugänge mit Tagesüberblick entfernen: Der ältere Sender lehnt eine
Empfängermap mit dem Feld `briefing` insgesamt ab.

Schema 0023 ergänzt nur einen leeren Zeitstempel am Mitglied. Daran zeigen die
Einstellungen jedem Mitglied, ob der Versand an es läuft. Ältere Revisionen
ignorieren das Feld; bei einem App-Rückfall das Schema stehen lassen.

## Backup und Wiederherstellung

Die vorhandene verschlüsselte Restic-Infrastruktur ist die Backup-Autorität.
Mit Restic 0.18.1 ist der direkte Custom-Format-Dump per
`backup --stdin-from-command` erprobt. Anders als ein
einfacher stdin-Pipe-Aufruf prüft Restic dabei auch den Exitstatus des
Dump-Kommandos: ein teilweise ausgegebener, dann fehlgeschlagener Dump
erzeugt keinen neuen Snapshot. Keine Klartext-Dump-Datei im Staging.

Vor der produktiven Einbindung den bereits autorisierten Off-host-Zugriff
und das vorhandene Restic-Repository im tatsächlichen Ausführungskontext
prüfen. Keine neuen Repository-Passwörter, SSH-Schlüssel oder separaten
Backup-Dienste einführen. Die bestehende SSH-Identität und der vorhandene
Restic-Dienstkontext müssen zusammen nutzbar sein.
Der verschlüsselte Off-host-Weg wurde mit isolierter Wiederherstellung geprüft.
Für jede Revision das zugehörige Paar anhand der Kennungen bestätigen. Folgender Befehlsaufbau setzt einen bereits autorisierten
SSH- und Restic-Kontext sowie den tatsächlich installierten Checkout voraus
(den Beispielpfad /opt/familiengewebe vor Ausführung verifizieren):

```sh
restic backup --stdin-from-command --stdin-filename familiengewebe.dump \
  --host commonserver --tag familiengewebe-postgres --tag "revision:$RELEASE_SHA" -- \
  ssh -o BatchMode=yes -o ConnectTimeout=15 commonserver \
  'sudo -n docker compose --project-directory /opt/familiengewebe -p familiengewebe --env-file /etc/familiengewebe/runtime.env exec -T db pg_dump -U familiengewebe -Fc --no-owner --no-acl familiengewebe'
```

Ein erfolgreicher Exitstatus, exakte Snapshot-ID, Host/Tag, Zeitpunkt und
Release-Revision gehören zum Backup-Nachweis. Nicht lediglich einen alten
Snapshot als neuen Erfolg interpretieren. Die private Laufzeitkonfiguration
und Wiederaufbauinformationen ebenfalls über den vorhandenen verschlüsselten
Recovery-Pfad sichern; der PostgreSQL-Dump enthält diese nicht. Die
Konfiguration umfasst auch die beiden geschützten Eingaben des Briefing-Diensts.
Im isolierten Wiederanlauf beide Zeiträume ohne Versand rendern. Die Off-host-
Gruppe bleibt als Archiv erhalten. Die lokale Aufbewahrung schließt sie aus.
Kapazitätsmeldungen prüfen und Datenbank sowie Konfiguration immer über
gemeinsame Revision und Aufrufkennung zuordnen. Einzelne Teilergebnisse
gelten nicht als wiederherstellbares Paar.

Den Dump **nicht** über die laufende Produktionsdatenbank restaurieren.
Eine getrennte, leere PostgreSQL-Instanz mit kompatibler Major-Version
bereitstellen. Exakte zuvor geprüfte Snapshot-ID verwenden; beide
Pipeline-Exitstatus auswerten, nicht `latest` oder lediglich die
letzte erfolgreiche Teiloperation:

```bash
set -euo pipefail
restic dump "$SNAPSHOT_ID" /familiengewebe.dump | \
  pg_restore --exit-on-error --no-owner --no-acl --dbname=family_restored
```

Die PostgreSQL-Umgebung muss ausdrücklich an die isolierte Instanz gebunden
sein. Migrationen der zugehörigen Release-Revision prüfen. Die
wiederhergestellte Datenbank muss vor jeder erneuten Freigabe mit
`python manage.py invalidate_restored_access --confirm-restored-database`
bearbeitet werden. Dies löscht sämtliche wiederhergestellten Sitzungen
und widerruft alle noch aktiven Gerätezugänge einschließlich der Assistenten atomar.
Erst danach Geräte neu anmelden; niemals alte Zugangsdaten aus einer
Sicherung reaktivieren. Gerätebezogene Lesekopien sind unabhängig davon
spätestens bei der nächsten Berechtigungsprüfung zu verwerfen.

Der reproduzierbare Regressionstest
`nix develop --command python -m tests.planner_restic_probe`
benötigt Restic 0.18.1 auf PATH. Er legt ausschließlich temporäre
synthetische PostgreSQL-Cluster und ein eigenes verschlüsseltes Testrepository
an. Er prüft sowohl den Upgrade-Pfad vom historischen Schema
`0008_assistant_scope` als auch die Wiederherstellung des aktuellen Schemas:
Abbruch ohne Snapshot, Integrität, Löschung des ursprünglichen Clusters,
Restore aus der exakten Snapshot-ID, Migration, Eigentümerschaft und
Revisionen, Invalidierung sämtlicher zum jeweiligen Schema gehörender
Gerätezugänge und alter Sitzungen. Frisch ausgestellte persönliche
Vollassistenz und gemeinsamer Assistent werden auf private Sichtbarkeit
und private Schreiboperation geprüft. Keine produktiven Daten, Schlüssel
oder Repository-Mutationen. Der Test läuft auch in der bestehenden PostgreSQL-CI.

Der produktive Restore ist erst erfolgreich nach unabhängigem off-host
Readback, Datenabgleich und frischer authentifizierter Nutzeranmeldung.
Der synthetische Test ersetzt weder den echten Backup-Transport vom
Commonserver noch die unabhängige Verfügbarkeit der Recovery-Konfiguration
und des Backupmediums. Beides bleibt vor Freigabe abzunehmen.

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

## Optionaler Google-Kalender

Die einseitige [Google-Projektion](google-calendar.md) ist kein Bestandteil
von App-Start, Datenbanknetz, privatem HTTPS-Eingang oder Standarddeployment.
Nur nach separater expliziter Einwilligung und unabhängiger Recovery der
Konfiguration und Kalenderbindung aktivieren; keine neuen eingehenden Ports.

### Weiteres Haushaltsmitglied

Jedes Mitglied kann unter „Einstellungen“, „Mein Konto“ nach Eingabe des
eigenen Passworts einen Einladungscode erzeugen oder widerrufen. Es gibt keine
Administratorrolle. Der Betreiber kann dasselbe im privaten Terminal. Die
Haushalts-ID steht in der Adresse der gewünschten Haushaltsansicht hinter
`/h/`. Im laufenden App-Container mit interaktivem Terminal ausführen.

```sh
python manage.py household_invite <Haushalts-ID>
python manage.py household_invite <Haushalts-ID> --revoke
```

Der zweite Befehl widerruft den offenen Code. Jede Neuausgabe ersetzt
den bisherigen Code dieses Haushalts. Wer den Code besitzt und den privaten
Dienst erreicht, kann 30 Minuten lang einmalig ein normales Mitgliedskonto
anlegen. Nur der vorgesehenen Person direkt zeigen, nicht protokollieren,
in Links aufnehmen oder in einem geteilten Terminal anzeigen.

Auf dem eigenen Gerät den privaten Zugang öffnen, abgemeldet auf
„Mit Einladung dem Haushalt beitreten“ tippen, Code eingeben und ein eigenes
Konto mit Namen und Passwort erstellen. Name und Passwort lassen sich später
unter „Einstellungen“, „Mein Konto“ ändern. Bestehende Konten bleiben unverändert.
Geräte und Benachrichtigungskanäle benötigen eigene Berechtigungen.
Nach einem Restore vor Wiederöffnung wie oben `invalidate_restored_access`
ausführen. Das verwirft auch offene Codes. Vor einem Rollback auf eine ältere
App ebenfalls alle offenen Codes widerrufen. Schema 0020 ist additiv.

### Sicherheitsupdates der Abhängigkeiten

Der wöchentliche Workflow „Security audit“ prüft `requirements-production.lock`
gegen bekannte Schwachstellen und schlägt bei einem Fund fehl. Dann die Version in
`requirements-core.txt` oder `requirements-production.txt` anheben und das Lock
mit dem dort notierten Befehl neu erzeugen. Basis-Images
prüft er nicht, dafür schlägt Dependabot monatlich Updates als PR vor. PostgreSQL-
Hauptversionen sind ausgenommen, sie brauchen eine geplante Migration.

### Anmeldedauer

Eine Browser-Sitzung endet nach zwei Wochen ohne Nutzung. Jede Nutzung
verlängert sie. Ein geändertes Passwort beendet alle Sitzungen des Kontos.
