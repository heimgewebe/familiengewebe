package net.heimgewebe.familiengewebe

import org.json.JSONObject
import java.net.URI
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale

internal const val SNAPSHOT_PATH = "/api/v1/widget/snapshot/"
internal const val MAX_BYTES = 512 * 1024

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
    return URI(source.scheme, null, source.host, source.port, source.path, if (assignment) "appearance=1&assignment=1" else "appearance=1", null)
}

internal fun validLogin(value: String) = Regex("device-[0-9a-f]{32}").matches(value)
internal fun validSecret(value: String) = Regex("[A-Za-z0-9_-]{43}").matches(value)

private fun String.takeCodePoints(limit: Int): String =
    substring(0, offsetByCodePoints(0, minOf(limit, codePointCount(0, length))))

internal data class WidgetMark(val rgb: Long? = null, val important: Boolean = false)
internal data class WidgetChip(val title: String, val mark: WidgetMark,
                               val due: LocalDate? = null, val quantity: String? = null)
internal data class CalendarEvent(val title: String, val date: LocalDate, val end: LocalDate,
                                  val time: String, val mark: WidgetMark)
internal data class CalendarDeadline(val title: String, val date: LocalDate, val mark: WidgetMark)
internal data class CalendarDay(val date: LocalDate, val chips: List<WidgetChip>) {
    val entries get() = chips.map { it.title }
}

private fun safeRgb(value: Any?): Long? = (value as? String)
    ?.takeIf { Regex("#[0-9a-fA-F]{6}").matches(it) }?.substring(1)?.toLongOrNull(16)

internal fun widgetMark(row: JSONObject): WidgetMark {
    val appearance = row.optJSONObject("appearance")
    val assignment = row.optJSONObject("assignment")
    val personal = if (assignment?.optString("state") == "assigned") safeRgb(assignment.opt("color")) else null
    return WidgetMark(personal ?: safeRgb(appearance?.opt("color")),
        appearance?.opt("important") == true && !row.optBoolean("done"))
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
                             val eventsCapped: Boolean) {
    fun calendar(today: LocalDate, maxDays: Int): List<CalendarDay> {
        val end = until ?: return emptyList()
        val start = from ?: return emptyList()
        if (today < start || today >= end) return emptyList()
        // The API orders occurrences by start date. From the last delivered date
        // onward, an apparently free day can be an artefact of the server cap.
        val knownEnd = if (eventsCapped) {
            minOf(end, maxOf(today.plusDays(1), calendarEvents.maxOfOrNull { it.date } ?: today))
        } else end
        return (0 until maxDays).map { today.plusDays(it.toLong()) }.takeWhile { it < knownEnd }.map { day ->
            val events = calendarEvents.filter { day >= it.date && day < it.end }.map {
                WidgetChip((if (day > it.date && it.time != "Ganztägig") "Fortsetzung" else it.time) + " · " + it.title, it.mark)
            }
            CalendarDay(day, events + deadlines.filter { it.date == day }.map { WidgetChip("Fällig · " + it.title, it.mark) })
        }
    }

    companion object {
        fun parse(raw: String): Snapshot {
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
                val time = if (row.getBoolean("all_day")) "Ganztägig" else clock.format(Instant.parse(row.getString("start_at")))
                CalendarEvent(title(row), day, end, time, widgetMark(row))
            }
            val taskRows = root.getJSONObject("tasks").getJSONArray("items")
            val taskChips = tasks.indices.mapNotNull { i ->
                val row = taskRows.getJSONObject(i)
                if (row.optBoolean("done")) return@mapNotNull null
                WidgetChip(assignedTitle(row, title(row)), widgetMark(row), due = date(row, "due"))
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
                WidgetChip(assignedTitle(row, title(row)), widgetMark(row), quantity = quantity)
            }
            val eventsCapped = root.getJSONObject("events").getBoolean("truncated") && events.size == 50
            return Snapshot(events, tasks, shopping, incomplete, date(root, "from"),
                date(root, "to_exclusive"), calendarEvents, deadlines, taskChips, shoppingChips,
                root.getJSONObject("tasks").getBoolean("truncated"),
                root.getJSONObject("shopping").getBoolean("truncated"), eventsCapped)
        }
    }
}
