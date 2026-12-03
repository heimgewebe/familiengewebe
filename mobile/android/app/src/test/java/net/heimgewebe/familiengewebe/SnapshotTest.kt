package net.heimgewebe.familiengewebe

import org.junit.Assert.*
import org.junit.Test

class SnapshotTest {
    @Test fun endpointIsExactAndHttps() {
        assertEquals("https://family.invalid/api/v1/widget/snapshot/",
            endpoint("https://family.invalid/api/v1/widget/snapshot/").toString())
        for (invalid in listOf("http://family.invalid/api/v1/widget/snapshot/",
            "https://family.invalid/api/v1/widget/snapshot/?token=x",
            "https://a@family.invalid/api/v1/widget/snapshot/",
            "https://family.invalid/api/v1/widget/snapshot/#a",
            "https://family.invalid/dav/")) {
            assertThrows(Exception::class.java) { endpoint(invalid) }
        }
        assertFalse(validLogin("alice"))
        assertTrue(validLogin("device-" + "0".repeat(32)))
        assertFalse(validSecret("x"))
        assertTrue(validSecret("x".repeat(43)))
    }
    private val raw = """{"schema_version":1,"display_zone":"Europe/Berlin",
        "events":{"items":[{"title":"Termin","all_day":false,"start_at":"2027-01-02T08:30:00Z"}],"truncated":false,"invalid_count":0},
        "tasks":{"items":[{"title":"Aufgabe"}],"truncated":true},
        "shopping":{"items":[{"title":"Milch","quantity":"2 l"}],"truncated":false}}"""
    @Test fun projectionAndIncompleteFlag() {
        val parsed = Snapshot.parse(raw)
        assertEquals(listOf("02.01. 09:30 · Termin"), parsed.events)
        assertEquals(listOf("Aufgabe"), parsed.tasks)
        assertEquals(listOf("Milch · 2 l"), parsed.shopping)
        assertTrue(parsed.incomplete)
        assertThrows(Exception::class.java) { Snapshot.parse(raw.replace("\"schema_version\":1", "\"schema_version\":2")) }
    }
}
