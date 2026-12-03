package com.example.transport

import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.os.BatteryManager
import java.net.Inet4Address
import java.net.NetworkInterface
import java.util.Collections

object UsbNetworkHelper {

    data class NetworkInterfaceInfo(
        val interfaceName: String,
        val ipAddress: String,
        val isUsbLike: Boolean
    )

    fun findActiveIpv4Interfaces(): List<NetworkInterfaceInfo> {
        val results = mutableListOf<NetworkInterfaceInfo>()
        try {
            val interfaces = NetworkInterface.getNetworkInterfaces() ?: return emptyList()
            for (iface in Collections.list(interfaces)) {
                if (!iface.isUp || iface.isLoopback) continue
                val name = iface.name?.lowercase() ?: continue
                val usbLike = isUsbInterfaceName(name)
                for (addr in Collections.list(iface.inetAddresses)) {
                    if (addr is Inet4Address && !addr.isLoopbackAddress) {
                        val hostAddr = addr.hostAddress ?: continue
                        results.add(NetworkInterfaceInfo(name, hostAddr, usbLike))
                    }
                }
            }
        } catch (_: Exception) {
        }
        return results.sortedByDescending { it.isUsbLike }
    }

    fun isUsbInterfaceName(name: String): Boolean {
        val lower = name.lowercase()
        return lower.startsWith("usb") ||
            lower.startsWith("rndis") ||
            lower.startsWith("ncm") ||
            lower.startsWith("eth")
    }

    fun isUsbPowerConnected(context: Context): Boolean {
        return try {
            val filter = IntentFilter(Intent.ACTION_BATTERY_CHANGED)
            val batteryStatus = context.registerReceiver(null, filter) ?: return false
            val plugged = batteryStatus.getIntExtra(BatteryManager.EXTRA_PLUGGED, -1)
            plugged == BatteryManager.BATTERY_PLUGGED_USB
        } catch (_: Exception) {
            false
        }
    }
}
