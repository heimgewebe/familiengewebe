package net.heimgewebe.familiengewebe

import android.content.Context
import android.util.AtomicFile
import org.json.JSONObject
import java.io.File
import java.util.UUID

/** Single-process private state. No OS backup or shared-storage credential files. */
internal object WidgetStore {
    class Config(val url: String, val login: String, val secret: String, val generation: String)
    data class Attempt(val config: Config, val ticket: String)
    data class Display(val snapshot: Snapshot?, val fetchedAt: Long, val status: String,
                       val sectionUrls: Map<WidgetSection, String>)
    data class ChatDisplay(val snapshot: ChatSnapshot?, val fetchedAt: Long, val status: String,
                           val chatUrl: String?, val butlerUrl: String?, val hidePreview: Boolean)
    private fun file(context: Context) = AtomicFile(File(context.noBackupFilesDir, "widget-state.json"))
    private fun read(context: Context): JSONObject = try {
        JSONObject(file(context).readFully().toString(Charsets.UTF_8))
    } catch (_: Exception) { JSONObject() }
    private fun write(context: Context, state: JSONObject) {
        val storage = file(context)
        val stream = storage.startWrite()
        try {
            stream.write(state.toString().toByteArray(Charsets.UTF_8))
            storage.finishWrite(stream)
        } catch (e: Exception) {
            storage.failWrite(stream)
            throw e
        }
    }
    private fun config(state: JSONObject): Config? = try {
        state.optJSONObject("config")?.let {
            Config(it.getString("url"), it.getString("login"), it.getString("secret"), it.getString("generation"))
        }
    } catch (_: Exception) { null }
    @Synchronized fun configured(context: Context) = config(read(context)) != null
    @Synchronized fun configure(context: Context, url: String, login: String, secret: String) {
        val canonical = endpoint(url).toASCIIString()
        require(validLogin(login) && validSecret(secret))
        val prevHide = read(context).optBoolean("chatHidePreview", false)
        write(context, JSONObject().put("config", JSONObject()
            .put("url", canonical).put("login", login).put("secret", secret)
            .put("generation", UUID.randomUUID().toString()))
            .put("status", "Noch nicht aktualisiert")
            .put("chatStatus", "Noch nicht aktualisiert")
            .put("chatHidePreview", prevHide))
    }
    @Synchronized fun disconnect(context: Context) {
        write(context, JSONObject().put("status", "Nicht verbunden").put("chatStatus", "Nicht verbunden"))
    }
    @Synchronized fun chatHidePreview(context: Context): Boolean = read(context).optBoolean("chatHidePreview", false)
    @Synchronized fun setChatHidePreview(context: Context, hide: Boolean) {
        val state = read(context)
        state.put("chatHidePreview", hide)
        write(context, state)
    }
    @Synchronized fun begin(context: Context): Attempt? {
        val state = read(context)
        val current = config(state) ?: return null
        val ticket = UUID.randomUUID().toString()
        state.put("ticket", ticket)
        write(context, state)
        return Attempt(current, ticket)
    }
    @Synchronized fun finish(context: Context, attempt: Attempt, raw: String?, status: String) {
        val state = read(context)
        if (config(state)?.generation != attempt.config.generation ||
            state.optString("ticket") != attempt.ticket) return
        state.remove("snapshot")
        state.remove("fetchedAt")
        if (raw != null) {
            state.put("snapshot", raw)
            state.put("fetchedAt", System.currentTimeMillis())
        }
        state.put("status", status)
        write(context, state)
    }
    @Synchronized fun finishChat(context: Context, attempt: Attempt, raw: String?, status: String) {
        val state = read(context)
        if (config(state)?.generation != attempt.config.generation ||
            state.optString("ticket") != attempt.ticket) return
        state.remove("chatSnapshot")
        state.remove("chatFetchedAt")
        if (raw != null) {
            state.put("chatSnapshot", raw)
            state.put("chatFetchedAt", System.currentTimeMillis())
        }
        state.put("chatStatus", status)
        write(context, state)
    }
    @Synchronized fun chatDisplay(context: Context): ChatDisplay {
        val state = read(context)
        val fetchedAt = state.optLong("chatFetchedAt")
        val age = System.currentTimeMillis() - fetchedAt
        val snapshot = if (age in 0..3_600_000L && state.has("chatSnapshot"))
            try { ChatSnapshot.parse(state.getString("chatSnapshot")) } catch (_: Exception) { null }
        else null
        val configured = config(state)
        val status = if (snapshot == null && fetchedAt > 0) "Daten veraltet – bitte aktualisieren"
            else state.optString("chatStatus",
                if (configured != null) "Noch nicht aktualisiert" else "Nicht verbunden")
        val chatUrl = configured?.let { runCatching { chatPage(it.url, butler = false).toASCIIString() }.getOrNull() }
        val butlerUrl = configured?.let { runCatching { chatPage(it.url, butler = true).toASCIIString() }.getOrNull() }
        return ChatDisplay(snapshot, fetchedAt, status, chatUrl, butlerUrl, state.optBoolean("chatHidePreview", false))
    }
    @Synchronized fun display(context: Context): Display {
        val state = read(context)
        val fetchedAt = state.optLong("fetchedAt")
        val age = System.currentTimeMillis() - fetchedAt
        val snapshot = if (age in 0..3_600_000L && state.has("snapshot"))
            try { Snapshot.parse(state.getString("snapshot")) } catch (_: Exception) { null }
        else null
        val status = if (snapshot == null && fetchedAt > 0) "Daten veraltet – bitte aktualisieren"
            else state.optString("status", "Nicht verbunden")
        val sectionUrls = config(state)?.let { configured ->
            runCatching { WidgetSection.entries.associateWith {
                widgetPage(configured.url, it).toASCIIString()
            } }.getOrNull()
        }.orEmpty()
        return Display(snapshot, fetchedAt, status, sectionUrls)
    }
}
