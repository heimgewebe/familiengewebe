package net.heimgewebe.familiengewebe

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.Instant

class ChatSnapshotTest {
    @Test
    fun derivesChatApiAndDeepLinksFromExistingWidgetEndpoint() {
        val base = "https://familie.example.ts.net/api/v1/widget/snapshot/"
        assertEquals("https://familie.example.ts.net/api/v1/widget/chat/", chatEndpoint(base).toASCIIString())
        assertEquals("https://familie.example.ts.net/?section=chat", chatPage(base, butler = false).toASCIIString())
        assertEquals("https://familie.example.ts.net/?section=chat&butler=1", chatPage(base, butler = true).toASCIIString())
    }

    @Test
    fun rejectsUnenabledOrInvalidSnapshotsInsteadOfZeroUnread() {
        for (bad in listOf(
            """{"schema_version":1,"display_zone":"Europe/Berlin","preview_mode":"off","unread_count":0}""",
            """{"schema_version":1,"display_zone":"Europe/Berlin","preview_mode":"count_only"}""",
            """{"schema_version":1,"display_zone":"Europe/Berlin","preview_mode":"count_only","unread_count":-1}""",
        )) {
            assertTrue(runCatching { ChatSnapshot.parse(bad) }.isFailure)
        }
    }

    @Test
    fun respectsCountOnlySenderAndPreviewPrivacyModes() {
        val countOnly = ChatSnapshot.parse("""
            {"schema_version":1,"display_zone":"Europe/Berlin","preview_mode":"count_only",
             "unread_count":2,"latest_sender":"Nicole","latest_at":"2026-12-31T16:30:00+00:00",
             "messages":[{"id":"1","sender":"Nicole","body":"Geheim","created_at":"2026-12-31T16:30:00+00:00"}],
             "truncated":false}
        """.trimIndent())
        assertEquals("count_only", countOnly.previewMode)
        assertEquals(2, countOnly.unreadCount)
        assertEquals("", countOnly.latestSender)
        assertTrue(countOnly.messages.isEmpty())

        val senderOnly = ChatSnapshot.parse("""
            {"schema_version":1,"display_zone":"Europe/Berlin","preview_mode":"sender",
             "unread_count":2,"latest_sender":"Nicole","latest_at":"2026-12-31T16:30:00+00:00",
             "messages":[{"id":"1","sender":"Nicole","body":"Geheim","created_at":"2026-12-31T16:30:00+00:00"}],
             "truncated":false}
        """.trimIndent())
        assertEquals("Nicole", senderOnly.latestSender)
        assertTrue(senderOnly.messages.isEmpty())

        val preview = ChatSnapshot.parse("""
            {"schema_version":1,"display_zone":"Europe/Berlin","preview_mode":"preview",
             "unread_count":1,"latest_sender":"Alex","latest_at":"2026-12-31T16:45:00+00:00",
             "messages":[
               {"id":"1","sender":"Alex","sender_kind":"member","body":"Bringe Brot mit","has_photo":false,"created_at":"2026-12-31T16:45:00+00:00"},
               {"id":"2","sender":"Butler","sender_kind":"butler","body":"","has_photo":true,"created_at":"2026-12-31T16:46:00+00:00"}
             ],"truncated":false}
        """.trimIndent())
        assertEquals(2, preview.messages.size)
        assertEquals("[Foto]", preview.messages[1].body)
        assertEquals("count_only", preview.effectiveMode(localHidePreview = true))
        assertEquals("preview", preview.effectiveMode(localHidePreview = false))
    }

    @Test
    fun formatsBerlinTimestampsForSameAndEarlierDays() {
        val now = Instant.parse("2026-12-31T17:00:00Z")
        assertEquals("17:15", ChatSnapshot.formatTime(Instant.parse("2026-12-31T16:15:00Z"), now))
        assertEquals("30.12. 17:15", ChatSnapshot.formatTime(Instant.parse("2026-12-30T16:15:00Z"), now))
    }
}
