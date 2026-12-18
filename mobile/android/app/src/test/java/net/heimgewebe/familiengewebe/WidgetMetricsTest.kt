package net.heimgewebe.familiengewebe

import org.junit.Assert.assertEquals
import org.junit.Test

class WidgetMetricsTest {
    @Test fun freeHeightAddsRowsInsteadOfOverflowLabel() {
        val m = WidgetMetrics(1f)
        val emptyCalendar = listOf(m.dayLabel, m.dayLabel)
        assertEquals(6, m.listRows(305f, emptyCalendar))
        assertEquals(10, m.listRows(382f, emptyCalendar))
        assertEquals(9, m.listRows(381f, emptyCalendar))
    }

    @Test fun reservesSpaceForCalendarAndLargeText() {
        val m = WidgetMetrics(1f)
        assertEquals(8, m.listRows(382f, listOf(2 * m.chip + m.dayLabel, m.dayLabel)))
        assertEquals(0, m.listRows(120f, listOf(m.dayLabel)))
        val enlarged = WidgetMetrics(1.5f)
        assertEquals(5, enlarged.listRows(382f, listOf(enlarged.dayLabel, enlarged.dayLabel)))
    }
}
