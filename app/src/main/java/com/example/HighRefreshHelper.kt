package com.example

import android.app.Activity
import android.content.Context
import android.media.MediaCodecList
import android.os.Build
import android.view.Display
import android.view.Surface
import android.view.Window
import android.view.WindowManager
import com.example.model.CodecType
import kotlin.math.abs
import kotlin.math.roundToInt

/**
 * Inspects real Android display refresh-rate modes and hardware H.264 decoder
 * frame-rate capabilities across API 16..36, and applies preferredDisplayModeId (API 23+)
 * plus Surface.setFrameRate (API 30+) when 90/120 FPS mode is requested.
 */
object HighRefreshHelper {

    enum class FeasibilityLevel {
        NATIVE_120,
        NATIVE_90,
        LIMITED_60
    }

    data class DisplayCapabilities(
        val currentRefreshHz: Float,
        val maxRefreshHz: Float,
        val supportedRatesHz: List<Float>,
        val avcDecoderName: String?,
        val avcSupports480p120: Boolean?,
        val avcSupports720p120: Boolean?,
        val apiLevel: Int,
        val feasibility: FeasibilityLevel
    )

    @Suppress("DEPRECATION")
    fun inspect(context: Context): DisplayCapabilities {
        val display = resolveDisplay(context)
        val currentHz = display?.refreshRate?.takeIf { it > 1f } ?: 60f
        val rates = LinkedHashSet<Int>()
        val exactRates = ArrayList<Float>()

        if (display != null && Build.VERSION.SDK_INT >= 23) {
            try {
                val curMode = display.mode
                val modes = display.supportedModes
                for (m in modes) {
                    if (m.physicalWidth == curMode.physicalWidth &&
                        m.physicalHeight == curMode.physicalHeight
                    ) {
                        val rounded = m.refreshRate.roundToInt()
                        if (rates.add(rounded)) {
                            exactRates.add(m.refreshRate)
                        }
                    }
                }
            } catch (_: Exception) {
            }
        }
        if (exactRates.isEmpty()) {
            exactRates.add(currentHz)
        }
        exactRates.sort()
        val maxHz = exactRates.maxOrNull() ?: currentHz

        val avcProbe = probeAvc120Capabilities()
        val feasibility = classifyFeasibility(maxHz)

        return DisplayCapabilities(
            currentRefreshHz = currentHz,
            maxRefreshHz = maxHz,
            supportedRatesHz = exactRates,
            avcDecoderName = avcProbe.first,
            avcSupports480p120 = avcProbe.second,
            avcSupports720p120 = avcProbe.third,
            apiLevel = Build.VERSION.SDK_INT,
            feasibility = feasibility
        )
    }

    internal fun classifyFeasibility(maxRefreshHz: Float): FeasibilityLevel = when {
        maxRefreshHz >= 114f -> FeasibilityLevel.NATIVE_120
        maxRefreshHz >= 85f -> FeasibilityLevel.NATIVE_90
        else -> FeasibilityLevel.LIMITED_60
    }

    /**
     * Picks the best supported refresh rate for [targetFps] (exact or closest >= target,
     * falling back to highest available rate).
     */
    internal fun pickBestRefreshRate(supportedRatesHz: List<Float>, targetFps: Int): Float {
        if (supportedRatesHz.isEmpty()) return 60f
        val sorted = supportedRatesHz.sorted()
        val target = targetFps.toFloat()
        val direct = sorted.minByOrNull { abs(it - target) } ?: sorted.last()
        if (abs(direct - target) <= 3f) return direct
        return sorted.firstOrNull { it >= target - 1f } ?: sorted.last()
    }

    /**
     * Estimates typical USB payload throughput in Mbps based on real Screendroid frame sizes
     * (800x448@60 MJPEG Q50 ≈ 13.3 Mbps; Q38 ≈ 9.5 Mbps; H.264 baseline scales sub-linearly).
     */
    internal fun estimateBandwidthMbps(
        width: Int,
        height: Int,
        fps: Int,
        codec: CodecType,
        mjpegQuality: Int = if (fps > 60) 38 else 50
    ): Float {
        val pixels = (width.coerceAtLeast(1) * height.coerceAtLeast(1)).toFloat()
        val basePixels = (800f * 448f)
        val pixelScale = pixels / basePixels
        val fpsScale = fps.coerceAtLeast(1) / 60f
        return when (codec) {
            CodecType.H264 -> {
                val baseMbps = 2.5f
                val h264FpsFactor = 0.45f + 0.55f * fpsScale
                val h264ResFactor = kotlin.math.sqrt(pixelScale.toDouble()).toFloat() * 0.65f + pixelScale * 0.35f
                (baseMbps * h264ResFactor * h264FpsFactor).coerceAtLeast(1.2f)
            }
            CodecType.MJPEG, CodecType.NONE -> {
                val qFactor = (mjpegQuality.coerceIn(20, 95) / 50f).coerceIn(0.45f, 2.2f)
                val baseMbps = 13.3f * qFactor
                (baseMbps * pixelScale * fpsScale).coerceAtLeast(2.0f)
            }
        }
    }

    @Suppress("DEPRECATION")
    fun applyWindowRefreshRate(activity: Activity, window: Window, targetFps: Int, enabled: Boolean) {
        if (Build.VERSION.SDK_INT < 23) return
        val display = resolveDisplay(activity) ?: return
        try {
            val lp = window.attributes
            if (!enabled || targetFps <= 60) {
                if (lp.preferredDisplayModeId != 0) {
                    lp.preferredDisplayModeId = 0
                    window.attributes = lp
                }
                return
            }
            val curMode = display.mode
            val sameResModes = display.supportedModes.filter {
                it.physicalWidth == curMode.physicalWidth &&
                    it.physicalHeight == curMode.physicalHeight
            }
            if (sameResModes.isEmpty()) return
            val desiredHz = pickBestRefreshRate(sameResModes.map { it.refreshRate }, targetFps)
            val chosen = sameResModes.minByOrNull { abs(it.refreshRate - desiredHz) } ?: return
            if (lp.preferredDisplayModeId != chosen.modeId) {
                lp.preferredDisplayModeId = chosen.modeId
                window.attributes = lp
            }
        } catch (_: Exception) {
        }
    }

    fun applySurfaceFrameRate(surface: Surface?, targetFps: Int, enabled: Boolean) {
        if (surface == null || !surface.isValid) return
        if (Build.VERSION.SDK_INT < 30) return
        try {
            val rate = if (enabled) targetFps.coerceIn(30, 240).toFloat() else 0f
            val compat = if (enabled) {
                Surface.FRAME_RATE_COMPATIBILITY_FIXED_SOURCE
            } else {
                Surface.FRAME_RATE_COMPATIBILITY_DEFAULT
            }
            if (Build.VERSION.SDK_INT >= 31) {
                surface.setFrameRate(rate, compat, Surface.CHANGE_FRAME_RATE_ONLY_IF_SEAMLESS)
            } else {
                surface.setFrameRate(rate, compat)
            }
        } catch (_: Exception) {
        }
    }

    @Suppress("DEPRECATION")
    fun getCurrentRefreshHz(context: Context): Int {
        val display = resolveDisplay(context)
        return (display?.refreshRate?.takeIf { it > 1f } ?: 60f).roundToInt()
    }

    @Suppress("DEPRECATION")
    private fun resolveDisplay(context: Context): Display? {
        if (Build.VERSION.SDK_INT >= 30) {
            try {
                context.display?.let { return it }
            } catch (_: Exception) {
            }
        }
        val wm = context.getSystemService(Context.WINDOW_SERVICE) as? WindowManager
        return wm?.defaultDisplay
    }

    @Suppress("DEPRECATION")
    private fun probeAvc120Capabilities(): Triple<String?, Boolean?, Boolean?> {
        if (Build.VERSION.SDK_INT < 21) {
            return Triple(null, null, null)
        }
        return try {
            val list = MediaCodecList(MediaCodecList.REGULAR_CODECS)
            var bestName: String? = null
            var best480 = false
            var best720 = false
            for (info in list.codecInfos) {
                if (info.isEncoder) continue
                if (!info.supportedTypes.any { it.equals("video/avc", ignoreCase = true) }) continue
                val caps = try {
                    info.getCapabilitiesForType("video/avc").videoCapabilities
                } catch (_: Exception) {
                    null
                } ?: continue
                val lower = info.name.lowercase()
                val isSoftware = lower.startsWith("omx.google.") || lower.startsWith("c2.android.")
                val ok480 = try {
                    caps.areSizeAndRateSupported(800, 448, 120.0)
                } catch (_: Exception) {
                    false
                }
                val ok720 = try {
                    caps.areSizeAndRateSupported(1280, 720, 120.0)
                } catch (_: Exception) {
                    false
                }
                if (bestName == null || (!isSoftware && (bestName.lowercase().startsWith("omx.google.") || bestName.lowercase().startsWith("c2.android.")))) {
                    bestName = info.name
                    best480 = ok480
                    best720 = ok720
                } else if (!isSoftware && (ok720 && !best720 || ok480 && !best480)) {
                    bestName = info.name
                    best480 = ok480
                    best720 = ok720
                }
            }
            if (bestName == null) Triple(null, null, null) else Triple(bestName, best480, best720)
        } catch (_: Exception) {
            Triple(null, null, null)
        }
    }
}
