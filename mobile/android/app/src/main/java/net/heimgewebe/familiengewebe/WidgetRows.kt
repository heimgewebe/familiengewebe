package net.heimgewebe.familiengewebe

import android.content.Context
import android.content.res.ColorStateList
import android.os.Build
import android.view.View
import android.widget.RemoteViews
import kotlin.math.roundToInt

/**
 * Days, entries and list items as fixed layouts, which hold sizes, fonts and the usual colours.
 * Composed in Glance the same row is several times larger, and every update must fit into one
 * message that also carries the widget for each further size the launcher asks for.
 */
internal class WidgetRows(context: Context) {
    private val name = context.packageName
    private val density = context.resources.displayMetrics.density

    fun days(block: WidgetBlock.Days) = RemoteViews(name, R.layout.widget_days).apply {
        block.cards.forEach { addView(R.id.widget_row, day(it)) }
    }

    fun items(block: WidgetBlock.Items) = if (block.chips.size == 1) item(block.chips.single()) else
        RemoteViews(name, R.layout.widget_items).apply { block.chips.forEach { addView(R.id.widget_row, item(it)) } }

    private fun RemoteViews.width(id: Int, dp: Int) = setInt(id, "setWidth", (dp * density).roundToInt())

    private fun RemoteViews.text(id: Int, value: WidgetText, rgb: Long? = null) {
        setTextViewText(id, value.value)
        // Wrapped text needs the planned width; a single line takes its own.
        if (value.lines > 1) width(id, value.width)
        rgb?.let { setTextColor(id, argb(it)) }
    }

    private fun argb(rgb: Long) = (0xFF000000L or rgb).toInt()

    private fun RemoteViews.fill(rgb: Long) {
        // Before Android 12 a launcher cannot tint the rounded shape; the box is then square.
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            setColorStateList(R.id.widget_box, "setBackgroundTintList", ColorStateList.valueOf(argb(rgb)))
        } else setInt(R.id.widget_box, "setBackgroundColor", argb(rgb))
    }

    private fun day(card: DayCard): RemoteViews {
        val empty = card.number != null
        val inset = if (empty) EMPTY_INSET else CELL_INSET
        val beside = card.month != null && card.monthBeside
        val layout = when {
            empty -> R.layout.widget_day_empty
            card.month == null -> R.layout.widget_day
            beside -> R.layout.widget_day_month_beside
            else -> R.layout.widget_day_month_below
        }
        return RemoteViews(name, layout).apply {
            val accent = WidgetColors.ACCENT.takeIf { card.today }
            text(R.id.widget_date, card.head, accent)
            card.number?.let { text(R.id.widget_number, it, accent) }
            card.month?.let {
                text(R.id.widget_month, it)
                if (empty) setViewVisibility(R.id.widget_month, View.VISIBLE)
            }
            // An entry fills its card, so one full-width text gives the card its width.
            if (card.entries.isEmpty()) width(R.id.widget_date, card.width - 2 * inset)
            if (card.today) fill(WidgetColors.ACCENT_SOFT) else if (card.weekend) fill(WidgetColors.WEEKEND)
            card.entries.forEach { addView(R.id.widget_box, entry(it, card.width - 2 * inset)) }
            card.more?.let { more ->
                addView(R.id.widget_box, RemoteViews(name, R.layout.widget_more).apply { text(R.id.widget_label, more) })
            }
        }
    }

    private fun entry(value: EntryBox, width: Int): RemoteViews {
        val entry = value.entry
        val layout = when {
            entry.mark.attention -> R.layout.widget_entry_warning
            entry.next -> R.layout.widget_entry_next
            entry.past -> R.layout.widget_entry_past
            else -> R.layout.widget_entry
        }
        return RemoteViews(name, layout).apply {
            val tint = entry.mark.rgb?.let(WidgetColors::tint)
            val ink = WidgetColors.ON_TINT.takeIf { tint != null && !entry.past }
            text(R.id.widget_time, value.time, ink)
            setTextViewText(R.id.widget_label, value.title.value)
            width(R.id.widget_label, width - 2 * ENTRY_PAD_X)
            ink?.let { setTextColor(R.id.widget_label, argb(it)) }
            if (tint != null) fill(tint) else if (entry.deadline || entry.next) fill(WidgetColors.ACCENT_SOFT)
        }
    }

    private fun item(value: ItemChip): RemoteViews {
        val mark = value.chip.mark
        val layout = if (mark.attention) R.layout.widget_item_warning
            else if (value.label.font == WidgetFont.URGENT) R.layout.widget_item_urgent else R.layout.widget_item
        return RemoteViews(name, layout).apply {
            val tint = mark.rgb?.let(WidgetColors::tint)
            val ink = if (tint != null) WidgetColors.ON_TINT else WidgetColors.WARNING.takeIf { value.overdue }
            text(R.id.widget_mark, value.mark, ink)
            text(R.id.widget_label, value.label, ink)
            val fill = tint ?: if (value.overdue) WidgetColors.WARNING_SOFT
                else WidgetColors.ACCENT_SOFT.takeIf { value.today }
            fill?.let { fill(it) }
        }
    }
}
