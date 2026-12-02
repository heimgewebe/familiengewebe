# Familiengewebe – souveräner Fachkern

## Architekturentscheidung (02.12.2026)

Die nachfolgende Entscheidung ersetzt die frühere Reuse-first-Pilotentscheidung:
Familiengewebe besitzt die eigene Datenautorität, Fachlogik, UI und API. Yuvomi
bleibt geprüfte Referenz und optionales Interoperabilitätsexperiment, keine
obligatorische Laufzeitabhängigkeit. Frühere Prototypen und Yuvomi-Proben bleiben
als eingefrorene Vergleichsbasis erhalten. Nicht mehr den alten HTTP-Prototyp
als Produktionskandidaten ausbauen.

Django 5.2 LTS (vorhandener Nixpkgs-Pin) für etablierte Authentifizierung,
Sitzungen, CSRF, ORM und Migrationen; eigener modularer Fachkern. SQLite für
lokale synthetische Entwicklung, explizite PostgreSQL-Konfiguration vorgesehen.
Keine weitere Laufzeitkomponente oder Cloud-API für die Kernfunktionen.
Serverseitige responsive Oberfläche zuerst; erst bei belegtem Bedarf komplexere
Clientarchitektur. Der initiale eigene Fachkern nutzt getrennte Event-, Task-
und ShoppingItem-Modelle mit Haushaltsmitgliedschaft, privaten/gemeinsamen
Einträgen und Versionsprüfung beim Abhaken. Widget-Snapshot nur gemeinsame,
begrenzte Daten. Kein zweiter verbindlicher Datenbestand.

## Phasen und Abnahme

| Phase | Ergebnis / Gate | Stand |
|---|---|---|
| 00 | Eigenständige Produktentscheidung, vorhandene Referenz bewahren | begonnen |
| 01 | Authentifizierter eigener Haushaltskern, Migrationen, Zugriffstests, lokale Recovery; vor Produktion PostgreSQL/TLS/Bruteforce-Schutz und externe Recovery | in Arbeit |
| 02 | Kalender inkl. Zeit, Serien, Ausnahmen, DST, ICS, editierbare Einträge | Ganztagsintervalle als erster Schnitt |
| 03 | Responsive Bedienung, PWA, bewusst begrenzter Offlinezugriff | Wochenansicht als erster Schnitt |
| 04 | Aufgaben, Einkauf, Verantwortung, Fristen, Verknüpfungen, zuverlässige Änderungen | Listen, Erstellen, Abhaken als erster Schnitt |
| 05 | NABU mit authentifiziertem HA-Kontext, eng begrenzten Fachoperationen, Sprach-E2E | offen |
| 06 | ICS/CalDAV-Interop, eine Schreibautorität je Kalender, Konfliktbehandlung | offen |
| 07 | Native Android/iPad-Widgets, Geräteabnahme, Apple-Build/Signierung | gemeinsamer versionierter Snapshot als Grundlage |
| 08 | Routinen, Betreuung, Mahlzeiten, bewusst freigegebenes Familienwissen | offen |
| 09 | Konflikte, freie Zeitfenster und begründete Vorschläge; deterministische Logik vor KI | offen |
| 10 | Privater unabhängiger Host, Monitoring, verschlüsselte externe Sicherung und Restore, produktive Abnahme | offen |

## Grenzen des aktuellen Schnitts

Die eigene UI und Snapshot-API verwenden Django-Sitzungen. Keine native
App-Authentifizierung, kein HA-Adapter, kein externer Zugriff, kein
produktiv zugelassenes Deployment. Ganztägige Kalenderintervalle haben
inklusiven Beginn und exklusives Ende; derzeit keine Uhrzeiten oder Serien.
Formular-POSTs nutzen PRG; das Abhaken ist revisionsgebunden, aber Erstellen
noch nicht idempotent. Keine Offline-Schreibwarteschlange. Freigabe und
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
