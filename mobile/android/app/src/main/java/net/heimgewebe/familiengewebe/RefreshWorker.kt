package net.heimgewebe.familiengewebe

import android.content.Context
import androidx.glance.appwidget.updateAll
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
                    val connection = endpoint(config.url).toURL().openConnection() as HttpsURLConnection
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
                            401, 403 -> status = "Gerätezugang ungültig oder widerrufen"
                            else -> status = "Serverantwort nicht nutzbar"
                        }
                    } finally { connection.disconnect() }
                } catch (_: Exception) { /* Never log the endpoint, credential or response. */ }
                WidgetStore.finish(applicationContext, attempt, raw, status)
            }
        }
        FamilyWidget().updateAll(applicationContext)
        return Result.success()
    }
}
