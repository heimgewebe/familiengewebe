package net.heimgewebe.familiengewebe

import android.app.Activity
import android.appwidget.AppWidgetHostView
import android.view.View
import android.view.View.MeasureSpec
import android.view.ViewGroup
import android.widget.ListView
import android.widget.TextView
import androidx.compose.ui.unit.DpSize
import androidx.compose.ui.unit.dp
import androidx.glance.appwidget.ExperimentalGlanceRemoteViewsApi
import androidx.glance.appwidget.GlanceRemoteViews
import kotlinx.coroutines.runBlocking
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import org.robolectric.shadows.ShadowLooper
import java.time.Instant
import java.time.LocalDate

/**
 * Draws the widget with Android's own views. The planner tests replace the text measurement and
 * therefore cannot notice when the real one fails or when a title does not fit its planned size.
 */
@OptIn(ExperimentalGlanceRemoteViewsApi::class)
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], qualifiers = "de-rDE-w411dp-h891dp-xxhdpi")
class WidgetRenderTest {
    private val today = LocalDate.parse("2026-12-30")
    private val now = Instant.parse("2026-12-30T08:00:00Z")

    private fun snapshot(): Snapshot {
        val events = List(20) { i ->
            val day = today.plusDays(i / 3L)
            JSONObject().put("title", "Verabredung mit Titel ${i + 1}").put("all_day", i % 2 == 0)
                .put("start", day).put("end", day.plusDays(1)).put("start_at", "${day}T1${i % 9}:00:00Z")
        }
        val tasks = List(30) { JSONObject().put("title", "Aufgabe mit längerer Bezeichnung ${it + 1}")
            .put("due", if (it < 4) today.plusDays(it - 1L) else JSONObject.NULL) }
        val shopping = List(30) { JSONObject().put("title", "Einkauf ${it + 1}").put("quantity", "2 Packungen") }
        fun group(rows: List<JSONObject>) = JSONObject().put("items", JSONArray(rows)).put("truncated", false)
        return Snapshot.parse(JSONObject().put("schema_version", 1).put("display_zone", "Europe/Berlin")
            .put("from", today).put("to_exclusive", today.plusDays(31)).put("events", group(events))
            .put("tasks", group(tasks)).put("shopping", group(shopping)).toString(), now)
    }

    private fun draw(width: Int, height: Int, snapshot: Snapshot?): View {
        val display = WidgetStore.Display(snapshot, now.toEpochMilli(), "Nicht verbunden",
            WidgetSection.entries.associateWith { "https://family.invalid/?section=${it.query}" })
        val views = runBlocking {
            GlanceRemoteViews().compose(RuntimeEnvironment.getApplication(), DpSize(width.dp, height.dp)) {
                FamilyWidget().Content(display, today, now)
            }
        }.remoteViews
        val activity = Robolectric.buildActivity(Activity::class.java).setup().get()
        val density = activity.resources.displayMetrics.density
        val host = AppWidgetHostView(activity)
        activity.setContentView(host)
        host.addView(views.apply(activity, host))
        val (w, h) = (width * density).toInt() to (height * density).toInt()
        repeat(3) {
            ShadowLooper.idleMainLooper()
            host.measure(MeasureSpec.makeMeasureSpec(w, MeasureSpec.EXACTLY), MeasureSpec.makeMeasureSpec(h, MeasureSpec.EXACTLY))
            host.layout(0, 0, w, h)
        }
        return host
    }

    private fun all(view: View): List<View> = listOf(view) +
        if (view is ViewGroup) (0 until view.childCount).flatMap { all(view.getChildAt(it)) } else emptyList()

    private fun assertNoTextIsCut(view: View) = all(view).filterIsInstance<TextView>().forEach { text ->
        val layout = text.layout ?: return@forEach
        assertTrue("'${text.text}'", layout.height <= text.height + 1)
        assertTrue("'${text.text}'", (0 until layout.lineCount).all { layout.getEllipsisCount(it) == 0 })
        assertEquals("'${text.text}'", text.text.length, layout.getLineEnd(layout.lineCount - 1))
    }

    @Test fun phoneDrawsThreeScrollingLists() {
        val view = draw(326, 350, snapshot())
        val lists = all(view).filterIsInstance<ListView>()
        assertEquals(3, lists.size)
        assertTrue(lists.all { it.count > 1 && it.canScrollVertically(1) })
        assertNoTextIsCut(view)
    }

    @Test @Config(fontScale = 1.5f) fun largeSystemFontKeepsWholeTitles() {
        for ((width, height) in listOf(326 to 350, 180 to 110, 360 to 560)) assertNoTextIsCut(draw(width, height, snapshot()))
    }

    @Test fun withoutConnectionOnlyTheStatusIsDrawn() {
        val view = draw(326, 350, null)
        assertTrue(all(view).none { it is ListView })
        assertEquals(listOf("Nicht verbunden"), all(view).filterIsInstance<TextView>().map { it.text.toString() })
    }
}
