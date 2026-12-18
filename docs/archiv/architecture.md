# Architektur und Entwicklungsgrenzen

> Historische Referenz: Der [Masterplan für den eigenen Fachkern](../sovereign-plan.md) ersetzt die frühere Yuvomi-Pilotentscheidung. Keine obligatorische Laufzeitabhängigkeit.

## Ziel
Eine responsive gemeinsame Alltagsoberfläche; NABU ist eine alternative, sprachliche Eingabeschicht. Verbindliche Termine, Aufgaben und Listen liegen außerhalb des LLM-Gedächtnisses. Die Oberfläche bleibt auch ohne NABU nutzbar.

## Vorhandene Systeme
Die GitHub-Inventur vom 2. Dezember 2026 zeigt in NABU eine Home-Assistant-Custom-Component, native Assist-Grammatik, LLM-Werkzeuge und optionales Gesprächsgedächtnis. In Commonthing sind Konversationen und ein Entwicklungsaufgabenindex erkennbar, aber kein unmittelbar passendes Familienkalender-/Einkaufsmodul. Das ist keine erschöpfende Codeprüfung. Home Assistant kann perspektivisch Haushaltsaktionen ausführen; es wird nicht ohne Prüfung zum alleinigen Kalender- oder Identitätsdienst erklärt.

## Entscheidung
Der Prototyp ist eine synthetische Referenz, kein festgelegter Produktionsstack. Die [Reuse-first-Entscheidung](reuse-evaluation.md) ist für den weiteren Ausbau vorrangig.

- Erste vertikale Probe: Kalender auf Tagesebene, Aufgaben und Einkauf, HTTP/JSON, SQLite, einfache mobile Weboberfläche. Keine externe Bibliothek oder neue Infrastruktur.
- Explizite gemeinsame Sicht: Alle eingerichteten Demo-Mitglieder sehen alle Einträge. Keine privaten Daten im Prototyp. Die Identität wird aus serverseitig konfigurierten Zugangsdaten bestimmt, niemals aus Modelltext oder Sprechererkennung.
- NABU soll später dieselben fachlichen Befehle mit einem eng begrenzten, einem authentifizierten Menschen zugeordneten Zugriff ausführen. Unklare Änderungen erfragen, destruktive Änderungen bestätigen. Kein generischer Shell-, Home-Assistant-Admin- oder Grabowski-Zugriff. Das beiliegende Client-Modul ist nur ein lokaler Vertragsnachweis, keine aktive Integration.
- Kalender-Synchronisation erst nach Bestandsaufnahme tatsächlicher Kalenderdienste und Wahl genau einer Quellautorität je Kalender. Kein automatischer Import oder doppelter Schreibpfad.
- Produktionsbetrieb unabhängig vom ausgeschalteten Heim-PC anstreben; Standort, Authentifizierung, TLS, Backup/Restore, Berechtigungen und Offline-Konflikte vor Freigabe prüfen. Prototyp ausschließlich auf Loopback.

## Abnahmephasen
1. Synthetische vertikale Probe: UI, authentifizierte API, Persistenz über Restart, Validierung und Fehlerfälle. Noch kein persönlicher Einsatz.
2. Bestehende Kalenderdienste und Familienmitglied-Identität evaluieren; gemeinsame/private Trennung, echte Anmeldung, Rechteprüfung und wiederholbare Sicherung/Restore. Vor Datenimport produktive Grenzen abnehmen.
3. NABU-Adapter im NABU-Repo auf aktiver Assist-Schnittstelle implementieren; Benutzerkontext bewahren, Tools begrenzen; reale Sprachprobe mit synthetischen Daten.
4. Mobilen Nutzerweg und Betrieb unabhängig vom Heim-PC abnehmen. Danach erst Erinnerungen, Wiederholungen, Essensplanung und proaktive Hinweise.

## Nichtziele
Kein zweiter allgemeiner Assistent, kein eigener Maildienst, keine Bewertung von Familienmitgliedern, kein automatisches Absaugen privater Gespräche, kein öffentlicher Zugriff auf Haushaltsdaten. Öffentlich ist der Quellcode, nicht die Anwendung oder deren Zustand.
