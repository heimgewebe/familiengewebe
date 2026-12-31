package net.heimgewebe.familiengewebe

import android.app.Activity
import android.os.Bundle
import android.text.InputType
import android.view.WindowManager
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch

class MainActivity : Activity() {
    private var statusView: TextView? = null

    override fun onResume() {
        super.onResume()
        statusView?.text = WidgetStore.display(this).status
    }
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.setFlags(WindowManager.LayoutParams.FLAG_SECURE, WindowManager.LayoutParams.FLAG_SECURE)
        val column = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            val pad = (20 * resources.displayMetrics.density).toInt()
            setPadding(pad, pad, pad, pad)
        }
        fun text(value: String) = TextView(this).apply { text = value; textSize = 16f; column.addView(this) }
        fun edit(hint: String, type: Int) = EditText(this).apply {
            this.hint = hint
            inputType = type
            isSingleLine = true
            importantForAutofill = android.view.View.IMPORTANT_FOR_AUTOFILL_NO
            setSaveEnabled(false)
            column.addView(this)
        }
        fun button(label: String, handler: () -> Unit) = Button(this).apply {
            text = label; setOnClickListener { handler() }; column.addView(this)
        }
        text("Familiengewebe · native Widgets")
        val status = text(WidgetStore.display(this).status)
        statusView = status
        text("Im Familiengewebe unter Gerätezugänge anmelden. Ein persönliches Widget zeigt gemeinsame Einträge und zusätzlich die eigenen privaten Aufgaben. Private Termine nur nach gesonderter Freigabe.")
        val url = edit("HTTPS-Widget-URL", InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI)
        val login = edit("Gerätebenutzer", InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS)
        val secret = edit("Gerätepasswort", InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD)
        button("Verbinden") {
            try {
                WidgetStore.configure(this, url.text.toString(), login.text.toString().trim(), secret.text.toString())
                url.text.clear(); login.text.clear(); secret.text.clear()
                status.text = "Gerätezugang gespeichert – Aktualisierung angefordert"
                val app = applicationContext
                CoroutineScope(Dispatchers.Main).launch {
                    refreshWidgets(app)
                    refreshChatWidgets(app)
                }
                Refresh.schedule(this)
            } catch (_: Exception) {
                Toast.makeText(this, "Ungültige Zugangsdaten oder URL", Toast.LENGTH_LONG).show()
            }
        }
        button("Jetzt aktualisieren") { Refresh.now(this); status.text = "Aktualisierung angefordert" }
        button("Gerätezugang lokal entfernen") {
            WidgetStore.disconnect(this)
            Refresh.cancel(this)
            status.text = "Nicht verbunden. Zugang bei Bedarf auch auf dem Server widerrufen."
            val app = applicationContext
            CoroutineScope(Dispatchers.Main).launch {
                refreshWidgets(app)
                refreshChatWidgets(app)
            }
        }
        val hidePreview = CheckBox(this).apply {
            text = "Nachrichtentext im Gesprächs-Widget auf diesem Gerät ausblenden"
            isChecked = WidgetStore.chatHidePreview(this@MainActivity)
            setOnCheckedChangeListener { _, checked ->
                WidgetStore.setChatHidePreview(this@MainActivity, checked)
                val app = applicationContext
                CoroutineScope(Dispatchers.Main).launch { refreshChatWidgets(app) }
            }
            column.addView(this)
        }
        text("Kalender- und Gesprächs-Widget lassen sich unabhängig über die Widget-Auswahl des Startbildschirms platzieren. Hintergrundaktualisierungen werden vom Betriebssystem geplant; die Anzeige nennt den letzten Abrufzeitpunkt.")
        setContentView(ScrollView(this).apply { addView(column) })
    }
}
