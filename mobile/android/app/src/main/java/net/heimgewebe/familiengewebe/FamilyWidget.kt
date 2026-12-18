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
import androidx.glance.layout.Column
import androidx.glance.layout.Row
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.fillMaxWidth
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
            Content(display)
        }
    }
    @Composable private fun Content(display: WidgetStore.Display) {
        val snapshot = display.snapshot
        val size = LocalSize.current
        val tall = size.height >= 220.dp
        val today = LocalDate.now(ZoneId.of("Europe/Berlin"))
        val dayCount = if (!tall) 1 else if (size.width >= 300.dp) 4 else 3
        Column(GlanceModifier.fillMaxSize().background(Color(0xFFF0F4EA))
            .padding(12.dp)) {
            Row {
                Text("Familiengewebe", modifier = GlanceModifier.clickable(actionStartActivity<MainActivity>()),
                    style = TextStyle(fontSize = 16.sp, fontWeight = FontWeight.Bold, color = ColorProvider(Color(0xFF20352A))))
                display.shoppingUrl?.let { url ->
                    Text("Einkauf öffnen", modifier = GlanceModifier.padding(start = 8.dp)
                        .clickable(startBrowserActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)).addCategory(Intent.CATEGORY_BROWSABLE))),
                        style = TextStyle(fontSize = 11.sp, color = ColorProvider(Color(0xFF20352A))))
                }
            }
            if (snapshot == null) {
                Text(display.status, style = TextStyle(fontSize = 12.sp, color = ColorProvider(Color(0xFF20352A))))
            } else {
                val time = DateTimeFormatter.ofPattern("dd.MM. HH:mm")
                    .withZone(ZoneId.of("Europe/Berlin")).format(Instant.ofEpochMilli(display.fetchedAt))
                Text("Stand: " + time + if (snapshot.incomplete) " · unvollständig" else "",
                    style = TextStyle(fontSize = 10.sp, color = ColorProvider(Color(0xFF42564A))))
                val days = snapshot.calendar(today, dayCount)
                if (days.isEmpty()) {
                    Section("Termine", snapshot.events.take(if (tall) 2 else 1))
                } else {
                    val firstDate = days.first().date.format(DateTimeFormatter.ofPattern("MMMM yyyy", Locale.GERMAN))
                    Text(firstDate, modifier = GlanceModifier.padding(top = 5.dp),
                        style = TextStyle(fontWeight = FontWeight.Bold, fontSize = 13.sp, color = ColorProvider(Color(0xFF20352A))))
                    days.chunked(if (size.width >= 245.dp) 2 else 1).forEach { group ->
                        Row(GlanceModifier.fillMaxWidth()) {
                            group.forEach { day ->
                                Column(GlanceModifier.defaultWeight().padding(end = 4.dp, top = 4.dp)
                                    .background(if (day.date == today) Color(0xFFD8EADB) else Color(0xFFE5EDE1))
                                    .padding(horizontal = 6.dp, vertical = 4.dp)) {
                                    val label = day.date.format(DateTimeFormatter.ofPattern("EEE dd.MM.", Locale.GERMAN))
                                    Text(if (day.date == today) "Heute · " + label else label,
                                        maxLines = 1, style = TextStyle(fontSize = 11.sp, fontWeight = FontWeight.Bold))
                                    day.entries.take(if (size.width < 245.dp) 1 else 2).forEach {
                                        Text(it, maxLines = 1, style = TextStyle(fontSize = 10.sp))
                                    }
                                    if (day.entries.isEmpty()) Text("–", style = TextStyle(fontSize = 10.sp))
                                    val hidden = day.entries.size - if (size.width < 245.dp) 1 else 2
                                    if (hidden > 0) Text("+$hidden weitere", maxLines = 1, style = TextStyle(fontSize = 9.sp))
                                }
                            }
                        }
                    }
                }
                if (tall && size.height >= 250.dp) {
                    Section("Aufgaben", snapshot.tasks.take(if (size.height >= 295.dp) 2 else 1))
                    Section("Einkauf", snapshot.shopping.take(if (size.height >= 295.dp) 2 else 1))
                }
            }
        }
    }
    @Composable private fun Section(label: String, values: List<String>) {
        Text(label, style = TextStyle(fontWeight = FontWeight.Bold, fontSize = 11.sp, color = ColorProvider(Color(0xFF20352A))))
        Text(if (values.isEmpty()) "–" else values.joinToString("\n"), maxLines = 2,
            style = TextStyle(fontSize = 11.sp))
    }
}
