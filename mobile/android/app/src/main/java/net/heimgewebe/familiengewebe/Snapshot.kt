package net.heimgewebe.familiengewebe

import org.json.JSONObject
import java.net.URI
import java.time.Instant
import java.time.LocalDate
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale

internal const val SNAPSHOT_PATH = "/api/v1/widget/snapshot/"
internal const val MAX_BYTES = 512 * 1024
// The longest window the endpoint offers. The widget scrolls through it.
internal const val SNAPSHOT_DAYS = 31

internal fun endpoint(value: String): URI {
    val uri = URI(value.trim())
    require(uri.scheme == "https" && uri.host != null && uri.userInfo == null &&
        uri.rawPath == SNAPSHOT_PATH && uri.rawQuery == null && uri.rawFragment == null &&
        (uri.port == -1 || uri.port in 1..65535))
    return uri
}

internal enum class WidgetSection(val query: String) {
    CALENDAR("calendar"), TASKS("tasks"), SHOPPING("shopping")
}

internal fun widgetPage(widgetUrl: String, section: WidgetSection): URI {
    val source = endpoint(widgetUrl)
    return URI(source.scheme, null, source.host, source.port, "/", "section=" + section.query, null)
}

internal fun shoppingPage(widgetUrl: String): URI = widgetPage(widgetUrl, WidgetSection.SHOPPING)

internal fun snapshotWithAppearance(widgetUrl: String, assignment: Boolean = true): URI {
    val source = endpoint(widgetUrl)
    return URI(source.scheme, null, source.host, source.port, source.path,
        "days=$SNAPSHOT_DAYS&appearance=1" + if (assignment) "&assignment=1" else "", null)
}

internal fun validLogin(value: String) = Regex("device-[0-9a-f]{32}").matches(value)
internal fun validSecret(value: String) = Regex("[A-Za-z0-9_-]{43}").matches(value)

private fun String.takeCodePoints(limit: Int): String =
    substring(0, offsetByCodePoints(0, minOf(limit, codePointCount(0, length))))

/** near and late: the entry is important and its warning window has begun or its deadline has passed. */
internal data class WidgetMark(val rgb: Long? = null, val important: Boolean = false,
                               val near: Boolean = false, val late: Boolean = false) {
    val attention get() = near || late
}
internal data class WidgetChip(val title: String, val mark: WidgetMark,
                               val due: LocalDate? = null, val quantity: String? = null)
internal data class CalendarEvent(val title: String, val date: LocalDate, val end: LocalDate,
                                  val time: String, val mark: WidgetMark,
                                  val startAt: Instant? = null, val endAt: Instant? = null)
internal data class CalendarDeadline(val title: String, val date: LocalDate, val mark: WidgetMark)
internal data class DayEntry(val title: String, val time: String, val mark: WidgetMark,
                             val deadline: Boolean = false, val past: Boolean = false, val next: Boolean = false)
internal data class CalendarDay(val date: LocalDate, val entries: List<DayEntry>)

private const val ALL_DAY = "Ganztägig"

private fun safeRgb(value: Any?): Long? = (value as? String)
    ?.takeIf { Regex("#[0-9a-fA-F]{6}").matches(it) }?.substring(1)?.toLongOrNull(16)

private fun instant(value: Any?): Instant? = (value as? String)
    ?.let { runCatching { OffsetDateTime.parse(it).toInstant() }.getOrNull() }

internal fun widgetMark(row: JSONObject, now: Instant = Instant.now()): WidgetMark {
    val appearance = row.optJSONObject("appearance")
    val assignment = row.optJSONObject("assignment")
    val personal = if (assignment?.optString("state") == "assigned") safeRgb(assignment.opt("color")) else null
    val important = appearance?.opt("important") == true && appearance.opt("done") != true && !row.optBoolean("done")
    val at = instant(appearance?.opt("attention_at"))
    val minutes = (appearance?.opt("warning_minutes") as? Int)?.takeIf { it in 1..10080 }
    val expires = appearance?.opt("expires") as? Boolean
    val warns = important && at != null && minutes != null && expires != null
    return WidgetMark(personal ?: safeRgb(appearance?.opt("color")), important,
        near = warns && now < at && now >= at!!.minusSeconds(minutes!! * 60L),
        late = warns && now >= at && expires == false)
}

private fun assignedTitle(row: JSONObject, title: String): String {
    val assignment = row.optJSONObject("assignment") ?: return title
    if (assignment.optString("state") !in listOf("assigned", "unavailable")) return title
    val label = (assignment.opt("label") as? String)?.trim()?.replace(Regex("\\s+"), " ")?.takeCodePoints(60)
    return if (label.isNullOrBlank()) title else "$title · $label"
}

internal data class Snapshot(val events: List<String>, val tasks: List<String>,
                             val shopping: List<String>, val incomplete: Boolean,
                             val from: LocalDate?, val until: LocalDate?,
                             val calendarEvents: List<CalendarEvent>, val deadlines: List<CalendarDeadline>,
                             val taskChips: List<WidgetChip>, val shoppingChips: List<WidgetChip>,
                             val tasksTruncated: Boolean, val shoppingTruncated: Boolean,
                             val eventsCapped: Boolean, val eventsIncomplete: Boolean,
                             val eventsInvalid: Boolean) {
    /**
     * Whether shown days may lack appointments. A full server window ends the calendar early, which is
     * no gap, unless it is already used up by today: that day is shown although only part of it is known.
     */
    fun partial(today: LocalDate) = eventsInvalid || eventsIncomplete &&
        (!eventsCapped || calendarEvents.none { it.date > today })

    fun calendar(today: LocalDate, maxDays: Int, now: Instant = Instant.now()): List<CalendarDay> {
        val end = until ?: return emptyList()
        val start = from ?: return emptyList()
        if (today < start || today >= end) return emptyList()
        // The API orders occurrences by start date. From the last delivered date
        // onward, an apparently free day can be an artefact of the server cap.
        val knownEnd = if (eventsCapped) {
            minOf(end, maxOf(today.plusDays(1), calendarEvents.maxOfOrNull { it.date } ?: today))
        } else end
        // Never claim a next appointment from an incomplete calendar.
        val next = if (eventsIncomplete) null else
            calendarEvents.filter { it.startAt != null && it.startAt >= now }.minByOrNull { it.startAt!! }
        return (0 until maxDays).map { today.plusDays(it.toLong()) }.takeWhile { it < knownEnd }.map { day ->
            val events = calendarEvents.filter { day >= it.date && day < it.end }.map {
                DayEntry(it.title, if (day > it.date && it.time != ALL_DAY) "Fortsetzung" else it.time, it.mark,
                    past = it.endAt != null && it.endAt <= now, next = it === next && day == it.date)
            }.sortedWith(compareBy({ !it.next }, { it.past }))
            CalendarDay(day, events + deadlines.filter { it.date == day }
                .map { DayEntry(it.title, "Fällig", it.mark, deadline = true) })
        }
    }

    companion object {
        fun parse(raw: String, now: Instant = Instant.now()): Snapshot {
            val root = JSONObject(raw)
            require(root.getInt("schema_version") == 1)
            require(root.getString("display_zone") == "Europe/Berlin")
            val dateFormat = DateTimeFormatter.ofPattern("dd.MM. HH:mm", Locale.GERMAN)
                .withZone(ZoneId.of("Europe/Berlin"))
            fun group(key: String, format: (JSONObject) -> String): List<String> {
                val rows = root.getJSONObject(key).getJSONArray("items")
                require(rows.length() <= 50)
                return (0 until rows.length()).map { format(rows.getJSONObject(it)).takeCodePoints(250) }
            }
            fun title(row: JSONObject) = row.getString("title").also { require(it.codePointCount(0, it.length) <= 200) }
                .replace(Regex("[\\r\\n\\t]"), " ")
            val events = group("events") { row ->
                val whenText = if (row.getBoolean("all_day")) row.getString("start").take(10)
                else dateFormat.format(Instant.parse(row.getString("start_at")))
                "$whenText · " + title(row)
            }
            val tasks = group("tasks") { assignedTitle(it, title(it)) }
            val shopping = group("shopping") { row ->
                val quantity = row.getString("quantity").takeCodePoints(100)
                assignedTitle(row, if (quantity.isBlank()) title(row) else title(row) + " · " + quantity)
            }
            val incomplete = listOf("events", "tasks", "shopping").any {
                root.getJSONObject(it).getBoolean("truncated")
            } || root.getJSONObject("events").optInt("invalid_count", 0) > 0
            fun date(row: JSONObject, field: String) =
                    row.optString(field).takeIf { it.isNotBlank() }?.let { runCatching { LocalDate.parse(it) }.getOrNull() }
            val berlin = ZoneId.of("Europe/Berlin")
            val clock = DateTimeFormatter.ofPattern("HH:mm").withZone(berlin)
            val calendarEvents = events.indices.mapNotNull { i ->
                val row = root.getJSONObject("events").getJSONArray("items").getJSONObject(i)
                val day = date(row, "start") ?: return@mapNotNull null
                val end = date(row, "end")?.takeIf { it > day } ?: return@mapNotNull null
                if (row.getBoolean("all_day")) {
                    return@mapNotNull CalendarEvent(title(row), day, end, ALL_DAY, widgetMark(row, now))
                }
                val startAt = Instant.parse(row.getString("start_at"))
                val endAt = instant(row.opt("end_at"))?.takeIf { it > startAt }
                val open = row.opt("open_end") == true || instant(row.opt("end_at")) == startAt
                CalendarEvent(title(row), day, end, (if (open) "ab " else "") + clock.format(startAt),
                    widgetMark(row, now), startAt, if (open) null else endAt)
            }
            val taskRows = root.getJSONObject("tasks").getJSONArray("items")
            val taskChips = tasks.indices.mapNotNull { i ->
                val row = taskRows.getJSONObject(i)
                if (row.optBoolean("done")) return@mapNotNull null
                WidgetChip(assignedTitle(row, title(row)), widgetMark(row, now), due = date(row, "due"))
            }.sortedWith(compareBy(nullsLast(naturalOrder<LocalDate>())) { it.due })
            val deadlines = taskChips.mapNotNull { chip ->
                chip.due?.let { CalendarDeadline(chip.title, it, chip.mark) }
            }
            val shoppingRows = root.getJSONObject("shopping").getJSONArray("items")
            val shoppingChips = shopping.indices.mapNotNull { i ->
                val row = shoppingRows.getJSONObject(i)
                if (row.optBoolean("done")) return@mapNotNull null
                val quantity = row.getString("quantity").trim().replace(Regex("\\s+"), " ")
                    .takeCodePoints(100).takeIf { it.isNotBlank() }
                WidgetChip(assignedTitle(row, title(row)), widgetMark(row, now), quantity = quantity)
            }
            val eventsCapped = root.getJSONObject("events").getBoolean("truncated") && events.size == 50
            return Snapshot(events, tasks, shopping, incomplete, date(root, "from"),
                date(root, "to_exclusive"), calendarEvents, deadlines, taskChips, shoppingChips,
                root.getJSONObject("tasks").getBoolean("truncated"),
                root.getJSONObject("shopping").getBoolean("truncated"), eventsCapped,
                root.getJSONObject("events").getBoolean("truncated") ||
                    root.getJSONObject("events").optInt("invalid_count", 0) > 0,
                root.getJSONObject("events").optInt("invalid_count", 0) > 0)
        }
    }
}
