package com.ansylab.vision

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.hardware.camera2.CameraCaptureSession
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraConstrainedHighSpeedCaptureSession
import android.hardware.camera2.CameraDevice
import android.hardware.camera2.CameraManager
import android.hardware.camera2.CaptureRequest
import android.hardware.camera2.TotalCaptureResult
import android.hardware.camera2.params.OutputConfiguration
import android.hardware.camera2.params.SessionConfiguration
import android.os.Handler
import android.os.HandlerThread
import android.util.Range
import java.nio.ByteBuffer
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executor
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicLong

/**
 * 只在用户显式选择纹理预览或高速档时启动。相机独占一个 SurfaceTexture，
 * 不附加 ImageReader 或录像 Surface。GL 读回和 Camera2 状态变化都在同一线程。
 */
internal class FastCamera(
    private val context: Context,
    private val id: String,
    private val width: Int,
    private val height: Int,
    private val mode: CameraRates.Mode,
    private val highSpeed: Boolean,
    private val counter: AtomicLong,
    private val displayRotation: Int,
    private val deliver: (AutoCloseable, ByteBuffer, Int, Int, Int) -> Unit,
    private val onError: (Throwable) -> Unit
) : AutoCloseable {
    // native 最多保留三帧，再留一个写缓冲。被 Python 持有的帧直到 JNI close 才能重用。
    private class Lease(size: Int) : AutoCloseable {
        val buffer: ByteBuffer = ByteBuffer.allocateDirect(size)
        private val busy = AtomicBoolean()
        fun take() = busy.compareAndSet(false, true)
        override fun close() = busy.set(false)
    }

    val closed = CountDownLatch(1)
    private val closing = AtomicBoolean()
    private val thread = HandlerThread("AnsyLab-Camera2")
    private lateinit var handler: Handler
    private val executor = Executor { task ->
        // 超时关停后 HAL 仍可能回调 onOpened，必须接收并关闭迟来的设备。
        if (!handler.post(task)) context.mainExecutor.execute(task)
    }
    private var opening = false
    private var device: CameraDevice? = null
    private var session: CameraCaptureSession? = null
    private var reader: FastTextureReader? = null
    private var writing: Lease? = null

    fun start() {
        thread.start()
        handler = Handler(thread.looper)
        handler.post {
            if (closing.get()) return@post
            try {
                val manager = context.getSystemService(CameraManager::class.java)
                val info = manager.getCameraCharacteristics(id)
                val rotation = WindowPolicy.frameRotation(
                    info.get(CameraCharacteristics.SENSOR_ORIENTATION) ?: 0,
                    displayRotation,
                    info.get(CameraCharacteristics.LENS_FACING) == CameraCharacteristics.LENS_FACING_FRONT
                )
                // 表面尺寸必须精确匹配相机档位。只在 GPU 读回前等比缩小，减少 CPU 带宽。
                val w = minOf(width, 640)
                val h = maxOf(1, (height.toLong() * w / width).toInt())
                val buffers = Array(4) { Lease(Math.multiplyExact(w * 4, h)) }
                reader = FastTextureReader(width, height, w, h, handler,
                    acquire = {
                        if (closing.get()) null else {
                            writing = buffers.firstOrNull { it.take() }
                            writing?.buffer
                        }
                    },
                    submit = { buffer ->
                        val owner = checkNotNull(writing)
                        check(owner.buffer === buffer)
                        if (closing.get()) owner.close() else deliver(owner, buffer, w, h, rotation)
                        writing = null
                    },
                    failure = ::fail
                )
                if (closing.get()) return@post
                check(context.checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
                    "未授予相机权限"
                }
                manager.openCamera(id, executor, deviceCallback)
                opening = true
            } catch (t: Throwable) {
                fail(t)
            }
        }
    }

    private val deviceCallback = object : CameraDevice.StateCallback() {
        override fun onOpened(camera: CameraDevice) {
            opening = false
            if (closing.get()) {
                camera.close()
                return
            }
            device = camera
            try {
                val surface = checkNotNull(reader).surface
                val request = camera.createCaptureRequest(CameraDevice.TEMPLATE_RECORD).apply {
                    addTarget(surface)
                    set(CaptureRequest.CONTROL_AE_TARGET_FPS_RANGE, Range(mode.low, mode.high))
                }.build()
                val type = if (highSpeed) SessionConfiguration.SESSION_HIGH_SPEED
                    else SessionConfiguration.SESSION_REGULAR
                val config = SessionConfiguration(
                    type, listOf(OutputConfiguration(surface)), executor, sessionCallback(request)
                )
                config.sessionParameters = request
                camera.createCaptureSession(config)
            } catch (t: Throwable) {
                fail(t)
            }
        }

        override fun onDisconnected(camera: CameraDevice) = deviceError(camera, "相机已断开")

        override fun onError(camera: CameraDevice, error: Int) = deviceError(camera, "相机错误 $error")

        override fun onClosed(camera: CameraDevice) {
            opening = false
            if (device === camera) device = null
            if (closing.get()) finishClose() else fail(IllegalStateException("相机意外关闭"))
        }
    }

    private fun deviceError(camera: CameraDevice, message: String) {
        opening = false
        if (closing.get()) camera.close() else {
            device = camera
            fail(IllegalStateException(message))
        }
    }

    private fun sessionCallback(request: CaptureRequest) = object : CameraCaptureSession.StateCallback() {
        override fun onConfigured(configured: CameraCaptureSession) {
            if (closing.get()) {
                configured.close()
                return
            }
            session = configured
            try {
                val requests = if (highSpeed) {
                    val fast = configured as CameraConstrainedHighSpeedCaptureSession
                    val burst = fast.createHighSpeedRequestList(request)
                    fast.setRepeatingBurst(burst, captures, handler)
                    burst.size
                } else {
                    configured.setRepeatingRequest(request, captures, handler)
                    1
                }
                PyBridge.log("[camera] Camera2 id=$id ${width}x$height AE=${mode.low}-${mode.high} 高速=$highSpeed 请求数=$requests")
            } catch (t: Throwable) {
                fail(t)
            }
        }

        override fun onConfigureFailed(configured: CameraCaptureSession) {
            runCatching { configured.close() }
            fail(IllegalStateException("镜头 $id 拒绝所选帧率或尺寸"))
        }
    }

    private val captures = object : CameraCaptureSession.CaptureCallback() {
        override fun onCaptureCompleted(
            session: CameraCaptureSession, request: CaptureRequest, result: TotalCaptureResult
        ) {
            if (counter.incrementAndGet() == 10L) {
                val range = result[TotalCaptureResult.CONTROL_AE_TARGET_FPS_RANGE]
                val duration = result[TotalCaptureResult.SENSOR_FRAME_DURATION]
                PyBridge.log("[camera] Camera2 返回 AE=$range 帧时长(ns)=$duration")
            }
        }
    }

    private fun fail(t: Throwable) {
        if (closing.compareAndSet(false, true)) {
            onError(t)
            handler.post(::release)
        }
    }

    override fun close() {
        if (closing.compareAndSet(false, true)) handler.post(::release)
    }

    private fun release() {
        val waitForDevice = opening || device != null
        runCatching { session?.close() }
        session = null
        runCatching { device?.close() }
        device = null
        // 优先等设备停止写入再销毁表面。部分 ROM 可能一直不回调 onClosed。
        if (waitForDevice) handler.postDelayed(::finishClose, 1200) else finishClose()
    }

    private fun finishClose() {
        if (closed.count == 0L) return
        runCatching { reader?.close() }
        reader = null
        writing?.close()
        writing = null
        closed.countDown()
        thread.quitSafely()
    }
}
