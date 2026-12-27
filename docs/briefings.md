# Aufgabenfristen und tägliche Briefings

## Kalender

Offene Aufgaben mit Fälligkeitsdatum erscheinen an diesem Datum zusätzlich
im bestehenden Kalender (Tag, Woche, Monat). Die Projektion übernimmt die
Sichtbarkeit der Aufgabe. Beim Verschieben, Löschen oder Erledigen ändert sie
sich unmittelbar; Wiederöffnen macht sie erneut sichtbar. Kein zusätzlicher
Termin, keine Synchronisationsroutine, keine Migration. Eigene Aufgaben
sind aus der Kalenderanzeige direkt bearbeitbar. Die persönliche Vollassistenz
liefert in Kalendersuchen zusätzlich `task_deadlines`; die älteren
Kalender-, Widget- und ICS-Verträge bleiben unverändert.

## Zustellung

Morgens um 06:00 und abends um 20:00 (Europe/Berlin). Zwei native Timer
auf dem Produktionshost, unabhängig von ChatGPT und dem Heim-PC. Der
bestehende Fachkern erzeugt die Übersicht für genau eine ausdrücklich
konfigurierte aktive Mitgliedschaft. Es werden nur Zahlen und ein Link
zur authentifizierten Tagesansicht an ntfy.sh übertragen, keine Titel,
Haushalts-IDs, Zugangsdaten oder Kopien von Einträgen. Der ntfy-Topic-Name
muss als privates, langes schwer erratbares Ziel (32–64 Zeichen) bereits
beim Empfänger eingerichtet sein. Zulässig sind Buchstaben, Ziffern,
Bindestriche und Unterstriche. Ein geheimer Topic-Name allein ersetzt
keine serverseitige Zugriffskontrolle.

Der Morgenüberblick umfasst Termine, offene heutige Aufgabenfristen,
überfällige und undatierte Aufgaben sowie offene Einkaufsartikel. Abends:
heute fällige erledigte bzw. offene Aufgaben, morgige Termine und Fristen,
überfällige Aufgaben und Einkauf. Die Zahl erledigter heute fälliger Aufgaben
ist keine Aussage über den Zeitpunkt der Erledigung.

### Native Installation (Commonserver)

Nach der regulären App-Aktualisierung die Dateien
`deploy/familiengewebe-briefing@.service`,
`deploy/familiengewebe-briefing-morning.timer` und
`deploy/familiengewebe-briefing-evening.timer` root-owned unter
`/etc/systemd/system/` installieren. Der vorhandene Anwendungscheckout
unter `/opt/familiengewebe` stellt das Python-Programm bereit; der
Container muss keinen Internetzugriff erhalten.

Zwei lokal autorisierte Konfigurationsdateien sind erforderlich:

- `/etc/familiengewebe/briefing-member`: exakte numerische Mitgliedschafts-ID der aktiven,
  dem Empfänger zugeordneten Mitgliedschaft.
- `/etc/familiengewebe/briefing-ntfy-topic`: das ausdrücklich für diese
  Zustellung freigegebene ntfy-Ziel. Der Kontoinhaber hinterlegt es privat,
  nicht im Chat, Git, argv oder in Logs.

Beide Dateien root:root, 0600. Systemd übergibt sie als Credentials.
Keine automatische Übernahme von Zugangsdaten anderer Dienste.
Vor Aktivierung den tatsächlichen Empfänger und das Ziel prüfen.
Mit `systemctl daemon-reload` und `systemd-analyze verify` die Units
einlesen und verifizieren. Die ausdrücklich konfigurierte Erstzustellung
kann mit `systemctl start familiengewebe-briefing@morning.service`
geprüft werden. Erst danach beide Timer mit `systemctl enable --now`
aktivieren. `systemctl list-timers 'familiengewebe-briefing-*'` zeigt
die nächsten Ausführungen. HTTP 2xx ist Serverannahme, nicht der Nachweis
einer Anzeige auf dem Mobilgerät.

Die Timer holen versäumte Meldungen nach einem Ausfall nicht nach.
Bei deaktivierter Mitgliedschaft erfolgt keine Zustellung. Zum Abschalten
beide Timer deaktivieren; die fachlichen Daten bleiben unberührt.

## Änderungs-Pushs

Getrennt von den beiden Briefings werden erfolgreiche Änderungen an gemeinsamen
Terminen, Aufgaben und Einkaufsartikeln für andere aktive Mitglieder vorgemerkt.
Eigene und ausschließlich private Änderungen, wirkungslose Wiederholungen und
zurückgerollte Transaktionen erzeugen keine Meldung. Pro Empfänger und Kategorie existiert höchstens ein Marker mit bis zu fünf
Änderungsarten und Eintragsreferenzen sowie begrenzter Restanzahl. Keine
Eintragstitel werden in die Marker kopiert. Die drei Kategorien lassen sich
in den persönlichen Einstellungen abschalten.

Die Änderungs-Pushs nutzen einen eigenen nativen ntfy-Dienst auf dem bestehenden
Commonserver. Keine kostenpflichtigen Reservierungen und keine öffentliche
Freigabe. Die beiden bisherigen Briefings bleiben beim bisherigen Transport.
Weitere Mitglieder bekommen die Tagesübersicht nur auf eigenen Wunsch
(`"briefing": true` in der Empfängermap) und nur über den privaten Broker,
nie über ntfy.sh. Fehler bei einem Empfänger halten die anderen nicht auf.
Die Meldung nennt Kategorie und Aktion (z. B. „Einkaufsartikel hinzugefügt“).
Mit der persönlichen Option „Eintragstitel in Änderungs-Pushs anzeigen“
erscheinen auch Titel, z. B. „Einkaufsartikel hinzugefügt: Milch“; die Option
ist zunächst aus. Titel werden erst bei Zustellung für noch gemeinsame,
aktuell sichtbare Einträge ermittelt, nie aus privaten, gelöschten oder
zurückgezogenen Einträgen. Der private ntfy-Verlauf und der Sperrbildschirm
können diese Titel anzeigen; eine Abschaltung entfernt keine bereits
zugestellten Meldungen. Bei mehreren Änderungen erscheint eine begrenzte
Liste mit Restanzahl. Link zur authentifizierten App, keine IDs, keine
zusätzlichen Inhalte im öffentlichen Briefing.

### Privater Broker

Das offizielle signierte ntfy-Paketrepository verwenden
(https://docs.ntfy.sh/install/#debianubuntu-repository); für den initialen
Stand 2.38.4 vor Paketinstallation die Standard-Unit maskieren. Nicht das
offene Standard-Setup starten. Native `ntfy.service` und vorhandene
Tailscale-Serve-Identität von Familiengewebe nutzen; kein zusätzlicher
Tailscale-Knoten, kein Funnel. Lokale Konfiguration `/etc/ntfy/server.yml`
(root:ntfy, 0640):

```yaml
base-url: "https://<exakter-privater-familiengewebe-host>:8452"
listen-http: "127.0.0.1:18084"
auth-file: "/var/lib/ntfy/user.db"
auth-default-access: "deny-all"
cache-file: "/var/cache/ntfy/cache.db"
cache-duration: "24h"
enable-login: true
enable-signup: false
enable-reservations: false
web-root: "disable"
upstream-base-url: "https://ntfy.sh"
```

Der vorhandene private Tailscale-Serve-Knoten leitet ausschließlich HTTPS
8452 auf 127.0.0.1:18084. Port 443 und andere Routen bleiben bytegleich.
Die native ntfy-App nutzt den exakten base-url mit Port, keine Browser-
Session oder gemeinsame Cookies. Ein HTTP-Aufruf des lokalen Senders
verbleibt auf Loopback. iOS bekommt über ntfy.sh/APNS nur Poll-ID,
Topic-URL-Hash und generisches Wecksignal; der tatsächliche Inhalt wird
durch die App authentifiziert über das Tailnet abgerufen. Bei fehlendem
Tailnet kann lediglich die generische Meldung ankommen. Kein Beleg für
vollständig privaten, nicht fälschbaren Apple-Wecksignaltransport.

### Persönliche Konten und ACL

Die native deklarative ntfy-Konfiguration ist Autorität: `auth-users`
enthält ausschließlich normale Benutzer mit bcrypt-Passworthashes,
`auth-access` exakt einen schreibenden Benutzer und einen lesenden
Benutzer je freigegebener Mitgliedschaft und zufälligem Topic,
`auth-tokens` genau ein widerrufbares Token des jeweiligen Senders.
Keine Admin-, Wildcard- oder Anonymous-Allow-Regel; keine
Topic-Reservierungen oder bezahlten Konten. Benutzername und ACL für
Mitgliedschaft N: `family-send-N:<topic>:wo`, `family-recv-N:<topic>:ro`.
Vor der Freigabe den echten lokalen Broker mit isolierten synthetischen
Konten prüfen (authentifiziertes Schreiben und Lesen, jeweils getrennte
Rechte; anonymes und haushaltsfremdes Lesen/Schreiben abgelehnt).
Die aktive Mitgliedschaft und persönliche Gerätezuordnung lokal
nachweisen; keine private Zuordnung aus bloßer Gerätebezeichnung ableiten.

Die Datei `/etc/familiengewebe/changes-recipients.json` (root:root, 0600)
enthält nur autorisierte numerische Mitgliedschafts-IDs als Schlüssel und
Objekte mit `topic`, `username` (= family-send-N), `token` und wahlweise `briefing`.
Topic 32–64 ASCII-Zeichen, Token 32 Zeichen einschließlich tk_. Keine
gemeinsamen Zugangsdaten, keine Geheimnisse in Git, Chat, argv oder Logs.
Nur der Host-Sender erhält den Schreibtoken; das Mobilgerät erhält
ausschließlich die eigene Leseanmeldung. Die Host-Zustellung nutzt
fest http://127.0.0.1:18084, ohne Proxy oder Redirect. Der Broker entscheidet
nativ über jede Schreibanfrage. `changes --verify-recipients` prüft die
lokale Senderidentität sowie abgelehnte Lesezugriffe des Senders und
anonymer Clients; keine Nachricht wird dabei versendet. Der separate
nachgewiesene ACL- und Gerätevertrag bleibt erforderlich.

Nach der regulären Host-Übernahme die bestehenden
`familiengewebe-changes.service` und `familiengewebe-changes.timer` verwenden,
45-Sekunden-Takt. Kein weiterer Timer, kein App-Build. Die lokalen
Admin-Änderungen an ntfy-Konfiguration und Empfängermap unter demselben
`/run/lock/familiengewebe-deploy.lock` serialisieren. Erst nach geprüfter
verschlüsselter Recovery (ntfy-Konfiguration und Empfängermap gemeinsam
mit bestehender Recovery-Konfiguration) und persönlicher Gerätebindung
aktivieren. Keine Wiederherstellung einer alten Benachrichtigungscache-DB;
neuen Auth-Store aus der deklarativen Konfiguration initialisieren, alte
Zugänge vor Freigabe widerrufen/neu einschreiben und aktive Mitgliedschaften
neu prüfen. Der existierende Recovery-Pfad sichert auch die Tailscale-
Identität; keine zweite Backup-Infrastruktur. Ohne Empfängermap bleibt
Versand deaktiviert.

Nach `systemctl daemon-reload` und `systemd-analyze verify` den Timer nur
bei nachgewiesener Empfängerzuordnung aktivieren. Vor jedem Lauf prüft der
Sender den eigenen Zugang am Broker; ist dieser nicht erreichbar, reserviert er
keine Erinnerung und meldet dem Mitglied keinen laufenden Versand. Der Versand bestätigt nach
HTTP-Erfolg ausschließlich die exakt gelesenen Generationen; neuere Marker
bleiben bestehen. Bei Fehlern bleibt der Marker zur erneuten Zustellung erhalten.
Bei unklarem Netzausgang ist eine Doppelzustellung nicht auszuschließen;
der stabile Sequenzschlüssel ermöglicht die Zusammenfassung durch unterstützende
Clients. Marker älter als 24 Stunden werden nicht mehr zugestellt. Bei
Wiederherstellung werden alte Marker verworfen. Abschalten durch Deaktivieren
des Timers bzw. Entfernen der Empfängerzuordnung. Eine tatsächliche Meldung auf
dem vorgesehenen Mobilgerät nach einer regulären Änderung ist gesondert
nachzuweisen; ein HTTP-Erfolg ist keine Geräteabnahme.
