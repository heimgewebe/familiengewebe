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
            .put("from", today).put("to_exclusive", today.plusDays(31))
            .put("events", group(events, eventsTruncated).put("invalid_count", invalid))
            .put("tasks", group(tasks, tasksTruncated))
            .put("shopping", group(groceries, shoppingTruncated)).toString())
    }

    private fun plan(snapshot: Snapshot, width: Int, height: Int, scale: Float = 1f, sizes: Int = 1) =
        metrics(scale).plan(width.toFloat(), height.toFloat(), today, snapshot, stamp, "Nicht verbunden", sizes = sizes)

    private fun WidgetPlan.areas() = listOfNotNull(calendar) + panes.map { it.area }
    private fun WidgetPlan.blocks() = areas().flatMap { it.blocks }
    private fun WidgetPlan.rows() = blocks().filterIsInstance<WidgetBlock.Days>()
    private fun WidgetPlan.cards() = rows().flatMap { it.cards }
    private fun WidgetPlan.items(section: WidgetSection) =
        blocks().filterIsInstance<WidgetBlock.Items>().filter { it.section == section }.flatMap { it.chips }
    private fun WidgetPlan.heads() = panes.mapNotNull { it.head } + blocks().filterIsInstance<WidgetBlock.Head>()

    private fun checkFits(plan: WidgetPlan, width: Int, height: Int) {
        val inner = width - 2 * PAD_X
        assertTrue("height ${plan.height} at ${width}×$height", plan.height + 2 * PAD_Y <= height)
        assertTrue(plan.width <= inner)
        assertTrue(plan.panes.sumOf { it.width } + PANE_GAP * (plan.panes.size - 1).coerceAtLeast(0) <= plan.width)
        plan.rows().forEach { row ->
            assertTrue(row.cards.size <= ROW_CHILDREN)
            // Flush with the lists, whatever the days hold.
            assertEquals(plan.width, row.cards.sumOf { it.width } + CARD_GAP * (row.cards.size - 1))
        }
        plan.panes.forEach { pane ->
            pane.head?.let { assertTrue(it.width <= pane.width) }
            pane.area.blocks.filterIsInstance<WidgetBlock.Items>().forEach {
                assertTrue(it.chips.size <= ROW_CHILDREN)
                assertTrue("${it.width} in ${pane.width}", it.width <= pane.width)
            }
        }
    }

    @Test fun everyEntryIsReachableWithinItsScrollingList() {
        val data = snapshot(events = List(49) { event("Termin mit längerer Bezeichnung ${it + 1}", it % 5L) },
            tasks = List(50) { task("Aufgabe ${it + 1}") }, groceries = List(50) { shopping("Einkauf ${it + 1}", "2") })
        for ((width, height) in listOf(326 to 350, 180 to 110, 240 to 420, 660 to 620)) {
            val plan = plan(data, width, height)
            checkFits(plan, width, height)
            // Full lists leave less of the size limit for later empty days.
            assertTrue(plan.cards().size >= 14)
            assertTrue(plan.cards().all { it.more == null })
            assertEquals(49, plan.cards().sumOf { it.entries.size })
            assertEquals((1..50).map { "Aufgabe $it" }.toSet(), plan.items(WidgetSection.TASKS).map { it.label.value }.toSet())
            assertEquals(50, plan.items(WidgetSection.SHOPPING).size)
        }
    }

    @Test fun aSingleLowListKeepsTheTimeAndNamesEmptyLists() {
        val data = snapshot(eventsTruncated = true, events = List(50) { event("Termin $it", 0) })
        for (height in listOf(75, 110)) for (scale in listOf(1f, 1.5f)) {
            val plan = plan(data, 180, height, scale)
            checkFits(plan, 180, height)
            assertTrue("$height at $scale", plan.stamp!!.value.startsWith("! "))
            assertTrue(plan.blocks().any { it is WidgetBlock.Note && it.text.value == "Keine offenen Aufgaben." })
        }
    }

    @Test fun overlappingWeeksAreShortenedAndCountTheRest() {
        val data = snapshot(events = List(50) { event("Reise mit Titel $it", 0).put("end", today.plusDays(7)) },
            tasks = List(50) { task("Aufgabe $it", today.plusDays(it % 7L)) }, groceries = List(50) { shopping("Tee $it") })
        val plan = plan(data, 326, 350, sizes = 2)
        checkFits(plan, 326, 350)
        val week = plan.cards().take(7)
        assertTrue(week.sumOf { it.entries.size } < 250)
        week.forEach { card ->
            val total = 50 + data.taskChips.count { it.due == card.date }
            assertEquals("+${total - card.entries.size} weitere", card.more?.value)
            assertTrue(card.entries.any { it.entry.deadline })
        }
        // Two sizes share the limit; the lists keep their part of it.
        assertTrue(plan.items(WidgetSection.TASKS).size >= 40)
        assertTrue(plan.items(WidgetSection.SHOPPING).size >= 40)
    }

    @Test fun veryLongListsNameTheTotalAndLeadToTheWebApp() {
        val data = snapshot(tasks = List(50) { task("Lange Aufgabe ".repeat(14) + it, today.plusDays(it.toLong())) },
            groceries = List(50) { shopping("Langer Einkauf ".repeat(13) + it, "Q".repeat(100)) })
        val plan = plan(data, 326, 350, sizes = 2)
        checkFits(plan, 326, 350)
        assertEquals(listOf("50", "50"), plan.heads().map { it.count.value })
        assertTrue(plan.items(WidgetSection.TASKS).size in 30..49)
        assertEquals(today, plan.items(WidgetSection.TASKS).first().chip.due)
        assertTrue(plan.panes.all { it.area.blocks.last() is WidgetBlock.Note })
    }

    @Test fun aDayThatIsOnlyPartlyKnownIsNamedAtOnce() {
        fun full(vararg starts: Pair<Int, Long>) = snapshot(eventsTruncated = true,
            events = starts.flatMap { (count, day) -> List(count) { event("Termin $it", day) } })
        // 51 or more today, or 50 continued from earlier days: today itself is incomplete.
        val continued = snapshot(eventsTruncated = true,
            events = List(50) { event("Reise $it", -3).put("end", today.plusDays(2)) })
        for (data in listOf(full(50 to 0L), continued)) for (height in listOf(110, 350)) for (scale in listOf(1f, 2f)) {
            val plan = plan(data, if (height == 110) 180 else 326, height, scale)
            val text = plan.stamp?.value.orEmpty()
            assertTrue("$height $scale: $text", "unvollständig" in text || text.startsWith("! "))
            assertEquals(1, plan.cards().size)
        }
        // The calendar ends early, but every day it shows is complete.
        val early = plan(full(20 to 0L, 30 to 4L), 326, 350)
        assertEquals(stamp, early.stamp!!.value)
        assertEquals(4, early.cards().size)
    }

    @Test fun phoneShowsDayCardsAboveTwoSeparateLists() {
        val data = snapshot(events = listOf(event("Brunch", 0), event("Kino", 0), event("Bücherei", 5)),
            tasks = List(25) { task("Aufgabe ${it + 1}") },
            groceries = List(30) { shopping(listOf("Milch", "Tee", "Brot", "Reis")[it % 4], "2") })
        val plan = plan(data, 326, 350)
        checkFits(plan, 326, 350)
        assertEquals(31, plan.cards().size)
        assertEquals(listOf(WidgetSection.TASKS, WidgetSection.SHOPPING), plan.heads().map { it.section })
        assertEquals(listOf("25", "30"), plan.heads().map { it.count.value })
        assertTrue(plan.panes.all { it.area.scrolls })
        assertTrue(plan.calendar!!.scrolls)
        assertTrue(plan.rows().first().cards.size >= 3)
        assertEquals("Dezember", plan.cards().first().month?.value)
        assertTrue(plan.cards().first().today)
        assertEquals("Januar", plan.cards().first { it.date.dayOfMonth == 1 }.month?.value)
    }

    @Test fun freeHeightShowsMoreDaysInsteadOfAGap() {
        val busy = List(3) { event("Verabredung $it", 0) }
        val few = plan(snapshot(events = busy, tasks = listOf(task("Brief"))), 326, 350)
        val many = plan(snapshot(events = busy, tasks = List(50) { task("Aufgabe Nummer $it") }), 326, 350)
        assertTrue(few.calendar!!.height > many.calendar!!.height)
        assertFalse(few.panes.single().area.scrolls)
        assertTrue(many.panes.single().area.height > few.panes.single().area.height)
        val rows = few.rows().map { it.height }
        assertTrue(few.calendar!!.height >= rows[0] + rows[1])
    }

    @Test fun nothingIsCutBeforeScrolling() {
        for (count in listOf(1, 4, 9, 20)) for (height in 240..620 step 20) {
            val data = snapshot(events = List(count) { event("Termin mit Titel $it", 0) } + event("Kino", 1),
                tasks = List(20) { task("Aufgabe mit etwas mehr Text $it") }, groceries = List(12) { shopping("Tee $it") })
            val plan = plan(data, 330, height)
            checkFits(plan, 330, height)
            plan.panes.filter { it.head != null }.forEach { pane ->
                val ends = pane.area.blocks.runningFold(0) { sum, block -> sum + block.height }
                assertTrue("list at $height", pane.area.height in ends)
            }
            val calendar = plan.calendar ?: continue
            var top = 0
            for (row in calendar.blocks.filterIsInstance<WidgetBlock.Days>()) {
                val tallest = row.cards.maxBy { it.entries.size }
                var y = top + row.top + CELL_PAD + tallest.headHeight
                for (entry in tallest.entries) {
                    y += CELL_GAP
                    assertFalse("entry cut at $height", y < calendar.height && calendar.height < y + entry.height)
                    y += entry.height
                }
                top += row.height
            }
        }
    }

    @Test fun oneFullDayLeavesRoomForBothLists() {
        val data = snapshot(events = List(40) { event("Termin ${it + 1}", 0) },
            tasks = List(22) { task("Aufgabe ${it + 1}") }, groceries = List(30) { shopping("Einkauf ${it + 1}") })
        val plan = plan(data, 330, 350)
        checkFits(plan, 330, 350)
        assertTrue(plan.calendar!!.height <= 350 * 55 / 100)
        assertTrue(plan.panes.all { it.area.height >= it.area.blocks.take(2).sumOf { row -> row.height } })
    }

    @Test fun smallWidgetIsOneListWithTheComingWeekFirst() {
        val data = snapshot(events = listOf(event("Familienessen", 1)), tasks = listOf(task("Brief")),
            groceries = listOf(shopping("Tee")))
        for (scale in listOf(1f, 1.5f, 2f)) {
            val plan = plan(data, 180, 110, scale)
            checkFits(plan, 180, 110)
            assertNull(plan.calendar)
            val blocks = plan.panes.single().area.blocks
            val tasks = blocks.indexOfFirst { it is WidgetBlock.Head && it.section == WidgetSection.TASKS }
            val before = blocks.take(tasks).filterIsInstance<WidgetBlock.Days>().flatMap { it.cards }
            assertEquals(today, before.first().date)
            assertTrue(before.any { it.date == today.plusDays(6) })
            assertTrue(blocks.drop(tasks).any { it is WidgetBlock.Days })
        }
    }

    @Test fun emptyListTakesNoColumn() {
        val onlyShopping = plan(snapshot(groceries = listOf(shopping("Tee"))), 326, 350)
        assertEquals(listOf(WidgetSection.SHOPPING), onlyShopping.heads().map { it.section })
        assertEquals(onlyShopping.width, onlyShopping.panes.single().width)
        val nothing = plan(snapshot(), 326, 350)
        checkFits(nothing, 326, 350)
        assertTrue(nothing.blocks().any { it is WidgetBlock.Note && it.text.value == "Keine offenen Aufgaben." })
    }

    @Test fun serverLimitIsNamedAndTheFetchTimeAppearsOnce() {
        val data = snapshot(tasks = List(50) { task("Aufgabe ${it + 1}") }, groceries = listOf(shopping("Tee")),
            tasksTruncated = true, invalid = 1)
        val plan = plan(data, 420, 350)
        assertEquals("50+", plan.heads().first().count.value)
        assertTrue(plan.panes.first().area.blocks.last() is WidgetBlock.Note)
        assertTrue(plan.stamp!!.value.startsWith(stamp) && "unvollständig" in plan.stamp!!.value)
        val wide = plan(snapshot(tasks = listOf(task("Brief")), groceries = listOf(shopping("Tee"))), 420, 350)
        assertEquals(1, wide.stampIn)
        assertEquals(stamp, wide.stamp!!.value)
    }

    @Test fun wholeTitlesAndQuantitiesStayAndWrapInstead() {
        val wrapped = "Frühlingsgrüße aus 京都 · 📅 für Zoë und unsere nächste Küchenschicht"
        val quantity = "große Packung aus dem Kühlregal"
        val plan = plan(snapshot(tasks = listOf(task(wrapped), task("漢🧑🏽‍🤝‍🧑🏻".repeat(12))),
            groceries = listOf(shopping("Räuchertofu", quantity))), 300, 420, 1.35f)
        checkFits(plan, 300, 420)
        assertEquals(2, plan.items(WidgetSection.TASKS).size)
        assertTrue(plan.items(WidgetSection.TASKS).first { it.label.value == wrapped }.label.lines > 1)
        assertEquals("Räuchertofu · $quantity", plan.items(WidgetSection.SHOPPING).single().label.value)
    }

    @Test fun dueOrderAndColorSurvivePacking() {
        val marked = task("Früh", today.minusDays(1))
            .put("assignment", JSONObject().put("state", "assigned").put("label", "Zoë").put("color", "#0088AA"))
        val plan = plan(snapshot(tasks = listOf(task("Undatiert"), task("Später", today.plusDays(1)),
            task("Jetzt", today), marked)), 340, 480)
        val tasks = plan.items(WidgetSection.TASKS)
        assertEquals(listOf("29.12. · Früh · Zoë", "Heute · Jetzt", "31.12. · Später", "Undatiert"), tasks.map { it.label.value })
        assertEquals(listOf("!", "•", "•", "•"), tasks.map { it.mark.value })
        assertEquals(0x0088AAL, tasks.first().chip.mark.rgb)
        assertTrue(tasks.first().overdue)
        // Same mixture as tintedChip in the iPad widget.
        assertEquals(0x19495CL, WidgetColors.tint(0x0088AAL))
        assertEquals(0x656D75L, WidgetColors.tint(0xFFFFFFL))
    }

    @Test fun disconnectedWidgetShowsOnlyTheStatus() {
        val status = "Gerätezugang ungültig oder widerrufen"
        val plan = metrics(1f).plan(180f, 110f, today, null, stamp, status)
        checkFits(plan, 180, 110)
        assertEquals(status, plan.message?.value)
        assertTrue(plan.blocks().isEmpty())
        assertNull(plan.stamp)
    }

    @Test fun variedSizesAndFontScalesStayWithinTheirBudgets() {
        val data = snapshot(events = listOf(event("Abendessen", 2), event("🎹 Ensemble in der Stadt", 5)),
            tasks = List(20) { task("Aufgabe ${it + 1}", today.plusDays(it.toLong() - 3)) },
            groceries = List(20) { shopping("Äpfel aus der Region ${it + 1}", "1 kg") })
        for (width in listOf(180, 210, 265, 330, 430, 660)) for (height in listOf(110, 150, 260, 440, 620)) {
            for (scale in listOf(1f, 1.25f, 1.6f, 2f)) {
                val plan = plan(data, width, height, scale)
                checkFits(plan, width, height)
                assertEquals(20, plan.items(WidgetSection.TASKS).size)
            }
        }
    }
}
