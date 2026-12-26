# Optionaler Google-Kalender (einseitige Projektion)

Der eigene Fachkern bleibt verbindliche Datenautorität. Google erhält nur
die ausdrücklich ausgewählte gemeinsame CalDAV-Projektion im festgelegten
Zeitfenster. Der Adapter läuft ohne Datenbankzugang, ohne Sprachmodell, ohne
eingehende Internetverbindung und ohne neuen öffentlichen Endpunkt. Kein
Zugriff auf private Kalender, Aufgaben, Einkauf, Notizen, Einladungen oder
Google-Hauptkalender. Kein bestehender Assistenten-/Widget-Zugang wird erweitert.

## Datenumfang und Grenzen

- Separater widerrufbarer CalDAV-Gerätezugang des berechtigten Mitglieds.
  Die vollständige gemeinsame Sammlung wird in einer bestehenden
  konsistenten DAV-Transaktion gelesen. Ungültige, unvollständige oder
  verweigerte Antworten führen zu keinerlei Google-Operation.
- Explizites Opt-in für die Übertragung gemeinsamer Titel, Anfang und Ende
  innerhalb eines lokal eingestellten rollierenden Zeitfensters
  (Vorgabe 0 vergangene und 365 zukünftige Tage, Berlin; laufende Termine
  eingeschlossen). Das ganze gemeinsame Kalenderfenster ist der freigegebene
  Umfang. Die Freigabe mit den betroffenen Haushaltsmitgliedern abstimmen.
  Keine automatische Veröffentlichung persönlicher Daten. Aufgabenfristen
  bleiben Aufgaben und werden nicht als Phantomtermine exportiert.
- Der dedizierte sekundäre Google-Kalender wird unter der Google-Identität
  des Eigentümers erstellt, nicht über ein Servicekonto. Der engste
  Schreib-Scope ist https://www.googleapis.com/auth/calendar.app.created.
  Zusätzlich ist für die laufende Freigabeprüfung ausdrücklich
  https://www.googleapis.com/auth/calendar.acls.readonly erforderlich:
  Google erlaubt ACL-Listen nicht mit app.created allein. Der Lesescope
  kann technisch die Freigabemetadaten aller eigenen Google-Kalender
  lesen; der Adapter fragt ausschließlich die exakt gebundene sekundäre
  Kalender-ID ab und speichert oder protokolliert keine ACL-Inhalte.
  Kein ACL-Schreibrecht, keine Rechte für sonstige Kalenderereignisse.
  Die vollständige paginierte ACL muss genau einen einzelnen Eigentümer
  und keine anderen aktiven Freigaben enthalten. Eine eventuell vom
  Anbieter zurückgegebene zusätzliche Eigentümerregel ist nicht anhand
  einer vermuteten Kalender-Selbstidentität automatisch freizugeben:
  Googles Dokumentation beschreibt owner als Zugriffsrolle, nicht als
  eindeutigen Dateneigentümer. Abweichende Regeln zunächst ausschließlich
  am synthetischen Testkalender verifizieren. Bei öffentlichen,
  Domain-, Gruppen- oder fremden Nutzerfreigaben, fehlender ACL oder
  unvollständiger Antwort wird jede Synchronisationsmutation verweigert.
  Vor und nach einem Lauf sowie unmittelbar vor jeder Mutation prüfen.
  Jedes Ereignis bleibt private, ohne automatisch zusätzliche Erinnerungen,
  Gäste oder Einladungen. Der Eigentümer prüft den Kalender außerdem im
  Google-UI. Die ACL-Prüfung und Ereignisänderung sind beim Anbieter
  nicht atomar; eine nachträgliche Freigabe oder zwischenzeitliche Änderung
  kann bereits übertragene Daten nicht garantiert zurückholen.
- Stabile CalDAV-Vorkommensidentität (auch nach Verschieben einer
  Serienausnahme) ergibt eine deterministische logische Identität und
  innerhalb jeder Projektionsgeneration dieselbe Google-Ereignis-ID.
  Ganztag: exklusives Ende; Uhrzeit: derselbe absolute Zeitpunkt.
  Serien sind wie im bestehenden DAV-Vertrag einzelne Vorkommen, keine
  zweite Google-Serienautorität. Von Serien ohne Ende wird das wandernde
  DAV-Fenster übernommen; ältere Vorkommen werden bei Google gelöscht.
- Der private Google-Marker enthält nur Verbindungskennung, logische
  Vorkommensidentität und Digest der projizierten Felder. Kein zweiter
  lokaler Terminbestand und keine lokale Kopie von Titeln. Beim Abgleich vollständige paginierte
  Google-Liste, geschützte Änderung/Löschung mit If-Match, kein
  Überschreiben erkennbar extern bearbeiteter Ereignisse und kein
  Eingriff in unverwaltete Einträge. Bei Wechsel zwischen Ganztag und
  Uhrzeit werden die alten verschachtelten Zeitfelder ausdrücklich mit
  JSON null entfernt (Google PATCH führt Objekte sonst zusammen).
  Namens-/Zeitänderung, Absage,
  Entfernen und Entzug einer gemeinsamen Sichtbarkeit werden
  entsprechend dem aktuellen vollständigen Quellstand projiziert.
  Reservierte Projektions-IDs mit fehlendem Marker sind Konflikte,
  keine frei löschbaren Einträge.
- Google ist nur Lesekanal aus Sicht der Familie: Änderungen dort
  werden weder importiert noch ungefragt überschrieben. Konflikte
  erscheinen aggregiert im Dienststatus (Exit 2); bei entzogenem
  Sichtbarkeitsrecht einen blockierten Eintrag ggf. in Google ausdrücklich
  entfernen. Nach unklarem Transport kein unmittelbarer Blindretry.
  Beim nächsten Lauf vollständige neue Zustandsprüfung; identische
  Ereignis-ID und Readback verhindern reguläre Doppelanlagen.
  Vor einer eigenen Löschung wird die exakte ID/ETag/Generation atomar
  im privaten Metadatenzustand festgehalten. Bei Erfolg oder nach einer
  vollständigen neuen Beobachtung der Löschung wird die Generation
  weitergeschaltet; bei Wiederfreigabe entsteht genau eine neue,
  deterministische Google-ID, ohne alte Tombstones wiederzubeleben.
  Eine manuell in Google gelöschte noch gewünschte Projektion ist ein
  Konflikt, solange Google ihren Tombstone zurückliefert. Google kann
  Tombstones später vollständig entfernen; ohne einen solchen Nachweis
  wird die fehlende gewünschte Projektion nach Quellautorität neu angelegt.
  Veraltete lokale Generationen dürfen keine zweite aktive Kopie erzeugen.
  Das kleine lokale Journal enthält nur gehashte Identitäten, Zähler und
  höchstens einen offenen Löschintent (maximal 20.000 zurückgezogene
  Vorkommen, bei Erreichen Fehler statt ungesicherter Löschung).
  Aus dem Google-Bestand werden maximal 10.000 Einträge gelesen. Auch
  normale aus dem Zeitfenster fallende Vorkommen verbrauchen Generationen;
  alte Tombstones oder Zähler nicht anhand vermuteter Löschfristen verwerfen.
  Plan und Sync melden beide Auslastungen als reine Mengen und ab 80 %
  eine Warnung. Vor Erreichen die unten beschriebene Rotation planen.
  Fehler beim Erstellen des Kalenders selbst blockieren die Wiederholung
  bis zur exakten Zuordnung des eventuell bereits erstellten Kalenders.
- Sichtbarkeitsentzug greift bei der nächsten erfolgreichen Synchronisation.
  Widerruf des lokalen Geräts oder Google-Tokens verhindert weitere
  Übertragungen, löscht aber keine bereits an Google übergebenen Kopien.
  Keine Zusage einer augenblicklichen Löschung von Cloud-Kopien.
  Google-Verfügbarkeit ist keine Voraussetzung für das Familiengewebe.

## Lokale, explizite Einrichtung

Zunächst nur mit isolierten synthetischen Konten/Terminen und einem
autorisierten Test-Google-Konto prüfen. Reale Familiendaten sind keine Testdaten.

1. Im eigenen Google-Cloud-Projekt die Calendar API und einen OAuth-Client
   vom Typ Desktop-App regulär einrichten. Kein umfassender Kalender-Scope,
   kein kostenpflichtiges Kontingent, kein fremdes Connector-Token.
   Bei externer App im Teststatus können Refresh-Tokens nach sieben Tagen
   auslaufen. Vor Dauerbetrieb den von Google vorgesehenen dauerhaften
   Publikations-/Verifikationsweg für den konkreten eigenen Client klären.
2. In Familiengewebe einen eigenen Gerätezugang Kalender (CalDAV) für
   diese Verbindung ausstellen. Den einmalig angezeigten Zugang
   nicht im Chat, Git, Shell-Verlauf oder Chronik speichern.
3. Am vertrauenswürdigen Desktop die vorhandene Python-Umgebung mit
   icalendar verwenden; für die einmalige Einwilligung zusätzlich die
   offizielle Bibliothek google-auth-oauthlib regulär bereitstellen.
   Client-JSON und Zielverzeichnis müssen privat sein (0600/0700).
   Im Checkout folgenden Befehl lokal und interaktiv ausführen:

       python -m familiengewebe.google_calendar enroll \
         --client-file /privat/google-desktop-client.json \
         --output /privat/google-calendar.json \
         --source-url https://<privater-host>/dav/<device-login>/shared/ \
         --past-days 0 --future-days 365 --consent-shared-calendar

   Der Bibliotheks-Flow verwendet PKCE, einen zufälligen Loopback-Port auf
   127.0.0.1 und den Browser des Eigentümers. Das CalDAV-Passwort wird
   verdeckt abgefragt. Der Callback wird nicht öffentlich bereitgestellt.
   Die tatsächlich gewährten Refresh-Scopes müssen genau den beiden
   oben genannten Berechtigungen entsprechen, unabhängig von deren Reihenfolge. Das Ergebnis ist eine neue private JSON-Datei,
   noch kein Kalender und keine Übertragung. Die Datei enthält Secrets:
   nicht ausgeben, auch nicht zur Diagnose.
4. Über den vorhandenen autorisierten privaten Bereitstellungsweg die
   Datei auf dem Commonserver als root:root 0600 unter
   /etc/familiengewebe/google-calendar.json hinterlegen.
   Die freigegebene App-Revision in /opt/familiengewebe verwenden.
   Der Commonserver verwendet /usr/bin/python3 3.13.5; die Bibliothek
   icalendar war bei der lesenden Prüfung am 13.12.2026 nicht installiert.
   Vor Aktivierung den nativen Debian-Paketweg python3-icalendar regulär
   zulassen und die tatsächlich installierte Version prüfen (kein
   globales pip, kein neuer Package-Manager oder Cloud-Dienst).
   Die Entwicklungs-/CI-Regressionen verwenden icalendar 7.3.2;
   die Host-Version gegen den tatsächlichen Serializer, Ganztag,
   UTC-Zeiten und Serienausnahmen prüfen. Ohne Bibliothek und
   bestandenen Nachweis den Timer nicht aktivieren.
5. Die beiden Units aus deploy/ nach /etc/systemd/system/ übernehmen
   und mit systemd-analyze verify prüfen. Timer zunächst deaktiviert
   lassen. Einmalig mit der eingeschriebenen Einstellung mode=provision
   den Dienst starten. Dies legt nur einen leeren, dedizierten Kalender
   an. Der lokale Bindungszustand wird vor dem Insert atomar geschrieben.
6. Den neuen Kalender in Google überprüfen: richtige Google-Identität,
   nur Eigentümer, nicht öffentlich, keine unbeabsichtigte Freigabe.
   Der Adapter prüft dieselbe ACL zusätzlich selbst. Dann im geschützten
   Konfigurationsfile mode=plan einstellen und Dienst erneut starten.
   Nur Mengen von Einfügungen, Änderungen, Löschungen und Konflikten
   erscheinen im Log. Keine Titel oder Kalender-ID.
7. Erst nach dieser Abnahme und ausdrücklicher Datenfreigabe
   calendar_privacy_confirmed=true und mode=sync einstellen.
   Einzelnen Lauf kontrollieren, echte Google-Kalenderanzeige
   überprüfen, danach Timer mit systemctl enable --now aktivieren.
   Ohne diese Schritte bleibt die Integration optional und abgeschaltet.

Die native Laufzeit verwendet LoadCredential und DynamicUser, private
StateDirectory, feste HTTPS-Ziele, keine Redirects oder Proxy-Variablen,
keine Google-Token in URLs/Argumenten, keine laufende App-Netzfreigabe.
Sie erfordert keinen neuen Scheduler außer dem einen optionalen nativen
Timer (15 Minuten plus Streuung nach dem letzten Lauf). Für große
ungewöhnliche Bestände Google-Kontingente vor Aktivierung prüfen;
keine bezahlte Stufe automatisch aktivieren. Der Standardbedarf eines
Familienkalenders rechtfertigt keine zusätzliche Abrechnung.

## Fehler, Konflikte, Widerruf und Wiederherstellung

Die Statusausgabe enthält nur Mengen und feste Fehlerklassen. HTTP 401/403:
Autorisierung klären; 409/412: Zielzustand prüfen; 429/5xx: keine schnelle
Wiederholschleife. Der nächste Timerlauf beginnt mit einer neuen vollständigen
Quell- und Zielprüfung. Bei einem blockierten Eintrag im privaten Google-UI
prüfen und ausdrücklich entscheiden, nicht den Cloud-Stand blind überschreiben.

Bei versehentlicher manueller Löschung einer weiterhin gewünschten
Projektion zunächst den Papierkorb **dieses** Google-Kalenders prüfen
(üblicherweise 30 Tage Wiederherstellbarkeit, siehe Google-Hilfe
https://support.google.com/calendar/answer/37113). Nur das exakt gewünschte
Ereignis wiederherstellen, anschließend Plan und Marker-/Konfliktprüfung.
Nicht wiederherstellen, wenn die lokale Freigabe inzwischen entzogen
wurde. Bei abgelaufenem Papierkorb oder fehlender eindeutiger Zuordnung
keine Generation manuell editieren. Die kontrollierte Rotation unten
ist der Rückfallweg; kein zusätzlicher automatischer Recovery-Schreiber.

Bei unklarem Kalender-Insert steht state.json auf provisioning. Nicht die
Datei löschen und nicht erneut provisionieren. Im eigenen Google-Konto den
gegebenenfalls erstellten Kalender anhand der exakten Beschreibung
"Familiengewebe shared projection v1: <connection>" identifizieren.
Die ID lokal aus der Kalenderkonfiguration übernehmen; mode=recover_provision
und recover_calendar_id im privaten Konfigurationsfile angeben. Der Adapter
verifiziert die Marker-/ID-Bindung über Google. Danach recover_calendar_id
entfernen und mode=plan verwenden. Wenn kein Kalender entstand, einen
definitiv terminalen Ausgang feststellen und erst dann eine bewusste neue
Provisionierung vornehmen. Keine automatische Neuanlage bei Zustandsverlust.

### Kontrollierte Rotation / fehlgeschlagene Provisionierung

Die Warnung vor der Kapazitätsgrenze ist eine Aufforderung zur Planung,
keine automatische Neuanlage. Bei erreichtem Limit, dauerhaft nicht
auflösbarem Tombstone oder endgültig abgelehnter Provisionierung:

1. Den optionalen Timer deaktivieren und den laufenden Dienst beenden;
   die eigene Anwendung unverändert lassen. Konfiguration und State
   gemeinsam in die vorhandene private verschlüsselte Sicherung aufnehmen.
2. Im autorisierten Google-Konto den exakt gebundenen sekundären
   Projektionskalender anhand von ID und Marker identifizieren. Bei
   unklarem Insert zuerst recover_provision verwenden. Einen alten
   Kalender nur nach ausdrücklicher Entscheidung des Eigentümers löschen,
   nachdem nicht verwaltete Einträge geprüft und ggf. separat gesichert
   wurden. Falls kein Kalender entstand, dies vor Neuaufnahme ausdrücklich
   feststellen. Keine fremden oder Hauptkalender löschen.
3. Alte CalDAV-/OAuth-Verbindung regulär widerrufen, alte private
   Bindungsdatei mit dem zugehörigen Zustand außerhalb des aktiven
   StateDirectory aufbewahren. Einen neuen leeren aktiven Zustand nur
   nach gesichertem terminalem Altzustand und neuer ausdrücklicher
   Einwilligung mit eigener Verbindungskennung bereitstellen; nicht
   alte Epochen in einen neuen Kalender kopieren.
4. Erneut provision, owner-only ACL, plan und ausdrückliche
   Sync-Freigabe abnehmen, erst dann Timer aktivieren. Bei einem
   datenschutzrelevanten Entzug während eines blockierten Betriebs
   die betroffene alte Kopie im gebundenen Google-Kalender unmittelbar
   manuell entfernen; die lokale Ablehnung alleine löscht keine Cloud-Daten.

Diese Rotation ist bewusst ein seltener, kontrollierter Eigentümerweg.
Keine automatische Löschung, keine pauschale Neuaufnahme bei API-Fehlern.

Vor produktiver Nutzung das geschützte Konfigurationsfile und die lokale
Bindung unter /var/lib/private/familiengewebe-google-calendar/ (tatsächlichen
StateDirectory-Pfad prüfen) in die vorhandene verschlüsselte unabhängige
Recovery aufnehmen. Die Datenbank allein enthält diese Bindung und das Löschgenerationsjournal
nicht. Nach Verlust oder veraltetem Restore nicht neu provisionieren und
keine alten Generationen rekonstruieren, solange der Zielzustand nicht
eindeutig abgeglichen ist.
Nach Wiederherstellung keinen alten widerrufenen Zugang reaktivieren;
separate lokale Geräte-/Google-Einwilligung regulär erneuern. Ein abweichender
Quellgeräte-/Client-Identifier ist keine automatische Wiederbindung.

Zum Stoppen Timer deaktivieren, bereits laufenden Dienst abwarten/stoppen,
CalDAV-Gerät und OAuth-Berechtigung unabhängig widerrufen. Den dedizierten
Google-Kalender bei gewünschter vollständiger Entfernung der bereits
übertragenen Daten nach Sichtprüfung regulär im Google-Konto löschen.
Nicht den Hauptkalender löschen. Familiengewebe bleibt unverändert nutzbar.

## Lesende externe Kalender: getrennte Entscheidung

Für Tagesplanung zunächst vorhandenen Google-Connector bei ausdrücklich
beauftragten einzelnen Abfragen nutzen. Für eine autonome Integration
prüfen, ob ein separates Read-only-Enrollment nur mit
calendar.events.freebusy genügt (Konflikte ohne Titel); bei tatsächlichem
Bedarf calendar.events.readonly und ausdrücklich erlaubte Kalender-IDs.
Keine Wiederverwendung des Schreib-Tokens, kein automatisches Importieren
in gemeinsame Definitionen, keine externe Ereignisidentität als lokale
Schreibberechtigung. Externe Daten nur in der persönlichen Ansicht des
zugeordneten Mitglieds mit Herkunft und Aktualitätsstatus; bei Ausfall
keine behauptete freie Zeit. Seriendetails und Einladungen bleiben
Google-Autorität. Erst bei nachgewiesenem Nutzen inkrementelle Spiegelung
mit vollständigem Page-Token-/Sync-Token- und 410-Resync-Vertrag.
Eine allgemeine bidirektionale Mutation ist ausdrücklich kein Bestandteil
dieser ersten Integration.

## Reproduzierbare Regression und echte Abnahme

    nix develop --offline --command python -B -m unittest tests.test_google_calendar -v

Die Tests verwenden den vorhandenen ICS-Serializer, synthetische Einträge und
simulierte Google-HTTP-Antworten. Sie sind kein Nachweis eines erteilten
Google-OAuth-Grants, eines echten Google-Kalenders oder einer Anzeige
auf einem Gerät. Eine produktive Abnahme erfordert zusätzlich den
tatsächlichen engen OAuth-Grant, privaten Zielkalender, realen Testlauf
mit synthetischen Daten, wiederholte idempotente Synchronisation,
Änderungs-/Widerrufsprüfung, Wiederfreigabe nach tatsächlichem Google-DELETE
(mit verbliebenem Tombstone), ACL-Negativtest mit einem ausdrücklich
autorisierten synthetischen Testkalender, Recovery und sichtbare Nutzeranzeige.
Google-Primärverträge:
https://developers.google.com/workspace/calendar/api/auth
https://developers.google.com/workspace/calendar/api/v3/reference/acl/list
https://developers.google.com/workspace/calendar/api/v3/reference/events
https://developers.google.com/workspace/calendar/api/guides/performance