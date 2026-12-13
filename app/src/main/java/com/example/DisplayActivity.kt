package com.example

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.ActivityInfo
import android.content.pm.PackageManager
import android.graphics.PixelFormat
import android.media.AudioManager
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.Gravity
import android.view.MotionEvent
import android.view.SurfaceHolder
import android.view.SurfaceView
import android.view.View
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.view.WindowManager
import android.widget.Button
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import com.example.model.CodecType
import com.example.model.ConnectionStage
import com.example.model.ConnectionStatus
import com.example.model.ScaleMode
import com.example.protocol.DisplayProtocol
import com.example.transport.StreamSessionManager

class DisplayActivity : Activity(), SurfaceHolder.Callback, StreamSessionManager.Listener {

    private lateinit var sessionManager: StreamSessionManager
    private lateinit var displayRoot: FrameLayout
    private lateinit var videoSurface: SurfaceView
    private lateinit var panelStandby: LinearLayout
    private lateinit var tvFpsOverlay: TextView
    private lateinit var tvReconnectOverlay: TextView
    private lateinit var btnOsdToggle: Button
    private lateinit var panelOsd: ScrollView
    private lateinit var tvOsdTelemetry: TextView
    private lateinit var btnOsdAudio: Button
    private lateinit var btnOsdWinVol: Button
    private lateinit var btnOsdMic: Button
    private lateinit var btnOsdTouch: Button
    private lateinit var btnOsdScale: Button
    private lateinit var btnOsdFps: Button

    private val handler = Handler(Looper.getMainLooper())
    private var lastVideoWidth = 0
    private var lastVideoHeight = 0
    private var lastScaleMode = ScaleMode.FIT
    private var lastCodec = CodecType.NONE
    private var lastSurfaceFormat = PixelFormat.UNKNOWN
    private var lastBufferWidth = 0
    private var lastBufferHeight = 0
    private var lastBufferFromLayout = false
    private var lastAppliedTargetFps = 0
    private var lastAppliedPreferHighRefresh = false
    private var lastTwoFingerY = 0f

    private val autoHideOsdRunnable = Runnable {
        hideOsdMenu(animate = true)
    }

    private val surfaceLayoutRunnable = Runnable {
        if (!isFinishing) {
            updateSurfaceLayoutSize()
        }
    }

    private val surfaceFrameRateRunnable = Runnable {
        if (!isFinishing && ::videoSurface.isInitialized && videoSurface.visibility == View.VISIBLE) {
            val s = sessionManager.getSettings()
            val target = maxOf(s.targetFps, sessionManager.getStatus().targetFps)
            HighRefreshHelper.applySurfaceFrameRate(
                videoSurface.holder.surface,
                target.coerceIn(30, 240),
                s.preferHighRefreshDisplay
            )
        }
    }

    private var initialWindowSetupDone = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        volumeControlStream = AudioManager.STREAM_MUSIC
        sessionManager = StreamSessionManager.getInstance(this)
        val settings = sessionManager.getSettings()

        applyRequestedOrientation()
        if (settings.keepScreenOn) {
            window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        }
        if (Build.VERSION.SDK_INT >= 28) {
            window.attributes = window.attributes.apply {
                layoutInDisplayCutoutMode =
                    WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES
            }
        }
        if (Build.VERSION.SDK_INT >= 30) {
            @Suppress("DEPRECATION")
            window.setDecorFitsSystemWindows(false)
        }

        setContentView(R.layout.activity_display)
        bindViews()
        wireSurfaceTouch()
        wireOsdControls()
        applyImmersiveMode()
        applyHighRefreshHint(settings.targetFps, settings.preferHighRefreshDisplay)
        initialWindowSetupDone = true
    }

    override fun onResume() {
        super.onResume()
        val s = sessionManager.getSettings()
        applyRequestedOrientation()
        if (initialWindowSetupDone) {
            initialWindowSetupDone = false
        } else {
            applyHighRefreshHint(maxOf(s.targetFps, sessionManager.getStatus().targetFps), s.preferHighRefreshDisplay)
            applyImmersiveMode()
        }
        sessionManager.startListening()
        sessionManager.checkExistingAccessories()
        sessionManager.addListener(this)
    }

    override fun onPause() {
        super.onPause()
        handler.removeCallbacks(autoHideOsdRunnable)
        handler.removeCallbacks(surfaceLayoutRunnable)
        handler.removeCallbacks(surfaceFrameRateRunnable)
        sessionManager.removeListener(this)
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (hasFocus) {
            applyImmersiveMode()
        }
    }

    private fun applyRequestedOrientation() {
        val settings = sessionManager.getSettings()
        val target = when {
            !settings.lockLandscape -> ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
            settings.reverseLandscape -> ActivityInfo.SCREEN_ORIENTATION_REVERSE_LANDSCAPE
            else -> ActivityInfo.SCREEN_ORIENTATION_LANDSCAPE
        }
        if (requestedOrientation != target) {
            requestedOrientation = target
        }
    }

    private fun bindViews() {
        displayRoot = findViewById(R.id.display_root)
        videoSurface = findViewById(R.id.video_surface)
        panelStandby = findViewById(R.id.panel_standby)
        tvFpsOverlay = findViewById(R.id.tv_fps_overlay)
        tvReconnectOverlay = findViewById(R.id.tv_reconnect_overlay)
        btnOsdToggle = findViewById(R.id.btn_osd_toggle)
        panelOsd = findViewById(R.id.panel_osd)
        tvOsdTelemetry = findViewById(R.id.tv_osd_telemetry)
        btnOsdAudio = findViewById(R.id.btn_osd_toggle_audio)
        btnOsdWinVol = findViewById(R.id.btn_osd_toggle_win_vol)
        btnOsdMic = findViewById(R.id.btn_osd_toggle_mic)
        btnOsdTouch = findViewById(R.id.btn_osd_toggle_touch)
        btnOsdScale = findViewById(R.id.btn_osd_toggle_scale)
        btnOsdFps = findViewById(R.id.btn_osd_toggle_fps)

        videoSurface.holder.addCallback(this)
        displayRoot.addOnLayoutChangeListener { _, left, top, right, bottom, oldLeft, oldTop, oldRight, oldBottom ->
            val newW = right - left
            val newH = bottom - top
            val oldW = oldRight - oldLeft
            val oldH = oldBottom - oldTop
            if (newW > 0 && newH > 0 && (newW != oldW || newH != oldH)) {
                sessionManager.setTabletScreenSize(newW, newH)
                if (videoSurface.visibility == View.VISIBLE) {
                    scheduleSurfaceLayoutUpdate()
                }
            }
        }
    }

    private fun scheduleSurfaceLayoutUpdate() {
        handler.removeCallbacks(surfaceLayoutRunnable)
        handler.post(surfaceLayoutRunnable)
    }

    private fun scheduleSurfaceFrameRateUpdate() {
        handler.removeCallbacks(surfaceFrameRateRunnable)
        handler.post(surfaceFrameRateRunnable)
    }

    private var suppressTouchUntilLift = false

    private fun wireSurfaceTouch() {
        videoSurface.setOnTouchListener { v, event ->
            if (panelOsd.visibility == View.VISIBLE && event.actionMasked == MotionEvent.ACTION_DOWN) {
                hideOsdMenu(animate = true)
                suppressTouchUntilLift = true
                return@setOnTouchListener true
            }
            val settings = sessionManager.getSettings()
            if (!settings.touchEnabled) return@setOnTouchListener false
            val status = sessionManager.getStatus()
            val mapped = com.example.decoder.MjpegSurfaceDecoder.mapTouchToVideoNormalized(
                touchX = event.x,
                touchY = event.y,
                viewW = v.width.coerceAtLeast(1).toFloat(),
                viewH = v.height.coerceAtLeast(1).toFloat(),
                videoW = status.videoWidth,
                videoH = status.videoHeight,
                mode = settings.scaleMode
            )
            val xNorm = mapped[0]
            val yNorm = mapped[1]

            when (event.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    suppressTouchUntilLift = false
                    sessionManager.sendTouchEvent(
                        DisplayProtocol.TOUCH_DOWN,
                        event.getPointerId(0),
                        xNorm,
                        yNorm
                    )
                }
                MotionEvent.ACTION_POINTER_DOWN -> {
                    if (event.pointerCount == 2) {
                        suppressTouchUntilLift = true
                        lastTwoFingerY = (event.getY(0) + event.getY(1)) * 0.5f
                        sessionManager.sendTouchEvent(
                            DisplayProtocol.TOUCH_UP,
                            event.getPointerId(0),
                            xNorm,
                            yNorm
                        )
                        sessionManager.sendTouchEvent(
                            DisplayProtocol.TOUCH_RIGHT_CLICK,
                            event.getPointerId(1),
                            xNorm,
                            yNorm
                        )
                    }
                }
                MotionEvent.ACTION_MOVE -> {
                    if (event.pointerCount >= 2) {
                        val avgY = (event.getY(0) + event.getY(1)) * 0.5f
                        val dy = (avgY - lastTwoFingerY).toInt()
                        if (kotlin.math.abs(dy) >= 12) {
                            lastTwoFingerY = avgY
                            sessionManager.sendTouchEvent(
                                DisplayProtocol.TOUCH_SCROLL,
                                0,
                                xNorm,
                                yNorm,
                                extra = dy
                            )
                        }
                    } else if (!suppressTouchUntilLift) {
                        sessionManager.sendTouchEvent(
                            DisplayProtocol.TOUCH_MOVE,
                            event.getPointerId(0),
                            xNorm,
                            yNorm
                        )
                    }
                }
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                    if (!suppressTouchUntilLift) {
                        sessionManager.sendTouchEvent(
                            DisplayProtocol.TOUCH_UP,
                            event.getPointerId(0),
                            xNorm,
                            yNorm
                        )
                    }
                    suppressTouchUntilLift = false
                }
            }
            true
        }
    }

    private fun wireOsdControls() {
        updateOsdButtons()
        btnOsdToggle.alpha = OSD_TAB_IDLE_ALPHA

        btnOsdToggle.setOnClickListener {
            showOsdMenu()
        }

        findViewById<Button>(R.id.btn_osd_close).setOnClickListener {
            hideOsdMenu(animate = true)
        }

        btnOsdAudio.setOnClickListener {
            val s = sessionManager.getSettings()
            sessionManager.updateSettings(s.copy(audioOutputEnabled = !s.audioOutputEnabled))
            updateOsdButtons()
            resetOsdAutoHide()
        }

        btnOsdWinVol.setOnClickListener {
            val s = sessionManager.getSettings()
            sessionManager.updateSettings(s.copy(winVolumeSyncEnabled = !s.winVolumeSyncEnabled))
            updateOsdButtons()
            resetOsdAutoHide()
        }

        btnOsdMic.setOnClickListener {
            val s = sessionManager.getSettings()
            val wantMic = !s.micCaptureEnabled
            if (wantMic && !sessionManager.hasMicPermission() && Build.VERSION.SDK_INT >= 23) {
                requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), REQ_RECORD_AUDIO)
            } else {
                sessionManager.updateSettings(s.copy(micCaptureEnabled = wantMic))
                updateOsdButtons()
            }
            resetOsdAutoHide()
        }

        btnOsdTouch.setOnClickListener {
            val s = sessionManager.getSettings()
            sessionManager.updateSettings(s.copy(touchEnabled = !s.touchEnabled))
            updateOsdButtons()
            resetOsdAutoHide()
        }

        btnOsdScale.setOnClickListener {
            val s = sessionManager.getSettings()
            val next = s.scaleMode.next()
            sessionManager.updateSettings(s.copy(scaleMode = next))
            updateOsdButtons()
            scheduleSurfaceLayoutUpdate()
            resetOsdAutoHide()
        }

        btnOsdFps.setOnClickListener {
            val s = sessionManager.getSettings()
            sessionManager.updateSettings(s.copy(showFpsCounter = !s.showFpsCounter))
            updateOsdButtons()
            updateFpsOverlay(sessionManager.getStatus())
            resetOsdAutoHide()
        }

        findViewById<Button>(R.id.btn_osd_settings).setOnClickListener {
            hideOsdMenu(animate = false)
            val intent = Intent(this, MainActivity::class.java).apply {
                putExtra(MainActivity.EXTRA_STAY_IN_SETTINGS, true)
                addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
            }
            startActivity(intent)
        }

        findViewById<Button>(R.id.btn_osd_disconnect).setOnClickListener {
            hideOsdMenu(animate = false)
            sessionManager.disconnectActiveStream()
            val intent = Intent(this, MainActivity::class.java).apply {
                putExtra(MainActivity.EXTRA_STAY_IN_SETTINGS, true)
                addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
            }
            startActivity(intent)
            finish()
        }
    }

    private fun showOsdMenu() {
        updateOsdButtons()
        btnOsdToggle.animate().cancel()
        btnOsdToggle.visibility = View.GONE

        panelOsd.animate().cancel()
        panelOsd.visibility = View.VISIBLE
        panelOsd.alpha = 0f
        panelOsd.translationX = 48f
        panelOsd.animate()
            .translationX(0f)
            .alpha(1f)
            .setDuration(180L)
            .start()
        resetOsdAutoHide()
    }

    private fun hideOsdMenu(animate: Boolean) {
        handler.removeCallbacks(autoHideOsdRunnable)
        panelOsd.animate().cancel()
        if (!animate || panelOsd.visibility != View.VISIBLE) {
            panelOsd.visibility = View.GONE
            panelOsd.alpha = 1f
            panelOsd.translationX = 0f
            showOsdEdgeTab(animate = false)
            return
        }
        panelOsd.animate()
            .translationX(48f)
            .alpha(0f)
            .setDuration(160L)
            .withEndAction {
                panelOsd.visibility = View.GONE
                panelOsd.alpha = 1f
                panelOsd.translationX = 0f
                showOsdEdgeTab(animate = true)
            }
            .start()
    }

    private fun showOsdEdgeTab(animate: Boolean) {
        btnOsdToggle.animate().cancel()
        btnOsdToggle.visibility = View.VISIBLE
        if (animate) {
            btnOsdToggle.alpha = 0f
            btnOsdToggle.animate()
                .alpha(OSD_TAB_IDLE_ALPHA)
                .setDuration(150L)
                .start()
        } else {
            btnOsdToggle.alpha = OSD_TAB_IDLE_ALPHA
        }
    }

    @Deprecated("Deprecated in Java")
    override fun onBackPressed() {
        if (panelOsd.visibility == View.VISIBLE) {
            hideOsdMenu(animate = true)
            return
        }
        @Suppress("DEPRECATION")
        super.onBackPressed()
    }

    private fun updateOsdButtons() {
        val s = sessionManager.getSettings()
        btnOsdAudio.text = if (s.audioOutputEnabled) "Audio PC: ON" else "Audio PC: OFF"
        btnOsdWinVol.text = if (s.winVolumeSyncEnabled) "Vol. Windows: Sync" else "Vol. Windows: Fijo"
        btnOsdMic.text = if (s.micCaptureEnabled) "Micrófono: ON" else "Micrófono: OFF"
        btnOsdTouch.text = if (s.touchEnabled) "Control táctil: ON" else "Control táctil: OFF"
        btnOsdScale.text = "Escala: ${s.scaleMode.shortLabel}"
        btnOsdFps.text = if (s.showFpsCounter) "Contador FPS: ON" else "Contador FPS: OFF"
    }

    @Suppress("DEPRECATION")
    private fun updateFpsOverlay(status: ConnectionStatus) {
        val show = sessionManager.getSettings().showFpsCounter &&
            (status.stage == ConnectionStage.STREAMING || status.codec != CodecType.NONE)
        if (!show) {
            if (tvFpsOverlay.visibility != View.GONE) {
                tvFpsOverlay.visibility = View.GONE
            }
            return
        }
        if (tvFpsOverlay.visibility != View.VISIBLE) {
            tvFpsOverlay.visibility = View.VISIBLE
        }
        val fps = status.fps
        val target = status.targetFps.coerceAtLeast(30)
        val latencyTxt = if (status.latencyMs > 0) " · ${status.latencyMs} ms" else ""
        val targetSuffix = if (target > 60) "/$target" else ""
        tvFpsOverlay.text = "${fps}${targetSuffix} FPS$latencyTxt"
        val colorRes = when {
            fps >= (target * 0.75f).toInt() -> R.color.status_green
            fps >= (target * 0.42f).toInt() -> R.color.accent_cyan
            else -> R.color.status_amber
        }
        tvFpsOverlay.setTextColor(resources.getColor(colorRes))
    }

    private fun applyHighRefreshHint(targetFps: Int, preferHighRefresh: Boolean, forceSurface: Boolean = false) {
        val clamped = targetFps.coerceIn(30, 240)
        if (clamped != lastAppliedTargetFps || preferHighRefresh != lastAppliedPreferHighRefresh) {
            lastAppliedTargetFps = clamped
            lastAppliedPreferHighRefresh = preferHighRefresh
            HighRefreshHelper.applyWindowRefreshRate(this, window, clamped, preferHighRefresh)
            if (::videoSurface.isInitialized) {
                HighRefreshHelper.applySurfaceFrameRate(videoSurface.holder.surface, clamped, preferHighRefresh)
            }
        } else if (forceSurface && ::videoSurface.isInitialized) {
            HighRefreshHelper.applySurfaceFrameRate(videoSurface.holder.surface, clamped, preferHighRefresh)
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
            updateOsdButtons()
            if (!granted) {
                Toast.makeText(this, "Permiso de micrófono denegado", Toast.LENGTH_SHORT).show()
            }
        }
    }

    private fun resetOsdAutoHide() {
        handler.removeCallbacks(autoHideOsdRunnable)
        handler.postDelayed(autoHideOsdRunnable, AUTO_HIDE_OSD_DELAY_MS)
    }

    @Suppress("DEPRECATION")
    private fun applyImmersiveMode() {
        if (Build.VERSION.SDK_INT >= 30) {
            val controller = window.insetsController
            if (controller != null) {
                controller.hide(WindowInsets.Type.systemBars())
                controller.systemBarsBehavior =
                    WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
                return
            }
        }
        var flags = View.SYSTEM_UI_FLAG_LOW_PROFILE or
            View.SYSTEM_UI_FLAG_FULLSCREEN or
            View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
        if (Build.VERSION.SDK_INT >= 19) {
            flags = flags or View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
        }
        window.decorView.systemUiVisibility = flags
    }

    private fun updateSurfaceLayoutSize() {
        if (videoSurface.visibility != View.VISIBLE) return
        val rootW = displayRoot.width
        val rootH = displayRoot.height
        if (rootW <= 0 || rootH <= 0) return

        val settings = sessionManager.getSettings()
        val status = sessionManager.getStatus()

        if (status.videoWidth <= 0 || status.videoHeight <= 0) {
            val lp = videoSurface.layoutParams as FrameLayout.LayoutParams
            if (lp.width != FrameLayout.LayoutParams.MATCH_PARENT ||
                lp.height != FrameLayout.LayoutParams.MATCH_PARENT
            ) {
                lp.width = FrameLayout.LayoutParams.MATCH_PARENT
                lp.height = FrameLayout.LayoutParams.MATCH_PARENT
                lp.gravity = Gravity.CENTER
                videoSurface.layoutParams = lp
            }
            return
        }

        val desiredFormat = if (status.codec == CodecType.MJPEG) {
            PixelFormat.RGB_565
        } else {
            PixelFormat.OPAQUE
        }
        if (desiredFormat != lastSurfaceFormat) {
            lastSurfaceFormat = desiredFormat
            videoSurface.holder.setFormat(desiredFormat)
        }

        val useLayoutBuffer = (settings.scaleMode == ScaleMode.FILL && status.codec == CodecType.MJPEG)
        if (useLayoutBuffer) {
            if (!lastBufferFromLayout) {
                lastBufferFromLayout = true
                lastBufferWidth = 0
                lastBufferHeight = 0
                videoSurface.holder.setSizeFromLayout()
            }
        } else {
            if (lastBufferFromLayout || lastBufferWidth != status.videoWidth || lastBufferHeight != status.videoHeight) {
                lastBufferFromLayout = false
                lastBufferWidth = status.videoWidth
                lastBufferHeight = status.videoHeight
                // Match backing buffer to stream resolution so SurfaceFlinger scales on GPU with 0% CPU cost
                videoSurface.holder.setFixedSize(status.videoWidth, status.videoHeight)
            }
        }

        val targetW: Int
        val targetH: Int
        when (settings.scaleMode) {
            ScaleMode.STRETCH, ScaleMode.FILL -> {
                // Keep SurfaceView strictly MATCH_PARENT (never overflow FrameLayout on legacy API 16+).
                // STRETCH: GPU SurfaceFlinger stretches videoW x videoH edge-to-edge with zero cropping.
                // FILL: H.264 crops via MediaCodec VIDEO_SCALING_MODE; MJPEG crops via MjpegSurfaceDecoder.
                targetW = FrameLayout.LayoutParams.MATCH_PARENT
                targetH = FrameLayout.LayoutParams.MATCH_PARENT
            }
            ScaleMode.FIT -> {
                // Proportional fit: shows entire desktop with zero cropping
                val videoAspect = status.videoWidth.toFloat() / status.videoHeight.toFloat()
                val rootAspect = rootW.toFloat() / rootH.toFloat()
                if (videoAspect > rootAspect) {
                    targetW = rootW
                    targetH = (rootW / videoAspect).toInt().coerceAtLeast(1)
                } else {
                    targetH = rootH
                    targetW = (rootH * videoAspect).toInt().coerceAtLeast(1)
                }
            }
        }

        val lp = videoSurface.layoutParams as FrameLayout.LayoutParams
        if (lp.width != targetW || lp.height != targetH) {
            lp.width = targetW
            lp.height = targetH
            lp.gravity = Gravity.CENTER
            videoSurface.layoutParams = lp
            videoSurface.requestLayout()
        }
    }

    // --- SurfaceHolder.Callback ---

    override fun surfaceCreated(holder: SurfaceHolder) {
        // Attach surface without blocking or mutating SurfaceHolder synchronously mid-SurfaceSyncGroup
        sessionManager.attachSurface(holder)
        scheduleSurfaceLayoutUpdate()
        scheduleSurfaceFrameRateUpdate()
    }

    override fun surfaceChanged(holder: SurfaceHolder, format: Int, width: Int, height: Int) {
        sessionManager.attachSurface(holder)
        scheduleSurfaceFrameRateUpdate()
    }

    override fun surfaceDestroyed(holder: SurfaceHolder) {
        handler.removeCallbacks(surfaceLayoutRunnable)
        handler.removeCallbacks(surfaceFrameRateRunnable)
        sessionManager.detachSurface(holder)
    }

    // --- StreamSessionManager.Listener ---

    override fun onStatusChanged(status: ConnectionStatus) {
        val reconnecting = status.stage == ConnectionStage.RECONNECTING
        val streamingActive = status.stage == ConnectionStage.STREAMING ||
            reconnecting ||
            status.codec != CodecType.NONE
        panelStandby.visibility = if (streamingActive) View.GONE else View.VISIBLE
        val desiredSurfaceVis = if (streamingActive) View.VISIBLE else View.GONE
        val surfaceBecameVisible = (videoSurface.visibility != View.VISIBLE && desiredSurfaceVis == View.VISIBLE)
        if (videoSurface.visibility != desiredSurfaceVis) {
            videoSurface.visibility = desiredSurfaceVis
        }
        val desiredReconnectVis = if (reconnecting) View.VISIBLE else View.GONE
        if (tvReconnectOverlay.visibility != desiredReconnectVis) {
            tvReconnectOverlay.visibility = desiredReconnectVis
        }

        val currentSettings = sessionManager.getSettings()
        val desiredFps = if (streamingActive) maxOf(currentSettings.targetFps, status.targetFps) else currentSettings.targetFps
        applyHighRefreshHint(desiredFps, currentSettings.preferHighRefreshDisplay)

        val scaleMode = currentSettings.scaleMode
        if (surfaceBecameVisible ||
            status.videoWidth != lastVideoWidth ||
            status.videoHeight != lastVideoHeight ||
            scaleMode != lastScaleMode ||
            status.codec != lastCodec
        ) {
            lastVideoWidth = status.videoWidth
            lastVideoHeight = status.videoHeight
            lastScaleMode = scaleMode
            lastCodec = status.codec
            scheduleSurfaceLayoutUpdate()
        }

        val res = if (status.videoWidth > 0) "${status.videoWidth}x${status.videoHeight}" else "--"
        val audioOut = if (status.audioSampleRate > 0) "${status.audioSampleRate / 1000}kHz" else "OFF"
        val micState = if (status.micStreaming) "ON (${status.micSampleRate / 1000}kHz)" else "OFF"
        val panelHz = HighRefreshHelper.getCurrentRefreshHz(this)
        val fpsLine = if (reconnecting) {
            "Estado: Reconectando señal USB…"
        } else if (status.targetFps > 60) {
            "FPS: ${status.fps}/${status.targetFps} (${panelHz}Hz) · ${status.latencyMs} ms"
        } else {
            "FPS: ${status.fps} · Latencia: ${status.latencyMs} ms"
        }
        tvOsdTelemetry.text = "Transporte: ${status.transport.label}\n" +
            "Códec: ${status.codec.label}\n" +
            "Resolución: $res\n" +
            "$fpsLine\n" +
            "Bitrate: ${status.bitrateKbps} kbps\n" +
            "Audio PC: $audioOut · Mic: $micState"
        updateOsdButtons()
        updateFpsOverlay(status)
    }

    override fun onStreamActivated() {
        panelStandby.visibility = View.GONE
        if (tvReconnectOverlay.visibility != View.GONE) {
            tvReconnectOverlay.visibility = View.GONE
        }
        if (videoSurface.visibility != View.VISIBLE) {
            videoSurface.visibility = View.VISIBLE
        }
        updateFpsOverlay(sessionManager.getStatus())
    }

    override fun onStreamClosed() {
        panelStandby.visibility = View.VISIBLE
        if (tvReconnectOverlay.visibility != View.GONE) {
            tvReconnectOverlay.visibility = View.GONE
        }
        if (videoSurface.visibility != View.GONE) {
            videoSurface.visibility = View.GONE
        }
        if (tvFpsOverlay.visibility != View.GONE) {
            tvFpsOverlay.visibility = View.GONE
        }
    }

    companion object {
        private const val REQ_RECORD_AUDIO = 402
        private const val AUTO_HIDE_OSD_DELAY_MS = 4000L
        private const val OSD_TAB_IDLE_ALPHA = 0.28f
    }
}
