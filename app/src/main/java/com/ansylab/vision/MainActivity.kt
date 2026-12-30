package com.ansylab.vision

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.ColorSpace
import android.hardware.HardwareBuffer
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.View
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.core.graphics.createBitmap
import androidx.core.view.WindowCompat
import com.ansylab.vision.databinding.ActivityMainBinding
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import java.io.File

/**
 * 只做三件事：
 *   1. 承载三个页面（主页 / 程序页 / 设置）和底部导航
 *   2. 管理相机、Python、显示缓冲这些「引擎」资源
 *   3. 把 Python 画好的帧转交给当前可见的程序页（DisplaySink）
 *
 * 页面本身在 HomeFragment / AppFragment / SettingsFragment。
 */
class MainActivity : AppCompatActivity() {

    private lateinit var binding: ActivityMainBinding
    private lateinit var camera: CameraController

    private val mainHandler = Handler(Looper.getMainLooper())

    /** 当前可见的程序页；没有时为 null，帧直接丢弃。 */
    @Volatile private var sink: DisplaySink? = null

    private var displayBitmap: Bitmap? = null

    /** 当前正在跑的脚本绝对路径 / 最近一次启动来源（防重复启动用）。 */
    private var runningPath: String? = null

    @Volatile
    private var presentScheduled = false

    @Volatile
    private var lastDisplaySeq = -1L

    private var hwBitmaps: Array<Bitmap>? = null
    private var hwWidth = 0
    private var hwHeight = 0

    private val requestCamera =
        registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted: Boolean ->
            // 相机由脚本的 Camera.open() 启动；这里只负责拿到权限
            if (granted) {
                log("[app] 相机权限已授予")
            } else {
                log("[app] 没有相机权限，ansylab.camera 读不到画面")
            }
        }

    private val recordPermissionLock = Any()
    private val recordPermissionWaiters = ArrayList<java.util.concurrent.CompletableFuture<Boolean>>()
    private var recordPermissionPending = false

    private val requestRecord =
        registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted: Boolean ->
            // 麦克风只在脚本真正使用时申请；拒绝后脚本收到 PermissionError。
            if (granted) {
                log("[app] 麦克风权限已授予")
            } else {
                log("[app] 没有麦克风权限，ansylab.Microphone 无法录音")
            }
            finishRecordPermission(granted)
        }

    private val btPermissionLock = Any()
    private val btPermissionWaiters =
        ArrayList<java.util.concurrent.CompletableFuture<Map<String, Boolean>>>()
    private var btPermissionPending = false

    private val requestBtPermissions =
        registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { result ->
            log("[app] 蓝牙权限结果: $result")
            finishBtPermissions(result)
        }

    private val btEnableLock = Any()
    private val btEnableWaiters = ArrayList<java.util.concurrent.CompletableFuture<Boolean>>()
    private var btEnablePending = false

    private val requestBtEnable =
        registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { result ->
            finishBtEnable(result.resultCode == RESULT_OK)
        }

    private fun finishBtPermissions(result: Map<String, Boolean>) {
        val waiters = synchronized(btPermissionLock) {
            btPermissionPending = false
            btPermissionWaiters.toList().also { btPermissionWaiters.clear() }
        }
        for (waiter in waiters) waiter.complete(result)
    }

    private fun finishBtEnable(granted: Boolean) {
        val waiters = synchronized(btEnableLock) {
            btEnablePending = false
            btEnableWaiters.toList().also { btEnableWaiters.clear() }
        }
        for (waiter in waiters) waiter.complete(granted)
    }

    private fun requiredBluetoothPermissions(needScan: Boolean): Array<String> {
        val list = ArrayList<String>()
        if (android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.S) {
            list.add(Manifest.permission.BLUETOOTH_CONNECT)
            if (needScan) list.add(Manifest.permission.BLUETOOTH_SCAN)
        } else if (needScan) {
            list.add(Manifest.permission.ACCESS_FINE_LOCATION)
        }
        return list.toTypedArray()
    }

    /**
     * 脚本首次扫描或连接蓝牙时申请权限；返回 granted / denied / timeout / cancelled / unavailable。
     */
    fun ensureBluetoothPermissions(needScan: Boolean, timeoutMs: Long): String {
        val required = requiredBluetoothPermissions(needScan)
        if (required.isEmpty()) return "granted"
        if (required.all {
                ContextCompat.checkSelfPermission(this, it) == PackageManager.PERMISSION_GRANTED
            }
        ) {
            return "granted"
        }
        if (timeoutMs <= 0) return "denied"

        val waiter = java.util.concurrent.CompletableFuture<Map<String, Boolean>>()
        var launch = false
        var request = emptyArray<String>()
        synchronized(btPermissionLock) {
            if (isFinishing || isDestroyed) return "unavailable"
            btPermissionWaiters.add(waiter)
            if (!btPermissionPending) {
                btPermissionPending = true
                launch = true
                request = required.filter {
                    ContextCompat.checkSelfPermission(this, it) != PackageManager.PERMISSION_GRANTED
                }.toTypedArray()
            }
        }
        if (launch) {
            mainHandler.post {
                if (isFinishing || isDestroyed) {
                    finishBtPermissions(emptyMap())
                } else {
                    try {
                        requestBtPermissions.launch(request)
                    } catch (t: Throwable) {
                        log("[app] 申请蓝牙权限失败: $t")
                        finishBtPermissions(emptyMap())
                    }
                }
            }
        }

        val deadline = android.os.SystemClock.uptimeMillis() + timeoutMs
        try {
            while (true) {
                if (waiter.isDone) {
                    try {
                        waiter.get()
                    } catch (_: Throwable) {
                    }
                    val ok = required.all {
                        ContextCompat.checkSelfPermission(this, it) == PackageManager.PERMISSION_GRANTED
                    }
                    if (ok) return "granted"
                    if (PyBridge.shouldStop()) return "cancelled"
                    return "denied"
                }
                if (PyBridge.shouldStop()) return "cancelled"
                val remaining = deadline - android.os.SystemClock.uptimeMillis()
                if (remaining <= 0) {
                    if (!waiter.isDone) return "timeout"
                    continue
                }
                try {
                    waiter.get(minOf(remaining, 100L), java.util.concurrent.TimeUnit.MILLISECONDS)
                } catch (_: java.util.concurrent.TimeoutException) {
                } catch (_: InterruptedException) {
                    Thread.currentThread().interrupt()
                    return "cancelled"
                } catch (_: Throwable) {
                    return "denied"
                }
            }
        } finally {
            if (!waiter.isDone) {
                synchronized(btPermissionLock) { btPermissionWaiters.remove(waiter) }
            }
        }
    }

    /** 已获得连接权限的前提下查询蓝牙开关状态。 */
    fun isBluetoothEnabled(): Boolean {
        if (android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.S &&
            ContextCompat.checkSelfPermission(this, Manifest.permission.BLUETOOTH_CONNECT) !=
            PackageManager.PERMISSION_GRANTED
        ) {
            return false
        }
        return try {
            BluetoothHub.enabled(this)
        } catch (_: Throwable) {
            false
        }
    }

    /** 蓝牙关闭时弹出系统开启确认框，返回 enabled / disabled / timeout / cancelled / unavailable。 */
    fun ensureBluetoothEnabled(timeoutMs: Long): String {
        if (isBluetoothEnabled()) return "enabled"
        if (BluetoothHub.adapter(this) == null) return "unavailable"
        if (timeoutMs <= 0) return "disabled"

        val waiter = java.util.concurrent.CompletableFuture<Boolean>()
        var launch = false
        synchronized(btEnableLock) {
            if (isFinishing || isDestroyed) return "unavailable"
            btEnableWaiters.add(waiter)
            if (!btEnablePending) {
                btEnablePending = true
                launch = true
            }
        }
        if (launch) {
            mainHandler.post {
                if (isFinishing || isDestroyed) {
                    finishBtEnable(false)
                } else {
                    try {
                        requestBtEnable.launch(Intent(android.bluetooth.BluetoothAdapter.ACTION_REQUEST_ENABLE))
                    } catch (t: Throwable) {
                        log("[app] 请求开启蓝牙失败: $t")
                        finishBtEnable(false)
                    }
                }
            }
        }

        val deadline = android.os.SystemClock.uptimeMillis() + timeoutMs
        try {
            while (true) {
                if (waiter.isDone) {
                    val accepted = try {
                        waiter.get()
                    } catch (_: Throwable) {
                        false
                    }
                    if (isBluetoothEnabled()) return "enabled"
                    if (PyBridge.shouldStop()) return "cancelled"
                    return "disabled"
                }
                if (PyBridge.shouldStop()) return "cancelled"
                val remaining = deadline - android.os.SystemClock.uptimeMillis()
                if (remaining <= 0) {
                    if (!waiter.isDone) return "timeout"
                    continue
                }
                try {
                    waiter.get(minOf(remaining, 100L), java.util.concurrent.TimeUnit.MILLISECONDS)
                } catch (_: java.util.concurrent.TimeoutException) {
                } catch (_: InterruptedException) {
                    Thread.currentThread().interrupt()
                    return "cancelled"
                } catch (_: Throwable) {
                    return "disabled"
                }
            }
        } finally {
            if (!waiter.isDone) {
                synchronized(btEnableLock) { btEnableWaiters.remove(waiter) }
            }
        }
    }

    private fun finishRecordPermission(granted: Boolean) {
        val waiters = synchronized(recordPermissionLock) {
            recordPermissionPending = false
            recordPermissionWaiters.toList().also { recordPermissionWaiters.clear() }
        }
        for (waiter in waiters) waiter.complete(granted)
    }

    /**
     * 供脚本线程同步调用：已授权立即返回，否则在主线程弹出系统权限对话框并等待结果。
     * 等待期间检查停止标志，切页时不会把旧脚本卡在对话框上。
     */
    fun ensureRecordPermission(timeoutMs: Long): String {
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) ==
            PackageManager.PERMISSION_GRANTED
        ) {
            return "granted"
        }
        if (timeoutMs <= 0) return "denied"

        val waiter = java.util.concurrent.CompletableFuture<Boolean>()
        var launch = false
        synchronized(recordPermissionLock) {
            if (isFinishing || isDestroyed) return "unavailable"
            recordPermissionWaiters.add(waiter)
            if (!recordPermissionPending) {
                recordPermissionPending = true
                launch = true
            }
        }
        if (launch) {
            mainHandler.post {
                if (isFinishing || isDestroyed) {
                    finishRecordPermission(false)
                } else {
                    try {
                        requestRecord.launch(Manifest.permission.RECORD_AUDIO)
                    } catch (t: Throwable) {
                        log("[app] 申请麦克风权限失败: $t")
                        finishRecordPermission(false)
                    }
                }
            }
        }

        val deadline = android.os.SystemClock.uptimeMillis() + timeoutMs
        try {
            while (true) {
                if (waiter.isDone) {
                    val granted = try {
                        waiter.get()
                    } catch (_: Throwable) {
                        false
                    }
                    if (granted) return "granted"
                    if (PyBridge.shouldStop()) return "cancelled"
                    return "denied"
                }
                if (PyBridge.shouldStop()) return "cancelled"
                val remaining = deadline - android.os.SystemClock.uptimeMillis()
                if (remaining <= 0) {
                    // 回调可能刚好在超时这一刻完成，优先采用真实结果。
                    if (!waiter.isDone) return "timeout"
                    continue
                }
                try {
                    val granted = waiter.get(minOf(remaining, 100L), java.util.concurrent.TimeUnit.MILLISECONDS)
                    if (granted) return "granted"
                    if (PyBridge.shouldStop()) return "cancelled"
                    return "denied"
                } catch (_: java.util.concurrent.TimeoutException) {
                    // 继续检查停止标志与总超时。
                } catch (_: InterruptedException) {
                    Thread.currentThread().interrupt()
                    return "cancelled"
                } catch (_: Throwable) {
                    return "denied"
                }
            }
        } finally {
            if (!waiter.isDone) {
                synchronized(recordPermissionLock) { recordPermissionWaiters.remove(waiter) }
            }
        }
    }

    override fun attachBaseContext(newBase: android.content.Context) {
        // 先按用户选的语言包一层，再让系统加载资源
        super.attachBaseContext(LocaleHelper.wrap(newBase))
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // 普通手机维持原有竖屏。大屏与多窗口跟随系统，避免在折叠屏或分屏中反复请求方向。
        val orientation = WindowPolicy.orientation(resources.configuration.smallestScreenWidthDp, isInMultiWindowMode)
        if (requestedOrientation != orientation) requestedOrientation = orientation
        WindowCompat.setDecorFitsSystemWindows(window, false)
        binding = ActivityMainBinding.inflate(layoutInflater)
        setContentView(binding.root)

        // 系统栏、挖孔和键盘取每个方向的最大边距。每次覆盖，不叠加旋转前的边距。
        androidx.core.view.ViewCompat.setOnApplyWindowInsetsListener(binding.root) { v, insets ->
            val bars = insets.getInsets(
                androidx.core.view.WindowInsetsCompat.Type.systemBars() or
                    androidx.core.view.WindowInsetsCompat.Type.displayCutout() or
                    androidx.core.view.WindowInsetsCompat.Type.ime()
            )
            v.setPadding(bars.left, bars.top, bars.right, bars.bottom)
            insets
        }
        androidx.core.view.ViewCompat.requestApplyInsets(binding.root)

        if (!Python.isStarted()) {
            Python.start(AndroidPlatform(this))
        }

        camera = CameraController(applicationContext, this)
        PyBridge.attach(this)

        installCrashHandler()
        checkLastCrash()
        // 触发一次目录准备（顺带清掉老版本留下的 qnn_ctx_*.onnx）
        Storage.ensure(this)

        setupNav()
        if (savedInstanceState == null) showHome()

        logPythonVersion()
        logNativeVersion()
        ensureCameraPermission()
        if (savedInstanceState == null) handleLaunchIntent(intent)
    }

    // ------------------------------------------------------------------ 导航

    private fun setupNav() {
        binding.tabApps.setOnClickListener { showHome() }
        binding.tabSettings.setOnClickListener { showSettings() }
    }

    fun showHome() {
        supportFragmentManager.beginTransaction()
            .replace(R.id.navHost, HomeFragment())
            .commitNow()
        setTab(settings = false)
        setBottomNavVisible(true)
    }

    // ---------------------------------------------------------------- 崩溃处理

    /**
     * 未捕获异常落盘到 logs/crash_last.txt。
     *
     * 只保留最后一次：崩溃后重启一次就能看到，不会越积越多。
     * 写完后把异常交回系统默认处理器，保证行为和原来一致（对话框/杀进程）。
     */
    private fun installCrashHandler() {
        // 进程只注册一次。不要让默认异常处理器长期持有 Activity 或串起旧页面。
        if (crashHandlerInstalled) return
        val app = applicationContext
        val version = appVersionSafe()
        val prev = Thread.getDefaultUncaughtExceptionHandler()
        Thread.setDefaultUncaughtExceptionHandler { thread, error ->
            try {
                val f = java.io.File(Storage.logs(app), CRASH_FILE)
                val sw = java.io.StringWriter()
                error.printStackTrace(java.io.PrintWriter(sw))
                val text = buildString {
                    append("time: ").append(java.text.SimpleDateFormat(
                        "yyyy-MM-dd HH:mm:ss", java.util.Locale.US
                    ).format(java.util.Date())).append('\n')
                    append("thread: ").append(thread.name).append('\n')
                    append("device: ").append(DeviceInfo.model()).append('\n')
                    append("android: ").append(DeviceInfo.androidVersion()).append('\n')
                    append("app: ").append(version).append('\n')
                    append("\n").append(sw.toString())
                }
                f.writeText(text)
                PyBridge.log("[crash] 已记录到 " + f.absolutePath)
            } catch (_: Throwable) {
            }
            prev?.uncaughtException(thread, error)
        }
        crashHandlerInstalled = true
    }

    /** 上次是否异常退出：是就弹提示，可直接跳日志页。 */
    private fun checkLastCrash() {
        val f = java.io.File(Storage.logs(this), CRASH_FILE)
        if (!f.exists()) return
        val head = try {
            f.readLines().filter { it.isNotBlank() }.take(6).joinToString("\n")
        } catch (_: Throwable) {
            ""
        }
        mainHandler.postDelayed({
            if (isFinishing || isDestroyed) return@postDelayed
            androidx.appcompat.app.AlertDialog.Builder(this)
                .setTitle(R.string.crash_title)
                .setMessage(head.ifEmpty { getString(R.string.crash_empty) })
                .setPositiveButton(R.string.crash_view) { _, _ ->
                    f.delete()
                    showLogs()
                }
                .setNegativeButton(R.string.crash_dismiss) { _, _ ->
                    f.delete()
                }
                .show()
        }, 400)
    }

    private fun appVersionSafe(): String = try {
        packageManager.getPackageInfo(packageName, 0).versionName ?: "?"
    } catch (_: Throwable) {
        "?"
    }

    /** 打开日志页。 */
    fun showLogs() {
        supportFragmentManager.beginTransaction()
            .replace(R.id.navHost, LogFragment())
            .commitNow()
        setTab(settings = true)
        setBottomNavVisible(false)
    }

    /** 脚本异常：显示在当前程序页上。 */
    fun postScriptError(text: String) {
        val token = pageToken
        if (PyBridge.shouldStop()) return
        runOnUiThread {
            if (!scripts.isCurrent(token)) return@runOnUiThread
            log("[py] 脚本异常: " + text.lineSequence().lastOrNull { it.isNotBlank() })
            val f = supportFragmentManager.findFragmentById(R.id.navHost) as? AppFragment
            f?.showScriptError(text)
        }
    }

    fun showSettings() {
        supportFragmentManager.beginTransaction()
            .replace(R.id.navHost, SettingsFragment())
            .commitNow()
        setTab(settings = true)
        setBottomNavVisible(true)
    }

    /** 程序页不显示底部导航，只靠返回键回上一级。 */
    private fun setBottomNavVisible(visible: Boolean) {
        val v = if (visible) View.VISIBLE else View.GONE
        binding.bottomNav.visibility = v
        binding.navDivider.visibility = v
    }

    private fun setTab(settings: Boolean) {
        val active = ContextCompat.getColor(this, R.color.ink)
        val idle = ContextCompat.getColor(this, R.color.ink_secondary)
        binding.tabAppsLabel.setTextColor(if (settings) idle else active)
        binding.tabSettingsLabel.setTextColor(if (settings) active else idle)
    }

    /** 打开一个程序：进程序页并自动运行。 */
    fun openApp(app: AppEntry) {
        // 防重复：同一个程序已经在显示就不要再 replace 一次。
        // am start 可能先 onCreate 后 onNewIntent，各调一次 openApp，
        // 于是出现两个 AppFragment，各自 onStart 各跑一份脚本。
        val shown = supportFragmentManager.findFragmentById(R.id.navHost) as? AppFragment
        if (shown != null && shown.currentAppName == app.name) {
            log("[page] 已在 ${app.name}，忽略重复打开")
            return
        }
        val fragment = AppFragment.newInstance(app.name, null)
        supportFragmentManager.beginTransaction()
            .replace(R.id.navHost, fragment)
            .commitNow()
        setTab(settings = false)
        setBottomNavVisible(false)
    }

    /** 兼容 ADB 通道：直接给一个 .py 路径（不在 apps/ 里）。 */
    fun openScript(path: String) {
        val shown = supportFragmentManager.findFragmentById(R.id.navHost) as? AppFragment
        if (shown?.currentScriptPath == path) return
        val fragment = AppFragment.newInstance(null, path)
        supportFragmentManager.beginTransaction()
            .replace(R.id.navHost, fragment)
            .commitNow()
        setTab(settings = false)
        setBottomNavVisible(false)
    }

    // -------------------------------------------------------------- 页面回调

    fun registerSink(s: DisplaySink) {
        sink = s
        if (hwBitmaps != null && hwWidth > 0 && hwHeight > 0) {
            s.onDisplayReady(hwWidth, hwHeight)
        }
    }

    fun unregisterSink(s: DisplaySink) {
        if (sink === s) sink = null
    }

    /** 程序页会话令牌：每次进页面 +1，用来丢弃「旧页面迟到的 stop」。 */
    @Volatile private var pageToken = 0

    fun startApp(app: AppEntry?, scriptPath: String?): Int {
        val path = app?.dir?.absolutePath ?: scriptPath
        // 防重复启动：同一个脚本已经在跑就别再起一个线程。
        // am start 可能触发两次 openApp（onCreate + onNewIntent），
        // 不拦的话同一脚本会跑两份，串口/相机互相抢占。
        if (path != null && path == runningPath && scripts.isCurrent(pageToken)) return pageToken
        runningPath = path
        val token = scripts.start { id, generation ->
            // 旧任务已经退出，回到主线程确认目标页仍在前台。
            val ready = onMainThread {
                if (!scripts.isCurrent(id) || isDestroyed) return@onMainThread false
                val page = supportFragmentManager.findFragmentById(R.id.navHost) as? AppFragment
                    ?: return@onMainThread false
                page.onScriptReady()
                true
            }
            if (!ready) return@start
            PyBridge.enterScript(this, camera)
            try {
                // 等排在前面的导入完成后再解析入口。
                val script = when {
                    app != null -> AppRepository.find(this, app.name)?.script
                    scriptPath != null -> resolveScript(scriptPath)
                    else -> null
                }
                if (script == null) {
                    log("[app] 这个程序里没有 .py 文件")
                } else if (scripts.isCurrent(id)) {
                    runScript(script, generation)
                }
            } catch (t: Throwable) {
                log("[app] 运行异常: ${t.message}")
                if (scripts.isCurrent(id)) postScriptError(t.toString())
            } finally {
                cleanupAfterStop()
            }
        }
        pageToken = token
        log("[page] start token=$token from=${callerTrace()}")
        mainHandler.postDelayed({
            if (scripts.waiting(token) && !isDestroyed) {
                val page = supportFragmentManager.findFragmentById(R.id.navHost) as? AppFragment
                page?.showScriptError(getString(R.string.script_stopping))
            }
        }, 1500)
        return token
    }

    /**
     * 相机不再由 Activity 提前启动，交给脚本的 `ansylab.Camera.open()`。
     *
     * 不能在启动脚本前先 startCamera()：旧脚本退出时的 `stopCamera()`
     * 看到的仍是「当前代」，会把刚启动的新相机一起关掉，
     * 表现为新会话读一帧之后就 `seq=0` 超时。
     */
    private fun ensureCameraPermission() {
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.CAMERA) !=
            PackageManager.PERMISSION_GRANTED
        ) {
            requestCamera.launch(Manifest.permission.CAMERA)
        }
    }

    /**
     * 程序页离开时调用。
     *
     * 快速开关时，旧页面的 onStop 可能晚于新页面的 onStart 执行；如果无条件
     * 关相机，就会把新会话刚起来的相机和帧池一起清掉——新脚本随即读帧超时
     * （native 侧能看到 frameSeq 被重置成 0）。所以带令牌比对。
     */
    fun stopApp(token: Int) {
        if (token != pageToken) {
            log("[page] stop token=$token 已过期（当前=$pageToken），忽略")
            return
        }
        log("[page] stop token=$token 生效")
        scripts.stop(token)
        runningPath = null
    }

    /** 始终在脚本队列中完成清理，返回后才允许启动下一个任务。 */
    private fun cleanupAfterStop() {
        // 脚本被强制结束时可能来不及关串口；这里兜底，
        // 否则下一个程序打开同一个串口会冲突。
        try {
            runCatching { SerialPortManager.close() }.onFailure { log("[serial] $it") }
            runCatching { ImuSensor.stop() }.onFailure { log("[imu] $it") }
            runCatching { Magnetometer.stop() }.onFailure { log("[mag] $it") }
            runCatching { Magnetometer.resetCalibration() }.onFailure { log("[mag] $it") }
            runCatching { YoloSession.close() }.onFailure { log("[yolo] $it") }
            camera.stopAndWait()
        } finally {
            PyBridge.leaveScript()
        }
    }

    /**
     * 清掉显示侧缓存的硬件缓冲。
     *
     * NativeCamera.reset() 会释放 native 的 AHardwareBuffer 引用，但这里的
     * hwBitmaps 还留着旧对象；不一起清的话 prepareDisplay() 会走「尺寸相同直接复用」
     * 的短路，把画面画进已经释放的缓冲 —— 表现就是切相机后彻底黑屏。
     */
    fun resetDisplay() {
        hwBitmaps = null
        hwWidth = 0
        hwHeight = 0
        displayBitmap = null
        lastDisplaySeq = -1L
        presentScheduled = false
    }

    // ---------------------------------------------------------------- 跑脚本

    private fun runScript(script: File, generation: Int) {
        log("[app] 开始运行 ${script.name}")
        Python.getInstance().getModule("runner").callAttr("run_file", script.absolutePath, generation)
        log("[app] 脚本结束")
    }

    /** 记录启动来源，重复启动时打出来方便定位。 */
    private fun callerTrace(): String = Throwable().stackTrace
        .drop(2)
        .take(4)
        .joinToString(" <- ") { "${it.className.substringAfterLast('.')}.${it.methodName}" }

    /** 导入和卸载按序执行，避开正在写入设置的脚本，也不占用 UI 线程。 */
    fun <T> changeApps(work: () -> T, done: (Result<T>) -> Unit) {
        scripts.afterScripts {
            val result = runCatching(work)
            mainHandler.post {
                if (!isDestroyed && !isFinishing) done(result)
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        // 已经在前台时再来一条 am start（带上 -e app / -e script），也要能切页
        handleLaunchIntent(intent)
    }

    // ---------------------------------------------------------------- intent

    /**
     * ADB / 上位机通道：
     *   -e app <文件夹名>         打开 apps/<文件夹名>
     *   -e script <绝对路径>      直接跑某个 .py
     *   -e importZip <绝对路径>   导入一个 project zip（等同主页「导入项目压缩包」）
     *   -e autorun true           打开后立即运行
     */
    private fun handleLaunchIntent(intent: Intent?) {
        val zipPath = intent?.getStringExtra("importZip")
        if (zipPath != null) {
            mainHandler.post {
                val f = java.io.File(zipPath)
                log("[app] 导入源 ${f.absolutePath} exists=${f.exists()} size=${if (f.exists()) f.length() else -1}")
                showHome()
                changeApps({ AppRepository.importZipFile(applicationContext, f) }) { result ->
                    log("[app] 导入 ${result.getOrNull()?.name ?: result.exceptionOrNull() ?: "失败"}")
                    val page = supportFragmentManager.findFragmentById(R.id.navHost) as? HomeFragment
                    page?.reload()
                }
            }
            return
        }

        val appName = intent?.getStringExtra("app")
        val scriptPath = intent?.getStringExtra("script")
        if (appName == null && scriptPath == null) return

        // 兼容 autorun 参数，AppFragment.onStart 是唯一的脚本启动入口。
        mainHandler.post {
            if (appName != null) {
                val app = AppRepository.find(this, appName)
                if (app != null) {
                    openApp(app)
                } else {
                    log("[app] 找不到程序 $appName")
                }
            } else if (scriptPath != null) {
                openScript(scriptPath)
            }
        }
    }

    private fun resolveScript(rawPath: String): File? {
        val direct = File(rawPath)
        if (direct.isFile) return direct
        val name = direct.name
        return listOf(
            File(Storage.scripts(this), name),
            File(Storage.ensure(this), name),
            File(filesDir, name),
            getExternalFilesDir(null)?.let { File(it, name) }
        ).firstOrNull { it != null && it.isFile }
    }

    // -------------------------------------------------------- PyBridge 回调

    fun onPresented() {
        if (hwBitmaps != null) {
            NativeCamera.endDraw()
        } else {
            NativeCamera.markPresented()
        }
        onNativeFrameReady()
    }

    fun prepareDisplay(width: Int, height: Int): Boolean {
        if (hwBitmaps != null && hwWidth == width && hwHeight == height) {
            sink?.onDisplayReady(width, height)
            return true
        }
        if (width <= 0 || height <= 0) return false

        return try {
            val usage = HardwareBuffer.USAGE_CPU_WRITE_OFTEN or
                HardwareBuffer.USAGE_GPU_SAMPLED_IMAGE
            val bufferA = HardwareBuffer.create(width, height, HardwareBuffer.RGBA_8888, 1, usage)
            val bufferB = HardwareBuffer.create(width, height, HardwareBuffer.RGBA_8888, 1, usage)
            val colorSpace = ColorSpace.get(ColorSpace.Named.SRGB)
            val bitmapA = Bitmap.wrapHardwareBuffer(bufferA, colorSpace)
            val bitmapB = Bitmap.wrapHardwareBuffer(bufferB, colorSpace)
            if (bitmapA == null || bitmapB == null) {
                log("[app] wrapHardwareBuffer 返回 null，退回软件显示")
                return false
            }
            if (!NativeCamera.setDisplayBuffers(bufferA, bufferB, width, height)) {
                log("[app] native 绑定硬件缓冲失败，退回软件显示")
                return false
            }
            hwBitmaps = arrayOf(bitmapA, bitmapB)
            hwWidth = width
            hwHeight = height
            displayBitmap = null
            lastDisplaySeq = -1L
            sink?.onDisplayReady(width, height)
            true
        } catch (t: Throwable) {
            log("[app] 硬件显示不可用: $t")
            false
        }
    }

    fun onNativeFrameReady() {
        if (presentScheduled) return
        presentScheduled = true
        mainHandler.post {
            presentScheduled = false
            drawNativeFrame()
        }
    }

    private fun drawNativeFrame() {
        val target = sink ?: return
        val seq = NativeCamera.displaySeq()
        if (seq == lastDisplaySeq) return
        lastDisplaySeq = seq

        val width = NativeCamera.displayWidth()
        val height = NativeCamera.displayHeight()
        if (width <= 0 || height <= 0) return

        val bitmaps = hwBitmaps
        if (bitmaps != null) {
            target.onFrame(bitmaps[NativeCamera.frontIndex()])
            return
        }

        var bitmap = displayBitmap
        if (bitmap == null || bitmap.width != width || bitmap.height != height) {
            bitmap = createBitmap(width, height, Bitmap.Config.ARGB_8888)
            displayBitmap = bitmap
        }
        val buffer = NativeCamera.displayBuffer() ?: return
        buffer.rewind()
        bitmap.copyPixelsFromBuffer(buffer)
        target.onFrame(bitmap)
    }

    /** PyBridge / native 的日志都走这里，转给当前页面显示一行，同时落盘。 */
    fun log(text: String) {
        val line = text.trim()
        if (line.isEmpty()) return
        PyBridge.logFile(line)
        if (Looper.myLooper() == Looper.getMainLooper()) {
            sink?.onLog(line)
        } else {
            mainHandler.post { sink?.onLog(line) }
        }
    }

    // ---------------------------------------------------------------- 杂项

    private external fun nativeVersion(): String

    private fun logNativeVersion() {
        try {
            // 版本号写进日志：远程排障时先确认对方装的是哪个包
            val ver = try {
                val pi = packageManager.getPackageInfo(packageName, 0)
                "${pi.versionName}(${pi.longVersionCode})"
            } catch (_: Throwable) {
                "?"
            }
            log("[app] AnsyLab v$ver / 设备 ${android.os.Build.MANUFACTURER} ${android.os.Build.MODEL} " +
                "/ SoC ${NpuInfo.soc()} / ${NpuInfo.pageSizeKb()}KB 页")
            // 一行看清「这个包带了哪几档 skel + 本机被判成什么架构」，
            // 远程排障时先看这行，能挡掉一半「装错包 / 认错芯片」的情况
            log("[app] Hexagon ${NpuInfo.archLabel()} / 随包 skel ${NpuInfo.bundledArchs()} " +
                "/ 库 ${if (NpuInfo.hasQnn()) "已打包" else "缺失"}")
            log("[app] JNI " + nativeVersion() + " / Python 就绪")
        } catch (t: Throwable) {
            log("[app] JNI 加载失败: $t")
        }
    }

    private fun logPythonVersion() {
        try {
            val version = Python.getInstance().getModule("platform")
                .callAttr("python_version").toString()
            log("[app] Python $version")
        } catch (t: Throwable) {
            log("[app] Python 启动失败: $t")
        }
    }

    override fun onDestroy() {
        scripts.stop(pageToken)
        finishRecordPermission(false)
        finishBtPermissions(emptyMap())
        finishBtEnable(false)
        PyBridge.detach(this)
        camera.dispose()
        super.onDestroy()
    }

    companion object {
        private const val CRASH_FILE = "crash_last.txt"
        private var crashHandlerInstalled = false
        private val scripts = ScriptQueue(PyBridge::newSession, PyBridge::requestStop)

        init {
            System.loadLibrary("ansylab")
        }
    }
}
