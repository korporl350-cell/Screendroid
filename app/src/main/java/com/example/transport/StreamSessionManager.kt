package com.example.transport

import android.Manifest
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.hardware.usb.UsbAccessory
import android.hardware.usb.UsbManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.view.SurfaceHolder
import com.example.audio.UsbAudioCapturer
import com.example.audio.UsbAudioPlayer
import com.example.decoder.H264HardwareDecoder
import com.example.decoder.MjpegSurfaceDecoder
import com.example.decoder.VideoDecoder
import com.example.model.CodecPreference
import com.example.model.CodecType
import com.example.model.ConnectionStage
import com.example.model.ConnectionStatus
import com.example.model.DisplayPreferences
import com.example.model.DisplaySettings
import com.example.model.ScaleMode
import com.example.model.TransportType
import com.example.protocol.DisplayProtocol
import java.util.concurrent.CopyOnWriteArraySet
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicLong

/**
 * Application-wide coordinator bridging USB transports, video decoders, telemetry,
 * and Activities without dropping the stream across Activity transitions.
 */
class StreamSessionManager private constructor(private val appContext: Context) :
    TransportController.Callbacks {

    interface Listener {
        fun onStatusChanged(status: ConnectionStatus)
        fun onStreamActivated()
        fun onStreamClosed()
    }

    private val mainHandler = Handler(Looper.getMainLooper())
    private val preferences = DisplayPreferences(appContext)
    private val listeners = CopyOnWriteArraySet<Listener>()
    private val videoFramePool = DisplayProtocol.FrameBufferPool()
    private val transportController = TransportController(this, videoFramePool)

    private val statusLock = Any()
    private val networkExecutor = Executors.newSingleThreadExecutor { runnable ->
        Thread(runnable, "UsbNetProbe").apply { isDaemon = true }
    }
    private val decoderControlExecutor = Executors.newSingleThreadExecutor { runnable ->
        Thread(runnable, "DecoderSurfaceCtrl").apply { isDaemon = true }
    }
    @Volatile
    private var settings: DisplaySettings = preferences.load()
    @Volatile
    private var status: ConnectionStatus = ConnectionStatus()

    private val decoderLock = Any()
    private var activeDecoder: VideoDecoder? = null
    private var attachedHolder: SurfaceHolder? = null
    private var activeCodec: CodecType = CodecType.NONE
    private var streamWidth: Int = 1280
    private var streamHeight: Int = 720
    private var tabletWidth: Int = run {
        val dm = appContext.resources.displayMetrics
        val w = dm.widthPixels.coerceAtLeast(800)
        val h = dm.heightPixels.coerceAtLeast(480)
        if (settings.lockLandscape) maxOf(w, h) else w
    }
    private var tabletHeight: Int = run {
        val dm = appContext.resources.displayMetrics
        val w = dm.widthPixels.coerceAtLeast(800)
        val h = dm.heightPixels.coerceAtLeast(480)
        if (settings.lockLandscape) minOf(w, h) else h
    }
    private var streamStartNs: Long = 0L

    private val audioPlayer = UsbAudioPlayer()
    private val audioCapturer = UsbAudioCapturer(
        onConfigReady = { sampleRate, channels ->
            transportController.sendPacket(
                DisplayProtocol.buildMicConfigPacket(sampleRate, channels, 16)
            )
            updateStatus {
                it.copy(
                    micStreaming = true,
                    micSampleRate = sampleRate,
                    errorMessage = null
                )
            }
        },
        onPcmCaptured = { pcm ->
            val ts = (System.currentTimeMillis() and 0xFFFF).toInt()
            transportController.sendPacket(
                DisplayProtocol.buildMicPcmPacket(pcm, ts),
                droppableIfBusy = true
            )
        },
        onError = { err ->
            updateStatus { it.copy(micStreaming = false, errorMessage = err) }
        }
    )

    // Telemetry counters
    private val framesInWindow = AtomicInteger(0)
    private val bytesInWindow = AtomicLong(0L)
    private var windowStartMs = System.currentTimeMillis()
    @Volatile
    private var lastLatencyMs = 0
    private var lastNetworkProbeMs = 0L
    @Volatile
    private var networkProbeRunning = false

    @Volatile
    private var explicitDisconnectInProgress = false

    private val reconnectGraceRunnable = Runnable {
        if (status.stage == ConnectionStage.RECONNECTING) {
            completeDisconnectCleanup(reason = null)
        }
    }

    private val statsRefreshRunnable = object : Runnable {
        override fun run() {
            refreshNetworkAndStats()
            mainHandler.postDelayed(this, 1000L)
        }
    }

    fun addListener(listener: Listener) {
        listeners.add(listener)
        listener.onStatusChanged(status)
    }

    fun removeListener(listener: Listener) {
        listeners.remove(listener)
    }

    fun getSettings(): DisplaySettings = settings

    fun getStatus(): ConnectionStatus = status

    fun updateSettings(newSettings: DisplaySettings) {
        val restartNeeded = newSettings.port != settings.port ||
            newSettings.udpEnabled != settings.udpEnabled
        val audioChanged = newSettings.audioOutputEnabled != settings.audioOutputEnabled ||
            newSettings.micCaptureEnabled != settings.micCaptureEnabled ||
            newSettings.winVolumeSyncEnabled != settings.winVolumeSyncEnabled
        val fpsChanged = newSettings.targetFps != settings.targetFps

        settings = newSettings
        preferences.save(newSettings)

        synchronized(decoderLock) {
            activeDecoder?.setScaleMode(newSettings.scaleMode)
        }
        if (!newSettings.audioOutputEnabled) {
            audioPlayer.stop()
            updateStatus { it.copy(audioSampleRate = 0, audioChannels = 0) }
        }
        syncMicCaptureState()
        if (audioChanged) {
            sendAudioControl()
        }
        if (fpsChanged) {
            sendVideoControl(newSettings.targetFps)
            updateStatus { it.copy(targetFps = newSettings.targetFps) }
        }
        if (restartNeeded) {
            startListening()
        }
    }

    fun hasMicPermission(): Boolean {
        return if (Build.VERSION.SDK_INT >= 23) {
            appContext.checkSelfPermission(Manifest.permission.RECORD_AUDIO) ==
                PackageManager.PERMISSION_GRANTED
        } else {
            true
        }
    }

    fun onMicPermissionResult(granted: Boolean) {
        if (granted) {
            updateSettings(settings.copy(micCaptureEnabled = true))
        } else {
            updateSettings(settings.copy(micCaptureEnabled = false))
            updateStatus { it.copy(errorMessage = "Permiso de micrófono denegado en Android") }
        }
    }

    fun startListening() {
        refreshNetworkInfoAsync(force = true)
        transportController.startListening(settings.port, settings.udpEnabled)
        mainHandler.removeCallbacks(statsRefreshRunnable)
        mainHandler.postDelayed(statsRefreshRunnable, 1000L)
    }

    fun stopAll() {
        explicitDisconnectInProgress = true
        try {
            cancelReconnectGrace()
            mainHandler.removeCallbacks(statsRefreshRunnable)
            audioPlayer.stop()
            audioCapturer.stop()
            releaseDecoder()
            transportController.stopAll()
            updateStatus {
                it.copy(
                    stage = ConnectionStage.IDLE,
                    transport = TransportType.NONE,
                    codec = CodecType.NONE,
                    fps = 0,
                    bitrateKbps = 0,
                    audioSampleRate = 0,
                    audioChannels = 0,
                    micStreaming = false,
                    micSampleRate = 0
                )
            }
        } finally {
            explicitDisconnectInProgress = false
        }
    }

    fun disconnectActiveStream() {
        explicitDisconnectInProgress = true
        try {
            cancelReconnectGrace()
            audioPlayer.stop()
            audioCapturer.stop()
            releaseDecoder()
            transportController.stopAll()
            updateStatus {
                it.copy(
                    stage = ConnectionStage.LISTENING,
                    transport = TransportType.NONE,
                    codec = CodecType.NONE,
                    videoWidth = 0,
                    videoHeight = 0,
                    fps = 0,
                    bitrateKbps = 0,
                    audioSampleRate = 0,
                    audioChannels = 0,
                    micStreaming = false,
                    micSampleRate = 0,
                    errorMessage = null
                )
            }
            startListening()
            notifyStreamClosed()
        } finally {
            explicitDisconnectInProgress = false
        }
    }

    private fun cancelReconnectGrace() {
        mainHandler.removeCallbacks(reconnectGraceRunnable)
    }

    fun handleAccessoryAttached(accessory: UsbAccessory) {
        val usbManager = appContext.getSystemService(Context.USB_SERVICE) as? UsbManager ?: return
        if (usbManager.hasPermission(accessory)) {
            transportController.attachUsbAccessory(usbManager, accessory)
        } else {
            val intent = Intent(ACTION_USB_PERMISSION).setPackage(appContext.packageName)
            val flags = if (Build.VERSION.SDK_INT >= 31) PendingIntent.FLAG_MUTABLE else 0
            val pendingIntent = PendingIntent.getBroadcast(appContext, 0, intent, flags)
            usbManager.requestPermission(accessory, pendingIntent)
        }
    }

    fun checkExistingAccessories() {
        val usbManager = appContext.getSystemService(Context.USB_SERVICE) as? UsbManager ?: return
        val list = usbManager.accessoryList ?: return
        if (list.isNotEmpty()) {
            handleAccessoryAttached(list[0])
        }
    }

    fun handleAccessoryDetached(accessory: UsbAccessory?) {
        transportController.detachUsbAccessory(accessory)
    }

    fun attachSurface(holder: SurfaceHolder) {
        val decoder: VideoDecoder?
        val w: Int
        val h: Int
        synchronized(decoderLock) {
            attachedHolder = holder
            decoder = activeDecoder
            w = streamWidth
            h = streamHeight
        }
        if (decoder is H264HardwareDecoder) {
            // Avoid blocking UI main thread / SurfaceSyncGroup on synchronous MediaCodec.configure()
            decoderControlExecutor.execute {
                decoder.attachSurface(holder, w, h)
            }
        } else {
            decoder?.attachSurface(holder, w, h)
        }
    }

    fun detachSurface(holder: SurfaceHolder) {
        synchronized(decoderLock) {
            if (attachedHolder === holder) {
                attachedHolder = null
            }
        }
    }

    fun setTabletScreenSize(width: Int, height: Int) {
        if (width <= 0 || height <= 0) return
        val changed = (width != tabletWidth || height != tabletHeight)
        tabletWidth = width
        tabletHeight = height
        if (changed) {
            sendDisplayInfo()
        }
    }

    private fun sendDisplayInfo() {
        if (tabletWidth > 0 && tabletHeight > 0) {
            transportController.sendPacket(
                DisplayProtocol.buildDisplayInfoPacket(tabletWidth, tabletHeight)
            )
        }
    }

    private fun sendAudioControl() {
        val effectiveMic = settings.micCaptureEnabled && hasMicPermission()
        transportController.sendPacket(
            DisplayProtocol.buildAudioCtrlPacket(
                speakerEnabled = settings.audioOutputEnabled,
                micEnabled = effectiveMic,
                winVolumeSyncEnabled = settings.winVolumeSyncEnabled
            )
        )
    }

    private fun sendVideoControl(targetFps: Int) {
        transportController.sendPacket(
            DisplayProtocol.buildVideoCtrlPacket(
                targetFps = targetFps,
                highFpsPreset = targetFps > DisplaySettings.DEFAULT_FPS
            )
        )
    }

    private fun syncMicCaptureState() {
        val currentStage = status.stage
        val connected = currentStage == ConnectionStage.HANDSHAKING ||
            currentStage == ConnectionStage.STREAMING
        if (connected && settings.micCaptureEnabled && hasMicPermission()) {
            if (!audioCapturer.isRunning()) {
                audioCapturer.start()
            }
        } else {
            if (audioCapturer.isRunning()) {
                audioCapturer.stop()
                updateStatus { it.copy(micStreaming = false, micSampleRate = 0) }
            }
        }
    }

    fun sendTouchEvent(action: Byte, pointerId: Int, xNorm: Float, yNorm: Float, extra: Int = 0) {
        if (!settings.touchEnabled) return
        val ts = (System.currentTimeMillis() and 0xFFFF).toInt()
        val packet = DisplayProtocol.buildTouchPacket(
            action = action,
            pointerId = pointerId,
            xNorm = xNorm,
            yNorm = yNorm,
            extra = extra,
            timestampLo16 = ts
        )
        val droppable = action == DisplayProtocol.TOUCH_MOVE
        transportController.sendPacket(packet, droppableIfBusy = droppable)
    }

    // --- TransportController.Callbacks ---

    override fun onListeningStarted(port: Int) {
        if (status.stage == ConnectionStage.RECONNECTING) {
            // Keep the frozen frame and decoder alive during the reconnect grace window
            return
        }
        updateStatus {
            it.copy(
                stage = ConnectionStage.LISTENING,
                transport = TransportType.NONE,
                codec = CodecType.NONE,
                videoWidth = 0,
                videoHeight = 0,
                fps = 0,
                bitrateKbps = 0,
                audioSampleRate = 0,
                audioChannels = 0,
                micStreaming = false,
                micSampleRate = 0,
                errorMessage = null
            )
        }
    }

    override fun onClientConnected(transport: TransportType, details: String?) {
        cancelReconnectGrace()
        streamStartNs = System.nanoTime()
        updateStatus {
            it.copy(
                stage = ConnectionStage.HANDSHAKING,
                transport = transport,
                aoaAccessoryName = if (transport == TransportType.USB_AOA) details else it.aoaAccessoryName,
                errorMessage = null
            )
        }
        sendDisplayInfo()
        sendAudioControl()
        if (settings.targetFps > DisplaySettings.DEFAULT_FPS) {
            sendVideoControl(settings.targetFps)
        }
        syncMicCaptureState()
    }

    override fun onPacketReceived(packet: DisplayProtocol.Packet, transport: TransportType) {
        bytesInWindow.addAndGet((DisplayProtocol.HEADER_SIZE + packet.length).toLong())
        val nowMs = System.currentTimeMillis()
        val nowLo16 = (nowMs and 0xFFFF).toInt()
        val rawDelta = (nowLo16 - packet.timestampLo16) and 0xFFFF
        if (rawDelta in 0..2000) {
            lastLatencyMs = if (lastLatencyMs == 0) rawDelta else ((lastLatencyMs * 3 + rawDelta) / 4)
        }

        when (packet.type) {
            DisplayProtocol.TYPE_PING -> {
                transportController.sendPacket(DisplayProtocol.buildPongPacket(packet.timestampLo16))
            }
            DisplayProtocol.TYPE_CONFIG -> {
                cancelReconnectGrace()
                val cfg = DisplayProtocol.parseConfig(packet.payload, packet.length) ?: return
                val effectiveCodec = resolveCodec(cfg.codec)
                val forceFlush = (packet.flags and DisplayProtocol.FLAG_FLUSH_DECODER) != 0
                configureDecoder(effectiveCodec, cfg.width, cfg.height, cfg.targetFps, forceFlush = forceFlush)
                updateStatus {
                    it.copy(
                        stage = ConnectionStage.STREAMING,
                        transport = transport,
                        codec = effectiveCodec,
                        videoWidth = cfg.width,
                        videoHeight = cfg.height,
                        targetFps = cfg.targetFps,
                        latencyMs = lastLatencyMs,
                        errorMessage = null
                    )
                }
                notifyStreamActivated()
            }
            DisplayProtocol.TYPE_H264_NAL -> {
                if (activeCodec != CodecType.H264 || status.stage != ConnectionStage.STREAMING) {
                    cancelReconnectGrace()
                    configureDecoder(CodecType.H264, streamWidth, streamHeight)
                    updateStatus {
                        it.copy(
                            stage = ConnectionStage.STREAMING,
                            transport = transport,
                            codec = CodecType.H264,
                            videoWidth = streamWidth,
                            videoHeight = streamHeight,
                            errorMessage = null
                        )
                    }
                    notifyStreamActivated()
                }
                val ptsUs = (System.nanoTime() - streamStartNs) / 1000L
                val dec = synchronized(decoderLock) { activeDecoder }
                dec?.decodeFrame(packet.payload, packet.length, packet.flags, ptsUs)
            }
            DisplayProtocol.TYPE_MJPEG_FRAME -> {
                if (activeCodec != CodecType.MJPEG || status.stage != ConnectionStage.STREAMING) {
                    cancelReconnectGrace()
                    configureDecoder(CodecType.MJPEG, streamWidth, streamHeight)
                    updateStatus {
                        it.copy(
                            stage = ConnectionStage.STREAMING,
                            transport = transport,
                            codec = CodecType.MJPEG,
                            videoWidth = streamWidth,
                            videoHeight = streamHeight,
                            errorMessage = null
                        )
                    }
                    notifyStreamActivated()
                }
                val ptsUs = (System.nanoTime() - streamStartNs) / 1000L
                val dec = synchronized(decoderLock) { activeDecoder }
                val dispatched = if (dec is MjpegSurfaceDecoder) {
                    dec.decodeFrame(packet.payload, packet.length, packet.flags, ptsUs)
                    true
                } else {
                    false
                }
                if (!dispatched && transport != TransportType.USB_UDP) {
                    videoFramePool.recycle(packet.payload)
                }
            }
            DisplayProtocol.TYPE_AUDIO_CONFIG -> {
                if (!settings.audioOutputEnabled) return
                val audioCfg = DisplayProtocol.parseAudioConfig(packet.payload, packet.length) ?: return
                val ok = audioPlayer.configure(audioCfg.sampleRate, audioCfg.channels)
                if (ok) {
                    updateStatus {
                        it.copy(
                            audioSampleRate = audioCfg.sampleRate,
                            audioChannels = audioCfg.channels
                        )
                    }
                } else {
                    updateStatus {
                        it.copy(
                            audioSampleRate = 0,
                            audioChannels = 0,
                            errorMessage = "AudioTrack no soportado (${audioCfg.sampleRate}Hz)"
                        )
                    }
                }
            }
            DisplayProtocol.TYPE_AUDIO_PCM -> {
                if (!settings.audioOutputEnabled) return
                if (status.audioSampleRate == 0) {
                    if (audioPlayer.configure(44100, 2)) {
                        updateStatus { it.copy(audioSampleRate = 44100, audioChannels = 2) }
                    } else {
                        return
                    }
                }
                audioPlayer.enqueuePcm(packet.payload, packet.length)
            }
        }
    }

    override fun onClientDisconnected(transport: TransportType, reason: String?) {
        if (explicitDisconnectInProgress) return
        val currentStage = status.stage
        if (currentStage == ConnectionStage.RECONNECTING) {
            // Grace window already running; do not tear down the frozen frame or reset deadline
            return
        }
        val wasStreaming = currentStage == ConnectionStage.STREAMING ||
            (status.transport == transport && activeCodec != CodecType.NONE)
        if (wasStreaming) {
            // Stop audio/mic immediately, keep video decoder + surface + last frame intact for 8s
            audioPlayer.stop()
            audioCapturer.stop()
            updateStatus {
                it.copy(
                    stage = ConnectionStage.RECONNECTING,
                    fps = 0,
                    bitrateKbps = 0,
                    audioSampleRate = 0,
                    audioChannels = 0,
                    micStreaming = false,
                    micSampleRate = 0,
                    errorMessage = null
                )
            }
            cancelReconnectGrace()
            mainHandler.postDelayed(reconnectGraceRunnable, RECONNECT_GRACE_MS)
        } else if (status.transport == transport) {
            completeDisconnectCleanup(reason)
        }
    }

    private fun completeDisconnectCleanup(reason: String?) {
        cancelReconnectGrace()
        audioPlayer.stop()
        audioCapturer.stop()
        releaseDecoder()
        updateStatus {
            it.copy(
                stage = ConnectionStage.LISTENING,
                transport = TransportType.NONE,
                codec = CodecType.NONE,
                videoWidth = 0,
                videoHeight = 0,
                fps = 0,
                bitrateKbps = 0,
                audioSampleRate = 0,
                audioChannels = 0,
                micStreaming = false,
                micSampleRate = 0,
                errorMessage = reason
            )
        }
        notifyStreamClosed()
    }

    override fun onTransportError(message: String) {
        updateStatus {
            it.copy(
                stage = ConnectionStage.ERROR,
                errorMessage = message
            )
        }
    }

    private fun resolveCodec(incoming: CodecType): CodecType {
        return when (settings.codecPreference) {
            CodecPreference.AUTO -> incoming
            CodecPreference.H264_ONLY -> CodecType.H264
            CodecPreference.MJPEG_ONLY -> CodecType.MJPEG
        }
    }

    private fun configureDecoder(
        codec: CodecType,
        width: Int,
        height: Int,
        targetFps: Int = settings.targetFps,
        forceFlush: Boolean = false
    ) {
        synchronized(decoderLock) {
            val sizeChanged = (width != streamWidth || height != streamHeight)
            val codecChanged = (codec != activeCodec)
            if (!sizeChanged && !codecChanged && activeDecoder != null) {
                if (forceFlush) {
                    activeDecoder?.flush()
                }
                return
            }

            activeDecoder?.release()
            streamWidth = width
            streamHeight = height
            activeCodec = codec

            val decoder: VideoDecoder = when (codec) {
                CodecType.H264 -> H264HardwareDecoder(
                    onFrameRendered = { framesInWindow.incrementAndGet() },
                    onError = { err ->
                        updateStatus { it.copy(errorMessage = err) }
                    },
                    targetFps = targetFps
                )
                CodecType.MJPEG, CodecType.NONE -> MjpegSurfaceDecoder(
                    onFrameRendered = { framesInWindow.incrementAndGet() },
                    framePool = videoFramePool
                ).apply {
                    setScaleMode(settings.scaleMode)
                }
            }

            activeDecoder = decoder
            val holder = attachedHolder
            if (holder != null) {
                decoder.attachSurface(holder, streamWidth, streamHeight)
            }
        }
    }

    private fun releaseDecoder() {
        synchronized(decoderLock) {
            activeDecoder?.release()
            activeDecoder = null
            activeCodec = CodecType.NONE
        }
        videoFramePool.clear()
    }

    private fun refreshNetworkAndStats() {
        val now = System.currentTimeMillis()
        val elapsedMs = (now - windowStartMs).coerceAtLeast(1L)
        val frameCount = framesInWindow.getAndSet(0)
        val byteCount = bytesInWindow.getAndSet(0L)
        val fps = ((frameCount * 1000L) / elapsedMs).toInt()
        val kbps = (((byteCount * 8L) / elapsedMs)).toInt()
        windowStartMs = now

        updateStatus {
            it.copy(
                fps = fps,
                bitrateKbps = kbps,
                latencyMs = lastLatencyMs
            )
        }

        val probeIntervalMs = if (
            status.stage == ConnectionStage.STREAMING ||
            status.stage == ConnectionStage.RECONNECTING
        ) 3000L else 1500L
        if (now - lastNetworkProbeMs >= probeIntervalMs) {
            refreshNetworkInfoAsync(force = false)
        }
    }

    private fun refreshNetworkInfoAsync(force: Boolean) {
        if (networkProbeRunning && !force) return
        networkProbeRunning = true
        lastNetworkProbeMs = System.currentTimeMillis()
        networkExecutor.execute {
            try {
                val ifaces = UsbNetworkHelper.findActiveIpv4Interfaces()
                val usbIps = ifaces.map { iface ->
                    if (iface.isUsbLike) "[USB] ${iface.ipAddress} (${iface.interfaceName})"
                    else "${iface.ipAddress} (${iface.interfaceName})"
                }
                val usbPlugged = UsbNetworkHelper.isUsbPowerConnected(appContext)
                updateStatus {
                    it.copy(
                        usbIpAddresses = usbIps,
                        usbCablePlugged = usbPlugged
                    )
                }
            } finally {
                networkProbeRunning = false
            }
        }
    }

    private inline fun updateStatus(transform: (ConnectionStatus) -> ConnectionStatus) {
        val newStatus = synchronized(statusLock) {
            val updated = transform(status)
            status = updated
            updated
        }
        mainHandler.post {
            for (listener in listeners) {
                listener.onStatusChanged(newStatus)
            }
        }
    }

    private fun notifyStreamActivated() {
        mainHandler.post {
            for (listener in listeners) {
                listener.onStreamActivated()
            }
        }
    }

    private fun notifyStreamClosed() {
        mainHandler.post {
            for (listener in listeners) {
                listener.onStreamClosed()
            }
        }
    }

    companion object {
        const val ACTION_USB_PERMISSION = "com.aistudio.usbdisplay.qkmvxr.USB_PERMISSION"
        const val RECONNECT_GRACE_MS = 8000L

        @Volatile
        private var instance: StreamSessionManager? = null

        fun getInstance(context: Context): StreamSessionManager {
            return instance ?: synchronized(this) {
                instance ?: StreamSessionManager(context.applicationContext).also { instance = it }
            }
        }
    }
}
