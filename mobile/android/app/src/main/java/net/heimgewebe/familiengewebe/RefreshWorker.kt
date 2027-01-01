package net.heimgewebe.familiengewebe

import android.content.Context
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.ByteArrayOutputStream
import java.util.Base64
import java.util.concurrent.TimeUnit
import javax.net.ssl.HttpsURLConnection

internal object Refresh {
    private const val PERIODIC = "family-widget-periodic"
    private const val NOW = "family-widget-now"
    fun schedule(context: Context) {
        val work = WorkManager.getInstance(context)
        work.enqueueUniquePeriodicWork(PERIODIC, ExistingPeriodicWorkPolicy.KEEP,
            PeriodicWorkRequestBuilder<RefreshWorker>(30, TimeUnit.MINUTES).build())
        now(context)
    }
    fun now(context: Context) {
        WorkManager.getInstance(context).enqueueUniqueWork(NOW, ExistingWorkPolicy.REPLACE,
            OneTimeWorkRequestBuilder<RefreshWorker>().build())
    }
    fun cancel(context: Context) {
        val work = WorkManager.getInstance(context)
        work.cancelUniqueWork(PERIODIC)
        work.cancelUniqueWork(NOW)
    }
}

class RefreshWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        withContext(Dispatchers.IO) {
            val attempt = WidgetStore.begin(applicationContext)
            if (attempt != null) {
                val config = attempt.config
                var raw: String? = null
                var status = "Verbindung nicht verfügbar"
                try {
                    for (assignment in listOf(true, false)) {
                        val connection = snapshotWithAppearance(config.url, assignment).toURL().openConnection() as HttpsURLConnection
                        try {
                            connection.instanceFollowRedirects = false
                            connection.connectTimeout = 8_000
                            connection.readTimeout = 8_000
                            connection.useCaches = false
                            connection.requestMethod = "GET"
                            connection.setRequestProperty("Accept", "application/json")
                            val basic = Base64.getEncoder().encodeToString(
                                (config.login + ":" + config.secret).toByteArray(Charsets.US_ASCII))
                            connection.setRequestProperty("Authorization", "Basic " + basic)
                            when (connection.responseCode) {
                                200 -> {
                                    val data = connection.inputStream.use { input ->
                                        val out = ByteArrayOutputStream()
                                        val buffer = ByteArray(8192)
                                        while (true) {
                                            val n = input.read(buffer)
                                            if (n < 0) break
                                            require(out.size() + n <= MAX_BYTES)
                                            out.write(buffer, 0, n)
                                        }
                                        out.toString("UTF-8")
                                    }
                                    Snapshot.parse(data)
                                    raw = data
                                    status = "Aktualisiert"
                                }
                                400 -> if (assignment && connection.errorStream?.use { input ->
                                    val bytes = ByteArray(1025)
                                    var count = 0
                                    while (count < bytes.size) {
                                        val read = input.read(bytes, count, bytes.size - count)
                                        if (read < 0) break
                                        count += read
                                    }
                                    count <= 1024 && runCatching { org.json.JSONObject(String(bytes, 0, count, Charsets.UTF_8)).optString("error") == "invalid_query" }.getOrDefault(false)
                                } == true) continue else { status = "Serverantwort nicht nutzbar" }
                                401, 403 -> status = "Gerätezugang ungültig oder widerrufen"
                                else -> status = "Serverantwort nicht nutzbar"
                            }
                        } finally { connection.disconnect() }
                        break
                    }
                } catch (_: Exception) { /* Never log the endpoint, credential or response. */ }
                WidgetStore.finish(applicationContext, attempt, raw, status)
                var chatRaw: String? = null
                var chatStatus = "Verbindung nicht verfügbar"
                try {
                    val conn = chatEndpoint(config.url).toURL().openConnection() as HttpsURLConnection
                    try {
                        conn.instanceFollowRedirects = false
                        conn.connectTimeout = 8_000
                        conn.readTimeout = 8_000
                        conn.useCaches = false
                        conn.requestMethod = "GET"
                        conn.setRequestProperty("Accept", "application/json")
                        val basic = Base64.getEncoder().encodeToString(
                            (config.login + ":" + config.secret).toByteArray(Charsets.US_ASCII))
                        conn.setRequestProperty("Authorization", "Basic " + basic)
                        when (conn.responseCode) {
                            200 -> {
                                val data = conn.inputStream.use { input ->
                                    val out = ByteArrayOutputStream()
                                    val buffer = ByteArray(8192)
                                    while (true) {
                                        val n = input.read(buffer)
                                        if (n < 0) break
                                        require(out.size() + n <= MAX_BYTES)
                                        out.write(buffer, 0, n)
                                    }
                                    out.toString("UTF-8")
                                }
                                ChatSnapshot.parse(data)
                                chatRaw = data
                                chatStatus = "Aktualisiert"
                            }
                            401 -> chatStatus = "Gerätezugang ungültig oder widerrufen"
                            403 -> chatStatus = "Gesprächs-Widget unter Gerätezugänge freischalten"
                            404 -> chatStatus = "Server unterstützt das Familiengespräch noch nicht"
                            else -> chatStatus = "Serverantwort nicht nutzbar"
                        }
                    } finally { conn.disconnect() }
                } catch (_: Exception) { /* Never log endpoint, credential or response. */ }
                WidgetStore.finishChat(applicationContext, attempt, chatRaw, chatStatus)
            }
        }
        refreshWidgets(applicationContext)
        refreshChatWidgets(applicationContext)
        return Result.success()
    }
}
