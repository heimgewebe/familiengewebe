package net.heimgewebe.familiengewebe

import org.json.JSONObject
import java.net.URI
import java.time.Instant
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale

internal const val CHAT_PATH = "/api/v1/widget/chat/"

internal fun chatEndpoint(widgetUrl: String): URI {
    val source = endpoint(widgetUrl)
    return URI(source.scheme, null, source.host, source.port, CHAT_PATH, null, null)
}

internal fun chatPage(widgetUrl: String, butler: Boolean = false): URI {
    val source = endpoint(widgetUrl)
    val query = if (butler) "section=chat&butler=1" else "section=chat"
    return URI(source.scheme, null, source.host, source.port, "/", query, null)
}

internal data class ChatWidgetMessage(
    val id: String,
    val sender: String,
    val senderKind: String,
    val body: String,
    val hasPhoto: Boolean,
    val createdAt: Instant?,
)

internal data class ChatSnapshot(
    val previewMode: String,
    val unreadCount: Int,
    val latestSender: String,
    val latestAt: Instant?,
    val messages: List<ChatWidgetMessage>,
    val truncated: Boolean,
) {
    fun effectiveMode(localHidePreview: Boolean): String = when {
        previewMode == "off" -> "off"
        localHidePreview -> "count_only"
        else -> previewMode
    }

    companion object {
        private val allowedModes = setOf("count_only", "sender", "preview")
        private val berlin = ZoneId.of("Europe/Berlin")
        private val todayFormat = DateTimeFormatter.ofPattern("HH:mm", Locale.GERMAN).withZone(berlin)
        private val otherFormat = DateTimeFormatter.ofPattern("dd.MM. HH:mm", Locale.GERMAN).withZone(berlin)

        fun formatTime(at: Instant?, now: Instant = Instant.now()): String {
            if (at == null) return ""
            val sameDay = at.atZone(berlin).toLocalDate() == now.atZone(berlin).toLocalDate()
            return if (sameDay) todayFormat.format(at) else otherFormat.format(at)
        }

        private fun parseInstant(raw: Any?): Instant? = (raw as? String)
            ?.takeIf { it.isNotBlank() }
            ?.let { runCatching { OffsetDateTime.parse(it).toInstant() }.getOrNull() }

        fun parse(raw: String): ChatSnapshot {
            val root = JSONObject(raw)
            require(root.getInt("schema_version") == 1)
            require(root.getString("display_zone") == "Europe/Berlin")
            val mode = root.getString("preview_mode")
            require(mode in allowedModes)
            val unreadRaw = root.get("unread_count")
            require(unreadRaw is Int && unreadRaw >= 0)
            val unread = unreadRaw
            val latestSender = if (mode == "sender" || mode == "preview") {
                root.optString("latest_sender", "").trim().take(60)
            } else ""
            val latestAt = parseInstant(root.opt("latest_at"))
            val rows = root.optJSONArray("messages")
            require(rows == null || rows.length() <= 10)
            val messages = mutableListOf<ChatWidgetMessage>()
            if (mode == "preview" && rows != null) {
                for (i in 0 until rows.length()) {
                    val row = rows.getJSONObject(i)
                    val sender = row.optString("sender", "Familienmitglied").trim().take(60)
                        .ifEmpty { "Familienmitglied" }
                    val senderKind = if (row.optString("sender_kind") == "butler") "butler" else "member"
                    val hasPhoto = row.optBoolean("has_photo", false)
                    val body = row.optString("body", "").replace(Regex("\\s+"), " ").trim().take(160)
                        .ifEmpty { if (hasPhoto) "[Foto]" else "" }
                    if (body.isEmpty()) continue
                    messages.add(ChatWidgetMessage(
                        id = row.optString("id", ""),
                        sender = sender,
                        senderKind = senderKind,
                        body = body,
                        hasPhoto = hasPhoto,
                        createdAt = parseInstant(row.opt("created_at")),
                    ))
                }
            }
            return ChatSnapshot(
                previewMode = mode,
                unreadCount = unread,
                latestSender = latestSender,
                latestAt = latestAt,
                messages = messages,
                truncated = root.optBoolean("truncated", false),
            )
        }
    }
}
