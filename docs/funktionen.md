# Funktionen und Verhaltensregeln

Details, die über die Kurzbeschreibung im [README](../README.md) hinausgehen.

## Darstellung und Widgets

Die Anwendung unterstützt wiederkehrende Aufgaben und einen Tagesplan aus den sichtbaren Daten. Persönliche Standardfarben sind frei wählbar. Themen liefern wiederverwendbare Farbwerte. Eine Einzelfarbe hat Vorrang. Beim persönlichen Scriptable-Widget kann der Eigentümer seine privaten Termine pro Zugang ausdrücklich freigeben. Gemeinsame Zugänge erhalten sie nie. Sichtbare Titel auf dem Startbildschirm sind auch für Umstehende lesbar.

Eine Aktualisierung zum Warnbeginn ist ein Wunsch an iPadOS. Bei einem verspäteten Aufruf kann ein kurzes Fenster entfallen. Die mobile Offline-Nutzung, Sprachintegration und signierten nativen Clients haben jeweils eigene Abnahmekriterien. Der Betrieb eines Scriptable-Widgets deckt diese Wege nicht ab.

## Optionale Kalenderintegration

[Google Kalender](google-calendar.md) kann nach ausdrücklicher lokaler
Freigabe die gemeinsame CalDAV-Projektion in einen dedizierten privaten
Google-Kalender spiegeln. Keine private oder automatische Datenübertragung,
kein zweiter Fachkern, kein Zugriff auf den Google-Hauptkalender. Die App
bleibt ohne Google vollständig nutzbar.

## Alltag ab Schema 0016

Das Briefing führt zum angezeigten Tag mit den aktuell offenen Listen. Vor der
nächsten Zusammenfassung relevante Warnfenster und offene Zusagen erscheinen
als Anzahlen. Das Briefing zählt weiterhin ausstehende Rückmeldungen zu bevorstehenden
Terminen und weist bereits überfällige getrennt aus. Die Seite kennzeichnet laufende und nächste Termine und klappt
Vergangenes ein. Das ist keine zusätzliche Push-Zustellung.

Eine gemeinsame Aufgabe kann für das aktuelle Vorkommen übernommen und vom
Zuständigen oder Ersteller wieder freigegeben werden. Ein Wechsel zu Privat
entfernt die Zusage. Als weitere Regeln stehen alle zwei Wochen, Montag bis
Freitag, erster Sonntag und sieben Tage ab tatsächlichem Abschluss zur Wahl.
Beim Bearbeiten einer Aufgabe entfernt „Frist entfernen“ Datum und Uhrzeit und
speichert sofort, bei Artikeln heißt es „Datum entfernen“. Der Eintrag und alle
übrigen Angaben bleiben. Eine wiederkehrende Aufgabe braucht eine Frist, dort
heißt die Aktion deshalb „Frist und Wiederholung entfernen“. Eine Vorbereitung
wird dabei von ihrem Termin gelöst, der Hinweis am Knopf sagt das. Erledigte
Vorkommen behalten ihr Datum.

Einzeltermine erlauben Vorbereitungen mit 0 bis 365 Tagen Vorlauf. Die Frist
folgt dem Startdatum, solange die Aufgabe offen und nicht separat bearbeitet
ist. Sichtbarkeitswechsel lösen die Bindung ohne private Inhalte zu veröffentlichen.
Beim Entfernen bleibt die offene Vorbereitung privat und ohne automatische Frist erhalten. Separat bearbeitete Aufgaben behalten ihre eigenen Fristen. Vor dem Rückfall auf
ältere Software neue Regeln, Zusagen und Bindungen prüfen. Keine Rückmigration
unter Datenverlust.

Der Schalter „Im Laden“ vergrößert Häkchen und blendet Bearbeitungsfelder aus.
Nur diese Darstellungswahl bleibt im Tab gespeichert. Erledigte Artikel können
wieder geöffnet werden. Für gemeinsame Sprachgeräte ist am Widget-Endpunkt
`scope=shared` vorgesehen. Persönliche Geräteschlüssel werden dabei abgewiesen.

Abhaken, Übernehmen und Freigeben aktualisieren die Liste ohne Sprung an den
Seitenanfang. Ohne JavaScript laden dieselben Formulare die Seite neu. Ist ein
Eintrag inzwischen geändert, zeigt die Liste den aktuellen Stand mit Hinweis.

Heute, Kalender, Aufgaben, Einkauf und Wohnungssuche holen den aktuellen Stand,
sobald die Seite wieder sichtbar wird oder die Verbindung zurückkehrt, und danach einmal
pro Minute, solange sie sichtbar ist. Im Hintergrund fragt die Seite nichts ab.
Angefangene Eingaben, aufgeklappte Bereiche und die Scrollposition bleiben.
Unten stehen Uhrzeit des Standes und „Aktualisieren“. Ohne Verbindung bleibt
die Ansicht stehen und nennt ihren Stand; nach einer Abmeldung lädt sie neu.

Artikel übernimmt man über das Personen- oder Stift-Symbol. Beim Anlegen
schlägt der Einkauf Namen früherer sichtbarer Artikel vor und weist auf
doppelte offene Artikel hin, ohne sie zu sperren oder zusammenzulegen.
Die Liste zeigt die 30 zuletzt erledigten Artikel, ältere findet die Suche.

Eigene Termine öffnen als Leseansicht. Die Formulare zum Bearbeiten sind
eingeklappt und öffnen sich bei Eingabefehlern von selbst.

## Serientermine

Nach der Wahl einer Wiederholung legt „Serie endet“ das Ende fest:

- **Kein Ende** (Vorgabe): Die Serie läuft weiter, bis sie geändert oder
  entfernt wird. Gerechnet wird bis Ende 2100.
- **An einem Datum**: letzter Tag einschließlich, höchstens 100 Termine.
- **Nach einer Anzahl**: 2 bis 100 Termine, der erste zählt mit.

„Kein Ende“ ist etwas anderes als „Ende offen“: Letzteres heißt, dass bei einem
einzelnen Uhrzeittermin die Endzeit unbekannt ist.

Einzelne Termine einer Serie lassen sich auslassen, ändern und wiederherstellen,
auch weit in der Zukunft. Bei einer Serie ohne Ende zeigt die Detailseite dafür
einen Abschnitt mit „Frühere“ und „Spätere“. Je Serie sind höchstens 1.000
ausgelassene und 366 geänderte Termine möglich.

Zeitumstellung: Bei Serien mit festem Ende muss jede Uhrzeit eindeutig sein,
sonst wird die Serie abgelehnt. Eine Serie ohne Ende folgt RFC 5545: Fällt eine
Uhrzeit im Frühjahr aus, beginnt der Termin eine Stunde später (2:30 wird 3:30).
Gibt es sie im Herbst zweimal, gilt die erste. Alle übrigen Termine behalten
ihre Uhrzeit, Erinnerungen richten sich nach der tatsächlichen Zeit.

Kalender-Apps (CalDAV) und die Google-Projektion erhalten von einer Serie ohne
Ende etwa ein Jahr zurück und ein Jahr voraus, siehe [caldav.md](caldav.md).

## Einladungen und Unterlagen (Schema 0019)

- **+ Einladung** nimmt Originalmail (.eml), Foto/Screenshot der Karte, PDF,
  Kalenderdatei oder Text an (bis 5 Dateien, je 10 MB). Alles wird zuerst
  privat gespeichert, dann folgt eine editierbare Terminvorschau. Datum und
  Uhrzeit werden nur vorgeschlagen, wenn der Text genau eines nennt; ein Datum
  nach „bis“ gilt als Rückmeldefrist. Bilder werden nicht automatisch gelesen.
- Ein Termin hat optional Ort, Programm, Beschreibung, Organisation und
  Teilnehmer (nur Notiz, kein Versand), Rückmeldestatus und -frist. Diese Angaben erscheinen nicht in CalDAV,
  Google-Spiegel, Widgets oder Push.
- „Ende offen“ (Uhrzeittermine): intern eine technische Minute, nach außen
  keine Endzeit. ICS/CalDAV ohne DTEND, Snapshot/Widgets mit Ende = Beginn,
  Oberfläche „ab HH:MM“. Keine erfundene Endzeit in Kollisionen oder Tagesplan.
- Duplikatschutz: dieselbe Mail (gleiche Bytes oder gleiche Message-ID je
  Konto) führt zum vorhandenen Termin und ergänzt nur fehlende Anhänge. Ein
  gleiches Bild allein gilt nicht als dieselbe Einladung. Folgemails
  (In-Reply-To/References) werden dem Termin zugeordnet; den Rückmeldestatus
  setzt man selbst, weil auch Erinnerungen des Gastgebers so aussehen.
  Bei einer verknüpften Folgemail zeigt die private Mailansicht erkennbare
  Unterschiede bei Datum, Beginn und Rückmeldefrist sowie mögliche Absagen.
  Die persönliche Vorschau liefert denselben Vergleich. Zitate können alte
  Angaben enthalten. Es erfolgt keine automatische Terminänderung.
  Beim Speichern der Details verhindert die Terminrevision, dass ein
  veraltetes Formular eine neuere Bearbeitung überschreibt.
- Unterlagen sind privat. Der Eigentümer kann einzelne Dateien eines
  gemeinsamen Termins mit dem Haushalt teilen und wieder zurückziehen,
  typischerweise nur die Karte, nicht die Mail. Beim Übernehmen sind Bilder
  vorausgewählt; Originalmails lassen sich dort gar nicht freigeben. Haushaltsmitglieder sehen
  gemeinsame Termine lesend mit den geteilten Dateien.
- Mails werden nur als Text angezeigt, ohne HTML, Skripte oder externes
  Nachladen. Dateien werden mit `sandbox`-CSP und `nosniff` ausgeliefert,
  nur PNG/JPEG/GIF/WebP inline. Der Gmail-Link (Suche nach Message-ID) ist
  nur für den Eigentümer sichtbar.
- Dateien liegen in der Datenbank. Die bestehende verschlüsselte
  Datenbanksicherung umfasst damit Dateien, Verknüpfungen und Rechte.

## Kalenderdatei übernehmen (ICS-Import)

Der Import ist eine einmalige Übernahme, keine Synchronisation. Vorhandene
Termine werden nie geändert oder gelöscht, es gehen keine Einladungen hinaus
und es wird nichts aus dem Netz nachgeladen.

- **Vorschau:** Vor dem Schreiben ist jeder Eintrag eingeordnet als neu, schon
  übernommen, Dublette (gleicher Titel, gleiche Zeit), Konflikt (gleicher Titel
  und Beginn mit anderem Ende, Überschneidung mit einer gleichnamigen Serie oder
  geänderte Angaben zu einer bekannten UID, auch bei Ort oder Beschreibung)
  oder nicht abbildbar. Übernommen
  werden nur die neuen; ein ungeeigneter Eintrag hält die übrigen nicht auf.
  Verglichen wird nur mit Terminen, die das Mitglied sehen darf.
- **Übernommen werden** Titel, Zeit und Zeitzone, Ganztag, offenes Ende, Farbe
  (`#RRGGBB`), Ort, Beschreibung mit Link, Organisation und Teilnehmer. Was
  verloren geht (etwa Alarme, Anhänge, Kategorien), steht beim Eintrag.
- **Zeitzonen:** IANA- und Windows-Namen sowie `X-LIC-LOCATION`. Eine unbekannte
  Zone wird abgelehnt statt geraten. Uhrzeiten ohne Zone gelten als
  Europe/Berlin, die Vorschau weist darauf hin.
- **Serien:** täglich, wöchentlich, monatlich und jährlich, mit und ohne Ende,
  samt ausgelassenen und geänderten Terminen. Mehrere Wochentage oder mehr als
  100 Termine ergeben mehrere Serien. Andere Regeln mit Ende werden bis 100
  Termine zu Einzelterminen, ohne Ende sind sie nicht abbildbar. Eigene Orts-
  oder Textangaben eines einzelnen Serientermins entfallen mit Hinweis. Passt
  der erste Termin nicht zur eigenen Regel, steht er als Einzeltermin da.
- **Wiederholung:** Jeder Eintrag hat eine feste Operations-ID aus seiner UID
  und einen Beleg. Geschrieben wird in Paketen zu 100, jedes ganz oder gar
  nicht. Nach einer Unterbrechung setzt derselbe Import fort, ohne Dubletten;
  ein zwischenzeitlich entfernter Termin entsteht nicht neu.
- **Grenzen:** 2 MB, 1000 Termine je Datei, 100 gleichnamige Serien, begrenzter
  Aufwand für besondere Regeln. Ein gemeinsamer Import endet bei 1000 Einträgen
  oder 5000 Terminen im Haushalt, weil Kalender-Apps sonst nichts mehr
  erhalten, jeder Import bei 1000 Einträgen je Kalenderjahr. Dateien mit Absagen
  oder Einladungen (`METHOD`) gehören zu „+ Einladung“.
- Die Originaldatei bleibt als private Unterlage des Mitglieds erhalten.

## Erinnerungen

Für Termine, offene Rückmeldefristen, Aufgaben und Einkäufe mit Datum gelten
drei Tage, ein Tag und eine Stunde Vorlauf. Tagesabstände folgen der Ortszeit
des Haushalts, Stunden und eigene Minuten sind echte Zeitabstände. Ohne
Uhrzeit zählt 09:00 Uhr. Beim Anlegen und Bearbeiten kann der Eigentümer
die Hinweise für den Eintrag ausschalten oder mit einer Vorwarnzeit in Minuten
ersetzen. Eine eigene Vorwarnzeit hat Vorrang. Die optische Markierung in der
Liste bleibt unabhängig. Die Vorgabe gilt auch für spätere Wiederholungen.

Die Empfänger brauchen einen bestehenden persönlichen Push-Zugang für
Änderungen und die jeweilige aktivierte Kategorie. Ob er eingerichtet ist und
läuft, steht in den Einstellungen unter „Änderungsbenachrichtigungen“. Eine Sammelmeldung
enthält keine Eintragsdaten. Nach der Anmeldung zeigt Heute bis zu 20 noch
aktuelle Hinweise der letzten vier Stunden anhand der jetzigen Sichtrechte.

Der Änderungstimer bewertet die aktuellen Einträge im Abstand von etwa
45 Sekunden. Zeitfenster von zwei Minuten fangen kurze Verzögerungen ab.
Vergangene Hinweise werden bei Anlage oder Verschiebung nicht nachgeliefert.
Ein Datenbankeintrag am Mitglied reserviert den Zeitraum vor dem Versand.
Das verhindert Doppelversand bei Neustart oder parallelen Läufen. Bei einem
Abbruch nach der Reservierung oder längeren Ausfällen kann ein Hinweis
ausfallen. Der Versandfehler ist am bestehenden Dienst sichtbar. Die reine
Abfrage und der Trockenlauf reservieren keine Hinweise.
