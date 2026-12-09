package com.example.decoder

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Rect
import android.os.Build
import android.os.Process
import android.view.SurfaceHolder
import com.example.model.ScaleMode
import com.example.protocol.DisplayProtocol
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference
import java.util.concurrent.locks.ReentrantLock

/**
 * Low-latency MJPEG decoder for legacy Android 4.1/4.2 (API 16+) tablets:
 * - Uses 16-bit RGB_565 bitmaps to cut memory bandwidth in half vs ARGB_8888.
 * - Uses a single-slot latest-frame conflating mailbox on a dedicated display-priority
 *   worker thread so slow frames never cause input/video queue lag.
 * - Reuses mutable bitmaps (inBitmap) on API 19+ and pooled byte buffers on API 16+
 *   to avoid Dalvik GC pauses and double-decode errors.
 */
class MjpegSurfaceDecoder(
    private val onFrameRendered: () -> Unit,
    private val framePool: DisplayProtocol.FrameBufferPool? = null
) : VideoDecoder {

    private class FrameSlot(val data: ByteArray, val length: Int)

    private val stateLock = Any()
    private val latestFrame = AtomicReference<FrameSlot?>(null)
    private val running = AtomicBoolean(true)
    private val wakeLock = ReentrantLock()
    private val wakeCondition = wakeLock.newCondition()

    @Volatile
    private var surfaceHolder: SurfaceHolder? = null
    @Volatile
    private var scaleMode: ScaleMode = ScaleMode.FIT
    private var reusableBitmap: Bitmap? = null
    private var inBitmapSupported: Boolean = Build.VERSION.SDK_INT >= 19
    private var inBitmapFailures: Int = 0

    private val fastPaint = Paint().apply {
        isFilterBitmap = false
        isDither = false
    }
    private val reusableOpts = BitmapFactory.Options().apply {
        inMutable = true
        inPreferredConfig = Bitmap.Config.RGB_565
        @Suppress("DEPRECATION")
        inDither = false
        inSampleSize = 1
    }
    private val fallbackOpts = BitmapFactory.Options().apply {
        inMutable = true
        inPreferredConfig = Bitmap.Config.RGB_565
        @Suppress("DEPRECATION")
        inDither = false
        inSampleSize = 1
    }
    private val srcRect = Rect()
    private val dstRect = Rect()

    private val workerThread = Thread({
        Process.setThreadPriority(Process.THREAD_PRIORITY_URGENT_DISPLAY)
        try {
            while (running.get()) {
                val slot = latestFrame.getAndSet(null)
                if (slot == null) {
                    wakeLock.lock()
                    try {
                        if (running.get() && latestFrame.get() == null) {
                            try {
                                wakeCondition.await(50L, TimeUnit.MILLISECONDS)
                            } catch (_: InterruptedException) {
                                break
                            }
                        }
                    } finally {
                        wakeLock.unlock()
                    }
                    continue
                }
                renderFrame(slot.data, slot.length)
            }
        } finally {
            reusableBitmap?.recycle()
            reusableBitmap = null
        }
    }, "MjpegTurboDecoder").apply { start() }

    override fun attachSurface(holder: SurfaceHolder, width: Int, height: Int) {
        synchronized(stateLock) {
            surfaceHolder = holder
        }
    }

    override fun setScaleMode(scaleMode: ScaleMode) {
        synchronized(stateLock) {
            this.scaleMode = scaleMode
        }
    }

    override fun decodeFrame(data: ByteArray, length: Int, flags: Int, presentationTimeUs: Long) {
        if (length <= 0 || !running.get()) {
            framePool?.recycle(data)
            return
        }
        // Conflating single-slot mailbox: drops any older unrendered frame immediately
        val evicted = latestFrame.getAndSet(FrameSlot(data, length))
        if (evicted != null) {
            framePool?.recycle(evicted.data)
        }
        wakeLock.lock()
        try {
            wakeCondition.signal()
        } finally {
            wakeLock.unlock()
        }
    }

    private fun renderFrame(data: ByteArray, length: Int) {
        val bitmap = try {
            decodeJpegRgb565(data, length)
        } finally {
            framePool?.recycle(data)
        } ?: return

        val holder: SurfaceHolder?
        val activeScale: ScaleMode
        synchronized(stateLock) {
            holder = surfaceHolder
            activeScale = scaleMode
        }
        if (!running.get() || holder == null) {
            if (bitmap !== reusableBitmap) bitmap.recycle()
            return
        }
        val surface = holder.surface
        if (surface == null || !surface.isValid) {
            if (bitmap !== reusableBitmap) bitmap.recycle()
            return
        }

        var canvas: Canvas? = null
        try {
            canvas = holder.lockCanvas()
            if (canvas != null) {
                val cw = canvas.width
                val ch = canvas.height
                val bw = bitmap.width
                val bh = bitmap.height
                if (cw == bw && ch == bh) {
                    // Zero-overdraw 1:1 blit: SurfaceFlinger scales the Surface on GPU hardware
                    canvas.drawBitmap(bitmap, 0f, 0f, null)
                } else {
                    canvas.drawColor(Color.BLACK)
                    computeRects(bw, bh, cw, ch, activeScale, srcRect, dstRect)
                    canvas.drawBitmap(bitmap, srcRect, dstRect, fastPaint)
                }
                onFrameRendered()
            }
        } catch (_: Exception) {
        } finally {
            if (canvas != null) {
                try {
                    holder.unlockCanvasAndPost(canvas)
                } catch (_: Exception) {
                }
            }
            if (!inBitmapSupported && bitmap !== reusableBitmap && !bitmap.isRecycled) {
                bitmap.recycle()
            }
        }
    }

    override fun flush() {
        val pending = latestFrame.getAndSet(null)
        if (pending != null) {
            framePool?.recycle(pending.data)
        }
        framePool?.clear()
    }

    override fun release() {
        running.set(false)
        synchronized(stateLock) {
            surfaceHolder = null
        }
        val pending = latestFrame.getAndSet(null)
        if (pending != null) {
            framePool?.recycle(pending.data)
        }
        wakeLock.lock()
        try {
            wakeCondition.signalAll()
        } finally {
            wakeLock.unlock()
        }
        workerThread.interrupt()
    }

    private fun decodeJpegRgb565(data: ByteArray, length: Int): Bitmap? {
        if (!inBitmapSupported) {
            return try {
                BitmapFactory.decodeByteArray(data, 0, length, fallbackOpts)
            } catch (_: OutOfMemoryError) {
                null
            }
        }

        val existing = reusableBitmap
        reusableOpts.inBitmap = if (existing != null && !existing.isRecycled) existing else null
        return try {
            val bmp = BitmapFactory.decodeByteArray(data, 0, length, reusableOpts)
            if (bmp != null) {
                reusableBitmap = bmp
                inBitmapFailures = 0
            }
            bmp
        } catch (_: IllegalArgumentException) {
            val hadExisting = existing != null && existing.width > 0
            reusableBitmap?.recycle()
            reusableBitmap = null
            reusableOpts.inBitmap = null
            if (hadExisting) {
                inBitmapFailures++
                if (inBitmapFailures >= 2 || Build.VERSION.SDK_INT < 19) {
                    inBitmapSupported = false
                }
            }
            try {
                val bmp = BitmapFactory.decodeByteArray(data, 0, length, fallbackOpts)
                if (bmp != null && inBitmapSupported) {
                    reusableBitmap = bmp
                }
                bmp
            } catch (_: OutOfMemoryError) {
                null
            }
        } catch (_: OutOfMemoryError) {
            reusableBitmap?.recycle()
            reusableBitmap = null
            reusableOpts.inBitmap = null
            null
        }
    }

    companion object {
        internal fun computeRectBounds(
            bmpW: Int,
            bmpH: Int,
            canvasW: Int,
            canvasH: Int,
            mode: ScaleMode
        ): IntArray {
            var srcL = 0
            var srcT = 0
            var srcR = bmpW
            var srcB = bmpH
            var dstL = 0
            var dstT = 0
            var dstR = canvasW
            var dstB = canvasH

            if (bmpW <= 0 || bmpH <= 0 || canvasW <= 0 || canvasH <= 0) {
                return intArrayOf(srcL, srcT, srcR, srcB, dstL, dstT, dstR, dstB)
            }
            val bmpAspect = bmpW.toFloat() / bmpH.toFloat()
            val canvasAspect = canvasW.toFloat() / canvasH.toFloat()

            when (mode) {
                ScaleMode.FIT -> {
                    if (bmpAspect > canvasAspect) {
                        val drawH = (canvasW / bmpAspect).toInt()
                        val top = (canvasH - drawH) / 2
                        dstL = 0; dstT = top; dstR = canvasW; dstB = top + drawH
                    } else {
                        val drawW = (canvasH * bmpAspect).toInt()
                        val left = (canvasW - drawW) / 2
                        dstL = left; dstT = 0; dstR = left + drawW; dstB = canvasH
                    }
                }
                ScaleMode.FILL -> {
                    if (bmpAspect > canvasAspect) {
                        val cropW = (bmpH * canvasAspect).toInt()
                        val left = (bmpW - cropW) / 2
                        srcL = left; srcT = 0; srcR = left + cropW; srcB = bmpH
                    } else {
                        val cropH = (bmpW / canvasAspect).toInt()
                        val top = (bmpH - cropH) / 2
                        srcL = 0; srcT = top; srcR = bmpW; srcB = top + cropH
                    }
                }
                ScaleMode.STRETCH -> {
                    // Full source bitmap mapped edge-to-edge to full canvas (0 cropping, 0 bars)
                    srcL = 0; srcT = 0; srcR = bmpW; srcB = bmpH
                    dstL = 0; dstT = 0; dstR = canvasW; dstB = canvasH
                }
            }
            return intArrayOf(srcL, srcT, srcR, srcB, dstL, dstT, dstR, dstB)
        }

        /**
         * Maps raw view touch coordinates to normalized [0, 1] desktop coordinates,
         * accounting for proportional center-cropping in [ScaleMode.FILL].
         */
        internal fun mapTouchToVideoNormalized(
            touchX: Float,
            touchY: Float,
            viewW: Float,
            viewH: Float,
            videoW: Int,
            videoH: Int,
            mode: ScaleMode
        ): FloatArray {
            val safeW = if (viewW > 0f) viewW else 1f
            val safeH = if (viewH > 0f) viewH else 1f
            val rawX = (touchX / safeW).coerceIn(0f, 1f)
            val rawY = (touchY / safeH).coerceIn(0f, 1f)

            if (mode != ScaleMode.FILL || videoW <= 0 || videoH <= 0) {
                return floatArrayOf(rawX, rawY)
            }
            val videoAspect = videoW.toFloat() / videoH.toFloat()
            val viewAspect = safeW / safeH
            return if (videoAspect > viewAspect) {
                val visibleFrac = (viewAspect / videoAspect).coerceIn(0.01f, 1f)
                val offset = (1f - visibleFrac) * 0.5f
                floatArrayOf((offset + rawX * visibleFrac).coerceIn(0f, 1f), rawY)
            } else if (viewAspect > videoAspect) {
                val visibleFrac = (videoAspect / viewAspect).coerceIn(0.01f, 1f)
                val offset = (1f - visibleFrac) * 0.5f
                floatArrayOf(rawX, (offset + rawY * visibleFrac).coerceIn(0f, 1f))
            } else {
                floatArrayOf(rawX, rawY)
            }
        }

        internal fun computeRects(
            bmpW: Int,
            bmpH: Int,
            canvasW: Int,
            canvasH: Int,
            mode: ScaleMode,
            outSrc: Rect,
            outDst: Rect
        ) {
            val b = computeRectBounds(bmpW, bmpH, canvasW, canvasH, mode)
            outSrc.set(b[0], b[1], b[2], b[3])
            outDst.set(b[4], b[5], b[6], b[7])
        }
    }
}
