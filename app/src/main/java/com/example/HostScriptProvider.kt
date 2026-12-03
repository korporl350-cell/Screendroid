package com.example

import android.content.ContentProvider
import android.content.ContentValues
import android.database.Cursor
import android.database.MatrixCursor
import android.net.Uri
import android.os.ParcelFileDescriptor
import android.provider.OpenableColumns
import java.io.File
import java.io.FileOutputStream

/**
 * Lightweight zero-permission ContentProvider (API 16+ compatible) that exposes
 * the bundled Python PC companion script for sharing/exporting via ACTION_SEND.
 */
class HostScriptProvider : ContentProvider() {

    override fun onCreate(): Boolean = true

    override fun getType(uri: Uri): String = "text/x-python"

    override fun openFile(uri: Uri, mode: String): ParcelFileDescriptor? {
        val ctx = context ?: return null
        val outFile = File(ctx.cacheDir, SCRIPT_FILENAME)
        ctx.assets.open(ASSET_PATH).use { input ->
            FileOutputStream(outFile).use { output ->
                val buf = ByteArray(8192)
                var read: Int
                while (input.read(buf).also { read = it } != -1) {
                    output.write(buf, 0, read)
                }
            }
        }
        return ParcelFileDescriptor.open(outFile, ParcelFileDescriptor.MODE_READ_ONLY)
    }

    override fun query(
        uri: Uri,
        projection: Array<out String>?,
        selection: String?,
        selectionArgs: Array<out String>?,
        sortOrder: String?
    ): Cursor {
        val cols = projection ?: arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE)
        val cursor = MatrixCursor(cols)
        val ctx = context
        val size = try {
            ctx?.assets?.open(ASSET_PATH)?.use { it.available().toLong() } ?: 0L
        } catch (_: Exception) {
            0L
        }
        val row = Array<Any?>(cols.size) { idx ->
            when (cols[idx]) {
                OpenableColumns.DISPLAY_NAME -> SCRIPT_FILENAME
                OpenableColumns.SIZE -> size
                else -> null
            }
        }
        cursor.addRow(row)
        return cursor
    }

    override fun insert(uri: Uri, values: ContentValues?): Uri? = null
    override fun delete(uri: Uri, selection: String?, selectionArgs: Array<out String>?): Int = 0
    override fun update(
        uri: Uri,
        values: ContentValues?,
        selection: String?,
        selectionArgs: Array<out String>?
    ): Int = 0

    companion object {
        const val SCRIPT_FILENAME = "usb_display_host.py"
        const val ASSET_PATH = "pc_host/usb_display_host.py"

        fun buildScriptUri(packageName: String): Uri =
            Uri.parse("content://$packageName.scriptprovider/$SCRIPT_FILENAME")
    }
}
