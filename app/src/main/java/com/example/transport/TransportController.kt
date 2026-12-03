package com.example.transport

import android.hardware.usb.UsbAccessory
import android.hardware.usb.UsbManager
import android.os.ParcelFileDescriptor
import android.os.Process
import android.util.Log
import com.example.model.TransportType
import com.example.protocol.DisplayProtocol
import java.io.BufferedInputStream
import java.io.EOFException
import java.io.FileInputStream
import java.io.FileOutputStream
import java.io.IOException
import java.io.InputStream
import java.io.OutputStream
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.net.Socket
import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Multi-transport USB receiver supporting:
 * 1. USB Open Accessory (AOA 2.0) direct bulk endpoints
 * 2. TCP server for `adb forward tcp:<port> tcp:<port>` and USB RNDIS
 * 3. UDP datagram receiver for ultra-low-latency USB RNDIS streams
 */
class TransportController(
    private val callbacks: Callbacks,
    private val videoFramePool: DisplayProtocol.FrameBufferPool? = null
) {
    interface Callbacks {
        fun onListeningStarted(port: Int)
        fun onClientConnected(transport: TransportType, details: String?)
        fun onPacketReceived(packet: DisplayProtocol.Packet, transport: TransportType)
        fun onClientDisconnected(transport: TransportType, reason: String?)
        fun onTransportError(message: String)
    }

    private val running = AtomicBoolean(false)
    private val writeQueue = ArrayBlockingQueue<ByteArray>(96)

    private var serverSocket: ServerSocket? = null
    private var udpSocket: DatagramSocket? = null
    private var activeTcpSocket: Socket? = null
    private var activeOutputStream: OutputStream? = null

    private var aoaDescriptor: ParcelFileDescriptor? = null
    private var activeAccessory: UsbAccessory? = null

    private var tcpAcceptThread: Thread? = null
    private var udpReceiveThread: Thread? = null
    private var aoaReadThread: Thread? = null
    private var writeThread: Thread? = null

    private var currentPort: Int = 27183
    private var currentUdpEnabled: Boolean = true

    fun startListening(port: Int, udpEnabled: Boolean) {
        if (running.get() && currentPort == port && currentUdpEnabled == udpEnabled) {
            return
        }
        stopAll()
        currentPort = port
        currentUdpEnabled = udpEnabled
        running.set(true)

        startWriteThread()
        startTcpServer(port)
        if (udpEnabled) {
            startUdpServer(port)
        }
        callbacks.onListeningStarted(port)
    }

    fun attachUsbAccessory(usbManager: UsbManager, accessory: UsbAccessory) {
        if (activeAccessory == accessory && aoaDescriptor != null) return

        closeAoaInternal()

        val pfd = try {
            usbManager.openAccessory(accessory)
        } catch (e: Exception) {
            Log.e(TAG, "openAccessory failed", e)
            callbacks.onTransportError("No se pudo abrir el accesorio USB: ${e.message}")
            null
        } ?: return

        activeAccessory = accessory
        aoaDescriptor = pfd
        val fd = pfd.fileDescriptor
        val input = BufferedInputStream(FileInputStream(fd), 262144)
        val output = FileOutputStream(fd)
        synchronized(this) {
            activeOutputStream = output
        }

        val label = listOfNotNull(accessory.manufacturer, accessory.model)
            .joinToString(" ")
            .ifBlank { "USB Accessory" }
        callbacks.onClientConnected(TransportType.USB_AOA, label)

        val thread = Thread({
            Process.setThreadPriority(Process.THREAD_PRIORITY_URGENT_DISPLAY)
            readLoop(input, TransportType.USB_AOA)
            closeAoaInternal()
            callbacks.onClientDisconnected(TransportType.USB_AOA, "Cable USB AOA desconectado")
        }, "UsbAoaReader")
        aoaReadThread = thread
        thread.start()
    }

    fun detachUsbAccessory(accessory: UsbAccessory?) {
        if (accessory == null || accessory == activeAccessory) {
            closeAoaInternal()
            callbacks.onClientDisconnected(TransportType.USB_AOA, "Accesorio USB retirado")
        }
    }

    fun sendPacket(bytes: ByteArray, droppableIfBusy: Boolean = false) {
        if (!running.get()) return
        synchronized(this) {
            if (activeOutputStream == null) return
        }
        if (droppableIfBusy) {
            writeQueue.offer(bytes)
        } else {
            if (!writeQueue.offer(bytes)) {
                writeQueue.poll()
                writeQueue.offer(bytes)
            }
        }
    }

    fun stopAll() {
        running.set(false)
        writeQueue.clear()

        closeTcpClientInternal()
        closeAoaInternal()

        try {
            serverSocket?.close()
        } catch (_: Exception) {
        }
        serverSocket = null

        try {
            udpSocket?.close()
        } catch (_: Exception) {
        }
        udpSocket = null

        tcpAcceptThread?.interrupt()
        udpReceiveThread?.interrupt()
        writeThread?.interrupt()
        tcpAcceptThread = null
        udpReceiveThread = null
        writeThread = null
    }

    private fun startTcpServer(port: Int) {
        val thread = Thread({
            try {
                val ss = ServerSocket()
                ss.reuseAddress = true
                ss.bind(InetSocketAddress(port))
                serverSocket = ss

                while (running.get() && !ss.isClosed) {
                    val client = ss.accept()
                    handleTcpClient(client)
                }
            } catch (e: Exception) {
                if (running.get()) {
                    Log.e(TAG, "TCP server error on port $port", e)
                    callbacks.onTransportError("Error servidor TCP puerto $port: ${e.message}")
                }
            }
        }, "UsbTcpAccept")
        tcpAcceptThread = thread
        thread.start()
    }

    private fun handleTcpClient(client: Socket) {
        closeTcpClientInternal()
        try {
            client.tcpNoDelay = true
            client.receiveBufferSize = 512 * 1024
            client.soTimeout = 0
        } catch (_: Exception) {
        }

        val remoteAddr = client.inetAddress
        val transport = if (remoteAddr != null && remoteAddr.isLoopbackAddress) {
            TransportType.ADB_FORWARD_TCP
        } else {
            TransportType.USB_RNDIS_TCP
        }

        activeTcpSocket = client
        val output = try {
            client.getOutputStream()
        } catch (_: Exception) {
            null
        }
        synchronized(this) {
            if (aoaDescriptor == null) {
                activeOutputStream = output
            }
        }

        callbacks.onClientConnected(transport, remoteAddr?.hostAddress)

        val readerThread = Thread({
            Process.setThreadPriority(Process.THREAD_PRIORITY_URGENT_DISPLAY)
            try {
                val input = BufferedInputStream(client.getInputStream(), 262144)
                readLoop(input, transport)
            } catch (_: Exception) {
            } finally {
                val wasActive = closeTcpClientIfMatches(client)
                if (wasActive) {
                    callbacks.onClientDisconnected(transport, "Sesión TCP finalizada")
                }
            }
        }, "UsbTcpReader")
        readerThread.start()
    }

    private fun startUdpServer(port: Int) {
        val thread = Thread({
            Process.setThreadPriority(Process.THREAD_PRIORITY_URGENT_DISPLAY)
            try {
                val ds = DatagramSocket(null)
                ds.reuseAddress = true
                ds.receiveBufferSize = 512 * 1024
                ds.bind(InetSocketAddress(port))
                udpSocket = ds

                val buf = ByteArray(65535)
                val packet = DatagramPacket(buf, buf.size)
                var announced = false

                while (running.get() && !ds.isClosed) {
                    ds.receive(packet)
                    val parsed = DisplayProtocol.parseDatagram(packet.data, packet.length)
                    if (parsed != null) {
                        if (!announced) {
                            announced = true
                            callbacks.onClientConnected(
                                TransportType.USB_UDP,
                                packet.address?.hostAddress
                            )
                        }
                        callbacks.onPacketReceived(parsed, TransportType.USB_UDP)
                    }
                }
            } catch (e: Exception) {
                if (running.get()) {
                    Log.w(TAG, "UDP listener stopped: ${e.message}")
                }
            }
        }, "UsbUdpReader")
        udpReceiveThread = thread
        thread.start()
    }

    private fun startWriteThread() {
        val thread = Thread({
            while (running.get()) {
                try {
                    val data = writeQueue.take()
                    val out = synchronized(this) { activeOutputStream } ?: continue
                    out.write(data)
                    out.flush()
                } catch (_: InterruptedException) {
                    break
                } catch (_: IOException) {
                    // Active output stream closed; ignore until reconnect
                }
            }
        }, "UsbBackchannelWriter")
        writeThread = thread
        thread.start()
    }

    private fun readLoop(input: InputStream, transport: TransportType) {
        val headerScratch = ByteArray(DisplayProtocol.HEADER_SIZE)
        while (running.get()) {
            try {
                val packet = DisplayProtocol.readPacket(input, headerScratch, videoFramePool)
                if (packet.type == DisplayProtocol.TYPE_DISCONNECT) {
                    break
                }
                callbacks.onPacketReceived(packet, transport)
            } catch (_: EOFException) {
                break
            } catch (e: IOException) {
                if (running.get()) {
                    Log.w(TAG, "Stream read ended ($transport): ${e.message}")
                }
                break
            }
        }
    }

    private fun closeTcpClientIfMatches(expected: Socket): Boolean {
        val matched: Boolean
        synchronized(this) {
            matched = activeTcpSocket === expected
            if (matched) {
                activeTcpSocket = null
                if (aoaDescriptor == null) {
                    activeOutputStream = null
                }
            }
        }
        try {
            expected.close()
        } catch (_: Exception) {
        }
        return matched
    }

    private fun closeTcpClientInternal() {
        val sock: Socket?
        synchronized(this) {
            sock = activeTcpSocket
            activeTcpSocket = null
            if (aoaDescriptor == null) {
                activeOutputStream = null
            }
        }
        if (sock != null) {
            try {
                sock.close()
            } catch (_: Exception) {
            }
        }
    }

    private fun closeAoaInternal() {
        activeAccessory = null
        val pfd = aoaDescriptor
        aoaDescriptor = null
        synchronized(this) {
            if (activeTcpSocket != null) {
                activeOutputStream = try {
                    activeTcpSocket?.getOutputStream()
                } catch (_: Exception) {
                    null
                }
            } else {
                activeOutputStream = null
            }
        }
        if (pfd != null) {
            try {
                pfd.close()
            } catch (_: Exception) {
            }
        }
        aoaReadThread?.interrupt()
        aoaReadThread = null
    }

    companion object {
        private const val TAG = "TransportController"
    }
}
