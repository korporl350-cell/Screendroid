package com.example

import android.app.Activity
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.view.Choreographer
import android.view.View
import android.widget.Button
import android.widget.CheckBox
import android.widget.TextView
import android.widget.Toast
import com.example.model.CodecType
import com.example.model.ConnectionStage
import com.example.model.ConnectionStatus
import com.example.model.DisplaySettings
import com.example.transport.StreamSessionManager
import java.util.Locale
import kotlin.math.roundToInt

/**
 * Dedicated "120 FPS" experimental section allowing users to:
 * - Inspect real physical display refresh rates and MediaCodec AVC 120 FPS capabilities
 * - Select target FPS (60 / 90 / 120) synced live to usb_display_host.py via TYPE_VIDEO_CTRL
 * - Run a real 2-second Choreographer VSync interval measurement
 * - View realistic USB 2.0 bandwidth estimates and copy ready-to-run PC host commands
 */
class HighFpsActivity : Activity(), StreamSessionManager.Listener {

    private lateinit var sessionManager: StreamSessionManager
    private lateinit var viewHwDot: View
    private lateinit var tvHwVerdictTitle: TextView
    private lateinit var tvHwVerdictBody: TextView
    private lateinit var tvHwSpecs: TextView
    private lateinit var btnFps60: Button
    private lateinit var btnFps90: Button
    private lateinit var btnFps120: Button
    private lateinit var tvTargetFpsHint: TextView
    private lateinit var cbPreferHighRefresh: CheckBox
    private lateinit var cbShowFpsOverlay: CheckBox
    private lateinit var tvHighFpsLive: TextView
    private lateinit var tvVsyncResult: TextView
    private lateinit var btnMeasureVsync: Button
    private lateinit var tvBandwidthTable: TextView
    private lateinit var tvPcRequirements: TextView
    private lateinit var tvCmdMjpeg120: TextView
    private lateinit var tvCmdH264120: TextView

    private var updatingUi = false
    private var measuringVsync = false
    private var vsyncStartNs = 0L
    private var vsyncLastNs = 0L
    private var vsyncFrames = 0
    private var vsyncMaxDeltaNs = 0L
    private var vsyncMinDeltaNs = Long.MAX_VALUE

    private val vsyncCallback = object : Choreographer.FrameCallback {
        override fun doFrame(frameTimeNanos: Long) {
            if (!measuringVsync) return
            if (vsyncStartNs == 0L) {
                vsyncStartNs = frameTimeNanos
                vsyncLastNs = frameTimeNanos
                vsyncFrames = 0
                vsyncMaxDeltaNs = 0L
                vsyncMinDeltaNs = Long.MAX_VALUE
            } else {
                val delta = frameTimeNanos - vsyncLastNs
                if (delta > 0L) {
                    vsyncFrames++
                    if (delta > vsyncMaxDeltaNs) vsyncMaxDeltaNs = delta
                    if (delta < vsyncMinDeltaNs) vsyncMinDeltaNs = delta
                }
                vsyncLastNs = frameTimeNanos
            }
            val elapsedNs = frameTimeNanos - vsyncStartNs
            if (elapsedNs >= VSYNC_BENCHMARK_DURATION_NS && vsyncFrames >= 10) {
                finishVsyncMeasurement(elapsedNs)
            } else {
                Choreographer.getInstance().postFrameCallback(this)
            }
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        sessionManager = StreamSessionManager.getInstance(this)
        val s = sessionManager.getSettings()
        HighRefreshHelper.applyWindowRefreshRate(this, window, s.targetFps, s.preferHighRefreshDisplay)

        setContentView(R.layout.activity_high_fps)
        findViewById<View>(R.id.high_fps_root)?.let { applySafeSystemBarPadding(it) }

        bindViews()
        wireActions()
        renderHardwareAudit()
        syncSettingsToViews()
    }

    override fun onResume() {
        super.onResume()
        val s = sessionManager.getSettings()
        HighRefreshHelper.applyWindowRefreshRate(this, window, s.targetFps, s.preferHighRefreshDisplay)
        renderHardwareAudit()
        syncSettingsToViews()
        sessionManager.addListener(this)
    }

    override fun onPause() {
        super.onPause()
        stopVsyncMeasurement()
        sessionManager.removeListener(this)
    }

    private fun bindViews() {
        viewHwDot = findViewById(R.id.view_hw_dot)
        tvHwVerdictTitle = findViewById(R.id.tv_hw_verdict_title)
        tvHwVerdictBody = findViewById(R.id.tv_hw_verdict_body)
        tvHwSpecs = findViewById(R.id.tv_hw_specs)
        btnFps60 = findViewById(R.id.btn_fps_60)
        btnFps90 = findViewById(R.id.btn_fps_90)
        btnFps120 = findViewById(R.id.btn_fps_120)
        tvTargetFpsHint = findViewById(R.id.tv_target_fps_hint)
        cbPreferHighRefresh = findViewById(R.id.cb_prefer_high_refresh)
        cbShowFpsOverlay = findViewById(R.id.cb_high_fps_overlay)
        tvHighFpsLive = findViewById(R.id.tv_high_fps_live)
        tvVsyncResult = findViewById(R.id.tv_vsync_result)
        btnMeasureVsync = findViewById(R.id.btn_measure_vsync)
        tvBandwidthTable = findViewById(R.id.tv_bandwidth_table)
        tvPcRequirements = findViewById(R.id.tv_pc_requirements)
        tvCmdMjpeg120 = findViewById(R.id.tv_cmd_mjpeg_120)
        tvCmdH264120 = findViewById(R.id.tv_cmd_h264_120)
    }

    private fun wireActions() {
        findViewById<Button>(R.id.btn_high_fps_back).setOnClickListener { finish() }

        findViewById<Button>(R.id.btn_high_fps_open_monitor).setOnClickListener {
            startActivity(Intent(this, DisplayActivity::class.java))
        }

        btnFps60.setOnClickListener { selectTargetFps(DisplaySettings.DEFAULT_FPS) }
        btnFps90.setOnClickListener { selectTargetFps(DisplaySettings.FPS_90) }
        btnFps120.setOnClickListener { selectTargetFps(DisplaySettings.FPS_120) }

        cbPreferHighRefresh.setOnCheckedChangeListener { _, isChecked ->
            if (updatingUi) return@setOnCheckedChangeListener
            val updated = sessionManager.getSettings().copy(preferHighRefreshDisplay = isChecked)
            sessionManager.updateSettings(updated)
            HighRefreshHelper.applyWindowRefreshRate(this, window, updated.targetFps, isChecked)
            tvHwSpecs.postDelayed({ renderHardwareAudit() }, 180L)
        }

        cbShowFpsOverlay.setOnCheckedChangeListener { _, isChecked ->
            if (updatingUi) return@setOnCheckedChangeListener
            sessionManager.updateSettings(sessionManager.getSettings().copy(showFpsCounter = isChecked))
        }

        btnMeasureVsync.setOnClickListener {
            if (!measuringVsync) startVsyncMeasurement()
        }

        findViewById<Button>(R.id.btn_copy_mjpeg_120).setOnClickListener {
            val cmd = tvCmdMjpeg120.text.toString()
            copyToClipboard("Screendroid MJPEG 120 FPS", cmd)
            Toast.makeText(this, "Comando MJPEG copiado", Toast.LENGTH_SHORT).show()
        }

        findViewById<Button>(R.id.btn_copy_h264_120).setOnClickListener {
            val cmd = tvCmdH264120.text.toString()
            copyToClipboard("Screendroid H.264 120 FPS", cmd)
            Toast.makeText(this, "Comando H.264 copiado", Toast.LENGTH_SHORT).show()
        }
    }

    private fun selectTargetFps(fps: Int) {
        val current = sessionManager.getSettings()
        val updated = current.copy(targetFps = fps)
        sessionManager.updateSettings(updated)
        HighRefreshHelper.applyWindowRefreshRate(this, window, fps, updated.preferHighRefreshDisplay)
        syncSettingsToViews()
        tvHwSpecs.postDelayed({ renderHardwareAudit() }, 180L)
        Toast.makeText(this, "Objetivo ajustado a $fps FPS", Toast.LENGTH_SHORT).show()
    }

    private fun renderHardwareAudit() {
        val caps = HighRefreshHelper.inspect(this)
        when (caps.feasibility) {
            HighRefreshHelper.FeasibilityLevel.NATIVE_120 -> {
                viewHwDot.setBackgroundResource(R.drawable.bg_dot_green)
                tvHwVerdictTitle.text = "Panel apto para 120 FPS nativos"
                tvHwVerdictBody.text = "Esta pantalla soporta ${caps.maxRefreshHz.roundToInt()} Hz reales. Con un monitor virtual Windows a 120 Hz y cable USB rápido puedes ver 120 cuadros únicos por segundo."
            }
            HighRefreshHelper.FeasibilityLevel.NATIVE_90 -> {
                viewHwDot.setBackgroundResource(R.drawable.bg_dot_cyan)
                tvHwVerdictTitle.text = "Panel apto hasta ${caps.maxRefreshHz.roundToInt()} Hz"
                tvHwVerdictBody.text = "Tu pantalla soporta más de 60 Hz, pero no llega a 120 Hz físicos. Se recomienda elegir 90 FPS para fluidez nativa sin trabajo extra."
            }
            HighRefreshHelper.FeasibilityLevel.LIMITED_60 -> {
                viewHwDot.setBackgroundResource(R.drawable.bg_dot_amber)
                tvHwVerdictTitle.text = "Panel limitado físicamente a ${caps.maxRefreshHz.roundToInt()} Hz"
                tvHwVerdictBody.text = "El hardware de esta pantalla muestra hasta ${caps.maxRefreshHz.roundToInt()} imágenes/s reales. Aun así puedes probar 90/120 FPS en modo experimental para medir el pipeline USB y reducir hasta ~8 ms la antigüedad del cuadro."
            }
        }

        val ratesText = caps.supportedRatesHz.joinToString(", ") {
            String.format(Locale.US, "%.0f Hz", it)
        }
        val avcLabel = caps.avcDecoderName ?: if (caps.apiLevel < 21) "Consulta no disponible en API ${caps.apiLevel}" else "No detectado"
        val s480 = formatSupport(caps.avcSupports480p120)
        val s720 = formatSupport(caps.avcSupports720p120)
        tvHwSpecs.text = "Refresco actual : ${String.format(Locale.US, "%.1f Hz", caps.currentRefreshHz)}\n" +
            "Máximo del panel: ${String.format(Locale.US, "%.1f Hz", caps.maxRefreshHz)}\n" +
            "Modos pantalla  : $ratesText\n" +
            "Android API     : ${caps.apiLevel} (${if (caps.apiLevel >= 30) "setFrameRate ON" else if (caps.apiLevel >= 23) "Display.Mode ON" else "Solo VSync 60Hz"})\n" +
            "Decoder H.264   : $avcLabel\n" +
            "AVC 800x448@120 : $s480  ·  720p@120: $s720"
    }

    private fun formatSupport(flag: Boolean?): String = when (flag) {
        true -> "SÍ"
        false -> "NO"
        null -> "N/D"
    }

    @Suppress("DEPRECATION")
    private fun syncSettingsToViews() {
        updatingUi = true
        val s = sessionManager.getSettings()
        styleFpsButton(btnFps60, s.targetFps == DisplaySettings.DEFAULT_FPS)
        styleFpsButton(btnFps90, s.targetFps == DisplaySettings.FPS_90)
        styleFpsButton(btnFps120, s.targetFps == DisplaySettings.FPS_120)

        tvTargetFpsHint.text = when (s.targetFps) {
            DisplaySettings.FPS_120 -> "120 FPS (8.33 ms/cuadro): sincroniza en vivo con usb_display_host.py, activa temporizado de alta precisión y solicita 120 Hz al monitor virtual Windows si está disponible."
            DisplaySettings.FPS_90 -> "90 FPS (11.1 ms/cuadro): punto intermedio ideal para paneles 90 Hz y USB 2.0 con menor carga de CPU que 120 FPS."
            else -> "60 FPS (16.6 ms/cuadro): modo estable recomendado para tablets Android 4.1+ y pantallas de 60 Hz."
        }

        cbPreferHighRefresh.isChecked = s.preferHighRefreshDisplay
        cbShowFpsOverlay.isChecked = s.showFpsCounter

        updateBandwidthAndCommands(s.targetFps, s.port)
        updateLiveTelemetry(sessionManager.getStatus())
        updatingUi = false
    }

    @Suppress("DEPRECATION")
    private fun styleFpsButton(btn: Button, active: Boolean) {
        if (active) {
            btn.setBackgroundResource(R.drawable.bg_button_primary)
            btn.setTextColor(resources.getColor(R.color.text_on_accent))
        } else {
            btn.setBackgroundResource(R.drawable.bg_button_secondary)
            btn.setTextColor(resources.getColor(R.color.text_primary))
        }
    }

    private fun updateBandwidthAndCommands(fps: Int, port: Int) {
        val q = if (fps > 60) 38 else 50
        val resolutions = listOf(
            Triple("800x448 ", 800, 448),
            Triple("1280x720", 1280, 720),
            Triple("1920x1080", 1920, 1080)
        )
        val sb = StringBuilder()
        sb.append(String.format(Locale.US, "Objetivo: %d FPS (MJPEG Q%d vs H.264)\n", fps, q))
        sb.append("Límite útil USB 2.0 ADB ≈ 240 Mbps\n")
        sb.append("--------------------------------------\n")
        for ((label, w, h) in resolutions) {
            val mj = HighRefreshHelper.estimateBandwidthMbps(w, h, fps, CodecType.MJPEG, q)
            val h264 = HighRefreshHelper.estimateBandwidthMbps(w, h, fps, CodecType.H264)
            val status = if (mj <= 160f) "OK" else "Alto"
            sb.append(
                String.format(
                    Locale.US,
                    "%-9s | MJPEG %5.1f Mbps (%s) | H264 %4.1f Mbps\n",
                    label, mj, status, h264
                )
            )
        }
        tvBandwidthTable.text = sb.toString().trimEnd()

        tvPcRequirements.text = "1. Configura tu Monitor 2 (o Virtual Display Driver) a $fps Hz en Windows (Configuración ➔ Pantalla ➔ Pantalla avanzada).\n" +
            "2. Instala PyTurboJPEG para minimizar el tiempo de compresión por cuadro (<2 ms).\n" +
            "3. En la consola del PC también puedes pulsar [F] en vivo para rotar 60 ➔ 90 ➔ 120 FPS sin reiniciar."

        val portArg = if (port != DisplaySettings.DEFAULT_PORT) " --port $port" else ""
        tvCmdMjpeg120.text = if (fps == 120) {
            "python usb_display_host.py --mode adb --preset-120$portArg"
        } else {
            "python usb_display_host.py --mode adb --fps $fps --quality $q$portArg"
        }
        val bitrate = if (fps >= 120) "6000k" else if (fps >= 90) "4500k" else "2500k"
        tvCmdH264120.text = "python usb_display_host.py --mode adb --codec h264 --fps $fps --bitrate $bitrate$portArg"
    }

    private fun startVsyncMeasurement() {
        measuringVsync = true
        vsyncStartNs = 0L
        vsyncFrames = 0
        btnMeasureVsync.isEnabled = false
        btnMeasureVsync.text = getString(R.string.high_fps_btn_measuring)
        tvVsyncResult.text = "Capturando pulsos VSync reales del compositor Android…"
        Choreographer.getInstance().postFrameCallback(vsyncCallback)
    }

    private fun stopVsyncMeasurement() {
        if (!measuringVsync) return
        measuringVsync = false
        Choreographer.getInstance().removeFrameCallback(vsyncCallback)
        btnMeasureVsync.isEnabled = true
        btnMeasureVsync.text = getString(R.string.high_fps_btn_measure)
    }

    private fun finishVsyncMeasurement(elapsedNs: Long) {
        measuringVsync = false
        btnMeasureVsync.isEnabled = true
        btnMeasureVsync.text = getString(R.string.high_fps_btn_measure)
        val seconds = elapsedNs / 1_000_000_000.0
        val measuredHz = vsyncFrames / seconds
        val avgMs = (elapsedNs / 1_000_000.0) / vsyncFrames
        val minMs = vsyncMinDeltaNs / 1_000_000.0
        val maxMs = vsyncMaxDeltaNs / 1_000_000.0
        val note = when {
            measuredHz >= 112.0 -> "Excelente: tu panel está refrescando a 120 Hz reales."
            measuredHz >= 84.0 -> "Panel activo alrededor de 90 Hz reales."
            else -> "El sistema entregó ~${measuredHz.roundToInt()} Hz (revisa ajustes de fluidez del dispositivo o límite de hardware 60 Hz)."
        }
        tvVsyncResult.text = String.format(
            Locale.US,
            "Medido: %.1f Hz reales (%d cuadros en %.2f s)\nIntervalo medio: %.2f ms  (mín %.2f ms · máx %.2f ms)\n%s",
            measuredHz, vsyncFrames, seconds, avgMs, minMs, maxMs, note
        )
    }

    private fun updateLiveTelemetry(status: ConnectionStatus) {
        val panelHz = HighRefreshHelper.getCurrentRefreshHz(this)
        if (status.stage == ConnectionStage.RECONNECTING) {
            tvHighFpsLive.text = "Reconectando USB… · ${status.codec.label} · ${status.videoWidth}x${status.videoHeight} · Panel $panelHz Hz"
        } else if (status.stage == ConnectionStage.STREAMING || status.codec != CodecType.NONE) {
            val mbps = status.bitrateKbps / 1000f
            tvHighFpsLive.text = String.format(
                Locale.US,
                "En vivo: %d / %d FPS · %s · %dx%d · %.2f Mbps · %d ms · Panel %d Hz",
                status.fps,
                status.targetFps,
                status.codec.label,
                status.videoWidth,
                status.videoHeight,
                mbps,
                status.latencyMs,
                panelHz
            )
        } else {
            val configured = sessionManager.getSettings().targetFps
            tvHighFpsLive.text = "Sin transmisión activa · Objetivo: $configured FPS · Panel actual: $panelHz Hz"
        }
    }

    private fun copyToClipboard(label: String, text: String) {
        val cm = getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager
        cm?.setPrimaryClip(ClipData.newPlainText(label, text))
    }

    private fun applySafeSystemBarPadding(view: View) {
        val baseL = view.paddingLeft
        val baseT = view.paddingTop
        val baseR = view.paddingRight
        val baseB = view.paddingBottom
        if (Build.VERSION.SDK_INT >= 20) {
            view.setOnApplyWindowInsetsListener { v, insets ->
                @Suppress("DEPRECATION")
                v.setPadding(
                    baseL + insets.systemWindowInsetLeft,
                    baseT + insets.systemWindowInsetTop,
                    baseR + insets.systemWindowInsetRight,
                    baseB + insets.systemWindowInsetBottom
                )
                insets
            }
        }
    }

    override fun onStatusChanged(status: ConnectionStatus) {
        updateLiveTelemetry(status)
    }

    override fun onStreamActivated() {
        updateLiveTelemetry(sessionManager.getStatus())
    }

    override fun onStreamClosed() {
        updateLiveTelemetry(sessionManager.getStatus())
    }

    companion object {
        private const val VSYNC_BENCHMARK_DURATION_NS = 2_000_000_000L
    }
}
