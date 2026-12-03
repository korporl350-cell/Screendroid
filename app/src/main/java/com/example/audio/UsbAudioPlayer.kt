package com.example.audio

import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioTrack
import android.os.Process
import android.util.Log
import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Low-latency PCM audio output player using classic AudioTrack (API 16+ compatible).
 * Receives 16-bit signed little-endian PCM chunks from the PC over USB.
 */
class UsbAudioPlayer {

    private val running = AtomicBoolean(false)
    private val queue = ArrayBlockingQueue<ByteArray>(16)

    private var audioTrack: AudioTrack? = null
    private var playThread: Thread? = null
    private var currentInputRate = 0
    private var currentTrackRate = 0
    private var currentChannels = 0

    @Synchronized
    fun configure(sampleRate: Int, channels: Int): Boolean {
        val safeChannels = if (channels <= 1) 1 else 2
        if (running.get() &&
            currentInputRate == sampleRate &&
            currentChannels == safeChannels &&
            audioTrack != null
        ) {
            return true
        }
        stop()

        val channelConfig = if (safeChannels == 1) {
            AudioFormat.CHANNEL_OUT_MONO
        } else {
            AudioFormat.CHANNEL_OUT_STEREO
        }

        val nativeRate = try {
            AudioTrack.getNativeOutputSampleRate(AudioManager.STREAM_MUSIC)
        } catch (_: Exception) {
            44100
        }.let { if (it in 8000..48000) it else 44100 }

        val candidateRates = LinkedHashSet<Int>().apply {
            add(sampleRate)
            add(nativeRate)
            add(44100)
            add(48000)
            add(22050)
        }

        var track: AudioTrack? = null
        var chosenTrackRate = 0

        for (rate in candidateRates) {
            val minBuf = AudioTrack.getMinBufferSize(
                rate,
                channelConfig,
                AudioFormat.ENCODING_PCM_16BIT
            )
            if (minBuf <= 0) continue

            val frameBytes = safeChannels * 2
            val targetBuf = ((rate * frameBytes * 100) / 1000).coerceAtLeast(minBuf * 2)
            try {
                @Suppress("DEPRECATION")
                val candidate = AudioTrack(
                    AudioManager.STREAM_MUSIC,
                    rate,
                    channelConfig,
                    AudioFormat.ENCODING_PCM_16BIT,
                    targetBuf,
                    AudioTrack.MODE_STREAM
                )
                if (candidate.state == AudioTrack.STATE_INITIALIZED) {
                    track = candidate
                    chosenTrackRate = rate
                    break
                } else {
                    candidate.release()
                }
            } catch (e: Exception) {
                Log.w(TAG, "AudioTrack rejected $rate Hz: ${e.message}")
            }
        }

        if (track == null || chosenTrackRate <= 0) {
            Log.e(TAG, "Unsupported AudioTrack config: $sampleRate Hz, ch=$safeChannels")
            return false
        }

        currentInputRate = sampleRate
        currentTrackRate = chosenTrackRate
        currentChannels = safeChannels
        audioTrack = track
        queue.clear()
        running.set(true)

        try {
            track.play()
        } catch (e: Exception) {
            Log.e(TAG, "Failed starting AudioTrack", e)
            stop()
            return false
        }

        val inputRate = sampleRate
        val outputRate = chosenTrackRate
        val ch = safeChannels
        val thread = Thread({
            Process.setThreadPriority(Process.THREAD_PRIORITY_AUDIO)
            while (running.get()) {
                try {
                    val chunk = queue.take()
                    if (!running.get()) break
                    val outChunk = if (inputRate == outputRate) {
                        chunk
                    } else {
                        resamplePcm16(chunk, ch, inputRate, outputRate)
                    }
                    audioTrack?.write(outChunk, 0, outChunk.size)
                } catch (_: InterruptedException) {
                    break
                } catch (e: Exception) {
                    Log.w(TAG, "AudioTrack write error: ${e.message}")
                }
            }
        }, "UsbAudioPlayer")
        playThread = thread
        thread.start()
        return true
    }

    fun enqueuePcm(data: ByteArray, length: Int) {
        if (!running.get() || length <= 0) return
        val copy = if (length == data.size) data else data.copyOf(length)
        if (!queue.offer(copy)) {
            // Drop oldest packet so USB audio stays synchronized with low latency
            queue.poll()
            queue.offer(copy)
        }
    }

    @Synchronized
    fun stop() {
        running.set(false)
        queue.clear()
        playThread?.interrupt()
        playThread = null
        val track = audioTrack
        audioTrack = null
        currentInputRate = 0
        currentTrackRate = 0
        currentChannels = 0
        if (track != null) {
            try {
                track.pause()
                track.flush()
                track.stop()
            } catch (_: Exception) {
            }
            try {
                track.release()
            } catch (_: Exception) {
            }
        }
    }

    private fun resamplePcm16(src: ByteArray, channels: Int, srcRate: Int, dstRate: Int): ByteArray {
        val frameBytes = channels * 2
        val inFrames = src.size / frameBytes
        if (inFrames <= 1 || srcRate <= 0 || dstRate <= 0) return src
        val outFrames = ((inFrames.toLong() * dstRate) / srcRate).toInt().coerceAtLeast(1)
        val out = ByteArray(outFrames * frameBytes)
        val ratio = (inFrames - 1).toDouble() / maxOf(1, outFrames - 1).toDouble()

        for (i in 0 until outFrames) {
            val pos = i * ratio
            val idx0 = pos.toInt().coerceIn(0, inFrames - 1)
            val idx1 = (idx0 + 1).coerceAtMost(inFrames - 1)
            val frac = pos - idx0
            for (c in 0 until channels) {
                val off0 = (idx0 * channels + c) * 2
                val off1 = (idx1 * channels + c) * 2
                val s0 = ((src[off0].toInt() and 0xFF) or (src[off0 + 1].toInt() shl 8)).toShort().toInt()
                val s1 = ((src[off1].toInt() and 0xFF) or (src[off1 + 1].toInt() shl 8)).toShort().toInt()
                val sample = (s0 + (s1 - s0) * frac).toInt().coerceIn(-32768, 32767)
                val outOff = (i * channels + c) * 2
                out[outOff] = (sample and 0xFF).toByte()
                out[outOff + 1] = ((sample ushr 8) and 0xFF).toByte()
            }
        }
        return out
    }

    companion object {
        private const val TAG = "UsbAudioPlayer"
    }
}
