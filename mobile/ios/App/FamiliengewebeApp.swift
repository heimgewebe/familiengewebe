import SwiftUI
import WidgetKit

@main
struct FamiliengewebeApp: App {
    var body: some Scene {
        WindowGroup { DeviceSettingsView() }
    }
}

struct DeviceSettingsView: View {
    @Environment(\.openURL) private var openURL
    @State private var url = ""
    @State private var login = ""
    @State private var secret = ""
    @State private var status = "Nicht verbunden"
    @State private var busy = false
    @State private var connected = false

    var body: some View {
        NavigationStack {
            Form {
                if connected {
                    Section {
                        Button("Familiengewebe öffnen") { openFamily() }
                    }
                }
                Section("Gerätezugang") {
                    Text("Im Familiengewebe unter Einstellungen → Kalender- und Widget-Geräte verwalten → Native Widgets einen Gerätezugang anlegen. Nur gemeinsame Daten werden im Widget angezeigt.")
                    TextField("HTTPS-Widget-URL", text: $url)
                        .keyboardType(.URL).textInputAutocapitalization(.never).autocorrectionDisabled()
                    TextField("Gerätebenutzer", text: $login)
                        .textInputAutocapitalization(.never).autocorrectionDisabled()
                    SecureField("Gerätepasswort", text: $secret)
                    Button("Verbinden") { connect() }
                }
                Section("Status") {
                    Text(status)
                    Button("Widget aktualisieren") {
                        WidgetCenter.shared.reloadAllTimelines()
                        status = "Aktualisierung angefordert"
                    }
                    Button("Gerätezugang lokal entfernen", role: .destructive) {
                        do {
                            try DeviceStore.remove()
                            connected = false
                            WidgetCenter.shared.reloadAllTimelines()
                            status = "Nicht verbunden. Zugang bei Bedarf auch auf dem Server widerrufen."
                        } catch { status = "Gerätezugang konnte nicht entfernt werden" }
                    }
                }
                Section("Startbildschirm") {
                    Text("Familiengewebe über die Widget-Auswahl des iPad hinzufügen. Groß zeigt die nächsten sieben Tage als Agenda, extragroß als Wochenraster. Antippen öffnet die vollständige Web-App im Browser. iPadOS plant die Hintergrundaktualisierung.")
                }
            }
            .disabled(busy)
            .navigationTitle("Familiengewebe")
            .onAppear {
                connected = DeviceStore.read() != nil
                status = connected ? "Gerätezugang gespeichert" : "Nicht verbunden"
            }
            .onOpenURL { incoming in
                // No caller-supplied host, path, query or login is accepted.
                if incoming == familyWidgetOpenURL { openFamily() }
                else if incoming == familyWidgetChatOpenURL { openChat(butler: false) }
                else if incoming == familyWidgetButlerOpenURL { openChat(butler: true) }
            }
        }
    }

    private func openFamily() {
        guard let config = DeviceStore.read(), let home = try? familyHomeURL(config.url) else {
            connected = false
            status = "Bitte zuerst Gerätezugang einrichten"
            return
        }
        // Regular browser authentication remains independent of widget access.
        openURL(home)
    }

    private func openChat(butler: Bool) {
        guard let config = DeviceStore.read(), let target = try? familyChatURL(config.url, butler: butler) else {
            connected = false
            status = "Bitte zuerst Gerätezugang einrichten"
            return
        }
        openURL(target)
    }

    private func connect() {
        let config: DeviceConfiguration
        do {
            config = try DeviceConfiguration(url: url, login: login, secret: secret)
        } catch {
            status = "Ungültige Zugangsdaten oder URL"
            return
        }
        busy = true
        status = "Verbindung wird geprüft"
        Task { @MainActor in
            defer { busy = false }
            do {
                _ = try await FamilyClient.fetch(config)
                try DeviceStore.save(config)
                connected = true
                url = ""; login = ""; secret = ""
                WidgetCenter.shared.reloadAllTimelines()
                status = "Verbunden – Widget-Aktualisierung angefordert"
            } catch FamilyError.unauthorized {
                status = "Gerätezugang ungültig oder widerrufen"
            } catch {
                status = "Verbindung oder Keychain nicht verfügbar"
            }
        }
    }
}
