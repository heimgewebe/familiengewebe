package net.heimgewebe.familiengewebe

import org.junit.Assert.*
import org.junit.Test
import org.json.JSONArray
import org.json.JSONObject
import java.time.LocalDate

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
    @Test fun shoppingPageKeepsOnlyValidatedOrigin() {
        assertEquals("https://family.invalid:8443/?section=shopping",
            shoppingPage("https://family.invalid:8443/api/v1/widget/snapshot/").toASCIIString())
        assertEquals("https://family.invalid/?section=shopping",
            shoppingPage("https://family.invalid/api/v1/widget/snapshot/").toASCIIString())
        for (invalid in listOf("https://family.invalid/api/v1/widget/snapshot/?token=x",
            "https://a@family.invalid/api/v1/widget/snapshot/", "http://family.invalid/api/v1/widget/snapshot/")) {
            assertThrows(Exception::class.java) { shoppingPage(invalid) }
        }
    }
    private val raw = """{"schema_version":1,"display_zone":"Europe/Berlin",
        "events":{"items":[{"title":"Termin","all_day":false,"start_at":"2027-01-02T08:30:00Z"}],"truncated":false,"invalid_count":0},
        "tasks":{"items":[{"title":"Aufgabe"}],"truncated":true},
        "shopping":{"items":[{"title":"Milch","quantity":"2 l"}],"truncated":false}}"""
    @Test fun assignmentNameAndColor() {
        val parsed = Snapshot.parse(raw.replace("\"title\":\"Aufgabe\"", "\"title\":\"Aufgabe\",\"assignment\":{\"state\":\"assigned\",\"label\":\"Nicole\",\"color\":\"#00AABB\"}"))
        assertEquals(listOf("Aufgabe · Nicole"), parsed.tasks)
        assertEquals(0x00AABBL, parsed.taskChips.single().mark.rgb)
    }
    @Test fun projectionAndIncompleteFlag() {
        val parsed = Snapshot.parse(raw)
        assertEquals(listOf("02.01. 09:30 · Termin"), parsed.events)
        assertEquals(listOf("Aufgabe"), parsed.tasks)
        assertEquals(listOf("Milch · 2 l"), parsed.shopping)
        assertTrue(parsed.incomplete)
        assertThrows(Exception::class.java) { Snapshot.parse(raw.replace("\"schema_version\":1", "\"schema_version\":2")) }
    }
    @Test fun supplementaryUnicodeDoesNotInvalidateSupportedSnapshot() {
        val title = "a".repeat(199) + "📅"
        val parsed = Snapshot.parse(raw.replace("Termin", title))
        assertTrue(parsed.events.single().endsWith(title))
        assertEquals(1, parsed.tasks.size)
        assertEquals(1, parsed.shopping.size)
        val quantity = "b".repeat(99) + "🧺"
        val withQuantity = Snapshot.parse(raw.replace("2 l", quantity))
        assertTrue(withQuantity.shopping.single().endsWith(quantity))
    }
    @Test fun daysGroupMultidayEventsAndDueTasksAcrossYearBoundary() {
        val snapshot = Snapshot.parse("""{"schema_version":1,"display_zone":"Europe/Berlin",
            "from":"2026-12-31","to_exclusive":"2027-01-03",
            "events":{"items":[{"title":"Reise","all_day":true,"start":"2026-12-31","end":"2027-01-02"},
                {"title":"Abends","all_day":false,"start":"2026-12-31","end":"2027-01-02","start_at":"2026-12-31T22:30:00Z"}],"truncated":false},
            "tasks":{"items":[{"title":"Anrufen","due":"2027-01-01"},{"title":"Ohne Frist"}],"truncated":false},
            "shopping":{"items":[],"truncated":false}}""")
        val today = java.time.LocalDate.parse("2026-12-31")
        val days = snapshot.calendar(today, 4)
        assertEquals(3, days.size)
        assertEquals(listOf("Ganztägig · Reise", "23:30 · Abends"), days[0].entries)
        assertEquals(listOf("Ganztägig · Reise", "Fortsetzung · Abends", "Fällig · Anrufen"), days[1].entries)
        assertTrue(days[2].entries.isEmpty())
        assertTrue(snapshot.calendar(today.minusDays(1), 4).isEmpty())
        assertTrue(snapshot.calendar(today.plusDays(3), 4).isEmpty())
    }
    @Test fun sectionLinksAndAppearanceStayOnValidatedOrigin() {
        val url = "https://family.invalid:8443/api/v1/widget/snapshot/"
        assertEquals("https://family.invalid:8443/?section=calendar", widgetPage(url, WidgetSection.CALENDAR).toString())
        assertEquals("https://family.invalid:8443/?section=tasks", widgetPage(url, WidgetSection.TASKS).toString())
        assertEquals("https://family.invalid:8443/?section=shopping", widgetPage(url, WidgetSection.SHOPPING).toString())
        assertEquals("$url?appearance=1&assignment=1", snapshotWithAppearance(url).toString())
        assertEquals("$url?appearance=1", snapshotWithAppearance(url, false).toString())
        assertThrows(Exception::class.java) { widgetPage("$url?pw=x", WidgetSection.CALENDAR) }
    }
    @Test fun customColorsAndImportanceAreAdditive() {
        val value = Snapshot.parse(raw.replace("\"quantity\":\"2 l\"",
            "\"quantity\":\"2 l\",\"appearance\":{\"color\":\"#FEFB41\",\"important\":true}"))
        assertEquals(0xFEFB41L, value.shoppingChips.single().mark.rgb)
        assertTrue(value.shoppingChips.single().mark.important)
        assertNull(value.taskChips.single().mark.rgb)
        val invalid = org.json.JSONObject("""{"appearance":{"color":"red","important":"true"}}""")
        assertEquals(WidgetMark(), widgetMark(invalid))
    }

    @Test fun calendarDoesNotMarkDaysAfterAFullServerWindowAsFree() {
        val from = LocalDate.parse("2026-12-31")
        val cutoff = from.plusDays(2)
        val raw = JSONObject(this.raw).put("from", from).put("to_exclusive", from.plusDays(7))
        val events = JSONArray((1..50).map { i ->
            val start = if (i < 25) from else cutoff
            JSONObject().put("title", "Termin $i").put("all_day", true)
                .put("start", start).put("end", start.plusDays(1))
        })
        raw.getJSONObject("events").put("items", events).put("truncated", true)
        val parsed = Snapshot.parse(raw.toString())
        assertTrue(parsed.incomplete)
        assertEquals(listOf(from, from.plusDays(1)), parsed.calendar(from, 7).map { it.date })
        assertEquals(listOf(cutoff), parsed.calendar(cutoff, 7).map { it.date })
        assertEquals(26, parsed.calendar(cutoff, 7).single().chips.size)
        raw.getJSONObject("events").put("truncated", false)
        assertEquals(7, Snapshot.parse(raw.toString()).calendar(from, 7).size)
    }

    @Test fun snapshotKeepsFullAssignmentAndShoppingQuantityAsSeparateLayoutInputs() {
        val title = "a".repeat(199) + "📅"
        val name = "b".repeat(59) + "🧺"
        val row = JSONObject().put("title", title)
            .put("assignment", JSONObject().put("state", "unavailable").put("label", name))
        val raw = JSONObject(this.raw)
        raw.getJSONObject("tasks").put("items", JSONArray(listOf(row)))
        raw.getJSONObject("shopping").put("items", JSONArray(listOf(JSONObject(row.toString()).put("quantity", "  2 l  "))))
        val parsed = Snapshot.parse(raw.toString())
        assertEquals("$title · $name", parsed.taskChips.single().title)
        assertEquals("$title · $name", parsed.shoppingChips.single().title)
        assertEquals("2 l", parsed.shoppingChips.single().quantity)
    }
}
