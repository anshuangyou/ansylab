package com.ansylab.vision

import android.content.Context
import android.hardware.camera2.CameraCaptureSession
import android.hardware.camera2.CaptureRequest
import android.hardware.camera2.TotalCaptureResult
import android.util.Range
import android.util.Size
import android.view.Surface
import androidx.camera.camera2.interop.Camera2CameraInfo
import androidx.camera.core.CameraInfo
import androidx.camera.core.CameraSelector
import androidx.camera.core.CameraState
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
import java.lang.ref.WeakReference
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicLong
import kotlin.concurrent.read
import kotlin.concurrent.write
import java.util.concurrent.Executors
import java.util.concurrent.locks.ReentrantReadWriteLock

/**
 * 普通档走 CameraX ImageAnalysis，显式选择的纹理预览和高速档走单独的 Camera2 会话。
 *
 * 方向：按当前屏幕旋转设置目标方向，让 CameraX 把画面转正。
 * 个别机型/预览尺寸不支持时，rotationDegrees 会非 0，
 * Python 侧再按这个值转一次（见 ansylab.Frame）。
 */
@androidx.annotation.OptIn(androidx.camera.camera2.interop.ExperimentalCamera2Interop::class)
class CameraController(
    context: Context,
    host: LifecycleOwner
) {
    // 传入的是 applicationContext，控制器只保留应用上下文。
    private val context = context.applicationContext
    // CameraX 在宿主 DESTROYED 时会自行解绑，解绑后 ImageProxy 的地址立即失效。
    // 随页面暂停取帧，等最后一个读者归还后再销毁相机的生命周期。
    private val lifecycleOwner = CameraLifetime(host)
    private val main = android.os.Handler(android.os.Looper.getMainLooper())
    private var useCase: ImageAnalysis? = null
    @Volatile private var fast: FastCamera? = null
    private val stopFastInBackground = object : DefaultLifecycleObserver {
        override fun onStop(owner: LifecycleOwner) {
            if (fast != null) stopOnMain()
        }
    }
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
    private var releasingAnalysis: CameraInfo? = null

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

    // CameraX KEEP_ONLY_LATEST 会跳过来不及分析的帧。用 Camera2 完成回调独立计数。
    @Volatile private var captureCounter = AtomicLong()
    fun capturedFrames(): Long = captureCounter.get()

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
        @Volatile private var activeRef: WeakReference<CameraController>? = null
        val active: CameraController? get() = activeRef?.get()
    }

    enum class Mode { ANALYSIS, PREVIEW, HIGH_SPEED }

    fun start(
        requestWidth: Int, requestHeight: Int, cameraId: String? = null, fps: Int = 0,
        mode: Mode = Mode.ANALYSIS
    ) {
        onMainThread {
            check(!disposed) { "程序页已销毁" }
            closing?.let { done ->
                check(tryFinishStop(done)) {
                    if (fast?.closed?.count == 1L) "上一台相机正在释放，请稍后重试"
                    else "上一帧仍在使用，请先关闭 Frame 再重新打开相机"
                }
            }
            startOnMain(requestWidth, requestHeight, cameraId, fps, mode)
        }
    }

    private fun startOnMain(
        requestWidth: Int, requestHeight: Int, cameraId: String?, fps: Int, mode: Mode
    ) {
        if (running) {
            PyBridge.log("[camera] 已在运行，忽略重复启动")
            return
        }
        activeRef = WeakReference(this)
        requestedId = cameraId
        requestedFps = fps
        running = true
        val token = generation.incrementAndGet()

        if (mode != Mode.ANALYSIS) {
            startPreview(requestWidth, requestHeight, cameraId, fps, mode == Mode.HIGH_SPEED, token)
            return
        }
        releasingAnalysis = null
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

                val selector = buildSelector(cameraProvider, requestedId)
                val cameraId = selector.filter(cameraProvider.availableCameraInfos).firstOrNull()
                    ?.let { Camera2CameraInfo.from(it).cameraId }
                val mode = if (requestedFps > 0 && cameraId != null) {
                    runCatching {
                        CameraCatalog.analysisMode(context, cameraId, requestWidth, requestHeight, requestedFps)
                    }.getOrNull()
                } else null
                if (requestedFps > 30 && mode == null) {
                    throw IllegalArgumentException("镜头 $cameraId 不支持 ${requestWidth}x$requestHeight @ $requestedFps")
                }
                // 16:9 请求优先匹配 16:9。高速档不能悄悄换成另一个未校验帧率的尺寸。
                // 不能用已废弃的 setTargetResolution：部分机型会返回正方形帧，
                // 既费带宽又不好用。
                val resolutionSelector = ResolutionSelector.Builder()
                    .setAspectRatioStrategy(
                        if (requestWidth * 9L == requestHeight * 16L) {
                            AspectRatioStrategy.RATIO_16_9_FALLBACK_AUTO_STRATEGY
                        } else AspectRatioStrategy.RATIO_4_3_FALLBACK_AUTO_STRATEGY
                    )
                    .setResolutionStrategy(
                        ResolutionStrategy(
                            Size(requestWidth, requestHeight),
                            if (requestedFps > 30) ResolutionStrategy.FALLBACK_RULE_NONE
                            else ResolutionStrategy.FALLBACK_RULE_CLOSEST_LOWER_THEN_HIGHER
                        )
                    )
                    .build()

                val analysisBuilder = ImageAnalysis.Builder()
                    .setResolutionSelector(resolutionSelector)
                    .setTargetRotation(lifecycleOwner.displayRotation)
                    .setOutputImageRotationEnabled(true)
                    .setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST)
                    .setOutputImageFormat(ImageAnalysis.OUTPUT_IMAGE_FORMAT_RGBA_8888)

                val af = when (desiredFocus) {
                    "auto" -> CaptureRequest.CONTROL_AF_MODE_AUTO
                    "infinity", "none" -> CaptureRequest.CONTROL_AF_MODE_OFF
                    else -> CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_PICTURE
                }
                val ext = androidx.camera.camera2.interop.Camera2Interop.Extender(analysisBuilder)
                ext.setCaptureRequestOption(CaptureRequest.CONTROL_AF_MODE, af)
                if (mode != null) {
                    ext.setCaptureRequestOption(
                        CaptureRequest.CONTROL_AE_TARGET_FPS_RANGE, Range(mode.low, mode.high)
                    )
                } else if (requestedFps != 0) {
                    PyBridge.log("[camera] 没有匹配的 AE 区间，使用系统默认帧率")
                }
                // 每次新建分析用例时替换计数器。旧会话的延迟回调只能写入旧计数器。
                val counter = AtomicLong()
                captureCounter = counter
                ext.setSessionCaptureCallback(object : CameraCaptureSession.CaptureCallback() {
                    override fun onCaptureCompleted(
                        session: CameraCaptureSession, request: CaptureRequest, result: TotalCaptureResult
                    ) {
                        counter.incrementAndGet()
                    }
                })
                val analysis = analysisBuilder.build()
                useCase = analysis
                analysis.setAnalyzer(analyzerExecutor) { image -> onFrame(image, token) }

                boundCamera =
                    cameraProvider.bindToLifecycle(lifecycleOwner, selector, analysis)
                PyBridge.log(
                    "[camera] 已启动 ${requestWidth}x$requestHeight id=${CameraCatalog.currentId ?: "未知"}" +
                        " AE=${mode?.let { "${it.low}-${it.high}" } ?: "系统默认"}（native 帧池）"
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

    private fun startPreview(
        w: Int, h: Int, id: String?, fps: Int, highSpeed: Boolean, token: Int,
        deadline: Long = android.os.SystemClock.uptimeMillis() + 1000L
    ) {
        if (!running || token != generation.get()) return
        try {
            check(!disposed && lifecycleOwner.lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED)) {
                "只能在前台开启相机"
            }
            // CameraX unbind 仅发起关闭。抢在设备归还前 openCamera 会使真机偶发误回退。
            val previous = releasingAnalysis?.cameraState?.value?.type
            if (previous != null && previous != CameraState.Type.CLOSED &&
                android.os.SystemClock.uptimeMillis() < deadline) {
                main.postDelayed({ startPreview(w, h, id, fps, highSpeed, token, deadline) }, 20)
                return
            }
            releasingAnalysis = null
            require(!id.isNullOrBlank()) { "需要选择镜头" }
            val range = requireNotNull(CameraCatalog.previewMode(context, id, w, h, fps, highSpeed)) {
                "镜头 $id 不支持所选模式 ${w}x$h @ $fps"
            }
            val counter = AtomicLong()
            captureCounter = counter
            val camera = FastCamera(context, id, w, h, range, highSpeed, counter,
                displayRotation = lifecycleOwner.displayRotation,
                deliver = { owner, buffer, width, height, rotation ->
                    frameGate.read {
                        if (running && token == generation.get()) {
                            if (CameraCatalog.currentId != id && active === this) CameraCatalog.currentId = id
                            NativeCamera.pushFrame(owner, buffer, width * 4, width, height, rotation)
                        } else owner.close()
                    }
                },
                onError = { error ->
                    main.post {
                        if (running && token == generation.get()) {
                            PyBridge.log("[camera] Camera2 取帧失败: $error")
                            stopOnMain()
                        }
                    }
                }
            )
            camera.start()
            fast = camera
            lifecycleOwner.lifecycle.addObserver(stopFastInBackground)
        } catch (t: Throwable) {
            PyBridge.log("[camera] Camera2 启动失败: $t")
            stopOnMain()
        }
    }

    /** 仅在后台线程等设备释放，不等脚本自己仍持有的 Frame。 */
    fun stop() {
        val deviceClosed = onMainThread {
            val latch = fast?.closed
            stopOnMain()
            latch
        }
        if (deviceClosed != null && !main.looper.isCurrentThread) {
            deviceClosed.await(1800, TimeUnit.MILLISECONDS)
        }
    }

    /** 只在脚本退出后的后台队列里等待。新脚本必须等本次解绑完成。 */
    fun stopAndWait() {
        check(android.os.Looper.myLooper() !== android.os.Looper.getMainLooper())
        onMainThread { stopOnMain() }.await()
    }

    private fun stopOnMain(): CountDownLatch {
        closing?.let { return it }
        frameGate.write {
            running = false
            boundCamera?.let { releasingAnalysis = it.cameraInfo }
            boundCamera = null
            generation.incrementAndGet()   // 让还没执行的启动回调作废
        }
        fast?.let { camera ->
            lifecycleOwner.lifecycle.removeObserver(stopFastInBackground)
            camera.close()
            // HAL 可能阻塞工作线程。旧回调已按代次隔离，独立缓冲仍由租约保活。
            // 超时后允许清理脚本，绝不强制回收仍在被 Python 读取的帧。
            main.postDelayed({
                if (fast === camera && camera.closed.count != 0L) {
                    PyBridge.log("[camera] Camera2 释放超时，后台继续释放设备")
                    fast = null
                }
            }, 1700)
        }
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
        if (fast?.closed?.count == 1L) return false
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
            fast = null
            provider = null
            if (active === this) activeRef = null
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
        // 立即解除宿主观察。相机自己的生命周期仍等所有帧归还后再销毁。
        lifecycleOwner.detachHost()
        if (!running && useCase == null && closing == null) releaseOwner()
    }

    private fun releaseOwner() {
        releasingAnalysis = null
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
        if (fast != null) return "纹理预览和高速档暂不支持闪光灯，请切换到普通档"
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
internal class CameraLifetime(
    host: LifecycleOwner,
    private val createRegistry: (LifecycleOwner) -> LifecycleRegistry = ::LifecycleRegistry
) : LifecycleOwner, DefaultLifecycleObserver {
    private val hostRef = WeakReference(host)
    val displayRotation: Int
        get() = (hostRef.get() as? android.app.Activity)?.display?.rotation ?: Surface.ROTATION_0
    private var state = createRegistry(this)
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
        state = createRegistry(this)
        state.currentState = if (hostRef.get()?.lifecycle?.currentState?.isAtLeast(Lifecycle.State.STARTED) == true) {
            Lifecycle.State.STARTED
        } else Lifecycle.State.CREATED
    }

    fun detachHost() {
        hostRef.get()?.lifecycle?.removeObserver(this)
        hostRef.clear()
    }

    fun destroy() {
        detachHost()
        state.currentState = Lifecycle.State.DESTROYED
    }
}
