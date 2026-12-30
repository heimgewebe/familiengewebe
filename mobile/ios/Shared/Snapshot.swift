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

// The widget launches only a fixed in-app action. Browser navigation is
// derived from the validated endpoint, never from arbitrary incoming URLs.
let familyWidgetOpenURL = URL(string: "familiengewebe://open")!

func familyHomeURL(_ endpoint: URL) throws -> URL {
    let checked = try widgetEndpoint(endpoint.absoluteString)
    guard var parts = URLComponents(url: checked, resolvingAgainstBaseURL: false)
    else { throw FamilyError.invalidEndpoint }
    parts.path = "/"
    guard let home = parts.url else { throw FamilyError.invalidEndpoint }
    return home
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

struct FamilyCalendarItem: Equatable {
    let title: String
    let time: String
}

struct FamilyCalendarDay: Equatable {
    let date: Date
    let entries: [FamilyCalendarItem]
}

struct SnapshotSummary: Equatable {
    let events: [String]
    let tasks: [String]
    let shopping: [String]
    let taskColors: [UInt32?]
    let shoppingColors: [UInt32?]
    let incomplete: Bool
    let calendarDays: [FamilyCalendarDay]

    // Both the widget's range label and its layouts use this same projection.
    var widgetCalendarDays: [FamilyCalendarDay] { Array(calendarDays.prefix(7)) }

    init(events: [String], tasks: [String], shopping: [String], incomplete: Bool,
         calendarDays: [FamilyCalendarDay] = [], taskColors: [UInt32?] = [], shoppingColors: [UInt32?] = []) {
        self.events = events
        self.tasks = tasks
        self.shopping = shopping
        self.taskColors = taskColors
        self.shoppingColors = shoppingColors
        self.incomplete = incomplete
        self.calendarDays = calendarDays
    }

    private struct Wire: Decodable {
        let schema_version: Int
        let display_zone: String
        let from: String
        let to_exclusive: String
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
        let end: String?
        let start_at: String?
        let quantity: String?
        let assignment: Assignment?
    }
    private struct Assignment: Decodable {
        let state: String
        let label: String
        let color: String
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
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "Europe/Berlin")!
        let dayFormat = DateFormatter()
        dayFormat.calendar = calendar
        dayFormat.locale = Locale(identifier: "en_US_POSIX")
        dayFormat.timeZone = calendar.timeZone
        dayFormat.dateFormat = "yyyy-MM-dd"
        dayFormat.isLenient = false
        func day(_ input: String?) throws -> Date {
            guard let input, input.count == 10, let value = dayFormat.date(from: input),
                  dayFormat.string(from: value) == input else { throw FamilyError.invalidSnapshot }
            return value
        }
        let first = try day(wire.from)
        let end = try day(wire.to_exclusive)
        guard let count = calendar.dateComponents([.day], from: first, to: end).day,
              [1, 7, 31].contains(count) else { throw FamilyError.invalidSnapshot }
        let clock = DateFormatter()
        clock.locale = Locale(identifier: "de_DE")
        clock.timeZone = calendar.timeZone
        clock.dateFormat = "HH:mm"
        var dates: [Date] = []
        var entries = Array(repeating: [FamilyCalendarItem](), count: count)
        for offset in 0..<count {
            guard let date = calendar.date(byAdding: .day, value: offset, to: first)
            else { throw FamilyError.invalidSnapshot }
            dates.append(date)
        }

        let events = try wire.events.items.map { item -> String in
            guard let allDay = item.all_day else { throw FamilyError.invalidSnapshot }
            let start = try day(item.start)
            let exclusiveEnd = try day(item.end)
            guard exclusiveEnd > start, exclusiveEnd > first, start < end
            else { throw FamilyError.invalidSnapshot }
            let name = try title(item)
            let label: String
            let time: String
            if allDay {
                label = dayFormat.string(from: start)
                time = "Ganztägig"
            } else {
                guard let raw = item.start_at, let instant = iso.date(from: raw) ?? isoFractional.date(from: raw),
                      calendar.isDate(instant, inSameDayAs: start)
                else { throw FamilyError.invalidSnapshot }
                label = berlin.string(from: instant)
                time = clock.string(from: instant)
            }
            for (index, date) in dates.enumerated() where start <= date && date < exclusiveEnd {
                entries[index].append(FamilyCalendarItem(title: name,
                    time: allDay || date == start ? time : "Fortsetzung"))
            }
            return String((label + " · " + name).prefix(250))
        }
        func assignedTitle(_ item: Item, _ name: String) -> String {
            guard let assignment = item.assignment,
                  ["assigned", "unassigned", "unavailable"].contains(assignment.state) else { return name }
            let label = String(assignment.label.replacingOccurrences(of: #"\s+"#, with: " ",
                options: .regularExpression).trimmingCharacters(in: .whitespacesAndNewlines).prefix(60))
            return label.isEmpty ? name : label + " · " + name
        }
        func assignmentColor(_ item: Item) -> UInt32? {
            guard let assignment = item.assignment, assignment.state == "assigned",
                  assignment.color.range(of: #"^#[0-9a-fA-F]{6}$"#, options: .regularExpression) != nil
            else { return nil }
            return UInt32(assignment.color.dropFirst(), radix: 16)
        }
        let tasks = try wire.tasks.items.map { String(assignedTitle($0, try title($0)).prefix(250)) }
        let shopping = try wire.shopping.items.map { item -> String in
            let name = try title(item)
            guard let quantity = item.quantity, quantity.unicodeScalars.count <= 100
            else { throw FamilyError.invalidSnapshot }
            return String(assignedTitle(item, quantity.isEmpty ? name : name + " · " + quantity).prefix(250))
        }
        return SnapshotSummary(events: events, tasks: tasks, shopping: shopping,
            incomplete: groups.contains(where: { $0.truncated }) || (wire.events.invalid_count ?? 0) > 0,
            calendarDays: zip(dates, entries).map { FamilyCalendarDay(date: $0.0, entries: $0.1) },
            taskColors: wire.tasks.items.map(assignmentColor), shoppingColors: wire.shopping.items.map(assignmentColor))
    }
}
