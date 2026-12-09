package com.example

import android.app.Activity
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.view.View
import android.widget.Button
import android.widget.TextView
import android.widget.Toast
import com.example.transport.StreamSessionManager

class PcGuideActivity : Activity() {

    private lateinit var btnTabWindows: Button
    private lateinit var btnTabLinux: Button
    private lateinit var btnTabMacos: Button
    private lateinit var tvOsGuideBody: TextView
    private lateinit var tvScriptPreview: TextView

    private var scriptText: String = ""

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_pc_guide)
        findViewById<View>(R.id.pc_guide_root)?.let { applySafeSystemBarPadding(it) }

        btnTabWindows = findViewById(R.id.btn_tab_windows)
        btnTabLinux = findViewById(R.id.btn_tab_linux)
        btnTabMacos = findViewById(R.id.btn_tab_macos)
        tvOsGuideBody = findViewById(R.id.tv_os_guide_body)
        tvScriptPreview = findViewById(R.id.tv_script_preview)

        scriptText = loadBundledScript()
        tvScriptPreview.text = scriptText

        findViewById<Button>(R.id.btn_guide_back).setOnClickListener {
            finish()
        }

        btnTabWindows.setOnClickListener { selectOsTab(0) }
        btnTabLinux.setOnClickListener { selectOsTab(1) }
        btnTabMacos.setOnClickListener { selectOsTab(2) }

        findViewById<Button>(R.id.btn_copy_script).setOnClickListener {
            val cm = getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager
            cm?.setPrimaryClip(ClipData.newPlainText("usb_display_host.py", scriptText))
            Toast.makeText(this, "Script usb_display_host.py copiado", Toast.LENGTH_SHORT).show()
        }

        findViewById<Button>(R.id.btn_share_script).setOnClickListener {
            shareHostScript()
        }

        selectOsTab(0)
    }

    private fun selectOsTab(index: Int) {
        val port = StreamSessionManager.getInstance(this).getSettings().port
        val tabs = listOf(btnTabWindows, btnTabLinux, btnTabMacos)
        tabs.forEachIndexed { idx, btn ->
            if (idx == index) {
                btn.setBackgroundResource(R.drawable.bg_button_primary)
                btn.setTextColor(resources.getColor(R.color.text_on_accent))
            } else {
                btn.setBackgroundResource(R.drawable.bg_button_secondary)
                btn.setTextColor(resources.getColor(R.color.text_primary))
            }
        }

        tvOsGuideBody.text = when (index) {
            0 -> """
                WINDOWS 10 / 11 — Monitor 2 por defecto y Modo Turbo (v1.1.3)

                1. Activa un Monitor 2 real en Windows (obligatorio si solo ves tu pantalla):
                   • Si ya tienes un 2.º monitor o adaptador HDMI dummy: pulsa Win + P y elige "Extender".
                   • Si no tienes pantalla extra física: instala el driver gratuito Virtual Display Driver (IddSampleDriver / VDD) para crear un Monitor 2 virtual a 1280x800 en Configuración -> Pantalla -> Extender.

                2. Instala dependencias en tu PC (una sola vez):
                   pip install mss pillow pynput pyaudiowpatch
                   (Opcional máxima velocidad MJPEG): pip install PyTurboJPEG
                   (Opcional micrófono tablet como micrófono de Windows en Discord/Zoom): instala VB-Audio Virtual Cable.

                3. Conecta la tablet por USB y ejecuta el script:
                   • Por ADB Forward (recomendado para Android 4.1/4.2):
                     python usb_display_host.py --mode adb
                     (Transmite Monitor 2 + Audio del PC sincronizado al volumen/mute nativo de Windows + recibe el micrófono de la tablet).
                     En vivo pulsa [C] para cambiar MJPEG/H.264, [B] para reiniciar el búfer, [A] para silenciar audio o [W] para sincronizar volumen Windows.

                   • Por USB Tethering / RNDIS (sin ADB):
                     python usb_display_host.py --mode tcp --host <IP_USB> --port $port

                   • Por USB AOA automático:
                     python usb_display_host.py --mode aoa
            """.trimIndent()
            1 -> """
                LINUX (X11 / Wayland) — Segundo monitor nativo y audio por USB

                1. Crea una salida virtual extendida (X11):
                   • xrandr --listmonitors
                   • Si tu GPU tiene salida libre (ej. HDMI-1 / VIRTUAL1):
                     xrandr --addmode VIRTUAL1 1280x800
                     xrandr --output VIRTUAL1 --mode 1280x800 --right-of eDP-1

                2. Transmite el monitor 2 y audio por cable USB:
                   • Dependencias audio Linux: pip install pyaudio (o usar ffmpeg/PulseAudio)
                   • ADB Forward (compatible con Android 4.1/4.2):
                     adb forward tcp:$port tcp:$port
                     python3 usb_display_host.py --mode adb --monitor 2 --codec h264

                   • USB RNDIS (Anclaje USB):
                     python3 usb_display_host.py --mode udp --host <IP_USB> --port $port --monitor 2 --codec mjpeg
            """.trimIndent()
            else -> """
                macOS — Segundo monitor extendido y audio por USB

                1. Crea un monitor virtual extendido:
                   • Usa BetterDisplay / DeskPad para crear una pantalla virtual de 1280x800 o 1920x1080 en modo Extendido.

                2. Transmite el monitor secundario por USB:
                   • ADB Forward (baja latencia por cable):
                     adb forward tcp:$port tcp:$port
                     python3 usb_display_host.py --mode adb --monitor 2 --codec h264

                   • USB RNDIS / Red USB:
                     python3 usb_display_host.py --mode tcp --host <IP_USB> --port $port --monitor 2

                Requisitos PC: Python 3.8+, mss, pillow, pynput, pyaudiowpatch (Windows audio), ffmpeg (opcional H.264) y pyusb (solo AOA).
            """.trimIndent()
        }
    }

    private fun loadBundledScript(): String {
        return try {
            assets.open(HostScriptProvider.ASSET_PATH).bufferedReader().use { it.readText() }
        } catch (e: Exception) {
            "# Error cargando script: ${e.message}"
        }
    }

    private fun shareHostScript() {
        val uri = HostScriptProvider.buildScriptUri(packageName)
        val shareIntent = Intent(Intent.ACTION_SEND).apply {
            type = "text/x-python"
            putExtra(Intent.EXTRA_SUBJECT, HostScriptProvider.SCRIPT_FILENAME)
            putExtra(Intent.EXTRA_STREAM, uri)
            putExtra(Intent.EXTRA_TEXT, scriptText)
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        try {
            startActivity(Intent.createChooser(shareIntent, "Exportar usb_display_host.py"))
        } catch (_: Exception) {
            Toast.makeText(this, "No hay app disponible para compartir", Toast.LENGTH_SHORT).show()
        }
    }

    private fun applySafeSystemBarPadding(view: View) {
        if (Build.VERSION.SDK_INT >= 20) {
            view.setOnApplyWindowInsetsListener { v, insets ->
                @Suppress("DEPRECATION")
                v.setPadding(
                    insets.systemWindowInsetLeft,
                    insets.systemWindowInsetTop,
                    insets.systemWindowInsetRight,
                    insets.systemWindowInsetBottom
                )
                insets
            }
        }
    }
}
