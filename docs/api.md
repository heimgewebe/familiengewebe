# Lokaler API-Vertrag (v0)

Loopback HTTP, Authorization: Bearer <Token>. Token wird einer Identität aus der Serverkonfiguration zugeordnet. Alle Identitäten sind Mitglieder desselben Demo-Haushalts; keine privaten Bereiche. Keine Token in URLs, Logs oder Datenbank.

| Methode | Pfad | Wirkung |
| --- | --- | --- |
| GET | /api/items | Gemeinsame Einträge lesen |
| POST | /api/items | Eintrag anlegen |
| POST | /api/items/{id}/completion | Aufgabe/Einkauf erledigen oder zurücksetzen |

JSON bei Schreibzugriffen, Content-Type application/json. Anlage: kind (event, task, shopping), title, optional date (YYYY-MM-DD; bei event erforderlich). Abschluss: done (boolean). Server erzeugt ID, created_by und done. Keine freie Identitätsangabe. Keine Löschfunktion oder externe Seiteneffekte in v0. 400 bei falscher Eingabe, 401 ohne gültiges Token, 404 bei unbekanntem Eintrag, 409 wenn ein Termin abgeschlossen werden soll. Listen auf 1000 Einträge begrenzt, weitere Einträge werden bis zur Einführung von Pagination nicht angenommen.

NABU darf später ausschließlich fachliche Operationen ausführen und muss den tatsächlichen authentifizierten Benutzerkontext erhalten. Der Beispielclient ist absichtlich nur für Loopback, nicht für Produktionsverkehr.

## Produktiver Assistenten-Vertrag (v1)

Der Fachkern stellt unter `/api/v1/assistant/` einen getrennt widerrufbaren
Gerätezugang mit Scope `assistant` bereit. Ausgabe ausschließlich über die
authentifizierte Geräteverwaltung; je Assistent und Mitglied ein eigener
Zugang. Zugangsdaten ausschließlich serverseitig im vertrauenswürdigen
Adapter verwahren; niemals an das Sprachmodell, in Git, URLs oder Logs geben.
Private HTTPS-Verbindung, HTTP Basic. Kein Rückgriff auf Browser-Sitzungen,
kein Haushalts- oder Benutzerparameter. Bestehende CalDAV- und Widget-Zugänge
bleiben unverändert lesend.

GET: optionale Parameter `from` (YYYY-MM-DD) und `days` (wie Widget-Snapshot).
Antwort entspricht dem gemeinsamen Widget-Snapshot v1, inklusive
Eintragsidentität und Revision; keine privaten oder erledigten Listeneinträge.

Widget-Snapshot und die bisherigen gemeinsamen/persönlichen Assistenz-GETs
akzeptieren optional `appearance=1`. Nur bei diesem Parameter enthält jeder
bereits sichtbare Eintrag zusätzlich `appearance` mit aufgelöster Farbe
(`color`: #RRGGBB oder leer), `important`, `warning_minutes`,
`attention_at` (UTC-Zeitpunkt oder leer), `expires` und `done`.
Keine Themenpalette, keine weiteren Einträge oder Berechtigungen.
Ein Aufruf ohne Parameter behält seinen bisherigen exakten Antwortvertrag;
der Web-Offline-Snapshot bleibt unverändert. V9 Scriptable fragt die
Metadaten explizit ab. Nur bei einer definitiven Antwort
`400 invalid_query` am identischen HTTPS-Endpunkt darf es einmal den
bisherigen neutralen Snapshot lesen; keine Auth- oder Netzwerk-Wiederholung.

POST: JSON, keine Query-Parameter, Cookies oder Browser-Origin. Nur explizit
beauftragte Änderungen, keine freien Modellfelder.

- Anlage: `{"action":"create","kind":"shopping","operation_id":"<UUID>","fields":{"title":"Milch","quantity":"2 Liter"}}`.
  Aufgaben: title, optional due. Termine: title, start, end; für Uhrzeittermine
  zusätzlich start_time, end_time und zone. Ganztägiges Enddatum exklusiv.
  Keine Serienanlage.
- Erledigung/Zurücksetzen: `{"action":"completion","kind":"task","operation_id":"<UUID>","item_id":"<UUID>","revision":1,"done":true}`.
  Nur gemeinsame Aufgaben und Einkäufe. Revision aus dem aktuellen Snapshot
  oder aus der vorherigen Abschlussquittung für eine Rücknahme.
- 200 bestätigt operation_id und item_id; bei Erledigung/Zurücksetzen zusätzlich
  revision und done als Ergebnis genau dieser Operation. Eine identische
  Wiederholung liefert dieselbe Quittung, nicht den späteren Istzustand. 409 bedeutet Konflikt; keine automatische
  Neuausführung mit geänderten Daten. Bei unklarem Transportergebnis nur
  identische Operation wiederholen oder gezielt Zustand prüfen.
- 400 ungültige Operation; 401 ungültiger, widerrufener oder falscher
  Gerätezugang; 404 nicht verfügbar (auch fremde/private Einträge).
- Keine Löschung, Terminbearbeitung, private Daten oder Administration.

Der Adapter erzeugt Operationsidentitäten selbst und hält sie für sichere
Wiederholungen fest. Familiengewebe bleibt einzige Datenautorität. Eine
Veröffentlichung dieser Schnittstelle aktiviert noch keinen externen
Assistenten und stellt keine produktiven Zugangsdaten aus.

## Persönlicher Assistent (v1)

Ein separat über die authentifizierte Geräteverwaltung ausgestellter Zugang mit Scope
`personal_assist` verwendet `/api/v1/personal-assistant/`. Alte gemeinsame Zugänge
werden nicht erweitert. GET mit `scope=visible` ergänzt eigene private Termine;
standardmäßig bleibt die gemeinsame Ansicht erhalten. POST `create_private_event`
mit `kind=event` erzeugt ausschließlich einen privaten Termin der authentifizierten
Mitgliedschaft und quittiert `visibility=private`. Die sonstigen gemeinsamen Operationen
bleiben unverändert. Fremde private Termine und private Aufgaben/Einkäufe werden nicht
freigegeben. Keine freie Wahl von Mitgliedschaft oder Sichtbarkeit im HTTP-Payload.

### Persönliche Kalenderassistenz

Separat ausgestellter, widerrufbarer Scope calendar_assist; keine Aufwertung älterer Zugänge.
GET /api/v1/calendar-assistant/ liest gemeinsame und eigene private Termine
(standardmäßig scope=visible; scope=shared nur gemeinsame). from, days und q
begrenzen Zeitraum und Titelsuche; item_id (optional mit scope) liest eine konkrete Definition.
POST mit kind=event, action und operation_id (UUID). create erwartet fields
(Titel, Beginn, optional Ende, Uhrzeiten, Zone, Wiederholung) sowie visibility
(shared/private). Ein fehlendes Ende bedeutet bei Ganztag einen Tag, bei
Uhrzeitterminen denselben Tag; Zeitzone standardmäßig Europe/Berlin.
update erwartet item_id und fields (Teiländerungen); bei Wechsel Ganztag/Uhrzeit
wird ohne explizites Ende dessen Datumssemantik angepasst. remove erwartet item_id,
cancel/restore zusätzlich occurrence_date. Änderungen nur an eigenen Definitionen.
revision ist optional und wird andernfalls unter Datenbanksperre aufgelöst.
Eine unveränderte operation_id wiederholt keine Mutation; der Readback liefert
den aktuellen Zustand. Konflikte liefern 409, nicht verfügbare Einträge 404.
Keine Aufgaben, Einkaufslisten oder Administration über diesen Scope.

Der Familienweber-Adapter kann ausdrücklich mit `scope=calendar_assist`
konfiguriert werden. In diesem Modus stellt er zwei kompakte Kalenderwerkzeuge bereit: `kalender_lesen`
für Suche und Definition sowie `kalender_bearbeiten` für Anlage, Teiländerung,
Entfernung und Serienausnahmen; die alten gemeinsamen und persönlichen Zugänge
bleiben unverändert. Alle erfolgreichen Kalenderantworten enthalten
`schema_version: 1`. Bei einer Suche als Änderungsziel löst der Adapter
Serienidentität und Revision selbst auf; mehrere Definitionen oder eine
abgeschnittene Projektion liefern eine strukturierte Auswahl ohne Schreibeffekt.
Keine automatische Wiederholung bei unklarem Transportergebnis. Die
Kalenderberechtigung bleibt begrenzt; eine spätere fachliche Vollberechtigung
benötigt eine eigene ausdrückliche Autorisierung.


### Persönliche Vollassistenz

Der explizit ausgestellte Scope `personal_full` erweitert den Zugang zur
bestehenden `/api/v1/calendar-assistant/` um Aufgaben und Einkauf. Die drei
älteren Assistentenberechtigungen behalten ihre bisherige Autorität; ein
neuer Zugang muss ausdrücklich in der Geräteverwaltung ausgestellt werden.
Der Vollassistenz-Adapter registriert Kalender-Lese-/Schreibtools sowie
`liste_lesen` und `liste_bearbeiten`.

Kalendersuchen mit Vollassistenz liefern zusätzlich `task_deadlines`
(`items`, `truncated`): offene sichtbare Aufgaben mit Fälligkeitsdatum
innerhalb des abgefragten Zeitraums, mit Aufgaben-ID, Titel, Datum,
Sichtbarkeit, Eigentümerhinweis, Erledigungsstatus und Revision.
`q` und `scope` gelten auch für diese Projektion. Die Aufgaben bleiben
Aufgaben; Änderungen erfolgen über die Listenoperationen, nicht über
Kalenderoperationen. Ältere Kalenderberechtigungen und Widget-/ICS-Verträge
bleiben unverändert.

### Optionale Darstellung und wichtige Fristen (V9)

Die Kalender-/Vollassistenz kann mit dem expliziten Repräsentationsheader
`X-Familiengewebe-Appearance: 1` die vorhandenen, bereits autorisierten
Kalender-, Listen- und Tagesplanprojektionen um `appearance` ergänzen.
Der Header verändert weder die strikten Suchparameter noch Sichtbarkeit,
Sortierung, Grenzen, Operationsstatus oder den Offline-Cache. Der neue
Vollassistenz-Adapter setzt ihn; ältere Adapter behalten ihren Vertrag.
Bei einer Definition des eigenen Eintrags kommen `configured_color`
(leer = persönliche Farbe) und `configured_warning_minutes` (null =
Standard) hinzu. Themenpaletten werden nicht übertragen. Tagesplanlisten
binden die Zusatzwerte an dieselbe sichtbare ID und Revision; wenn ein
paralleler Schreibvorgang die Definition geändert hat, bleibt das optionale
Attribut aus, statt einen fremden oder neueren Wert anzuhängen.

Nur personal_full darf bei Anlage/Änderung eigener Definitionen zusätzlich
`color` (leer oder #RRGGBB), `important` (boolesch) und
`warning_minutes` (1–10080 oder null = Standard, nicht für Einkauf)
setzen. Serienfarben gelten für die gesamte Serie, nicht für ein einzelnes
Vorkommen. Der bestehende owner/revision/operation_id-Vertrag gilt auch
für diese Felder. Im MCP-Katalog setzt warning_minutes=0 die Vorwarnzeit
auf Standard; leere Farbe erbt die eigene Standardfarbe. Eine neuartige
Schreibantwort ohne passende Farbangaben ist outcome_unknown, kein
Erfolg und kein automatischer Retry. Replays melden den aktuellen
Zustand gemäß bestehender Operationssemantik.

Wichtigkeit ohne Frist ist eine statische Markierung. Vorwarnfenster sind
an `attention_at` gebunden; erledigte Aufgaben warnen nicht mehr.
Die bestehende numerische ntfy-Morgen-/Abendübersicht ergänzt wichtige
Fristen bei Bedarf. Die Vollassistenz kann aus den sichtbaren Tagesdaten
passende Erinnerungen ableiten; kein neuer Timer, keine zusätzliche
Datenautorität und keine garantierte minutengenaue Zustellung.

- GET mit `kind=task|shopping`, optional `q`, `scope=visible|shared`,
  `status=all|open|done` liefert bis zu 50 Einträge mit `truncated`;
  GET mit `kind`, `item_id`, optional `scope` liefert die Definition.
  Private Inhalte anderer Mitglieder und anderer Haushalte sind nicht sichtbar.
  Für Aufgaben kann zusätzlich ein Datum mit `from=YYYY-MM-DD` und `days=1` bis
  `31` angegeben werden; beide Parameter gehören zusammen. Dann werden nur
  Aufgaben mit Fälligkeit im angegebenen Zeitraum berücksichtigt, vor der
  Begrenzung auf 50 Treffer. Ohne Datum bleibt die Aufgabenliste unverändert;
  für Einkaufsartikel ist dieser Datumsfilter nicht verfügbar.
- POST wie beim Kalender: `kind`, `action`, `operation_id`. Anlage
  mit `fields` und expliziter `visibility`. Teiländerung (`update`)
  mit `item_id`, `fields`, optional `revision`; Felder sind Titel,
  Sichtbarkeit, Fälligkeit (Aufgabe) bzw. Menge (Einkauf). Leerer Wert
  entfernt Fälligkeit/Menge. `completion` mit booleschem `done` erlaubt
  Erledigen und Wiederöffnen. `remove` löscht den eigenen Eintrag endgültig.
  Änderungen an der Definition und Löschung sind dem Eigentümer vorbehalten,
  Erledigung ist für alle sichtbaren Einträge möglich.
- Versionsprüfung und Operation-ID werden im vorhandenen Fachkern/Receipt
  verarbeitet. Löschungsreplay derselben Operation bestätigt die Löschung;
  ein späteres Lesen liefert 404. Andere Replays liefern den aktuell sichtbaren
  Zustand, keine gespeicherte Kopie. Kein automatischer Retry bei unklarem
  Transportergebnis. Der Adapter löst nur eine eindeutige, nicht abgeschnittene
  Suche automatisch auf und bindet deren beobachtete Revision.


### Operationsstatus bei unklarem Schreibergebnis

Die neuen persönlichen Werkzeuge erzeugen standardmäßig wie bisher selbst
eine UUID. Eine explizite kanonische `operation_id` ermöglicht die Bindung
derselben exakten Schreiboperation über mehrere Aufrufe hinweg; bei
Änderungen mit expliziter ID muss auch das Ziel als `item_id` statt einer
erneut ausgewerteten Suche angegeben werden. Unterschiedlicher Inhalt unter
derselben Operations-ID wird serverseitig anhand des vorhandenen Receipts
als Konflikt abgewiesen. Eine absichtlich neue Anlage benötigt eine neue ID.

Bei unklarem Transport oder unpassendem Readback liefern die persönlichen
Schreibwerkzeuge `status: outcome_unknown` mit der tatsächlich verwendeten
Operations-ID, Art/Aktion und gegebenenfalls gebundener Ziel-ID/Revision,
ohne Nutzdaten, Zugangsdaten oder automatischen Wiederholungsversuch.
Der Status ist mit `kalender_lesen(action=operation, operation_id=...)`
bzw. `liste_lesen(kind=..., action=operation, operation_id=...)` abrufbar.
HTTP: GET am bestehenden Kalenderendpunkt, exakt `kind=event|task|shopping`
und `operation_id`, keine Such-/Sichtbarkeitsfilter. Kalenderberechtigung
liest nur event-Receipts, Vollassistenz alle drei Arten der eigenen
Mitgliedschaft. Fremde Operations-IDs sind nicht beobachtbar.

`committed` bedeutet, dass ein dauerhaftes Receipt für diese Mitgliedschaft,
Art und ID existiert; die Ziel-ID bezeichnet die damalige Operation, nicht
den aktuellen Inhalt oder ein Recht, den Eintrag zu lesen. `not_observed`
bedeutet ausschließlich, dass aktuell kein solches Receipt beobachtet wurde;
ein noch laufender Request ist nicht ausgeschlossen. Auch nach Löschen des
Eintrags bleibt das Receipt lesbar. Keine automatische Wiederholung; bei
ausdrücklich gewollter Wiederaufnahme zuerst Status und gegebenenfalls
aktuellen Zustand prüfen, dann nur dieselbe ID und denselben ursprünglichen
Payload einschließlich Ziel/Revision verwenden. Andere Änderungen erhalten
eine neue ID. Alte gemeinsame Assistenten behalten ihre bisherige Schnittstelle.


### Ende einer Serie

`frequency` allein legt eine Serie ohne Ende an. `series_ends` macht die Wahl
ausdrücklich: `never`, `until` mit `repeat_until` (letzter Tag, einschließlich)
oder `count` mit `repeat_count` (2–100). Ohne `series_ends` genügt genau eines
der beiden Felder. Widersprüchliche Kombinationen ergeben 400, auch wenn sich
ein Feld ignorieren ließe. Eine Teiländerung ohne diese Felder behält das Ende.
Die Definition enthält `series_ends` (leer bei Einzelterminen), `repeat_count`
(null = ohne Ende) und `repeat_until`. „Ohne Ende“ ist nicht `open_end`.

Bis Schema 0021 wurde `frequency` ohne Anzahl oder Datum mit 400 abgewiesen.

### Einzelne Serienvorkommen

Kalender-POST und `kalender_bearbeiten` unterstützen `edit_occurrence`
(mit `item_id`, ursprünglichem `occurrence_date`, `fields`, optional
`revision`) und `reset_occurrence` (ohne fields). Zulässige Teiländerungen
sind Titel, Beginn/Ende, Uhrzeiten und Zeitzone. Sichtbarkeit, Eigentümer
und Serienidentität bleiben unverändert. Die ursprüngliche Vorkommens-ID
bleibt auch beim Verschieben erhalten und wird in Web, API, iCalendar und
CalDAV konsistent projiziert. Die Definition enthält
`occurrence_overrides`, nach ursprünglichem Datum indiziert. Absagen
verbergen ein geändertes Vorkommen; Wiederherstellen reaktiviert dessen
Ausnahme. Zurücksetzen entfernt ausschließlich die Ausnahme, nicht eine
vorhandene Absage. Eine Serienänderung, die vorhandene geänderte
Vorkommen verlieren würde, wird abgewiesen, bis diese zurückgesetzt sind.

Migration 0012 ergänzt die Ausnahmen und eine optionale abgeleitete
untere Suchgrenze. Alte Zeilen ohne Grenze verwenden ihren Beginn.
Die Rückmigration verweigert Datenverlust, sobald Ausnahmen existieren;
ein altes Anwendungsrelease darf nicht gegen bereits geänderte Serien
schreiben. Recovery und Versionswechsel sind vor produktiver Freigabe
nachzuweisen. Unklare Schreibantworten enthalten auch das tatsächlich
gebundene ursprüngliche Vorkommensdatum, sofern vorhanden.

### Wiederkehrende Aufgaben

Aufgaben können im Web und mit persönlicher Vollassistenz zusätzlich
`frequency=none|daily|weekly|monthly|yearly` verwenden. Eine Wiederholung
benötigt eine Fälligkeit. Erledigung erzeugt atomar genau eine offene
Folgeaufgabe mit gleicher Eigentümerschaft, Sichtbarkeit, Titel und Regel.
Der erledigte Eintrag bleibt als tatsächliches Vorkommen mit `completed_at`
erhalten; alte erledigte Aufgaben haben keinen erfundenen Zeitstempel.
Ein leeres `due` entfernt Frist und Uhrzeit. Bei einer wiederkehrenden Aufgabe
muss dieselbe Änderung `frequency` auf `none` setzen, sonst wird sie abgelehnt.
Die Folgefrist liegt strikt nach der bisherigen Frist und dem heutigen
lokalen Datum. Ausgelassene Fristen gelten nicht als erledigt. Monats- und
Jahresregeln überspringen ungültige Kalendertage wie die Terminserien.
Eine geänderte offene Frist ist der neue Anker. Nur offene Aufgaben können
neu mit Wiederholung versehen werden.

Die bisherigen Erledigungsoperationen (Web, Offline, beide Assistenten)
bleiben kompatibel. Ein Replay oder eine konkurrierende alte Revision
erzeugt keine zweite Folgeaufgabe. Rücknahme entfernt nur die unveränderte
offene Folgeaufgabe; wurde sie geändert, erledigt oder gelöscht, folgt 409.
Die nächste offene Aufgabe kann der Eigentümer bearbeiten, einmalig
machen oder löschen, um die Routine zu beenden. Vergangene Vorkommen sind
keine laufenden Regeln. Beim Assistenten für die aktuelle Aufgabe
`status=open` wählen. Widget und Kalender zeigen weiterhin die reale
offene Frist, nicht vorausberechnete Phantomaufgaben.

Migration 0013 erhält bisherige Aufgaben und Operations-IDs. Rückmigration
nach 0012 verweigert Datenverlust, sobald Wiederholungsregeln oder
Erledigungszeitpunkte existieren; ein altes Anwendungsrelease darf ab
Nutzung dieser Felder nicht gegen das neue Schema schreiben.


### Persönlicher Tagesplan

Die vorhandene Kalenderassistenz unterstützt für `personal_full`
`kalender_lesen(action="day_plan", from_date="YYYY-MM-DD", scope="visible")`.
Standard ist der aktuelle Berliner Kalendertag; `scope="shared"` beschränkt
alle Gruppen auf gemeinsame Daten. HTTP: GET am bestehenden Kalenderendpunkt
mit `plan=day&days=1`, optional `from` und `scope`; keine anderen Such- oder
Änderungsparameter. Kalenderassistenz ohne Vollscope kann diesen Plan nicht lesen.

Die Antwort enthält die bestehende Kalenderprojektion sowie offene Aufgaben
und Einkäufe, jeweils mit eigenem Truncation-Kennzeichen. Aufgaben werden
vor der Anzeigegrenze nach Fälligkeit sortiert; `due_state` unterscheidet
`before_day`, `on_day`, `later` und `undated` relativ zum ausgewählten Tag.
Aufgaben bleiben Aufgaben und erhalten keine zusätzlichen Termine.
`unoccupied_timed_intervals` sind UTC-Intervalle innerhalb des lokalen Tages,
in denen kein sichtbarer Uhrzeittermin liegt. Überlappungen werden vereinigt,
Sommerzeitgrenzen beachtet; bei unvollständigem Kalender ist der Wert null.
Das sind keine bestätigten persönlichen Freizeiten: Ganztagsereignisse,
fremde private Termine und externe Verpflichtungen können Zeit belegen.
Keine Mutation, neue Berechtigung, neue Datenbank oder zusätzliche Datenautorität.
Der Assistent kann daraus einen begründeten Plan vorschlagen; tatsächliche
Kalender- und Aufgabenänderungen bleiben ausdrückliche eigene Operationen.

### Angaben zum Termin (personal_full)

Mit Vollassistenz (Fähigkeit `event_details`) enthält die Definition eines
Termins `info` mit `location`, `program`, `description`, `organizer` und
`participants`. `create` und `update` nehmen in `fields` ein Objekt `info` mit
einer Teilmenge davon an: Fehlende Felder bleiben, leere Texte löschen. Es
gelten Eigentum, `revision` und `operation_id` wie bei jeder Terminänderung.
Bei Serien gelten die Angaben für die gesamte Serie; `edit_occurrence` lehnt
`info` ab. `organizer` und `participants` sind Notizen, es wird nichts
versandt, und reine Änderungen an `info` lösen keine Benachrichtigung aus.
Andere Berechtigungen, Widgets, ICS und CalDAV erhalten diese Angaben nicht.
Die Definition nennt keinen Rückmeldestatus und keine Unterlagen.

### Einladungsübernahme (personal_full)

POST `/api/v1/invitation-assistant/`, HTTP Basic wie Kalenderassistenz,
`multipart/form-data` mit genau den Feldern `request` (JSON, ≤ 8 KB) und
`message` (eine RFC-5322-Originalmail, ≤ 10 MB). Keine Cookies, Origin oder
Query. `{"action":"preview"}` speichert Original und Anhänge privat
(Duplikate je Mitglied über SHA-256) und liefert `status` new/known/followup,
Mailtext (gekürzt), Anhänge und Vorschläge. `create` mit `operation_id`,
`visibility`, `fields` (title, start, end inklusiv, start_time, end_time,
open_end, zone) und optional `info` (location, program, description,
organizer, participants, reply, reply_due) sowie `share` (`card` = nur Bilder teilen,
Standard; `none`). Eine bekannte Mail liefert `known` mit derselben
event_id statt eines zweiten Termins. 400 `invalid_fields` nennt die
Feldfehler, 409 Konflikt bei gleicher Operations-ID mit anderen Angaben,
413 zu groß.

### Wohnungssuche im Geräte-Widget

`GET /api/v1/widget/snapshot/` lässt Einträge der Wohnungssuche (dieselbe
Erkennung wie die Ansicht, `housing.IS_LEAD`) aus `tasks` weg, vor Sortierung,
50er-Grenze und `truncated`. Das gilt für gemeinsame und persönliche Widgets
und auch für Einträge mit Frist: Diese stehen weiterhin in der Wohnungssuche,
in Heute und im Kalender der App. Assistenten-Zugänge, Offline-Ansicht und
Briefing enthalten sie unverändert.

### Optionale Zuständigkeit im Geräte-Widget

Nur `GET /api/v1/widget/snapshot/?assignment=1` erweitert die bereits autorisierten,
offenen Aufgaben und Einkäufe um `assignment: {state, label, color}`.
`state` ist `assigned`, `unassigned`, `unavailable` oder `private`.
Die Farbe ist die aktuell gewählte persönliche Farbe des aktiven Zuständigen
(`#RRGGBB` oder leer), unabhängig von der Eintragsfarbe. Mitglieds-IDs,
E-Mail-Adressen und Paletten fehlen im Vertrag. Ohne Opt-in bleiben die
bestehenden Projektionen unverändert; dies ist keine Schreibberechtigung.
