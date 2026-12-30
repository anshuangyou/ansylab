package com.ansylab.vision

import android.annotation.SuppressLint
import android.content.Context
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothSocket
import android.os.SystemClock
import java.io.IOException
import java.util.UUID
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/** 经典蓝牙 SPP（RFCOMM）连接，读线程把收到的字节写入环形缓冲供 Python 轮询。 */
@SuppressLint("MissingPermission")
internal class BluetoothClassicLink(
    private val context: Context,
    val address: String,
    uuid: UUID,
    private val secure: Boolean,
) : BluetoothLink {
    @Volatile var error: String = ""
        private set
    @Volatile var connected: Boolean = false
        private set
    @Volatile var closed: Boolean = false
        private set
    @Volatile var bytesReceived: Long = 0
        private set
    @Volatile var bytesSent: Long = 0
        private set

    val uuid: UUID = uuid
    private val rx = SerialPortManager.ByteRing(256 * 1024)
    private val writeLock = Any()
    private var socket: BluetoothSocket? = null
    private var reader: Thread? = null
    private var connector: Thread? = null

    fun connect(generation: Int, timeoutMs: Int): String {
        if (!BluetoothHub.hasConnectPermission(context)) return fail("缺少蓝牙连接权限")
        val adapter = BluetoothHub.adapter(context)
            ?: return fail("本机没有蓝牙适配器")
        if (!adapter.isEnabled) return fail("蓝牙未开启")
        val device: BluetoothDevice = try {
            adapter.getRemoteDevice(address)
        } catch (e: IllegalArgumentException) {
            return fail("蓝牙地址无效: $address")
        }
        try {
            adapter.cancelDiscovery()
        } catch (_: Throwable) {
        }

        val sock = try {
            if (secure) device.createRfcommSocketToServiceRecord(uuid)
            else device.createInsecureRfcommSocketToServiceRecord(uuid)
        } catch (e: Throwable) {
            return fail("创建 RFCOMM 套接字失败: ${e.message ?: e.javaClass.simpleName}")
        }
        socket = sock
        val done = CountDownLatch(1)
        var failure: Throwable? = null
        val worker = Thread({
            try {
                sock.connect()
            } catch (t: Throwable) {
                failure = t
            } finally {
                done.countDown()
            }
        }, "ansylab-bt-connect")
        worker.isDaemon = true
        connector = worker
        worker.start()

        val deadline = SystemClock.uptimeMillis() + timeoutMs.coerceAtLeast(1)
        var timedOut = false
        while (done.count > 0) {
            if (closed || PyBridge.shouldStop() || PyBridge.sessionGen() != generation) {
                runCatching { sock.close() }
                done.await(500, TimeUnit.MILLISECONDS)
                close(false)
                return if (closed) "连接已取消" else "连接已取消"
            }
            val remain = deadline - SystemClock.uptimeMillis()
            if (remain <= 0) {
                timedOut = true
                runCatching { sock.close() }
                done.await(500, TimeUnit.MILLISECONDS)
                close(false)
                break
            }
            try {
                done.await(minOf(remain, 100L), TimeUnit.MILLISECONDS)
            } catch (_: InterruptedException) {
                runCatching { sock.close() }
                close(false)
                return "连接已取消"
            }
        }
        connector = null
        if (timedOut) return fail("连接超时（${timeoutMs} ms）")
        val connectError = failure
        if (connectError != null) {
            runCatching { sock.close() }
            val message = connectError.message?.takeIf { it.isNotBlank() }
                ?: connectError.javaClass.simpleName
            return fail("连接失败: $message")
        }
        connected = true
        error = ""
        val workerRead = Thread({ readLoop(sock) }, "ansylab-bt-read")
        workerRead.isDaemon = true
        reader = workerRead
        workerRead.start()
        return ""
    }

    private fun readLoop(sock: BluetoothSocket) {
        val buffer = ByteArray(4096)
        try {
            val input = sock.inputStream
            while (!closed) {
                val count = input.read(buffer)
                if (count < 0) {
                    if (!closed) error = "连接已断开"
                    break
                }
                if (count > 0) {
                    bytesReceived += count
                    rx.put(buffer.copyOf(count))
                }
            }
        } catch (e: IOException) {
            if (!closed) error = "读取失败: ${e.message ?: e.javaClass.simpleName}"
        } catch (e: Throwable) {
            if (!closed) error = "读取失败: ${e.message ?: e.javaClass.simpleName}"
        } finally {
            connected = false
            if (!closed && error.isEmpty()) error = "连接已断开"
            runCatching { sock.close() }
        }
    }

    private fun fail(message: String): String {
        error = message
        return message
    }

    fun write(data: ByteArray): String {
        if (closed) return "连接已关闭"
        if (!connected) return error.ifEmpty { "蓝牙未连接" }
        val sock = socket ?: return "蓝牙未连接"
        return try {
            synchronized(writeLock) {
                sock.outputStream.write(data)
                sock.outputStream.flush()
            }
            bytesSent += data.size
            ""
        } catch (e: Throwable) {
            connected = false
            val message = "发送失败: ${e.message ?: e.javaClass.simpleName}"
            error = message
            runCatching { sock.close() }
            message
        }
    }

    fun available(): Int = rx.size()

    fun read(maxBytes: Int, timeoutMs: Int): ByteArray {
        if (maxBytes <= 0) return ByteArray(0)
        if (timeoutMs <= 0) return rx.take(maxBytes)
        val deadline = SystemClock.uptimeMillis() + timeoutMs
        while (rx.size() == 0 && connected && !closed && !PyBridge.shouldStop()) {
            if (SystemClock.uptimeMillis() >= deadline) break
            try {
                Thread.sleep(5)
            } catch (_: InterruptedException) {
                break
            }
        }
        return rx.take(maxBytes)
    }

    override fun close(wait: Boolean) {
        if (closed) return
        closed = true
        connected = false
        runCatching { socket?.close() }
        val current = Thread.currentThread()
        if (wait) {
            val r = reader
            if (r != null && r !== current) runCatching { r.join(800) }
            val c = connector
            if (c != null && c !== current) runCatching { c.join(500) }
        }
        reader = null
        socket = null
    }
}
