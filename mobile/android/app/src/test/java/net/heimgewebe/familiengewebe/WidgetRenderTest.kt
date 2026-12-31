package net.heimgewebe.familiengewebe

import android.app.Activity
import android.appwidget.AppWidgetHostView
import android.os.Parcel
import android.view.View
import android.view.View.MeasureSpec
import android.view.ViewGroup
import android.widget.ListView
import android.widget.RemoteViews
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

    /** The most the server sends: full lists, the longest titles, every entry framed and coloured. */
    private fun largestSnapshot(days: Long): Snapshot {
        val title = "Besprechung mit allen Beteiligten zur gemeinsamen Planung ".repeat(4).take(200)
        fun row(index: Int) = JSONObject().put("title", "${index + 1} $title".take(200))
            .put("assignment", JSONObject().put("state", "assigned").put("label", "N".repeat(60)).put("color", "#0088AA"))
            .put("appearance", JSONObject().put("color", "#AA8800").put("important", true).put("done", false)
                .put("attention_at", "2026-12-30T09:00:00+00:00").put("warning_minutes", 10080).put("expires", true))
        // Exactly 50 events are complete: a full server window would end the calendar after today.
        fun group(rows: List<JSONObject>, truncated: Boolean = true) =
            JSONObject().put("items", JSONArray(rows)).put("truncated", truncated)
        return Snapshot.parse(JSONObject().put("schema_version", 1).put("display_zone", "Europe/Berlin")
            .put("from", today).put("to_exclusive", today.plusDays(31))
            .put("events", group(List(50) { row(it).put("all_day", true).put("start", today).put("end", today.plusDays(days)) }, false))
            .put("tasks", group(List(50) { row(it).put("due", today.plusDays(it % 7L)) }))
            .put("shopping", group(List(50) { row(it).put("quantity", "Q".repeat(100)) })).toString(), now)
    }

    private fun remoteViews(width: Int, height: Int, snapshot: Snapshot?): RemoteViews {
        val display = WidgetStore.Display(snapshot, now.toEpochMilli(), "Nicht verbunden",
            WidgetSection.entries.associateWith { "https://family.invalid/?section=${it.query}" })
        return runBlocking {
            GlanceRemoteViews().compose(RuntimeEnvironment.getApplication(), DpSize(width.dp, height.dp)) {
                FamilyWidget().Content(display, today, now)
            }
        }.remoteViews
    }

    private fun draw(width: Int, height: Int, snapshot: Snapshot?): View {
        val views = remoteViews(width, height, snapshot)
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

    @Test fun largestAnswerStaysWellBelowTheMessageLimit() {
        // One process may have 1 MB in flight, half of it for the one-way call to the launcher.
        for (days in listOf(1L, 7L, 31L)) for ((width, height) in listOf(180 to 110, 326 to 350, 660 to 420)) {
            val parcel = Parcel.obtain()
            remoteViews(width, height, largestSnapshot(days)).writeToParcel(parcel, 0)
            val size = parcel.dataSize() / 1024
            parcel.recycle()
            assertTrue("$size KB with $days days at ${width}×$height", size < 450)
        }
    }

    @Test fun largestAnswerIsDrawnWithoutCutTitles() {
        for ((width, height) in listOf(180 to 110, 326 to 350, 660 to 420)) {
            val view = draw(width, height, largestSnapshot(7))
            assertNoTextIsCut(view)
            assertTrue(all(view).filterIsInstance<ListView>().all { it.count > 0 })
        }
    }

    @Test fun withoutConnectionOnlyTheStatusIsDrawn() {
        val view = draw(326, 350, null)
        assertTrue(all(view).none { it is ListView })
        assertEquals(listOf("Nicht verbunden"), all(view).filterIsInstance<TextView>().map { it.text.toString() })
    }
}
