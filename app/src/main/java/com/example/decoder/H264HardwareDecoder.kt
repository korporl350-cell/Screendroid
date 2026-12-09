package com.example.decoder

import android.media.MediaCodec
import android.media.MediaFormat
import android.os.Build
import android.util.Log
import android.view.Surface
import android.view.SurfaceHolder
import com.example.model.ScaleMode
import com.example.protocol.DisplayProtocol
import java.nio.ByteBuffer

/**
 * Hardware H.264 (video/avc) decoder using Android's MediaCodec introduced in API 16 (4.1).
 * Uses zero-copy direct-to-Surface rendering for minimal USB display latency, with full
 * compatibility across API 16..20 (getInputBuffers/getOutputBuffers) and API 21+ buffer APIs.
 */
class H264HardwareDecoder(
    private val onFrameRendered: () -> Unit,
    private val onError: (String) -> Unit,
    private val targetFps: Int = 60
) : VideoDecoder {

    private val lock = Any()
    private var mediaCodec: MediaCodec? = null
    private var configuredSurface: Surface? = null
    private var videoWidth: Int = 1280
    private var videoHeight: Int = 720
    private var cachedSpsPps: ByteArray? = null
    private var cachedKeyframe: ByteArray? = null
    private var cachedKeyframeFlags: Int = 0
    private var cachedKeyframePtsUs: Long = 0L
    private var spsPpsSentToCodec = false
    private var waitingForKeyframe = true
    private var released = false

    @Suppress("DEPRECATION")
    private var legacyInputBuffers: Array<ByteBuffer>? = null

    @Suppress("DEPRECATION")
    private var legacyOutputBuffers: Array<ByteBuffer>? = null

    private val bufferInfo = MediaCodec.BufferInfo()

    override fun attachSurface(holder: SurfaceHolder, width: Int, height: Int) {
        synchronized(lock) {
            if (width > 0 && height > 0) {
                videoWidth = width
                videoHeight = height
            }
            val surface = holder.surface
            if (surface == null || !surface.isValid) return
            if (configuredSurface === surface && mediaCodec != null) return

            releaseCodecInternal()
            configuredSurface = surface
            released = false
            spsPpsSentToCodec = false
            waitingForKeyframe = true
            initCodecLocked(surface, videoWidth, videoHeight)
        }
    }

    @Volatile
    private var currentScaleMode: ScaleMode = ScaleMode.FIT

    override fun setScaleMode(scaleMode: ScaleMode) {
        currentScaleMode = scaleMode
        synchronized(lock) {
            mediaCodec?.let { applyVideoScalingLocked(it, scaleMode) }
        }
    }

    private fun applyVideoScalingLocked(codec: MediaCodec, mode: ScaleMode) {
        val scaling = if (mode == ScaleMode.FILL) {
            MediaCodec.VIDEO_SCALING_MODE_SCALE_TO_FIT_WITH_CROPPING
        } else {
            MediaCodec.VIDEO_SCALING_MODE_SCALE_TO_FIT
        }
        try {
            codec.setVideoScalingMode(scaling)
        } catch (_: Exception) {
        }
    }

    override fun decodeFrame(data: ByteArray, length: Int, flags: Int, presentationTimeUs: Long) {
        if (length <= 0) return

        val isCodecConfig = (flags and DisplayProtocol.FLAG_CODEC_CONFIG) != 0 ||
            containsSpsOrPps(data, length)
        val isKeyframe = !isCodecConfig &&
            ((flags and DisplayProtocol.FLAG_KEYFRAME) != 0 || containsIdrSlice(data, length))

        synchronized(lock) {
            if (isCodecConfig) {
                // Cache SPS/PPS so if Surface attaches right after CONFIG, we feed it immediately.
                cachedSpsPps = data.copyOf(length)
            }
            if (released) return
            val codec = mediaCodec
            if (codec == null) {
                if (isKeyframe) {
                    cachedKeyframe = data.copyOf(length)
                    cachedKeyframeFlags = flags
                    cachedKeyframePtsUs = presentationTimeUs
                }
                return
            }

            if (!isCodecConfig && waitingForKeyframe && !isKeyframe) {
                // Skip orphaned delta P-frames until a clean IDR arrives to prevent black/corrupt output.
                return
            }

            if (!spsPpsSentToCodec && !isCodecConfig) {
                val csd = cachedSpsPps
                if (csd != null) {
                    if (queueBufferLocked(codec, csd, csd.size, 0L, MediaCodec.BUFFER_FLAG_CODEC_CONFIG, CONFIG_TIMEOUT_US)) {
                        spsPpsSentToCodec = true
                    }
                }
            }

            val codecFlags = when {
                isCodecConfig -> MediaCodec.BUFFER_FLAG_CODEC_CONFIG
                isKeyframe -> 1 // BUFFER_FLAG_KEY_FRAME (value 1 since API 16 SYNC_FRAME)
                else -> 0
            }
            val timeoutUs = if (isCodecConfig || isKeyframe) CONFIG_TIMEOUT_US else INPUT_TIMEOUT_US

            try {
                val queued = queueBufferLocked(codec, data, length, presentationTimeUs, codecFlags, timeoutUs)
                if (queued) {
                    if (isCodecConfig) {
                        spsPpsSentToCodec = true
                    } else if (isKeyframe) {
                        waitingForKeyframe = false
                    }
                } else if (!isCodecConfig) {
                    // Dropping any non-config VCL frame breaks delta reference chain; resync on next IDR.
                    waitingForKeyframe = true
                }
                drainOutputLocked(codec)
            } catch (e: Exception) {
                Log.e(TAG, "MediaCodec decode error", e)
                onError("Error decodificador H.264: ${e.message ?: "hardware incompatible"}")
                releaseCodecInternal()
            }
        }
    }

    override fun flush() {
        synchronized(lock) {
            cachedKeyframe = null
            waitingForKeyframe = true
            spsPpsSentToCodec = false
            if (released) return
            val codec = mediaCodec ?: return
            try {
                codec.flush()
                val csd = cachedSpsPps
                if (csd != null && queueBufferLocked(codec, csd, csd.size, 0L, MediaCodec.BUFFER_FLAG_CODEC_CONFIG, CONFIG_TIMEOUT_US)) {
                    spsPpsSentToCodec = true
                }
            } catch (e: Exception) {
                Log.w(TAG, "MediaCodec flush failed, recreating decoder", e)
                val surface = configuredSurface
                releaseCodecInternal()
                if (surface != null && surface.isValid) {
                    initCodecLocked(surface, videoWidth, videoHeight)
                }
            }
        }
    }

    override fun release() {
        synchronized(lock) {
            released = true
            configuredSurface = null
            cachedSpsPps = null
            cachedKeyframe = null
            releaseCodecInternal()
        }
    }

    @Suppress("DEPRECATION")
    private fun initCodecLocked(surface: Surface, width: Int, height: Int) {
        try {
            val format = MediaFormat.createVideoFormat(MIME_AVC, width, height)
            format.setInteger(MediaFormat.KEY_MAX_INPUT_SIZE, maxOf(width * height, 256 * 1024))
            val csd = cachedSpsPps
            if (csd != null) {
                val (sps, pps) = extractSpsPps(csd, csd.size)
                if (sps != null) format.setByteBuffer("csd-0", ByteBuffer.wrap(sps))
                if (pps != null) format.setByteBuffer("csd-1", ByteBuffer.wrap(pps))
            }
            if (targetFps > 60) {
                format.setInteger(MediaFormat.KEY_FRAME_RATE, targetFps)
                if (Build.VERSION.SDK_INT >= 23) {
                    format.setInteger(MediaFormat.KEY_OPERATING_RATE, targetFps)
                }
            }
            if (Build.VERSION.SDK_INT >= 30) {
                format.setInteger("low-latency", 1)
            }
            val codec = MediaCodec.createDecoderByType(MIME_AVC)
            try {
                codec.configure(format, surface, null, 0)
            } catch (cfgErr: Exception) {
                if (targetFps > 60) {
                    val fallbackFormat = MediaFormat.createVideoFormat(MIME_AVC, width, height)
                    fallbackFormat.setInteger(MediaFormat.KEY_MAX_INPUT_SIZE, maxOf(width * height, 256 * 1024))
                    if (csd != null) {
                        val (sps, pps) = extractSpsPps(csd, csd.size)
                        if (sps != null) fallbackFormat.setByteBuffer("csd-0", ByteBuffer.wrap(sps))
                        if (pps != null) fallbackFormat.setByteBuffer("csd-1", ByteBuffer.wrap(pps))
                    }
                    codec.configure(fallbackFormat, surface, null, 0)
                } else {
                    throw cfgErr
                }
            }
            applyVideoScalingLocked(codec, currentScaleMode)
            codec.start()

            if (Build.VERSION.SDK_INT < Build.VERSION_CODES.LOLLIPOP) {
                legacyInputBuffers = codec.inputBuffers
                legacyOutputBuffers = codec.outputBuffers
            }
            mediaCodec = codec

            if (csd != null) {
                if (queueBufferLocked(codec, csd, csd.size, 0L, MediaCodec.BUFFER_FLAG_CODEC_CONFIG, CONFIG_TIMEOUT_US)) {
                    spsPpsSentToCodec = true
                }
            }
            val kf = cachedKeyframe
            cachedKeyframe = null
            if (kf != null) {
                if (queueBufferLocked(codec, kf, kf.size, cachedKeyframePtsUs, 1, CONFIG_TIMEOUT_US)) {
                    waitingForKeyframe = false
                }
                drainOutputLocked(codec)
            }
        } catch (e: Exception) {
            Log.e(TAG, "Failed to initialize MediaCodec H.264 decoder", e)
            onError("No se pudo iniciar MediaCodec H.264 (${width}x$height). Usa MJPEG si persiste.")
            releaseCodecInternal()
        }
    }

    @Suppress("DEPRECATION")
    private fun queueBufferLocked(
        codec: MediaCodec,
        data: ByteArray,
        length: Int,
        ptsUs: Long,
        codecFlags: Int,
        timeoutUs: Long = INPUT_TIMEOUT_US
    ): Boolean {
        var inputIndex = codec.dequeueInputBuffer(timeoutUs)
        if (inputIndex < 0) {
            // Drain output to free input buffers immediately when decoder is busy, then retry once
            drainOutputLocked(codec)
            inputIndex = codec.dequeueInputBuffer(timeoutUs)
            if (inputIndex < 0) return false
        }

        val inputBuffer: ByteBuffer? = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.LOLLIPOP) {
            codec.getInputBuffer(inputIndex)
        } else {
            legacyInputBuffers?.getOrNull(inputIndex)
        }

        if (inputBuffer != null) {
            inputBuffer.clear()
            if (length > inputBuffer.remaining()) {
                codec.queueInputBuffer(inputIndex, 0, 0, ptsUs, 0)
                return false
            }
            inputBuffer.put(data, 0, length)
            codec.queueInputBuffer(inputIndex, 0, length, ptsUs, codecFlags)
            return true
        } else {
            codec.queueInputBuffer(inputIndex, 0, 0, ptsUs, 0)
            return false
        }
    }

    @Suppress("DEPRECATION")
    private fun drainOutputLocked(codec: MediaCodec) {
        var outIndex = codec.dequeueOutputBuffer(bufferInfo, 0L)
        while (outIndex >= 0 ||
            outIndex == MediaCodec.INFO_OUTPUT_BUFFERS_CHANGED ||
            outIndex == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED
        ) {
            when (outIndex) {
                MediaCodec.INFO_OUTPUT_BUFFERS_CHANGED -> {
                    if (Build.VERSION.SDK_INT < Build.VERSION_CODES.LOLLIPOP) {
                        legacyOutputBuffers = codec.outputBuffers
                    }
                }
                MediaCodec.INFO_OUTPUT_FORMAT_CHANGED -> {
                    // Format accepted by hardware decoder
                }
                else -> {
                    val doRender = bufferInfo.size > 0
                    codec.releaseOutputBuffer(outIndex, doRender)
                    if (doRender) {
                        onFrameRendered()
                    }
                }
            }
            outIndex = codec.dequeueOutputBuffer(bufferInfo, 0L)
        }
    }

    private fun releaseCodecInternal() {
        val codec = mediaCodec ?: return
        mediaCodec = null
        legacyInputBuffers = null
        legacyOutputBuffers = null
        try {
            codec.stop()
        } catch (_: Exception) {
        }
        try {
            codec.release()
        } catch (_: Exception) {
        }
    }

    private fun containsSpsOrPps(data: ByteArray, length: Int): Boolean {
        var i = 0
        while (i + 4 < length) {
            if (data[i].toInt() == 0 && data[i + 1].toInt() == 0) {
                val nalOffset = when {
                    data[i + 2].toInt() == 1 -> i + 3
                    i + 4 < length && data[i + 2].toInt() == 0 && data[i + 3].toInt() == 1 -> i + 4
                    else -> -1
                }
                if (nalOffset in 0 until length) {
                    val nalType = data[nalOffset].toInt() and 0x1F
                    if (nalType == 7 || nalType == 8) return true
                    i = nalOffset
                }
            }
            i++
        }
        return false
    }

    private fun containsIdrSlice(data: ByteArray, length: Int): Boolean {
        var i = 0
        while (i + 3 < length) {
            if (data[i].toInt() == 0 && data[i + 1].toInt() == 0) {
                val nalOffset = when {
                    data[i + 2].toInt() == 1 -> i + 3
                    i + 4 < length && data[i + 2].toInt() == 0 && data[i + 3].toInt() == 1 -> i + 4
                    else -> -1
                }
                if (nalOffset in 0 until length) {
                    if ((data[nalOffset].toInt() and 0x1F) == 5) return true
                    i = nalOffset
                }
            }
            i++
        }
        return false
    }

    companion object {
        private const val TAG = "H264HardwareDecoder"
        private const val MIME_AVC = "video/avc"
        private const val INPUT_TIMEOUT_US = 2_000L
        private const val CONFIG_TIMEOUT_US = 10_000L

        /** Splits combined Annex-B SPS/PPS buffer into individual (csd-0, csd-1) arrays. */
        internal fun extractSpsPps(data: ByteArray, length: Int): Pair<ByteArray?, ByteArray?> {
            val starts = ArrayList<Pair<Int, Int>>(4) // (startCodeIndex, nalHeaderIndex)
            var i = 0
            while (i + 3 < length) {
                if (data[i].toInt() == 0 && data[i + 1].toInt() == 0) {
                    if (data[i + 2].toInt() == 1) {
                        starts.add(i to (i + 3))
                        i += 3
                        continue
                    } else if (i + 4 < length && data[i + 2].toInt() == 0 && data[i + 3].toInt() == 1) {
                        starts.add(i to (i + 4))
                        i += 4
                        continue
                    }
                }
                i++
            }
            var sps: ByteArray? = null
            var pps: ByteArray? = null
            for (idx in 0 until starts.size) {
                val (scStart, nalPos) = starts[idx]
                if (nalPos >= length) continue
                val end = if (idx + 1 < starts.size) starts[idx + 1].first else length
                val nalType = data[nalPos].toInt() and 0x1F
                if (nalType == 7 && sps == null) {
                    sps = data.copyOfRange(scStart, end)
                } else if (nalType == 8 && pps == null) {
                    pps = data.copyOfRange(scStart, end)
                }
            }
            return sps to pps
        }
    }
}
