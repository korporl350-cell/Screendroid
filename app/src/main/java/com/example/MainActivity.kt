package com.example

import android.Manifest
import android.app.Activity
import android.content.BroadcastReceiver
import android.content.ClipData
import android.content.ClipboardManager
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.hardware.usb.UsbAccessory
import android.hardware.usb.UsbManager
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.view.View
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.RadioButton
import android.widget.RadioGroup
import android.widget.TextView
import android.widget.Toast
import com.example.model.CodecPreference
import com.example.model.ConnectionStage
import com.example.model.ConnectionStatus
import com.example.model.ScaleMode
import com.example.transport.StreamSessionManager

class MainActivity : Activity(), StreamSessionManager.Listener {

    private lateinit var sessionManager: StreamSessionManager

    private lateinit var tvApiBadge: TextView
    private lateinit var viewStatusDot: View
    private lateinit var tvStatusTitle: TextView
    private lateinit var tvCableStatus: TextView
    private lateinit var tvLiveDetails: TextView
    private lateinit var tvErrorBanner: TextView
    private lateinit var tvAoaStatus: TextView
    private lateinit var tvAdbCommand: TextView
    private lateinit var tvRndisIps: TextView

    private lateinit var etPort: EditText
    private lateinit var rgCodec: RadioGroup
    private lateinit var rbCodecAuto: RadioButton
    private lateinit var rbCodecH264: RadioButton
    private lateinit var rbCodecMjpeg: RadioButton

    private lateinit var rgScale: RadioGroup
    private lateinit var rbScaleFit: RadioButton
    private lateinit var rbScaleStretch: RadioButton
    private lateinit var rbScaleFill: RadioButton

    private lateinit var cbTouch: CheckBox
    private lateinit var cbAudioOutput: CheckBox
    private lateinit var cbWinVolumeSync: CheckBox
    private lateinit var cbMicCapture: CheckBox
    private lateinit var cbKeepScreenOn: CheckBox
    private lateinit var cbShowFpsCounter: CheckBox
    private lateinit var rgOrientation: RadioGroup
    private lateinit var rbOrientNormal: RadioButton
    private lateinit var rbOrientReverse: RadioButton
    private lateinit var rbOrientAuto: RadioButton
    private lateinit var cbUdpEnabled: CheckBox
    private lateinit var cbAutoOpenMonitor: CheckBox
    private lateinit var tvHighFpsSummary: TextView

    private var updatingUi = false
    private var launchedDisplayForSession = false

    private val usbReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            when (intent.action) {
                StreamSessionManager.ACTION_USB_PERMISSION -> {
                    val granted = intent.getBooleanExtra(UsbManager.EXTRA_PERMISSION_GRANTED, false)
                    val accessory = extractAccessory(intent)
                    if (granted && accessory != null) {
                        sessionManager.handleAccessoryAttached(accessory)
                    } else if (!granted) {
                        Toast.makeText(
                            this@MainActivity,
                            "Permiso USB denegado para modo AOA",
                            Toast.LENGTH_SHORT
                        ).show()
                    }
                }
                UsbManager.ACTION_USB_ACCESSORY_DETACHED -> {
                    sessionManager.handleAccessoryDetached(extractAccessory(intent))
                }
                Intent.ACTION_POWER_CONNECTED, Intent.ACTION_POWER_DISCONNECTED -> {
                    sessionManager.startListening()
                }
            }
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
        val root = findViewById<View>(R.id.main_root_scroll) ?: window.decorView.findViewById(android.R.id.content)
        if (root != null) {
            applySafeSystemBarPadding(root)
        }

        sessionManager = StreamSessionManager.getInstance(this)
        bindViews()
        populateSettingsToViews()
        wireInteractions()
        registerUsbReceivers()

        sessionManager.startListening()
        handleUsbIntent(intent)

        if (sessionManager.getSettings().autoOpenMonitor &&
            !intent.getBooleanExtra(EXTRA_STAY_IN_SETTINGS, false)
        ) {
            launchedDisplayForSession = true
            startActivity(Intent(this, DisplayActivity::class.java))
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleUsbIntent(intent)
    }

    override fun onResume() {
        super.onResume()
        launchedDisplayForSession = false
        populateSettingsToViews()
        sessionManager.addListener(this)
        sessionManager.checkExistingAccessories()
    }

    override fun onPause() {
        super.onPause()
        sessionManager.removeListener(this)
    }

    override fun onDestroy() {
        super.onDestroy()
        try {
            unregisterReceiver(usbReceiver)
        } catch (_: Exception) {
        }
    }

    private fun bindViews() {
        tvApiBadge = findViewById(R.id.tv_api_badge)
        viewStatusDot = findViewById(R.id.view_status_dot)
        tvStatusTitle = findViewById(R.id.tv_status_title)
        tvCableStatus = findViewById(R.id.tv_cable_status)
        tvLiveDetails = findViewById(R.id.tv_live_details)
        tvErrorBanner = findViewById(R.id.tv_error_banner)
        tvAoaStatus = findViewById(R.id.tv_aoa_status)
        tvAdbCommand = findViewById(R.id.tv_adb_command)
        tvRndisIps = findViewById(R.id.tv_rndis_ips)

        etPort = findViewById(R.id.et_port)
        rgCodec = findViewById(R.id.rg_codec)
        rbCodecAuto = findViewById(R.id.rb_codec_auto)
        rbCodecH264 = findViewById(R.id.rb_codec_h264)
        rbCodecMjpeg = findViewById(R.id.rb_codec_mjpeg)

        rgScale = findViewById(R.id.rg_scale)
        rbScaleFit = findViewById(R.id.rb_scale_fit)
        rbScaleStretch = findViewById(R.id.rb_scale_stretch)
        rbScaleFill = findViewById(R.id.rb_scale_fill)

        cbTouch = findViewById(R.id.cb_touch_backchannel)
        cbAudioOutput = findViewById(R.id.cb_audio_output)
        cbWinVolumeSync = findViewById(R.id.cb_win_volume_sync)
        cbMicCapture = findViewById(R.id.cb_mic_capture)
        cbKeepScreenOn = findViewById(R.id.cb_keep_screen_on)
        cbShowFpsCounter = findViewById(R.id.cb_show_fps_counter)
        rgOrientation = findViewById(R.id.rg_orientation)
        rbOrientNormal = findViewById(R.id.rb_orient_normal)
        rbOrientReverse = findViewById(R.id.rb_orient_reverse)
        rbOrientAuto = findViewById(R.id.rb_orient_auto)
        cbUdpEnabled = findViewById(R.id.cb_udp_enabled)
        cbAutoOpenMonitor = findViewById(R.id.cb_auto_open_monitor)
        tvHighFpsSummary = findViewById(R.id.tv_high_fps_summary)

        tvApiBadge.text = "v${BuildConfig.VERSION_NAME} · Android ${Build.VERSION.RELEASE} · API ${Build.VERSION.SDK_INT}"
    }

    private fun populateSettingsToViews() {
        updatingUi = true
        val s = sessionManager.getSettings()
        etPort.setText(s.port.toString())
        tvAdbCommand.text = "adb forward tcp:${s.port} tcp:${s.port}"

        when (s.codecPreference) {
            CodecPreference.AUTO -> rbCodecAuto.isChecked = true
            CodecPreference.H264_ONLY -> rbCodecH264.isChecked = true
            CodecPreference.MJPEG_ONLY -> rbCodecMjpeg.isChecked = true
        }
        when (s.scaleMode) {
            ScaleMode.FIT -> rbScaleFit.isChecked = true
            ScaleMode.STRETCH -> rbScaleStretch.isChecked = true
            ScaleMode.FILL -> rbScaleFill.isChecked = true
        }
        cbTouch.isChecked = s.touchEnabled
        cbAudioOutput.isChecked = s.audioOutputEnabled
        cbWinVolumeSync.isChecked = s.winVolumeSyncEnabled
        cbMicCapture.isChecked = s.micCaptureEnabled
        cbKeepScreenOn.isChecked = s.keepScreenOn
        cbShowFpsCounter.isChecked = s.showFpsCounter
        if (!s.lockLandscape) {
            rbOrientAuto.isChecked = true
        } else if (s.reverseLandscape) {
            rbOrientReverse.isChecked = true
        } else {
            rbOrientNormal.isChecked = true
        }
        cbUdpEnabled.isChecked = s.udpEnabled
        cbAutoOpenMonitor.isChecked = s.autoOpenMonitor
        val fastHz = HighRefreshHelper.getCurrentRefreshHz(this)
        tvHighFpsSummary.text = "Objetivo: ${s.targetFps} FPS · Pantalla actual: ${fastHz} Hz\nDiagnóstico real del panel, prueba VSync y comandos PC."
        val targetFpsSnapshot = s.targetFps
        Thread({
            val caps = HighRefreshHelper.inspect(applicationContext)
            val maxHz = kotlin.math.round(caps.maxRefreshHz).toInt()
            val verdictShort = when (caps.feasibility) {
                HighRefreshHelper.FeasibilityLevel.NATIVE_120 -> "Panel apto (nativo)"
                HighRefreshHelper.FeasibilityLevel.NATIVE_90 -> "Hasta ${maxHz} Hz nativos"
                HighRefreshHelper.FeasibilityLevel.LIMITED_60 -> "Panel físico ${maxHz} Hz (experimental)"
            }
            val summary = "Objetivo: $targetFpsSnapshot FPS · Máx. pantalla: ${maxHz} Hz · $verdictShort\nDiagnóstico real del panel, prueba VSync y comandos PC."
            runOnUiThread {
                if (!isFinishing) {
                    tvHighFpsSummary.text = summary
                }
            }
        }, "HighFpsSummaryProbe").start()
        updatingUi = false
    }

    private fun wireInteractions() {
        findViewById<Button>(R.id.btn_pc_guide).setOnClickListener {
            startActivity(Intent(this, PcGuideActivity::class.java))
        }

        findViewById<Button>(R.id.btn_open_high_fps).setOnClickListener {
            startActivity(Intent(this, HighFpsActivity::class.java))
        }

        findViewById<Button>(R.id.btn_open_monitor).setOnClickListener {
            startActivity(Intent(this, DisplayActivity::class.java))
        }

        findViewById<Button>(R.id.btn_restart_listener).setOnClickListener {
            sessionManager.startListening()
            Toast.makeText(this, "Receptor USB reiniciado", Toast.LENGTH_SHORT).show()
        }

        findViewById<Button>(R.id.btn_scan_aoa).setOnClickListener {
            val usbManager = getSystemService(Context.USB_SERVICE) as? UsbManager
            val list = usbManager?.accessoryList
            if (list.isNullOrEmpty()) {
                Toast.makeText(
                    this,
                    "No se detectó accesorio AOA activo. Ejecuta el script en modo AOA en el PC.",
                    Toast.LENGTH_LONG
                ).show()
            } else {
                sessionManager.handleAccessoryAttached(list[0])
            }
        }

        findViewById<Button>(R.id.btn_copy_adb).setOnClickListener {
            val port = sessionManager.getSettings().port
            val cmd = "adb forward tcp:$port tcp:$port"
            copyToClipboard("ADB Forward", cmd)
            Toast.makeText(this, "Comando copiado: $cmd", Toast.LENGTH_SHORT).show()
        }

        findViewById<Button>(R.id.btn_open_tethering).setOnClickListener {
            openTetheringSettings()
        }

        findViewById<Button>(R.id.btn_apply_port).setOnClickListener {
            val parsed = etPort.text.toString().trim().toIntOrNull()
            if (parsed == null || parsed !in 1024..65535) {
                Toast.makeText(this, "Ingresa un puerto válido (1024 - 65535)", Toast.LENGTH_SHORT).show()
                return@setOnClickListener
            }
            val current = sessionManager.getSettings()
            sessionManager.updateSettings(current.copy(port = parsed))
            tvAdbCommand.text = "adb forward tcp:$parsed tcp:$parsed"
            Toast.makeText(this, "Escuchando en puerto $parsed", Toast.LENGTH_SHORT).show()
        }

        rgCodec.setOnCheckedChangeListener { _, checkedId ->
            if (updatingUi) return@setOnCheckedChangeListener
            val pref = when (checkedId) {
                R.id.rb_codec_h264 -> CodecPreference.H264_ONLY
                R.id.rb_codec_mjpeg -> CodecPreference.MJPEG_ONLY
                else -> CodecPreference.AUTO
            }
            sessionManager.updateSettings(sessionManager.getSettings().copy(codecPreference = pref))
        }

        rgScale.setOnCheckedChangeListener { _, checkedId ->
            if (updatingUi) return@setOnCheckedChangeListener
            val scale = when (checkedId) {
                R.id.rb_scale_stretch -> ScaleMode.STRETCH
                R.id.rb_scale_fill -> ScaleMode.FILL
                else -> ScaleMode.FIT
            }
            sessionManager.updateSettings(sessionManager.getSettings().copy(scaleMode = scale))
        }

        cbTouch.setOnCheckedChangeListener { _, isChecked ->
            if (!updatingUi) {
                sessionManager.updateSettings(sessionManager.getSettings().copy(touchEnabled = isChecked))
            }
        }
        cbAudioOutput.setOnCheckedChangeListener { _, isChecked ->
            if (!updatingUi) {
                sessionManager.updateSettings(sessionManager.getSettings().copy(audioOutputEnabled = isChecked))
            }
        }
        cbWinVolumeSync.setOnCheckedChangeListener { _, isChecked ->
            if (!updatingUi) {
                sessionManager.updateSettings(sessionManager.getSettings().copy(winVolumeSyncEnabled = isChecked))
            }
        }
        cbMicCapture.setOnCheckedChangeListener { _, isChecked ->
            if (updatingUi) return@setOnCheckedChangeListener
            if (isChecked && !sessionManager.hasMicPermission() && Build.VERSION.SDK_INT >= 23) {
                requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), REQ_RECORD_AUDIO)
            } else {
                sessionManager.updateSettings(sessionManager.getSettings().copy(micCaptureEnabled = isChecked))
            }
        }
        cbKeepScreenOn.setOnCheckedChangeListener { _, isChecked ->
            if (!updatingUi) {
                sessionManager.updateSettings(sessionManager.getSettings().copy(keepScreenOn = isChecked))
            }
        }
        cbShowFpsCounter.setOnCheckedChangeListener { _, isChecked ->
            if (!updatingUi) {
                sessionManager.updateSettings(sessionManager.getSettings().copy(showFpsCounter = isChecked))
            }
        }
        rgOrientation.setOnCheckedChangeListener { _, checkedId ->
            if (updatingUi) return@setOnCheckedChangeListener
            val current = sessionManager.getSettings()
            val newSettings = when (checkedId) {
                R.id.rb_orient_reverse -> current.copy(lockLandscape = true, reverseLandscape = true)
                R.id.rb_orient_auto -> current.copy(lockLandscape = false, reverseLandscape = false)
                else -> current.copy(lockLandscape = true, reverseLandscape = false)
            }
            sessionManager.updateSettings(newSettings)
        }
        cbUdpEnabled.setOnCheckedChangeListener { _, isChecked ->
            if (!updatingUi) {
                sessionManager.updateSettings(sessionManager.getSettings().copy(udpEnabled = isChecked))
            }
        }
        cbAutoOpenMonitor.setOnCheckedChangeListener { _, isChecked ->
            if (!updatingUi) {
                sessionManager.updateSettings(sessionManager.getSettings().copy(autoOpenMonitor = isChecked))
            }
        }
    }

    override fun onRequestPermissionsResult(
        requestCode: Int,
        permissions: Array<out String>,
        grantResults: IntArray
    ) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == REQ_RECORD_AUDIO) {
            val granted = grantResults.isNotEmpty() && grantResults[0] == PackageManager.PERMISSION_GRANTED
            sessionManager.onMicPermissionResult(granted)
            populateSettingsToViews()
            if (!granted) {
                Toast.makeText(this, "Se requiere permiso de micrófono para enviarlo al PC", Toast.LENGTH_LONG).show()
            }
        }
    }

    private fun handleUsbIntent(intent: Intent?) {
        if (intent?.action == UsbManager.ACTION_USB_ACCESSORY_ATTACHED) {
            val accessory = extractAccessory(intent)
            if (accessory != null) {
                sessionManager.handleAccessoryAttached(accessory)
            }
        }
    }

    @Suppress("DEPRECATION")
    private fun extractAccessory(intent: Intent): UsbAccessory? {
        return if (Build.VERSION.SDK_INT >= 33) {
            intent.getParcelableExtra(UsbManager.EXTRA_ACCESSORY, UsbAccessory::class.java)
        } else {
            intent.getParcelableExtra(UsbManager.EXTRA_ACCESSORY)
        }
    }

    private fun registerUsbReceivers() {
        val internalFilter = IntentFilter(StreamSessionManager.ACTION_USB_PERMISSION)
        if (Build.VERSION.SDK_INT >= 33) {
            registerReceiver(usbReceiver, internalFilter, Context.RECEIVER_NOT_EXPORTED)
        } else {
            registerReceiver(usbReceiver, internalFilter)
        }

        val systemFilter = IntentFilter().apply {
            addAction(UsbManager.ACTION_USB_ACCESSORY_DETACHED)
            addAction(Intent.ACTION_POWER_CONNECTED)
            addAction(Intent.ACTION_POWER_DISCONNECTED)
        }
        if (Build.VERSION.SDK_INT >= 33) {
            registerReceiver(usbReceiver, systemFilter, Context.RECEIVER_EXPORTED)
        } else {
            registerReceiver(usbReceiver, systemFilter)
        }
    }

    private fun copyToClipboard(label: String, text: String) {
        val cm = getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager ?: return
        cm.setPrimaryClip(ClipData.newPlainText(label, text))
    }

    private fun openTetheringSettings() {
        val candidates = listOf(
            Intent().setComponent(
                ComponentName("com.android.settings", "com.android.settings.TetherSettings")
            ),
            Intent(Settings.ACTION_WIRELESS_SETTINGS),
            Intent(Settings.ACTION_SETTINGS)
        )
        for (candidate in candidates) {
            try {
                startActivity(candidate)
                return
            } catch (_: Exception) {
            }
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

    override fun onStatusChanged(status: ConnectionStatus) {
        val port = sessionManager.getSettings().port
        when (status.stage) {
            ConnectionStage.STREAMING -> {
                viewStatusDot.setBackgroundResource(R.drawable.bg_dot_green)
                tvStatusTitle.text = getString(R.string.status_streaming)
            }
            ConnectionStage.RECONNECTING -> {
                viewStatusDot.setBackgroundResource(R.drawable.bg_dot_amber)
                tvStatusTitle.text = getString(R.string.status_reconnecting)
            }
            ConnectionStage.HANDSHAKING -> {
                viewStatusDot.setBackgroundResource(R.drawable.bg_dot_cyan)
                tvStatusTitle.text = getString(R.string.status_handshaking)
            }
            ConnectionStage.LISTENING -> {
                viewStatusDot.setBackgroundResource(R.drawable.bg_dot_amber)
                tvStatusTitle.text = getString(R.string.status_listening)
            }
            ConnectionStage.ERROR -> {
                viewStatusDot.setBackgroundResource(R.drawable.bg_dot_red)
                tvStatusTitle.text = getString(R.string.status_error)
            }
            ConnectionStage.IDLE -> {
                viewStatusDot.setBackgroundResource(R.drawable.bg_dot_amber)
                tvStatusTitle.text = getString(R.string.status_idle)
            }
        }

        tvCableStatus.text = if (status.usbCablePlugged) {
            getString(R.string.cable_connected)
        } else {
            getString(R.string.cable_disconnected)
        }

        val resText = if (status.videoWidth > 0 && status.videoHeight > 0) {
            "${status.videoWidth}x${status.videoHeight}"
        } else {
            "Sin señal"
        }
        val audioText = if (status.audioSampleRate > 0) "${status.audioSampleRate / 1000}kHz" else "OFF"
        val micText = if (status.micStreaming) "ON (${status.micSampleRate / 1000}kHz)" else "OFF"
        tvLiveDetails.text = "Puerto: $port · Modo: ${status.transport.label} · " +
            "Códec: ${status.codec.label} · $resText · ${status.fps} FPS · ${status.latencyMs} ms · " +
            "Audio PC: $audioText · Mic: $micText"

        if (!status.errorMessage.isNullOrBlank()) {
            tvErrorBanner.visibility = View.VISIBLE
            tvErrorBanner.text = status.errorMessage
        } else {
            tvErrorBanner.visibility = View.GONE
        }

        tvAoaStatus.text = if (!status.aoaAccessoryName.isNullOrBlank()) {
            "AOA conectado: ${status.aoaAccessoryName}"
        } else {
            "AOA: En espera de accesorio USB"
        }

        tvRndisIps.text = if (status.usbIpAddresses.isEmpty()) {
            "Sin IP de red USB activa (activa Anclaje USB o conecta al mismo segmento)"
        } else {
            status.usbIpAddresses.joinToString("\n") { "Host -> $it:$port" }
        }
    }

    override fun onStreamActivated() {
        if (!launchedDisplayForSession) {
            launchedDisplayForSession = true
            startActivity(Intent(this, DisplayActivity::class.java))
        }
    }

    override fun onStreamClosed() {
        launchedDisplayForSession = false
    }

    companion object {
        const val EXTRA_STAY_IN_SETTINGS = "stay_in_settings"
        private const val REQ_RECORD_AUDIO = 401
    }
}
