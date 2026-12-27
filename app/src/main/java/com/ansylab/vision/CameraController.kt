package com.ansylab.vision

import android.content.Context
import android.util.Size
import android.view.Surface
import androidx.camera.camera2.interop.Camera2CameraInfo
import androidx.camera.core.CameraSelector
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.ImageProxy
import androidx.camera.core.resolutionselector.AspectRatioStrategy
import androidx.camera.core.resolutionselector.ResolutionSelector
import androidx.camera.core.resolutionselector.ResolutionStrategy
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.core.content.ContextCompat
import androidx.lifecycle.LifecycleOwner
import androidx.lifecycle.DefaultLifecycleObserver
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleRegistry
import java.util.concurrent.CountDownLatch
import kotlin.concurrent.write
import java.util.concurrent.Executors
import java.util.concurrent.locks.ReentrantReadWriteLock

/**
 * CameraX 取帧器（只有 ImageAnalysis，不再绑定 Preview）。
 *
 * 方向：`setTargetRotation(ROTATION_0)` + `setOutputImageRotationEnabled(true)`，
 * 让 CameraX 按竖屏把画面转正；个别机型/预览尺寸不支持时，rotationDegrees 会非 0，
 * Python 侧再按这个值转一次（见 ansylab.Frame）。
 */
@androidx.annotation.OptIn(androidx.camera.camera2.interop.ExperimentalCamera2Interop::class)
@android.annotation.SuppressLint("StaticFieldLeak")  // 传入的是 applicationContext
class CameraController(
    private val context: Context,
    host: LifecycleOwner
) {
    // CameraX 在宿主 DESTROYED 时会自行解绑，解绑后 ImageProxy 的地址立即失效。
    // 随页面暂停取帧，等最后一个读者归还后再销毁相机的生命周期。
    private val lifecycleOwner = CameraLifetime(host)
    private val main = android.os.Handler(android.os.Looper.getMainLooper())
    private var useCase: ImageAnalysis? = null
    private var closing: CountDownLatch? = null
    private var disposed = false
    private val analyzerExecutor = Executors.newSingleThreadExecutor()

    /**
     * 帧投递与 reset 之间的闸门。
     *
     * stop() 拿写锁再调 NativeCamera.reset()，保证清理时没有 onFrame 正在往 native
     * 里塞 ImageProxy；否则会出现「proxy 塞进去后没人 close」——CameraX 不再出帧，
     * 表现就是多次开关后偶发卡死。
     */
    private val frameGate = ReentrantReadWriteLock()

    /**
     * 启停代次。每次 start()/stop() 都 +1：
     * provider 是异步拿到的，如果在等待期间又发生了一次 stop→start，
     * 先前那次回调就不能再 bind，否则会把新会话的相机状态搞乱。
     */
    private val generation = java.util.concurrent.atomic.AtomicInteger(0)

    private var provider: ProcessCameraProvider? = null

    /** bind 之后拿到的 CameraX Camera，闪光灯要靠它控制。 */
    @Volatile private var boundCamera: androidx.camera.core.Camera? = null
        set(camera) {
            field = camera
            if (active === this) {
                // 以 CameraX 实际绑定的相机为准，覆盖默认后摄、找不到指定 ID 后回退和重绑。
                CameraCatalog.currentId = camera?.let {
                    runCatching { Camera2CameraInfo.from(it.cameraInfo).cameraId }.getOrNull()
                }
            }
        }

    @Volatile
    private var running = false

    /** 期望的相机帧率；0 表示用系统默认（通常 30）。 */
    @Volatile
    private var requestedFps: Int = 0

    /** 当前使用的 camera id；null 表示用默认后置主摄。 */
    @Volatile
    private var requestedId: String? = null

    companion object {
        /** 期望的对焦模式（none/auto/continuous/infinity），由设置页决定。 */
        @Volatile
        private var desiredFocus: String = "continuous"

        /** 设置对焦模式；相机已在运行时立即生效。 */
        fun applyFocus(mode: String): String {
            desiredFocus = when (mode) {
                "auto", "continuous", "infinity", "none" -> mode
                else -> "continuous"
            }
            return ""
        }

        /** 当前实例（用于运行中切对焦）。 */
        @Volatile
        var active: CameraController? = null
            private set
    }

    fun start(
        requestWidth: Int, requestHeight: Int, cameraId: String? = null, fps: Int = 0
    ) {
        onMainThread {
            check(!disposed) { "程序页已销毁" }
            closing?.let { done ->
                check(tryFinishStop(done)) { "上一帧仍在使用，请先关闭 Frame 再重新打开相机" }
            }
            startOnMain(requestWidth, requestHeight, cameraId, fps)
        }
    }

    private fun startOnMain(requestWidth: Int, requestHeight: Int, cameraId: String?, fps: Int) {
        if (running) {
            PyBridge.log("[camera] 已在运行，忽略重复启动")
            return
        }
        active = this
        requestedId = cameraId
        requestedFps = fps
        running = true
        val token = generation.incrementAndGet()

        val future = ProcessCameraProvider.getInstance(context)
        future.addListener({
            // 期间又发生过 stop/start：这次回调已经过期，不能 bind。
            if (disposed || !running || token != generation.get()) {
                PyBridge.log("[camera] 启动回调已过期（token=$token gen=${generation.get()}）")
                return@addListener
            }
            try {
                val cameraProvider = future.get()
                provider = cameraProvider

                // 用 ResolutionSelector 明确要 4:3 + 请求的分辨率。
                // 不能用已废弃的 setTargetResolution：部分机型会返回正方形帧，
                // 既费带宽又不好用。
                val resolutionSelector = ResolutionSelector.Builder()
                    .setAspectRatioStrategy(AspectRatioStrategy.RATIO_4_3_FALLBACK_AUTO_STRATEGY)
                    .setResolutionStrategy(
                        ResolutionStrategy(
                            Size(requestWidth, requestHeight),
                            ResolutionStrategy.FALLBACK_RULE_CLOSEST_LOWER_THEN_HIGHER
                        )
                    )
                    .build()

                val analysisBuilder = ImageAnalysis.Builder()
                    .setResolutionSelector(resolutionSelector)
                    .setTargetRotation(Surface.ROTATION_0)
                    .setOutputImageRotationEnabled(true)
                    .setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST)
                    .setOutputImageFormat(ImageAnalysis.OUTPUT_IMAGE_FORMAT_RGBA_8888)

                // 对焦模式（由脚本 Camera(focus=...) 指定）：bind 前用 Camera2 互操作设置
                try {
                    val af = when (desiredFocus) {
                        "auto" -> android.hardware.camera2.CaptureRequest.CONTROL_AF_MODE_AUTO
                        "infinity", "none" ->
                            android.hardware.camera2.CaptureRequest.CONTROL_AF_MODE_OFF
                        else ->
                            android.hardware.camera2.CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_PICTURE
                    }
                    val ext = androidx.camera.camera2.interop.Camera2Interop
                        .Extender(analysisBuilder)
                    ext.setCaptureRequestOption(
                        android.hardware.camera2.CaptureRequest.CONTROL_AF_MODE, af
                    )
                    // 帧率：0 表示不干预，其余请求固定区间（设备不支持会被忽略）
                    if (requestedFps > 0) {
                        ext.setCaptureRequestOption(
                            android.hardware.camera2.CaptureRequest.CONTROL_AE_TARGET_FPS_RANGE,
                            android.util.Range(requestedFps, requestedFps)
                        )
                    }
                } catch (_: Throwable) {
                }
                val analysis = analysisBuilder.build()
                useCase = analysis
                analysis.setAnalyzer(analyzerExecutor) { image -> onFrame(image, token) }

                val selector = buildSelector(cameraProvider, requestedId)
                boundCamera =
                    cameraProvider.bindToLifecycle(lifecycleOwner, selector, analysis)
                PyBridge.log(
                    "[camera] 已启动 ${requestWidth}x$requestHeight id=${CameraCatalog.currentId ?: "未知"}" +
                        " fps=${if (requestedFps > 0) requestedFps.toString() else "默认"}（native 帧池）"
                )

                // 看门狗：快速开关时 CameraX 偶尔会出现「绑定成功但不出帧」。
                // 2.5 秒内一帧都没来就解绑重绑一次，比让脚本一直读超时好。
                main.postDelayed({
                    // 第一帧可能已交给 Python。检查序号为零，在同一把锁内停收旧回调。
                    if (!running || disposed || token != generation.get()) return@postDelayed
                    val retry = frameGate.write {
                        if (NativeCamera.frameSeq() != 0L || NativeCamera.pinnedMask() != 0) {
                            return@postDelayed
                        }
                        generation.incrementAndGet()
                    }
                    PyBridge.log("[camera] 2.5s 没有帧，重新绑定一次")
                    try {
                        boundCamera = null
                        cameraProvider.unbind(analysis)
                        analysis.setAnalyzer(analyzerExecutor) { image -> onFrame(image, retry) }
                        boundCamera = cameraProvider.bindToLifecycle(
                            lifecycleOwner, buildSelector(cameraProvider, requestedId), analysis
                        )
                    } catch (t: Throwable) {
                        PyBridge.log("[camera] 重新绑定失败: $t")
                        stopOnMain()
                    }
                }, 2500)
            } catch (t: Throwable) {
                PyBridge.log("[camera] 启动失败: $t")
                stopOnMain()
            }
        }, ContextCompat.getMainExecutor(context))
    }

    /** 脚本可在持有 Frame 时请求 stop，不能在这里等待它自己归还。 */
    fun stop() {
        onMainThread { stopOnMain() }
    }

    /** 只在脚本退出后的后台队列里等待。新脚本必须等本次解绑完成。 */
    fun stopAndWait() {
        check(android.os.Looper.myLooper() !== android.os.Looper.getMainLooper())
        onMainThread { stopOnMain() }.await()
    }

    private fun stopOnMain(): CountDownLatch {
        closing?.let { return it }
        running = false
        boundCamera = null
        generation.incrementAndGet()   // 让还没执行的启动回调作废
        val done = CountDownLatch(1)
        closing = done
        pollStop(done)
        return done
    }

    private fun pollStop(done: CountDownLatch) {
        if (!tryFinishStop(done)) main.postDelayed({ pollStop(done) }, 16)
    }

    private fun tryFinishStop(done: CountDownLatch): Boolean {
        if (closing !== done) return true
        // 等分析线程里正在处理的那一帧走完，再清 native 状态
        if (!frameGate.write { NativeCamera.reset() }) return false
        try {
            useCase?.let {
                it.clearAnalyzer()
                provider?.unbind(it)
            }
        } catch (t: Throwable) {
            // 退出时忽略解绑异常，但保留错误并终止旧的绑定，避免污染下一次打开。
            PyBridge.log("[camera] 解绑失败: $t")
            lifecycleOwner.reset()
        } finally {
            useCase = null
            provider = null
            if (active === this) active = null
            // native 的硬件显示缓冲已经被 reset 释放，UI 侧的 hwBitmaps 也必须一起清，
            // 否则下次 prepareDisplay() 会认为缓冲还可用，直接画到已释放的内存上（黑屏）。
            try {
                PyBridge.resetDisplayState()
                if (disposed) releaseOwner()
            } finally {
                closing = null
                done.countDown()
            }
        }
        return true
    }

    /** Activity 可先销毁。仍有脚本时，最终释放由 stopAndWait 完成。 */
    fun dispose() {
        disposed = true
        if (!running && useCase == null && closing == null) releaseOwner()
    }

    private fun releaseOwner() {
        lifecycleOwner.destroy()
        analyzerExecutor.shutdown()
    }

    private fun onFrame(image: ImageProxy, token: Int) {
        frameGate.readLock().lock()
        try {
            // 已经停止（解绑后可能还会漏进来一两帧）：直接还给相机，
            // 绝不能进 native，否则 reset 之后没人 close 它。
            if (!running || token != generation.get()) {
                image.close()
                return
            }
            val plane = image.planes[0]
            if (plane.pixelStride != 4) {
                PyBridge.log("[camera] 意外的 pixelStride=${plane.pixelStride}，跳过该帧")
                image.close()
                return
            }
            // 借给 native：成功后由 native 在 Python 读完时 close，
            // 这里不能 close，否则正在被读的 buffer 会被回收。
            NativeCamera.pushFrame(
                image,
                plane.buffer,
                plane.rowStride,
                image.width,
                image.height,
                image.imageInfo.rotationDegrees
            )
        } catch (t: Throwable) {
            PyBridge.log("[camera] 处理帧失败: $t")
            try {
                image.close()
            } catch (_: Throwable) {
                // 忽略：可能已经被 native 关闭
            }
        } finally {
            frameGate.readLock().unlock()
        }
    }

    fun isRunning(): Boolean = running

    /** 当前相机是否带闪光灯。 */
    fun hasFlash(): Boolean = boundCamera?.cameraInfo?.hasFlashUnit() == true

    /**
     * 开关闪光灯。
     *
     * 必须走 CameraX 的 cameraControl：相机已被 CameraX 占用时，
     * 不能用 CameraManager.setTorchMode：相机已占用时会报 CAMERA_IN_USE。
     */
    fun setTorch(on: Boolean): String {
        val cam = boundCamera ?: return "相机还没启动"
        if (cam.cameraInfo.hasFlashUnit() != true) return "当前相机没有闪光灯"
        return try {
            cam.cameraControl.enableTorch(on)
            ""
        } catch (t: Throwable) {
            "闪光灯切换失败: ${t.message}"
        }
    }

    /**
     * 按 camera id 构造选择器；id 为空或找不到就退回默认后置主摄。
     *
     * Camera2CameraInfo 能拿到原始 id，比按焦距猜可靠。
     */
    private fun buildSelector(
        provider: ProcessCameraProvider,
        id: String?
    ): CameraSelector {
        if (id == null) return CameraSelector.DEFAULT_BACK_CAMERA
        val exists = provider.availableCameraInfos.any { info ->
            runCatching { Camera2CameraInfo.from(info).cameraId == id }.getOrDefault(false)
        }
        if (!exists) {
            PyBridge.log("[camera] 找不到 camera id=$id，退回默认后置")
            return CameraSelector.DEFAULT_BACK_CAMERA
        }
        return CameraSelector.Builder()
            .addCameraFilter { infos ->
                infos.filter { info ->
                    runCatching { Camera2CameraInfo.from(info).cameraId == id }
                        .getOrDefault(false)
                }
            }
            .build()
    }

}

/** 前后台状态跟随宿主，最后一次销毁由 CameraController 在解绑后显式执行。 */
private class CameraLifetime(private val host: LifecycleOwner) : LifecycleOwner, DefaultLifecycleObserver {
    private var state = LifecycleRegistry(this)
    override val lifecycle: Lifecycle get() = state

    init {
        state.currentState = Lifecycle.State.CREATED
        host.lifecycle.addObserver(this)
    }

    override fun onStart(owner: LifecycleOwner) {
        state.currentState = Lifecycle.State.STARTED
    }

    override fun onStop(owner: LifecycleOwner) {
        state.currentState = Lifecycle.State.CREATED
    }

    fun reset() {
        state.currentState = Lifecycle.State.DESTROYED
        state = LifecycleRegistry(this)
        state.currentState = if (host.lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED)) {
            Lifecycle.State.STARTED
        } else Lifecycle.State.CREATED
    }

    fun destroy() {
        host.lifecycle.removeObserver(this)
        state.currentState = Lifecycle.State.DESTROYED
    }
}
