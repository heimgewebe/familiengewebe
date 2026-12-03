# Installierbare PWA und bewusst begrenzter Offline-Modus

Die vorhandene Webanwendung kann unter ihrem privaten vertrauenswürdigen
HTTPS-Hostname als Startbildschirm-App eingerichtet werden. Manifest,
192/512-Pixel-Icons, eigene Offline-Seite und Service Worker werden vom
bestehenden Server bereitgestellt. Kein weiterer Dienst.

**Explizite Freigabe:** In der Haushaltsansicht auf „Gemeinsame Daten offline
speichern“ klicken. Es wird jeweils eine Lesekopie des zuletzt ausgewählten Haushalts gehalten.
Nur gemeinsame Termine der nächsten sieben Tage, offene
gemeinsame Aufgaben und Einkäufe werden als begrenzte Lesekopie gespeichert.
Keine privaten Einträge, Zugangsdaten, Sitzungs-Cookies, ICS-Dateien, Formulare
oder authentifizierten HTML-Seiten im Offline-Cache. Der CacheStorage enthält
nur statische unpersonalisierte Hüllendateien; das explizit freigegebene
minimal projizierte Datenabbild liegt im Browser-Origin-Speicher.

Bei fehlender Verbindung öffnen Startseite und Haushaltsübersicht eine
separate Offline-Ansicht. Auch ohne gespeichertes Abbild ist die Hülle
verfügbar; sie erfindet keine Daten. Der Stand, Zeitraum und ein mögliches
Unvollständigkeitskennzeichen bleiben sichtbar. Höchstens 24 Stunden seit
erfolgreichem Abruf; bei Uhr-Rücksprung wird die Kopie verworfen. Ein
Wiederverbindungsversuch prüft die bestehende Sitzungsbindung und
Mitgliedschaft; eine abgewiesene Berechtigung leert die Kopie.
Keine stillschweigende Verlängerung bei Netzwerkfehlern.

Die Sitzungsbindung ist ein nicht authentifizierender HMAC der bestehenden
Django-Sitzungsidentität, kein neues Schlüsselmaterial. Ein Sitzungswechsel
oder lokaler Löschvorgang ändert die lokale Epoche; verspätete Abrufe werden
nicht als gültiges Abbild angezeigt. Abmeldung löscht die lokale Kopie
vor dem POST und veranlasst browserseitiges Clear-Site-Data für Storage.
Die Online-Seite wird niemals als Offline-Kopie gespeichert.

**Grenze:** Der Browser-Origin-Speicher ist kein eigener verschlüsselter
Tresor. Auf gemeinsam genutzten oder fremden Geräten nicht aktivieren.
Offline kann der Server die lokale Lesekopie nicht sofort widerrufen;
die Anzeige nennt den Abrufzeitpunkt. Browser-/OS-Suspendierung,
Speicherverdrängung, lokale Uhr oder externe Gerätebackups sind nicht
vollständig kontrollierbar. Ein Neuaufruf prüft Gültigkeit und Sitzung
vor Anzeige bei vorhandener Verbindung. Kein Offline-Schreiben oder
automatisches Konflikt-Replay in diesem Schnitt. Native Widgets bleiben
separat; die PWA ersetzt sie nicht.

## Abnahme

`nix develop --command python -m tests.planner_browser_probe --with-import --with-offline`
mit Chrome/Chromium und Node mit WebSocket-Unterstützung auf PATH.
Die Probe nutzt einen temporären Browser, synthetische Daten und eine
Loopback-Anwendung, also keine echten Konten oder Servermutation.
Die konkrete iPadOS-/Android-Installationsabnahme und produktive HTTPS-Freigabe
bleiben separat.
