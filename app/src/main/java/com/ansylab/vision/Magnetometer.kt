package com.ansylab.vision

import android.content.Context
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import kotlin.math.atan2
import kotlin.math.hypot

/**
 * 磁力计采集。
 *
 * 与 [ImuSensor] 独立：只注册地磁（校准 + 未校准）和加速度计，用来计算
 * 磁场强度、倾角与倾斜补偿后的磁航向角。Python 侧轮询读取，不回调。
 *
 * 单位：磁场 μT，角度 °，航向角 0~360（正北为 0，顺时针增大）。
 * 校准参数（硬铁偏移 + 软铁比例）在 [setCalibration] 写入，只影响对外读数。
 */
object Magnetometer {

    /** 加速度计只负责倾斜补偿，不能单独构成磁力计。 */
    internal class Channels<T : Any>(calibrated: T?, raw: T?, private val accel: T?) {
        private val fields = listOfNotNull(calibrated, raw)

        fun available(): List<T> = if (fields.isEmpty()) emptyList() else fields + listOfNotNull(accel)

        fun register(subscribe: (T) -> Boolean): Boolean {
            var registered = false
            // 两个磁场通道均应尝试注册，原始值与系统校准值各有用途。
            for (field in fields) if (subscribe(field)) registered = true
            if (registered && accel != null) subscribe(accel)
            return registered
        }
    }

    private fun channels(sm: SensorManager) = Channels(
        sm.getDefaultSensor(Sensor.TYPE_MAGNETIC_FIELD),
        sm.getDefaultSensor(Sensor.TYPE_MAGNETIC_FIELD_UNCALIBRATED),
        sm.getDefaultSensor(Sensor.TYPE_ACCELEROMETER)
    )

    private var manager: SensorManager? = null
    private var listener: SensorEventListener? = null

    private val lock = Any()

    @Volatile private var calMag: FloatArray? = null
    @Volatile private var rawMag: FloatArray? = null
    @Volatile private var magBias: FloatArray? = null
    @Volatile private var accel: FloatArray? = null
    @Volatile private var accuracy: Int = 0

    @Volatile private var offX = 0f
    @Volatile private var offY = 0f
    @Volatile private var offZ = 0f
    @Volatile private var scaleX = 1f
    @Volatile private var scaleY = 1f
    @Volatile private var scaleZ = 1f
    /** 用户是否调用过 setCalibration（是则对外读数由未校准值 raw 叠加用户校准得到）。 */
    @Volatile private var customCalibration = false

    @Volatile
    var running: Boolean = false
        private set

    @Volatile
    var lastError: String = ""

    @Synchronized
    fun start(ctx: Context, hz: Int): String {
        stop()
        val sm = ctx.applicationContext.getSystemService(Context.SENSOR_SERVICE) as? SensorManager
            ?: return fail("没有 SensorManager")

        val sensors = try {
            channels(sm)
        } catch (e: RuntimeException) {
            return fail("磁力计查询失败: ${e.message ?: e.javaClass.simpleName}")
        }
        if (sensors.available().isEmpty()) return fail("本机没有磁力计")

        val l = object : SensorEventListener {
            override fun onSensorChanged(event: SensorEvent) {
                synchronized(lock) {
                    if (listener !== this) return
                    when (event.sensor.type) {
                        Sensor.TYPE_MAGNETIC_FIELD -> {
                            calMag = event.values.copyOf(3)
                            accuracy = event.accuracy
                        }
                        Sensor.TYPE_MAGNETIC_FIELD_UNCALIBRATED -> {
                            if (calMag == null) accuracy = event.accuracy
                            if (event.values.size >= 6) {
                                rawMag = floatArrayOf(event.values[0], event.values[1], event.values[2])
                                magBias = floatArrayOf(event.values[3], event.values[4], event.values[5])
                            }
                        }
                        Sensor.TYPE_ACCELEROMETER -> {
                            accel = event.values.copyOf(3)
                        }
                    }
                }
            }

            override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) {
                if (sensor?.type == Sensor.TYPE_MAGNETIC_FIELD) {
                    synchronized(lock) {
                        if (listener === this) this@Magnetometer.accuracy = accuracy
                    }
                }
            }
        }

        val periodUs = (1_000_000 / hz.coerceIn(1, 400)).coerceAtLeast(1000)
        manager = sm
        synchronized(lock) {
            listener = l
            calMag = null
            rawMag = null
            magBias = null
            accel = null
            accuracy = 0
        }
        val registered = try {
            sensors.register { sm.registerListener(l, it, periodUs) }
        } catch (e: RuntimeException) {
            return fail("注册失败: ${e.message ?: e.javaClass.simpleName}")
        }
        if (!registered) {
            return fail("磁力计注册失败")
        }

        lastError = ""
        running = true
        return ""
    }

    private fun fail(message: String): String {
        stop()
        lastError = message
        return message
    }

    @Synchronized
    fun stop() {
        val sm = manager
        manager = null
        running = false
        val previous = synchronized(lock) {
            val l = listener
            listener = null
            calMag = null
            rawMag = null
            magBias = null
            accel = null
            accuracy = 0
            l
        }
        if (sm != null && previous != null) {
            runCatching { sm.unregisterListener(previous) }
        }
    }

    /** 写入硬铁偏移和软铁比例；只影响对外读数（原始值不受影响）。 */
    fun setCalibration(ox: Float, oy: Float, oz: Float, sx: Float, sy: Float, sz: Float) = synchronized(lock) {
        offX = ox; offY = oy; offZ = oz
        scaleX = if (sx > 0f) sx else 1f
        scaleY = if (sy > 0f) sy else 1f
        scaleZ = if (sz > 0f) sz else 1f
        customCalibration = true
    }

    fun resetCalibration() = synchronized(lock) {
        offX = 0f; offY = 0f; offZ = 0f
        scaleX = 1f; scaleY = 1f; scaleZ = 1f
        customCalibration = false
    }

    private fun calibratedLocked(): FloatArray? {
        // 未设置自定义校准：优先用系统校准后的传感器读数；设置后：用未校准原始值叠加用户校准
        if (customCalibration) {
            val src = rawMag ?: calMag ?: return null
            return floatArrayOf(
                (src[0] - offX) * scaleX,
                (src[1] - offY) * scaleY,
                (src[2] - offZ) * scaleZ
            )
        }
        val src = calMag ?: rawMag ?: return null
        return floatArrayOf(src[0], src[1], src[2])
    }

    /** 校准后的磁场 [x, y, z]（μT）；没有数据返回空数组。 */
    fun value(): FloatArray = synchronized(lock) {
        calibratedLocked() ?: FloatArray(0)
    }

    /** 原始（未校准）磁场 [x, y, z]。没有未校准传感器时退回校准传感器读数。 */
    fun raw(): FloatArray = synchronized(lock) {
        (rawMag ?: calMag)?.copyOf() ?: FloatArray(0)
    }

    /** 系统估计的硬铁偏置 [x, y, z]（来自未校准地磁传感器）。 */
    fun bias(): FloatArray = synchronized(lock) {
        magBias?.copyOf() ?: FloatArray(0)
    }

    fun accuracyOf(): Int = accuracy

    /** 倾斜补偿后的磁航向角（0~360°）；数据不足返回 NaN。 */
    fun heading(): Float {
        val m: FloatArray
        val a: FloatArray
        synchronized(lock) {
            m = calibratedLocked() ?: return Float.NaN
            a = accel ?: return Float.NaN
        }
        val r = FloatArray(9)
        if (!SensorManager.getRotationMatrix(r, null, a, m)) return Float.NaN
        val o = FloatArray(3)
        SensorManager.getOrientation(r, o)
        var deg = Math.toDegrees(o[0].toDouble()).toFloat()
        if (deg < 0f) deg += 360f
        if (deg >= 360f) deg -= 360f
        return deg
    }

    /** 磁倾角（°）：世界坐标系下磁场方向与水平面的夹角，向下为正。 */
    fun inclination(): Float {
        val m: FloatArray
        val a: FloatArray
        synchronized(lock) {
            m = calibratedLocked() ?: return Float.NaN
            a = accel ?: return Float.NaN
        }
        val r = FloatArray(9)
        if (!SensorManager.getRotationMatrix(r, null, a, m)) return Float.NaN
        // R 的行是「东 / 北 / 天」三个世界轴在设备坐标系下的分量；三、行 = 天向(Up)。
        // 北半球地磁指向北方并向下，所以「天向分量」为负，向下分量取其相反数。
        val east = r[0] * m[0] + r[1] * m[1] + r[2] * m[2]
        val north = r[3] * m[0] + r[4] * m[1] + r[5] * m[2]
        val up = r[6] * m[0] + r[7] * m[1] + r[8] * m[2]
        val down = -up
        return Math.toDegrees(atan2(down.toDouble(), hypot(east.toDouble(), north.toDouble()))).toFloat()
    }

    /** 本机磁力计情况，设置页/自检用。 */
    fun available(ctx: Context): String {
        val sm = ctx.applicationContext.getSystemService(Context.SENSOR_SERVICE) as? SensorManager
            ?: return ""
        val sensors = try {
            channels(sm).available()
        } catch (_: RuntimeException) {
            return ""
        }
        return sensors.joinToString("\n") { s ->
            val hz = if (s.minDelay > 0) 1_000_000 / s.minDelay else 0
            "${s.name}@${hz}Hz"
        }
    }
}
