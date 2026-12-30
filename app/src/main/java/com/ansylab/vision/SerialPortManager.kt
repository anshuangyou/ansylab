package com.ansylab.vision

import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.hardware.usb.UsbDevice
import android.hardware.usb.UsbManager
import android.os.Build
import com.hoho.android.usbserial.driver.UsbSerialDriver
import com.hoho.android.usbserial.driver.UsbSerialPort
import com.hoho.android.usbserial.driver.UsbSerialProber
import com.hoho.android.usbserial.util.SerialInputOutputManager
import org.json.JSONArray
import org.json.JSONObject

/**
 * USB 转串口（CH340/CH341/CH343、CP210x、FTDI、PL2303 等）。
 *
 * 读数据走 SerialInputOutputManager 的后台线程，收到的字节先进环形缓冲，
 * Python 侧 `Serial.read()` 从缓冲里取 —— 和相机/IMU 一样是「Kotlin 收、Python 轮询」。
 */
object SerialPortManager {

    /**
     * 字节环形缓冲。
     *
     * 之前用 ConcurrentLinkedQueue<Byte> 逐字节入队：每个字节装箱、挂链表节点，
     * 10 KB/s 就是每秒上万个对象；更糟的是 available() 调 queue.size()，
     * 而 ConcurrentLinkedQueue.size() 是 O(n) 遍历 —— 脚本每 5 ms 轮询一次，
     * 等于持续在链表上走一遍。这里改成预分配 byte[]，入队/出队都是 System.arraycopy。
     */
    internal class ByteRing(private val capacity: Int = 256 * 1024) {
        init { require(capacity > 0) }
        private val buf = ByteArray(capacity)
        private var head = 0
        private var count = 0

        /** 缓冲满时丢弃的最旧字节数。 */
        @Volatile var dropped: Long = 0
            private set

        /** 累计写入字节数（用来和 USB 计数对账）。 */
        @Volatile var putBytes: Long = 0
            private set

        @Volatile var takenBytes: Long = 0
            private set

        fun put(data: ByteArray) = put(data, 0, data.size)

        @Synchronized
        fun put(data: ByteArray, offset: Int, length: Int) {
            if (length <= 0) return
            putBytes += length
            if (length >= capacity) {
                System.arraycopy(data, offset + length - capacity, buf, 0, capacity)
                // 整块替换时，原队列里尚未读取的字节也会被覆盖。
                dropped += count.toLong() + (length - capacity)
                head = 0
                count = capacity
                return
            }
            val tail = (head + count) % capacity
            val first = minOf(length, capacity - tail)
            System.arraycopy(data, offset, buf, tail, first)
            if (first < length) {
                System.arraycopy(data, offset + first, buf, 0, length - first)
            }
            count += length
            if (count > capacity) {
                val over = count - capacity
                dropped += over.toLong()
                head = (head + over) % capacity
                count = capacity
            }
        }

        @Synchronized
        fun size(): Int = count

        @Synchronized
        fun take(max: Int): ByteArray {
            if (max <= 0 || count == 0) return EMPTY
            val n = minOf(max, count)
            val out = ByteArray(n)
            val first = minOf(n, capacity - head)
            System.arraycopy(buf, head, out, 0, first)
            if (first < n) {
                System.arraycopy(buf, 0, out, first, n - first)
            }
            head = (head + n) % capacity
            count -= n
            takenBytes += n
            return out
        }

        @Synchronized
        fun clear(resetStats: Boolean = false) {
            head = 0
            count = 0
            if (resetStats) {
                dropped = 0
                putBytes = 0
                takenBytes = 0
            }
        }
    }

    private val EMPTY = ByteArray(0)

    private const val ACTION_USB_PERMISSION = "com.ansylab.vision.USB_PERMISSION"

    private var manager: UsbManager? = null
    @Volatile private var port: UsbSerialPort? = null
    private var ioManager: SerialInputOutputManager? = null
    // 同一个 USB 端口对象也可能快速重开。按每次打开区分读线程。
    @Volatile private var activeReader: Any? = null

    /** 环形缓冲统计（诊断用）。 */
    val putBytes: Long get() = rx.putBytes
    val takenBytes: Long get() = rx.takenBytes
    val droppedBytes: Long get() = rx.dropped

    /** 收到但还没被 Python 取走的字节。 */
    private val rx = ByteRing()

    @Volatile var maxGapMs: Double = 0.0
    @Volatile var gapSumMs: Double = 0.0
    @Volatile var gapBig: Int = 0
    @Volatile var gapN: Int = 0

    @Volatile
    var lastError: String = ""

    @Volatile
    var isOpen: Boolean = false
        private set

    @Volatile
    var currentName: String = ""

    @Volatile
    var bytesReceived: Long = 0
        private set

    @Volatile
    var bytesSent: Long = 0
        private set

    @Synchronized
    fun list(ctx: Context): String {
        val arr = JSONArray()
        try {
            val usb = ctx.getSystemService(Context.USB_SERVICE) as UsbManager
            val drivers = UsbSerialProber.getDefaultProber().findAllDrivers(usb)
            for (d in drivers) {
                val o = JSONObject()
                o.put("name", describe(d))
                o.put("vendorId", d.device.vendorId)
                o.put("productId", d.device.productId)
                o.put("deviceName", d.device.deviceName)
                o.put("ports", d.ports.size)
                o.put("hasPermission", usb.hasPermission(d.device))
                arr.put(o)
            }
            // 没有匹配到已知驱动时，把原始 USB 设备也列出来，方便排查
            if (drivers.isEmpty()) {
                usb.deviceList.values.forEach { dev ->
                    val o = JSONObject()
                    o.put("name", "未知设备 %04x:%04x".format(dev.vendorId, dev.productId))
                    o.put("vendorId", dev.vendorId)
                    o.put("productId", dev.productId)
                    o.put("deviceName", dev.deviceName)
                    o.put("ports", 0)
                    o.put("hasPermission", usb.hasPermission(dev))
                    arr.put(o)
                }
            }
        } catch (t: Throwable) {
            lastError = "枚举串口失败: ${t.message}"
            PyBridge.log("[serial] $lastError")
        }
        return arr.toString()
    }

    private fun describe(d: UsbSerialDriver): String {
        val dev = d.device
        val chip = d.javaClass.simpleName
            .removeSuffix("SerialDriver")
            .removeSuffix("Driver")
        return "$chip %04x:%04x".format(dev.vendorId, dev.productId)
    }

    /**
     * 打开串口。index 是 list() 里的下标；baud 是波特率。
     *
     * parity：0=无 1=奇 2=偶 3=标记 4=空格
     * flow：0=无 1=RTS/CTS 2=DSR/DTR 4=XON/XOFF
     *
     * 返回空串表示成功。
     */
    @Synchronized
    fun open(
        ctx: Context, index: Int, baud: Int, dataBits: Int,
        stopBits: Int, parity: Int, flow: Int = 0
    ): String {
        close()
        val usb = ctx.getSystemService(Context.USB_SERVICE) as UsbManager
        manager = usb

        val drivers = UsbSerialProber.getDefaultProber().findAllDrivers(usb)
        if (drivers.isEmpty()) return "没有找到可识别的 USB 串口设备"
        if (index < 0 || index >= drivers.size) return "串口下标越界（共 ${drivers.size} 个）"

        val driver = drivers[index]
        val device = driver.device
        if (!usb.hasPermission(device)) {
            requestPermission(ctx, device)
            return "需要 USB 权限：请在弹窗里允许后重试"
        }

        return try {
            val p = driver.ports.first()
            val conn = usb.openDevice(device) ?: return "打开 USB 设备失败"
            try {
                p.open(conn)
            } catch (t: Throwable) {
                runCatching { conn.close() }
                throw t
            }
            // 后续参数或流控配置失败时，外层 close() 必须能够释放刚打开的端口。
            port = p
            p.setParameters(baud, dataBits, stopBits, parity)
            if (flow != 0) p.setFlowControl(flowMode(flow))
            currentName = describe(driver)
            val reader = Any()
            synchronized(rx) {
                rx.clear(resetStats = true)
                bytesReceived = 0
                bytesSent = 0
                maxGapMs = 0.0
                gapSumMs = 0.0
                gapBig = 0
                gapN = 0
                activeReader = reader
                isOpen = true
            }

            val io = SerialInputOutputManager(p, object : SerialInputOutputManager.Listener {
                private var lastRxNs = 0L

                override fun onNewData(data: ByteArray) {
                    synchronized(rx) {
                        // 旧读线程晚到时，数据和回调间隔都不能计入新端口。
                        if (activeReader !== reader || !isOpen) return
                        val t = System.nanoTime()
                        if (lastRxNs != 0L) {
                            val gapMs = (t - lastRxNs) / 1_000_000.0
                            if (gapMs > maxGapMs) maxGapMs = gapMs
                            if (gapMs > 5.0) gapBig++
                            gapSumMs += gapMs
                            gapN++
                        }
                        lastRxNs = t
                        rx.put(data)
                        bytesReceived += data.size
                    }
                }

                override fun onRunError(e: Exception) {
                    synchronized(this@SerialPortManager) {
                        if (activeReader !== reader) return
                        isOpen = false
                        lastError = "串口读线程异常: ${e.message}"
                        PyBridge.log("[serial] $lastError")
                    }
                }
            })
            // 库默认按读端点的最大包长分配缓冲，并设置读线程优先级。
            // 保留 CH34x 的 64 字节包长，同时兼容 512 字节等高速端点。
            runCatching { io.readTimeout = 20 }
            ioManager = io
            io.start()
            lastError = ""
            PyBridge.log("[serial] 已打开 $currentName @$baud")
            ""
        } catch (t: Throwable) {
            lastError = "打开串口失败: ${t.message}"
            close()
            lastError
        }
    }

    private fun requestPermission(ctx: Context, device: UsbDevice) {
        val flags = PendingIntent.FLAG_IMMUTABLE
        val pi = PendingIntent.getBroadcast(
            ctx, 0,
            Intent(ACTION_USB_PERMISSION).setPackage(ctx.packageName),
            flags
        )
        val receiver = object : BroadcastReceiver() {
            override fun onReceive(c: Context?, intent: Intent?) {
                if (intent?.action == ACTION_USB_PERMISSION) {
                    try {
                        ctx.unregisterReceiver(this)
                    } catch (_: Throwable) {
                    }
                }
            }
        }
        // Android 13+ 动态注册广播必须显式声明导出性，这里用 NOT_EXPORTED
        // （系统发起的授权结果广播不受影响）。
        androidx.core.content.ContextCompat.registerReceiver(
            ctx, receiver, IntentFilter(ACTION_USB_PERMISSION),
            androidx.core.content.ContextCompat.RECEIVER_NOT_EXPORTED
        )
        (ctx.getSystemService(Context.USB_SERVICE) as UsbManager)
            .requestPermission(device, pi)
    }

    /** 往串口写数据；返回实际写入的字节数，失败返回 -1。 */
    @Synchronized
    fun write(data: ByteArray, timeoutMs: Int = 1000): Int {
        val p = port ?: run { lastError = "串口没打开"; return -1 }
        if (!isOpen) return -1  // 读线程已断开时，port 还可能等待清理。
        return try {
            p.write(data, timeoutMs)
            bytesSent += data.size
            data.size
        } catch (t: Throwable) {
            lastError = "写失败: ${t.message}"
            PyBridge.log("[serial] $lastError")
            -1
        }
    }

    /** 取走最多 max 个字节；没有数据返回空数组（不阻塞）。 */
    fun read(max: Int): ByteArray = rx.take(max)

    /** 把整数映射到库里的枚举：1=RTS/CTS 2=DSR/DTR 4=XON/XOFF 5=内联 XON/XOFF。 */
    private fun flowMode(flow: Int): UsbSerialPort.FlowControl = when (flow) {
        1 -> UsbSerialPort.FlowControl.RTS_CTS
        2 -> UsbSerialPort.FlowControl.DTR_DSR
        4 -> UsbSerialPort.FlowControl.XON_XOFF
        5 -> UsbSerialPort.FlowControl.XON_XOFF_INLINE
        else -> UsbSerialPort.FlowControl.NONE
    }

    /** 队列里还有多少字节没取走。 */
    fun available(): Int = rx.size()

    /** 控制 DTR / RTS 电平（部分设备用它们做复位或收发使能）。 */
    fun setDtr(on: Boolean): String {
        val p = port ?: return "串口没打开"
        return try {
            p.dtr = on
            ""
        } catch (t: Throwable) {
            "设置 DTR 失败: ${t.message}"
        }
    }

    fun setRts(on: Boolean): String {
        val p = port ?: return "串口没打开"
        return try {
            p.rts = on
            ""
        } catch (t: Throwable) {
            "设置 RTS 失败: ${t.message}"
        }
    }

    /** 读当前 DTR/RTS 状态，返回 "1,0" 这种（不可读时返回空串）。 */
    fun ctrlLines(): String {
        val p = port ?: return ""
        return try {
            "${if (p.dtr) 1 else 0},${if (p.rts) 1 else 0}"
        } catch (t: Throwable) {
            ""
        }
    }

    /** 截止本次接收，原子取走已经入队的尾包。仅自动保存等需要尾包的调用方使用。 */
    @Synchronized
    fun closeAndDrain(): ByteArray {
        val tail = synchronized(rx) {
            isOpen = false
            rx.take(Int.MAX_VALUE)
        }
        close()
        return tail
    }

    @Synchronized
    fun close() {
        activeReader = null
        isOpen = false
        try {
            ioManager?.stop()
        } catch (_: Throwable) {
        }
        ioManager = null
        try {
            port?.close()
        } catch (_: Throwable) {
        }
        port = null
        rx.clear()
    }
}
