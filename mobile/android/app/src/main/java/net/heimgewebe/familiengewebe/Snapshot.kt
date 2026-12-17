package net.heimgewebe.familiengewebe

import org.json.JSONObject
import java.net.URI
import java.time.Instant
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

internal fun shoppingPage(widgetUrl: String): URI {
    val source = endpoint(widgetUrl)
    return URI(source.scheme, null, source.host, source.port, "/", "section=shopping", null)
}

internal fun validLogin(value: String) = Regex("device-[0-9a-f]{32}").matches(value)
internal fun validSecret(value: String) = Regex("[A-Za-z0-9_-]{43}").matches(value)

private fun String.takeCodePoints(limit: Int): String =
    substring(0, offsetByCodePoints(0, minOf(limit, codePointCount(0, length))))

internal data class Snapshot(val events: List<String>, val tasks: List<String>,
                             val shopping: List<String>, val incomplete: Boolean) {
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
            val tasks = group("tasks") { title(it) }
            val shopping = group("shopping") { row ->
                val quantity = row.getString("quantity").takeCodePoints(100)
                if (quantity.isBlank()) title(row) else title(row) + " · " + quantity
            }
            val incomplete = listOf("events", "tasks", "shopping").any {
                root.getJSONObject(it).getBoolean("truncated")
            } || root.getJSONObject("events").optInt("invalid_count", 0) > 0
            return Snapshot(events, tasks, shopping, incomplete)
        }
    }
}
