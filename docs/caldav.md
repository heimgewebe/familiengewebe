# CalDAV – lesender Gerätezugang

Der vorhandene Gunicorn-Prozess bedient unter `/dav/` einen Radicale-Adapter
direkt auf dem Django-Fachkern. Kein zweiter Kalenderbestand, kein weiterer
Dienst. `/.well-known/caldav` leitet zur Discovery um.

In der Haushaltsansicht **Kalendergeräte** öffnen und ein Gerät anmelden.
Kalender-URL, Benutzername und Gerätepasswort werden nur in der
Erstellungsantwort angezeigt. Pro Gerät eine eigene widerrufbare Berechtigung.
Die Anwendung speichert nur den Digest des zufälligen Gerätegeheimnisses.
Keine Passwort-/Session-Authentifizierung am DAV-Endpunkt.

- Nur gemeinsame Kalendertermine des zugeordneten Haushalts; keine
  persönlichen Termine, Aufgaben oder Einkaufslisten.
- Lesende Synchronisation; Änderungen werden in Familiengewebe vorgenommen.
- PostgreSQL liefert pro Speichertransaktion einen konsistenten
  Repeatable-read-Snapshot. ETags und stabile Ressourcenidentitäten
  repräsentieren Änderungen; ein geänderter Sync-Token verlangt vollständigen
  Resync nach RFC 6578, ohne separaten Delta-Speicher.
- Serien erscheinen als einzelne Vorkommen, nicht als RRULE. Serien mit Ende
  werden vollständig übertragen, Serien ohne Ende von mindestens einem Jahr
  vor bis mindestens einem Jahr nach dem laufenden Monat. Das Fenster wandert
  monatlich weiter; ältere Vorkommen verschwinden dabei aus der Kalender-App,
  nicht aus Familiengewebe. Eine tägliche Serie ohne Ende belegt rund 760 der
  5.000 möglichen Vorkommen, eine wöchentliche rund 110.
- Begrenzung auf 1.000 Terminreihen bzw. 5.000 Vorkommen pro Projektion.
  Überschreitung oder ungültiger Datenbestand führt zum Fehler, nicht zu
  scheinbar erfolgreicher Teilprojektion. Keine unbegrenzte Archivgarantie.
- Entzug des Gerätezugangs ist endgültig. Inaktive Mitgliedschaften/Nutzer
  werden live abgewiesen; Reaktivierung kann nicht widerrufene Geräte wieder
  zulassen. Bereits laufende Anfragen können abschließen. Lokal synchronisierte
  Daten werden durch den Widerruf nicht auf dem Gerät gelöscht.
- Beim Restore vor erneuter Freigabe auf der isolierten wiederhergestellten
  Datenbank `python manage.py invalidate_restored_access --confirm-restored-database`
  ausführen. Alte Sitzungen und Gerätezugänge werden gemeinsam invalidiert,
  neue Geräte können anschließend regulär angemeldet werden.

## Reproduzierbare Tests

`bash tests/planner_caldav_probe.sh --postgres` nutzt einen privaten temporären
PostgreSQL-Cluster, das SHA-256-geprüfte Radicale-3.9.2-Paket, den tatsächlichen
WSGI-Adapter und den unabhängigen vdirsyncer-Client. Ohne Argument SQLite.
Keine echten Konten oder Netzfreigaben. Der Compose-Test prüft zusätzlich
den realen Proxy-/Gunicorn-Pfad mit synthetischen Konten.

## Vor echter Nutzung

Privater vertrauenswürdiger TLS-Hostname und unabhängiger verschlüsselter
Off-host-Restore, tatsächliche Apple-Kalender-/DAVx5-Abnahme einschließlich
vollständigem Resync, sowie Dauerbetrieb sind weiterhin erforderlich.
Die bestehende Radicale-Abhängigkeit ist GPLv3; ein kombiniertes Image
wird nicht öffentlich verteilt, solange die Lizenzpflichten des Gesamtwerks
nicht geklärt sind. Keine Änderung der Projektlizenz.
