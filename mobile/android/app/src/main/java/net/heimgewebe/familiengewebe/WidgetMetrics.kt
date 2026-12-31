package net.heimgewebe.familiengewebe

import java.time.LocalDate
import java.time.YearMonth
import java.time.format.DateTimeFormatter
import java.util.Locale
import kotlin.math.min

internal const val WIDGET_INSET = 6
internal const val PANEL_INSET = 5
internal const val SECTION_GAP = 4
internal const val ROW_GAP = 2
internal const val CELL_GAP = 3
internal const val MARK_WIDTH = 12
private const val ROUNDING_ROOM = 2
private const val MAX_TITLE_LINES = 4
// A measured line can span two Glance rows, each with at most ten direct children.
internal const val CELLS_PER_GLANCE_ROW = 5
private const val MAX_CELLS = 2 * CELLS_PER_GLANCE_ROW

internal enum class WidgetFont(val sizeSp: Int, val bold: Boolean = false) {
    TITLE(14, true), HEADING(11, true), DATE(10, true), BODY(11), META(10), COMPACT(8)
}

internal data class WidgetText(val value: String, val font: WidgetFont,
                               val width: Int, val height: Int, val lines: Int)

internal fun interface WidgetTextMeasurer {
    // At most width dp. Return the natural height of the whole string at that width.
    fun measure(value: String, font: WidgetFont, width: Int): WidgetText
}

internal data class WidgetCell(val text: WidgetText, val chip: WidgetChip? = null,
                               val date: LocalDate? = null, val today: Boolean = false,
                               val overdue: Boolean = false) {
    val insetX get() = if (chip != null) 4 else if (date != null) 3 else 0
    val insetY get() = if (chip != null) 1 else 0
    val width get() = text.width + 2 * insetX + if (chip != null) MARK_WIDTH else 0
    val height get() = text.height + 2 * insetY
}

internal data class WidgetLine(val cells: List<WidgetCell>) {
    val width get() = cells.sumOf { it.width } + (cells.size - 1) * CELL_GAP
    val height get() = cells.maxOf { it.height }
    val count get() = cells.count { it.chip != null }
}

private fun List<WidgetLine>.height(gap: Int) = sumOf { it.height } + (size - 1).coerceAtLeast(0) * gap

internal data class WidgetPanel(val section: WidgetSection, val width: Int, val heading: WidgetText,
                                val rows: List<WidgetLine>, val overflow: String) {
    val insetY get() = if (heading.font == WidgetFont.COMPACT) 0 else if (rows.isEmpty()) 1 else 3
    val height get() = 2 * insetY + heading.height + rows.height(ROW_GAP) + if (rows.isEmpty()) 0 else ROW_GAP
    val shown get() = rows.sumOf { it.count }
}

internal data class WidgetPlan(val width: Int, val header: List<WidgetLine>,
                               val bands: List<List<WidgetPanel>>, val sectionGap: Int = SECTION_GAP) {
    val height get() = header.height(ROW_GAP) + bands.sumOf { it.maxOf(WidgetPanel::height) + sectionGap }
}

internal fun remainingLabel(hidden: Int, truncated: Boolean) = when {
    truncated -> "≥${hidden + 1}"
    hidden > 0 -> "+$hidden"
    else -> ""
}

internal class WidgetMetrics(private val measurer: WidgetTextMeasurer) {
    private val month = DateTimeFormatter.ofPattern("MMMM", Locale.GERMAN)
    private val weekday = DateTimeFormatter.ofPattern("EEE d.", Locale.GERMAN)
    private val shortDate = DateTimeFormatter.ofPattern("dd.MM.", Locale.GERMAN)

    private data class Option(val panel: WidgetPanel, val value: Int)
    private data class Lists(val bands: List<List<WidgetPanel>>, val height: Int, val value: Int)
    private data class Day(val date: LocalDate, val label: WidgetCell, val rows: List<WidgetLine>)

    fun plan(widthDp: Float, heightDp: Float, today: LocalDate, snapshot: Snapshot?,
             stamp: String, status: String): WidgetPlan {
        val width = (widthDp.toInt() - 2 * WIDGET_INSET - ROUNDING_ROOM).coerceAtLeast(1)
        val height = (heightDp.toInt() - 2 * WIDGET_INSET - ROUNDING_ROOM).coerceAtLeast(0)
        val brand = label("Familiengewebe", WidgetFont.TITLE, width)
        if (snapshot == null) {
            val statusLine = WidgetLine(listOf(label(status, WidgetFont.BODY, width)))
            val full = listOf(WidgetLine(listOf(brand)), statusLine)
            val header = when {
                full.height(ROW_GAP) <= height -> full
                statusLine.height <= height -> listOf(statusLine)
                else -> listOf(WidgetLine(listOf(label(status, WidgetFont.COMPACT, width))))
                    .filter { it.height <= height }
            }
            return WidgetPlan(width, header, emptyList())
        }

        val days = snapshot.calendar(today, 7)
        val incomplete = snapshot.incomplete || days.isEmpty()
        val meta = label(stamp + if (incomplete) " · unvollst." else "", WidgetFont.META, width)
        val fullHeader = pack(listOf(brand, meta), width)
        val shortHeader = listOf(WidgetLine(listOf(meta)))
        val calendar = calendarOptions(days, today, width, height)
        val listOptions = listLayouts(snapshot, today, width)
        val listsByHeight = mutableMapOf<Int, Lists?>()

        fun withHeader(header: List<WidgetLine>): WidgetPlan? {
            var best: WidgetPlan? = null
            var bestValue = -1
            for (option in calendar) {
                val remaining = height - header.height(ROW_GAP) - SECTION_GAP - option.panel.height
                val lists = if (remaining in listsByHeight) listsByHeight[remaining]
                    else bestLists(listOptions, remaining).also { listsByHeight[remaining] = it }
                if (lists == null) continue
                val value = option.value + lists.value
                val plan = WidgetPlan(width, header, listOf(listOf(option.panel)) + lists.bands)
                if (value > bestValue || (value == bestValue && plan.height < (best?.height ?: Int.MAX_VALUE))) {
                    best = plan
                    bestValue = value
                }
            }
            return best
        }

        val normal = withHeader(fullHeader)
        if (normal != null && normal.bands.flatten().any { it.shown > 0 }) return normal
        val compact = withHeader(shortHeader)
        if (compact != null && (normal == null || compact.bands.flatten().any { it.shown > 0 })) return compact
        return normal ?: linksOnly(width, height, snapshot, calendar.first().panel.overflow,
            stamp + if (incomplete) " · begr." else "")
    }

    private fun linksOnly(width: Int, height: Int, snapshot: Snapshot, calendarRest: String,
                          freshness: String): WidgetPlan {
        // At the minimum size with very large text, use a single line per section and
        // keep the fetch time and counts. All three rows remain separate tap targets.
        val header = listOf(WidgetLine(listOf(label(freshness, WidgetFont.COMPACT, width))))
            .filter { it.height <= height }
        val sections = listOf(
            WidgetSection.CALENDAR to calendarRest,
            WidgetSection.TASKS to remainingLabel(snapshot.taskChips.size, snapshot.tasksTruncated),
            WidgetSection.SHOPPING to remainingLabel(snapshot.shoppingChips.size, snapshot.shoppingTruncated)
        )
        val bands = sections.map { (section, rest) ->
            listOf(panel(section, width, emptyList(), rest, WidgetFont.COMPACT))
        }
        // Some launchers temporarily report a size below the provider minimum.
        val fitting = bands.runningFold(emptyList<List<WidgetPanel>>()) { before, band -> before + listOf(band) }
            .last { WidgetPlan(width, header, it, sectionGap = 1).height <= height }
        return WidgetPlan(width, header, fitting, sectionGap = 1)
    }

    private fun calendarOptions(days: List<CalendarDay>, today: LocalDate, width: Int, height: Int): List<Option> {
        val total = days.sumOf { it.chips.size }
        val empty = Option(panel(WidgetSection.CALENDAR, width, emptyList(), remainingLabel(total, false)), 0)
        if (days.isEmpty()) return listOf(empty)
        val inner = width - 2 * PANEL_INSET
        if (inner <= 0) return listOf(empty)
        val prepared = days.map { day ->
            val date = label(if (day.date == today) "Heute ${day.date.dayOfMonth}." else weekday.format(day.date),
                WidgetFont.DATE, inner).copy(date = day.date, today = day.date == today)
            // The date already supplies the context for an all-day entry.
            val cells = day.chips.mapNotNull { chip(it, inner, today, it.title.removePrefix("Ganztägig · ")) }
            Day(day.date, date, if (cells.isEmpty()) emptyList() else pack(listOf(date) + cells, inner))
        }
        val options = mutableListOf(empty)
        // The small layout can show a real entry when a month heading and its dates would not fit.
        for (day in days) {
            val preview = day.chips.firstNotNullOfOrNull { entry ->
                val title = entry.title.removePrefix("Ganztägig · ")
                chip(entry, inner, today, "${shortDate.format(day.date)} · $title")
            } ?: continue
            options += Option(panel(WidgetSection.CALENDAR, width, listOf(WidgetLine(listOf(preview))),
                remainingLabel(total - 1, false)), if (day.date == today) 28 else 17)
            break
        }
        for (count in 1..prepared.size) {
            val visible = prepared.take(count)
            val maxRows = visible.maxOf { it.rows.size }
            for (detail in 0..maxRows) {
                val rows = mutableListOf<WidgetLine>()
                // Date coverage pays for a compact agenda. A day's second and
                // subsequent chips compete with list titles at progressively lower value.
                var value = 12 * count
                visible.groupBy { YearMonth.from(it.date) }.values.forEachIndexed { index, group ->
                    val date = group.first().date
                    val caption = month.format(date) + if (index == 0 || date.year != today.year) " ${date.year}" else ""
                    rows += WidgetLine(listOf(label(caption, WidgetFont.DATE, inner)))
                    val monthRows = mutableListOf<WidgetLine>()
                    for (day in group) {
                        val baseRows = if (day.rows.firstOrNull()?.count == 0) 2 else 1
                        val chosen = if (day.rows.isEmpty()) listOf(WidgetLine(listOf(day.label)))
                            else day.rows.take(baseRows + detail)
                        for (line in chosen) {
                            val previous = monthRows.lastOrNull()
                            // Date labels can share free space next to a busy day. Keep
                            // different days' appointment groups on separate lines.
                            if (previous != null && (previous.count == 0 || line.count == 0) &&
                                fitsBeside(previous, line, inner)) {
                                monthRows[monthRows.lastIndex] = WidgetLine(previous.cells + line.cells)
                            } else {
                                monthRows += line
                            }
                        }
                        val shown = chosen.sumOf { it.count }
                        if (shown > 0) {
                            value += (if (day.date == today) 30 else 18) +
                                min(shown - 1, 1) * 4 + (shown - 2).coerceAtLeast(0) * 2
                        }
                    }
                    rows += monthRows
                }
                val panel = panel(WidgetSection.CALENDAR, width, rows, remainingLabel(total - rows.sumOf { it.count }, false))
                if (panel.height <= height) options += Option(panel, value)
                if (panel.height > height || detail + 1 >= maxRows) break
            }
        }
        return options
    }

    private fun listLayouts(snapshot: Snapshot, today: LocalDate, width: Int): List<Pair<List<Option>, List<Option>>> {
        fun tasks(w: Int) = listOptions(WidgetSection.TASKS, snapshot.taskChips, snapshot.tasksTruncated, w, today)
        fun shopping(w: Int) = listOptions(WidgetSection.SHOPPING, snapshot.shoppingChips, snapshot.shoppingTruncated, w, today)
        val layouts = mutableListOf(tasks(width) to shopping(width))
        val available = width - SECTION_GAP
        // Give the wider column to the section that can use it, or use the full width in two bands.
        for (share in listOf(40, 50, 60)) {
            val left = available * share / 100
            val right = available - left
            if (left <= 2 * PANEL_INSET || right <= 2 * PANEL_INSET) continue
            if (measurer.measure("Aufgaben", WidgetFont.HEADING, left - 2 * PANEL_INSET).lines != 1 ||
                measurer.measure("Einkauf", WidgetFont.HEADING, right - 2 * PANEL_INSET).lines != 1) continue
            layouts += tasks(left) to shopping(right)
        }
        return layouts
    }

    private fun listOptions(section: WidgetSection, values: List<WidgetChip>, truncated: Boolean,
                            width: Int, today: LocalDate): List<Option> {
        val inner = width - 2 * PANEL_INSET
        val cells = if (inner > 0) values.mapNotNull { chip(it, inner, today) } else emptyList()
        val rows = pack(cells, inner, fillEarlierGaps = section == WidgetSection.SHOPPING)
        // A denser alternative can skip wrapped undated entries. Keep dated
        // tasks in order even when their titles need more than one line.
        val shortRows = rows.filter { row ->
            row.cells.any { it.chip?.due != null } || row.cells.all { it.text.lines == 1 }
        }
        return listOf(rows, shortRows).distinct().flatMap { candidates ->
            (0..candidates.size).map { count ->
                val shownRows = candidates.take(count)
                val shown = shownRows.sumOf { it.count }
                val urgent = shownRows.sumOf { row ->
                    row.cells.count { it.chip?.due?.let { due -> due <= today } == true }
                }
                val overflow = remainingLabel(values.size - shown, truncated)
                Option(panel(section, width, shownRows, if (values.isEmpty() && !truncated) "0" else overflow),
                    shown * 5 + if (shown == 0) 0 else 16 + min(urgent, 3) * 4)
            }
        }
    }

    private fun bestLists(layouts: List<Pair<List<Option>, List<Option>>>, height: Int): Lists? {
        if (height <= 0) return null
        var best: Lists? = null
        layouts.forEachIndexed { index, (tasks, shopping) ->
            for (task in tasks) {
                val split = index == 0
                val left = height - SECTION_GAP - if (split) task.panel.height + SECTION_GAP else 0
                if (!split && task.panel.height > left) continue
                val shop = shopping.asSequence().filter { it.panel.height <= left }
                    .maxWithOrNull(compareBy<Option> { it.value }.thenByDescending { it.panel.height }) ?: continue
                val bands = if (split) listOf(listOf(task.panel), listOf(shop.panel))
                    else listOf(listOf(task.panel, shop.panel))
                val used = bands.sumOf { it.maxOf(WidgetPanel::height) + SECTION_GAP }
                val value = task.value + shop.value
                val previous = best
                if (previous == null || value > previous.value || (value == previous.value && used < previous.height)) {
                    best = Lists(bands, used, value)
                }
            }
        }
        return best
    }

    private fun panel(section: WidgetSection, width: Int, rows: List<WidgetLine>, overflow: String,
                      font: WidgetFont = WidgetFont.HEADING): WidgetPanel {
        val title = when (section) {
            WidgetSection.CALENDAR -> "Kalender"
            WidgetSection.TASKS -> "Aufgaben"
            WidgetSection.SHOPPING -> "Einkauf"
        }
        val text = if (overflow.isEmpty()) title else "$title  $overflow"
        val heading = measurer.measure(text, font, (width - 2 * PANEL_INSET).coerceAtLeast(1))
        return WidgetPanel(section, width, heading, rows, overflow)
    }

    private fun label(value: String, font: WidgetFont, width: Int) =
        WidgetCell(measurer.measure(value, font, width))

    private fun chip(value: WidgetChip, width: Int, today: LocalDate, title: String = value.title): WidgetCell? {
        val inner = width - MARK_WIDTH - 8
        if (inner < 1) return null
        val due = value.due
        val overdue = due != null && due < today
        val prefix = when {
            due == today -> "Heute · "
            due != null -> "${shortDate.format(due)} · "
            else -> ""
        }
        val rendered = buildString {
            if (overdue) append("! ")
            if (value.mark.important) append("★ ")
            append(prefix)
            append(title)
        }
        val plain = measurer.measure(rendered, WidgetFont.BODY, inner)
        if (plain.lines > MAX_TITLE_LINES) return null
        val quantity = value.quantity?.let { measurer.measure("$rendered · $it", WidgetFont.BODY, inner) }
        val text = quantity?.takeIf { it.lines == 1 } ?: plain
        return WidgetCell(text, chip = value, overdue = overdue)
    }

    private fun fitsBeside(first: WidgetLine, second: WidgetLine, width: Int) =
        first.cells.size + second.cells.size <= MAX_CELLS && first.width + CELL_GAP + second.width <= width - ROUNDING_ROOM

    private fun pack(cells: List<WidgetCell>, width: Int, fillEarlierGaps: Boolean = false): List<WidgetLine> {
        val rows = mutableListOf<WidgetLine>()
        for (cell in cells) {
            val next = WidgetLine(listOf(cell))
            val index = if (fillEarlierGaps) rows.indexOfFirst { row ->
                row.height >= cell.height && fitsBeside(row, next, width)
            } else rows.lastIndex
            val row = rows.getOrNull(index)
            if (row != null && fitsBeside(row, next, width)) {
                rows[index] = WidgetLine(row.cells + cell)
            } else {
                rows += next
            }
        }
        return rows
    }
}
