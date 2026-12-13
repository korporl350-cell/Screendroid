package com.example.model

import android.content.Context
import android.content.SharedPreferences

enum class TransportType(val label: String) {
    NONE("Sin conexión"),
    USB_AOA("USB AOA (Cable directo)"),
    ADB_FORWARD_TCP("ADB Forward (USB TCP)"),
    USB_RNDIS_TCP("USB Tethering (RNDIS TCP)"),
    USB_UDP("USB UDP (Baja latencia)")
}

enum class CodecType(val label: String) {
    NONE("--"),
    H264("H.264 Hardware"),
    MJPEG("MJPEG")
}

enum class CodecPreference(val id: Int, val label: String) {
    AUTO(0, "Automático (H.264 / MJPEG)"),
    H264_ONLY(1, "Solo H.264 (MediaCodec)"),
    MJPEG_ONLY(2, "Solo MJPEG");

    companion object {
        fun fromId(id: Int): CodecPreference =
            values().firstOrNull { it.id == id } ?: AUTO
    }
}

enum class ScaleMode(val id: Int, val label: String, val shortLabel: String) {
    FIT(0, "Ajustar (Mantener aspecto)", "Ajustar"),
    FILL(1, "Llenar (Recortar bordes)", "Llenar"),
    STRETCH(2, "Estirar (Pantalla completa sin recortes)", "Estirar");

    fun next(): ScaleMode = when (this) {
        FIT -> STRETCH
        STRETCH -> FILL
        FILL -> FIT
    }

    companion object {
        fun fromId(id: Int): ScaleMode =
            values().firstOrNull { it.id == id } ?: FIT
    }
}

enum class ConnectionStage {
    IDLE,
    LISTENING,
    HANDSHAKING,
    STREAMING,
    RECONNECTING,
    ERROR
}

data class ConnectionStatus(
    val stage: ConnectionStage = ConnectionStage.IDLE,
    val transport: TransportType = TransportType.NONE,
    val codec: CodecType = CodecType.NONE,
    val videoWidth: Int = 0,
    val videoHeight: Int = 0,
    val fps: Int = 0,
    val targetFps: Int = 60,
    val bitrateKbps: Int = 0,
    val latencyMs: Int = 0,
    val usbIpAddresses: List<String> = emptyList(),
    val aoaAccessoryName: String? = null,
    val usbCablePlugged: Boolean = false,
    val audioSampleRate: Int = 0,
    val audioChannels: Int = 0,
    val micStreaming: Boolean = false,
    val micSampleRate: Int = 0,
    val errorMessage: String? = null
)

data class DisplaySettings(
    val port: Int = DEFAULT_PORT,
    val codecPreference: CodecPreference = CodecPreference.AUTO,
    val touchEnabled: Boolean = true,
    val keepScreenOn: Boolean = true,
    val scaleMode: ScaleMode = ScaleMode.FIT,
    val lockLandscape: Boolean = true,
    val reverseLandscape: Boolean = true,
    val udpEnabled: Boolean = true,
    val autoOpenMonitor: Boolean = true,
    val audioOutputEnabled: Boolean = true,
    val winVolumeSyncEnabled: Boolean = true,
    val micCaptureEnabled: Boolean = false,
    val showFpsCounter: Boolean = false,
    val targetFps: Int = DEFAULT_FPS,
    val preferHighRefreshDisplay: Boolean = true
) {
    companion object {
        const val DEFAULT_PORT = 27183
        const val DEFAULT_FPS = 60
        const val FPS_90 = 90
        const val FPS_120 = 120
    }
}

class DisplayPreferences(context: Context) {
    private val prefs: SharedPreferences =
        context.applicationContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)

    fun load(): DisplaySettings {
        val port = prefs.getInt(KEY_PORT, DisplaySettings.DEFAULT_PORT)
            .coerceIn(1024, 65535)
        return DisplaySettings(
            port = port,
            codecPreference = CodecPreference.fromId(prefs.getInt(KEY_CODEC, 0)),
            touchEnabled = prefs.getBoolean(KEY_TOUCH, true),
            keepScreenOn = prefs.getBoolean(KEY_KEEP_SCREEN_ON, true),
            scaleMode = ScaleMode.fromId(prefs.getInt(KEY_SCALE_MODE, 0)),
            lockLandscape = prefs.getBoolean(KEY_LOCK_LANDSCAPE, true),
            reverseLandscape = prefs.getBoolean(KEY_REVERSE_LANDSCAPE, true),
            udpEnabled = prefs.getBoolean(KEY_UDP_ENABLED, true),
            autoOpenMonitor = prefs.getBoolean(KEY_AUTO_OPEN_MONITOR, true),
            audioOutputEnabled = prefs.getBoolean(KEY_AUDIO_OUTPUT_ENABLED, true),
            winVolumeSyncEnabled = prefs.getBoolean(KEY_WIN_VOLUME_SYNC, true),
            micCaptureEnabled = prefs.getBoolean(KEY_MIC_CAPTURE_ENABLED, false),
            showFpsCounter = prefs.getBoolean(KEY_SHOW_FPS_COUNTER, false),
            targetFps = normalizeTargetFps(prefs.getInt(KEY_TARGET_FPS, DisplaySettings.DEFAULT_FPS)),
            preferHighRefreshDisplay = prefs.getBoolean(KEY_PREFER_HIGH_REFRESH, true)
        )
    }

    fun save(settings: DisplaySettings) {
        prefs.edit()
            .putInt(KEY_PORT, settings.port.coerceIn(1024, 65535))
            .putInt(KEY_CODEC, settings.codecPreference.id)
            .putBoolean(KEY_TOUCH, settings.touchEnabled)
            .putBoolean(KEY_KEEP_SCREEN_ON, settings.keepScreenOn)
            .putInt(KEY_SCALE_MODE, settings.scaleMode.id)
            .putBoolean(KEY_LOCK_LANDSCAPE, settings.lockLandscape)
            .putBoolean(KEY_REVERSE_LANDSCAPE, settings.reverseLandscape)
            .putBoolean(KEY_UDP_ENABLED, settings.udpEnabled)
            .putBoolean(KEY_AUTO_OPEN_MONITOR, settings.autoOpenMonitor)
            .putBoolean(KEY_AUDIO_OUTPUT_ENABLED, settings.audioOutputEnabled)
            .putBoolean(KEY_WIN_VOLUME_SYNC, settings.winVolumeSyncEnabled)
            .putBoolean(KEY_MIC_CAPTURE_ENABLED, settings.micCaptureEnabled)
            .putBoolean(KEY_SHOW_FPS_COUNTER, settings.showFpsCounter)
            .putInt(KEY_TARGET_FPS, normalizeTargetFps(settings.targetFps))
            .putBoolean(KEY_PREFER_HIGH_REFRESH, settings.preferHighRefreshDisplay)
            .apply()
    }

    companion object {
        private const val PREFS_NAME = "usb_display_prefs"
        private const val KEY_PORT = "port"
        private const val KEY_CODEC = "codec_pref"
        private const val KEY_TOUCH = "touch_enabled"
        private const val KEY_KEEP_SCREEN_ON = "keep_screen_on"
        private const val KEY_SCALE_MODE = "scale_mode"
        private const val KEY_LOCK_LANDSCAPE = "lock_landscape"
        private const val KEY_REVERSE_LANDSCAPE = "reverse_landscape"
        private const val KEY_UDP_ENABLED = "udp_enabled"
        private const val KEY_AUTO_OPEN_MONITOR = "auto_open_monitor"
        private const val KEY_AUDIO_OUTPUT_ENABLED = "audio_output_enabled"
        private const val KEY_WIN_VOLUME_SYNC = "win_volume_sync"
        private const val KEY_MIC_CAPTURE_ENABLED = "mic_capture_enabled"
        private const val KEY_SHOW_FPS_COUNTER = "show_fps_counter"
        private const val KEY_TARGET_FPS = "target_fps"
        private const val KEY_PREFER_HIGH_REFRESH = "prefer_high_refresh"

        fun normalizeTargetFps(fps: Int): Int = when {
            fps >= 110 -> DisplaySettings.FPS_120
            fps >= 80 -> DisplaySettings.FPS_90
            else -> DisplaySettings.DEFAULT_FPS
        }
    }
}
