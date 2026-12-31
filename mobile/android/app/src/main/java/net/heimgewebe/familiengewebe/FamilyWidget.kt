package net.heimgewebe.familiengewebe

import android.content.Context
import android.content.Intent
import android.graphics.Typeface
import android.net.Uri
import android.text.Layout
import android.view.LayoutInflater
import android.view.View.MeasureSpec
import android.view.ViewGroup
import android.widget.TextView
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.glance.ColorFilter
import androidx.glance.GlanceId
import androidx.glance.GlanceModifier
import androidx.glance.Image
import androidx.glance.ImageProvider
import androidx.glance.LocalContext
import androidx.glance.LocalSize
import androidx.glance.action.ActionParameters
import androidx.glance.action.actionStartActivity
import androidx.glance.action.clickable
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.GlanceAppWidgetManager
import androidx.glance.appwidget.GlanceAppWidgetReceiver
import androidx.glance.appwidget.SizeMode
import androidx.glance.appwidget.action.ActionCallback
import androidx.glance.appwidget.action.actionRunCallback
import androidx.glance.appwidget.action.actionStartActivity as startBrowserActivity
import androidx.glance.appwidget.cornerRadius
import androidx.glance.appwidget.lazy.LazyColumn
import androidx.glance.appwidget.lazy.itemsIndexed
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
import androidx.glance.layout.fillMaxWidth
import androidx.glance.layout.height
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

    private fun color(rgb: Long) = Color(0xFF000000L or rgb)

    private fun GlanceModifier.fill(rgb: Long, radius: Int) = background(color(rgb)).cornerRadius(radius.dp)

    private fun GlanceModifier.open(url: String?): GlanceModifier =
        if (url == null) this else clickable(startBrowserActivity(
            Intent(Intent.ACTION_VIEW, Uri.parse(url)).addCategory(Intent.CATEGORY_BROWSABLE)))

    @Composable
    private fun Caption(value: WidgetText, rgb: Long, start: Int = 0) {
        Text(value.value, modifier = GlanceModifier.width((value.width + start).dp).padding(start = start.dp),
            maxLines = value.lines, style = TextStyle(fontSize = value.font.sizeSp.sp,
                fontFamily = FontFamily.SansSerif,
                fontWeight = if (value.font.bold) FontWeight.Bold else FontWeight.Normal,
                color = ColorProvider(color(rgb))))
    }

    /**
     * A filled shape, passed on as the modifier of its content: every further container makes the
     * update larger. A frame is a second shape behind the first, because Glance has no border.
     */
    @Composable
    private fun Shape(frame: Long?, fill: Long, radius: Int, width: Int, height: Int,
                      padX: Int, padY: Int, content: @Composable (GlanceModifier) -> Unit) {
        val outer = GlanceModifier.width(width.dp).height(height.dp)
        if (frame == null) {
            content(outer.fill(fill, radius).padding(horizontal = padX.dp, vertical = padY.dp))
        } else {
            Box(outer.fill(frame, radius).padding(1.dp)) {
                content(GlanceModifier.fillMaxSize().fill(fill, radius - 1)
                    .padding(horizontal = (padX - 1).dp, vertical = (padY - 1).dp))
            }
        }
    }

    @Composable
    private fun Entry(value: EntryBox, width: Int) {
        val entry = value.entry
        val tint = entry.mark.rgb?.let(WidgetColors::tint)
        val frame = if (entry.mark.attention) WidgetColors.WARNING else if (entry.next) WidgetColors.ACCENT else null
        val fill = tint ?: if (entry.deadline || entry.next) WidgetColors.ACCENT_SOFT else WidgetColors.CARD
        Box(GlanceModifier.padding(top = CELL_GAP.dp)) {
            Shape(frame, fill, 6, width, value.height, ENTRY_PAD_X, ENTRY_PAD_Y) { shape ->
                Column(shape) {
                    Caption(value.time, if (tint != null) WidgetColors.ON_TINT
                        else if (entry.past) WidgetColors.MUTED else WidgetColors.ACCENT)
                    Caption(value.title, if (entry.past) WidgetColors.MUTED
                        else if (tint != null) WidgetColors.ON_TINT else WidgetColors.INK)
                }
            }
        }
    }

    @Composable
    private fun Entries(values: List<EntryBox>, width: Int) {
        // The card also holds its heading and the count of hidden entries.
        val most = GLANCE_CHILDREN - 2
        if (values.size <= most) values.forEach { Entry(it, width) }
        else values.chunked((values.size + most - 1) / most).forEach { part ->
            Column { Entries(part, width) }
        }
    }

    @Composable
    private fun Card(value: DayCard, height: Int) {
        val inset = if (value.entries.isEmpty()) EMPTY_INSET else CELL_INSET
        val headColor = if (value.today) WidgetColors.ACCENT else
            if (value.entries.isEmpty()) WidgetColors.MUTED else WidgetColors.INK
        Column(GlanceModifier.width(value.width.dp).height(height.dp)
            .fill(if (value.today) WidgetColors.ACCENT_SOFT else if (value.weekend) WidgetColors.WEEKEND
                else WidgetColors.CARD_DARK, 9)
            .padding(horizontal = inset.dp, vertical = CELL_PAD.dp)) {
            // Date and month are one child.
            if (value.monthBeside && value.month != null) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Caption(value.head, headColor)
                    Caption(value.month, WidgetColors.MUTED, start = HEAD_GAP)
                }
            } else {
                Column {
                    Caption(value.head, headColor)
                    value.number?.let {
                        Spacer(GlanceModifier.height(CELL_GAP.dp))
                        Caption(it, if (value.today) WidgetColors.ACCENT else WidgetColors.INK)
                    }
                    value.month?.let {
                        Spacer(GlanceModifier.height(CELL_GAP.dp))
                        Caption(it, WidgetColors.MUTED)
                    }
                }
            }
            Entries(value.entries, value.width - 2 * CELL_INSET)
            value.more?.let {
                Box(GlanceModifier.padding(top = CELL_GAP.dp)) { Caption(it, WidgetColors.MUTED) }
            }
        }
    }

    @Composable
    private fun Item(value: ItemChip) {
        val tint = value.chip.mark.rgb?.let(WidgetColors::tint)
        val fill = tint ?: if (value.overdue) WidgetColors.WARNING_SOFT
            else if (value.today) WidgetColors.ACCENT_SOFT else WidgetColors.CARD
        val ink = if (tint != null) WidgetColors.ON_TINT else if (value.overdue) WidgetColors.WARNING else null
        Shape(if (value.chip.mark.attention) WidgetColors.WARNING else null, fill, 8,
            value.width, value.height, CHIP_PAD_X, CHIP_PAD_Y) { shape ->
            Row(shape, verticalAlignment = Alignment.CenterVertically) {
                Caption(value.mark, ink ?: WidgetColors.ACCENT)
                Caption(value.label, ink ?: WidgetColors.INK, start = MARK_GAP)
            }
        }
    }

    @Composable
    private fun Heading(value: WidgetBlock.Head) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Caption(value.title, WidgetColors.ACCENT)
            Caption(value.count, WidgetColors.MUTED, start = HEAD_GAP)
        }
    }

    /** The gap to the left neighbour is padding: ten cards or chips stay ten children. */
    @Composable
    private fun Spaced(index: Int, gap: Int, content: @Composable () -> Unit) {
        if (index == 0) content() else Box(GlanceModifier.padding(start = gap.dp)) { content() }
    }

    @Composable
    private fun Block(value: WidgetBlock) {
        when (value) {
            is WidgetBlock.Days -> Row {
                value.cards.forEachIndexed { index, card -> Spaced(index, CARD_GAP) { Card(card, value.body) } }
            }
            is WidgetBlock.Items -> if (value.chips.size == 1) Item(value.chips.single()) else Row {
                value.chips.forEachIndexed { index, chip -> Spaced(index, CHIP_GAP) { Item(chip) } }
            }
            is WidgetBlock.Head -> Heading(value)
            is WidgetBlock.Note -> Caption(value.text, WidgetColors.MUTED)
        }
    }

    private fun section(value: WidgetBlock) = when (value) {
        is WidgetBlock.Days -> WidgetSection.CALENDAR
        is WidgetBlock.Items -> value.section
        is WidgetBlock.Head -> value.section
        is WidgetBlock.Note -> value.section
    }

    /** The only scrolling Android offers to widgets: up and down, each list on its own. */
    @Composable
    private fun Area(value: WidgetArea, width: Int, links: Map<WidgetSection, String>) {
        LazyColumn(GlanceModifier.width(width.dp).height(value.height.dp)) {
            itemsIndexed(value.blocks, itemId = { index, _ -> index.toLong() }) { _, block ->
                Box(GlanceModifier.fillMaxWidth().height(block.height.dp).padding(top = block.top.dp)
                    .open(links[section(block)])) { Block(block) }
            }
        }
    }

    @Composable
    private fun Stamp(value: WidgetText, height: Int = value.height) {
        Row(GlanceModifier.height(height.dp).clickable(actionRunCallback<RefreshAction>()),
            verticalAlignment = Alignment.CenterVertically) {
            Caption(value, WidgetColors.MUTED)
            Spacer(GlanceModifier.width(HEAD_GAP.dp))
            Image(ImageProvider(R.drawable.refresh), "Jetzt aktualisieren", GlanceModifier.size(REFRESH_ICON.dp),
                colorFilter = ColorFilter.tint(ColorProvider(color(WidgetColors.ACCENT))))
        }
    }

    @Composable
    private fun Pane(value: WidgetPane, stamp: WidgetText?, links: Map<WidgetSection, String>) {
        Column(GlanceModifier.width(value.width.dp)) {
            value.head?.let { head ->
                Row(GlanceModifier.width(value.width.dp).height((head.height + ROW_GAP).dp),
                    verticalAlignment = Alignment.Top) {
                    Box(GlanceModifier.defaultWeight().open(links[head.section])) { Heading(head) }
                    stamp?.let { Stamp(it, head.height) }
                }
            }
            Area(value.area, value.width, links)
        }
    }

    @Composable
    internal fun Content(display: WidgetStore.Display, today: LocalDate = LocalDate.now(berlin),
                         now: Instant = Instant.now()) {
        val size = LocalSize.current
        val context = LocalContext.current
        val configuration = context.resources.configuration
        val stamp = stampFormat.format(Instant.ofEpochMilli(display.fetchedAt))
        val plan = remember(size, display, today, configuration.fontScale, configuration.densityDpi,
            configuration.locales) {
            WidgetMetrics(AndroidWidgetText(context)).plan(size.width.value, size.height.value,
                today, display.snapshot, stamp, display.status, now)
        }
        val frame = GlanceModifier.fillMaxSize().background(color(WidgetColors.CANVAS))
            .padding(horizontal = PAD_X.dp, vertical = PAD_Y.dp)
        if (plan.message != null) {
            Box(frame.clickable(actionStartActivity<MainActivity>()), contentAlignment = Alignment.CenterStart) {
                Caption(plan.message, WidgetColors.MUTED)
            }
            return
        }
        Column(frame) {
            plan.calendar?.let {
                Area(it, plan.width, display.sectionUrls)
                Spacer(GlanceModifier.height(SECTION_GAP.dp))
            }
            Row(verticalAlignment = Alignment.Top) {
                plan.panes.forEachIndexed { index, pane ->
                    if (index > 0) Spacer(GlanceModifier.width(PANE_GAP.dp))
                    Pane(pane, plan.stamp.takeIf { index == plan.stampIn }, display.sectionUrls)
                }
            }
            if (plan.stamp != null && plan.stampIn < 0) {
                Spacer(GlanceModifier.height(ROW_GAP.dp))
                Stamp(plan.stamp)
            }
        }
    }
}

/** Tapping the fetch time asks for new data; the widget redraws when they have arrived. */
class RefreshAction : ActionCallback {
    override suspend fun onAction(context: Context, glanceId: GlanceId, parameters: ActionParameters) {
        if (WidgetStore.configured(context)) Refresh.now(context)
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
            // Without a parent there are none, and setText on a measured view then fails.
            layoutParams = ViewGroup.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT)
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
