package net.heimgewebe.familiengewebe

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import java.time.LocalDate
import kotlin.math.ceil

class WidgetMetricsTest {
    private val today = LocalDate.parse("2026-12-30")
    private val stamp = "30.12. 09:14"

    // Stable dp advances for the planner tests. The widget supplies a real Android TextView.
    private fun metrics(scale: Float) = WidgetMetrics { value, font, width ->
        val ems = value.codePoints().toArray().sumOf { point ->
            when {
                Character.isWhitespace(point) -> 0.32
                point in 0x3000..0x10ffff -> 1.15
                point.toChar() in "iml.,:·!" -> 0.34
                point.toChar() in "mwMW" -> 0.9
                else -> 0.57
            }
        }
        val natural = ceil(ems * font.sizeSp * scale * (if (font.bold) 1.06 else 1.0)).toInt() + 1
        val lines = ceil(natural.toDouble() / width).toInt().coerceAtLeast(1)
        val height = ceil(font.sizeSp * scale * 1.23 * lines).toInt() + 2
        WidgetText(value, font, minOf(natural, width), height, lines)
    }

    private fun event(title: String, offset: Long) = JSONObject()
        .put("title", title).put("all_day", true)
        .put("start", today.plusDays(offset)).put("end", today.plusDays(offset + 1))

    private fun task(title: String, due: LocalDate? = null) = JSONObject()
        .put("title", title).put("due", due ?: JSONObject.NULL)

    private fun shopping(title: String, quantity: String = "") = JSONObject()
        .put("title", title).put("quantity", quantity)

    private fun snapshot(events: List<JSONObject> = emptyList(),
                         tasks: List<JSONObject> = emptyList(), groceries: List<JSONObject> = emptyList(),
                         eventsTruncated: Boolean = false, tasksTruncated: Boolean = false,
                         shoppingTruncated: Boolean = false, invalid: Int = 0): Snapshot {
        fun group(rows: List<JSONObject>, truncated: Boolean) = JSONObject()
            .put("items", JSONArray(rows)).put("truncated", truncated)
        return Snapshot.parse(JSONObject().put("schema_version", 1).put("display_zone", "Europe/Berlin")
            .put("from", today).put("to_exclusive", today.plusDays(7))
            .put("events", group(events, eventsTruncated).put("invalid_count", invalid))
            .put("tasks", group(tasks, tasksTruncated))
            .put("shopping", group(groceries, shoppingTruncated)).toString())
    }

    private fun plan(snapshot: Snapshot, width: Int, height: Int, scale: Float = 1f) =
        metrics(scale).plan(width.toFloat(), height.toFloat(), today, snapshot, stamp, "Nicht verbunden")

    private fun WidgetPlan.card(section: WidgetSection) = bands.flatten().single { it.section == section }
    private fun WidgetPanel.cells() = rows.flatMap { it.cells }
    private fun WidgetPanel.labels() = cells().map { it.text.value }
    private fun WidgetPanel.entries() = cells().mapNotNull { it.chip }
    private fun WidgetPlan.listCount() = card(WidgetSection.TASKS).shown + card(WidgetSection.SHOPPING).shown

    private fun checkFits(plan: WidgetPlan, width: Int, height: Int) {
        assertTrue("height ${plan.height} at ${width}×$height", plan.height + 2 * WIDGET_INSET <= height)
        assertTrue(plan.width + 2 * WIDGET_INSET <= width)
        assertTrue(plan.header.all { it.width <= plan.width })
        plan.bands.forEach { band ->
            assertTrue(band.sumOf { it.width } + SECTION_GAP * (band.size - 1) <= plan.width)
            band.forEach { panel ->
                assertTrue(panel.heading.width <= panel.width - 2 * PANEL_INSET)
                assertTrue(panel.rows.all { it.width <= panel.width - 2 * PANEL_INSET && it.cells.size <= 2 * CELLS_PER_GLANCE_ROW })
            }
        }
    }

    @Test fun portraitUsesCompactEmptyDaysAndShowsMoreListEntries() {
        val data = snapshot(events = listOf(event("Brunch", 0), event("Spaziergang", 0), event("Bücherei", 5)),
            tasks = List(25) { task("Aufgabe ${it + 1}") },
            groceries = List(30) { shopping(listOf("Milch", "Tee", "Brot", "Reis")[it % 4], "2") })
        val plan = plan(data, 326, 350)
        checkFits(plan, 326, 350)
        val cal = plan.card(WidgetSection.CALENDAR)
        assertEquals("calendar height ${cal.height}, visible ${cal.shown}, lists ${plan.listCount()}",
            data.calendar(today, 7).map { it.date }, cal.cells().mapNotNull { it.date })
        assertTrue(cal.rows.any { row -> row.cells.count { it.date != null } >= 3 })
        assertTrue("calendar height ${cal.height}", cal.height < 130)
        assertTrue("list entries ${plan.listCount()}", plan.listCount() > 19)
        assertTrue("Dezember 2026" in cal.labels())
        assertTrue("Januar 2027" in cal.labels())
        assertEquals(remainingLabel(3 - cal.shown, false), cal.overflow)
    }

    @Test fun smallestWidgetKeepsAllSectionLinksAndARealPreview() {
        val data = snapshot(events = listOf(event("Familienessen", 1)))
        for (scale in listOf(1f, 1.5f, 2f)) {
            val plan = plan(data, 180, 110, scale)
            checkFits(plan, 180, 110)
            assertEquals("missing links at 180×110, scale $scale", WidgetSection.entries.toSet(),
                plan.bands.flatten().map { it.section }.toSet())
            assertTrue("missing fetch time in $plan", plan.header.flatMap { it.cells }.any { stamp in it.text.value })
            assertTrue(plan.card(WidgetSection.CALENDAR).heading.value.startsWith("Kalender"))
            assertTrue(plan.card(WidgetSection.TASKS).heading.value.startsWith("Aufgaben"))
            assertTrue(plan.card(WidgetSection.SHOPPING).heading.value.startsWith("Einkauf"))
        }
        assertEquals(1, plan(data, 180, 110).card(WidgetSection.CALENDAR).shown)
    }

    @Test fun resizeAddsEntriesAndCanGiveBothListsTheFullWidth() {
        val data = snapshot(events = listOf(event("Kino", 0), event("Besuch", 2)),
            tasks = List(26) { task("Brief ${it + 1}") },
            groceries = List(39) { shopping("Tee ${it + 1}", "2 Pck.") })
        val small = plan(data, 182, 180)
        val narrow = plan(data, 185, 345, 1.7f)
        val large = plan(data, 590, 490)
        checkFits(small, 182, 180)
        checkFits(narrow, 185, 345)
        checkFits(large, 590, 490)
        assertTrue(large.listCount() > small.listCount())
        assertEquals(65, large.listCount())
        val limited = plan(snapshot(groceries = listOf(shopping("Tee")), shoppingTruncated = true), 590, 490)
        assertEquals(1, limited.card(WidgetSection.SHOPPING).shown)
        assertEquals("≥1", limited.card(WidgetSection.SHOPPING).overflow)
        assertTrue(narrow.bands.none { it.size == 2 })
        assertTrue(narrow.listCount() > 0)
    }

    @Test fun denseDayLeavesBothListsVisibleAndReportsOneCalendarRemainder() {
        val data = snapshot(events = List(49) { event("Termin mit längerer Bezeichnung ${it + 1}", 0) },
            tasks = List(22) { task("Aufgabe ${it + 1}") },
            groceries = List(30) { shopping("Einkauf ${it + 1}") })
        val layout = plan(data, 330, 350)
        checkFits(layout, 330, 350)
        val cal = layout.card(WidgetSection.CALENDAR)
        assertTrue("calendar height ${cal.height}, visible ${cal.shown}", cal.shown in 1..48)
        assertEquals("+${49 - cal.shown}", cal.overflow)
        assertEquals(1, cal.heading.value.split(cal.overflow).size - 1)
        assertTrue(!cal.labels().any { it.startsWith("+") })
        assertTrue(layout.card(WidgetSection.TASKS).shown > 0)
        assertTrue(layout.card(WidgetSection.SHOPPING).shown > 0)
    }

    @Test fun entireUnicodeTitlesWrapOrCountAsHiddenAndQuantityNeverDisplacesTheTitle() {
        val long = "漢🧑🏽‍🤝‍🧑🏻👩‍👩‍👧‍👦".repeat(12)
        val wrapped = "Frühlingsgrüße aus 京都 · 📅 für Zoë und unsere nächste Küchenschicht"
        val data = snapshot(tasks = listOf(task(long), task(wrapped), task("Kurze Aufgabe")),
            groceries = listOf(shopping("Räuchertofu", "große Packung aus dem Kühlregal ".repeat(3)),
                shopping("Käse", "2")))
        val layout = plan(data, 180, 520, 1.35f)
        checkFits(layout, 180, 520)
        val tasks = layout.card(WidgetSection.TASKS)
        assertFalse(tasks.labels().any { it.startsWith("漢") })
        assertEquals(listOf(wrapped, "Kurze Aufgabe"), tasks.entries().map { it.title })
        assertTrue(tasks.cells().any { it.text.value == wrapped && it.text.lines in 2..4 })
        assertEquals("+1", tasks.overflow)
        val shopping = layout.card(WidgetSection.SHOPPING)
        assertEquals(listOf("Räuchertofu", "Käse · 2"), shopping.labels())
        assertEquals("", shopping.overflow)
        val packed = plan(snapshot(groceries = List(12) { shopping("Käse ${it + 1}", "2") }), 326, 350)
        assertTrue(packed.card(WidgetSection.SHOPPING).rows.any { it.count >= 2 })
        assertEquals(12, packed.card(WidgetSection.SHOPPING).shown)
    }

    @Test fun flagUsesOnlyOneRestCountPerListAndDoesNotInventCalendarEntries() {
        val data = snapshot(tasks = List(19) { task("Aufgabe ${it + 1}") },
            groceries = List(17) { shopping("Einkauf ${it + 1}") },
            tasksTruncated = true, shoppingTruncated = true, invalid = 1)
        for ((width, height, scale) in listOf(Triple(310, 240, 1f), Triple(180, 110, 2f))) {
            val layout = plan(data, width, height, scale)
            checkFits(layout, width, height)
            for ((section, loaded) in listOf(WidgetSection.TASKS to 19, WidgetSection.SHOPPING to 17)) {
                val card = layout.card(section)
                assertEquals("≥${loaded - card.shown + 1}", card.overflow)
                assertTrue(card.heading.value.endsWith(card.overflow))
                assertTrue(card.labels().none { it.contains('≥') || it.startsWith("+") })
            }
            assertEquals("", layout.card(WidgetSection.CALENDAR).overflow)
            assertTrue(layout.header.flatMap { it.cells }.any { stamp in it.text.value &&
                ("unvollst." in it.text.value || "begr." in it.text.value) })
        }
    }

    @Test fun dueOrderAndColorSurvivePackingAndCurrentDateIsVisible() {
        val marked = task("Früh", today.minusDays(1))
            .put("assignment", JSONObject().put("state", "assigned").put("label", "Zoë").put("color", "#0088AA"))
            .put("appearance", JSONObject().put("important", true))
        val data = snapshot(tasks = listOf(task("Undatiert"), task("Später", today.plusDays(1)),
            task("Jetzt", today), marked))
        val layout = plan(data, 340, 480)
        val tasks = layout.card(WidgetSection.TASKS)
        assertEquals(listOf("Früh · Zoë", "Jetzt", "Später", "Undatiert"), tasks.entries().map { it.title })
        assertTrue(tasks.cells().first().overdue)
        assertTrue(tasks.cells().first().text.value.startsWith("! ★ 29.12."))
        assertEquals(0x0088AA, tasks.entries().first().mark.rgb?.toInt())
        assertTrue(tasks.labels().any { "Heute · Jetzt" == it })
    }

    @Test fun disconnectedWidgetShowsStatusWithoutPlanningAnyCachedEntries() {
        val status = "Gerätezugang ungültig oder widerrufen"
        for ((height, scale) in listOf(110 to 2f, 220 to 1.7f)) {
            val layout = metrics(scale).plan(180f, height.toFloat(), today, null, stamp, status)
            checkFits(layout, 180, height)
            assertTrue(layout.bands.isEmpty())
            val labels = layout.header.flatMap { it.cells }.map { it.text.value }
            assertEquals(if (height == 110) listOf(status) else listOf("Familiengewebe", status), labels)
        }
    }

    @Test fun variedSizesAndFontScalesStayWithinTheirBudgets() {
        val data = snapshot(events = listOf(event("Abendessen", 2), event("🎹 Ensemble in der Stadt", 5)),
            tasks = List(20) { task("Aufgabe ${it + 1}", today.plusDays(it.toLong() - 3)) },
            groceries = List(20) { shopping("Äpfel aus der Region ${it + 1}", "1 kg") })
        for (width in listOf(180, 210, 265, 330, 430, 660)) {
            for (height in listOf(110, 150, 260, 440, 620)) {
                for (scale in listOf(1f, 1.25f, 1.6f, 2f)) {
                    val plan = plan(data, width, height, scale)
                    checkFits(plan, width, height)
                    assertEquals(WidgetSection.entries.toSet(), plan.bands.flatten().map { it.section }.toSet())
                    assertTrue("missing fetch time at ${width}×$height, scale $scale",
                        plan.header.flatMap { it.cells }.any { stamp in it.text.value })
                    val cal = plan.card(WidgetSection.CALENDAR)
                    val dates = cal.cells().mapNotNull { it.date }
                    assertEquals(dates.sorted().distinct(), dates)
                }
            }
        }
    }
}
