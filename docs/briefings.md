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
