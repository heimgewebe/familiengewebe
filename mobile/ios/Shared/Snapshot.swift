import Foundation

enum FamilyError: Error {
    case invalidEndpoint, invalidCredential, invalidSnapshot, unauthorized, unavailable
}

func widgetEndpoint(_ input: String) throws -> URL {
    guard let parts = URLComponents(string: input.trimmingCharacters(in: .whitespacesAndNewlines)),
          parts.scheme == "https", let host = parts.host, !host.isEmpty,
          parts.user == nil, parts.password == nil, parts.query == nil, parts.fragment == nil,
          parts.percentEncodedPath == "/api/v1/widget/snapshot/",
          parts.port.map({ (1...65535).contains($0) }) ?? true,
          let url = parts.url else { throw FamilyError.invalidEndpoint }
    return url
}

struct DeviceConfiguration: Codable, Equatable {
    let url: URL
    let login: String
    let secret: String
    let generation: UUID

    init(url: String, login: String, secret: String) throws {
        self.url = try widgetEndpoint(url)
        let login = login.trimmingCharacters(in: .whitespacesAndNewlines)
        guard login.range(of: #"^device-[0-9a-f]{32}$"#, options: .regularExpression) != nil,
              secret.range(of: #"^[A-Za-z0-9_-]{43}$"#, options: .regularExpression) != nil,
              login.utf8.count == 39, secret.utf8.count == 43 else { throw FamilyError.invalidCredential }
        self.login = login
        self.secret = secret
        self.generation = UUID()
    }
}

struct SnapshotSummary: Equatable {
    let events: [String]
    let tasks: [String]
    let shopping: [String]
    let incomplete: Bool

    private struct Wire: Decodable {
        let schema_version: Int
        let display_zone: String
        let events: Group
        let tasks: Group
        let shopping: Group
    }
    private struct Group: Decodable {
        let items: [Item]
        let truncated: Bool
        let invalid_count: Int?
    }
    private struct Item: Decodable {
        let title: String
        let all_day: Bool?
        let start: String?
        let start_at: String?
        let quantity: String?
    }

    static func parse(_ data: Data) throws -> SnapshotSummary {
        let wire = try JSONDecoder().decode(Wire.self, from: data)
        let groups = [wire.events, wire.tasks, wire.shopping]
        guard wire.schema_version == 1, wire.display_zone == "Europe/Berlin",
              groups.allSatisfy({ $0.items.count <= 50 }) else { throw FamilyError.invalidSnapshot }
        func title(_ item: Item) throws -> String {
            guard item.title.unicodeScalars.count <= 200 else { throw FamilyError.invalidSnapshot }
            return item.title.replacingOccurrences(of: #"\s+"#, with: " ", options: .regularExpression)
        }
        let iso = ISO8601DateFormatter()
        let isoFractional = ISO8601DateFormatter()
        isoFractional.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        let berlin = DateFormatter()
        berlin.locale = Locale(identifier: "de_DE")
        berlin.timeZone = TimeZone(identifier: "Europe/Berlin")
        berlin.dateFormat = "dd.MM. HH:mm"
        let events = try wire.events.items.map { item -> String in
            guard let allDay = item.all_day else { throw FamilyError.invalidSnapshot }
            let date: String
            if allDay {
                guard let start = item.start, start.count == 10 else { throw FamilyError.invalidSnapshot }
                date = start
            } else {
                guard let start = item.start_at, let instant = iso.date(from: start) ?? isoFractional.date(from: start)
                else { throw FamilyError.invalidSnapshot }
                date = berlin.string(from: instant)
            }
            return String((date + " · " + (try title(item))).prefix(250))
        }
        let tasks = try wire.tasks.items.map(title)
        let shopping = try wire.shopping.items.map { item -> String in
            let name = try title(item)
            guard let quantity = item.quantity, quantity.unicodeScalars.count <= 100
            else { throw FamilyError.invalidSnapshot }
            return String((quantity.isEmpty ? name : name + " · " + quantity).prefix(250))
        }
        return SnapshotSummary(events: events, tasks: tasks, shopping: shopping,
            incomplete: groups.contains(where: { $0.truncated }) || (wire.events.invalid_count ?? 0) > 0)
    }
}
