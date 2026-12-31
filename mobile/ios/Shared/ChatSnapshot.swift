import Foundation

enum ChatWidgetError: Error {
    case notEnabled
}

let familyWidgetChatOpenURL = URL(string: "familiengewebe://open-chat")!
let familyWidgetButlerOpenURL = URL(string: "familiengewebe://open-butler")!

func chatEndpoint(_ endpoint: URL) throws -> URL {
    let checked = try widgetEndpoint(endpoint.absoluteString)
    guard var parts = URLComponents(url: checked, resolvingAgainstBaseURL: false)
    else { throw FamilyError.invalidEndpoint }
    parts.path = "/api/v1/widget/chat/"
    guard let url = parts.url else { throw FamilyError.invalidEndpoint }
    return url
}

func familyChatURL(_ endpoint: URL, butler: Bool = false) throws -> URL {
    let home = try familyHomeURL(endpoint)
    guard var parts = URLComponents(url: home, resolvingAgainstBaseURL: false)
    else { throw FamilyError.invalidEndpoint }
    parts.queryItems = butler
        ? [URLQueryItem(name: "section", value: "chat"), URLQueryItem(name: "butler", value: "1")]
        : [URLQueryItem(name: "section", value: "chat")]
    guard let url = parts.url else { throw FamilyError.invalidEndpoint }
    return url
}

struct ChatWidgetMessage: Equatable {
    let id: String
    let sender: String
    let senderKind: String
    let body: String
    let hasPhoto: Bool
    let createdAt: Date?
}

struct ChatSnapshot: Equatable {
    let previewMode: String
    let unreadCount: Int
    let latestSender: String
    let latestAt: Date?
    let messages: [ChatWidgetMessage]
    let truncated: Bool

    func effectiveMode(localHidePreview: Bool) -> String {
        if previewMode == "off" { return "off" }
        if localHidePreview { return "count_only" }
        return previewMode
    }

    private struct Wire: Decodable {
        let schema_version: Int
        let display_zone: String
        let preview_mode: String
        let unread_count: Int
        let latest_sender: String?
        let latest_at: String?
        let messages: [WireMessage]?
        let truncated: Bool?
    }

    private struct WireMessage: Decodable {
        let id: String?
        let sender: String?
        let sender_kind: String?
        let body: String?
        let has_photo: Bool?
        let created_at: String?
    }

    private static func parseDate(_ raw: String?) -> Date? {
        guard let raw, !raw.isEmpty else { return nil }
        let withFrac = ISO8601DateFormatter()
        withFrac.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let parsed = withFrac.date(from: raw) { return parsed }
        let plain = ISO8601DateFormatter()
        plain.formatOptions = [.withInternetDateTime]
        return plain.date(from: raw)
    }

    static func parse(_ data: Data) throws -> ChatSnapshot {
        guard let wire = try? JSONDecoder().decode(Wire.self, from: data),
              wire.schema_version == 1,
              wire.display_zone == "Europe/Berlin",
              ["count_only", "sender", "preview"].contains(wire.preview_mode),
              wire.unread_count >= 0,
              (wire.messages?.count ?? 0) <= 10 else {
            throw FamilyError.invalidSnapshot
        }
        var items: [ChatWidgetMessage] = []
        if wire.preview_mode == "preview", let rawItems = wire.messages {
            for row in rawItems {
                let sender = (row.sender ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                let cleanSender = sender.isEmpty ? "Familienmitglied" : String(sender.prefix(60))
                let kind = row.sender_kind == "butler" ? "butler" : "member"
                let hasPhoto = row.has_photo == true
                let rawBody = (row.body ?? "")
                    .replacingOccurrences(of: #"\s+"#, with: " ", options: .regularExpression)
                    .trimmingCharacters(in: .whitespacesAndNewlines)
                let cleanBody = rawBody.isEmpty ? (hasPhoto ? "[Foto]" : "") : String(rawBody.prefix(160))
                if cleanBody.isEmpty { continue }
                items.append(ChatWidgetMessage(
                    id: row.id ?? "",
                    sender: cleanSender,
                    senderKind: kind,
                    body: cleanBody,
                    hasPhoto: hasPhoto,
                    createdAt: parseDate(row.created_at)
                ))
            }
        }
        let latestSender = (wire.preview_mode == "sender" || wire.preview_mode == "preview")
            ? String((wire.latest_sender ?? "").trimmingCharacters(in: .whitespacesAndNewlines).prefix(60))
            : ""
        return ChatSnapshot(
            previewMode: wire.preview_mode,
            unreadCount: wire.unread_count,
            latestSender: latestSender,
            latestAt: parseDate(wire.latest_at),
            messages: items,
            truncated: wire.truncated == true
        )
    }
}
