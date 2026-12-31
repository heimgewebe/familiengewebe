package net.heimgewebe.familiengewebe

import java.time.DayOfWeek
import java.time.Instant
import java.time.LocalDate
import java.time.YearMonth
import java.time.format.DateTimeFormatter
import java.util.Locale
import kotlin.math.max
import kotlin.math.min

// Same look as mobile/scriptable/familienkalender.js. Every number below is
// used for planning and for drawing. All values are dp unless noted.
internal const val PAD_X = 10
internal const val PAD_Y = 8
internal const val CARD_GAP = 4
internal const val SECTION_GAP = 6
internal const val PANE_GAP = 8
internal const val CELL_PAD = 4
internal const val CELL_INSET = 5
internal const val EMPTY_INSET = 3
internal const val CELL_GAP = 2
internal const val ENTRY_PAD_Y = 3
internal const val ENTRY_PAD_X = 4
internal const val ROW_GAP = 4
internal const val CHIP_GAP = 5
internal const val CHIP_PAD_Y = 3
internal const val CHIP_PAD_X = 6
internal const val MARK_GAP = 4
internal const val HEAD_GAP = 4
internal const val REFRESH_ICON = 12
// Most cards or items side by side.
internal const val ROW_CHILDREN = 10

private const val ROUNDING_ROOM = 2
private const val EMPTY_WIDTH = 34
private const val MAX_WORD = 150
private const val MIN_PANE = 110
private const val UNBOUNDED = 4000
// Android passes a widget on in one message, one-way to the launcher and so with at
// most about 500 KB. That message holds the widget once for every size the launcher asks for,
// usually portrait and landscape. What one of them holds is therefore bounded by its estimated
// size in bytes. The costs are measured upper values; WidgetRenderTest checks the real size.
private const val MAX_SIZE = 400_000
private const val LISTS_PERCENT = 65
private const val BASE_SIZE = 6_000
private const val CARD_SIZE = 1_500
private const val ENTRY_SIZE = 270
private const val ITEM_SIZE = 1_450
private const val FRAME_SIZE = 180
private const val FULL_DAYS = 7
// The upper edge of the next day cards, without any text, shows that there is more below.
private const val PEEK = 5
private const val ENTRY_FRAME = 2 * (CELL_INSET + ENTRY_PAD_X)
private val ENTRY_WIDTHS = listOf(68, 88, 112, 140)

internal enum class WidgetFont(val sizeSp: Int, val bold: Boolean = false) {
    DATE(12, true), DAY(14, true), WEEKDAY(10, true), MONTH(10), TIME(9, true), TITLE(11, true),
    PAST(11), HEADING(13, true), META(10), ITEM(12), URGENT(12, true), MESSAGE(13)
}

internal data class WidgetText(val value: String, val font: WidgetFont,
                               val width: Int, val height: Int, val lines: Int)

internal fun interface WidgetTextMeasurer {
    // At most width dp. Return the natural height of the whole string at that width.
    fun measure(value: String, font: WidgetFont, width: Int): WidgetText
}

internal object WidgetColors {
    const val CANVAS = 0x11161DL
    const val INK = 0xF2F6FBL
    const val MUTED = 0xB9C5D2L
    const val ACCENT = 0xA6E5CDL
    const val ACCENT_SOFT = 0x243A38L
    const val CARD = 0x273440L
    const val CARD_DARK = 0x1D2732L
    const val WEEKEND = 0x18212BL
    const val WARNING = 0xFFC0AEL
    const val WARNING_SOFT = 0x462C2EL
    const val ON_TINT = 0xFFFFFFL

    /** The personal colour, mixed into slate so that white text stays readable on every choice. */
    fun tint(rgb: Long): Long = listOf(16 to 35, 8 to 46, 0 to 58).fold(0L) { sum, (shift, slate) ->
        sum or (((slate * 70 + (rgb shr shift and 0xFF) * 30 + 50) / 100) shl shift)
    }
}

internal data class EntryBox(val entry: DayEntry, val time: WidgetText, val title: WidgetText) {
    val height get() = 2 * ENTRY_PAD_Y + time.height + title.height
}

internal data class DayCard(val date: LocalDate, val width: Int, val today: Boolean, val head: WidgetText,
                            val number: WidgetText?, val month: WidgetText?, val monthBeside: Boolean,
                            val entries: List<EntryBox>, val more: WidgetText? = null) {
    val headHeight = if (monthBeside) max(head.height, month!!.height)
        else head.height + (number?.let { CELL_GAP + it.height } ?: 0) + (month?.let { CELL_GAP + it.height } ?: 0)
    val height = 2 * CELL_PAD + headHeight + entries.sumOf { CELL_GAP + it.height } +
        (more?.let { CELL_GAP + it.height } ?: 0)
    val weekend get() = date.dayOfWeek == DayOfWeek.SATURDAY || date.dayOfWeek == DayOfWeek.SUNDAY
}

internal data class ItemChip(val chip: WidgetChip, val mark: WidgetText, val label: WidgetText,
                             val overdue: Boolean, val today: Boolean) {
    val width get() = 2 * CHIP_PAD_X + mark.width + MARK_GAP + label.width
    val height get() = 2 * CHIP_PAD_Y + max(mark.height, label.height)
}

/** One child of a scrolling list. top is the gap to the child before it. */
internal sealed interface WidgetBlock {
    val top: Int
    val body: Int
    val height get() = top + body

    data class Days(val cards: List<DayCard>, override val top: Int) : WidgetBlock {
        override val body = cards.maxOf { it.height }
    }
    data class Items(val section: WidgetSection, val chips: List<ItemChip>, override val top: Int) : WidgetBlock {
        override val body = chips.maxOf { it.height }
        val width get() = chips.sumOf { it.width } + (chips.size - 1) * CHIP_GAP
    }
    data class Head(val section: WidgetSection, val title: WidgetText, val count: WidgetText,
                    override val top: Int = 0) : WidgetBlock {
        override val body = max(title.height, count.height)
        val width get() = title.width + HEAD_GAP + count.width
    }
    data class Note(val section: WidgetSection, val text: WidgetText, override val top: Int) : WidgetBlock {
        override val body = text.height
    }
}

/** A list that scrolls when its blocks need more than its height. */
internal data class WidgetArea(val blocks: List<WidgetBlock>, val height: Int) {
    val scrolls get() = blocks.sumOf { it.height } > height
}

internal data class WidgetPane(val width: Int, val head: WidgetBlock.Head?, val area: WidgetArea) {
    val height get() = (head?.let { it.height + ROW_GAP } ?: 0) + area.height
}

/** stampIn: the pane whose heading has room for the fetch time. Otherwise it is the last line. */
internal data class WidgetPlan(val width: Int, val calendar: WidgetArea?, val panes: List<WidgetPane>,
                               val stamp: WidgetText?, val stampIn: Int, val message: WidgetText? = null) {
    val height get() = (calendar?.let { it.height + SECTION_GAP } ?: 0) + (panes.maxOfOrNull { it.height } ?: 0) +
        (if (stamp != null && stampIn < 0) ROW_GAP + stamp.height else 0) + (message?.height ?: 0)
}

internal class WidgetMetrics(private val measurer: WidgetTextMeasurer) {
    private val month = DateTimeFormatter.ofPattern("MMMM", Locale.GERMAN)
    private val weekday = DateTimeFormatter.ofPattern("EEE", Locale.GERMAN)
    private val shortDate = DateTimeFormatter.ofPattern("dd.MM.", Locale.GERMAN)

    fun plan(widthDp: Float, heightDp: Float, today: LocalDate, snapshot: Snapshot?,
             stamp: String, status: String, now: Instant = Instant.now(), sizes: Int = 1): WidgetPlan {
        val width = (widthDp.toInt() - 2 * PAD_X - ROUNDING_ROOM).coerceAtLeast(1)
        val height = (heightDp.toInt() - 2 * PAD_Y - ROUNDING_ROOM).coerceAtLeast(1)
        if (snapshot == null) {
            return WidgetPlan(width, null, emptyList(), null, -1, measurer.measure(status, WidgetFont.MESSAGE, width))
        }
        val taskSize = snapshot.taskChips.sumOf(::size)
        val shoppingSize = snapshot.shoppingChips.sumOf(::size)
        val calendarDays = snapshot.calendar(today, SNAPSHOT_DAYS, now)
        val most = (MAX_SIZE / sizes.coerceAtLeast(1) - BASE_SIZE).coerceAtLeast(0)
        val listsMost = max(most / 100 * LISTS_PERCENT, most - calendarDays.sumOf(::size))
        // Each list may use what the other one leaves, but at least half.
        fun share(own: Int, other: Int) = min(own, max(listsMost / 2, listsMost - other))
        val taskShare = share(taskSize, shoppingSize)
        val shoppingShare = share(shoppingSize, taskSize)
        val days = bounded(calendarDays, most - taskShare - shoppingShare)
        val limited = days.isEmpty() || snapshot.partial(today)
        val timeWidth = (width - REFRESH_ICON - HEAD_GAP).coerceAtLeast(1)
        val time = measurer.measure(stamp + if (limited) " · Kalender unvollständig" else "", WidgetFont.META, timeWidth)
            // The notice must stay visible and not wrap away the room it stands in.
            .takeIf { it.lines == 1 || !limited } ?: measurer.measure("! $stamp", WidgetFont.META, timeWidth)
        val calendar = calendarBlocks(days, today, width)
        val lists = listOf(WidgetSection.TASKS, WidgetSection.SHOPPING).map {
            ListSource(it, snapshot, today, if (it == WidgetSection.TASKS) taskShare else shoppingShare)
        }
        // An empty list needs no column; the count in its heading says enough.
        val filled = lists.filter { it.items.isNotEmpty() || it.truncated }
        val shown = when (filled.size) {
            2 -> columns(filled, width) ?: listOf(PanePlan(width, null, combined(filled, width)))
            else -> (filled.ifEmpty { lists.take(1) }).map { PanePlan(width, it.head(), it.rows(width)) }
        }

        val footer = ROW_GAP + time.height
        val stampIn = stampPane(shown, time)
        val room = height - if (stampIn < 0) footer else 0
        val divided = divide(calendar, shown, room)
        if (divided != null) return WidgetPlan(width, divided.first, divided.second, time, stampIn)

        // Too low for separate parts: everything is one list, the coming week first.
        val split = calendar.indexOfFirst { block ->
            block is WidgetBlock.Days && block.cards.first().date >= today.plusDays(7) }
            .let { if (it < 0) calendar.size else it }
        val blocks = calendar.take(split) + gapBefore(combined(filled, width), SECTION_GAP) +
            gapBefore(calendar.drop(split), SECTION_GAP)
        val withTime = height - footer
        val first = blocks.firstOrNull()?.height ?: 0
        // On the smallest sizes the time must not take the place of the first day.
        val keepTime = withTime >= min(first, height / 2)
        val area = WidgetArea(blocks, if (keepTime) withTime.coerceAtLeast(1) else height)
        return WidgetPlan(width, null, listOf(WidgetPane(width, null, area)), time.takeIf { keepTime }, -1)
    }

    private fun size(item: WidgetChip) = ITEM_SIZE + 2 * (item.title.length + (item.quantity?.length ?: 0)) +
        if (item.mark.attention) FRAME_SIZE else 0
    private fun size(day: CalendarDay) = CARD_SIZE + day.entries.sumOf {
        ENTRY_SIZE + 2 * it.title.length + if (it.mark.attention || it.next) FRAME_SIZE else 0
    }

    private inner class ListSource(val section: WidgetSection, snapshot: Snapshot, private val today: LocalDate, room: Int) {
        private val all = if (section == WidgetSection.TASKS) snapshot.taskChips else snapshot.shoppingChips
        // Dated tasks come first, so the least urgent ones are left to the web app.
        val items = all.runningFold(0) { sum, item -> sum + size(item) }.drop(1).count { it <= room }.let(all::take)
        val truncated = if (section == WidgetSection.TASKS) snapshot.tasksTruncated else snapshot.shoppingTruncated
        val title = natural(if (section == WidgetSection.TASKS) "Aufgaben" else "Einkäufe", WidgetFont.HEADING)
        val count = natural("${all.size}" + if (truncated) "+" else "", WidgetFont.META)
        private val texts = items.map { label(it) }
        private val marks = items.map { natural(markOf(it), WidgetFont.URGENT) }
        private val naturals = texts.mapIndexed { i, text -> natural(text, font(items[i])) }

        private fun overdue(item: WidgetChip) = item.due != null && item.due < today
        private fun font(item: WidgetChip) =
            if (overdue(item) || item.due == today || item.mark.attention) WidgetFont.URGENT else WidgetFont.ITEM
        private fun markOf(item: WidgetChip) = when {
            overdue(item) || item.mark.attention -> "!"
            item.mark.important -> "★"
            section == WidgetSection.TASKS -> "•"
            else -> "–"
        }
        private fun label(item: WidgetChip) = when {
            item.due == today -> "Heute · ${item.title}"
            item.due != null -> "${shortDate.format(item.due)} · ${item.title}"
            item.quantity != null -> "${item.title} · ${item.quantity}"
            else -> item.title
        }

        fun head(top: Int = 0) = WidgetBlock.Head(section, title, count, top)

        fun rows(width: Int): List<WidgetBlock> {
            val rows = mutableListOf<MutableList<ItemChip>>()
            fun used(row: List<ItemChip>) = row.sumOf { it.width } + row.size * CHIP_GAP
            items.forEachIndexed { index, item ->
                val inner = (width - 2 * CHIP_PAD_X - marks[index].width - MARK_GAP).coerceAtLeast(1)
                val text = naturals[index].takeIf { it.width <= inner && it.lines == 1 }
                    ?: measurer.measure(texts[index], font(item), inner)
                val chip = ItemChip(item, marks[index], text, overdue(item), item.due == today)
                // Dated tasks stay in order; everything else may fill an earlier gap.
                val row = (if (item.due != null) rows.takeLast(1) else rows).firstOrNull {
                    it.first().label.lines == text.lines && it.size < ROW_CHILDREN && used(it) + chip.width <= width
                }
                if (row != null) row += chip else rows += mutableListOf(chip)
            }
            val blocks: List<WidgetBlock> = rows.mapIndexed { index, row ->
                WidgetBlock.Items(section, row, if (index == 0) 0 else ROW_GAP)
            }
            val note = when {
                truncated || items.size < all.size -> "Weitere in der Web-App ›"
                items.isEmpty() -> if (section == WidgetSection.TASKS) "Keine offenen Aufgaben." else "Nichts einzukaufen."
                else -> return blocks
            }
            return blocks + WidgetBlock.Note(section, measurer.measure(note, WidgetFont.META, width),
                if (blocks.isEmpty()) 0 else ROW_GAP)
        }
    }

    private data class PanePlan(val width: Int, val head: WidgetBlock.Head?, val blocks: List<WidgetBlock>) {
        val headHeight get() = head?.let { it.height + ROW_GAP } ?: 0
        val natural get() = headHeight + blocks.sumOf { it.height }
        // The heading and its first row.
        val least get() = headHeight + blocks.take(if (head == null) 2 else 1).sumOf { it.height }
    }

    private fun natural(value: String, font: WidgetFont) = measurer.measure(value, font, UNBOUNDED)

    private fun gapBefore(blocks: List<WidgetBlock>, gap: Int) = blocks.mapIndexed { index, block ->
        if (index > 0) block else when (block) {
            is WidgetBlock.Days -> block.copy(top = gap)
            is WidgetBlock.Items -> block.copy(top = gap)
            is WidgetBlock.Head -> block.copy(top = gap)
            is WidgetBlock.Note -> block.copy(top = gap)
        }
    }

    private fun combined(lists: List<ListSource>, width: Int) = lists.flatMapIndexed { index, list ->
        listOf(list.head(if (index == 0) 0 else SECTION_GAP)) + gapBefore(list.rows(width), ROW_GAP)
    }

    /** Side by side, each list with its own scrolling. The split that needs the least height wins. */
    private fun columns(lists: List<ListSource>, width: Int): List<PanePlan>? {
        val available = width - PANE_GAP
        return listOf(50, 45, 55, 40, 60, 35, 65).mapNotNull { share ->
            val left = available * share / 100
            val widths = listOf(left, available - left)
            if (widths.any { it < MIN_PANE } || lists.indices.any { lists[it].head().width > widths[it] }) null
            else lists.mapIndexed { index, list -> PanePlan(widths[index], list.head(), list.rows(widths[index])) }
        }.minByOrNull { panes -> panes.maxOf { it.natural } }
    }

    /** Last heading with room for the fetch time and the refresh symbol. */
    private fun stampPane(panes: List<PanePlan>, time: WidgetText) = panes.indexOfLast { pane ->
        pane.head != null && time.lines == 1 &&
            pane.head.width + PANE_GAP + time.width + HEAD_GAP + REFRESH_ICON <= pane.width
    }

    /**
     * One height budget: the first days get their natural height up to 55 percent, the lists what they
     * need of the rest. Height the lists cannot use shows more days. Null when that is too little.
     */
    private fun divide(calendar: List<WidgetBlock>, panes: List<PanePlan>, height: Int): Pair<WidgetArea?, List<WidgetPane>>? {
        val budget = height - if (calendar.isEmpty()) 0 else SECTION_GAP
        val least = panes.maxOf { min(it.least, it.natural) }
        val need = panes.maxOf { it.natural }
        val first = calendar.firstOrNull()?.height ?: 0
        val lists = min(need, budget - min(first + CARD_GAP + PEEK, budget * 55 / 100))
        if (lists < least) return null
        fun rows(room: Int) = panes.map {
            WidgetPane(it.width, it.head, WidgetArea(it.blocks, wholeBlocks(it.blocks, room - it.headHeight)))
        }
        if (calendar.isEmpty()) return null to rows(budget)
        val days = calendarHeight(calendar, budget - lists) ?: return null
        val shown = rows(budget - days)
        // Height too small for one more list row goes back to the calendar.
        val more = calendarHeight(calendar, budget - shown.maxOf { it.height }) ?: days
        return WidgetArea(calendar, max(days, more)) to shown
    }

    /** Height of the blocks that fit completely, so that nothing is cut before scrolling. */
    private fun wholeBlocks(blocks: List<WidgetBlock>, room: Int): Int {
        var used = 0
        for (block in blocks) {
            if (used + block.height > room) break
            used += block.height
        }
        // A single title can be taller than its list; it is still reachable by scrolling.
        return if (used == 0) room.coerceAtLeast(1) else used
    }

    private fun calendarHeight(blocks: List<WidgetBlock>, room: Int): Int? {
        var used = 0
        var count = 0
        for (block in blocks) {
            if (used + block.height > room) break
            used += block.height
            count++
        }
        if (count > 0) return if (count < blocks.size && used + CARD_GAP + PEEK <= room) used + CARD_GAP + PEEK else used
        // A very full first row: end between entries, if possible in every card.
        val cards = (blocks.first() as WidgetBlock.Days).cards
        val spans = cards.map { card ->
            var y = CELL_PAD + card.headHeight
            (card.entries.map { it.height } + listOfNotNull(card.more?.height))
                .map { y += CELL_GAP; val start = y; y += it; start to y }
        }
        val ends = spans.flatten().map { it.second + 1 }.filter { it <= room }
        return ends.filter { end -> spans.flatten().none { (start, stop) -> start < end && end < stop } }.maxOrNull()
            ?: spans.maxBy { it.size }.map { it.second + 1 }.filter { it <= room }.maxOrNull()
    }

    private data class BoundedDay(val day: CalendarDay, val hidden: Int)

    private fun bounded(days: List<CalendarDay>, room: Int): List<BoundedDay> {
        val week = days.take(FULL_DAYS)
        val most = week.maxOfOrNull { it.entries.size } ?: return emptyList()
        // Full days of the first week are shortened alike and count the rest.
        val shown = (most downTo 1).firstNotNullOfOrNull { limit ->
            shorten(week, limit).takeIf { it.sumOf { bounded -> size(bounded.day) } <= room }
        } ?: shorten(week, min(1, most))
        var used = shown.sumOf { size(it.day) }
        // Later days are complete or left out.
        return shown + days.drop(FULL_DAYS).takeWhile { used += size(it); used <= room }.map { BoundedDay(it, 0) }
    }

    private fun shorten(week: List<CalendarDay>, limit: Int) = week.map { day ->
        val entries = day.entries.take(limit)
        // As on the iPad: a shortened day still names one deadline.
        val deadline = day.entries.firstOrNull { it.deadline }
        BoundedDay(day.copy(entries = if (limit < 2 || deadline == null || entries.any { it.deadline }) entries
            else entries.dropLast(1) + deadline), day.entries.size - entries.size)
    }

    private data class DaySource(val day: CalendarDay, val today: Boolean, val times: List<WidgetText>, val more: WidgetText?)

    private fun calendarBlocks(days: List<BoundedDay>, today: LocalDate, width: Int): List<WidgetBlock> {
        val sources = days.map { (day, hidden) ->
            DaySource(day, day.date == today, day.entries.map { natural(timeText(it), WidgetFont.TIME) },
                if (hidden > 0) natural("+$hidden weitere", WidgetFont.META) else null)
        }
        val blocks = mutableListOf<WidgetBlock>()
        var from = 0
        while (from < sources.size) {
            val rest = sources.subList(from, sources.size)
            // Narrow cards show more days, wide ones wrap less: take the least height per day.
            val cards = ENTRY_WIDTHS.map { row(rest, today, width, it) }.distinctBy { row -> row.map { it.width } }
                .minBy { row -> (row.maxOf { it.height } + CARD_GAP).toDouble() / row.size }
            blocks += WidgetBlock.Days(cards, if (from == 0) 0 else CARD_GAP)
            from += cards.size
        }
        if (days.isEmpty()) return emptyList()
        return blocks + WidgetBlock.Note(WidgetSection.CALENDAR,
            measurer.measure("Weitere Termine in der Web-App ›", WidgetFont.META, width), ROW_GAP)
    }

    private fun row(days: List<DaySource>, today: LocalDate, width: Int, cap: Int): List<DayCard> {
        val cards = mutableListOf<DayCard>()
        var used = 0
        var previous: YearMonth? = null
        for (source in days.take(ROW_CHILDREN)) {
            val date = source.day.date
            val label = if (YearMonth.from(date) == previous) null else natural(
                month.format(date) + if (date > today.plusDays(300)) " ${date.year}" else "", WidgetFont.MONTH)
            val wanted = min(width, cardWidth(source, label, cap))
            if (cards.isNotEmpty() && used + CARD_GAP + wanted > width) break
            used += wanted + if (cards.isEmpty()) 0 else CARD_GAP
            cards += card(source, label, wanted)
            previous = YearMonth.from(date)
        }
        val sources = days.take(cards.size)
        var spare = width - used
        fun widen(index: Int, by: Int) = card(sources[index], cards[index].month, cards[index].width + by)
        // Spare width first shortens the tallest day, then goes to all days alike.
        while (spare > 0) {
            val index = cards.indices.maxBy { cards[it].height }
            val step = (4..spare step 4).firstOrNull { widen(index, it).height < cards[index].height } ?: break
            cards[index] = widen(index, step)
            spare -= step
        }
        val share = spare / cards.size
        return cards.indices.map { index -> widen(index, share + if (index < spare - share * cards.size) 1 else 0) }
    }

    private fun cardWidth(source: DaySource, month: WidgetText?, cap: Int): Int {
        val date = source.day.date
        if (source.day.entries.isEmpty()) {
            return maxOf(EMPTY_WIDTH, 2 * EMPTY_INSET + max(natural(weekdayText(date), WidgetFont.WEEKDAY).width,
                natural("${date.dayOfMonth}.", WidgetFont.DAY).width), 2 * EMPTY_INSET + (month?.width ?: 0))
        }
        val head = natural("${weekdayText(date)} ${date.dayOfMonth}.", WidgetFont.DATE).width
        val entries = source.day.entries.indices.maxOf { entryWidth(source.day.entries[it], source.times[it], cap) }
        return maxOf(2 * CELL_INSET + maxOf(head, month?.width ?: 0, source.more?.width ?: 0), entries + ENTRY_FRAME)
    }

    /** Narrowest entry that keeps whole words and needs no more lines than at cap. */
    private fun entryWidth(entry: DayEntry, time: WidgetText, cap: Int): Int {
        val font = titleFont(entry)
        val word = entry.title.split(' ').maxOf { min(MAX_WORD, natural(it, font).width) }
        val least = max(word, time.width)
        val most = max(cap, least)
        val lines = measurer.measure(entry.title, font, most).lines
        return (least until most step 6).firstOrNull { measurer.measure(entry.title, font, it).lines <= lines } ?: most
    }

    private fun card(source: DaySource, month: WidgetText?, width: Int): DayCard {
        val day = source.day
        val today = source.today
        if (day.entries.isEmpty()) {
            return DayCard(day.date, width, today, natural(weekdayText(day.date), WidgetFont.WEEKDAY),
                natural("${day.date.dayOfMonth}.", WidgetFont.DAY), month, false, emptyList())
        }
        val head = natural("${weekdayText(day.date)} ${day.date.dayOfMonth}.", WidgetFont.DATE)
        val inner = (width - ENTRY_FRAME).coerceAtLeast(1)
        return DayCard(day.date, width, today, head, null, month,
            month != null && head.width + HEAD_GAP + month.width <= width - 2 * CELL_INSET,
            day.entries.mapIndexed { index, entry ->
                EntryBox(entry, source.times[index].takeIf { it.width <= inner }
                    ?: measurer.measure(timeText(entry), WidgetFont.TIME, inner),
                    measurer.measure(entry.title, titleFont(entry), inner))
            }, source.more)
    }

    private fun weekdayText(date: LocalDate) = weekday.format(date).removeSuffix(".")
    private fun titleFont(entry: DayEntry) = if (entry.past && !entry.mark.attention) WidgetFont.PAST else WidgetFont.TITLE
    private fun timeText(entry: DayEntry) = (if (entry.mark.attention) "! " else if (entry.mark.important) "★ " else "") +
        (if (entry.next) "→ " else "") + entry.time
}
