# Familienchat, Gesprächs-Widget und Butler

## Überblick

Familiengewebe integriert einen ruhigen, privaten **Familienchat** für den
Haushalt, ein zweites **eigenständiges Gesprächs-Widget** (Android, Scriptable
und natives iPadOS-WidgetKit) sowie einen einheitlichen **Butler**.

- **Menschlicher Chat unabhängig von KI:** Nachrichten, Fotos (über das
  bestehende `Document`-Modell mit `sandbox`-CSP) und optionale dezente
  Benachrichtigungen (`ChangeNotice`, Kategorie `chat`) funktionieren
  vollständig ohne laufende KI oder Heim-PC-Verbindung.
- **Keine neue Anmeldung:** Vorhandene Haushaltsmitgliedschaften und
  Widget-Gerätezugänge bleiben unverändert gültig.
- **Familienweber als einzige Fachschnittstelle:** Der Butler greift
  ausschließlich über `/api/v1/calendar-assistant/` und `/api/v1/butler/`
  mit dem persönlichen `personal_full`-Gerätezugang des anfragenden Mitglieds
  zu – ohne Datenbank-, Admin- oder Fremdrechte.

## Eigenständiges Gesprächs-Widget

Neben dem unveränderten Kalender-/Aufgaben-/Einkaufswidget gibt es ein
separat platzierbares Gesprächs-Widget auf allen Plattformen:

| Plattform | Quelle | Bestehendes Widget |
| --- | --- | --- |
| Android (Glance) | `ChatWidget` / `ChatWidgetReceiver` (Version 0.8.0) | `FamilyWidget` unverändert |
| iPad / iPhone (Scriptable) | `mobile/scriptable/familiengespraech.js` | `mobile/scriptable/familienkalender.js` unverändert |
| iPad (WidgetKit) | `FamilienChatWidget` im `FamilienWidgetBundle` | `FamilienWidget` (`Familiengewebe.SharedOverview`) unverändert |

- **Sichtbarkeit auf dem Startbildschirm:** Unter **Gerätezugänge → Meine Geräte**
  lässt sich je Widget-Zugang zwischen `Aus`, `Nur Anzahl und Absender`
  (Standard) und `Nachrichtenvorschau` wählen; zusätzlich gibt es auf dem
  Gerät selbst einen lokalen Schalter zum Ausblenden von Nachrichtentext.
- **Datenschutz:** `/api/v1/widget/chat/` liefert ausschließlich gemeinsame
  Haushaltsnachrichten – niemals private Butler-Antworten.
- **Zwei klare Einstiege:** „Gespräch öffnen“ (`/?section=chat`) und
  „Butler“ (`/?section=chat&butler=1`). Kein dauerhaft offenes Mikrofon.

## Butler, lokale ASR und Modellauswahl

Der Butler liest den Chat nicht automatisch mit. Eine einzelne Nachricht kann
über **Als Kontext** gezielt übergeben werden. Antworten erscheinen zunächst
privat beim anfragenden Mitglied und lassen sich bewusst per
**Mit Haushalt teilen** in den Chat übernehmen.

### Empirische Modellbewertung auf dem Heim-PC (31.12.2026)

Gemessen auf der lokalen RTX 4070 Ti SUPER (16 GiB VRAM, `OLLAMA_MAX_LOADED_MODELS=1`)
an synthetischen deutschen Haushaltsaufgaben (`think=false`):

| Route / Modell | Latenz (warm) | Bewertung | Einsatz |
| --- | --- | --- | --- |
| Deterministischer lokaler Intentpfad (NABU + Butler) | < 0,05 s | Exakt, keine Halluzinationen, gezielte Rückfrage bei fehlenden Pflichtfeldern | Klare Alltagswünsche (Termin, Aufgabe, Einkauf, Tagesplan) |
| `nabu-qwen38-q3-text-renderer35:20261124` (27B Q3) | 1,38–3,95 s (41 tok/s) | Beste lokale Planungs- und Deutschqualität; bereits aktives NABU-Modell (kein VRAM-Wechsel) | Primäres lokales Modell für offene Fragen & Planung |
| `nabu-qwen3-14b-q6:20261121` (14B Q6) | 0,87–1,25 s (51 tok/s) | Sehr schnell, sauberes Deutsch & JSON | Lokales Fallback-Modell |
| `gemma4:26b-a4b-it-qat` (25B MoE) | Kaltstart > 45 s Timeout | Zu groß für 14,9 GiB freies VRAM (Swapping beim Laden) | Nicht als Standard gewählt |
| `qwen3.5:9b` (9B Q4) | 0,48–0,95 s (96 tok/s) | Schnell, aber schwächere Alltagslogik | Nur letzter lokaler Fallback |
| Externe Text-Advice-Route (`heimgewebe_openai.py`) | – | Vertraglich strikt auf öffentliche Eingaben begrenzt | Niemals für private Familieninhalte oder Chat-Kontext |

Lokale Spracheingabe nutzt `heimgewebe/asr` (`asr_engine.py transcribe`) mit
privater temporärer Datei und sofortiger Löschung der Audiodaten nach
Transkription.

### Betrieb des Butler-Workers (Heim-PC)

Private Konfigurationsdatei mit Modus `0600` außerhalb von Git
(`~/.config/familiengewebe/butler.json`):

```json
{
  "members": [
    {
      "origin": "https://<privater-familiengewebe-host>",
      "login": "device-<32-hex>",
      "password": "<43-zeichen-personal_full-geheimnis>"
    }
  ]
}
```

Start über `python -m familiengewebe.butler` (oder `--once` für einen
einzelnen Abruf). Jedes teilnehmende Mitglied erhält einen eigenen,
separat widerrufbaren `personal_full`-Zugang.
