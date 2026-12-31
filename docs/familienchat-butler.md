# Familienchat, Gesprächs-Widget und Butler

## Überblick

Familiengewebe integriert einen ruhigen, privaten **Familienchat** für den
Haushalt, ein zweites **eigenständiges Gesprächs-Widget** (Android, Scriptable
und natives iPadOS-WidgetKit) sowie einen einheitlichen **Butler**.

- **Menschlicher Chat unabhängig von KI:** Nachrichten, Fotos (über das
  bestehende `Document`-Modell mit `sandbox`-CSP) und optionale dezente
  Benachrichtigungen (`notify_chat`, standardmäßig **aus**, gebündelt über
  `ChangeNotice` ohne Nachrichtentext) funktionieren ohne KI oder Heim-PC.
- **Keine neue Anmeldung:** Vorhandene Haushaltsmitgliedschaften und
  Widget-Gerätezugänge bleiben unverändert gültig.
- **Stabile Request-IDs & Entwürfe:** Nachrichten und Butler-Anfragen tragen
  eine clientseitige UUID (`request_id`). Ungesendete Entwürfe samt
  `request_id` überleben Reload und fehlgeschlagene Zustellung; erneutes
  Senden erzeugt keine Duplikate (bei abweichendem Inhalt folgt `409`).
- **Monotoner Lesestatus ohne GET-Schreibwirkung:** `GET`-Abrufe verändern
  keinen Lesestatus. Erst nach tatsächlicher sichtbarer Anzeige im aktiven
  Tab meldet `POST /h/<id>/chat/read/` monoton bis zur zuletzt angezeigten
  Nachricht.

## Eigenständiges Gesprächs-Widget

Neben dem unveränderten Kalender-/Aufgaben-/Einkaufswidget gibt es ein
separat platzierbares Gesprächs-Widget auf allen Plattformen:

| Plattform | Quelle | Bestehendes Widget |
| --- | --- | --- |
| Android (Glance) | `ChatWidget` / `ChatWidgetReceiver` (Version 0.8.0) | `FamilyWidget` unverändert |
| iPad / iPhone (Scriptable) | `mobile/scriptable/familiengespraech.js` | `mobile/scriptable/familienkalender.js` unverändert |
| iPad (WidgetKit) | `FamilienChatWidget` im `FamilienWidgetBundle` | `FamilienWidget` (`Familiengewebe.SharedOverview`) unverändert |

- **Ausdrückliche Freischaltung je Widget-Kennung:** Ohne Freischaltung
  liefert `/api/v1/widget/chat/` `403 chat_not_enabled` ohne Chat-Payload.
  Unter **Gerätezugänge → Meine Geräte** kann der Inhaber je vorhandenem
  Widget-Zugang (ohne Neueinrichtung) freischalten:
  - `Nur Anzahl und Zeitpunkt` (`count_only`, ohne Absender oder Text)
  - `Anzahl, Zeitpunkt und Absender` (`sender`, ohne Nachrichtentext)
  - `Nachrichtenvorschau` (`preview`, ausschließlich gemeinsame Nachrichten)
- **Ehrliche Fehler- und Veraltungsanzeige:** Fehler, fehlende Freischaltung,
  Widerruf (`401`) und veraltete Daten werden als klarer Status angezeigt,
  niemals als `0 ungelesen`.
- **Zwei klare Einstiege:** „Gespräch öffnen“ (`/?section=chat`) und
  „Butler“ (`/?section=chat&butler=1`). Kein dauerhaft offenes Mikrofon.

## Butler, Berechtigungen, lokale ASR und Modellauswahl

- **Gesonderte Butler-Freigabe (`ButlerDeviceGrant`):** Alte und neue
  `personal_full`-Zugänge erhalten **nicht** automatisch Zugriff auf private
  Butler-Anfragen oder Sprachaufnahmen (`/api/v1/butler/*` liefert ohne
  Freigabe `403 butler_not_enabled`). Unter **Gerätezugänge → Meine Geräte**
  lässt sich der Butler-Zugriff gezielt pro `personal_full`-Zugang erteilen
  und jederzeit wieder entziehen.
- **Deterministische Operations-IDs & Statusprüfung vor dem Schreiben:**
  Jede Familienweber-Schreiboperation bindet ihre `operation_id` deterministisch
  (UUIDv5) an `(ButlerTurn.id, kind, action, Ziel)`. Unmittelbar vor jedem
  Schreiben prüft der Butler per `GET /api/v1/butler/turns/<id>/` den
  aktuellen Turn- und Bestätigungsstatus sowie das vorhandene Receipt. Ein
  zwischenzeitlicher Abbruch verhindert die Ausführung zuverlässig; ein
  Zustellungsverlust der Antwort führt bei erneutem Lauf nicht zu doppelten
  Einträgen.
- **Lokal zuerst – keine Negativ-Wortliste:** Der Butler verarbeitet Anfragen
  standardmäßig lokal (deterministischer Alltags-Intentpfad, gezielte
  Rückfrage, lokales Ollama `nabu-qwen38-q3-text-renderer35:20261124` mit
  Fallback `nabu-qwen3-14b-q6:20261121`). Eine externe öffentliche Route
  (`heimgewebe_openai.py`) wird niemals per Wortliste freigegeben, sondern
  ausschließlich bei expliziter Einzelanfrage-Freigabe ohne Chat-Kontext,
  ohne Spracheingabe und bei konfigurierter Betreiberfreigabe mit minimierter
  Einzelfrage. Keine zusätzliche Budgetverwaltung.

## Dauerhafter NixOS-Betrieb (kein manueller Python-Endlosprozess)

Das Flake stellt das eigenständige Paket `.#family-butler` bereit; die
gehärtete systemd-User-Unit liegt unter `deploy/familiengewebe-butler.service`.
Sie wiederverwendet vorhandene `0600`-Familienweber-Zugangsdateien über
`config_file`, das installierte `heimgewebe/asr` und das laufende Ollama:

```json
{
  "members": [
    {
      "config_file": "~/.config/familiengewebe/mcp-personal.json",
      "allow_public_fallback": false
    }
  ]
}
```

Installation nach Integration auf `main`:

```sh
nix profile add 'github:heimgewebe/familiengewebe/main#family-butler'
install -m 0644 deploy/familiengewebe-butler.service ~/.config/systemd/user/
systemd-analyze --user verify ~/.config/systemd/user/familiengewebe-butler.service
systemctl --user daemon-reload
systemctl --user enable --now familiengewebe-butler.service
```
