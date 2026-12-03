import SwiftUI
import WidgetKit

struct FamilyEntry: TimelineEntry {
    let date: Date
    let snapshot: SnapshotSummary?
    let status: String
}

struct FamilyProvider: TimelineProvider {
    func placeholder(in context: Context) -> FamilyEntry {
        FamilyEntry(date: .now, snapshot: SnapshotSummary(
            events: ["10:00 · Beispieltermin"], tasks: ["Beispielaufgabe"],
            shopping: ["Beispieleinkauf"], incomplete: false), status: "Vorschau")
    }

    func getSnapshot(in context: Context, completion: @escaping (FamilyEntry) -> Void) {
        completion(context.isPreview ? placeholder(in: context) :
            FamilyEntry(date: .now, snapshot: nil, status: "Widget-Aktualisierung ausstehend"))
    }

    func getTimeline(in context: Context, completion: @escaping (Timeline<FamilyEntry>) -> Void) {
        Task {
            let config = DeviceStore.read()
            var data: SnapshotSummary?
            var status = "Nicht verbunden"
            if let config {
                do {
                    data = try await FamilyClient.fetch(config)
                    status = "Aktualisiert"
                } catch FamilyError.unauthorized {
                    status = "Gerätezugang ungültig oder widerrufen"
                } catch {
                    status = "Verbindung nicht verfügbar"
                }
                if DeviceStore.read()?.generation != config.generation {
                    data = nil
                    status = "Gerätezugang geändert"
                }
            }
            let now = Date()
            let current = FamilyEntry(date: now, snapshot: data, status: status)
            // WidgetKit may postpone refresh. An explicit no-data expiration
            // entry prevents stale content being treated as an indefinite timeline.
            let expiry = FamilyEntry(date: now.addingTimeInterval(3600), snapshot: nil,
                                     status: "Daten veraltet – bitte aktualisieren")
            completion(Timeline(entries: data == nil ? [current] : [current, expiry],
                                policy: .after(now.addingTimeInterval(1800))))
        }
    }
}

struct FamilyWidgetView: View {
    let entry: FamilyEntry
    @Environment(\.widgetFamily) private var family

    private var timestamp: String {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "de_DE")
        formatter.timeZone = TimeZone(identifier: "Europe/Berlin")
        formatter.dateFormat = "dd.MM. HH:mm"
        return formatter.string(from: entry.date)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            Text("Familiengewebe").font(.headline)
            if let data = entry.snapshot {
                VStack(alignment: .leading, spacing: 5) {
                    Text("Stand: " + timestamp + (data.incomplete ? " · unvollständig" : ""))
                        .font(.caption2).foregroundStyle(.secondary).lineLimit(2)
                    Text("Termine \(data.events.count) · Aufgaben \(data.tasks.count) · Einkauf \(data.shopping.count)")
                        .font(.caption).lineLimit(2)
                    if family == .systemSmall {
                        Text(data.events.first ?? data.tasks.first ?? data.shopping.first ?? "Keine gemeinsamen Einträge")
                            .font(.caption).lineLimit(2)
                    } else if family == .systemMedium {
                        HStack(alignment: .top) {
                            group("Termine", data.events, count: 1)
                            group("Aufgaben", data.tasks, count: 1)
                            group("Einkauf", data.shopping, count: 1)
                        }
                    } else {
                        group("Termine", data.events, count: 3)
                        group("Aufgaben", data.tasks, count: 3)
                        group("Einkauf", data.shopping, count: 3)
                    }
                }
                .privacySensitive()
            } else {
                Text(entry.status).font(.caption).lineLimit(3)
            }
            Spacer(minLength: 0)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .containerBackground(for: .widget) { Color(uiColor: .secondarySystemBackground) }
    }

    private func group(_ label: String, _ values: [String], count: Int) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(label).font(.caption).bold()
            if values.isEmpty {
                Text("–").font(.caption2)
            } else {
                ForEach(Array(values.prefix(count).enumerated()), id: \.offset) { _, value in
                    Text(value).font(.caption2).lineLimit(2)
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

@main
struct FamilienWidget: Widget {
    var body: some WidgetConfiguration {
        StaticConfiguration(kind: "Familiengewebe.SharedOverview", provider: FamilyProvider()) { entry in
            FamilyWidgetView(entry: entry)
        }
        .configurationDisplayName("Familiengewebe")
        .description("Gemeinsame Termine, offene Aufgaben und Einkäufe")
        .supportedFamilies([.systemSmall, .systemMedium, .systemLarge, .systemExtraLarge])
    }
}
