# Reuse-first gate (2026-12-02)

> Historische Referenz: Der [Masterplan für den eigenen Fachkern](../sovereign-plan.md) ersetzt die frühere Yuvomi-Pilotentscheidung. Keine obligatorische Laufzeitabhängigkeit.

**Entscheidung:** Der lokale Prototyp bleibt eine kleine, synthetisch geprüfte Referenz für die NABU-Interaktion, keine Vorentscheidung für eine eigene Produktionsplattform. Vor Ausbau ist die Wiederverwendung einer bestehenden Anwendung anhand realer Funktion und Betriebsaufwand zu entscheiden.

## Kandidaten und Evidenz
- [Yuvomi v2.97.0](https://github.com/ulsklyc/yuvomi/releases/tag/v2.97.0), Release vom 30.11.2026, Git-Commit `a49a0be55edaf7eb356302b1fe6bc30a1526df55`, MIT. GitHub-API bestätigt aktive Entwicklung. Ein Container mit SQLite, PWA, Aufgaben, Kalender, Shopping, Synchronisation, Rollen und Sichtbarkeit, API/MCP. Bevorzugter **Testkandidat**, kein Produktionsentscheid.
- [Tribu v2026-11-24](https://github.com/itsDNNS/tribu/releases/tag/v2026-11-24), MIT: Kalender, Aufgaben, Einkauf, CalDAV/CardDAV, Home Assistant und gescopte API-Tokens; laut [README](https://github.com/itsDNNS/tribu) zusätzlich PostgreSQL und Valkey. Zweiter Kandidat, falls Yuvomi die Abnahme nicht erfüllt.
- [Home Assistant Kalender](https://www.home-assistant.io/integrations/calendar/), [To-do](https://www.home-assistant.io/integrations/todo/), [CalDAV](https://www.home-assistant.io/integrations/caldav/): minimaler Vergleichspfad; native Integrationen vorhanden. Gegenwärtiger NABU-Ausführungsort Heim-PC macht ihn nicht automatisch zur unabhängigen Haushaltsdatenautorität.

## Gelesener Yuvomi-Quellstand
- [scopes.js](https://github.com/ulsklyc/yuvomi/blob/a49a0be55edaf7eb356302b1fe6bc30a1526df55/server/scopes.js): getrennte Module calendar, tasks, shopping; write umfasst read. Null oder ungültig serialisierte Scopes fallen auf ungescopten rollenbasierten Zugriff zurück. Daher ausschließlich explizite nichtleere Scope-Liste, kein Admin-Token, Fehlerfälle prüfen.
- [API-Token-Routen](https://github.com/ulsklyc/yuvomi/blob/a49a0be55edaf7eb356302b1fe6bc30a1526df55/server/auth/routes/api-tokens.ts): subject_user_id, Token-Hash, Ablauf und Widerruf; [Auth-Guard](https://github.com/ulsklyc/yuvomi/blob/a49a0be55edaf7eb356302b1fe6bc30a1526df55/server/auth/require-auth.ts): gescopte Token von Auth-Routen ausgeschlossen.
- OpenAPI-Quellen für [tasks](https://github.com/ulsklyc/yuvomi/blob/a49a0be55edaf7eb356302b1fe6bc30a1526df55/server/openapi/paths/tasks.js), [shopping](https://github.com/ulsklyc/yuvomi/blob/a49a0be55edaf7eb356302b1fe6bc30a1526df55/server/openapi/paths/shopping.js), [calendar](https://github.com/ulsklyc/yuvomi/blob/a49a0be55edaf7eb356302b1fe6bc30a1526df55/server/openapi/paths/calendar.js) bieten spezifische Fachoperationen. Kein generischer MCP- oder REST-Passthrough für NABU. Der Sprachadapter muss Methoden und Parameter unabhängig begrenzen.
- [Compose](https://github.com/ulsklyc/yuvomi/blob/a49a0be55edaf7eb356302b1fe6bc30a1526df55/docker-compose.yml) bindet standardmäßig 0.0.0.0 und nutzt latest. Nicht übernehmen. [Release-Workflow](https://github.com/ulsklyc/yuvomi/blob/a49a0be55edaf7eb356302b1fe6bc30a1526df55/.github/workflows/docker-publish.yml) publiziert SemVer-Tags und signiert Image-Digests mit Cosign; unabhängige Verifikation des Images steht aus.

## Risiken
Die [öffentlichen Advisories](https://github.com/ulsklyc/yuvomi/security/advisories) enthalten konkrete historische Autorisierungsprobleme, darunter GHSA-xc9v-2hqc-3369 (private Aufgaben in Suche, Fix 2.90.0), GHSA-c596-x46w-6gcp (Gerätecredential/Kontoübernahme, Fix 2.89.1), GHSA-r3q8-gh3w-5qvw (Zeilensichtbarkeit, Fix 2.72.0), GHSA-g4f2-x2jf-4mwx (Token-Scopes in Suche/Dashboard, Fix 2.65.2). Diese Fix-Versionen liegen vor 2.97.0; das beweist keine Fehlerfreiheit des Releases. Die Sicherheitsgrenzen sind mit synthetischen Konten zu prüfen. Dokumente, Gesundheit, Finanzen, Belohnungssystem und unbenötigte Module bleiben aus. Keine privaten Daten oder produktiven Integrationscredentials im Pilot.

## Konkrete nächste Probe
1. Festes Release-Image per Digest und vorhandener Signatur verifizieren (Workflow-Identität am Release-Tag). Podman ist auf Heim-PC vorhanden; Skopeo und Cosign sind nicht im PATH (Grabowski-Task cf567a4f8bc54b8fb69d963a). Keine Installation in aktiver NixOS-Generation und kein ungeprüfter Fremdcode-Lauf. Vorhandene oder temporäre verifizierte Werkzeuge nutzen.
2. Isolierter rootless Test ohne Hostdaten, echte Konten, Netzfreigabe oder Produktionsdienste. Synthetische Nutzer A/B; gemeinsame und private Termine/Aufgaben anlegen; Einkauf und Kalender-/Aufgaben-API über personenbezogene beschränkte Credentials.
3. Negativfälle: keine Auth-, Gesundheits-, Budget-, Dokument-, Such- oder Dashboard-Rechte; B darf private Daten A weder lesen noch mutieren; abgelaufene/widerrufene Tokens verweigert; Scope-Downgrade/Fehler fail-closed in eigener Adapterschicht. Schreibaktionen nur exakt ausgewählte Ziele; keine automatisch erzeugten Wiederholungen bei unklarem Ergebnis.
4. Mobilen Nutzerweg und Restart/Backup-Restore real testen, Aufwände vergleichen. Falls ausreichend: Familiengewebe wird Integrations- und Betriebsrepo für den ausgewählten Upstream plus NABU-Anbindung. Kein zweiter Fachdatenbestand und kein Fork ohne belegten Bedarf. Andernfalls nächster Kandidat oder bewusst kleiner eigener Dienst.
5. Erst nach dieser Entscheidung NABU produktiv anbinden. Reale authentifizierte Identität muss erhalten bleiben; Sprecherzuordnung allein reicht nicht. Keine globale Familien-Admin-Berechtigung. Verfügbarkeit unabhängig vom Heim-PC, private Erreichbarkeit, Recovery und produktiver E2E-Nachweis vor persönlicher Nutzung.

## Ergebnisstand
Eigener lokaler Referenzprototyp: 6 HTTP-Tests, isolierter Chrome-Nutzerweg und CI für Python 3.11/3.13 erfolgreich auf Commit 04bff81e3fbacb5881cd52a337728bb5e030a749. Upstream-Anwendungsprobe und Signaturprüfung noch nicht durchgeführt. Keine Produktionsentscheidung und kein Deployment.

## Aktualisierung: isolierte Abnahme

Signatur, API-Berechtigungsprobe und verschlüsselte Wiederherstellung auf frischer Instanz bestanden. Siehe [versionsgebundene Evidenz und Reproduktion](yuvomi-acceptance.md). Der verbleibende Gate betrifft die mobile Nutzung, den begrenzten NABU-Adapter und den privaten produktiven Betrieb.
