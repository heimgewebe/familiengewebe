# Familiengewebe – souveräner Fachkern

## Architekturentscheidung (02.12.2026)

Die nachfolgende Entscheidung ersetzt die frühere Reuse-first-Pilotentscheidung:
Familiengewebe besitzt die eigene Datenautorität, Fachlogik, UI und API. Yuvomi
bleibt geprüfte Referenz und optionales Interoperabilitätsexperiment, keine
obligatorische Laufzeitabhängigkeit. Frühere Prototypen und Yuvomi-Proben sind aus
dem Baum entfernt und im [Archiv](archiv/README.md) über den Git-Stand `4fb1622`
erreichbar.

Django 5.2 LTS (vorhandener Nixpkgs-Pin) für etablierte Authentifizierung,
Sitzungen, CSRF, ORM und Migrationen; eigener modularer Fachkern. SQLite für
lokale synthetische Entwicklung, explizite PostgreSQL-Konfiguration vorgesehen.
Keine weitere Laufzeitkomponente oder Cloud-API für die Kernfunktionen.
Serverseitige responsive Oberfläche zuerst; erst bei belegtem Bedarf komplexere
Clientarchitektur. Der initiale eigene Fachkern nutzt getrennte Event-, Task-
und ShoppingItem-Modelle mit Haushaltsmitgliedschaft, privaten/gemeinsamen
Einträgen und Versionsprüfung beim Abhaken. Gemeinsame Widget-Sicht als Standard. Persönliche Zugänge können eigene Aufgaben und nach Einzelfreigabe eigene Termine enthalten. Kein zweiter verbindlicher Datenbestand.

## Phasen und Abnahme

| Phase | Ergebnis / Gate | Stand |
|---|---|---|
| 00 | Eigenständige Produktentscheidung, vorhandene Referenz bewahren | begonnen |
| 01 | Authentifizierter eigener Haushaltskern, Migrationen, Zugriffstests, lokale Recovery; vor Produktion PostgreSQL/TLS/Bruteforce-Schutz und externe Recovery | in Arbeit |
| 02 | Kalender inkl. Zeit, Serien, Ausnahmen, DST, ICS, editierbare Einträge | Uhrzeit/Ganztag, Serien mit und ohne Ende und Ausnahmen, revisionsgebundene Bearbeitung |
| 03 | Responsive Bedienung, PWA, bewusst begrenzter Offlinezugriff | Tag/Woche/Monat, Zeitüberschneidungen |
| 04 | Aufgaben, Einkauf, Verantwortung, Fristen, Verknüpfungen, zuverlässige Änderungen | Listen mit Revisionen, Fristen, wiederkehrenden Aufgaben und geprüfter Folgeerzeugung |
| 05 | NABU mit authentifiziertem HA-Kontext, eng begrenzten Fachoperationen, Sprach-E2E | offen |
| 06 | ICS/CalDAV-Interop, eine Schreibautorität je Kalender, Konfliktbehandlung | ICS-Import und Export sowie lesendes CalDAV integriert, externe Geräteprüfung offen |
| 07 | Native Android/iPad-Widgets, Geräteabnahme, Apple-Build/Signierung | gemeinsamer versionierter Snapshot als Grundlage |
| 08 | Routinen, Betreuung, Mahlzeiten, bewusst freigegebenes Familienwissen | offen |
| 09 | Konflikte, freie Zeitfenster und begründete Vorschläge; deterministische Logik vor KI | Tagesplan mit Lücken sichtbarer Uhrzeittermine, keine Verfügbarkeitszusage |
| 10 | Privater unabhängiger Host, Monitoring, verschlüsselte externe Sicherung und Restore, produktive Abnahme | Privater Dienst und isolierter Restore nachgewiesen, tatsächliche Timerläufe und Geräteabnahmen separat prüfen |

## Grenzen des aktuellen Schnitts

Die Weboberfläche nutzt Django-Sitzungen. Geräte haben getrennte, widerrufbare Zugänge. Der private Betrieb und die isolierte Wiederherstellung sind in [production.md](production.md) beschrieben. Ganztägige Kalenderintervalle haben inklusiven Beginn und exklusives Ende. Uhrzeittermine und Serien sind gemäß Kalendervertrag implementiert.
Formular-POSTs nutzen PRG; Abhaken ist revisionsgebunden und Erstellen besitzt eine transaktionale Operations-ID. Eine begrenzte Warteschlange synchronisiert gemeinsame Daten nach ausdrücklicher Aktivierung. Freigabe und
Mitgliedschaft gelten bei der jeweiligen Anfrage; parallele administrative
Revokation ist gesondert zu prüfen. Produktionshärtung und Recovery bleiben
eigenständige Abnahmen. Keine realen Familieninformationen in öffentlichen
Repos, technischen Logs oder Chronik.

## Laufzeitunabhängigkeit

Die Kernanwendung benötigt weder Yuvomi noch NABU, Apple-/Google-Cloud,
externen KI-Anbieter oder GitHub-Zugang. Nix-Pin und Quellcode lokal verfügbar
halten; später vollständigen Wiederherstellungs-/Exportweg auf unabhängiger
Infrastruktur abnehmen. Offene Kalenderstandards und etablierte Bibliotheken
statt eigene Protokolle oder Kryptografie. Native Widgets bleiben zusätzliche
Plattformzugänge; iPadOS-Signierung und Aktualisierungsplanung sind
betriebssystembedingt nicht vollständig selbst kontrollierbar.


## PostgreSQL-Abnahme

Die tatsächliche PostgreSQL-17.11-Probe läuft auf einem frisch erzeugten
Unix-Socket-Cluster ohne TCP-Listener. Sie prüft Migrationen, Rechte,
HTTPS-/Cookie-Konfiguration, parallele revisionsgebundene Änderungen und
Dump/Restore in eine zweite Datenbank. Die erste Probe zeigte eine verlorene
Änderung: Ein JOIN-basiertes ORM-UPDATE konnte die Revisionsprüfung in einer
PK-Unterabfrage auswerten. Das äußere UPDATE prüft nun die Revision selbst.
Der Regressionstest hält die erste Transaktion offen, beobachtet die
wartende zweite Transaktion und prüft nach Commit die Abweisung des
veralteten Schreibens. Der Cluster wird vollständig entfernt. Kein
Nachweis produktiver TLS-Terminierung, externer verschlüsselter Recovery
oder realer Benutzeranmeldung.

Reproduktion (Linux, gepinnte Nix-Umgebung; kein vorhandener PG-Dienst):
```sh
nix shell github:NixOS/nixpkgs/fa1373130d5a21c040a47c5dbe1913d59ed91808#postgresql_17   --command nix develop --command python -m tests.planner_postgres_probe
```


## Kalendervertrag

- Ganztagsdaten bleiben reine lokale Daten mit exklusivem Ende; Uhrzeittermine
  besitzen UTC-Zeitpunkte und eine IANA-Zeitzone. Die Darstellung erfolgt
  vorerst fest in Europe/Berlin; individuelle Anzeigezonen sind noch offen.
- Serien daily/weekly/monthly/yearly ohne Ende oder mit 2 bis 100 Vorkommen.
  Monatliche Serien am 31. überspringen Monate ohne diesen Tag. `repeat_count`
  NULL heißt ausdrücklich „ohne Ende“, dann ist auch `series_end` NULL;
  `repeat_until` hält ein gewähltes Enddatum fest, maßgeblich bleibt die Anzahl.
  Endliche Serien werden beim Schreiben vollständig auf gültige lokale Zeiten
  geprüft; eine DST-Lücke oder Mehrdeutigkeit wird abgewiesen. Serien ohne Ende
  werden nur für ein Zeitfenster berechnet, der Aufwand hängt vom Fenster und
  nicht vom Alter ab. Sie folgen an Umstellungstagen RFC 5545, 3.3.5 (Lücke:
  Zeit nach dem alten Versatz, Mehrdeutigkeit: erster Zeitpunkt). Komplexe
  RRULEs sind nicht vorgesehen.
- Eigentümer bearbeiten die Definition, lassen einzelne Vorkommen aus oder stellen sie wieder her und
  können die Reihe nach Bestätigung ausblenden. Jede Änderung verwendet
  eine erwartete Revision am UPDATE-Ziel. Keine physische Löschung.
- Alle Kalenderansichten filtern nach Haushaltsmitgliedschaft und Sichtbarkeit.
  Die Anzeige von Zeitüberschneidungen bezieht sich nur auf sichtbare
  Uhrzeittermine, nicht auf konkrete Personenkonflikte.
- Snapshot v1: from=YYYY-MM-DD, days=1/7/31 (Standard 7). Anzeigezone
  Europe/Berlin. Event-id bleibt bei Einzelterminen die UUID, Serienvorkommen
  besitzen UUID:lokales-Datum; event_id bezeichnet die Definition.
  start/end sind Anzeige-Datumsgrenzen (end exklusiv), start_at/end_at
  UTC-Zeitpunkte oder null; all_day, zone, occurrence_date, revision.
  Die Auswahl hängt vom Zugang ab. Maximal 50 projizierte Einträge je Gruppe mit
  truncated-Flag; UI maximal 200. Der aktuelle Kalender begrenzt die
  Kandidaten auf 1000 Reihen und lehnt größere Abfragen explizit ab.
- Die Upgrade-Probe bewahrt vorhandene Ganztagsdaten, Eigentümer,
  Sichtbarkeit und Revision. SQLite- und PostgreSQL-Tests, echte lokale
  HTTP-Restart/Restore-Probe und PostgreSQL-Backup/Restore grün.
  Browserprüfung in CI und persönliches Scriptable-Widget separat belegt. Native Clients bleiben eigenständig abzunehmen.


## Zuverlässige Erzeugung

Jedes Anlegen benötigt eine UUID-Operations-ID. Das HTML-Formular erzeugt
sie bei Darstellung und behält sie bei erneuter Übermittlung. Die eindeutige
Kombination aus Mitglied und Operations-ID bindet Typ, SHA-256 des
kanonischen validierten Inhalts und erzeugte Objekt-ID. Receipt und Objekt
werden in derselben Datenbanktransaktion geschrieben. Gleicher Inhalt
wiederholt die bestätigte Erzeugung ohne Duplikat; anderer Inhalt liefert
409. Die ID ist je Mitglied isoliert. Entfernte Termine werden durch alte
Requests nicht wiederbelebt. Receipts werden nicht automatisch gelöscht;
eine spätere Retention-Entscheidung muss die garantierte Wiederholungsfrist
explizit berücksichtigen. Keine vollständigen Nutzlastkopien.

PostgreSQL-Test beobachtet die zweite tatsächlich blockierte Transaktion:
nach Commit der ersten liefert sie dieselbe Objekt-ID. Fehler beim Insert
rollen auch das Receipt zurück. SQLite ist weiterhin nur lokaler
Entwicklungsmodus. Dies ist die Grundlage für Offline-Erzeugung, keine
bereits implementierte Offline-Schreibwarteschlange oder allgemeine
Exactly-once-Garantie für beliebige Operationen. Die bestehenden Updates
bleiben revisionsgebunden.

Bei Serienänderungen werden nur Ausnahmen für weiterhin existierende
Vorkommen bewahrt; überholte Ausnahmen entfallen. Ausgelassene Vorkommen
lassen sich revisionsgebunden wiederherstellen.


## Kalenderportabilität: erster ICS-Schnitt

Authentifizierter Download unter /h/<household-uuid>/calendar.ics,
Parameter from=YYYY-MM-DD, days=1/7/31/366 (Standard 31).
Gemeinsame Termine sind die Voreinstellung; scope=visible ergänzt nur
die eigenen privaten Termine. Keine öffentlich abrufbare Kalender-URL.
Exportdateien sind außerhalb der Anwendung nicht mehr durch ihre ACLs
geschützt. CLASS ist ein Hinweis, keine Zugriffskontrolle.
RFC 5545 (https://www.rfc-editor.org/rfc/rfc5545.html), Bibliothek
icalendar 6.3.2 aus bestehendem Nixpkgs-Pin. Ganztagsgrenzen als DATE,
Uhrzeiten als UTC DATE-TIME, stabile UID je Vorkommen, SEQUENCE aus
Revision, DTSTAMP aus Exportzeit. Keine externe Anfrage.
Serien werden für den Zeitraum bewusst als Einzelvorkommen materialisiert;
ausgelassene und entfernte Vorkommen fehlen. Kein RRULE-Roundtrip,
keine Synchronisations- oder Löschgarantie bei wiederholtem Import in
Fremdprogrammen, kein vollständiges Backup. Keine stille Kürzung:
zu große Abfragen werden abgewiesen. Maximal 5000 exportierte Vorkommen
und bestehende Kandidatengrenze. ICS-Import und lesendes CalDAV haben eigene Prüfungen.
Umfang des Imports: [Funktionen](funktionen.md#kalenderdatei-übernehmen-ics-import).
