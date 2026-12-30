package com.ansylab.vision

import android.annotation.SuppressLint
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothGatt
import android.bluetooth.BluetoothGattCallback
import android.bluetooth.BluetoothGattCharacteristic
import android.bluetooth.BluetoothGattDescriptor
import android.bluetooth.BluetoothProfile
import android.bluetooth.BluetoothStatusCodes
import android.content.Context
import android.os.Build
import android.os.SystemClock
import org.json.JSONArray
import org.json.JSONObject
import java.util.Locale
import java.util.UUID
import java.util.concurrent.CompletableFuture
import java.util.concurrent.TimeUnit
import java.util.concurrent.TimeoutException

/** BLE GATT 连接。GATT 操作由 Python 脚本线程同步调用，回调只负责投递结果与通知数据。 */
@SuppressLint("MissingPermission")
@Suppress("DEPRECATION")
internal class BleLink(
    private val context: Context,
    private val address: String,
    private val generation: Int,
) : BluetoothLink {
    companion object {
        val CCCD_UUID: UUID = UUID.fromString("00002902-0000-1000-8000-00805f9b34fb")
    }

    private val opLock = Any()
    private val stateLock = Any()

    @Volatile var connected: Boolean = false
        private set
    @Volatile var error: String = ""
        private set
    @Volatile var currentMtu: Int = 23
        private set
    @Volatile var closed: Boolean = false
        private set

    private var gatt: BluetoothGatt? = null
    private var services: List<BluetoothGattServiceInfo> = emptyList()
    private val characteristics = HashMap<UUID, BluetoothGattCharacteristic>()
    private val notifyRings = HashMap<UUID, SerialPortManager.ByteRing>()
    private val subscriptions = LinkedHashSet<UUID>()

    private var connectFuture: CompletableFuture<Boolean>? = null
    private var discoverFuture: CompletableFuture<Int>? = null
    private var readFuture: CompletableFuture<Pair<Int, ByteArray?>>? = null
    private var writeFuture: CompletableFuture<Int>? = null
    private var descriptorFuture: CompletableFuture<Int>? = null
    private var mtuFuture: CompletableFuture<Int>? = null

    private data class BluetoothGattServiceInfo(
        val uuid: UUID,
        val characteristics: List<Pair<UUID, Int>>,
    )

    private fun fail(message: String): String {
        error = message
        return message
    }

    fun noteError(message: String) {
        error = message
    }

    private fun isCurrent(g: BluetoothGatt): Boolean = synchronized(stateLock) { gatt === g }

    private fun completeAllPending(exception: Throwable) {
        synchronized(stateLock) {
            connectFuture?.completeExceptionally(exception)
            discoverFuture?.completeExceptionally(exception)
            readFuture?.completeExceptionally(exception)
            writeFuture?.completeExceptionally(exception)
            descriptorFuture?.completeExceptionally(exception)
            mtuFuture?.completeExceptionally(exception)
        }
    }

    private val callback = object : BluetoothGattCallback() {
        override fun onConnectionStateChange(g: BluetoothGatt, status: Int, newState: Int) {
            if (!isCurrent(g)) return
            if (status == BluetoothGatt.GATT_SUCCESS &&
                newState == BluetoothProfile.STATE_CONNECTED
            ) {
                connected = true
                synchronized(stateLock) { connectFuture?.complete(true) }
                return
            }
            connected = false
            if (!closed) {
                error = if (status == BluetoothGatt.GATT_SUCCESS) "连接已断开"
                else "GATT 连接失败（状态 $status）"
            }
            synchronized(stateLock) { connectFuture?.complete(false) }
            val e = java.io.IOException(error.ifEmpty { "连接已断开" })
            completeAllPending(e)
        }

        override fun onServicesDiscovered(g: BluetoothGatt, status: Int) {
            if (!isCurrent(g)) return
            synchronized(stateLock) { discoverFuture?.complete(status) }
        }

        override fun onCharacteristicRead(
            g: BluetoothGatt,
            characteristic: BluetoothGattCharacteristic,
            value: ByteArray,
            status: Int,
        ) {
            if (!isCurrent(g)) return
            synchronized(stateLock) { readFuture?.complete(status to value.copyOf()) }
        }

        @Deprecated("Used on Android 12 and below")
        override fun onCharacteristicRead(
            g: BluetoothGatt,
            characteristic: BluetoothGattCharacteristic,
            status: Int,
        ) {
            if (!isCurrent(g)) return
            val value = characteristic.value?.copyOf()
            synchronized(stateLock) { readFuture?.complete(status to value) }
        }

        override fun onCharacteristicWrite(
            g: BluetoothGatt,
            characteristic: BluetoothGattCharacteristic,
            status: Int,
        ) {
            if (!isCurrent(g)) return
            synchronized(stateLock) { writeFuture?.complete(status) }
        }

        override fun onDescriptorWrite(
            g: BluetoothGatt,
            descriptor: BluetoothGattDescriptor,
            status: Int,
        ) {
            if (!isCurrent(g)) return
            synchronized(stateLock) { descriptorFuture?.complete(status) }
        }

        override fun onMtuChanged(g: BluetoothGatt, mtu: Int, status: Int) {
            if (!isCurrent(g)) return
            if (status == BluetoothGatt.GATT_SUCCESS) currentMtu = mtu
            synchronized(stateLock) { mtuFuture?.complete(status) }
        }

        override fun onCharacteristicChanged(
            g: BluetoothGatt,
            characteristic: BluetoothGattCharacteristic,
            value: ByteArray,
        ) {
            handleNotification(g, characteristic.uuid, value)
        }

        @Deprecated("Used on Android 12 and below")
        override fun onCharacteristicChanged(
            g: BluetoothGatt,
            characteristic: BluetoothGattCharacteristic,
        ) {
            handleNotification(g, characteristic.uuid, characteristic.value)
        }
    }

    private fun handleNotification(g: BluetoothGatt, uuid: UUID, value: ByteArray?) {
        if (!isCurrent(g) || value == null || value.isEmpty()) return
        val ring = synchronized(stateLock) {
            if (uuid !in subscriptions) return
            notifyRings.getOrPut(uuid) { SerialPortManager.ByteRing(128 * 1024) }
        }
        ring.put(value)
    }

    private fun <T> await(future: CompletableFuture<T>?, timeoutMs: Int): T? {
        if (future == null) return null
        val deadline = SystemClock.uptimeMillis() + timeoutMs.coerceAtLeast(1)
        while (true) {
            if (future.isDone) {
                return try {
                    future.get()
                } catch (_: Throwable) {
                    null
                }
            }
            if (closed) return null
            if (PyBridge.shouldStop() || PyBridge.sessionGen() != generation) {
                close(true)
                return null
            }
            val remaining = deadline - SystemClock.uptimeMillis()
            if (remaining <= 0) return null
            try {
                return future.get(minOf(remaining, 50L), TimeUnit.MILLISECONDS)
            } catch (_: TimeoutException) {
                // 继续检查停止标志和超时
            } catch (_: InterruptedException) {
                Thread.currentThread().interrupt()
                return null
            } catch (_: Throwable) {
                return null
            }
        }
    }

    fun connect(timeoutMs: Int): String = synchronized(opLock) {
        if (closed) return "连接已关闭"
        if (!BluetoothHub.hasConnectPermission(context)) return fail("缺少蓝牙连接权限")
        val adapter = BluetoothHub.adapter(context) ?: return fail("本机没有蓝牙适配器")
        if (!adapter.isEnabled) return fail("蓝牙未开启")
        val device = try {
            adapter.getRemoteDevice(address)
        } catch (e: IllegalArgumentException) {
            return fail("蓝牙地址无效: $address")
        }
        val g = try {
            device.connectGatt(context, false, callback, BluetoothDevice.TRANSPORT_LE)
        } catch (e: SecurityException) {
            return fail("缺少蓝牙权限")
        } catch (e: Throwable) {
            return fail("发起 BLE 连接失败: ${e.message ?: e.javaClass.simpleName}")
        } ?: return fail("发起 BLE 连接失败")

        val connectedFuture = CompletableFuture<Boolean>()
        synchronized(stateLock) {
            gatt = g
            connectFuture = connectedFuture
        }
        val ok = await(connectedFuture, timeoutMs)
        if (ok != true) {
            if (error.isEmpty()) error = "BLE 连接超时"
            close(false)
            return error
        }
        synchronized(stateLock) { connectFuture = null }
        if (!connected || closed) {
            if (error.isEmpty()) error = "连接已断开"
            close(false)
            return error
        }

        val discovered = CompletableFuture<Int>()
        synchronized(stateLock) { discoverFuture = discovered }
        val started = try {
            g.discoverServices()
        } catch (e: Throwable) {
            false
        }
        if (!started) {
            fail("无法开始发现 GATT 服务")
            close(false)
            return error
        }
        val status = await(discovered, timeoutMs)
        synchronized(stateLock) { discoverFuture = null }
        if (status == null) {
            if (error.isEmpty()) error = "发现 GATT 服务超时"
            close(false)
            return error
        }
        if (status != BluetoothGatt.GATT_SUCCESS) {
            fail("发现 GATT 服务失败（状态 $status）")
            close(false)
            return error
        }
        val found = try {
            g.services.orEmpty()
        } catch (_: Throwable) {
            emptyList()
        }
        synchronized(stateLock) {
            characteristics.clear()
            val out = ArrayList<BluetoothGattServiceInfo>()
            for (svc in found) {
                val list = ArrayList<Pair<UUID, Int>>()
                for (c in svc.characteristics) {
                    characteristics[c.uuid] = c
                    list.add(c.uuid to c.properties)
                }
                out.add(BluetoothGattServiceInfo(svc.uuid, list))
            }
            services = out
        }
        error = ""
        return ""
    }

    fun servicesJson(): String {
        val arr = JSONArray()
        synchronized(stateLock) {
            for (svc in services) {
                val s = JSONObject()
                s.put("uuid", svc.uuid.toString().uppercase(Locale.US))
                val cs = JSONArray()
                for ((uuid, props) in svc.characteristics) {
                    val c = JSONObject()
                    c.put("uuid", uuid.toString().uppercase(Locale.US))
                    c.put("properties", props)
                    cs.put(c)
                }
                s.put("characteristics", cs)
                arr.put(s)
            }
        }
        return arr.toString()
    }

    private fun findCharacteristic(uuid: UUID): BluetoothGattCharacteristic? =
        synchronized(stateLock) { characteristics[uuid] }

    fun read(uuid: UUID, timeoutMs: Int): ByteArray? = synchronized(opLock) {
        if (!connected) {
            error = error.ifEmpty { "BLE 未连接" }
            return null
        }
        val g = gatt ?: return null
        val c = findCharacteristic(uuid) ?: run {
            error = "未找到特征 $uuid"
            return null
        }
        val future = CompletableFuture<Pair<Int, ByteArray?>>()
        synchronized(stateLock) { readFuture = future }
        val started = try {
            g.readCharacteristic(c)
        } catch (e: Throwable) {
            false
        }
        if (!started) {
            synchronized(stateLock) { readFuture = null }
            error = "读取请求发送失败"
            return null
        }
        val result = await(future, timeoutMs)
        synchronized(stateLock) { readFuture = null }
        if (result == null) {
            if (error.isEmpty()) error = "读取超时"
            return null
        }
        if (result.first != BluetoothGatt.GATT_SUCCESS) {
            error = "读取失败（GATT ${result.first}）"
            return null
        }
        error = ""
        result.second ?: ByteArray(0)
    }

    fun write(uuid: UUID, data: ByteArray, response: Boolean, timeoutMs: Int): String =
        synchronized(opLock) {
            if (!connected) return error.ifEmpty { "BLE 未连接" }
            val g = gatt ?: return "BLE 未连接"
            val c = findCharacteristic(uuid) ?: return fail("未找到特征 $uuid")
            val maxPayload = (currentMtu - 3).coerceAtLeast(1)
            if (data.size > maxPayload) {
                return fail("写入 ${data.size} 字节超过当前 MTU 负载上限 $maxPayload 字节")
            }
            val writeType = if (response) {
                BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT
            } else {
                BluetoothGattCharacteristic.WRITE_TYPE_NO_RESPONSE
            }
            val future = CompletableFuture<Int>()
            synchronized(stateLock) { writeFuture = future }
            val started = try {
                if (Build.VERSION.SDK_INT >= 33) {
                    g.writeCharacteristic(c, data, writeType) == BluetoothStatusCodes.SUCCESS
                } else {
                    c.writeType = writeType
                    c.value = data
                    g.writeCharacteristic(c)
                }
            } catch (e: Throwable) {
                false
            }
            if (!started) {
                synchronized(stateLock) { writeFuture = null }
                return fail("写入请求发送失败")
            }
            val status = await(future, timeoutMs)
            synchronized(stateLock) { writeFuture = null }
            if (status == null) {
                return if (error.isNotEmpty()) error else fail("写入超时")
            }
            if (status != BluetoothGatt.GATT_SUCCESS) {
                return fail("写入失败（GATT $status）")
            }
            error = ""
            ""
        }

    fun subscribe(uuid: UUID, enable: Boolean, timeoutMs: Int): String = synchronized(opLock) {
        if (!connected) return error.ifEmpty { "BLE 未连接" }
        val g = gatt ?: return "BLE 未连接"
        val c = findCharacteristic(uuid) ?: return fail("未找到特征 $uuid")
        val descriptor = c.getDescriptor(CCCD_UUID)
            ?: return fail("特征不支持通知（缺少 CCCD 描述符）")
        val ok = try {
            g.setCharacteristicNotification(c, enable)
        } catch (e: Throwable) {
            false
        }
        if (!ok) return fail("无法切换特征通知")
        val value = if (!enable) {
            BluetoothGattDescriptor.DISABLE_NOTIFICATION_VALUE
        } else if ((c.properties and BluetoothGattCharacteristic.PROPERTY_NOTIFY) == 0 &&
            (c.properties and BluetoothGattCharacteristic.PROPERTY_INDICATE) != 0
        ) {
            BluetoothGattDescriptor.ENABLE_INDICATION_VALUE
        } else {
            BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE
        }
        val future = CompletableFuture<Int>()
        synchronized(stateLock) { descriptorFuture = future }
        val started = try {
            if (Build.VERSION.SDK_INT >= 33) {
                g.writeDescriptor(descriptor, value) == BluetoothStatusCodes.SUCCESS
            } else {
                descriptor.value = value
                g.writeDescriptor(descriptor)
            }
        } catch (e: Throwable) {
            false
        }
        if (!started) {
            synchronized(stateLock) { descriptorFuture = null }
            return fail("写 CCCD 描述符失败")
        }
        val status = await(future, timeoutMs)
        synchronized(stateLock) { descriptorFuture = null }
        if (status == null) return if (error.isNotEmpty()) error else fail("开启通知超时")
        if (status != BluetoothGatt.GATT_SUCCESS) return fail("配置通知失败（GATT $status）")
        synchronized(stateLock) {
            if (enable) {
                subscriptions.add(uuid)
                notifyRings.getOrPut(uuid) { SerialPortManager.ByteRing(128 * 1024) }
            } else {
                subscriptions.remove(uuid)
            }
        }
        error = ""
        ""
    }

    fun recv(uuid: UUID, maxBytes: Int, timeoutMs: Int): ByteArray {
        if (maxBytes <= 0) return ByteArray(0)
        val ring = synchronized(stateLock) { notifyRings[uuid] } ?: return ByteArray(0)
        if (timeoutMs <= 0) return ring.take(maxBytes)
        val deadline = SystemClock.uptimeMillis() + timeoutMs
        while (ring.size() == 0 && connected && !closed && !PyBridge.shouldStop()) {
            if (SystemClock.uptimeMillis() >= deadline) break
            try {
                Thread.sleep(5)
            } catch (_: InterruptedException) {
                break
            }
        }
        return ring.take(maxBytes)
    }

    fun requestMtu(mtu: Int, timeoutMs: Int): String = synchronized(opLock) {
        if (!connected) return error.ifEmpty { "BLE 未连接" }
        val g = gatt ?: return "BLE 未连接"
        val future = CompletableFuture<Int>()
        synchronized(stateLock) { mtuFuture = future }
        val started = try {
            g.requestMtu(mtu)
        } catch (e: Throwable) {
            false
        }
        if (!started) {
            synchronized(stateLock) { mtuFuture = null }
            return fail("MTU 协商请求发送失败")
        }
        val status = await(future, timeoutMs)
        synchronized(stateLock) { mtuFuture = null }
        if (status == null) return if (error.isNotEmpty()) error else fail("MTU 协商超时")
        if (status != BluetoothGatt.GATT_SUCCESS) return fail("MTU 协商失败（GATT $status）")
        error = ""
        ""
    }

    fun mtu(): Int = currentMtu

    override fun close(wait: Boolean) {
        if (closed) return
        closed = true
        connected = false
        val g = synchronized(stateLock) {
            val current = gatt
            gatt = null
            connectFuture?.complete(false)
            discoverFuture?.completeExceptionally(java.io.IOException("连接已关闭"))
            readFuture?.completeExceptionally(java.io.IOException("连接已关闭"))
            writeFuture?.completeExceptionally(java.io.IOException("连接已关闭"))
            descriptorFuture?.completeExceptionally(java.io.IOException("连接已关闭"))
            mtuFuture?.completeExceptionally(java.io.IOException("连接已关闭"))
            current
        }
        if (g != null) {
            runCatching { g.disconnect() }
            runCatching { g.close() }
        }
        synchronized(stateLock) {
            characteristics.clear()
            subscriptions.clear()
            notifyRings.clear()
            services = emptyList()
        }
    }
}
