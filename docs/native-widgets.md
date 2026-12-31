# Native Widgets

Ein gemeinsamer Gerätezugangsdienst für Android und iPad; keine neue
Datenautorität. Im Haushalt unter Gerätezugänge Native Widgets (gemeinsam)
oder auf einem persönlichen Gerät ausdrücklich Persönliches Widget auswählen.
Die beim Anlegen einmalig gezeigte HTTPS-URL, der Gerätebenutzer und das
Gerätepasswort gehören ausschließlich in die Widget-App (auch Scriptable).

`GET /api/v1/widget/snapshot/` mit HTTP Basic Auth über vertrauenswürdiges HTTPS.
Das Credential bindet die Mitgliedschaft; kein Benutzer- oder Haushaltsparameter,
kein Sitzungs-Cookie-Fallback. Standard-Widgets und Web-Offline-Snapshot lesen
die unveränderte gemeinsame Projektion. Ein separat ausgestelltes persönliches
Widget-Credential ergänzt standardmäßig nur eigene offene private Aufgaben.
Unter **Gerätezugänge → Meine Geräte** kann der Inhaber pro persönlichem
Zugang eigene private Termine mit Titel und Uhrzeit ein- oder ausblenden.
Die Freigabe gilt für den Geräteschlüssel, auch für Kopien. Verwende ihn nur
auf einem Gerät. Wer den Startbildschirm sieht, kann die Titel lesen.
Nach dem Abschalten können alte Inhalte bis zum nächsten Abruf sichtbar bleiben.
Fremde private Einträge und sämtliche privaten Einkäufe bleiben ausgeschlossen.
Beide Widget-Scopes nutzen denselben begrenzten JSON-Vertrag inklusive
Truncation-/Invaliditätskennzeichen. Ohne ausdrückliche Freigabe bleibt der Zugriff unverändert. Unterstützte Abfrageparameter from
(ISO-Datum), days (1/7/31); standardmäßig die nächsten sieben Tage.
CalDAV-Zugangsdaten funktionieren hier nicht und Widget-Zugangsdaten
funktionieren nicht am DAV-Endpunkt. Beim Restore invalidiert der bestehende
Befehl alle Credential-Arten.

## Notwendigkeit und Betriebspriorität

Zuerst die vorhandene PWA, Scriptable und native lesende Kalenderclients
auf den tatsächlich verwendeten Geräten abnehmen. Sie teilen denselben
Fachkern. Ein eigener signierter Client ist nur bei einer nachgewiesenen
Funktionslücke (etwa zuverlässig erforderlicher gerätegebundener Anzeige,
konkretem Widget-/Offline-Bedarf) weiter auszubauen. Bestehende native
Quellen und Regressionen bleiben erhalten; kein zusätzlicher Signier- oder
Distributionstrang ohne realen Bedarf. Die Geräteabnahme bleibt offen, sofern
sie tatsächlich erforderlich ist. Bei Scriptable private Freigaben und
Credentials nur für das ausdrücklich freigegebene Einzelgerät verwenden;
eine kopierte Gerätekennung ist keine Hardwarebindung.

## Android

Tatsächlicher Glance-AppWidgetReceiver, Kotlin, Android 8+.
Einrichtung in der App, Platzierung über die Widget-Auswahl des Launchers.
30-minütige WorkManager-Aktualisierung (nicht garantiert; Android plant),
manuelle Aktualisierung und lokales Entfernen in der App. Darstellung mit
Abrufzeit, begrenzten Einträgen und Unvollständigkeitsanzeige. Persönliche
Aufgaben nur mit ausdrücklich dafür ausgestelltem Zugang; keine Hintergrundschreiboperationen.
Kein Klartext-HTTP, keine automatischen Redirects mit Zugangsdaten.
Gerätezustand ausschließlich im App-Sandbox-noBackup-Verzeichnis;
nach Widerruf bzw. fehlgeschlagenem Abruf wird die Anzeige beim nächsten
Update geleert. Bereits gerenderte Launcher-Daten kann der Server nicht
sofort entfernen; das Abrufdatum bleibt sichtbar. Keine Garantie einer
exakten Ablaufzeit bei OS-Suspendierung.

### Darstellung ab 0.7.0

Das Android-Widget sieht aus wie das Scriptable-Widget V16: Tageskarten mit
Uhrzeit über dem Titel, hervorgehobenes Heute, abgesetztes Wochenende, darunter
Aufgaben und Einkäufe als Einträge in der Farbe der zuständigen Person. Der
nächste Termin ist umrandet, vergangene treten zurück, wichtige Einträge mit
nahender oder verpasster Frist haben einen Warnrahmen.

Statt Pfeilen wird gescrollt. Android erlaubt in Widgets nur senkrechtes
Scrollen, deshalb stehen spätere Tage unter den ersten, nicht rechts daneben:

- Kalender, Aufgaben und Einkäufe scrollen getrennt. Titel werden nicht gekürzt,
  die Zahl neben der Überschrift ist die Gesamtzahl.
- Der Abruf umfasst 31 Tage. Der Server überträgt höchstens 50 Einträge je
  Bereich. Ist die Grenze bei Terminen erreicht, endet der Kalender vor dem Tag des
  letzten übertragenen Termins. Danach führt eine Zeile in die Web-App.
- Reicht die Grenze nicht einmal für heute, steht „Kalender unvollständig“ neben
  der Abrufzeit, bei wenig Platz ein `!` davor.
- Android begrenzt die Größe einer Widget-Aktualisierung (rund 500 KB für die
  Übergabe an den Launcher). Sie enthält das Widget für jede Größe, die der
  Launcher nennt, meist Hoch- und Querformat, bei Faltgeräten mehr. Die Grenze wird
  deshalb durch die Zahl der Größen geteilt. Bei sehr vielen Einträgen
  endet der Kalender früher, volle Tage der ersten Woche nennen einmal
  `+N weitere`, sehr lange Listen enden mit einem Verweis auf die Web-App.
- Die ersten Tage bekommen ihre natürliche Höhe, höchstens 55 Prozent. Höhe, die
  die Listen nicht brauchen, zeigt weitere Tage. Vor dem Scrollen enden Listen
  zwischen zwei Zeilen und ein überfüllter Tag zwischen zwei Einträgen.
- Ist das Widget für getrennte Listen zu schmal, stehen Aufgaben und Einkäufe
  untereinander in einer Liste. Ist es auch dafür zu niedrig, ist alles eine
  Liste: die nächsten sieben Tage, Aufgaben, Einkäufe, spätere Tage.
- Antippen öffnet den Bereich in der Web-App, Antippen der Abrufzeit ruft neue
  Daten ab. Text wird mit der Schriftgröße des Geräts gemessen.

Build aus mobile/android: JDK 17, Android SDK 35, Gradle 8.11.1:
`gradle --no-daemon :app:testDebugUnitTest :app:assembleDebug`.
CI stellt den Debug-APK als kurzlebiges Artefakt für synthetische
Geräteproben bereit. Der Debug-Build ist ausschließlich zur Geräteprobe
bestimmt; keine produktiven Zugänge in einem Debug-Build einrichten.

### Dauerhaft signiertes Android-Release

Den regulären Release-Build nur mit einer dauerhaft wiederverwendbaren,
autorisierten Signieridentität erstellen. Der Build verlangt explizit die
Umgebungsvariable `FAMILIENGEWEBE_ANDROID_SIGNING_FILE` mit einem absoluten
Pfad zu einer privaten Properties-Datei außerhalb des Repositorys. Die
Datei und der darin referenzierte Keystore dürfen für Gruppe und andere
Benutzer nicht lesbar oder zugänglich sein (z. B. Modus 0600). Die vier
Properties sind `storeFile` (absoluter Pfad zum Keystore außerhalb des
Repositorys), `storePassword`, `keyAlias` und `keyPassword`.
Werte nur in der geschützten lokalen Datei bereitstellen, nicht im Git,
Chat, in Task-Argumenten oder CI.

```sh
gradle --no-daemon --no-configuration-cache --no-build-cache :app:assembleRelease
apksigner verify --verbose --print-certs app/build/outputs/apk/release/app-release.apk
```

Ohne Signierkonfiguration oder bei ungeschützten Dateien muss die
Release-Erstellung fehlschlagen. CI prüft die Negativfälle und verifiziert
ein echtes Release-APK anhand eines ausschließlich temporären Testschlüssels;
das Test-Release und der Schlüssel werden nicht veröffentlicht. Vor dem
ersten produktiven Release den echten Schlüssel samt notwendiger
Wiederherstellungsdaten in die vorhandene verschlüsselte unabhängige
Recovery aufnehmen und die Wiederherstellung verifizieren. Den APK-Hash,
Git-Revision, Version und erwarteten öffentlichen Zertifikatfingerabdruck
vor Installation festhalten. Bei Updates denselben Signierschlüssel,
dieselbe applicationId und eine höhere versionCode verwenden. Ein
abweichend signierter Debug-Build ist kein produktiver Update-Vorgänger.
Die Geräteinstallation und tatsächliche Widget-Aktualisierung bleiben
separate Abnahmen nach der produktiven Server-/Recovery-Freigabe.

## iPad

Native SwiftUI-App und WidgetKit-Erweiterung mit demselben Datenvertrag.
Gerätezugang wird vor Speicherung über den echten HTTPS-Endpunkt geprüft.
App und Extension nutzen eine gemeinsame systemeigene Keychain-Gruppe;
das Credential ist nicht synchronisierbar und an dieses Gerät gebunden.
Keine separaten Schlüssel, App-Group-Dateien oder Cloud-Synchronisierung.
WidgetKit-Timeline mit kleinen, mittleren, großen und extragroßen
Startbildschirm-Widgets. Klein und mittel zeigen die gemeinsame Übersicht;
groß zeigt die nächsten sieben Tage als kompakte Agenda, extragroß als
Wochenraster mit bis zu drei Terminen je Tag. Mehrtagesereignisse werden
an jedem betroffenen Tag gezeigt, weitere Einträge als Anzahl. Datumsgrenzen
und Uhrzeiten folgen Europe/Berlin auch bei Sommerzeitwechsel.
Antippen öffnet die vollständige Web-App im Systembrowser über den festen
App-Link; die HTTPS-Startseite wird ausschließlich aus dem validierten
Geräteendpunkt abgeleitet. Es werden weder Widget-Zugangsdaten noch eine
Browser-Sitzung übertragen. Die normale Browser-Anmeldung bleibt erforderlich.
Ohne Einrichtung öffnet sich die Geräteverwaltung.
Abrufzeit, Unvollständigkeit und ein expliziter Ablaufeintrag nach einer Stunde
bleiben sichtbar bzw. wirksam. Refresh nach 30 Minuten angefordert;
iPadOS entscheidet über tatsächliche Aktualisierung. Widerruf greift bei
nächster Abfrage; lokal bereits gerenderte Einträge lassen sich nicht vom
Server augenblicklich entfernen. Keine personenbezogenen Vorschau-Daten.

Build auf macOS mit Xcode, XcodeGen 2.44.1 und iOS-17+-SDK:
`cd mobile/ios && swift test && xcodegen generate --spec project.yml`.
Simulator-Build mit `xcodebuild -project Familiengewebe.xcodeproj -scheme Familiengewebe -sdk iphonesimulator -destination 'generic/platform=iOS Simulator' CODE_SIGNING_ALLOWED=NO build`.

Für das tatsächliche iPad müssen App und Widget mit derselben autorisierten
Apple-Entwickleridentität und gemeinsamer Keychain-Berechtigung signiert
und installiert werden. Keine Apple-Zertifikate, Team-IDs oder Profile
werden für den Simulator-Build erzeugt oder im Repo gespeichert. Eine
erfolgreiche Kompilierung beweist noch keine Geräteinstallation, Keychain-
Freigabe auf Hardware oder Widget-Aktualisierung im echten Launcher.
PWA-Verknüpfungen ersetzen keine nativen Widgets.

## Scriptable (iPadOS)

Maßgebliche Quelle: [mobile/scriptable/familienkalender.js](../mobile/scriptable/familienkalender.js).
Version 6 erweitert den bisherigen Familienkalender um offene gemeinsame
Einkäufe (Titel, bei ausreichend Platz Menge) und Aufgabenfristen als
gekennzeichnete Tageschips. Aufgaben bleiben Aufgaben, der Serververtrag und
die beiden Widget-Scopes bleiben unverändert. Persönliche Widget-Zugänge
zeigen standardmäßig nur eigene private Aufgaben zusätzlich.
Leere Einkaufslisten erhalten keine eigene Spalte. Bei Platzmangel wird
die Anzahl weiterer Einträge angegeben; ≥ kennzeichnet eine Untergrenze
bei serverseitiger Begrenzung auf 50 Einträge. Kleine Widgets priorisieren
Kalender und einen Einkaufstitel, extragroße Widgets beide Listen.

### Bestehendes Widget aktualisieren

1. Den Inhalt der maßgeblichen JS-Datei aus dem integrierten Repository-Stand
   übernehmen. Keine Zugangsdaten in den Quelltext einfügen.
2. In Scriptable das bereits installierte Skript **familienkalender**
   öffnen, seinen gesamten Inhalt ersetzen und speichern. Nicht umbenennen,
   kein zweites Skript anlegen. Bei regulär freigegebenem Scriptable-Ordner
   kann dieselbe Datei alternativ nach Hash-Prüfung dort ersetzt werden.
3. Das Skript ausführen und **Vorschau** wählen. Bestehende Gerätezugänge
   werden aus denselben Keychain-Schlüsseln geladen; nicht erneut verbinden
   und nicht „Lokal entfernen“ wählen.
4. Zum bestehenden Startbildschirm-Widget zurückkehren: Einkaufstitel,
   Kalender, Fälligkeiten und Aufgaben prüfen; Antippen muss die normale
   Familiengewebe-Web-App öffnen. Scriptable fordert Aktualisierung nach
   15 Minuten an, nach einem fehlgeschlagenen Abruf nach 5 Minuten. iPadOS
   entscheidet über den tatsächlichen Zeitpunkt.

Falls der Scriptable-Ordner nicht regulär von iPadOS freigegeben ist, bleibt
Schritt 2 manuell. Keine App-Sandbox umgehen, keine Zugangsdaten exportieren.
Die Vorschau und der tatsächliche Startbildschirm sind die visuelle Abnahme;
synthetische Tests ersetzen sie nicht.

Lokale Regressionstests: `node --test tests/scriptable_widget.test.mjs`.
Keine Zusatzabhängigkeit und keine Änderung am Server notwendig.

### Scriptable V7 und direkte Listenansicht

V7 priorisiert datierte offene Aufgaben (überfällig, heute, später; ohne Frist
zuletzt) vor der 50er-Grenze im vorhandenen Snapshot. Einträge der
Wohnungssuche zählen dabei nicht mit (docs/api.md). Überfällige Einträge
haben einen sichtbaren Warnmarker. Abgelaufene Uhrzeittermine bleiben
vorhanden, werden aber zurückgenommen; nur bei vollständiger Kalenderprojektion
wird der nächste bevorstehende Uhrzeittermin hervorgehoben. Der Zeitstempel
bezeichnet den erfolgreichen Abruf. Bei dünn belegtem Kalender kann die
bestehende geschätzte Höhenfläche auf großen Widgets zugunsten der Listen
umverteilt werden, ohne zusätzliche Zeileneinheiten außerhalb des bisherigen
Budgets zu beanspruchen. Das ersetzt keine native Geräte-Layoutabnahme.

Listenbereiche verlinken auf die authentifizierte Web-Startseite mit
`?section=tasks` bzw. `?section=shopping`. Bei mehreren Mitgliedschaften
bleibt die Haushaltsauswahl erhalten. Kein Token oder Haushaltsparameter im
Link; kleine Widgets behalten den allgemeinen Startseitenlink. Die
Vorschau nennt die installierte Skriptversion. Kein neues Enrollment,
keine Remote-Code-Aktualisierung.

Die vorhandene PWA bietet auf den dedizierten Listenseiten eine
serverseitige Titelsuche vor der Anzeigegrenze und bewahrt die Suchnavigation
beim Abhaken bzw. Bearbeiten. Eine Neuanlage wechselt zur vollständigen
Liste. Suchbegriffe bleiben im privaten Browser-Nutzerweg. Die vorhandenen
Sichtbarkeitsregeln und Offline-Datenverträge werden nicht erweitert.

### Scriptable V11 – geräteabhängige Flächennutzung

Dieselbe bestehende Skriptdatei funktioniert auf iPhone und iPad. V11
verwendet die dokumentierten [Apple-Widgetgrößen](https://developer.apple.com/design/human-interface-guidelines/widgets)
als Referenz für Breite und Höhe, mit konservativem Innenabstand. Bei
unbekannten Bildschirmgrößen bleibt die V10-Schätzung erhalten. Sind die
Listen bereits vollständig sichtbar, bleibt der Kalender auch bei wenigen
Terminen groß; nur wenn echte zusätzliche Einträge Platz gewinnen, darf
die Kalenderfläche zugunsten der Listen verkleinert werden. Die Vorschau
öffnet auf dem iPhone das große und auf dem iPad das extragroße Widget.
Die Größenwahl auf dem Home-Bildschirm bleibt beim Nutzer. Kein erneutes
Enrollment, kein Serverupdate, keine veränderte Sichtbarkeitsregel.
Die visuelle Abnahme erfolgt auf den tatsächlich verwendeten Geräten.

### Scriptable V12 – Inhalt bestimmt die Fläche

Auf großen und extragroßen Widgets beanspruchen leere Kalendertage nur
eine kompakte Zeile. Tage mit Terminen oder Fälligkeiten erhalten je nach
sichtbarer Dichte zusätzliche Höhe. Die Listen konkurrieren nicht mit
leeren Kalenderflächen: Breite und Zeilenbudget werden nach tatsächlich
darstellbaren Titeln verteilt. Je nach Inhalt stehen Aufgaben und Einkauf
nebeneinander oder untereinander. Die Breite wird konservativ geschätzt;
längere Titel können bis zu drei Zeilen einnehmen. Ein Titel, für den
auch dann kein Platz reicht, wird als weiterer Eintrag gezählt, statt
ihn absichtlich auf wenige Buchstaben zu verkürzen. Passende folgende
Titel dürfen weiterhin erscheinen. Sowohl die Kalenderchips als auch
die Listen verwenden die vorhandene Überlaufanzeige; eine serverseitig
gekürzte Liste bleibt als Untergrenze gekennzeichnet.
Ungenutzter Platz bleibt nach dem Inhalt, nicht als große Lücke
zwischen Kalender und Listen. Kleinere Widget-Familien behalten ihren
kompakten Überblick. Kein Zugriff oder Serververtrag ändert sich.
Die V11-Regel, einen leeren Kalender bei vollständigen Listen bewusst
aufzublähen, ist damit überholt. Die echte Größen- und Textmessung
obliegt weiterhin Scriptable/iOS; die sichtbare Abnahme erfolgt auf
iPhone und iPad.
V12.8 verzichtet auf den globalen Hinweis `+X weitere Kalendereinträge`
für außerhalb der sichtbaren Tagesleiste liegende Termine oder Aufgabenfristen.
Der Platz steht stattdessen den tatsächlich sichtbaren Terminen und Listen
zur Verfügung; die Höhenauswahl bleibt nachfragebasiert. Die lokalen
Überlaufhinweise innerhalb eines sichtbaren Tages sowie in den Listen,
die Abrufzeit und die Unvollständigkeitskennzeichen des Server-Snapshots
bleiben erhalten.
V12.2 berechnet die Zahl sichtbarer Tageschips aus dem konservativen
Höhenbedarf von Datumskopf, ein- oder zweizeiligen Chips und einem
gegebenenfalls benötigten Überlaufhinweis. Die Planung und Darstellung
verwenden dieselbe Berechnung. Für mehrere lange Termine reserviert
sie mehr Höhe oder zeigt weniger Chips mit korrektem Überlauf; eine
reservierte Höhe allein gilt nicht als sichtbarer Eintrag.

V12.3 zeigt den globalen Kalenderüberlauf auf kleinen und mittleren Widgets
im vorhandenen Metadatenplatz, statt den Tagesstreifen zu verkleinern.
Beim mittleren Widget mit reiner Aufgabenliste wird dafür bei Bedarf eine
Listenzeile freigegeben; sichtbare Termine behalten ihren Platz.

V12.4 nutzt bei Tageszellen unter 110 Punkten durchgehend den kompakten
Datumsheader. Bei mehreren Einträgen bekommt der 70-Punkte-Streifen 74
Punkte (vier Punkte aus dem Abstand zur Liste), damit ein Titel samt
Restanzahl erhalten bleibt.

V12.5 bittet nach 15 statt 30 Minuten um eine Aktualisierung und nach einem
fehlgeschlagenen Abruf nach 5 Minuten. Das ist ein frühester Zeitpunkt, keine
Zusage: Apple nennt für häufig angesehene Widgets [meist 40 bis 70
Aktualisierungen am Tag](https://developer.apple.com/documentation/widgetkit/keeping-a-widget-up-to-date),
etwa alle 15 bis 60 Minuten. Noch kürzere Abstände würden dieses Kontingent nur
früher verbrauchen. Die Abrufzeit steht jetzt auch dann im Widget, wenn weitere
Termine nicht hineinpassen.

### Scriptable V13 – ein Höhenbudget für das ganze Widget

V13 ersetzt die Flächenregeln aus V11 bis V12.9. Es gibt keine festen
Kalenderhöhen und keine festen Zeilenzahlen mehr:

- Die Tagesleiste ist genau so hoch wie ihr vollster sichtbarer Tag. Andere
  Tage zeigen weitere Einträge, soweit diese Höhe ohnehin da ist.
- Titel dürfen schmaler umbrechen, wenn dadurch ein weiterer Tag vollständig
  passt. Wörter bleiben ganz; nur ein einzelnes sehr langes Wort kann brechen.
  Breite, die für keinen weiteren Tag reicht, wird auf die Tage verteilt.
- Der ganze Rest gehört den Listen. Zeilen werden in Punkten gerechnet, die
  Aufteilung zwischen Aufgaben und Einkäufen folgt dem Inhalt. Kurze Einträge
  ohne Frist füllen Lücken in früheren Zeilen, Aufgaben mit Frist behalten
  ihre Reihenfolge. Überfällige und heutige Aufgaben gehen vor.
- Die Abrufzeit steht im Listenkopf und braucht nur dann eine eigene Zeile,
  wenn sie dort nicht hineinpasst. Je Tag und je Liste gibt es höchstens eine
  Restanzahl (`+4 weitere`, bei wenig Platz `+4`).

Ein voller einzelner Tag verdrängt die Listen nicht: Jeder weitere Eintrag
desselben Tages zählt weniger als ein zusätzlicher Listentitel. Sehr lange
Kalendertitel enden nach vier Zeilen, auf kleinen und mittleren Widgets nach
ein bis zwei. Dort wird auch eine dringende erste Aufgabe eher gekürzt als
weggelassen.

Apples Größentabelle nennt neuere Bildschirme nicht, etwa das iPad Pro M4.
Sie verwenden jetzt die nächstkleinere gelistete Größe statt eines knappen
Pauschalwerts. Textbreiten und Zeilenhöhen bleiben Schätzungen mit Reserve,
weil Scriptable keine Textmessung anbietet. Die sichtbare Abnahme erfolgt
weiterhin auf dem Gerät.

### Scriptable V14 – freie Höhe vervollständigt zuerst die sichtbaren Tage

Anlass war die erste Sichtprüfung auf einem echten iPad: Unter den Listen blieb
Platz frei, während ein Tag Einträge verbarg und einen Titel abschnitt.

- Höhe, die die Listen nicht brauchen, geht an die Tage: zuerst vollständige
  Titel, dann weitere Einträge. Ein zusätzlicher Tag am rechten Rand
  soll keinen Eintrag kosten, für den unten noch Platz wäre.
- Der höchste Tag behält 2 pt Reserve. Ohne sie staucht iOS genau diesen Tag:
  Der Titel verliert eine Zeile, wird verkleinert und abgeschnitten. Flexible
  Abstände haben auf iOS eine nicht dokumentierte Mindestlänge und werden nur
  noch gezeichnet, wo sie sicher hineinpassen.
- Titel brechen auch nach einem Bindestrich zwischen Buchstaben um.
- Die Abrufzeit steht im letzten Listenkopf, der dafür breit genug ist.
- Einzeilige Listeneinträge haben ihre natürliche Breite.

Die Größen aus Apples Tabelle stimmen auf dem geprüften iPad Air: iPadOS
zeichnet auf 715,5 × 342 pt und verkleinert das Ergebnis auf 627,5 × 300 pt.

### Scriptable V15 – Blättern per Tipp

iOS-Widgets können nicht scrollen oder wischen, erlaubt sind nur Knöpfe und
Schalter. V15 blättert deshalb mit Pfeilen: `‹ ›` am Rand der Tagesleiste,
`▲ ▼` im Kopf von Aufgaben und Einkäufen. Pfeile erscheinen nur, wo es etwas zu
blättern gibt, und nur auf großen und extragroßen Widgets.

- Voraussetzung ist Scriptable ab 1.8 auf iOS/iPadOS 17 (`WidgetStack.setAction`,
  `args.widgetAction`). Fehlt die Funktion, bleibt die Darstellung wie in V14.
- Der Kalender beginnt heute, frühere Tage zeigt das Widget nicht. Listen enden
  nach den 50 Einträgen, die der Server höchstens überträgt.
- Jeder Pfeil enthält die vollständige Zielansicht. Ein Doppeltipp überspringt
  daher keine Seite. Im Schlüsselbund liegen je Widget-Größe nur Positionen und
  gekürzte Eintrags-IDs, keine Titel; zwei gleich große Widgets blättern gemeinsam.
- Zehn Minuten nach dem letzten Tipp und am nächsten Tag gilt wieder die erste
  Seite, sichtbar bei der nächsten Aktualisierung durch iOS.
- Jeder Tipp ruft die Daten neu ab. Titel werden weiterhin nicht zwischengespeichert.

Auf einem iPad hat der Haushalt bestätigt, dass die Pfeile reagieren.

### Scriptable V16 – Lange weiterblättern

Der Kalender endet nicht mehr nach 31 Tagen. Jede Seite ruft mit `from` ihr
eigenes Fenster von 31 Tagen ab dem ersten gezeigten Tag ab. Es bleibt bei einem
Abruf je Tipp; die erste Seite fragt unverändert ohne `from`. Schluss ist nach
3660 Tagen.

- Ab der dritten Seite führt `«` unter `‹` direkt zurück zu heute.
- Liegt eine Seite mehr als 300 Tage voraus, steht am Monat das Jahr.
- Der Server überträgt höchstens 50 Termine je Abruf. Ist diese Grenze erreicht,
  zeigt die Seite nur Tage vor dem Tag des letzten Termins, mindestens aber einen.
  Die nächste Seite fragt ab dort neu. So erscheint kein Tag fälschlich leer.
- Der nächste Termin wird nur auf der ersten Kalenderseite hervorgehoben.

### Zuständigkeit (Scriptable V12.7)

Aufgaben und Einkäufe zeigen den Namen des Zuständigen und dessen aktuell
gewählte persönliche Farbe. Unbesetzte Einträge bleiben im Widget unverändert und benötigen keinen zusätzlichen Platz.
Die Auswahl erfolgt in der Web-App über die Zuständigkeit am Eintrag;
„Übernehmen“ und „Freigeben“ bleiben erhalten. Nur aktive Mitglieder desselben
Haushalts können zugewiesen werden. Eintragsfarben und Fälligkeit bleiben
unabhängige Metadaten; die Widgets stellen bei zugewiesenen Einträgen die
Zuständigkeitsfarbe heraus. Alle Geräte-Clients fragen die optionale
`assignment=1`-Projektion an; bei einer definitiven Altserver-Ablehnung
(`400 invalid_query`) nutzen sie die bisherige Projektion weiter.
