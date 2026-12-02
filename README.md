# Familiengewebe

Gemeinsame Familienorganisation mit Kalender, Aufgaben, Einkaufslisten und NABU-Sprachassistenz.

**Stand:** lokaler, authentifizierter Funktionsprototyp für einen gemeinsamen Haushalt. Kein produktiver Mehrbenutzerbetrieb, keine privaten Bereiche, kein Kalender-Sync und keine aktive NABU-Anbindung. Keine realen Familiendaten in Git.

## Lokal ausprobieren

Python 3.11+; keine Drittanbieterpakete. Nur Loopback, kein Reverse Proxy.

```sh
export FAMILIENGEWEBE_TOKENS="$(python3 -c 'import json,secrets; print(json.dumps({"demo":secrets.token_urlsafe(32)}))')"
export FAMILIENGEWEBE_DB="$(mktemp -d)/family.sqlite3"
python3 -m familiengewebe
```

Im Browser http://127.0.0.1:8765 öffnen. Den Wert des Demo-Tokens aus der Umgebungsvariable ausschließlich lokal in das Anmeldefeld eingeben. Nicht in Git, Chat oder Logs kopieren. Für die Demo nur synthetische Daten verwenden.

```sh
python3 -m unittest discover -s tests -v
```

Siehe [Architektur](docs/architecture.md), [API](docs/api.md) und [Reuse-first-Entscheidung](docs/reuse-evaluation.md). Vor Ausbau des Prototyps wird die Wiederverwendung bestehender Anwendungen geprüft.

Optionale echte Browserprobe (Chrome/Chromium und Node.js 22+, nur synthetische Daten):

```sh
python3 -m tests.browser_smoke
```

**Wiederverwendung:** [Yuvomi-Abnahme](docs/yuvomi-acceptance.md) dokumentiert erfolgreiche isolierte API-, Berechtigungs- und Recovery-Tests. Der eigene Prototyp bleibt vorerst Referenz; keine konkurrierende produktive Datenbank.

[NABU-Adaptervertrag](docs/nabu-adapter.md): begrenzter Referenzclient, noch nicht in Home Assistant installiert.
