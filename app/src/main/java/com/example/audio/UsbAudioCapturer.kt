package com.example.audio

import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.media.audiofx.AcousticEchoCanceler
import android.os.Process
import android.util.Log
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Low-latency tablet microphone capturer using classic AudioRecord (API 16+ compatible)
 * with optional AcousticEchoCanceler (API 16+) when tablet speakers are also playing PC audio.
 */
class UsbAudioCapturer(
    private val onConfigReady: (sampleRate: Int, channels: Int) -> Unit,
    private val onPcmCaptured: (pcmBytes: ByteArray) -> Unit,
    private val onError: (String) -> Unit
) {
    private val running = AtomicBoolean(false)
    private var audioRecord: AudioRecord? = null
    private var echoCanceler: AcousticEchoCanceler? = null
    private var recordThread: Thread? = null

    fun isRunning(): Boolean = running.get()

    @Synchronized
    fun start() {
        if (running.get()) return

        val candidateRates = intArrayOf(44100, 16000, 22050, 8000)
        var chosenRate = 0
        var chosenMinBuf = 0
        var createdRecord: AudioRecord? = null

        for (rate in candidateRates) {
            val minBuf = AudioRecord.getMinBufferSize(
                rate,
                AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT
            )
            if (minBuf <= 0) continue

            val bufSize = (minBuf * 2).coerceAtLeast((rate * 2 * 60) / 1000)
            val sources = intArrayOf(
                MediaRecorder.AudioSource.MIC,
                MediaRecorder.AudioSource.DEFAULT
            )
            for (src in sources) {
                try {
                    val rec = AudioRecord(
                        src,
                        rate,
                        AudioFormat.CHANNEL_IN_MONO,
                        AudioFormat.ENCODING_PCM_16BIT,
                        bufSize
                    )
                    if (rec.state == AudioRecord.STATE_INITIALIZED) {
                        createdRecord = rec
                        chosenRate = rate
                        chosenMinBuf = minBuf
                        break
                    } else {
                        rec.release()
                    }
                } catch (_: SecurityException) {
                    onError("Falta el permiso de micrófono (RECORD_AUDIO)")
                    return
                } catch (_: Exception) {
                }
            }
            if (createdRecord != null) break
        }

        if (createdRecord == null) {
            onError("No se pudo inicializar el micrófono de la tablet")
            return
        }

        audioRecord = createdRecord
        // Enable API 16 hardware AcousticEchoCanceler if supported by the tablet DSP
        try {
            if (AcousticEchoCanceler.isAvailable()) {
                val aec = AcousticEchoCanceler.create(createdRecord.audioSessionId)
                if (aec != null) {
                    aec.enabled = true
                    echoCanceler = aec
                }
            }
        } catch (_: Exception) {
        }

        val chunkBytes = ((chosenRate * 2 * 20) / 1000).let { if (it % 2 == 0) it else it + 1 }
            .coerceAtLeast(640)
            .coerceAtMost(chosenMinBuf.coerceAtLeast(chunkBytesFallback(chosenRate)))

        running.set(true)
        try {
            createdRecord.startRecording()
        } catch (e: Exception) {
            stop()
            onError("Error iniciando grabación de micrófono: ${e.message}")
            return
        }

        onConfigReady(chosenRate, 1)

        val thread = Thread({
            Process.setThreadPriority(Process.THREAD_PRIORITY_AUDIO)
            val buffer = ByteArray(chunkBytes)
            try {
                while (running.get()) {
                    try {
                        val read = createdRecord.read(buffer, 0, buffer.size)
                        if (read > 0) {
                            onPcmCaptured(buffer.copyOf(read))
                        } else if (read < 0) {
                            Log.w(TAG, "AudioRecord read error code: $read")
                            break
                        }
                    } catch (_: Exception) {
                        break
                    }
                }
            } finally {
                running.set(false)
            }
        }, "UsbMicCapturer")
        recordThread = thread
        thread.start()
    }

    @Synchronized
    fun stop() {
        running.set(false)
        recordThread?.interrupt()
        recordThread = null

        val aec = echoCanceler
        echoCanceler = null
        if (aec != null) {
            try {
                aec.release()
            } catch (_: Exception) {
            }
        }

        val rec = audioRecord
        audioRecord = null
        if (rec != null) {
            try {
                rec.stop()
            } catch (_: Exception) {
            }
            try {
                rec.release()
            } catch (_: Exception) {
            }
        }
    }

    private fun chunkBytesFallback(rate: Int): Int = (rate * 2 * 20) / 1000

    companion object {
        private const val TAG = "UsbAudioCapturer"
    }
}
