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
  des Eigentümers erstellt, nicht über ein Servicekonto. OAuth ausschließlich
  mit Scope https://www.googleapis.com/auth/calendar.app.created.
  Kein ACL-Scope und kein automatisches Teilen. Jedes projizierte Ereignis
  hat Google-Sichtbarkeit private und keine automatisch zusätzlich
  erzeugten Erinnerungen, Gäste oder Einladungen. Der Eigentümer muss
  den Kalender in der Google-Oberfläche als nicht öffentlich prüfen.
  Mit dem engen Scope kann der Adapter spätere ACL-Änderungen nicht
  selbst beobachten; eine Freigabe privater Details ist damit nicht
  garantiert rückholbar. Keine öffentliche Freigabe konfigurieren.
- Stabile CalDAV-Vorkommensidentität (auch nach Verschieben einer
  Serienausnahme) ergibt eine deterministische Google-Ereignis-ID.
  Ganztag: exklusives Ende; Uhrzeit: derselbe absolute Zeitpunkt.
  Serien sind wie im bestehenden DAV-Vertrag einzelne Vorkommen, keine
  zweite Google-Serienautorität.
- Der private Google-Marker enthält nur Verbindungskennung und Digest
  der projizierten Felder. Kein zweiter lokaler Terminbestand und keine
  lokale Kopie von Titeln. Beim Abgleich vollständige paginierte
  Google-Liste, geschützte Änderung/Löschung mit If-Match, kein
  Überschreiben erkennbar extern bearbeiteter Ereignisse und kein
  Eingriff in unverwaltete Einträge. Namens-/Zeitänderung, Absage,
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
   Der tatsächliche Refresh-Scope muss genau dem einzigen verlangten
   Scope entsprechen. Das Ergebnis ist eine neue private JSON-Datei,
   noch kein Kalender und keine Übertragung. Die Datei enthält Secrets:
   nicht ausgeben, auch nicht zur Diagnose.
4. Über den vorhandenen autorisierten privaten Bereitstellungsweg die
   Datei auf dem Commonserver als root:root 0600 unter
   /etc/familiengewebe/google-calendar.json hinterlegen.
   Die freigegebene App-Revision in /opt/familiengewebe verwenden.
   Vor Installation nachweisen, dass /usr/bin/python3 die vorhandene
   icalendar-Bibliothek importieren kann (verifizierte Distribution /
   vorhandene Runtime; kein neuer Package-Manager oder Cloud-Dienst).
   Die Entwicklungs-/CI-Regressionen verwenden icalendar 7.3.2;
   abweichende Host-Version gegen die Quellprojektion prüfen.
5. Die beiden Units aus deploy/ nach /etc/systemd/system/ übernehmen
   und mit systemd-analyze verify prüfen. Timer zunächst deaktiviert
   lassen. Einmalig mit der eingeschriebenen Einstellung mode=provision
   den Dienst starten. Dies legt nur einen leeren, dedizierten Kalender
   an. Der lokale Bindungszustand wird vor dem Insert atomar geschrieben.
6. Den neuen Kalender in Google überprüfen: richtige Google-Identität,
   nicht öffentlich, keine unbeabsichtigte Freigabe. Dann im geschützten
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

Vor produktiver Nutzung das geschützte Konfigurationsfile und die lokale
Bindung unter /var/lib/private/familiengewebe-google-calendar/ (tatsächlichen
StateDirectory-Pfad prüfen) in die vorhandene verschlüsselte unabhängige
Recovery aufnehmen. Die Datenbank allein enthält diese Bindung nicht.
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
Änderungs-/Widerrufsprüfung, Recovery und sichtbare Nutzeranzeige.
