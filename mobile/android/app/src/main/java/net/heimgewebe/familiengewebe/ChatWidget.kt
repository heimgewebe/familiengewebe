package net.heimgewebe.familiengewebe

import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.DpSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.glance.GlanceId
import androidx.glance.GlanceModifier
import androidx.glance.Image
import androidx.glance.ImageProvider
import androidx.glance.LocalSize
import androidx.glance.action.ActionParameters
import androidx.glance.action.clickable
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.GlanceAppWidgetManager
import androidx.glance.appwidget.GlanceAppWidgetReceiver
import androidx.glance.appwidget.SizeMode
import androidx.glance.appwidget.action.ActionCallback
import androidx.glance.appwidget.action.actionRunCallback
import androidx.glance.appwidget.action.actionStartActivity as startBrowserActivity
import androidx.glance.appwidget.cornerRadius
import androidx.glance.appwidget.provideContent
import androidx.glance.appwidget.state.updateAppWidgetState
import androidx.glance.background
import androidx.glance.currentState
import androidx.glance.layout.Alignment
import androidx.glance.layout.Column
import androidx.glance.layout.Row
import androidx.glance.layout.Spacer
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.fillMaxWidth
import androidx.glance.layout.height
import androidx.glance.layout.padding
import androidx.glance.layout.size
import androidx.glance.layout.width
import androidx.glance.text.FontWeight
import androidx.glance.text.Text
import androidx.glance.text.TextStyle
import androidx.glance.unit.ColorProvider
import java.time.Instant
import java.util.UUID

private val chatRefreshRevision = stringPreferencesKey("family_chat_display_revision")

internal suspend fun refreshChatWidgets(context: Context) {
    val widget = ChatWidget()
    val revision = UUID.randomUUID().toString()
    for (id in GlanceAppWidgetManager(context).getGlanceIds(ChatWidget::class.java)) {
        updateAppWidgetState(context, id) { it[chatRefreshRevision] = revision }
        widget.update(context, id)
    }
}

class ChatRefreshAction : ActionCallback {
    override suspend fun onAction(context: Context, glanceId: GlanceId, parameters: ActionParameters) {
        Refresh.now(context)
    }
}

class ChatWidgetReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = ChatWidget()
}

class ChatWidget : GlanceAppWidget() {
    override val sizeMode = SizeMode.Exact

    override suspend fun provideGlance(context: Context, id: GlanceId) {
        provideContent {
            val revision = currentState<Preferences>()[chatRefreshRevision]
            val display = remember(revision) { WidgetStore.chatDisplay(context) }
            Content(display, LocalSize.current)
        }
    }

    private fun GlanceModifier.openUrl(url: String?): GlanceModifier =
        if (url == null) this else clickable(startBrowserActivity(
            Intent(Intent.ACTION_VIEW, Uri.parse(url)).addCategory(Intent.CATEGORY_BROWSABLE)))

    private fun maxRows(size: DpSize): Int = when {
        size.height < 130.dp -> 1
        size.height < 200.dp -> 2
        size.height < 290.dp -> 4
        else -> 6
    }

    @Composable
    private fun Content(display: WidgetStore.ChatDisplay, size: DpSize) {
        val bg = Color(0xFFF7F8F5)
        val cardBg = Color(0xFFFFFFFF)
        val butlerBg = Color(0xFFEEF1FB)
        val accent = Color(0xFF28674E)
        val accentSoft = Color(0xFFE4F2EB)
        val fg = Color(0xFF18231D)
        val muted = Color(0xFF5B6860)
        val now = Instant.now()
        val snapshot = display.snapshot
        val mode = snapshot?.effectiveMode(display.hidePreview)

        Column(
            modifier = GlanceModifier.fillMaxSize().background(bg).padding(10.dp).openUrl(display.chatUrl)
        ) {
            Row(
                modifier = GlanceModifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    "Familiengespräch",
                    style = TextStyle(fontSize = 13.sp, fontWeight = FontWeight.Bold, color = ColorProvider(accent)),
                    maxLines = 1,
                )
                Spacer(modifier = GlanceModifier.defaultWeight())
                if (snapshot != null && snapshot.unreadCount > 0 && mode != "off") {
                    Text(
                        "${snapshot.unreadCount} neu",
                        modifier = GlanceModifier.background(accent).cornerRadius(8.dp)
                            .padding(horizontal = 6.dp, vertical = 2.dp),
                        style = TextStyle(fontSize = 10.sp, fontWeight = FontWeight.Bold, color = ColorProvider(Color.White)),
                        maxLines = 1,
                    )
                    Spacer(modifier = GlanceModifier.width(6.dp))
                }
                Image(
                    provider = ImageProvider(R.drawable.refresh),
                    contentDescription = "Aktualisieren",
                    modifier = GlanceModifier.size(18.dp).clickable(actionRunCallback<ChatRefreshAction>()),
                )
            }

            Spacer(modifier = GlanceModifier.height(6.dp))

            Column(modifier = GlanceModifier.fillMaxWidth().defaultWeight()) {
                if (snapshot == null) {
                    Text(display.status, style = TextStyle(fontSize = 12.sp, color = ColorProvider(muted)), maxLines = 3)
                } else when (mode) {
                    "off" -> Text(
                        "Nachrichten auf dem Startbildschirm ausgeblendet.",
                        style = TextStyle(fontSize = 12.sp, color = ColorProvider(muted)),
                        maxLines = 3,
                    )
                    "count_only", "sender" -> {
                        val line = if (snapshot.unreadCount > 0)
                            "${snapshot.unreadCount} ungelesene Nachricht" + if (snapshot.unreadCount == 1) "" else "en"
                        else "Keine ungelesenen Nachrichten"
                        Text(line, style = TextStyle(fontSize = 12.sp, fontWeight = FontWeight.Bold, color = ColorProvider(fg)), maxLines = 2)
                        val stamp = ChatSnapshot.formatTime(snapshot.latestAt, now)
                        if (mode == "sender" && snapshot.latestSender.isNotEmpty()) {
                            Text(
                                "Zuletzt: ${snapshot.latestSender}" + if (stamp.isNotEmpty()) " · $stamp" else "",
                                style = TextStyle(fontSize = 11.sp, color = ColorProvider(muted)),
                                maxLines = 2,
                            )
                        } else if (stamp.isNotEmpty()) {
                            Text(
                                "Letzte Nachricht: $stamp",
                                style = TextStyle(fontSize = 11.sp, color = ColorProvider(muted)),
                                maxLines = 2,
                            )
                        }
                    }
                    else -> {
                        val shown = snapshot.messages.takeLast(maxRows(size))
                        if (shown.isEmpty()) {
                            Text("Noch keine Nachrichten.", style = TextStyle(fontSize = 12.sp, color = ColorProvider(muted)))
                        } else {
                            for (msg in shown) {
                                Column(
                                    modifier = GlanceModifier.fillMaxWidth()
                                        .background(if (msg.senderKind == "butler") butlerBg else cardBg)
                                        .cornerRadius(8.dp)
                                        .padding(horizontal = 8.dp, vertical = 4.dp)
                                        .openUrl(display.chatUrl)
                                ) {
                                    Row(modifier = GlanceModifier.fillMaxWidth()) {
                                        Text(msg.sender, style = TextStyle(fontSize = 11.sp, fontWeight = FontWeight.Bold, color = ColorProvider(accent)), maxLines = 1)
                                        Spacer(modifier = GlanceModifier.defaultWeight())
                                        val stamp = ChatSnapshot.formatTime(msg.createdAt, now)
                                        if (stamp.isNotEmpty()) {
                                            Text(stamp, style = TextStyle(fontSize = 10.sp, color = ColorProvider(muted)), maxLines = 1)
                                        }
                                    }
                                    Text(msg.body, style = TextStyle(fontSize = 11.sp, color = ColorProvider(fg)), maxLines = 2)
                                }
                                Spacer(modifier = GlanceModifier.height(4.dp))
                            }
                        }
                    }
                }
            }

            if (display.chatUrl != null && display.butlerUrl != null) {
                Row(modifier = GlanceModifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        if (size.width < 180.dp) "Chat" else "Gespräch öffnen",
                        modifier = GlanceModifier.background(accentSoft).cornerRadius(8.dp)
                            .padding(horizontal = 8.dp, vertical = 5.dp)
                            .openUrl(display.chatUrl),
                        style = TextStyle(fontSize = 11.sp, fontWeight = FontWeight.Bold, color = ColorProvider(accent)),
                        maxLines = 1,
                    )
                    Spacer(modifier = GlanceModifier.defaultWeight())
                    Text(
                        "Butler",
                        modifier = GlanceModifier.background(accent).cornerRadius(8.dp)
                            .padding(horizontal = 10.dp, vertical = 5.dp)
                            .openUrl(display.butlerUrl),
                        style = TextStyle(fontSize = 11.sp, fontWeight = FontWeight.Bold, color = ColorProvider(Color.White)),
                        maxLines = 1,
                    )
                }
            }
        }
    }
}
