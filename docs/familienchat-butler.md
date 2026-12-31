# Familienchat, Gesprächs-Widget und Butler

## Überblick & Architektur

Familiengewebe integriert einen privaten **Familienchat** für den Haushalt, ein
zweites **eigenständiges Gesprächs-Widget** (Android Glance, Scriptable und
natives iPadOS-WidgetKit) sowie einen einheitlichen **Butler**.

- **Menschlicher Chat unabhängig von KI:** Nachrichten, isolierte Chat-Fotokopien
  (`Document.chat_copy=True` mit neutralem Dateinamen `foto.<ext>` und
  `sandbox`-CSP, ohne bestehende private Unterlagen oder deren Metadaten zu
  berühren) sowie optionale dezente Benachrichtigungen (`notify_chat`,
  standardmäßig **aus**, gebündelt über `ChangeNotice` ohne Nachrichtentext)
  funktionieren vollständig ohne KI oder Heim-PC.
- **Keine neue Anmeldung:** Vorhandene Haushaltsmitgliedschaften und
  Widget-Gerätezugänge bleiben unverändert gültig.
- **Mitgliedsgebundene Entwürfe & stabile Request-IDs:** Nachrichten und
  Butler-Anfragen tragen eine clientseitige UUID (`request_id`) sowie bei
  Butler-Anfragen einen Payload-Digest (`payload_sha256` inklusive Audio-SHA-256).
  Unveränderte Wiederholungen sind idempotent; inhaltliche Änderungen nach einem
  Sendeversuch vergeben automatisch eine neue `request_id`. Login-Weiterleitungen
  (HTML statt JSON) löschen niemals den Entwurf oder eine Aufnahme.
- **Haushaltsgeordnete Zeitstempel & sichtbarkeitsgebundener Lesestatus:**
  `GET`-Abrufe und eigenes Senden verändern keinen Lesestatus. Nachrichten
  erhalten ihren Zeitstempel monoton unter Haushaltssperre; erst nach
  tatsächlicher sichtbarer Darstellung im Viewport meldet
  `POST /h/<id>/chat/read/` monoton bis zur zuletzt sichtbaren Nachricht.

## Wiederverwendung von NABU, ASR und Familienweber

Da der produktive Familiengewebe-Container auf `commonserver` in einem
isolierten `internal: true`-Netzwerk ohne ausgehende Internet-/Tailnet-Verbindung
und ohne GPU läuft, übernimmt der schlanke HTTPS-Adapter `family-butler` auf
dem `heim-pc` ausschließlich die Brücke zu den bestehenden lokalen
Heimgewebe-Diensten – ohne eigene Fachdatenbank und ohne zweiten Modellpfad:

1. **Einzige Fachautorität (`Familienweber`):** Alle Kalender-, Aufgaben- und
   Einkaufsoperationen laufen über `/api/v1/calendar-assistant/` mit den
   bestehenden Berechtigungs-, Revisions- und `CreationReceipt`-Garantien.
2. **Ein-Modell-Vertrag (analog `nabu`):** Es wird ausschließlich das
   vorhandene lokale NABU-Einzelmodell `nabu-qwen38-q3-text-renderer35:20261124`
   (`keep_alive: "600s"`) an `heimgewebe-assist-ollama.service` angesprochen –
   kein zweites Resident-Modell, kein Router-LLM, keine VRAM-Verdrängung auf
   der 16-GB-GPU.
3. **Gemeinsame deterministische Schreibwächter:** Verneinungen, Fragen,
   hypothetische Formulierungen, mehrdeutige relative Wochentage und
   mehrteilige Wünsche lösen weder im Butler noch in NABU Schreiboperationen
   aus. Rückfragen sind an Mitglied, Turn und eine kurze Frist (5 Minuten im
   Butler, 60 Sekunden im NABU-Sprachdialog) gebunden; alte unvollendete
   Aufträge laufen nach 15 Minuten sicher ab.
4. **Atomare Kopplung von Abbruch und Schreibwirkung:** Vor dem ersten
   Schreibeffekt wird der kanonische Payload samt Ziel-ID, Revision und
   deterministischer UUIDv5-`operation_id` serverseitig an den `ButlerTurn`
   gebunden (`/api/v1/butler/turns/<id>/bind/`). Der eigentliche Schreibaufruf
   übergibt `X-Familiengewebe-Butler-Turn` und sperrt den `ButlerTurn` in
   derselben PostgreSQL-Transaktion (`SELECT … FOR UPDATE`), setzt ihn atomar
   mit dem `CreationReceipt` auf `executing` und lehnt bereits abgebrochene
   oder abgelaufene Aufträge vor jeder Änderung mit `409` ab.

## Eigenständiges Gesprächs-Widget

Neben dem unveränderten Kalender-/Aufgaben-/Einkaufswidget gibt es ein separat
platzierbares Gesprächs-Widget auf allen Plattformen:

| Plattform | Quelle | Bestehendes Widget |
| --- | --- | --- |
| Android (Glance) | `ChatWidget` / `ChatWidgetReceiver` (Version 0.8.0) | `FamilyWidget` unverändert |
| iPad / iPhone (Scriptable) | `mobile/scriptable/familiengespraech.js` | `mobile/scriptable/familienkalender.js` unverändert |
| iPad (WidgetKit) | `FamilienChatWidget` im `FamilienWidgetBundle` | `FamilienWidget` (`Familiengewebe.SharedOverview`) unverändert |

- **Ausdrückliche Freischaltung je Widget-Kennung:** Ohne Freischaltung liefert
  `/api/v1/widget/chat/` `403 chat_not_enabled`. Standard nach Freischaltung:
  `count_only` (nur Anzahl + Zeitpunkt, ohne Absender/Text); `sender` und
  `preview` pro Gerät optional. Fehler, fehlende Freischaltung, Widerruf und
  veraltete Daten erscheinen nie als `0 ungelesen`.
- **Plattformehrliche Tap-Ziele:** Ab mittlerer Widget-Größe (`medium`, `large`,
  `extraLarge`) sowie auf allen Android-Größen stehen beide Einstiege
  („Gespräch öffnen“ und „Butler“) direkt bereit. Auf iOS `systemSmall` (wo
  iOS systemweit nur ein einziges Tap-Ziel zulässt) zeigt das Widget ehrlich
  nur die eine aktive Aktion (in Scriptable optional per Widget-Parameter
  `butler` direkt auf den Butler umschaltbar).

## Getrennte Zugangsdaten & dauerhafter NixOS-Betrieb

**Wichtig (Rechtetrennung):** Für den Butler unter **Gerätezugänge → Meine
Geräte** einen **eigenen** `personal_full`-Gerätezugang (z. B. „Heim-PC Butler“)
anlegen und **nur für diesen** den Schalter *Butler-Zugriff*
(`ButlerDeviceGrant`) aktivieren. Der reguläre Familienweber-/MCP-Zugang
(`mcp-personal.json`) behält `ButlerDeviceGrant` deaktiviert und kann dadurch
weder private Butler-Anfragen noch Sprachaufnahmen lesen:

```json
{
  "members": [
    {
      "config_file": "~/.config/familiengewebe/butler-personal.json",
      "allow_public_fallback": false
    }
  ]
}
```

Beim Server-Rollout ist `deploy/family-briefing.py` gemeinsam mit dem
App-Image auszurollen, damit der Push-Sender alle vier Änderungskategorien
(`events`, `tasks`, `shopping`, `chat`) akzeptiert und quittiert.

Aktivierung der systemd-User-Unit nach Merge auf `main`:

```sh
nix profile add 'github:heimgewebe/familiengewebe/main#family-butler'
install -m 0644 deploy/familiengewebe-butler.service ~/.config/systemd/user/
systemd-analyze --user verify ~/.config/systemd/user/familiengewebe-butler.service
systemctl --user daemon-reload
systemctl --user enable --now familiengewebe-butler.service
```
