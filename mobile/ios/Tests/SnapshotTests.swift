import Foundation
import XCTest
@testable import FamilyShared

final class SnapshotTests: XCTestCase {
    func testEndpoint() throws {
        XCTAssertEqual(try widgetEndpoint("https://family.invalid/api/v1/widget/snapshot/").host, "family.invalid")
        for value in ["http://family.invalid/api/v1/widget/snapshot/",
                      "https://family.invalid/api/v1/widget/snapshot/?token=x",
                      "https://user@family.invalid/api/v1/widget/snapshot/",
                      "https://family.invalid/api/v1/widget/snapshot/#a",
                      "https://family.invalid/dav/"] {
            XCTAssertThrowsError(try widgetEndpoint(value))
        }
        XCTAssertThrowsError(try DeviceConfiguration(url: "https://family.invalid/api/v1/widget/snapshot/",
            login: "alice", secret: "x"))
    }

    private func wire(title: String = "Termin", schema: Int = 1) throws -> Data {
        try JSONSerialization.data(withJSONObject: [
            "schema_version": schema, "display_zone": "Europe/Berlin",
            "from": "2027-01-02", "to_exclusive": "2027-01-09",
            "events": ["items": [["title": title, "all_day": false, "start": "2027-01-02",
                                "end": "2027-01-03", "start_at": "2027-01-02T08:30:00Z"]],
                       "truncated": false, "invalid_count": 0],
            "tasks": ["items": [["title": "Aufgabe"]], "truncated": true],
            "shopping": ["items": [["title": "Milch", "quantity": "2 l"]], "truncated": false]
        ])
    }

    func testProjectionAndUnicode() throws {
        let title = String(repeating: "a", count: 199) + "📅"
        let snapshot = try SnapshotSummary.parse(wire(title: title))
        XCTAssertEqual(snapshot.events, ["02.01. 09:30 · " + title])
        XCTAssertEqual(snapshot.tasks, ["Aufgabe"])
        XCTAssertEqual(snapshot.shopping, ["Milch · 2 l"])
        XCTAssertTrue(snapshot.incomplete)
        XCTAssertEqual(snapshot.calendarDays.count, 7)
        XCTAssertEqual(snapshot.calendarDays.first?.entries, [.init(title: title, time: "09:30")])
        XCTAssertEqual(snapshot.calendarDays.dropFirst().map(\.entries), Array(repeating: [], count: 6))
        XCTAssertThrowsError(try SnapshotSummary.parse(wire(schema: 2)))
    }

    func testAssignmentNameAndColor() throws {
        var raw = try XCTUnwrap(try JSONSerialization.jsonObject(with: wire()) as? [String: Any])
        raw["tasks"] = ["items": [["title": "Aufgabe", "assignment":
            ["state": "assigned", "label": "Nicole", "color": "#00AABB"]]], "truncated": false]
        let summary = try SnapshotSummary.parse(JSONSerialization.data(withJSONObject: raw))
        XCTAssertEqual(summary.tasks, ["Aufgabe · Nicole"])
        XCTAssertEqual(summary.taskColors, [0x00AABB])
    }

    func testWidgetCalendarWindowUsesAtMostSevenDisplayedDays() throws {
        let original = try XCTUnwrap(try JSONSerialization.jsonObject(with: wire()) as? [String: Any])
        for (end, sourceCount, shownCount) in [("2027-01-03", 1, 1), ("2027-01-09", 7, 7), ("2027-02-02", 31, 7)] {
            var input = original
            input["to_exclusive"] = end
            let snapshot = try SnapshotSummary.parse(JSONSerialization.data(withJSONObject: input))
            XCTAssertEqual(snapshot.calendarDays.count, sourceCount)
            XCTAssertEqual(snapshot.widgetCalendarDays.count, shownCount)
            XCTAssertEqual(snapshot.widgetCalendarDays.first, snapshot.calendarDays.first)
            XCTAssertEqual(snapshot.widgetCalendarDays.last, snapshot.calendarDays.prefix(shownCount).last)
        }
    }

    func testMultiDayCalendarAndDST() throws {
        let data = try JSONSerialization.data(withJSONObject: [
            "schema_version": 1, "display_zone": "Europe/Berlin",
            "from": "2027-03-27", "to_exclusive": "2027-04-03",
            "events": ["items": [
                ["title": "Reise", "all_day": true, "start": "2027-03-26", "end": "2027-03-29"],
                ["title": "Spättermin", "all_day": false, "start": "2027-03-28",
                 "end": "2027-03-30", "start_at": "2027-03-28T21:30:00Z"]
            ], "truncated": false, "invalid_count": 0],
            "tasks": ["items": [], "truncated": false],
            "shopping": ["items": [], "truncated": false]
        ])
        let days = try SnapshotSummary.parse(data).calendarDays
        XCTAssertEqual(days.count, 7)
        XCTAssertEqual(days[0].entries, [.init(title: "Reise", time: "Ganztägig")])
        XCTAssertEqual(days[1].entries, [.init(title: "Reise", time: "Ganztägig"),
                                         .init(title: "Spättermin", time: "23:30")])
        XCTAssertEqual(days[2].entries, [.init(title: "Spättermin", time: "Fortsetzung")])
        XCTAssertTrue(days[3...].allSatisfy { $0.entries.isEmpty })
        XCTAssertEqual(days[2].date.timeIntervalSince(days[1].date), 23 * 3600)
    }

    func testInvalidCalendarWindowAndEventDates() throws {
        let original = try XCTUnwrap(try JSONSerialization.jsonObject(with: wire()) as? [String: Any])
        for (key, value) in [("from", "2027-02-30"), ("to_exclusive", "2027-01-01"),
                             ("to_exclusive", "2027-02-15")] {
            var bad = original
            bad[key] = value
            XCTAssertThrowsError(try SnapshotSummary.parse(JSONSerialization.data(withJSONObject: bad)))
        }
        var bad = original
        var events = try XCTUnwrap(bad["events"] as? [String: Any])
        var items = try XCTUnwrap(events["items"] as? [[String: Any]])
        items[0]["end"] = "2027-01-02"
        events["items"] = items
        bad["events"] = events
        XCTAssertThrowsError(try SnapshotSummary.parse(JSONSerialization.data(withJSONObject: bad)))
    }

    func testWidgetOpensOnlyValidatedOrigin() throws {
        let endpoint = try widgetEndpoint("https://family.invalid:8443/api/v1/widget/snapshot/")
        XCTAssertEqual(try familyHomeURL(endpoint).absoluteString, "https://family.invalid:8443/")
        XCTAssertEqual(familyWidgetOpenURL.absoluteString, "familiengewebe://open")
        for value in ["https://family.invalid/other/", "http://family.invalid/api/v1/widget/snapshot/",
                      "https://family.invalid/api/v1/widget/snapshot/?secret=x",
                      "https://user@family.invalid/api/v1/widget/snapshot/"] {
            XCTAssertThrowsError(try familyHomeURL(XCTUnwrap(URL(string: value))))
        }
    }

    func testChatWidgetContractAndDeepLinks() throws {
        let endpoint = try widgetEndpoint("https://family.invalid:8443/api/v1/widget/snapshot/")
        XCTAssertEqual(try chatEndpoint(endpoint).absoluteString, "https://family.invalid:8443/api/v1/widget/chat/")
        XCTAssertEqual(try familyChatURL(endpoint, butler: false).absoluteString, "https://family.invalid:8443/?section=chat")
        XCTAssertEqual(try familyChatURL(endpoint, butler: true).absoluteString, "https://family.invalid:8443/?section=chat&butler=1")
        let countOnly = try ChatSnapshot.parse(Data("""
            {"schema_version":1,"display_zone":"Europe/Berlin","preview_mode":"count_only",
             "unread_count":2,"latest_sender":"Nicole","latest_at":"2026-12-31T16:30:00+00:00",
             "messages":[{"id":"1","sender":"Nicole","body":"Geheim","created_at":"2026-12-31T16:30:00+00:00"}],
             "truncated":false}
            """.utf8))
        XCTAssertEqual(countOnly.unreadCount, 2)
        XCTAssertEqual(countOnly.latestSender, "")
        XCTAssertTrue(countOnly.messages.isEmpty)
        let senderOnly = try ChatSnapshot.parse(Data("""
            {"schema_version":1,"display_zone":"Europe/Berlin","preview_mode":"sender",
             "unread_count":2,"latest_sender":"Nicole","latest_at":"2026-12-31T16:30:00+00:00",
             "messages":[{"id":"1","sender":"Nicole","body":"Geheim","created_at":"2026-12-31T16:30:00+00:00"}],
             "truncated":false}
            """.utf8))
        XCTAssertEqual(senderOnly.latestSender, "Nicole")
        XCTAssertTrue(senderOnly.messages.isEmpty)
        XCTAssertThrowsError(try ChatSnapshot.parse(Data("""
            {"schema_version":1,"display_zone":"Europe/Berlin","preview_mode":"off","unread_count":0}
            """.utf8)))
        XCTAssertThrowsError(try ChatSnapshot.parse(Data("""
            {"schema_version":1,"display_zone":"Europe/Berlin","preview_mode":"count_only"}
            """.utf8)))
        let preview = try ChatSnapshot.parse(Data("""
            {"schema_version":1,"display_zone":"Europe/Berlin","preview_mode":"preview",
             "unread_count":1,"latest_sender":"Alex","latest_at":"2026-12-31T16:45:00+00:00",
             "messages":[{"id":"1","sender":"Alex","sender_kind":"member","body":"Bringe Brot mit","has_photo":false,"created_at":"2026-12-31T16:45:00+00:00"}],
             "truncated":false}
            """.utf8))
        XCTAssertEqual(preview.messages.count, 1)
        XCTAssertEqual(preview.effectiveMode(localHidePreview: true), "count_only")
    }

}
