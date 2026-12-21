# Installierbare PWA und begrenzte Offline-Synchronisation

Die vorhandene Webanwendung kann unter ihrem privaten vertrauenswürdigen
HTTPS-Hostname als Startbildschirm-App eingerichtet werden. Manifest,
192/512-Pixel-Icons, eigene Offline-Seite und Service Worker werden vom
bestehenden Server bereitgestellt. Kein weiterer Dienst.

**Explizite Freigabe:** Im Haushalt über „Einstellungen“ zu „Offline auf diesem Gerät“ wechseln
und auf „Gemeinsame Daten offline speichern“ klicken. Es wird jeweils eine Lesekopie des zuletzt ausgewählten Haushalts gehalten.
Nur gemeinsame Termine der nächsten sieben Tage, offene
gemeinsame Aufgaben und Einkäufe werden als begrenzte Lesekopie gespeichert.
Keine privaten Einträge, Zugangsdaten, Sitzungs-Cookies, ICS-Dateien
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
vor Anzeige bei vorhandener Verbindung. Native Widgets bleiben separat;
die PWA ersetzt sie nicht.

## Offline-Änderungen

In der Offline-Ansicht zusätzlich „Offline-Bearbeitung aktivieren“ wählen.
Unterstützt: gemeinsame Aufgaben und Einkäufe anlegen/erledigen, gemeinsame
Ganztagstermine anlegen und den Titel eigener gemeinsamer Terminserien ändern.
Bei Ganztagsterminen ist das angezeigte Enddatum einschließlich; ein leeres
Enddatum steht für einen einzelnen Tag.
Weitere Änderungen (z. B. Serienstruktur, Uhrzeiten, Löschen, private Einträge)
bleiben online. Die lokalen Daten enthalten dafür minimale gemeinsame
Ziel-IDs, Revisionen und einen Eigentümer-Bearbeitungshinweis; die Queue
behält bei Änderungen den bereits gemeinsam sichtbaren Titel für den Abgleich.
Keine
zusätzlichen Identitäten oder Authentifizierungsdaten. Die Widget-Projektion
bleibt unverändert.

Die Queue ist an Sitzung, Haushalt, lokale Epoche und die ursprüngliche
24-Stunden-Frist gebunden (50 Operationen, maximal 64 KiB). Web Locks
serialisieren lokale Änderungen und Wiedergabe über Tabs; ohne Web Locks
bleibt die Lesekopie nutzbar. Andere Haushalte überschreiben keine gültige
Queue mit ausstehenden Operationen. Die Queue ist kein Backup: nach Ablauf,
Abmeldung, lokalem Löschen oder abgewiesener Sitzungs-/Mitgliedschaftsprüfung
werden Änderungen verworfen; bereits autorisiert abgesendete HTTP-Anfragen
können nicht zurückgerufen werden. Der Server bestätigt jede Operations-ID
atomar mit der Änderung; erneute Übermittlung nach verlorener Antwort ist
idempotent. Veraltete Revisionen, nicht mehr freigegebene Ziele und ungültige
Operationen erscheinen als zu klärende Einträge, niemals als automatische
Überschreibung. Die Queue zeigt Aktion, Titel und ihre tatsächliche feste
Ablaufzeit (Berlin), auch nach Aktualisierung des Snapshots. Bei Konflikten zeigt ein
erfolgreicher Abruf den aktuellen gemeinsamen Stand. Erledigen oder
Umbenennen kann man gezielt erneut bestätigen. Die neue Operation prüft die
angezeigte Revision und behält die ursprüngliche Ablauffrist. Eine weitere
Änderung führt wieder zum Konflikt. Ohne aktuellen bearbeitbaren Eintrag
bleibt nur Verwerfen oder die Prüfung in der Online-Ansicht. Ein temporärer Netz-/Serverfehler
behält ausstehende Einträge bis zur Frist. Die erneute Verbindung oder
„Verbindung prüfen“ startet die Wiedergabe mit frischem CSRF-Token aus der
bestehenden Sitzung; kein Token wird in der Queue gespeichert.

## Abnahme

`nix develop --command python -m tests.planner_browser_probe --with-import --with-offline`
mit Chrome/Chromium und Node mit WebSocket-Unterstützung auf PATH.
Die Probe nutzt einen temporären Browser, synthetische Daten und eine
Loopback-Anwendung, also keine echten Konten oder Servermutation.
Die konkrete iPadOS-/Android-Installationsabnahme und produktive HTTPS-Freigabe
bleiben separat.
