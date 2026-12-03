package net.heimgewebe.familiengewebe

import android.content.Context
import androidx.compose.runtime.Composable
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.glance.GlanceId
import androidx.glance.GlanceModifier
import androidx.glance.LocalSize
import androidx.glance.action.actionStartActivity
import androidx.glance.action.clickable
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.GlanceAppWidgetReceiver
import androidx.glance.appwidget.provideContent
import androidx.glance.background
import androidx.glance.unit.ColorProvider
import androidx.glance.appwidget.SizeMode
import androidx.glance.layout.Column
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.padding
import androidx.glance.text.Text
import androidx.glance.text.TextStyle
import androidx.glance.text.FontWeight
import androidx.compose.ui.graphics.Color
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter

class FamilyWidgetReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = FamilyWidget()
}

class FamilyWidget : GlanceAppWidget() {
    override val sizeMode = SizeMode.Exact
    override suspend fun provideGlance(context: Context, id: GlanceId) {
        val display = WidgetStore.display(context)
        provideContent { Content(display) }
    }
    @Composable private fun Content(display: WidgetStore.Display) {
        val snapshot = display.snapshot
        val tall = LocalSize.current.height >= 220.dp
        Column(GlanceModifier.fillMaxSize().background(Color(0xFFF0F4EA))
            .padding(12.dp).clickable(actionStartActivity<MainActivity>())) {
            Text("Familiengewebe", style = TextStyle(fontSize = 16.sp, fontWeight = FontWeight.Bold,
                color = ColorProvider(Color(0xFF20352A))))
            if (snapshot == null) {
                Text(display.status, style = TextStyle(fontSize = 12.sp, color = ColorProvider(Color(0xFF20352A))))
            } else {
                val time = DateTimeFormatter.ofPattern("dd.MM. HH:mm")
                    .withZone(ZoneId.of("Europe/Berlin")).format(Instant.ofEpochMilli(display.fetchedAt))
                Text("Stand: " + time + if (snapshot.incomplete) " · unvollständig" else "",
                    style = TextStyle(fontSize = 10.sp, color = ColorProvider(Color(0xFF42564A))))
                Text("Termine " + snapshot.events.size + " · Aufgaben " + snapshot.tasks.size +
                    " · Einkauf " + snapshot.shopping.size, maxLines = 1, style = TextStyle(fontSize = 11.sp, color = ColorProvider(Color(0xFF20352A))))
                if (tall) {
                    Section("Termine", snapshot.events.take(2))
                    Section("Aufgaben", snapshot.tasks.take(2))
                    Section("Einkauf", snapshot.shopping.take(2))
                } else {
                    val first = snapshot.events.firstOrNull() ?: snapshot.tasks.firstOrNull()
                        ?: snapshot.shopping.firstOrNull() ?: "Keine gemeinsamen Einträge"
                    Text(first, maxLines = 2, style = TextStyle(fontSize = 12.sp))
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
