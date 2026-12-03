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
    private val onError: (String) -> Unit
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
            initCodecLocked(surface, videoWidth, videoHeight)
        }
    }

    override fun setScaleMode(scaleMode: ScaleMode) {
        // Aspect ratio / scaling for SurfaceView is managed by DisplayActivity layout bounds.
    }

    override fun decodeFrame(data: ByteArray, length: Int, flags: Int, presentationTimeUs: Long) {
        if (length <= 0) return

        val isCodecConfig = (flags and DisplayProtocol.FLAG_CODEC_CONFIG) != 0 ||
            containsSpsOrPps(data, length)

        if (isCodecConfig) {
            // Cache SPS/PPS so if Surface attaches right after CONFIG, we feed it immediately.
            cachedSpsPps = data.copyOf(length)
        }

        synchronized(lock) {
            if (released) return
            val codec = mediaCodec
            if (codec == null) {
                if (!isCodecConfig && (flags and DisplayProtocol.FLAG_KEYFRAME) != 0) {
                    cachedKeyframe = data.copyOf(length)
                    cachedKeyframeFlags = flags
                    cachedKeyframePtsUs = presentationTimeUs
                }
                return
            }

            if (!spsPpsSentToCodec && !isCodecConfig) {
                val csd = cachedSpsPps
                if (csd != null) {
                    queueBufferLocked(codec, csd, csd.size, 0L, MediaCodec.BUFFER_FLAG_CODEC_CONFIG)
                    spsPpsSentToCodec = true
                }
            }

            val codecFlags = if (isCodecConfig) {
                spsPpsSentToCodec = true
                MediaCodec.BUFFER_FLAG_CODEC_CONFIG
            } else if ((flags and DisplayProtocol.FLAG_KEYFRAME) != 0) {
                1 // BUFFER_FLAG_KEY_FRAME (value 1 since API 16 SYNC_FRAME)
            } else {
                0
            }

            try {
                queueBufferLocked(codec, data, length, presentationTimeUs, codecFlags)
                drainOutputLocked(codec)
            } catch (e: Exception) {
                Log.e(TAG, "MediaCodec decode error", e)
                onError("Error decodificador H.264: ${e.message ?: "hardware incompatible"}")
                releaseCodecInternal()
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
            format.setInteger(MediaFormat.KEY_MAX_INPUT_SIZE, width * height)
            if (Build.VERSION.SDK_INT >= 30) {
                format.setInteger("low-latency", 1)
            }
            val codec = MediaCodec.createDecoderByType(MIME_AVC)
            codec.configure(format, surface, null, 0)
            codec.start()

            if (Build.VERSION.SDK_INT < Build.VERSION_CODES.LOLLIPOP) {
                legacyInputBuffers = codec.inputBuffers
                legacyOutputBuffers = codec.outputBuffers
            }
            mediaCodec = codec

            val csd = cachedSpsPps
            if (csd != null) {
                queueBufferLocked(codec, csd, csd.size, 0L, MediaCodec.BUFFER_FLAG_CODEC_CONFIG)
                spsPpsSentToCodec = true
            }
            val kf = cachedKeyframe
            cachedKeyframe = null
            if (kf != null) {
                queueBufferLocked(codec, kf, kf.size, cachedKeyframePtsUs, 1)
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
        codecFlags: Int
    ) {
        var inputIndex = codec.dequeueInputBuffer(INPUT_TIMEOUT_US)
        if (inputIndex < 0) {
            // Drain output to free input buffers immediately when decoder is busy, then retry once
            drainOutputLocked(codec)
            inputIndex = codec.dequeueInputBuffer(INPUT_TIMEOUT_US)
            if (inputIndex < 0) return
        }

        val inputBuffer: ByteBuffer? = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.LOLLIPOP) {
            codec.getInputBuffer(inputIndex)
        } else {
            legacyInputBuffers?.getOrNull(inputIndex)
        }

        if (inputBuffer != null) {
            inputBuffer.clear()
            val copyLen = minOf(length, inputBuffer.remaining())
            inputBuffer.put(data, 0, copyLen)
            codec.queueInputBuffer(inputIndex, 0, copyLen, ptsUs, codecFlags)
        } else {
            codec.queueInputBuffer(inputIndex, 0, 0, ptsUs, 0)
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

    companion object {
        private const val TAG = "H264HardwareDecoder"
        private const val MIME_AVC = "video/avc"
        private const val INPUT_TIMEOUT_US = 2_000L
    }
}
