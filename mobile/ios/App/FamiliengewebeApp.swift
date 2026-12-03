import SwiftUI
import WidgetKit

@main
struct FamiliengewebeApp: App {
    var body: some Scene {
        WindowGroup { DeviceSettingsView() }
    }
}

struct DeviceSettingsView: View {
    @State private var url = ""
    @State private var login = ""
    @State private var secret = ""
    @State private var status = "Nicht verbunden"
    @State private var busy = false

    var body: some View {
        NavigationStack {
            Form {
                Section("Gerätezugang") {
                    Text("Im Familiengewebe unter Gerätezugänge → Native Widgets anmelden. Nur gemeinsame Daten werden im Widget angezeigt.")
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
                            WidgetCenter.shared.reloadAllTimelines()
                            status = "Nicht verbunden. Zugang bei Bedarf auch auf dem Server widerrufen."
                        } catch { status = "Gerätezugang konnte nicht entfernt werden" }
                    }
                }
                Section("Startbildschirm") {
                    Text("Familiengewebe über die Widget-Auswahl des iPad hinzufügen. iPadOS plant die Hintergrundaktualisierung. Das Widget zeigt den letzten Abrufzeitpunkt.")
                }
            }
            .disabled(busy)
            .navigationTitle("Familiengewebe")
            .onAppear {
                status = DeviceStore.read() == nil ? "Nicht verbunden" : "Gerätezugang gespeichert"
            }
        }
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
