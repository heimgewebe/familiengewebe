package net.heimgewebe.familiengewebe

import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.glance.currentState
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.glance.GlanceId
import androidx.glance.GlanceModifier
import androidx.glance.LocalSize
import androidx.glance.action.actionStartActivity
import androidx.glance.action.clickable
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.GlanceAppWidgetReceiver
import androidx.glance.appwidget.GlanceAppWidgetManager
import androidx.glance.appwidget.state.updateAppWidgetState
import androidx.glance.appwidget.provideContent
import androidx.glance.appwidget.action.actionStartActivity as startBrowserActivity
import androidx.glance.background
import androidx.glance.unit.ColorProvider
import androidx.glance.appwidget.SizeMode
import androidx.glance.layout.Alignment
import androidx.glance.appwidget.cornerRadius
import androidx.glance.layout.Box
import androidx.glance.layout.size
import androidx.glance.layout.Column
import androidx.glance.layout.Row
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.fillMaxWidth
import androidx.glance.layout.height
import java.time.LocalDate
import java.util.Locale
import androidx.glance.layout.padding
import androidx.glance.text.Text
import androidx.glance.text.TextStyle
import androidx.glance.text.FontWeight
import androidx.compose.ui.graphics.Color
import java.time.Instant
import java.util.UUID
import java.time.ZoneId
import java.time.format.DateTimeFormatter

private val refreshRevision = stringPreferencesKey("family_display_revision")

internal suspend fun refreshWidgets(context: Context) {
    val widget = FamilyWidget()
    val revision = UUID.randomUUID().toString()
    for (id in GlanceAppWidgetManager(context).getGlanceIds(FamilyWidget::class.java)) {
        // Only a revision marker enters Glance preferences; never credentials
        // or the actual snapshot. Active composition observes this state.
        updateAppWidgetState(context, id) { it[refreshRevision] = revision }
        widget.update(context, id)
    }
}

class FamilyWidgetReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = FamilyWidget()
}

class FamilyWidget : GlanceAppWidget() {
    override val sizeMode = SizeMode.Exact
    override suspend fun provideGlance(context: Context, id: GlanceId) {
        provideContent {
            val revision = currentState<Preferences>()[refreshRevision]
            val display = remember(revision) { WidgetStore.display(context) }
            Content(display, context.resources.configuration.fontScale)
        }
    }
    private val canvas = Color(0xFF10141B)
    private val panel = Color(0xFF1B222D)
    private val tile = Color(0xFF242E3B)
    private val todayTile = Color(0xFF263D3C)
    private val ink = Color(0xFFF3F5F7)
    private val muted = Color(0xFFC1CBD5)
    private val accent = Color(0xFF9CE4C1)

    private fun GlanceModifier.open(url: String?): GlanceModifier =
        if (url == null) this else clickable(startBrowserActivity(
            Intent(Intent.ACTION_VIEW, Uri.parse(url)).addCategory(Intent.CATEGORY_BROWSABLE)))

    @Composable private fun Caption(value: String, color: Color = ink, bold: Boolean = false,
                                      size: Int = 11, modifier: GlanceModifier = GlanceModifier) {
        Text(value, modifier = modifier, maxLines = 1, style = TextStyle(fontSize = size.sp,
            fontWeight = if (bold) FontWeight.Bold else FontWeight.Normal, color = ColorProvider(color)))
    }

    @Composable private fun Chip(value: WidgetChip, height: Int) {
        Row(GlanceModifier.fillMaxWidth().height(height.dp).padding(top = 1.dp).cornerRadius(7.dp)
            .background(tile).padding(horizontal = 5.dp, vertical = 0.dp),
            verticalAlignment = Alignment.CenterVertically) {
            val tint = value.mark.rgb?.let { Color(0xFF000000L or it) } ?: accent
            Box(GlanceModifier.size(9.dp).cornerRadius(5.dp).background(Color(0xFFCCD5DD)).padding(1.dp),
                contentAlignment = Alignment.Center) {
                Box(GlanceModifier.fillMaxSize().cornerRadius(5.dp).background(tint)) {}
            }
            Caption(if (value.mark.important) "★ " + value.title else value.title,
                size = 10, modifier = GlanceModifier.padding(start = 4.dp))
        }
    }

    @Composable private fun Content(display: WidgetStore.Display, fontScale: Float) {
        val size = LocalSize.current
        val wide = size.width >= 245.dp
        val today = LocalDate.now(ZoneId.of("Europe/Berlin"))
        val snapshot = display.snapshot
        val metrics = WidgetMetrics(fontScale)
        val dayGroups = snapshot?.calendar(today, if (wide) 4 else 2).orEmpty().chunked(if (wide) 2 else 1)
        val plan = metrics.plan(size.height.value, dayGroups.map { group -> group.maxOf { it.chips.size } },
            maxOf(snapshot?.taskChips?.size ?: 0, snapshot?.shoppingChips?.size ?: 0))
        Column(GlanceModifier.fillMaxSize().background(canvas).padding(8.dp)) {
            Row(GlanceModifier.fillMaxWidth().height(metrics.header.dp), verticalAlignment = Alignment.CenterVertically) {
                Caption("Familiengewebe", bold = true, size = 15,
                    modifier = GlanceModifier.defaultWeight().clickable(actionStartActivity<MainActivity>()))
                if (snapshot != null) {
                    val time = DateTimeFormatter.ofPattern("dd.MM. HH:mm", Locale.GERMAN)
                        .withZone(ZoneId.of("Europe/Berlin")).format(Instant.ofEpochMilli(display.fetchedAt))
                    Caption(time + if (snapshot.incomplete) " · unvollst." else "", muted, size = 9)
                }
            }
            if (snapshot == null) {
                Text(display.status, maxLines = 2, style = TextStyle(fontSize = 11.sp, color = ColorProvider(muted)))
            } else if (plan.compact) {
                val nextDay = dayGroups.asSequence().flatten().firstOrNull { it.chips.isNotEmpty() }
                val nextChip = nextDay?.chips?.firstOrNull()?.let { chip ->
                    if (nextDay.date == today) chip else chip.copy(title =
                        nextDay.date.format(DateTimeFormatter.ofPattern("dd.MM.")) + " · " + chip.title)
                }
                val preview = when {
                    nextChip != null -> nextChip to WidgetSection.CALENDAR
                    snapshot.taskChips.isNotEmpty() -> snapshot.taskChips.first() to WidgetSection.TASKS
                    snapshot.shoppingChips.isNotEmpty() -> snapshot.shoppingChips.first() to WidgetSection.SHOPPING
                    else -> null
                }
                Row(GlanceModifier.fillMaxWidth().padding(top = 3.dp).cornerRadius(7.dp).background(panel)) {
                    listOf("Kalender" to WidgetSection.CALENDAR, "Aufgaben" to WidgetSection.TASKS,
                        "Einkauf" to WidgetSection.SHOPPING).forEach { (label, section) ->
                        Box(GlanceModifier.defaultWeight().height(metrics.heading.dp)
                            .open(display.sectionUrls[section]).padding(horizontal = 3.dp),
                            contentAlignment = Alignment.Center) {
                            Caption(label, accent, true, size = 9)
                        }
                    }
                }
                if (preview != null && size.height.value >= 16 + metrics.header + 3 + metrics.heading + metrics.chip) {
                    Box(GlanceModifier.fillMaxWidth().open(display.sectionUrls[preview.second])) {
                        Chip(preview.first, metrics.chip)
                    }
                }
            } else {
                val calUrl = display.sectionUrls[WidgetSection.CALENDAR]
                Column(GlanceModifier.fillMaxWidth().padding(top = 3.dp).cornerRadius(10.dp)
                    .background(panel).open(calUrl).padding(horizontal = 6.dp, vertical = 3.dp)) {
                    val month = today.format(DateTimeFormatter.ofPattern("MMMM yyyy", Locale.GERMAN))
                    Caption(if (wide) "Kalender · " + month + "  ›" else "Kalender  ›", accent, true, 11,
                        modifier = GlanceModifier.height(metrics.heading.dp))
                    dayGroups.forEachIndexed { index, group ->
                        val calendarEntries = plan.dayRows[index]
                        if (calendarEntries == 0) return@forEachIndexed
                        Row(GlanceModifier.fillMaxWidth()) {
                            group.forEach { day ->
                                Column(GlanceModifier.defaultWeight().padding(end = 3.dp, top = 3.dp)
                                    .cornerRadius(7.dp).background(if (day.date == today) todayTile else tile)
                                    .open(calUrl).padding(horizontal = 5.dp, vertical = 2.dp)) {
                                    val label = day.date.format(DateTimeFormatter.ofPattern("EEE dd.MM.", Locale.GERMAN))
                                    Caption(if (day.date == today) "Heute · " + label else label,
                                        if (day.date == today) accent else ink, true, 10,
                                        modifier = GlanceModifier.height(metrics.dayLabel.dp))
                                    day.chips.take(calendarEntries).forEach { Chip(it, metrics.chip) }
                                    if (day.chips.isEmpty()) Caption("Keine Einträge", muted, size = 9,
                                        modifier = GlanceModifier.height(metrics.dayLabel.dp))
                                }
                            }
                        }
                    }
                }
                Row(GlanceModifier.fillMaxWidth().padding(top = 3.dp)) {
                    ListCard("Aufgaben", snapshot.taskChips, snapshot.tasksTruncated, display.sectionUrls[WidgetSection.TASKS],
                        GlanceModifier.defaultWeight().padding(end = 3.dp), plan.listRows, metrics)
                    ListCard("Einkauf", snapshot.shoppingChips, snapshot.shoppingTruncated, display.sectionUrls[WidgetSection.SHOPPING],
                        GlanceModifier.defaultWeight().padding(start = 3.dp), plan.listRows, metrics)
                }
            }
        }
    }

    @Composable private fun ListCard(label: String, values: List<WidgetChip>, truncated: Boolean, url: String?,
                                     modifier: GlanceModifier, limit: Int, metrics: WidgetMetrics) {
        Column(modifier.cornerRadius(10.dp).background(panel).open(url).padding(horizontal = 6.dp, vertical = 3.dp)) {
            Caption("$label  ${listCount(values.size, truncated)}  ›", accent, true, 10,
                modifier = GlanceModifier.height(metrics.heading.dp))
            // Nested groups keep each Glance Column within its direct-child limit.
            values.take(limit).chunked(8).forEach { group ->
                Column(GlanceModifier.fillMaxWidth()) { group.forEach { Chip(it, metrics.chip) } }
            }
            if (limit > 0 && values.isEmpty()) Caption("Keine offenen", muted, size = 9,
                modifier = GlanceModifier.height(metrics.dayLabel.dp))
        }
    }
}
