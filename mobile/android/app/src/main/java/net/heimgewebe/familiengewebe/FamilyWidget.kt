package net.heimgewebe.familiengewebe

import android.content.Context
import android.content.Intent
import android.graphics.Typeface
import android.net.Uri
import android.text.Layout
import android.view.LayoutInflater
import android.view.View.MeasureSpec
import android.widget.TextView
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.glance.GlanceId
import androidx.glance.GlanceModifier
import androidx.glance.LocalContext
import androidx.glance.LocalSize
import androidx.glance.action.actionStartActivity
import androidx.glance.action.clickable
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.GlanceAppWidgetManager
import androidx.glance.appwidget.GlanceAppWidgetReceiver
import androidx.glance.appwidget.SizeMode
import androidx.glance.appwidget.action.actionStartActivity as startBrowserActivity
import androidx.glance.appwidget.cornerRadius
import androidx.glance.appwidget.provideContent
import androidx.glance.appwidget.state.updateAppWidgetState
import androidx.glance.background
import androidx.glance.currentState
import androidx.glance.layout.Alignment
import androidx.glance.layout.Box
import androidx.glance.layout.Column
import androidx.glance.layout.Row
import androidx.glance.layout.Spacer
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.padding
import androidx.glance.layout.size
import androidx.glance.layout.width
import androidx.glance.text.FontFamily
import androidx.glance.text.FontWeight
import androidx.glance.text.Text
import androidx.glance.text.TextStyle
import androidx.glance.unit.ColorProvider
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale
import java.util.UUID
import kotlin.math.ceil

private val refreshRevision = stringPreferencesKey("family_display_revision")
private val berlin = ZoneId.of("Europe/Berlin")
private val stampFormat = DateTimeFormatter.ofPattern("dd.MM. HH:mm", Locale.GERMAN).withZone(berlin)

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

    private val canvas = Color(0xFF10141B)
    private val panel = Color(0xFF1B222D)
    private val tile = Color(0xFF242E3B)
    private val todayTile = Color(0xFF263D3C)
    private val lateTile = Color(0xFF462C2E)
    private val ink = Color(0xFFF3F5F7)
    private val muted = Color(0xFFC1CBD5)
    private val accent = Color(0xFF9CE4C1)
    private val warning = Color(0xFFFFC0AE)

    private fun GlanceModifier.open(url: String?): GlanceModifier =
        if (url == null) this else clickable(startBrowserActivity(
            Intent(Intent.ACTION_VIEW, Uri.parse(url)).addCategory(Intent.CATEGORY_BROWSABLE)))

    @Composable
    private fun Caption(value: WidgetText, color: Color) {
        Text(value.value, modifier = GlanceModifier.width(value.width.dp),
            maxLines = value.lines, style = TextStyle(fontSize = value.font.sizeSp.sp,
                fontFamily = FontFamily.SansSerif,
                fontWeight = if (value.font.bold) FontWeight.Bold else FontWeight.Normal,
                color = ColorProvider(color)))
    }

    @Composable
    private fun Cell(value: WidgetCell) {
        val chip = value.chip
        if (chip != null) {
            Row(GlanceModifier.width(value.width.dp)
                .cornerRadius(6.dp).background(if (value.overdue) lateTile else tile)
                .padding(horizontal = value.insetX.dp, vertical = value.insetY.dp),
                verticalAlignment = Alignment.CenterVertically) {
                val tint = chip.mark.rgb?.let { Color(0xFF000000L or it) } ?: accent
                Box(GlanceModifier.size(8.dp).cornerRadius(4.dp).background(Color(0xFFCCD5DD)).padding(1.dp),
                    contentAlignment = Alignment.Center) {
                    Box(GlanceModifier.fillMaxSize().cornerRadius(4.dp).background(tint)) {}
                }
                Spacer(GlanceModifier.width((MARK_WIDTH - 8).dp))
                Caption(value.text, if (value.overdue) warning else ink)
            }
        } else if (value.date != null) {
            Box(GlanceModifier.width(value.width.dp).cornerRadius(4.dp)
                .background(if (value.today) todayTile else tile).padding(horizontal = value.insetX.dp)) {
                Caption(value.text, if (value.today) accent else ink)
            }
        } else {
            Caption(value.text, if (value.text.font == WidgetFont.TITLE) ink else muted)
        }
    }

    @Composable
    private fun LineCells(cells: List<WidgetCell>) {
        cells.forEachIndexed { index, cell ->
            if (index > 0) Spacer(GlanceModifier.width(CELL_GAP.dp))
            Cell(cell)
        }
    }

    @Composable
    private fun Line(line: WidgetLine, top: Int) {
        Row(GlanceModifier.padding(top = top.dp), verticalAlignment = Alignment.CenterVertically) {
            if (line.cells.size <= CELLS_PER_GLANCE_ROW) {
                LineCells(line.cells)
            } else {
                line.cells.chunked(CELLS_PER_GLANCE_ROW).forEachIndexed { index, cells ->
                    if (index > 0) Spacer(GlanceModifier.width(CELL_GAP.dp))
                    Row(verticalAlignment = Alignment.CenterVertically) { LineCells(cells) }
                }
            }
        }
    }

    @Composable
    private fun Lines(rows: List<WidgetLine>) {
        if (rows.size <= 8) {
            rows.forEach { Line(it, ROW_GAP) }
        } else {
            // Keep each RemoteViews container within Glance's direct-child limit.
            rows.chunked((rows.size + 7) / 8).forEach { group -> Column { Lines(group) } }
        }
    }

    @Composable
    private fun Panel(value: WidgetPanel, links: Map<WidgetSection, String>) {
        Column(GlanceModifier.width(value.width.dp).cornerRadius(8.dp)
            .background(panel).open(links[value.section])
            .padding(horizontal = PANEL_INSET.dp, vertical = value.insetY.dp)) {
            Caption(value.heading, accent)
            // The heading is already one direct child of the panel.
            if (value.rows.isNotEmpty()) Column { Lines(value.rows) }
        }
    }

    @Composable
    private fun Content(display: WidgetStore.Display) {
        val size = LocalSize.current
        val context = LocalContext.current
        val configuration = context.resources.configuration
        val today = LocalDate.now(berlin)
        val stamp = stampFormat.format(Instant.ofEpochMilli(display.fetchedAt))
        val plan = remember(size, display, today, configuration.fontScale, configuration.densityDpi,
            configuration.locales) {
            WidgetMetrics(AndroidWidgetText(context)).plan(size.width.value, size.height.value,
                today, display.snapshot, stamp, display.status)
        }
        Column(GlanceModifier.fillMaxSize().background(canvas).padding(WIDGET_INSET.dp)) {
            if (plan.header.isNotEmpty()) {
                Column(GlanceModifier.width(plan.width.dp).clickable(actionStartActivity<MainActivity>())) {
                    plan.header.forEachIndexed { index, line -> Line(line, if (index > 0) ROW_GAP else 0) }
                }
            }
            plan.bands.forEach { band ->
                Row(GlanceModifier.width(plan.width.dp).padding(top = plan.sectionGap.dp),
                    verticalAlignment = Alignment.Top) {
                    band.forEachIndexed { index, card ->
                        if (index > 0) Spacer(GlanceModifier.width(SECTION_GAP.dp))
                        Panel(card, display.sectionUrls)
                    }
                }
            }
        }
    }
}

/** Measure the same TextView Glance inflates in RemoteViews, with Android's SP conversion and fonts. */
private class AndroidWidgetText(context: Context) : WidgetTextMeasurer {
    private val density = context.resources.displayMetrics.density
    private val inflater = LayoutInflater.from(context)
    private val cache = mutableMapOf<Triple<String, WidgetFont, Int>, WidgetText>()
    private val views = WidgetFont.entries.associateWith { font ->
        (inflater.inflate(androidx.glance.appwidget.R.layout.glance_text, null) as TextView).apply {
            textSize = font.sizeSp.toFloat()
            setTypeface(Typeface.SANS_SERIF, if (font.bold) Typeface.BOLD else Typeface.NORMAL)
            ellipsize = null
        }
    }

    override fun measure(value: String, font: WidgetFont, width: Int): WidgetText =
        cache.getOrPut(Triple(value, font, width)) {
            val view = views.getValue(font)
            view.text = value
            // Leave a pixel/dp margin for RemoteViews rounding and the launcher's text layout.
            val limit = ((width - 1) * density).toInt().coerceAtLeast(1)
            val pixels = ceil(Layout.getDesiredWidth(value, view.paint)).toInt().coerceIn(1, limit)
            view.measure(MeasureSpec.makeMeasureSpec(pixels, MeasureSpec.EXACTLY),
                MeasureSpec.makeMeasureSpec(0, MeasureSpec.UNSPECIFIED))
            WidgetText(value, font, (ceil(pixels / density).toInt() + 1).coerceAtMost(width),
                ceil(view.measuredHeight / density).toInt() + 1, view.lineCount.coerceAtLeast(1))
        }
}
