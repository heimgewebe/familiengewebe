# Native Widgets

Ein gemeinsamer Gerätezugangsdienst für Android und iPad; keine neue
Datenautorität. Im Haushalt unter Gerätezugänge ausdrücklich Native Widgets
auswählen. Die beim Anlegen einmalig gezeigte HTTPS-URL, der Gerätebenutzer und
das Gerätepasswort gehören ausschließlich in die native App.

`GET /api/v1/widget/snapshot/` mit HTTP Basic Auth über vertrauenswürdiges HTTPS.
Das Credential bindet den Haushalt; kein Benutzer- oder Haushaltsparameter,
kein Sitzungs-Cookie-Fallback. Dieselbe begrenzte gemeinsame Projektion wie
die Webansicht: Termine, offene Aufgaben und Einkäufe, inklusive
Truncation-/Invaliditätskennzeichen. Unterstützte Abfrageparameter from
(ISO-Datum), days (1/7/31); standardmäßig die nächsten sieben Tage.
CalDAV-Zugangsdaten funktionieren hier nicht und Widget-Zugangsdaten
funktionieren nicht am DAV-Endpunkt. Beim Restore invalidiert der bestehende
Befehl beide Credential-Arten.

## Android

Tatsächlicher Glance-AppWidgetReceiver, Kotlin, Android 8+.
Einrichtung in der App, Platzierung über die Widget-Auswahl des Launchers.
30-minütige WorkManager-Aktualisierung (nicht garantiert; Android plant),
manuelle Aktualisierung und lokales Entfernen in der App. Darstellung mit
Abrufzeit, begrenzten Einträgen und Unvollständigkeitsanzeige. Kein
Zugriff auf persönliche Daten, keine Hintergrundschreiboperationen.
Kein Klartext-HTTP, keine automatischen Redirects mit Zugangsdaten.
Gerätezustand ausschließlich im App-Sandbox-noBackup-Verzeichnis;
nach Widerruf bzw. fehlgeschlagenem Abruf wird die Anzeige beim nächsten
Update geleert. Bereits gerenderte Launcher-Daten kann der Server nicht
sofort entfernen; das Abrufdatum bleibt sichtbar. Keine Garantie einer
exakten Ablaufzeit bei OS-Suspendierung.

Build aus mobile/android: JDK 17, Android SDK 35, Gradle 8.11.1:
`gradle --no-daemon :app:testDebugUnitTest :app:assembleDebug`.
CI stellt den Debug-APK als kurzlebiges Artefakt für Geräteproben bereit.
Der Debug-Build ist ausschließlich zur Geräteprobe bestimmt; echte
Signierung/Updatekontinuität und Installationsabnahme separat.
Keine produktiven Schlüssel im Repository oder im CI.

## iPad

WidgetKit-App und Erweiterung mit demselben Datenvertrag sind noch zu bauen
und auf dem echten iPad abzunehmen. Apple-Signierung ist eine unabhängige
Plattformvoraussetzung. PWA-Verknüpfungen ersetzen keine nativen Widgets.
