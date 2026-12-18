package net.heimgewebe.familiengewebe

import kotlin.math.ceil

internal data class WidgetPlan(val compact: Boolean, val dayRows: List<Int>, val listRows: Int)

internal class WidgetMetrics(fontScale: Float) {
    private val scale = fontScale.coerceAtLeast(1f)
    private fun scaled(value: Int): Int = ceil(value * scale).toInt()
    val header = scaled(22)
    val heading = scaled(17)
    val dayLabel = scaled(14)
    val chip = scaled(14) + 2
    private val frame = 16 + header + 2 * (3 + 6 + heading)

    fun plan(height: Float, calendarCounts: List<Int>, maxList: Int): WidgetPlan {
        var remaining = height.toInt() - frame
        val dayRows = MutableList(calendarCounts.size) { 0 }
        var shown = 0

        fun list(): Boolean {
            if (shown >= maxList) return true
            if (remaining < chip) return false
            remaining -= chip
            shown++
            return true
        }
        fun day(index: Int, lines: Int): Boolean {
            val count = calendarCounts.getOrNull(index) ?: return true
            val previous = dayRows[index]
            if (previous > 0 && count < lines) return true
            val cost = if (previous == 0) 7 + dayLabel + (if (count == 0) dayLabel else chip)
                else (lines - previous) * chip
            if (remaining < cost) return false
            remaining -= cost
            dayRows[index] = lines
            return true
        }
        fun current(): WidgetPlan {
            val hiddenCalendar = shown == 0 && calendarCounts.any { it > 0 } &&
                calendarCounts.indices.none { calendarCounts[it] > 0 && dayRows[it] > 0 }
            return if (hiddenCalendar) WidgetPlan(true, emptyList(), 0)
                else WidgetPlan(false, dayRows.toList(), shown)
        }

        // Choose a prefix of one order for this snapshot. Increasing the height can then
        // add detail, but a calendar expansion cannot take back an already visible list row.
        if (remaining < 0 || !list()) return WidgetPlan(true, emptyList(), 0)
        if (!day(0, 1)) return current()
        repeat(2) { if (!list()) return current() }
        if (!day(1, 1)) return current()
        repeat(2) { if (!list()) return current() }
        if (!day(0, 2)) return current()
        if (!list() || !day(1, 2)) return current()
        while (shown < maxList && list()) Unit
        return current()
    }
}
