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
3. **Gemeinsamer typisierter Vorschlagsvertrag:** Freie Sprache wird vom
   lokalen Modell in genau einen unverbindlichen Werkzeugvorschlag übersetzt.
   Der vorhandene Familienweber prüft Aktion, Datentypen, Sichtbarkeit,
   Ziel und Revision. Jeder Schreibvorschlag aus freier Sprache benötigt eine
   getrennte Benutzerbestätigung; keine direkt schreibende Sprachgrammatik.
   Rückfragen sind an Mitglied, Turn und eine kurze Frist (5 Minuten im
   Butler, 60 Sekunden im NABU-Sprachdialog) gebunden; alte unvollendete
   Aufträge laufen nach 15 Minuten ab (Anfrage ab Erstellung, unbestätigter
   Vorschlag ab Bereitstellung, bestätigte Ausführung ab Bestätigung). Eine
   lesende Web-Statusabfrage zeigt ausschließlich den gespeicherten Zustand
   und kennzeichnet eine erreichte Frist getrennt; sie greift nicht in den
   Datenbestand ein. Veraltete Bestätigungen und Worker-Ergebnisse werden
   unter derselben Turn-Sperre endgültig abgewiesen. Bereits gespeicherte
   `executing`-Wirkungen bleiben unabhängig von ihrem Alter abgleichbar.
4. **Atomare Kopplung von Abbruch und Schreibwirkung:** Vor dem ersten
   Schreibeffekt wird der kanonische Payload samt Ziel-ID, Revision und
   deterministischer UUIDv5-`operation_id` serverseitig an den `ButlerTurn`
   gebunden (`/api/v1/butler/turns/<id>/bind/`). Der eigentliche Schreibaufruf
   übergibt `X-Familiengewebe-Butler-Turn` und sperrt den `ButlerTurn` in
   derselben PostgreSQL-Transaktion (`SELECT … FOR UPDATE`), setzt ihn atomar
   mit dem `CreationReceipt` auf `executing` und lehnt bereits abgebrochene
   oder abgelaufene Aufträge vor jeder Änderung mit `409` ab.

## Architekturentscheidung: weniger Sprachlogik, ein fachlicher Schreibpfad (31.12.2026)

Die bisherigen zwei natürlichsprachlichen Grammatiken in Butler und NABU
sind keine geeignete dauerhafte Sicherheitsgrenze und werden durch das
vorhandene lokale Modell und den gemeinsamen fachlichen Vertrag ersetzt. Einzelne korrekt erkannte
Negationen beweisen keine allgemeine semantische Robustheit.

**Ziel:** Familienweber bleibt der gemeinsame fachliche Aktionskern für
Kalender, Aufgaben und Einkäufe. Butler bleibt ein schlanker lokaler
Gesprächszugang; NABU, ChatGPT/Dot und weitere Assistenten sind alternative
Oberflächen, keine eigenen Daten- oder Schreibautoritäten.

- Strukturierte, bereits eindeutige UI-/MCP-Aktionen gehen ohne Sprachmodell in
  die bestehenden authentisierten Aktionen.
- Freie Sprache wird vom vorhandenen lokalen Qwen-Einzelmodell in einen
  typisierten, unverbindlichen Vorschlag übersetzt (lesen, schreiben, rückfragen,
  keine Aktion). Keine zweite selbstgebaute natürliche Sprachgrammatik.
- Der Modellvorschlag erhält keine eigenständige Schreibberechtigung. Der
  bestehende Familienweber/Server prüft Schema, Mitglied, zulässige Aktion,
  Sichtbarkeit, Ziel, Datum und Revision. Ein Schreibvorschlag aus freier
  Sprache ist zunächst sichtbar und wird über die vorhandene Bestätigung
  serverseitig unveränderlich an den Turn gebunden. Explizite strukturierte
  Benutzeraktionen bleiben direkt. Keine zusätzliche Queue oder Datenbank.
- Rückfragen, Abbruch, verlorene HTTP-Antworten und Wiederaufnahme behalten
  genau einen Entwurf bzw. eine Operations-ID. Der Agent meldet nur belegte
  Änderungen als erfolgt.
- Keine Modell- oder Prompt-internen Zusicherungen als Sicherheitsnachweis.
  Unbekannte oder nicht qualifizierte Vorschläge werden nicht ausgeführt.
  Familiengespräch, native Widgets und direkte Familienweber-Funktionen
  funktionieren weiterhin unabhängig vom Modell.

**Erste konkrete Modellprobe (nur künstliche Daten, keine Werkzeugausführung):**
Lokales Modell `nabu-qwen38-q3-text-renderer35:20261124`, Digest
`b6568abff17dd9045931cc29ca50fce45ab372ab55656961b0bd328b6068ba72`;
Ollama strukturierte JSON-Ausgabe, `think=false`, 4096 Kontext, Temperatur
0. Testdatum 2027-01-01. Neun von zehn vorher definierten Fällen bestanden:
Verneinungen, hypothetische Aussage, Notiz, zusammengesetzter Auftrag,
konkreter privater Termin, gemeinsamer Einkauf und reine Suche wurden
richtig eingeordnet. Bei „gemeinsamen privaten Termin“ schlug das Modell
fälschlich eine private Erstellung vor statt einer Rückfrage. Erster Aufruf
13,56 s (10,9 s Laden), folgende 1,91–2,90 s. Das ist eine begrenzte
Qualifikationsprobe, keine produktive Sprach-/Schreibabnahme.
Grabowski-Job `64fe8b81c93c`, Receipt
`378d2b44b564b7dd74ea8408ae9916cc84078f6cec3c941a56d633b98f6c5114`.

**Umgesetzter Schnitt im Draft:** Statt einer flachen JSON-Grammatik verwendet
der Familienbutler das vorhandene Ollama-Toolcalling mit zweckgebundenen,
streng typisierten Vorschlagswerkzeugen (`think=false`). Kein zweiter
Modellaufruf zum Routen. Der vorhandene authentisierte
`POST /api/v1/calendar-assistant/` akzeptiert zusätzlich
`action=proposal`, `schema_version=1`, `reference_day` und `proposal`.
Dieser rein lesende Validator liefert den gleichen fachlichen Aktionsvorschlag
für NABU mit `write_authorized=false`; er erzeugt weder einen Eintrag noch
einen Operationsbeleg. Die bestehende Bestätigung und die serverseitige
Payload-Bindung bleiben getrennt. Der private lokale Gesprächskontext umfasst
höchstens drei eigene abgeschlossene, nicht extern freigegebene Turns aus den
letzten 15 Minuten; weder fremde Verläufe noch automatisch gelesene
Familienchat-Nachrichten. Öffentliche externe Anfragen erhalten keinen Verlauf.

**Qualifikation mit dem realen lokalen Modell (synthetische Eingaben):**
Die ursprüngliche flache JSON-Ausgabe und der One-of-Versuch enthielten
semantische Fehler. Zweckgebundenes natives Toolcalling bestand im direkten
Vergleich acht von acht Fällen bei ausgeschaltetem Denken, gegenüber sieben
von acht bei eingeschaltetem Denken (Job `745241417f66`, Receipt
`a1edb1148c6228ce6b7c94c96cd22c82c1b01bb8cf0cc0f3087763e5ad03ff93`).
Die anschließende erweiterte Suite fand zunächst zwei Fehler (mehrdeutiger
„nächster Freitag“, unnötige Nachfrage nach Aufgabendatum) und nach deren
Korrektur einen zu breiten Tagesplan statt einer gezielten Terminsuche.
Nach fachlicher Präzisierung der unterschiedlichen Lese-Werkzeuge bestanden
alle fünf parametrisierten Modelltestmethoden einschließlich Verneinung,
Konflikten, Titel/Zeit/Sichtbarkeit, Rückfrage/Folgeäußerung, Suche und
unvertrauenswürdigem ausgewähltem Nachrichtentext.
Job `5ffc230f3186`, Receipt
`e2ebb0bba8c00249e80861e25561cf718db803b8cbfa2d604317fdc9baa8475d`,
63,2 Sekunden für die gesamte Serie. Das ist eine begrenzte Qualitätsprobe,
kein Nachweis allgemeinen Sprachverständnisses und keine produktive
Sprachabnahme. Die Schreibbestätigung ist daher unverzichtbar.

**Technik:** 339 Planner-Tests gegen echte PostgreSQL-17-Testdatenbank,
einschließlich Wiederherstellung und konkurrierender Schreibzugriffe,
sowie echte Chrome-Proben (Offline, Sitzungswechsel, verlorene Antworten,
isolierte persönliche Assistentenwahl) erfolgreich, Job `b8ae55ed3519`,
Receipt `07c8e959778584c51b59e1a7595733539417a77bf969be2bc25d014b2c61084f`.
151 Unit-Tests (18 optionale übersprungen), SQLite-Check und Ruff grün,
Job `c70829b399e8`. Familiengewebe #88 muss mit dem gemeinsamen Vorschlagsvertrag
ausgeliefert und abgenommen sein, bevor NABU #31 aktiviert werden kann.
Unabhängige Reviews und produktive Geräte-/Sprachprobe bleiben ausstehend.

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

### Ein Butler-Knopf, mehrere Gesprächspartner (Nutzerziel 01.01.2027)

Das neue **eigenständige Familienchat-Widget** behält seine Anzeige und seinen
Einstieg ins menschliche Familiengespräch. Der bereits vorhandene Butler-Knopf
(zwei Tap-Ziele, soweit die Plattform dies zulässt) ist der gemeinsame private
Gesprächseinstieg, kein zusätzliches Widget und keine zweite Datenhaltung.

Ziel ist ein kurzer, natürlicher Gesprächspfad zum bevorzugten persönlichen
Assistenten, wenn dieser auf dem konkreten Gerät und für das konkrete Mitglied
nachweislich erreichbar ist; andernfalls der bereits bestehende lokale
Butler/Qwen. NABU ist ein weiterer möglicher Sprachausgang auf dem Heim-PC,
nicht ein weiteres fachliches Backend. Die Oberfläche zeigt den ausgewählten
Assistenten und meldet tatsächliche Nichtverfügbarkeit verständlich.

**Vorhandene Bausteine:**
- Android, WidgetKit und Scriptable öffnen bereits den privaten Butler-Bereich
  per Familiengewebe-Deep-Link. Kein neuer nativer Widget-Knopf nötig.
- Der dedizierte lokale Dot-Anruf-Starter öffnet den eigenen Dot-Dialog, ohne
  automatisch einen Anruf zu beginnen. Der vorhandene Native-Messaging-
  Rückkanal antwortete nach einmaligem Öffnen erfolgreich mit `idle`
  (Grabowski-Task `ea5e0ae9652d4efcb94fcc86`). Der bestehende Weckwort-
  Helfer kennt Start/Ende und prüft den aktuellen Status. Eine zweite aktive
  Sprechverbindung wurde bewusst nicht gestartet; Audio-End-to-End auf
  diesem Stand ist nicht erneut nachgewiesen. Keine neue Browserinstallation.
- Das bestehende Familienweber-Toolset und die lokalen Sprach-/Turnfunktionen
  sind unabhängig von der Wahl eines Assistenten.

**Schlanker Umsetzungsplan:**
1. Bestehenden Butler-Deep-Link als einzige gemeinsame Eintrittsstelle belassen.
   Mitglieds- und gerätespezifische Wahl eines autorisierten persönlichen
   Assistenten; keine im Familien-HTML hardcodierten privaten Dot-URLs oder
   Zugangsdaten. Die lokale Route bleibt immer sichtbar.
2. Auf dem Heim-PC die vorhandene native Dot-Anrufsteuerung bei explizitem
   Gesprächswunsch wiederverwenden. Vor Start Status prüfen, aktive Sitzung
   nicht duplizieren. Auf iPad/iPhone/Android nur die tatsächlich verfügbare
   autorisierte Dot-/Assistenz-Oberfläche öffnen; keine automatische
   Sprachverbindung behaupten, wenn die Client-Funktion nicht nachgewiesen ist.
   Persönlicher Zugriff für jedes Familienmitglied getrennt.
3. Nur bei eindeutig beobachteter Nichtverfügbarkeit auf vorhandenen lokalen
   Butler wechseln; bei unklarer Zustellung nicht automatisch erneut senden.
   Modell/Route klar anzeigen; ein bereits gestartetes Gespräch nur bewusst
   übernehmen. Kein automatischer Export privater Gesprächshistorie oder
   Familieninhalte an einen anderen Assistenten.
4. Lesen und Schreiben unverändert durch Familienweber mit den vorhandenen
   Mitgliedsrechten, bestätigten Payloads und Operationsquittungen. Kein
   zweiter Aufgaben-/Kalenderbestand, keine zusätzliche Modellinstanz oder
   Queue. Die Gesprächsoberflächen dürfen eigene private Verläufe behalten;
   notwendiges Übergeben einzelner Inhalte nur bewusst und autorisiert.

Abnahme anhand eines konkreten Geräts pro Oberfläche: eine Schaltfläche,
richtige persönliche Identität, tatsächlich erreichter sichtbarer oder
hörbarer Assistent, klarer lokaler Fallback bei Verbindungsverlust, keine
Doppelwirkung, kein Zugriff über fremde Konten. Reine ChatWidget-Funktion bleibt
auch bei ausgeschalteten Assistenten erhalten. Noch keine neue produktive
Route aus dem Konzept ableiten.

## Erreichbarkeit des Butlers & mobiles Sprachgespräch

- **Mitglieds- und gerätegebundenes Lebenszeichen (`ButlerDeviceGrant.last_polled_at`):**
  Ausschließlich authentisiertes Worker-Polling (`GET /api/v1/butler/pending/`,
  wahlweise als leichtes Lebenszeichen `?heartbeat=1` ohne Turn-Abholung)
  eines un-widerrufenen `personal_full`-Zugangs mit aktivem `ButlerDeviceGrant`
  aktualisiert `last_polled_at` für genau dieses Mitglied. Andere Endpunkte
  (`/result/`, `/bind/`, `/audio/`, `/reply-audio/`, `/turns/<id>/` oder
  `calendar-assistant`) erneuern das Lebenszeichen nicht. Während der
  sequenzielle Worker eine länger laufende Anfrage bearbeitet, hält ein
  zeitlich begrenztes In-Process-Lebenszeichen (`?heartbeat=1`, ohne
  Zusatzdienst) die konfigurierten Grants wach, damit andere Mitglieder nicht
  fälschlich als offline gelten. Ist kein aktiver, frisch pollender Butler
  erreichbar (Standardfenster 60 s, Widerruf oder entzogener Grant sofort),
  lehnt der Server neue Anfragen und Bestätigungen sofort mit `503` ab und
  legt kein stilles `PENDING` an. Beim echten Wiederanlauf nach einem Ausfall
  prüft der Server den Zustand unter Sperre und verwirft liegen gebliebene
  `PENDING`- und `CONFIRMED`-Turns statt sie unbemerkt später auszuführen;
  bereits atomar begonnene `EXECUTING`-Turns bleiben für den Quittungsabgleich
  erhalten. Der menschliche Familienchat funktioniert jederzeit unabhängig.
- **Einheitlicher sichtbarer Gesprächsknopf (iOS & Android) & lokale Sprache:**
  Im mobilen Familienchat steht oben ein sichtbarer Gesprächsknopf mit klarem
  Assistentennamen und Statushinweis sowie einem eindeutigen **Stopp**-Knopf
  bereit. Aufnahmen starten niemals heimlich (auch nicht bei `?butler=voice`
  oder nach fehlgeschlagener Audiowiedergabe), sondern nur sichtbar und
  explizit. **Stopp**, Seitenwechsel (`visibilitychange` / `pagehide`) oder
  Schließen des Panels beenden laufende Aufnahme, Wiedergabe und geplante
  Rückfrage-Folgerunden sofort; jeder Recorder hält seinen eigenen Stream,
  Timer und Chunk-Puffer isoliert.
- **Bidirektionale lokale Sprachkette ohne neue Dienste/WSS:**
  Spracheingabe (WebM/Opus auf Android, MP4/M4A auf iOS) läuft über den
  bestehenden autorisierten HTTPS-Weg zum Familien-Worker. Dieser wandelt
  erlaubte Browserformate lokal per FFmpeg
  (`~/.local/state/heimgewebe/asr/native-runtime/bin/ffmpeg`, strikt
  `-protocol_whitelist pipe`, begrenzte Pipe-Daten, Dauer und Zeitlimit, kein
  Netz) in PCM 16 kHz mono s16le und sendet die validierte Wyoming-Sequenz
  (`transcribe` mit `language=de`, `audio-start`, `audio-chunk` à 3200 Byte,
  `audio-stop`) an den laufenden lokalen Wyoming-ASR-Dienst
  (`127.0.0.1:10300`; die aktive Engine bestimmt der lokale Dienst selbst,
  ohne globale Engine-Bindung und ohne Cloud-Fallback). Der ältere
  Offline-Batch-Helper bleibt für Bestandsnutzer unverändert erhalten.
  Für Sprachantworten erzeugt `familiengewebe/butler.py` per Python-`stdlib`
  über lokales Wyoming-Piper (`127.0.0.1:10200`, reine Loopback-Verbindung,
  Zeitlimit 12 s, Größenlimit 1,5 MiB, satzweise auf ca. 340 Zeichen gekürzt
  mit Hinweis auf längeren Text) eine WAV-Antwort und liefert Text und Audio
  atomar über `POST /api/v1/butler/turns/<id>/result/` ab. Bei Statuswechseln
  (insbesondere nach Bestätigung) oder Fehlern wird altes Antwortaudio sofort
  entfernt. Die Wiedergabe erfolgt privat über `/h/<id>/chat/butler/<id>/audio/`
  mit strikter 15-Minuten-TTL (auch bei direktem GET, Anzeige und
  Serialisierung ohne Worker-Poll), `Cache-Control: no-store, private` und
  `sandbox`-CSP per Web Audio API; Antwortaudio wird niemals gecacht oder in
  den Haushaltschat geteilt. Bei Piper- oder Wiedergabefehlern greift
  automatisch die Textantwort als Fallback.
- **Getrennte freiwillige Zugänge & Grenzen:**
  Der bestehende persönliche Dot-Link im Butler-Panel bleibt unangetastet; Alex
  und Nicole behalten jeweils eigene, freiwillige `ButlerDeviceGrant`-Freigaben.
  Grenzen: Die mobile Sprachrunde ist bewusst turn-basiert über bestehendes
  HTTPS (kein Streaming-WebSocket). Längere Antworten werden für die
  Sprachausgabe kompakt gekürzt (vollständiger Text bleibt sichtbar). Auf iOS
  Safari kann für eine Rückfrage-Folgerunde nach der Audiowiedergabe ein
  erneutes Tippen auf den Gesprächsknopf nötig sein. Produktive Geräte- und
  Audio-End-to-End-Abnahme erfolgt separat über Grabowski.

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
