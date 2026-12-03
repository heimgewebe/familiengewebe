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
            "events": ["items": [["title": title, "all_day": false, "start_at": "2027-01-02T08:30:00Z"]],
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
        XCTAssertThrowsError(try SnapshotSummary.parse(wire(schema: 2)))
    }
}
