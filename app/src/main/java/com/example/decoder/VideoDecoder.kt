package com.example.decoder

import android.view.SurfaceHolder
import com.example.model.ScaleMode

interface VideoDecoder {
    fun attachSurface(holder: SurfaceHolder, width: Int, height: Int)
    fun setScaleMode(scaleMode: ScaleMode)
    fun decodeFrame(data: ByteArray, length: Int, flags: Int, presentationTimeUs: Long)
    fun flush()
    fun release()
}
