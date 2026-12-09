package com.example

import com.example.decoder.MjpegSurfaceDecoder
import com.example.model.CodecType
import com.example.model.ScaleMode
import com.example.protocol.DisplayProtocol
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test
import java.io.ByteArrayInputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder

class DisplayProtocolTest {

    @Test
    fun `packet round-trip preserves header and payload`() {
        val payload = byteArrayOf(0x00, 0x00, 0x00, 0x01, 0x67, 0x42, 0x00, 0x1E)
        val wire = DisplayProtocol.buildPacket(
            type = DisplayProtocol.TYPE_H264_NAL,
            flags = DisplayProtocol.FLAG_CODEC_CONFIG,
            timestampLo16 = 12345,
            payload = payload
        )

        val parsed = DisplayProtocol.readPacket(ByteArrayInputStream(wire))
        assertEquals(DisplayProtocol.TYPE_H264_NAL, parsed.type)
        assertEquals(DisplayProtocol.FLAG_CODEC_CONFIG, parsed.flags)
        assertEquals(12345, parsed.timestampLo16)
        assertArrayEquals(payload, parsed.payload)
    }

    @Test
    fun `readPacket resynchronizes past leading noise bytes`() {
        val noise = byteArrayOf(0x11, 0x22, 0x55, 0x99.toByte(), 0x55) // includes partial 'U'
        val valid = DisplayProtocol.buildPacket(
            type = DisplayProtocol.TYPE_PING,
            flags = 0,
            timestampLo16 = 777,
            payload = ByteArray(0)
        )
        val combined = noise + valid
        val parsed = DisplayProtocol.readPacket(ByteArrayInputStream(combined))
        assertEquals(DisplayProtocol.TYPE_PING, parsed.type)
        assertEquals(777, parsed.timestampLo16)
        assertEquals(0, parsed.length)
    }

    @Test
    fun `parseConfig extracts codec dimensions and fps`() {
        val cfgPayload = ByteBuffer.allocate(8).order(ByteOrder.BIG_ENDIAN)
            .put(1.toByte())       // H.264
            .putShort(1280.toShort())
            .putShort(800.toShort())
            .put(60.toByte())
            .putShort(0)
            .array()

        val cfg = DisplayProtocol.parseConfig(cfgPayload, cfgPayload.size)
        assertNotNull(cfg)
        assertEquals(CodecType.H264, cfg?.codec)
        assertEquals(1280, cfg?.width)
        assertEquals(800, cfg?.height)
        assertEquals(60, cfg?.targetFps)
    }

    @Test
    fun `parseDatagram rejects corrupted magic and truncated buffer`() {
        val valid = DisplayProtocol.buildPacket(DisplayProtocol.TYPE_MJPEG_FRAME, 0, 10, byteArrayOf(1, 2, 3))
        assertNotNull(DisplayProtocol.parseDatagram(valid, valid.size))

        val badMagic = valid.copyOf()
        badMagic[0] = 0x00
        assertNull(DisplayProtocol.parseDatagram(badMagic, badMagic.size))

        assertNull(DisplayProtocol.parseDatagram(valid, 8))
    }

    @Test
    fun `buildTouchPacket clamps normalized coordinates`() {
        val pkt = DisplayProtocol.buildTouchPacket(
            action = DisplayProtocol.TOUCH_MOVE,
            pointerId = 0,
            xNorm = -0.5f,
            yNorm = 1.4f,
            extra = -3
        )
        val parsed = DisplayProtocol.parseDatagram(pkt, pkt.size)!!
        val bb = ByteBuffer.wrap(parsed.payload).order(ByteOrder.BIG_ENDIAN)
        assertEquals(DisplayProtocol.TOUCH_MOVE, bb.get())
        assertEquals(0.toByte(), bb.get())
        assertEquals(0, bb.short.toInt() and 0xFFFF)
        assertEquals(65535, bb.short.toInt() and 0xFFFF)
        assertEquals(-3, bb.short.toInt())
    }

    @Test
    fun `computeRectBounds FIT preserves 16_9 aspect ratio on 4_3 tablet`() {
        val bounds = MjpegSurfaceDecoder.computeRectBounds(
            bmpW = 1920,
            bmpH = 1080,
            canvasW = 1024,
            canvasH = 768,
            mode = ScaleMode.FIT
        )
        // dstL, dstT, dstR, dstB are indices 4..7
        assertEquals(0, bounds[4])
        assertEquals(96, bounds[5])
        assertEquals(1024, bounds[6])
        assertEquals(672, bounds[7])
    }

    @Test
    fun `computeRectBounds FILL crops proportionally without stretching`() {
        val bounds = MjpegSurfaceDecoder.computeRectBounds(
            bmpW = 1920,
            bmpH = 1080,
            canvasW = 1280,
            canvasH = 800,
            mode = ScaleMode.FILL
        )
        // 16:10 canvas crops 16:9 source horizontally (1080 * 1.6 = 1728 wide, centered at left=96)
        assertEquals(96, bounds[0])
        assertEquals(1824, bounds[2])
        assertEquals(0, bounds[4])
        assertEquals(1280, bounds[6])
        assertEquals(800, bounds[7])
    }

    @Test
    fun `buildDisplayInfoPacket encodes tablet screen dimensions`() {
        val pkt = DisplayProtocol.buildDisplayInfoPacket(1024, 600)
        val parsed = DisplayProtocol.parseDatagram(pkt, pkt.size)!!
        assertEquals(DisplayProtocol.TYPE_DISPLAY_INFO, parsed.type)
        val bb = ByteBuffer.wrap(parsed.payload).order(ByteOrder.BIG_ENDIAN)
        assertEquals(1024, bb.short.toInt() and 0xFFFF)
        assertEquals(600, bb.short.toInt() and 0xFFFF)
    }

    @Test
    fun `parseAudioConfig and buildMic packets preserve audio metadata`() {
        val cfgPayload = ByteBuffer.allocate(6).order(ByteOrder.BIG_ENDIAN)
            .putInt(48000)
            .put(2.toByte())
            .put(16.toByte())
            .array()
        val cfg = DisplayProtocol.parseAudioConfig(cfgPayload, cfgPayload.size)
        assertNotNull(cfg)
        assertEquals(48000, cfg?.sampleRate)
        assertEquals(2, cfg?.channels)
        assertEquals(16, cfg?.bitsPerSample)

        val micCfgPkt = DisplayProtocol.buildMicConfigPacket(44100, 1, 16)
        val parsedMicCfg = DisplayProtocol.parseDatagram(micCfgPkt, micCfgPkt.size)!!
        assertEquals(DisplayProtocol.TYPE_MIC_CONFIG, parsedMicCfg.type)
        val parsedCfg = DisplayProtocol.parseAudioConfig(parsedMicCfg.payload, parsedMicCfg.length)
        assertEquals(44100, parsedCfg?.sampleRate)
        assertEquals(1, parsedCfg?.channels)

        val ctrlPkt = DisplayProtocol.buildAudioCtrlPacket(
            speakerEnabled = true,
            micEnabled = false,
            winVolumeSyncEnabled = false
        )
        val parsedCtrl = DisplayProtocol.parseDatagram(ctrlPkt, ctrlPkt.size)!!
        assertEquals(DisplayProtocol.TYPE_AUDIO_CTRL, parsedCtrl.type)
        assertEquals(3, parsedCtrl.length)
        assertEquals(1.toByte(), parsedCtrl.payload[0])
        assertEquals(0.toByte(), parsedCtrl.payload[1])
        assertEquals(0.toByte(), parsedCtrl.payload[2])

        val ctrlDefaultPkt = DisplayProtocol.buildAudioCtrlPacket(
            speakerEnabled = false,
            micEnabled = true
        )
        val parsedDefaultCtrl = DisplayProtocol.parseDatagram(ctrlDefaultPkt, ctrlDefaultPkt.size)!!
        assertEquals(0.toByte(), parsedDefaultCtrl.payload[0])
        assertEquals(1.toByte(), parsedDefaultCtrl.payload[1])
        assertEquals(1.toByte(), parsedDefaultCtrl.payload[2])
    }

    @Test
    fun `displaySettings enables winVolumeSync by default`() {
        val defaults = com.example.model.DisplaySettings()
        assertEquals(true, defaults.winVolumeSyncEnabled)
        assertEquals(true, defaults.audioOutputEnabled)
        assertEquals(false, defaults.micCaptureEnabled)
        assertEquals(false, defaults.showFpsCounter)
    }

    @Test
    fun `parseConfig and parseAudioConfig reject invalid metadata bounds`() {
        val badRes = ByteBuffer.allocate(6).order(ByteOrder.BIG_ENDIAN)
            .put(2.toByte())
            .putShort(0)
            .putShort(800)
            .put(60.toByte())
            .array()
        assertNull(DisplayProtocol.parseConfig(badRes, badRes.size))

        val badAudio = ByteBuffer.allocate(6).order(ByteOrder.BIG_ENDIAN)
            .putInt(4000) // below 8000Hz minimum
            .put(2.toByte())
            .put(16.toByte())
            .array()
        assertNull(DisplayProtocol.parseAudioConfig(badAudio, badAudio.size))
    }

    @Test
    fun `frameBufferPool reuses recycled arrays across MJPEG readPacket calls`() {
        val pool = DisplayProtocol.FrameBufferPool(maxBuffers = 3)
        val wire1 = DisplayProtocol.buildPacket(DisplayProtocol.TYPE_MJPEG_FRAME, 0, 1, ByteArray(1024) { 7 })
        val pkt1 = DisplayProtocol.readPacket(ByteArrayInputStream(wire1), ByteArray(DisplayProtocol.HEADER_SIZE), pool)
        assertEquals(1024, pkt1.length)
        val recycledRef = pkt1.payload
        pool.recycle(recycledRef)

        val wire2 = DisplayProtocol.buildPacket(DisplayProtocol.TYPE_MJPEG_FRAME, 0, 2, ByteArray(512) { 9 })
        val pkt2 = DisplayProtocol.readPacket(ByteArrayInputStream(wire2), ByteArray(DisplayProtocol.HEADER_SIZE), pool)
        assertEquals(512, pkt2.length)
        assertEquals(true, pkt2.payload === recycledRef)
        assertEquals(9.toByte(), pkt2.payload[0])
    }

    @Test
    fun `extractSpsPps splits paired Annex-B codec config for MediaFormat`() {
        val sps = byteArrayOf(0x00, 0x00, 0x00, 0x01, 0x67, 0x42, 0xC0.toByte(), 0x1E)
        val pps = byteArrayOf(0x00, 0x00, 0x00, 0x01, 0x68, 0xCE.toByte(), 0x3C, 0x80.toByte())
        val combined = sps + pps
        val (parsedSps, parsedPps) = com.example.decoder.H264HardwareDecoder.extractSpsPps(combined, combined.size)
        assertArrayEquals(sps, parsedSps)
        assertArrayEquals(pps, parsedPps)
    }

    @Test
    fun `buildVideoCtrlPacket encodes clamped targetFps and preset flag`() {
        val pkt120 = DisplayProtocol.buildVideoCtrlPacket(120)
        val parsed = DisplayProtocol.parseDatagram(pkt120, pkt120.size)!!
        assertEquals(DisplayProtocol.TYPE_VIDEO_CTRL, parsed.type)
        assertEquals(2, parsed.length)
        assertEquals(120, parsed.payload[0].toInt() and 0xFF)
        assertEquals(1, parsed.payload[1].toInt() and 0xFF)

        val pktLow = DisplayProtocol.buildVideoCtrlPacket(5, highFpsPreset = false)
        val parsedLow = DisplayProtocol.parseDatagram(pktLow, pktLow.size)!!
        assertEquals(15, parsedLow.payload[0].toInt() and 0xFF)
        assertEquals(0, parsedLow.payload[1].toInt() and 0xFF)
    }

    @Test
    fun `highRefreshHelper classifies panels and picks best refresh rate`() {
        assertEquals(HighRefreshHelper.FeasibilityLevel.NATIVE_120, HighRefreshHelper.classifyFeasibility(120f))
        assertEquals(HighRefreshHelper.FeasibilityLevel.NATIVE_90, HighRefreshHelper.classifyFeasibility(90f))
        assertEquals(HighRefreshHelper.FeasibilityLevel.LIMITED_60, HighRefreshHelper.classifyFeasibility(60f))

        assertEquals(120f, HighRefreshHelper.pickBestRefreshRate(listOf(60f, 90f, 120f), 120), 0.1f)
        assertEquals(90f, HighRefreshHelper.pickBestRefreshRate(listOf(60f, 90f), 120), 0.1f)
        assertEquals(60f, HighRefreshHelper.pickBestRefreshRate(listOf(60f), 120), 0.1f)

        val mjpeg120 = HighRefreshHelper.estimateBandwidthMbps(800, 448, 120, CodecType.MJPEG, 38)
        val h264120 = HighRefreshHelper.estimateBandwidthMbps(800, 448, 120, CodecType.H264)
        assertEquals(true, mjpeg120 in 15f..30f)
        assertEquals(true, h264120 in 2f..8f)
    }

    @Test
    fun `scaleMode stretch preserves IDs cycles cleanly and maps rects without cropping`() {
        assertEquals(ScaleMode.FIT, ScaleMode.fromId(0))
        assertEquals(ScaleMode.FILL, ScaleMode.fromId(1))
        assertEquals(ScaleMode.STRETCH, ScaleMode.fromId(2))
        assertEquals(ScaleMode.STRETCH, ScaleMode.FIT.next())
        assertEquals(ScaleMode.FILL, ScaleMode.STRETCH.next())
        assertEquals(ScaleMode.FIT, ScaleMode.FILL.next())

        // 800x448 (16:9) inside 800x480 (5:3) tablet
        val stretchRects = com.example.decoder.MjpegSurfaceDecoder.computeRectBounds(
            800, 448, 800, 480, ScaleMode.STRETCH
        )
        assertArrayEquals(intArrayOf(0, 0, 800, 448, 0, 0, 800, 480), stretchRects)

        val fitRects = com.example.decoder.MjpegSurfaceDecoder.computeRectBounds(
            800, 448, 800, 480, ScaleMode.FIT
        )
        assertEquals(16, fitRects[5]) // 16px top bar
        assertEquals(464, fitRects[7]) // 16px bottom bar

        val fillRects = com.example.decoder.MjpegSurfaceDecoder.computeRectBounds(
            800, 448, 800, 480, ScaleMode.FILL
        )
        assertEquals(0, fillRects[4])
        assertEquals(800, fillRects[6])
        assertEquals(true, fillRects[0] > 0 && fillRects[2] < 800) // horizontal crop
    }

    @Test
    fun `touch mapping stays exact in FIT and STRETCH and adjusts for horizontal crop in FILL`() {
        val stretchLeft = com.example.decoder.MjpegSurfaceDecoder.mapTouchToVideoNormalized(
            0f, 240f, 800f, 480f, 800, 448, ScaleMode.STRETCH
        )
        assertEquals(0f, stretchLeft[0], 0.001f)
        assertEquals(0.5f, stretchLeft[1], 0.001f)

        val fillLeft = com.example.decoder.MjpegSurfaceDecoder.mapTouchToVideoNormalized(
            0f, 240f, 800f, 480f, 800, 448, ScaleMode.FILL
        )
        val fillCenter = com.example.decoder.MjpegSurfaceDecoder.mapTouchToVideoNormalized(
            400f, 240f, 800f, 480f, 800, 448, ScaleMode.FILL
        )
        val fillRight = com.example.decoder.MjpegSurfaceDecoder.mapTouchToVideoNormalized(
            800f, 240f, 800f, 480f, 800, 448, ScaleMode.FILL
        )
        assertEquals(0.5f, fillCenter[0], 0.001f)
        assertEquals(0.5f, fillCenter[1], 0.001f)
        assertEquals(true, fillLeft[0] in 0.02f..0.05f)
        assertEquals(true, fillRight[0] in 0.95f..0.98f)
    }

    @Test
    fun `flush decoder flag and pong echo preserve protocol framing`() {
        val cfgPayload = ByteBuffer.allocate(8).order(ByteOrder.BIG_ENDIAN)
            .put(1.toByte())
            .putShort(800.toShort())
            .putShort(448.toShort())
            .put(60.toByte())
            .putShort(0)
            .array()
        val pkt = DisplayProtocol.buildPacket(
            type = DisplayProtocol.TYPE_CONFIG,
            flags = DisplayProtocol.FLAG_FLUSH_DECODER,
            timestampLo16 = 4321,
            payload = cfgPayload
        )
        val parsed = DisplayProtocol.readPacket(ByteArrayInputStream(pkt))
        assertEquals(DisplayProtocol.TYPE_CONFIG, parsed.type)
        assertEquals(true, (parsed.flags and DisplayProtocol.FLAG_FLUSH_DECODER) != 0)
        val cfg = DisplayProtocol.parseConfig(parsed.payload, parsed.length)!!
        assertEquals(CodecType.H264, cfg.codec)
        assertEquals(800, cfg.width)
        assertEquals(448, cfg.height)

        val pong = DisplayProtocol.buildPongPacket(51234)
        val parsedPong = DisplayProtocol.readPacket(ByteArrayInputStream(pong))
        assertEquals(DisplayProtocol.TYPE_PONG, parsedPong.type)
        assertEquals(51234, parsedPong.timestampLo16)
    }
}
