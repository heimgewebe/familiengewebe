import SwiftUI
import WidgetKit

struct FamilyEntry: TimelineEntry {
    let date: Date
    let snapshot: SnapshotSummary?
    let status: String
}

struct FamilyProvider: TimelineProvider {
    func placeholder(in context: Context) -> FamilyEntry {
        let now = Date()
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "Europe/Berlin")!
        let start = calendar.startOfDay(for: now)
        let days = (0..<7).compactMap { offset -> FamilyCalendarDay? in
            guard let date = calendar.date(byAdding: .day, value: offset, to: start) else { return nil }
            let entries: [FamilyCalendarItem]
            switch offset {
            case 0: entries = [.init(title: "Wochenmarkt", time: "10:00"), .init(title: "Besuch", time: "15:00")]
            case 2: entries = [.init(title: "Sport", time: "16:30")]
            case 4: entries = [.init(title: "Ausflug", time: "Ganztägig")]
            default: entries = []
            }
            return FamilyCalendarDay(date: date, entries: entries)
        }
        return FamilyEntry(date: now, snapshot: SnapshotSummary(
            events: ["10:00 · Beispieltermin"], tasks: ["Beispielaufgabe"],
            shopping: ["Beispieleinkauf"], incomplete: false, calendarDays: days), status: "Vorschau")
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

    private var isCalendar: Bool {
        family == .systemLarge || family == .systemExtraLarge
    }

    private func dateLabel(_ date: Date, format: String) -> String {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "de_DE")
        formatter.timeZone = TimeZone(identifier: "Europe/Berlin")
        formatter.dateFormat = format
        return formatter.string(from: date)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 7) {
            HStack(alignment: .firstTextBaseline) {
                Text(isCalendar ? "Familienkalender" : "Familiengewebe")
                    .font(.headline)
                Spacer(minLength: 0)
                if isCalendar {
                    Image(systemName: "arrow.up.right").font(.caption)
                        .foregroundStyle(.secondary).accessibilityHidden(true)
                }
            }
            if let data = entry.snapshot {
                if isCalendar {
                    let days = data.widgetCalendarDays
                    VStack(alignment: .leading, spacing: 6) {
                        if let first = days.first, let last = days.last {
                            Text(dateLabel(first.date, format: "d. MMM") + " – " +
                                 dateLabel(last.date, format: "d. MMM yyyy"))
                                .font(.caption).foregroundStyle(.secondary)
                        }
                        if family == .systemExtraLarge {
                            weekColumns(days)
                        } else {
                            agenda(days)
                        }
                        Spacer(minLength: 0)
                        Text("Stand: " + timestamp + (data.incomplete ? " · unvollständig" : ""))
                            .font(.caption2).foregroundStyle(.secondary).lineLimit(1)
                    }
                    .privacySensitive()
                } else {
                    VStack(alignment: .leading, spacing: 5) {
                        Text("Stand: " + timestamp + (data.incomplete ? " · unvollständig" : ""))
                            .font(.caption2).foregroundStyle(.secondary).lineLimit(2)
                        Text("Termine \(data.events.count) · Aufgaben \(data.tasks.count) · Einkauf \(data.shopping.count)")
                            .font(.caption).lineLimit(2)
                        if family == .systemSmall {
                            Text(data.events.first ?? data.tasks.first ?? data.shopping.first ?? "Keine gemeinsamen Einträge")
                                .font(.caption).lineLimit(2)
                        } else {
                            HStack(alignment: .top) {
                                group("Termine", data.events, count: 1)
                                group("Aufgaben", data.tasks, count: 1, colors: data.taskColors)
                                group("Einkauf", data.shopping, count: 1, colors: data.shoppingColors)
                            }
                        }
                    }
                    .privacySensitive()
                }
            } else {
                Text(entry.status).font(.caption).lineLimit(3)
            }
            if !isCalendar || entry.snapshot == nil { Spacer(minLength: 0) }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .containerBackground(for: .widget) { Color(uiColor: .secondarySystemBackground) }
        .widgetURL(familyWidgetOpenURL)
    }

    private func agenda(_ days: [FamilyCalendarDay]) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            ForEach(Array(days.enumerated()), id: \.offset) { index, day in
                HStack(spacing: 8) {
                    Text(dateLabel(day.date, format: "EE dd.MM."))
                        .font(.caption2.weight(index == 0 ? .bold : .medium))
                        .monospacedDigit()
                        .foregroundStyle(index == 0 ? Color.accentColor : Color.primary)
                        .frame(width: 72, alignment: .leading)
                    if let first = day.entries.first {
                        Text(first.time).font(.caption2).foregroundStyle(.secondary).lineLimit(1)
                        Text(first.title).font(.caption.weight(.medium)).lineLimit(1)
                        Spacer(minLength: 0)
                        if day.entries.count > 1 {
                            Text("+\(day.entries.count - 1)").font(.caption2)
                                .foregroundStyle(.secondary)
                                .accessibilityLabel("Weitere Termine: \(day.entries.count - 1)")
                        }
                    } else {
                        Text("Frei").font(.caption2).foregroundStyle(.secondary)
                        Spacer(minLength: 0)
                    }
                }
                .padding(.vertical, 3)
                .accessibilityElement(children: .combine)
                if index + 1 < days.count { Divider() }
            }
        }
    }

    private func weekColumns(_ days: [FamilyCalendarDay]) -> some View {
        HStack(alignment: .top, spacing: 5) {
            ForEach(Array(days.enumerated()), id: \.offset) { index, day in
                VStack(alignment: .leading, spacing: 5) {
                    VStack(alignment: .leading, spacing: 1) {
                        Text(dateLabel(day.date, format: "EE")).font(.caption2)
                        Text(dateLabel(day.date, format: "d.")).font(.title2.weight(.semibold))
                    }
                    .foregroundStyle(index == 0 ? Color.accentColor : Color.primary)
                    .padding(.bottom, 3)
                    ForEach(Array(day.entries.prefix(3).enumerated()), id: \.offset) { _, item in
                        VStack(alignment: .leading, spacing: 2) {
                            Text(item.time).font(.caption2).foregroundStyle(.secondary).lineLimit(1)
                            Text(item.title).font(.caption2.weight(.medium)).lineLimit(2)
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(4)
                        .background(Color.accentColor.opacity(0.10), in: RoundedRectangle(cornerRadius: 5))
                    }
                    if day.entries.count > 3 {
                        Text("+\(day.entries.count - 3)").font(.caption2).foregroundStyle(.secondary)
                            .accessibilityLabel("Weitere Termine: \(day.entries.count - 3)")
                    } else if day.entries.isEmpty {
                        Text("–").font(.caption2).foregroundStyle(.secondary)
                    }
                    Spacer(minLength: 0)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            }
        }
    }

    private func group(_ label: String, _ values: [String], count: Int, colors: [UInt32?] = []) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(label).font(.caption).bold()
            if values.isEmpty {
                Text("–").font(.caption2)
            } else {
                ForEach(Array(values.prefix(count).enumerated()), id: \.offset) { index, value in
                    HStack(spacing: 4) {
                        if index < colors.count, let rgb = colors[index] {
                            Circle().fill(Color(red: Double((rgb >> 16) & 255) / 255,
                                green: Double((rgb >> 8) & 255) / 255, blue: Double(rgb & 255) / 255))
                                .frame(width: 8, height: 8).accessibilityHidden(true)
                        }
                        Text(value).font(.caption2).lineLimit(2)
                    }
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

struct FamilienWidget: Widget {
    var body: some WidgetConfiguration {
        StaticConfiguration(kind: "Familiengewebe.SharedOverview", provider: FamilyProvider()) { entry in
            FamilyWidgetView(entry: entry)
        }
        .configurationDisplayName("Familiengewebe")
        .description("Kalender für die nächsten sieben Tage (groß und extragroß); gemeinsame Übersicht (klein und mittel).")
        .supportedFamilies([.systemSmall, .systemMedium, .systemLarge, .systemExtraLarge])
    }
}

@main
struct FamilienWidgetBundle: WidgetBundle {
    var body: some Widget {
        FamilienWidget()
        FamilienChatWidget()
    }
}
