package net.heimgewebe.familiengewebe

import org.junit.Assert.*
import org.junit.Test

class WidgetMetricsTest {
    @Test fun smallWidgetKeepsAnEntryAndAllThreeLinksInCompactMode() {
        val m = WidgetMetrics(1f)
        assertTrue(m.plan(110f, listOf(3, 3), 10).compact || m.plan(110f, listOf(3, 3), 10).listRows > 0)
        val large = WidgetMetrics(1.5f)
        assertTrue(large.plan(110f, listOf(3, 3), 10).compact)
        assertTrue(16 + large.header + 3 + large.heading + large.chip <= 110)
    }

    @Test fun calendarOnlyShowsARealPreviewAtMinimumHeight() {
        val m = WidgetMetrics(1f)
        assertTrue(m.plan(110f, listOf(3, 0), 0).compact)
        assertTrue(m.plan(110f, listOf(0, 3), 0).compact)
        assertFalse(m.plan(300f, listOf(0, 3), 0).compact)
    }

    @Test fun growingTheWidgetDoesNotTakeAwayVisibleListRows() {
        for (scale in listOf(1f, 1.5f, 2f)) for (counts in listOf(listOf(0, 0), listOf(3, 3), listOf(0, 3))) {
            val m = WidgetMetrics(scale)
            val plans = (110..600).map { m.plan(it.toFloat(), counts, 50) }
            assertTrue(plans.zipWithNext().all { (a, b) -> a.listRows <= b.listRows })
            assertTrue(plans.last().listRows > 6)
            assertEquals(listOf(if (counts[0] >= 2) 2 else 1, if (counts[1] >= 2) 2 else 1), plans.last().dayRows)
        }
    }

    @Test fun apiTruncationIsALowerBoundNotAnOverflowRow() {
        assertEquals("50+", listCount(50, true))
        assertEquals("50", listCount(50, false))
        assertEquals("0", listCount(0, false))
    }
}
