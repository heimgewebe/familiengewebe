package net.heimgewebe.familiengewebe

import kotlin.math.ceil

internal class WidgetMetrics(fontScale: Float) {
    private val scale = fontScale.coerceAtLeast(1f)
    private fun scaled(value: Int): Int = ceil(value * scale).toInt()
    val header = scaled(22)
    val heading = scaled(17)
    val dayLabel = scaled(14)
    val chip = scaled(14) + 6

    fun listRows(height: Float, calendarRowBodies: List<Int>): Int {
        // Outer padding, both panel gaps/insets, and each date row's gap/inset.
        val fixed = 20 + header + 2 * (4 + 12 + heading)
        val calendar = calendarRowBodies.sumOf { 9 + dayLabel + it }
        return ((height - fixed - calendar).toInt() / chip).coerceIn(0, 64)
    }
}
