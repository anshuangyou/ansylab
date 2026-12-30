package com.ansylab.vision

import android.Manifest
import android.annotation.SuppressLint
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothManager
import android.bluetooth.le.ScanCallback
import android.bluetooth.le.ScanFilter
import android.bluetooth.le.ScanResult
import android.bluetooth.le.ScanSettings
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.os.Build
import android.os.ParcelUuid
import android.os.SystemClock
import androidx.core.content.ContextCompat
import org.json.JSONArray
import org.json.JSONObject
import java.util.Locale
import java.util.UUID
import java.util.concurrent.atomic.AtomicReference

internal interface BluetoothLink {
    fun close(wait: Boolean)
}

/** 蓝牙扫描、权限辅助、经典 SPP 与 BLE 连接的单例门面。 */
@SuppressLint("MissingPermission")
object BluetoothHub {
    private val lock = Any()
    private var active: BluetoothLink? = null
    private var activeGeneration = 0

    fun adapter(ctx: Context): BluetoothAdapter? =
        (ctx.getSystemService(Context.BLUETOOTH_SERVICE) as? BluetoothManager)?.adapter

    fun available(ctx: Context): Boolean = adapter(ctx) != null

    fun hasConnectPermission(ctx: Context): Boolean {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            return ContextCompat.checkSelfPermission(ctx, Manifest.permission.BLUETOOTH_CONNECT) ==
                PackageManager.PERMISSION_GRANTED
        }
        return true
    }

    fun hasScanPermission(ctx: Context): Boolean {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            return ContextCompat.checkSelfPermission(ctx, Manifest.permission.BLUETOOTH_SCAN) ==
                PackageManager.PERMISSION_GRANTED &&
                ContextCompat.checkSelfPermission(ctx, Manifest.permission.BLUETOOTH_CONNECT) ==
                PackageManager.PERMISSION_GRANTED
        }
        return ContextCompat.checkSelfPermission(ctx, Manifest.permission.ACCESS_FINE_LOCATION) ==
            PackageManager.PERMISSION_GRANTED
    }

    fun enabled(ctx: Context): Boolean = try {
        adapter(ctx)?.isEnabled == true
    } catch (_: Throwable) {
        false
    }

    private fun closeActive(wait: Boolean) {
        val link = synchronized(lock) {
            val current = active
            active = null
            activeGeneration = 0
            current
        }
        if (link != null) {
            try {
                link.close(wait)
            } catch (t: Throwable) {
                PyBridge.log("[bt] 关闭连接失败: ${t.message}")
            }
        }
    }

    fun endSession(generation: Int, wait: Boolean) {
        val link = synchronized(lock) {
            if (activeGeneration != generation) return
            val current = active
            active = null
            activeGeneration = 0
            current
        }
        if (link != null) {
            try {
                link.close(wait)
            } catch (t: Throwable) {
                PyBridge.log("[bt] 结束蓝牙会话失败: ${t.message}")
            }
        }
    }

    // ------------------------------------------------------------------ 扫描 / 配对

    private class DeviceEntry(
        val address: String,
        var name: String = "",
        var rssi: Int = -127,
        var ble: Boolean = false,
        var classic: Boolean = false,
        var bonded: Boolean = false,
    )

    private fun safeName(device: BluetoothDevice): String = try {
        device.name.orEmpty()
    } catch (_: Throwable) {
        ""
    }

    private fun typeName(ble: Boolean, classic: Boolean): String = when {
        ble && classic -> "dual"
        ble -> "ble"
        classic -> "classic"
        else -> "unknown"
    }

    private fun deviceTypeName(type: Int): String = when (type) {
        BluetoothDevice.DEVICE_TYPE_CLASSIC -> "classic"
        BluetoothDevice.DEVICE_TYPE_LE -> "ble"
        BluetoothDevice.DEVICE_TYPE_DUAL -> "dual"
        else -> "unknown"
    }

    private fun bluetoothError(message: String): String =
        JSONObject().put("error", message).toString()

    fun listBonded(ctx: Context): String {
        if (!hasConnectPermission(ctx)) return bluetoothError("缺少蓝牙连接权限")
        val adapter = adapter(ctx) ?: return bluetoothError("本机没有蓝牙适配器")
        if (!adapter.isEnabled) return bluetoothError("蓝牙未开启")
        val arr = JSONArray()
        try {
            for (d in adapter.bondedDevices.orEmpty()) {
                val o = JSONObject()
                o.put("name", safeName(d))
                o.put("address", d.address)
                o.put("type", deviceTypeName(d.type))
                o.put("bonded", true)
                arr.put(o)
            }
        } catch (e: SecurityException) {
            return bluetoothError("缺少蓝牙权限")
        } catch (t: Throwable) {
            return bluetoothError("读取已配对设备失败: ${t.message}")
        }
        return arr.toString()
    }

    fun scan(
        ctx: Context,
        generation: Int,
        durationMs: Int,
        serviceUuidsJson: String,
    ): String {
        if (!hasScanPermission(ctx)) return bluetoothError("缺少蓝牙扫描权限")
        val adapter = adapter(ctx) ?: return bluetoothError("本机没有蓝牙适配器")
        if (!adapter.isEnabled) return bluetoothError("蓝牙未开启")
        val devices = LinkedHashMap<String, DeviceEntry>()
        val mapLock = Any()

        fun merge(
            address: String?,
            name: String?,
            rssi: Int,
            ble: Boolean,
            classic: Boolean,
            bonded: Boolean,
        ) {
            if (address.isNullOrBlank()) return
            synchronized(mapLock) {
                val key = address.uppercase(Locale.US)
                val e = devices.getOrPut(key) { DeviceEntry(key) }
                val newName = name
                if (!newName.isNullOrBlank()) e.name = newName
                if (rssi > -127 && rssi > e.rssi) e.rssi = rssi
                if (ble) e.ble = true
                if (classic) e.classic = true
                if (bonded) e.bonded = true
            }
        }

        val scanError = AtomicReference("")
        val bleCallback = object : ScanCallback() {
            override fun onScanResult(callbackType: Int, result: ScanResult) {
                val record = result.scanRecord
                var name = record?.deviceName
                if (name.isNullOrBlank()) name = safeName(result.device)
                val bonded = try {
                    result.device.bondState == BluetoothDevice.BOND_BONDED
                } catch (_: Throwable) {
                    false
                }
                merge(result.device.address, name, result.rssi, true, false, bonded)
            }

            override fun onBatchScanResults(results: MutableList<ScanResult>) {
                for (r in results) onScanResult(ScanSettings.CALLBACK_TYPE_ALL_MATCHES, r)
            }

            override fun onScanFailed(errorCode: Int) {
                scanError.set("BLE 扫描失败（错误码 $errorCode）")
            }
        }

        val classicReceiver = object : BroadcastReceiver() {
            @Suppress("DEPRECATION")
            override fun onReceive(context: Context, intent: Intent) {
                when (intent.action) {
                    BluetoothDevice.ACTION_FOUND -> {
                        val device: BluetoothDevice? = intent.getParcelableExtra(BluetoothDevice.EXTRA_DEVICE)
                        if (device != null) {
                            val rssi = intent.getShortExtra(BluetoothDevice.EXTRA_RSSI, Short.MIN_VALUE).toInt()
                            merge(
                                device.address, safeName(device), rssi, false, true,
                                device.bondState == BluetoothDevice.BOND_BONDED
                            )
                        }
                    }
                }
            }
        }

        val scanner = try {
            adapter.bluetoothLeScanner
        } catch (_: Throwable) {
            null
        }
        val filters = ArrayList<ScanFilter>()
        try {
            val arr = JSONArray(serviceUuidsJson.ifBlank { "[]" })
            for (i in 0 until arr.length()) {
                val text = arr.optString(i, "").trim()
                if (text.isNotEmpty()) {
                    val uuid = parseUuid(text) ?: continue
                    filters.add(ScanFilter.Builder().setServiceUuid(ParcelUuid(uuid)).build())
                }
            }
        } catch (_: Throwable) {
        }
        val settings = ScanSettings.Builder()
            .setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY)
            .build()

        var bleStarted = false
        var classicStarted = false
        var registered = false
        try {
            if (scanner != null) {
                try {
                    scanner.startScan(filters, settings, bleCallback)
                    bleStarted = true
                } catch (t: Throwable) {
                    scanError.set("无法启动 BLE 扫描: ${t.message}")
                }
            }
            val filter = IntentFilter().apply {
                addAction(BluetoothDevice.ACTION_FOUND)
                addAction(BluetoothAdapter.ACTION_DISCOVERY_FINISHED)
            }
            try {
                ContextCompat.registerReceiver(
                    ctx.applicationContext, classicReceiver, filter,
                    ContextCompat.RECEIVER_EXPORTED
                )
                registered = true
            } catch (_: Throwable) {
            }
            try {
                if (adapter.isDiscovering) adapter.cancelDiscovery()
                classicStarted = adapter.startDiscovery()
            } catch (_: Throwable) {
                classicStarted = false
            }

            val deadline = SystemClock.uptimeMillis() + durationMs.coerceIn(100, 30000)
            while (SystemClock.uptimeMillis() < deadline) {
                if (PyBridge.shouldStop() || PyBridge.sessionGen() != generation) break
                try {
                    Thread.sleep(50)
                } catch (_: InterruptedException) {
                    break
                }
            }
        } finally {
            if (bleStarted) {
                runCatching { scanner?.stopScan(bleCallback) }
            }
            if (classicStarted) {
                runCatching { adapter.cancelDiscovery() }
            }
            if (registered) {
                runCatching { ctx.applicationContext.unregisterReceiver(classicReceiver) }
            }
        }

        val out = synchronized(mapLock) {
            devices.values.sortedByDescending { it.rssi }
        }
        val failure = scanError.get()
        if (out.isEmpty() && failure.isNotEmpty()) {
            return bluetoothError(failure)
        }
        val arr = JSONArray()
        for (e in out) {
            if (e.name.isBlank()) continue
            val o = JSONObject()
            o.put("name", e.name)
            o.put("address", e.address)
            o.put("rssi", e.rssi)
            o.put("type", typeName(e.ble, e.classic))
            o.put("bonded", e.bonded)
            arr.put(o)
        }
        return arr.toString()
    }

    fun pair(ctx: Context, generation: Int, address: String, timeoutMs: Int): String {
        if (!hasConnectPermission(ctx)) return "缺少蓝牙连接权限"
        val adapter = adapter(ctx) ?: return "本机没有蓝牙适配器"
        if (!adapter.isEnabled) return "蓝牙未开启"
        val device = try {
            adapter.getRemoteDevice(address.uppercase(Locale.US))
        } catch (e: IllegalArgumentException) {
            return "蓝牙地址无效: $address"
        }
        if (device.bondState == BluetoothDevice.BOND_BONDED) return ""
        val started = try {
            device.createBond()
        } catch (e: SecurityException) {
            return "缺少蓝牙权限"
        } catch (e: Throwable) {
            return "发起配对失败: ${e.message ?: e.javaClass.simpleName}"
        }
        if (!started && device.bondState != BluetoothDevice.BOND_BONDING) {
            return "发起配对失败"
        }
        val deadline = SystemClock.uptimeMillis() + timeoutMs.coerceAtLeast(1000)
        var bondingSeen = false
        while (SystemClock.uptimeMillis() < deadline) {
            val state = try {
                device.bondState
            } catch (_: Throwable) {
                BluetoothDevice.BOND_NONE
            }
            if (state == BluetoothDevice.BOND_BONDED) return ""
            if (state == BluetoothDevice.BOND_BONDING) bondingSeen = true
            if (bondingSeen && state == BluetoothDevice.BOND_NONE) return "配对已取消或被拒绝"
            if (PyBridge.shouldStop() || PyBridge.sessionGen() != generation) return "配对已取消"
            try {
                Thread.sleep(50)
            } catch (_: InterruptedException) {
                return "配对已取消"
            }
        }
        return "配对超时（可能需要在系统弹窗中确认）"
    }

    // ------------------------------------------------------------------ 经典 SPP

    fun openClassic(
        ctx: Context,
        generation: Int,
        address: String,
        uuid: String,
        secure: Boolean,
        timeoutMs: Int,
    ): String {
        if (!hasConnectPermission(ctx)) return "缺少蓝牙连接权限"
        if (PyBridge.shouldStop() || PyBridge.sessionGen() != generation) return "脚本已停止"
        closeActive(true)
        val parsed = try {
            UUID.fromString(uuid)
        } catch (e: IllegalArgumentException) {
            return "SPP 服务 UUID 无效: $uuid"
        }
        val link = BluetoothClassicLink(ctx.applicationContext, address, parsed, secure)
        synchronized(lock) {
            active = link
            activeGeneration = generation
        }
        val err = link.connect(generation, timeoutMs)
        if (err.isNotEmpty()) {
            synchronized(lock) {
                if (active === link) {
                    active = null
                    activeGeneration = 0
                }
            }
            link.close(true)
            return err
        }
        return ""
    }

    fun closeClassic() {
        val link = synchronized(lock) {
            val current = active as? BluetoothClassicLink ?: return
            active = null
            activeGeneration = 0
            current
        }
        link.close(true)
    }

    fun classicActive(): Boolean = synchronized(lock) { active is BluetoothClassicLink }

    fun classicConnected(): Boolean =
        (synchronized(lock) { active } as? BluetoothClassicLink)?.connected == true

    fun classicError(): String =
        (synchronized(lock) { active } as? BluetoothClassicLink)?.error ?: "未连接"

    fun classicWrite(data: ByteArray): String =
        (synchronized(lock) { active } as? BluetoothClassicLink)?.write(data) ?: "经典蓝牙未连接"

    fun classicRead(maxBytes: Int, timeoutMs: Int): ByteArray =
        (synchronized(lock) { active } as? BluetoothClassicLink)?.read(maxBytes, timeoutMs)
            ?: ByteArray(0)

    fun classicAvailable(): Int =
        (synchronized(lock) { active } as? BluetoothClassicLink)?.available() ?: 0

    fun classicStats(): String {
        val link = synchronized(lock) { active } as? BluetoothClassicLink ?: return "{}"
        val o = JSONObject()
        o.put("address", link.address)
        o.put("uuid", link.uuid.toString())
        o.put("connected", link.connected)
        o.put("available", link.available())
        o.put("rx", link.bytesReceived)
        o.put("tx", link.bytesSent)
        o.put("error", link.error)
        return o.toString()
    }

    // ------------------------------------------------------------------ BLE

    fun openBle(
        ctx: Context,
        generation: Int,
        address: String,
        timeoutMs: Int,
    ): String {
        if (!hasConnectPermission(ctx)) return "缺少蓝牙连接权限"
        if (PyBridge.shouldStop() || PyBridge.sessionGen() != generation) return "脚本已停止"
        closeActive(true)
        val link = BleLink(ctx.applicationContext, address, generation)
        synchronized(lock) {
            active = link
            activeGeneration = generation
        }
        val err = link.connect(timeoutMs)
        if (err.isNotEmpty()) {
            synchronized(lock) {
                if (active === link) {
                    active = null
                    activeGeneration = 0
                }
            }
            link.close(false)
            return err
        }
        return ""
    }

    fun closeBle() {
        val link = synchronized(lock) {
            val current = active as? BleLink ?: return
            active = null
            activeGeneration = 0
            current
        }
        link.close(true)
    }

    fun bleActive(): Boolean = synchronized(lock) { active is BleLink }

    fun bleConnected(): Boolean =
        (synchronized(lock) { active } as? BleLink)?.connected == true

    fun bleError(): String =
        (synchronized(lock) { active } as? BleLink)?.error ?: "未连接"

    fun bleServices(): String =
        (synchronized(lock) { active } as? BleLink)?.servicesJson() ?: "[]"

    fun bleRead(uuid: String, timeoutMs: Int): ByteArray? {
        val link = synchronized(lock) { active } as? BleLink ?: return null
        val id = parseUuid(uuid) ?: return null.also { link.noteError("UUID 无效: $uuid") }
        return link.read(id, timeoutMs)
    }

    fun bleWrite(uuid: String, data: ByteArray, response: Boolean, timeoutMs: Int): String {
        val link = synchronized(lock) { active } as? BleLink ?: return "BLE 未连接"
        val id = parseUuid(uuid) ?: return "UUID 无效: $uuid"
        return link.write(id, data, response, timeoutMs)
    }

    fun bleSubscribe(uuid: String, enable: Boolean, timeoutMs: Int): String {
        val link = synchronized(lock) { active } as? BleLink ?: return "BLE 未连接"
        val id = parseUuid(uuid) ?: return "UUID 无效: $uuid"
        return link.subscribe(id, enable, timeoutMs)
    }

    fun bleRecv(uuid: String, maxBytes: Int, timeoutMs: Int): ByteArray {
        val link = synchronized(lock) { active } as? BleLink ?: return ByteArray(0)
        val id = parseUuid(uuid) ?: return ByteArray(0)
        return link.recv(id, maxBytes, timeoutMs)
    }

    fun bleMtu(): Int = (synchronized(lock) { active } as? BleLink)?.mtu() ?: 23

    fun bleRequestMtu(mtu: Int, timeoutMs: Int): String {
        val link = synchronized(lock) { active } as? BleLink ?: return "BLE 未连接"
        return link.requestMtu(mtu, timeoutMs)
    }

    private fun parseUuid(text: String): UUID? {
        val raw = text.trim()
        val expanded = when (raw.length) {
            4 -> "0000$raw-0000-1000-8000-00805f9b34fb"
            8 -> "$raw-0000-1000-8000-00805f9b34fb"
            else -> raw
        }
        return try {
            UUID.fromString(expanded)
        } catch (_: IllegalArgumentException) {
            null
        }
    }
}
