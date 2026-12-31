import SwiftUI
import WidgetKit

struct ChatWidgetEntry: TimelineEntry {
    let date: Date
    let snapshot: ChatSnapshot?
    let fetchedAt: Date?
    let status: String
}

struct FamilyChatProvider: TimelineProvider {
    func placeholder(in context: Context) -> ChatWidgetEntry {
        ChatWidgetEntry(date: Date(), snapshot: nil, fetchedAt: nil, status: "Familiengespräch")
    }

    func getSnapshot(in context: Context, completion: @escaping (ChatWidgetEntry) -> Void) {
        if context.isPreview {
            completion(ChatWidgetEntry(date: Date(), snapshot: nil, fetchedAt: nil,
                                       status: "Familiengespräch · Gerätezugang in der App einrichten"))
            return
        }
        load { completion($0.first ?? placeholder(in: context)) }
    }

    func getTimeline(in context: Context, completion: @escaping (Timeline<ChatWidgetEntry>) -> Void) {
        load { entries in
            let next = Date().addingTimeInterval(30 * 60)
            completion(Timeline(entries: entries, policy: .after(next)))
        }
    }

    private func load(finish: @escaping ([ChatWidgetEntry]) -> Void) {
        guard let config = DeviceStore.read() else {
            finish([ChatWidgetEntry(date: Date(), snapshot: nil, fetchedAt: nil,
                                    status: "Nicht verbunden. Gerätezugang in der App einrichten.")])
            return
        }
        Task {
            let now = Date()
            do {
                let data = try await FamilyClient.fetchChat(config)
                let expired = ChatWidgetEntry(date: now.addingTimeInterval(60 * 60), snapshot: nil, fetchedAt: nil,
                                              status: "Daten veraltet – bitte aktualisieren")
                finish([ChatWidgetEntry(date: now, snapshot: data, fetchedAt: now, status: "Aktualisiert"), expired])
            } catch FamilyError.unauthorized {
                finish([ChatWidgetEntry(date: now, snapshot: nil, fetchedAt: nil,
                                        status: "Gerätezugang ungültig oder widerrufen")])
            } catch ChatWidgetError.notEnabled {
                finish([ChatWidgetEntry(date: now, snapshot: nil, fetchedAt: nil,
                                        status: "Gesprächs-Widget unter Gerätezugänge freischalten")])
            } catch {
                finish([ChatWidgetEntry(date: now, snapshot: nil, fetchedAt: nil,
                                        status: "Familiengespräch nicht erreichbar")])
            }
        }
    }
}

struct FamilyChatWidgetView: View {
    @Environment(\.widgetFamily) private var family
    let entry: ChatWidgetEntry

    private func formatTime(_ date: Date?) -> String {
        guard let date else { return "" }
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "de_DE")
        formatter.timeZone = TimeZone(identifier: "Europe/Berlin")
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = formatter.timeZone
        formatter.dateFormat = calendar.isDate(date, inSameDayAs: entry.date) ? "HH:mm" : "dd.MM. HH:mm"
        return formatter.string(from: date)
    }

    private var rowLimit: Int {
        switch family {
        case .systemSmall: return 1
        case .systemMedium: return 2
        case .systemLarge: return 5
        default: return 6
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text("Familiengespräch").font(.headline).lineLimit(1)
                Spacer(minLength: 0)
                if let snap = entry.snapshot, snap.unreadCount > 0, snap.previewMode != "off" {
                    Text("\(snap.unreadCount) neu")
                        .font(.caption2.weight(.bold))
                        .padding(.horizontal, 6).padding(.vertical, 2)
                        .background(Color.accentColor, in: Capsule())
                        .foregroundStyle(.white)
                }
            }
            if let snap = entry.snapshot {
                Group {
                    if snap.previewMode == "off" {
                        Text("Nachrichten auf dem Startbildschirm ausgeblendet.")
                            .font(.caption).foregroundStyle(.secondary)
                    } else if snap.previewMode == "count_only" || snap.previewMode == "sender" {
                        Text(snap.unreadCount > 0 ? "\(snap.unreadCount) ungelesene Nachrichten" : "Keine ungelesenen Nachrichten")
                            .font(.caption.weight(.semibold))
                        if snap.previewMode == "sender", !snap.latestSender.isEmpty {
                            Text("Zuletzt: \(snap.latestSender) \(formatTime(snap.latestAt))")
                                .font(.caption2).foregroundStyle(.secondary)
                        } else if snap.latestAt != nil {
                            Text("Letzte Nachricht: \(formatTime(snap.latestAt))")
                                .font(.caption2).foregroundStyle(.secondary)
                        }
                    } else if snap.messages.isEmpty {
                        Text("Noch keine Nachrichten.").font(.caption).foregroundStyle(.secondary)
                    } else {
                        VStack(alignment: .leading, spacing: 4) {
                            ForEach(Array(snap.messages.suffix(rowLimit).enumerated()), id: \.offset) { _, msg in
                                VStack(alignment: .leading, spacing: 1) {
                                    HStack {
                                        Text(msg.sender).font(.caption2.weight(.bold)).lineLimit(1)
                                        Spacer(minLength: 0)
                                        Text(formatTime(msg.createdAt)).font(.caption2).foregroundStyle(.secondary)
                                    }
                                    Text(msg.body).font(.caption).lineLimit(2)
                                }
                                .padding(5)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .background(Color.accentColor.opacity(msg.senderKind == "butler" ? 0.14 : 0.08),
                                            in: RoundedRectangle(cornerRadius: 6))
                            }
                        }
                    }
                }
                .privacySensitive()
            } else {
                Text(entry.status).font(.caption).foregroundStyle(.secondary).lineLimit(3)
            }
            Spacer(minLength: 0)
            if family == .systemSmall {
                // iOS WidgetKit systemSmall supports only a single widget-wide tap target (widgetURL).
                Text("Gespräch öffnen")
                    .font(.caption2.weight(.semibold))
                    .padding(.horizontal, 8).padding(.vertical, 4)
                    .background(Color.accentColor.opacity(0.15), in: RoundedRectangle(cornerRadius: 6))
            } else {
                HStack(spacing: 8) {
                    Link(destination: familyWidgetChatOpenURL) {
                        Text("Gespräch öffnen")
                            .font(.caption2.weight(.semibold))
                            .padding(.horizontal, 8).padding(.vertical, 4)
                            .background(Color.accentColor.opacity(0.15), in: RoundedRectangle(cornerRadius: 6))
                    }
                    Spacer(minLength: 0)
                    Link(destination: familyWidgetButlerOpenURL) {
                        Text("Butler")
                            .font(.caption2.weight(.bold))
                            .padding(.horizontal, 9).padding(.vertical, 4)
                            .background(Color.accentColor, in: RoundedRectangle(cornerRadius: 6))
                            .foregroundStyle(.white)
                    }
                }
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .containerBackground(for: .widget) { Color(uiColor: .secondarySystemBackground) }
        .widgetURL(familyWidgetChatOpenURL)
    }
}

struct FamilienChatWidget: Widget {
    var body: some WidgetConfiguration {
        StaticConfiguration(kind: "Familiengewebe.FamilyChat", provider: FamilyChatProvider()) { entry in
            FamilyChatWidgetView(entry: entry)
        }
        .configurationDisplayName("Familiengespräch")
        .description("Letzte gemeinsame Haushaltsnachrichten sowie direkter Einstieg in Gespräch und Butler.")
        .supportedFamilies([.systemSmall, .systemMedium, .systemLarge, .systemExtraLarge])
    }
}
