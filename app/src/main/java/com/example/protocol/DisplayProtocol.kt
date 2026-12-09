package com.example.protocol

import com.example.model.CodecType
import java.io.EOFException
import java.io.IOException
import java.io.InputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder

/**
 * Compact 12-byte binary framing protocol ("USB2") designed for ultra-low-latency
 * USB AOA, ADB forward TCP, and USB RNDIS UDP/TCP streams on Android 4.1+ (API 16+).
 *
 * Header layout (12 bytes, big-endian):
 *   0..3 : Magic bytes 'U', 'S', 'B', '2' (0x55, 0x53, 0x42, 0x32)
 *   4    : Packet type (ubyte)
 *   5    : Flags (ubyte, bit 0 = keyframe / codec config)
 *   6..7 : Timestamp mod 65536 ms (uint16)
 *   8..11: Payload length in bytes (int32, 0 .. MAX_PAYLOAD_SIZE)
 */
object DisplayProtocol {

    val MAGIC = byteArrayOf(0x55, 0x53, 0x42, 0x32) // "USB2"
    const val HEADER_SIZE = 12
    const val MAX_PAYLOAD_SIZE = 4 * 1024 * 1024 // 4 MB safety cap

    const val TYPE_CONFIG: Byte = 0x01
    const val TYPE_H264_NAL: Byte = 0x02
    const val TYPE_MJPEG_FRAME: Byte = 0x03
    const val TYPE_PING: Byte = 0x04
    const val TYPE_PONG: Byte = 0x05
    const val TYPE_AUDIO_CONFIG: Byte = 0x06
    const val TYPE_AUDIO_PCM: Byte = 0x07
    const val TYPE_TOUCH: Byte = 0x10
    const val TYPE_DISPLAY_INFO: Byte = 0x11
    const val TYPE_MIC_CONFIG: Byte = 0x12
    const val TYPE_MIC_PCM: Byte = 0x13
    const val TYPE_AUDIO_CTRL: Byte = 0x14
    const val TYPE_VIDEO_CTRL: Byte = 0x15
    const val TYPE_DISCONNECT: Byte = 0x7F

    const val FLAG_CODEC_CONFIG: Int = 0x01
    const val FLAG_KEYFRAME: Int = 0x02
    const val FLAG_FLUSH_DECODER: Int = 0x04

    const val TOUCH_DOWN: Byte = 0x00
    const val TOUCH_MOVE: Byte = 0x01
    const val TOUCH_UP: Byte = 0x02
    const val TOUCH_RIGHT_CLICK: Byte = 0x03
    const val TOUCH_SCROLL: Byte = 0x04

    data class Packet(
        val type: Byte,
        val flags: Int,
        val timestampLo16: Int,
        val payload: ByteArray,
        val length: Int = payload.size
    )

    data class StreamConfig(
        val codec: CodecType,
        val width: Int,
        val height: Int,
        val targetFps: Int
    )

    data class AudioConfig(
        val sampleRate: Int,
        val channels: Int,
        val bitsPerSample: Int
    )

    /**
     * Thread-safe fixed-capacity ByteArray pool to prevent per-frame Dalvik GC pauses on Android 4.x.
     */
    class FrameBufferPool(
        private val maxBuffers: Int = 5,
        private val maxBufferBytes: Int = 512 * 1024
    ) {
        private val buffers = ArrayList<ByteArray>(maxBuffers)

        @Synchronized
        fun borrow(minSize: Int): ByteArray {
            if (minSize <= 0) return ByteArray(0)
            if (minSize > maxBufferBytes) return ByteArray(minSize)
            var bestIdx = -1
            var bestSize = Int.MAX_VALUE
            for (i in 0 until buffers.size) {
                val b = buffers[i]
                if (b.size >= minSize && b.size < bestSize) {
                    bestSize = b.size
                    bestIdx = i
                }
            }
            if (bestIdx >= 0) {
                return buffers.removeAt(bestIdx)
            }
            if (buffers.isNotEmpty()) {
                buffers.removeAt(0)
            }
            return ByteArray(minSize)
        }

        @Synchronized
        fun recycle(buf: ByteArray?) {
            if (buf == null || buf.isEmpty() || buf.size > maxBufferBytes) return
            if (buffers.size < maxBuffers) {
                buffers.add(buf)
            }
        }

        @Synchronized
        fun clear() {
            buffers.clear()
        }
    }

    /**
     * Reads one framed packet from [input], resynchronizing automatically on the 4-byte
     * magic header if stream alignment was interrupted.
     */
    @Throws(IOException::class)
    fun readPacket(
        input: InputStream,
        scratchHeader: ByteArray = ByteArray(HEADER_SIZE),
        videoBufferPool: FrameBufferPool? = null
    ): Packet {
        readFully(input, scratchHeader, 0, HEADER_SIZE)

        // Fast path: stream is normally aligned directly on "USB2"
        if (scratchHeader[0] != MAGIC[0] ||
            scratchHeader[1] != MAGIC[1] ||
            scratchHeader[2] != MAGIC[2] ||
            scratchHeader[3] != MAGIC[3]
        ) {
            // Stream alignment interrupted: scan until magic "USB2" matches
            var matched = 0
            // Check tail bytes already read in scratchHeader first
            for (i in 0 until HEADER_SIZE) {
                val byteVal = scratchHeader[i]
                if (byteVal == MAGIC[matched]) {
                    scratchHeader[matched] = byteVal
                    matched++
                    if (matched == 4) {
                        val remaining = HEADER_SIZE - 1 - i
                        if (remaining > 0) {
                            System.arraycopy(scratchHeader, i + 1, scratchHeader, 4, remaining)
                        }
                        if (4 + remaining < HEADER_SIZE) {
                            readFully(input, scratchHeader, 4 + remaining, HEADER_SIZE - (4 + remaining))
                        }
                        break
                    }
                } else if (byteVal == MAGIC[0]) {
                    scratchHeader[0] = byteVal
                    matched = 1
                } else {
                    matched = 0
                }
            }
            if (matched < 4) {
                while (matched < 4) {
                    val b = input.read()
                    if (b == -1) {
                        throw EOFException("Stream closed")
                    }
                    val byteVal = b.toByte()
                    if (byteVal == MAGIC[matched]) {
                        scratchHeader[matched] = byteVal
                        matched++
                    } else if (byteVal == MAGIC[0]) {
                        scratchHeader[0] = byteVal
                        matched = 1
                    } else {
                        matched = 0
                    }
                }
                readFully(input, scratchHeader, 4, HEADER_SIZE - 4)
            }
        }

        val type = scratchHeader[4]
        val flags = scratchHeader[5].toInt() and 0xFF
        val tsLo16 = ((scratchHeader[6].toInt() and 0xFF) shl 8) or
            (scratchHeader[7].toInt() and 0xFF)
        val payloadSize = ((scratchHeader[8].toInt() and 0xFF) shl 24) or
            ((scratchHeader[9].toInt() and 0xFF) shl 16) or
            ((scratchHeader[10].toInt() and 0xFF) shl 8) or
            (scratchHeader[11].toInt() and 0xFF)

        if (payloadSize < 0 || payloadSize > MAX_PAYLOAD_SIZE) {
            throw IOException("Invalid payload size: $payloadSize")
        }

        val payload = when {
            payloadSize == 0 -> ByteArray(0)
            videoBufferPool != null && type == TYPE_MJPEG_FRAME -> videoBufferPool.borrow(payloadSize)
            else -> ByteArray(payloadSize)
        }
        if (payloadSize > 0) {
            readFully(input, payload, 0, payloadSize)
        }

        return Packet(
            type = type,
            flags = flags,
            timestampLo16 = tsLo16,
            payload = payload,
            length = payloadSize
        )
    }

    /**
     * Parses a standalone UDP datagram containing a complete [Packet].
     */
    fun parseDatagram(data: ByteArray, length: Int): Packet? {
        if (length < HEADER_SIZE) return null
        for (i in 0 until 4) {
            if (data[i] != MAGIC[i]) return null
        }
        val type = data[4]
        val flags = data[5].toInt() and 0xFF
        val tsLo16 = ((data[6].toInt() and 0xFF) shl 8) or (data[7].toInt() and 0xFF)
        val payloadSize = ((data[8].toInt() and 0xFF) shl 24) or
            ((data[9].toInt() and 0xFF) shl 16) or
            ((data[10].toInt() and 0xFF) shl 8) or
            (data[11].toInt() and 0xFF)

        if (payloadSize < 0 || payloadSize > length - HEADER_SIZE) return null
        val payload = ByteArray(payloadSize)
        if (payloadSize > 0) {
            System.arraycopy(data, HEADER_SIZE, payload, 0, payloadSize)
        }
        return Packet(type, flags, tsLo16, payload, payloadSize)
    }

    fun parseConfig(payload: ByteArray, length: Int): StreamConfig? {
        if (length < 6) return null
        val codecByte = payload[0].toInt() and 0xFF
        val codec = when (codecByte) {
            1 -> CodecType.H264
            2 -> CodecType.MJPEG
            else -> return null
        }
        val width = ((payload[1].toInt() and 0xFF) shl 8) or (payload[2].toInt() and 0xFF)
        val height = ((payload[3].toInt() and 0xFF) shl 8) or (payload[4].toInt() and 0xFF)
        val fps = payload[5].toInt() and 0xFF
        if (width <= 0 || height <= 0 || width > 4096 || height > 4096) return null
        return StreamConfig(
            codec = codec,
            width = width,
            height = height,
            targetFps = if (fps > 0) fps else 30
        )
    }

    fun buildPacket(
        type: Byte,
        flags: Int = 0,
        timestampLo16: Int = 0,
        payload: ByteArray = ByteArray(0)
    ): ByteArray {
        val out = ByteArray(HEADER_SIZE + payload.size)
        System.arraycopy(MAGIC, 0, out, 0, 4)
        out[4] = type
        out[5] = (flags and 0xFF).toByte()
        out[6] = ((timestampLo16 ushr 8) and 0xFF).toByte()
        out[7] = (timestampLo16 and 0xFF).toByte()
        val len = payload.size
        out[8] = ((len ushr 24) and 0xFF).toByte()
        out[9] = ((len ushr 16) and 0xFF).toByte()
        out[10] = ((len ushr 8) and 0xFF).toByte()
        out[11] = (len and 0xFF).toByte()
        if (len > 0) {
            System.arraycopy(payload, 0, out, HEADER_SIZE, len)
        }
        return out
    }

    fun buildTouchPacket(
        action: Byte,
        pointerId: Int,
        xNorm: Float,
        yNorm: Float,
        extra: Int = 0,
        timestampLo16: Int = 0
    ): ByteArray {
        val clampedX = (xNorm.coerceIn(0f, 1f) * 65535f).toInt()
        val clampedY = (yNorm.coerceIn(0f, 1f) * 65535f).toInt()
        val buf = ByteBuffer.allocate(8).order(ByteOrder.BIG_ENDIAN)
        buf.put(action)
        buf.put((pointerId and 0xFF).toByte())
        buf.putShort((clampedX and 0xFFFF).toShort())
        buf.putShort((clampedY and 0xFFFF).toShort())
        buf.putShort((extra and 0xFFFF).toShort())
        return buildPacket(TYPE_TOUCH, 0, timestampLo16, buf.array())
    }

    fun buildPongPacket(pingTimestampLo16: Int): ByteArray =
        buildPacket(TYPE_PONG, 0, pingTimestampLo16, ByteArray(0))

    fun buildDisplayInfoPacket(width: Int, height: Int): ByteArray {
        val w = width.coerceIn(1, 65535)
        val h = height.coerceIn(1, 65535)
        val buf = ByteBuffer.allocate(4).order(ByteOrder.BIG_ENDIAN)
        buf.putShort(w.toShort())
        buf.putShort(h.toShort())
        return buildPacket(TYPE_DISPLAY_INFO, 0, 0, buf.array())
    }

    fun parseAudioConfig(payload: ByteArray, length: Int): AudioConfig? {
        if (length < 6) return null
        val sampleRate = ((payload[0].toInt() and 0xFF) shl 24) or
            ((payload[1].toInt() and 0xFF) shl 16) or
            ((payload[2].toInt() and 0xFF) shl 8) or
            (payload[3].toInt() and 0xFF)
        val channels = payload[4].toInt() and 0xFF
        val bitsPerSample = payload[5].toInt() and 0xFF
        if (sampleRate !in 8000..96000 || channels !in 1..2 || bitsPerSample != 16) {
            return null
        }
        return AudioConfig(sampleRate = sampleRate, channels = channels, bitsPerSample = bitsPerSample)
    }

    fun buildMicConfigPacket(sampleRate: Int, channels: Int = 1, bitsPerSample: Int = 16): ByteArray {
        val buf = ByteBuffer.allocate(6).order(ByteOrder.BIG_ENDIAN)
        buf.putInt(sampleRate)
        buf.put((channels and 0xFF).toByte())
        buf.put((bitsPerSample and 0xFF).toByte())
        return buildPacket(TYPE_MIC_CONFIG, 0, 0, buf.array())
    }

    fun buildMicPcmPacket(pcmData: ByteArray, timestampLo16: Int = 0): ByteArray =
        buildPacket(TYPE_MIC_PCM, 0, timestampLo16, pcmData)

    fun buildAudioCtrlPacket(
        speakerEnabled: Boolean,
        micEnabled: Boolean,
        winVolumeSyncEnabled: Boolean = true
    ): ByteArray {
        val payload = byteArrayOf(
            if (speakerEnabled) 1 else 0,
            if (micEnabled) 1 else 0,
            if (winVolumeSyncEnabled) 1 else 0
        )
        return buildPacket(TYPE_AUDIO_CTRL, 0, 0, payload)
    }

    /**
     * Requests a target video frame rate on the PC host (backwards-compatible: older hosts ignore 0x15).
     * Payload: [targetFps (uint8, 15..240), flags (uint8, bit 0 = low-latency quality preset)]
     */
    fun buildVideoCtrlPacket(targetFps: Int, highFpsPreset: Boolean = targetFps > 60): ByteArray {
        val clamped = targetFps.coerceIn(15, 240)
        val flags = if (highFpsPreset) 0x01 else 0x00
        return buildPacket(TYPE_VIDEO_CTRL, 0, 0, byteArrayOf(clamped.toByte(), flags.toByte()))
    }

    @Throws(IOException::class)
    private fun readFully(input: InputStream, dest: ByteArray, offset: Int, len: Int) {
        var readTotal = 0
        while (readTotal < len) {
            val count = input.read(dest, offset + readTotal, len - readTotal)
            if (count < 0) {
                throw EOFException("Unexpected end of stream after $readTotal/$len bytes")
            }
            readTotal += count
        }
    }
}
