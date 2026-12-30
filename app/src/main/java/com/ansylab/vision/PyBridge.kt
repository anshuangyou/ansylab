package com.ansylab.vision

import java.util.concurrent.atomic.AtomicBoolean

/**
 * Python 与 Kotlin 之间的控制桥。
 *
 * 注意：像素数据**不走这里**。帧数据由 Python 用 ctypes 直接读 native 帧池，
 * 显示由 Python 画进 native 显示缓冲后调用 [present] 通知一次。
 * 这里只保留控制面（启动/停止/日志/路径），每次调用都是几十字节的参数。
 */
object PyBridge {

    private val bindings = ScriptBindings<MainActivity, CameraController>()
    private val activityRef get() = bindings.activityRef
    private val cameraRef get() = bindings.cameraRef?.get()

    private val stopRequested = AtomicBoolean(false)

    fun attach(activity: MainActivity) {
        bindings.attach(activity)
    }

    fun detach(activity: MainActivity) {
        bindings.detach(activity)
    }

    /** 新 Activity 可能已创建，旧任务仍须在原宿主上完成清理。 */
    fun enterScript(activity: MainActivity, camera: CameraController) {
        bindings.enter(activity, camera)
    }

    fun leaveScript() {
        stopRequested.set(true)
        try {
            SpeakerOutput.endSession(sessionGen())
            MicrophoneInput.endSession(sessionGen(), true)
            BluetoothHub.endSession(sessionGen(), true)
        } finally {
            bindings.leave()
        }
    }

    /** 当前 Activity（可能为空）；给需要 Context 的模块用。 */
    fun appContext(): MainActivity? = activityRef?.get()

    // ------------------------------------------------------------------ 相机

    @JvmStatic
    fun startCamera(width: Int, height: Int, fps: Int) {
        cameraRef?.start(width, height, null, fps)
    }

    /** 带 camera id 的启动；id 为空/找不到时退回默认后置主摄。 */
    @JvmStatic
    fun startCameraById(width: Int, height: Int, fps: Int, cameraId: String) {
        cameraRef?.start(width, height, cameraId.ifBlank { null }, fps)
    }

    @JvmStatic
    fun startPreviewCamera(width: Int, height: Int, fps: Int, cameraId: String, highSpeed: Boolean) {
        val mode = if (highSpeed) CameraController.Mode.HIGH_SPEED else CameraController.Mode.PREVIEW
        cameraRef?.start(width, height, cameraId, fps, mode)
    }

    @JvmStatic
    fun stopCamera() {
        cameraRef?.stop()
    }

    /** 相机停止后让 UI 也丢掉旧的硬件显示缓冲（否则下次会画到已释放的缓冲）。 */
    @JvmStatic
    fun resetDisplayState() {
        activityRef?.get()?.resetDisplay()
    }

    /** 相机清单（JSON 数组字符串）。 */
    @JvmStatic
    fun cameraList(): String {
        val ctx = activityRef?.get() ?: return "[]"
        return CameraCatalog.listJson(ctx)
    }

    /** 开/关闪光灯；返回空串表示成功。优先走 CameraX（已占用相机时 setTorchMode 会失败）。 */
    @JvmStatic
    fun cameraTorch(on: Boolean): String {
        val ctx = activityRef?.get() ?: return "Python 未就绪"
        val cam = cameraRef
        if (cam != null && cam.isRunning()) return cam.setTorch(on)
        // 相机没开时用系统手电筒模式，也能亮
        return CameraCatalog.setTorch(ctx, on)
    }

    @JvmStatic
    fun cameraTorchAvailable(): Boolean {
        val ctx = activityRef?.get() ?: return false
        val cam = cameraRef
        if (cam != null && cam.isRunning()) return cam.hasFlash()
        return CameraCatalog.torchAvailable(ctx)
    }

    /** 当前真正在用的 camera id（可能是默认选出来的）。 */
    @JvmStatic
    fun cameraCurrentId(): String = CameraCatalog.currentId ?: ""

    @JvmStatic
    fun cameraRunning(): Boolean = cameraRef?.isRunning() == true

    /** 完成采集和本机实际绘制的新帧。两者都不使用 Python 循环次数估算。 */
    @JvmStatic
    fun cameraFrameCounts(): LongArray = longArrayOf(
        cameraRef?.capturedFrames() ?: 0L, FramePreviewView.drawnFrames()
    )

    // ------------------------------------------------------------------ 麦克风

    @JvmStatic
    fun microphoneAvailable(): Boolean {
        val ctx = activityRef?.get() ?: return false
        return MicrophoneInput.available(ctx)
    }

    /**
     * 脚本首次打开麦克风时在主线程申请录音权限，并等待用户操作。
     * 返回值："granted" / "denied" / "timeout" / "cancelled" / "unavailable"。
     */
    @JvmStatic
    fun ensureRecordPermission(timeoutMs: Int): String {
        val ctx = activityRef?.get() ?: return "unavailable"
        return ctx.ensureRecordPermission(timeoutMs.coerceAtLeast(0).toLong())
    }

    @JvmStatic
    fun ensureBluetoothPermissions(needScan: Boolean, timeoutMs: Int): String {
        val ctx = activityRef?.get() ?: return "unavailable"
        return ctx.ensureBluetoothPermissions(needScan, timeoutMs.coerceAtLeast(0).toLong())
    }

    // ------------------------------------------------------------------ 蓝牙

    @JvmStatic
    fun bluetoothAvailable(): Boolean {
        val ctx = activityRef?.get() ?: return false
        return BluetoothHub.available(ctx)
    }

    @JvmStatic
    fun bluetoothEnabled(): Boolean {
        val ctx = activityRef?.get() ?: return false
        return ctx.isBluetoothEnabled()
    }

    @JvmStatic
    fun ensureBluetoothEnabled(timeoutMs: Int): String {
        val ctx = activityRef?.get() ?: return "unavailable"
        return ctx.ensureBluetoothEnabled(timeoutMs.coerceAtLeast(0).toLong())
    }

    @JvmStatic
    fun bluetoothList(): String {
        val ctx = activityRef?.get() ?: return "[]"
        return BluetoothHub.listBonded(ctx)
    }

    @JvmStatic
    fun bluetoothScan(generation: Int, durationMs: Int, serviceUuidsJson: String): String {
        val ctx = activityRef?.get() ?: return "[]"
        return BluetoothHub.scan(ctx, generation, durationMs, serviceUuidsJson)
    }

    @JvmStatic
    fun bluetoothPair(generation: Int, address: String, timeoutMs: Int): String {
        val ctx = activityRef?.get() ?: return "页面不可用"
        return BluetoothHub.pair(ctx, generation, address, timeoutMs)
    }

    @JvmStatic
    fun bluetoothOpenClassic(
        generation: Int,
        address: String,
        uuid: String,
        secure: Boolean,
        timeoutMs: Int,
    ): String {
        val ctx = activityRef?.get() ?: return "页面不可用"
        return BluetoothHub.openClassic(ctx, generation, address, uuid, secure, timeoutMs)
    }

    @JvmStatic
    fun bluetoothCloseClassic() = BluetoothHub.closeClassic()

    @JvmStatic
    fun bluetoothClassicActive(): Boolean = BluetoothHub.classicActive()

    @JvmStatic
    fun bluetoothClassicConnected(): Boolean = BluetoothHub.classicConnected()

    @JvmStatic
    fun bluetoothClassicError(): String = BluetoothHub.classicError()

    @JvmStatic
    fun bluetoothClassicWrite(data: ByteArray): String = BluetoothHub.classicWrite(data)

    @JvmStatic
    fun bluetoothClassicRead(maxBytes: Int, timeoutMs: Int): ByteArray =
        BluetoothHub.classicRead(maxBytes, timeoutMs)

    @JvmStatic
    fun bluetoothClassicAvailable(): Int = BluetoothHub.classicAvailable()

    @JvmStatic
    fun bluetoothClassicStats(): String = BluetoothHub.classicStats()

    @JvmStatic
    fun bluetoothOpenBle(generation: Int, address: String, timeoutMs: Int): String {
        val ctx = activityRef?.get() ?: return "页面不可用"
        return BluetoothHub.openBle(ctx, generation, address, timeoutMs)
    }

    @JvmStatic
    fun bluetoothCloseBle() = BluetoothHub.closeBle()

    @JvmStatic
    fun bluetoothBleActive(): Boolean = BluetoothHub.bleActive()

    @JvmStatic
    fun bluetoothBleConnected(): Boolean = BluetoothHub.bleConnected()

    @JvmStatic
    fun bluetoothBleError(): String = BluetoothHub.bleError()

    @JvmStatic
    fun bluetoothBleServices(): String = BluetoothHub.bleServices()

    @JvmStatic
    fun bluetoothBleRead(uuid: String, timeoutMs: Int): ByteArray? =
        BluetoothHub.bleRead(uuid, timeoutMs)

    @JvmStatic
    fun bluetoothBleWrite(uuid: String, data: ByteArray, response: Boolean, timeoutMs: Int): String =
        BluetoothHub.bleWrite(uuid, data, response, timeoutMs)

    @JvmStatic
    fun bluetoothBleSubscribe(uuid: String, enable: Boolean, timeoutMs: Int): String =
        BluetoothHub.bleSubscribe(uuid, enable, timeoutMs)

    @JvmStatic
    fun bluetoothBleRecv(uuid: String, maxBytes: Int, timeoutMs: Int): ByteArray =
        BluetoothHub.bleRecv(uuid, maxBytes, timeoutMs)

    @JvmStatic
    fun bluetoothBleMtu(): Int = BluetoothHub.bleMtu()

    @JvmStatic
    fun bluetoothBleRequestMtu(mtu: Int, timeoutMs: Int): String =
        BluetoothHub.bleRequestMtu(mtu, timeoutMs)

    // ------------------------------------------------------------------ 显示

    /** Python 画完一帧后调用；硬件路径下这里解锁并交换前后台，再通知 UI。 */
    @JvmStatic
    fun present() {
        activityRef?.get()?.onPresented()
    }

    /**
     * Python 首次 imshow（或尺寸变化）时调用，让 Kotlin 准备硬件显示缓冲。
     * 返回 false 时 Python 会退回软件缓冲 + copyPixelsFromBuffer。
     */
    @JvmStatic
    fun prepareDisplay(width: Int, height: Int): Boolean {
        return activityRef?.get()?.prepareDisplay(width, height) ?: false
    }

    @JvmStatic
    fun log(message: String?) {
        val text = message ?: ""
        val act = activityRef?.get()
        if (act != null) {
            // MainActivity.log 内部已经会落盘，这里不要再写一次，
            // 否则每条日志都会出现两遍（看起来像「脚本跑了两份」，实际是重复写）。
            act.log(text)
        } else {
            appendToFile(text)
        }
    }

    private val logLock = Any()

    /** 供 MainActivity 复用的落盘方法（避免 MainActivity.log 递归回 PyBridge.log）。 */
    @JvmStatic
    fun logFile(text: String?) {
        appendToFile(text ?: "")
    }

    private fun appendToFile(text: String) {
        val ctx = activityRef?.get() ?: return
        if (text.isEmpty()) return
        synchronized(logLock) {
            try {
                val dir = Storage.logs(ctx)
                val f = java.io.File(dir, "native.log")
                // 超过 2 MB 就重开，避免无限增长（太小会在复现过程中把关键日志截掉）
                if (f.length() > 2 * 1024 * 1024) f.delete()
                f.appendText(text.trimEnd() + "\n")
            } catch (_: Throwable) {
            }
            // 日志根目录在内部存储时，再镜像一份到 /sdcard/Android/data/<包名>/files/ansylab.log。
            // 远程排障就靠它：不用调试包、不用 root，让用户把文件发过来即可。
            if (!Storage.isExternal(ctx)) mirrorExternal(ctx, text)
        }
    }

    /** 外部目录里的日志镜像，方便 adb / 文件管理器直接取。 */
    private fun mirrorExternal(ctx: MainActivity, text: String) {
        try {
            val dir = ctx.getExternalFilesDir(null) ?: return
            val f = java.io.File(dir, "ansylab.log")
            if (f.length() > 4L * 1024 * 1024) f.delete()
            f.appendText(text.trimEnd() + "\n")
        } catch (_: Throwable) {
        }
    }

    /** libansylab.so 的绝对路径，供 Python 的 ctypes 加载。 */
    @JvmStatic
    fun nativeLibPath(): String {
        val ctx = activityRef?.get() ?: return ""
        return ctx.applicationInfo.nativeLibraryDir + "/libansylab.so"
    }

    /** jniLibs 解压后的目录：QNN 的 libQnnHtp.so 就在这里。 */
    @JvmStatic
    fun nativeLibDir(): String {
        val ctx = activityRef?.get() ?: return ""
        return ctx.applicationInfo.nativeLibraryDir
    }

    /** 设置里选的 NPU 性能模式（burst / balanced / high_performance / power_saver）。 */
    @JvmStatic
    /**
     * NPU 性能模式：固定用最高性能（burst）。
     *
     * 不在设置里提供「均衡/省电」：本 App 的场景是实时推理，
     * 降频只会掉帧，所以不再暴露给用户。
     */
    fun npuPerfMode(): String = "burst"

    // ------------------------------------------------------------------ IMU

    /** 开始采集；kinds 用逗号分隔（accel,gyro,rotation...）。返回空串表示成功。 */
    @JvmStatic
    fun imuStart(kinds: String, rateHz: Int): String {
        val ctx = activityRef?.get() ?: return "Python 未就绪"
        val list = kinds.split(',').map { it.trim() }.filter { it.isNotEmpty() }
        return ImuSensor.start(ctx, list.ifEmpty { listOf("accel") }, rateHz)
    }

    @JvmStatic
    fun imuStop() = ImuSensor.stop()

    /** 某个传感器的原始值；没有数据返回空数组。 */
    @JvmStatic
    fun imuValue(kind: String): FloatArray = ImuSensor.value(kind)

    @JvmStatic
    fun imuAccuracy(kind: String): Int = ImuSensor.accuracyOf(kind)

    /** 欧拉角（度）：[方位角, 俯仰, 横滚]。 */
    @JvmStatic
    fun imuEuler(): FloatArray = ImuSensor.euler()

    /** 3x3 旋转矩阵，行优先。 */
    @JvmStatic
    fun imuRotationMatrix(): FloatArray = ImuSensor.rotationMatrix()

    /**
     * 一次性取 9 个数：加速度(3) + 角速度(3) + 欧拉角(3)。
     *
     * 分三次调用要过三次 JNI，循环只能跑到 70Hz 左右；
     * 合起来一次拿，200Hz 采样才跟得上。
     */
    @JvmStatic
    fun imuSample(): FloatArray {
        val a = ImuSensor.value("accel")
        val g = ImuSensor.value("gyro")
        val e = ImuSensor.euler()
        if (a.size < 3 || g.size < 3 || e.size < 3) return FloatArray(0)
        return floatArrayOf(
            a[0], a[1], a[2],
            g[0], g[1], g[2],
            e[0], e[1], e[2]
        )
    }

    @JvmStatic
    fun imuAvailable(): String {
        val ctx = activityRef?.get() ?: return ""
        return ImuSensor.available(ctx)
    }

    @JvmStatic
    fun imuRunning(): Boolean = ImuSensor.running

    // ------------------------------------------------------------------ 磁力计

    /** 开始采集磁力计（同时注册加速度计做倾斜补偿）；返回空串表示成功。 */
    @JvmStatic
    fun magStart(rateHz: Int): String {
        val ctx = activityRef?.get() ?: return "Python 未就绪"
        return Magnetometer.start(ctx, rateHz)
    }

    @JvmStatic
    fun magStop() = Magnetometer.stop()

    @JvmStatic
    fun magRunning(): Boolean = Magnetometer.running

    /** 校准后的磁场 [x, y, z]（μT）；没有数据返回空数组。 */
    @JvmStatic
    fun magValue(): FloatArray = Magnetometer.value()

    /** 未校准的原始磁场 [x, y, z]。 */
    @JvmStatic
    fun magRaw(): FloatArray = Magnetometer.raw()

    /** 系统估计的硬铁偏置 [x, y, z]。 */
    @JvmStatic
    fun magBias(): FloatArray = Magnetometer.bias()

    /** 倾斜补偿后的磁航向角（0~360°），无数据返回 NaN。 */
    @JvmStatic
    fun magHeading(): Float = Magnetometer.heading()

    /** 磁倾角（°），无数据返回 NaN。 */
    @JvmStatic
    fun magInclination(): Float = Magnetometer.inclination()

    @JvmStatic
    fun magAccuracy(): Int = Magnetometer.accuracyOf()

    @JvmStatic
    fun magSetCalibration(ox: Float, oy: Float, oz: Float, sx: Float, sy: Float, sz: Float) =
        Magnetometer.setCalibration(ox, oy, oz, sx, sy, sz)

    @JvmStatic
    fun magResetCalibration() = Magnetometer.resetCalibration()

    @JvmStatic
    fun magAvailable(): String {
        val ctx = activityRef?.get() ?: return ""
        return Magnetometer.available(ctx)
    }

    // ------------------------------------------------------ 控件（PyQt 风格布局树）
    //
    // Python 侧封装在 ansylab.py 的 QWidget / QLayout 系列类里，
    // 这里只做最薄的一层转发，避免在 JNI 边界上做任何逻辑。

    @JvmStatic
    fun clearWidgets() = WidgetStore.clear()

    /** 新建一个控件节点（类型见 WidgetStore.TYPE_*），返回节点 id。 */
    @JvmStatic
    fun widgetNew(type: String): String = WidgetStore.newWidget(type)

    /** 新建一个布局节点（vbox/hbox/grid/form/stack），返回节点 id。 */
    @JvmStatic
    fun layoutNew(type: String): String = WidgetStore.newLayout(type)

    /** 把 child 加入 parent（root、布局或容器控件）的末尾。 */
    @JvmStatic
    fun nodeAdd(
        parentId: String, childId: String, stretch: Int,
        row: Int, col: Int, rowSpan: Int, colSpan: Int, title: String
    ): Boolean = WidgetStore.nodeAdd(parentId, childId, stretch, row, col, rowSpan, colSpan, title)

    @JvmStatic
    fun nodeInsert(
        parentId: String, index: Int, childId: String, stretch: Int,
        row: Int, col: Int, rowSpan: Int, colSpan: Int, title: String
    ): Boolean = WidgetStore.nodeInsert(parentId, index, childId, stretch, row, col, rowSpan, colSpan, title)

    @JvmStatic
    fun nodeAddStretch(
        parentId: String, stretch: Int, row: Int, col: Int, rowSpan: Int, colSpan: Int
    ): String = WidgetStore.nodeAddStretch(parentId, stretch, row, col, rowSpan, colSpan)

    @JvmStatic
    fun nodeRemove(parentId: String, childId: String): Boolean =
        WidgetStore.nodeRemove(parentId, childId)

    @JvmStatic
    fun widgetRemove(id: String) = WidgetStore.removeNode(id)

    @JvmStatic
    fun nodeType(id: String): String = WidgetStore.nodeType(id)

    @JvmStatic
    fun nodeParent(id: String): String = WidgetStore.parentOf(id)

    @JvmStatic
    fun nodeChildren(id: String): Int = WidgetStore.childCount(id)

    @JvmStatic
    fun nodeSetStretch(parentId: String, index: Int, stretch: Int) =
        WidgetStore.nodeSetStretch(parentId, index, stretch)

    @JvmStatic
    fun nodeSetChildTitle(parentId: String, index: Int, title: String) =
        WidgetStore.nodeSetChildTitle(parentId, index, title)

    @JvmStatic
    fun layoutSetSpacing(id: String, dp: Int) = WidgetStore.setLayoutSpacing(id, dp)

    @JvmStatic
    fun layoutSetMargins(id: String, left: Int, top: Int, right: Int, bottom: Int) =
        WidgetStore.setLayoutMargins(id, left, top, right, bottom)

    @JvmStatic
    fun layoutSetStretch(id: String, isRow: Boolean, index: Int, stretch: Int) =
        WidgetStore.setGridStretch(id, isRow, index, stretch)

    @JvmStatic
    fun nodeSetIndex(id: String, index: Int) = WidgetStore.setStackIndex(id, index)

    @JvmStatic
    fun nodeIndex(id: String): Int = WidgetStore.stackIndex(id)

    @JvmStatic
    fun widgetSetInt(id: String, key: String, value: Int) = WidgetStore.setIntProp(id, key, value)

    @JvmStatic
    fun widgetSetFloat(id: String, key: String, value: Double) = WidgetStore.setFloatProp(id, key, value)

    @JvmStatic
    fun widgetSetStr(id: String, key: String, value: String) = WidgetStore.setStrProp(id, key, value)

    @JvmStatic
    fun widgetInt(id: String, key: String): Int = WidgetStore.intProp(id, key)

    @JvmStatic
    fun widgetStr(id: String, key: String): String = WidgetStore.strProp(id, key)

    @JvmStatic
    fun widgetSetBool(id: String, key: String, value: Boolean) = WidgetStore.setBoolProp(id, key, value)

    @JvmStatic
    fun widgetBoolProp(id: String, key: String): Boolean = WidgetStore.boolProp(id, key)

    @JvmStatic
    fun widgetSetRange(id: String, min: Double, max: Double, step: Double) =
        WidgetStore.setRange(id, min, max, step)

    @JvmStatic
    fun widgetSetTable(id: String, rows: Int, cols: Int, header: String, cellsJson: String) =
        WidgetStore.setTable(id, rows, cols, header, cellsJson)

    @JvmStatic
    fun widgetRadioCheck(id: String, checked: Boolean) = WidgetStore.setRadio(id, checked)

    @JvmStatic
    fun widgetItemClicked(id: String): Boolean = WidgetStore.takeItemClick(id)

    @JvmStatic
    fun widgetMarkItemClicked(id: String) = WidgetStore.markItemClicked(id)

    @JvmStatic
    fun progressValue(id: String): Double = WidgetStore.progressValue(id)

    @JvmStatic
    fun progressSet(id: String, value: Double, indeterminate: Boolean, setMode: Boolean) {
        WidgetStore.setProgress(id, value, if (setMode) indeterminate else null)
    }

    @JvmStatic
    fun imageSet(id: String, bytes: ByteArray) = WidgetStore.setImageBytes(id, bytes)

    // ------------------------------------------------------- 所有控件的通用能力

    @JvmStatic
    fun widgetSetVisible(id: String, visible: Boolean) = WidgetStore.setVisible(id, visible)

    /** 控件当前是否可见（网页要按它过滤）。 */
    @JvmStatic
    fun widgetIsVisible(id: String): Boolean =
        WidgetStore.find(id)?.visible ?: false

    /** 控件当前是否可用。 */
    @JvmStatic
    fun widgetIsEnabled(id: String): Boolean =
        WidgetStore.find(id)?.enabled ?: false

    @JvmStatic
    fun widgetSetEnabled(id: String, enabled: Boolean) = WidgetStore.setEnabled(id, enabled)

    @JvmStatic
    fun widgetSetLabel(id: String, label: String) = WidgetStore.setLabelOf(id, label)

    @JvmStatic
    fun widgetIndex(id: String): Int = WidgetStore.comboIndex(id)

    /** 泛用的下标写入（下拉框/单选组/列表通用）。 */
    @JvmStatic
    fun widgetSetIndex(id: String, index: Int) = WidgetStore.setIndex(id, index)

    @JvmStatic
    fun widgetItemsOf(id: String): String =
        WidgetStore.comboItems(id).joinToString("\n")

    @JvmStatic
    fun widgetSetItems(id: String, items: String, index: Int) {
        WidgetStore.setComboItems(id, items.split('\n').filter { it.isNotEmpty() }, index)
    }



    /** 列出 USB 串口设备（JSON 数组）。 */
    @JvmStatic
    fun serialList(): String {
        val ctx = activityRef?.get() ?: return "[]"
        return SerialPortManager.list(ctx)
    }

    /** 打开串口；返回空串表示成功。parity: 0=None 1=Odd 2=Even 3=Mark 4=Space；flow: 0/1/2/4。 */
    @JvmStatic
    fun serialOpen(
        index: Int, baud: Int, dataBits: Int, stopBits: Int, parity: Int, flow: Int
    ): String {
        val ctx = activityRef?.get() ?: return "Python 未就绪"
        return SerialPortManager.open(ctx, index, baud, dataBits, stopBits, parity, flow)
    }

    @JvmStatic
    fun serialSetDtr(on: Boolean): String = SerialPortManager.setDtr(on)

    @JvmStatic
    fun serialSetRts(on: Boolean): String = SerialPortManager.setRts(on)

    @JvmStatic
    fun serialCtrlLines(): String = SerialPortManager.ctrlLines()

    @JvmStatic
    fun serialClose() = SerialPortManager.close()

    @JvmStatic
    fun serialCloseAndDrain(): ByteArray = SerialPortManager.closeAndDrain()

    @JvmStatic
    fun serialIsOpen(): Boolean = SerialPortManager.isOpen

    @JvmStatic
    fun serialWrite(data: ByteArray, timeoutMs: Int): Int =
        SerialPortManager.write(data, timeoutMs)

    /** 非阻塞读，最多 max 字节。 */
    @JvmStatic
    fun serialRead(max: Int): ByteArray = SerialPortManager.read(max)

    @JvmStatic
    fun serialAvailable(): Int = SerialPortManager.available()

    @JvmStatic
    fun serialStats(): String {
        val o = org.json.JSONObject()
        o.put("open", SerialPortManager.isOpen)
        o.put("name", SerialPortManager.currentName)
        o.put("rx", SerialPortManager.bytesReceived)
        o.put("tx", SerialPortManager.bytesSent)
        o.put("pending", SerialPortManager.available())
        o.put("put", SerialPortManager.putBytes)
        o.put("take", SerialPortManager.takenBytes)
        o.put("gapMax", SerialPortManager.maxGapMs)
        o.put("gapAvg", if (SerialPortManager.gapN > 0) SerialPortManager.gapSumMs / SerialPortManager.gapN else 0.0)
        o.put("gapBig", SerialPortManager.gapBig)
        o.put("gapN", SerialPortManager.gapN)
        o.put("drop", SerialPortManager.droppedBytes)
        o.put("error", SerialPortManager.lastError)
        return o.toString()
    }

    /** 数据根目录：程序、日志、配置都在它下面。 */    @JvmStatic
    fun appRootDir(): String {
        val ctx = activityRef?.get() ?: return ""
        return Storage.ensure(ctx).absolutePath
    }

    /** 应用私有 files 目录，用来放 ORT 的 profile / 临时文件。 */
    @JvmStatic
    fun appFilesDir(): String {
        val ctx = activityRef?.get() ?: return ""
        return Storage.ensure(ctx).absolutePath
    }

    // ------------------------------------------------------------------ YOLO

    /** 加载 onnx 模型并建会话；返回空串表示成功，否则是错误信息。 */
    @JvmStatic
    fun yoloInit(modelPath: String, useNpu: Boolean): String {
        return if (YoloSession.create(modelPath, useNpu)) "" else YoloSession.lastError
    }

    @JvmStatic
    fun yoloInfo(): String = YoloSession.info()

    /** 输入 float32 [1,3,640,640] 的原始字节，返回输出张量的原始字节。 */
    @JvmStatic
    fun yoloRun(input: ByteArray): ByteArray? = YoloSession.run(input)

    /** 输入已经写在 native 缓冲里（见 NativeCamera.allocInput），直接推理。 */
    @JvmStatic
    fun yoloRunNative(): ByteArray? = YoloSession.runFromNative()

    /** null 表示改用完整张量；空数组表示推理成功，没有过阈值的候选。 */
    @JvmStatic
    fun yoloCandidates(threshold: Float, classes: Int): ByteArray? =
        YoloSession.runCandidates(threshold, classes)

    @JvmStatic
    fun yoloBenchmarkNanos(): Long = YoloSession.benchmarkNanos()

    @JvmStatic
    fun yoloEndBenchmark() = YoloSession.endBenchmark()

    @JvmStatic
    fun yoloClose() {
        YoloSession.close()
    }

    // ------------------------------------------------------------------ 控件
    //
    // Python 侧封装在 ansylab.py 的 QWidget / QLayout 系列类里，
    // 这里只做最薄的一层转发，避免在 JNI 边界上做任何逻辑。

    /** 多行输入框是否点了「确定」（取走即清零）。 */
    @JvmStatic
    fun widgetSubmit(id: String): Boolean = WidgetStore.takeSubmit(id)

    /** 摇杆坐标，归一化 [-1, 1]，y 向上为正。 */
    @JvmStatic
    fun joystickX(id: String, second: Boolean): Float = WidgetStore.joystickX(id, second)

    @JvmStatic
    fun joystickY(id: String, second: Boolean): Float = WidgetStore.joystickY(id, second)

    @JvmStatic
    fun comboIndex(id: String): Int = WidgetStore.comboIndex(id)

    @JvmStatic
    fun comboText(id: String): String = WidgetStore.comboText(id)

    @JvmStatic
    fun comboItems(id: String): String = WidgetStore.comboItems(id).joinToString("\n")

    @JvmStatic
    fun comboSetItems(id: String, items: String, index: Int) {
        WidgetStore.setComboItems(id, items.split('\n').filter { it.isNotEmpty() }, index)
    }

    @JvmStatic
    fun widgetValue(id: String): Double = WidgetStore.value(id)

    @JvmStatic
    fun widgetBool(id: String): Boolean = WidgetStore.boolValue(id)

    /** Python 改开关/勾选/数值/文字：就地刷新。 */
    @JvmStatic
    fun widgetSetFlag(id: String, value: Boolean) = WidgetStore.setFlagLive(id, value)

    @JvmStatic
    fun widgetText(id: String): String = WidgetStore.textValue(id)

    @JvmStatic
    fun widgetClicked(id: String): Boolean = WidgetStore.takeClick(id)

    /** 网页点按钮：标记成「被点过」，脚本下一次轮询就能看到。 */
    @JvmStatic
    fun widgetClick(id: String) = WidgetStore.markClicked(id)

    @JvmStatic
    fun widgetSetText(id: String, text: String) = WidgetStore.setText(id, text)

    /**
     * 网页点「确定」：写入内容并标记已提交。
     *
     * 只调 widgetSetText 的话脚本读 `.submitted` 永远是 false，
     * 网页上点确定就没有任何反应。
     */
    @JvmStatic
    fun widgetSubmitText(id: String, text: String) = WidgetStore.submitText(id, text)

    @JvmStatic
    fun widgetJoystickEpoch(id: String): Long = WidgetStore.joystickEpoch(id)

    private val axisTimer = android.os.Handler(android.os.Looper.getMainLooper())

    /** 网页远程控制用。独立定时刷新 UI，脚本取值时也会核对时间。 */
    @JvmStatic
    fun widgetSetJoystick(id: String, x: Double, y: Double, second: Boolean) {
        WidgetStore.setJoystickLive(id, x.toFloat(), y.toFloat(), second)
        if (x != 0.0 || y != 0.0) {
            axisTimer.postDelayed({ WidgetStore.expireJoystick(id) }, WidgetStore.REMOTE_HOLD_MS)
        }
    }

    /** 脚本写入不依赖浏览器保活。 */
    @JvmStatic
    fun widgetSetJoystickLocal(id: String, x: Double, y: Double, second: Boolean) =
        WidgetStore.setJoystickLive(id, x.toFloat(), y.toFloat(), second, remote = false)

    /** 进度条是否是「不确定进度」（转圈/来回跑的那种）。 */
    @JvmStatic
    fun widgetIndeterminate(id: String): Boolean =
        WidgetStore.find(id)?.indeterminate ?: false

    /** 模型自检：返回 key=value; 形式的探测结果（测试用）。 */
    @JvmStatic
    fun probeModel(path: String): String = ModelProbe.probe(path)

    /**
     * NPU 排障：把 QNN 配置阶梯整条跑一遍，返回多行报告（测试用）。
     *
     * 换机型后 NPU 起不来时，跑它比看一行错误有用得多。
     */
    @JvmStatic
    fun yoloDiag(path: String): String = YoloSession.diag(path)

    /** NPU 快速体检：不建会话，只报环境（SoC / 架构 / skel / 自检）。 */
    @JvmStatic
    fun npuQuick(): String = NpuInfo.quickReport()

    /**
     * 外部可访问目录（/sdcard/Android/data/<包名>/files）。
     *
     * 给「把报告存成文件发给别人」用：不需要权限，文件管理器也看得到。
     */
    @JvmStatic
    fun externalFilesDir(): String {
        val ctx = activityRef?.get() ?: return ""
        return try {
            ctx.getExternalFilesDir(null)?.absolutePath ?: ""
        } catch (_: Throwable) {
            ""
        }
    }

    /** 控件内容版本号（任何变化都会递增），网页推送用来判断是否需要重建 JSON。 */
    @JvmStatic
    fun widgetRevision(): Long = WidgetStore.revision

    /** 模型自带的类名，JSON 数组；模型没有 metadata 时返回 "[]"。 */
    @JvmStatic
    fun yoloNames(): String {
        val names = YoloSession.modelNames
        if (names.isEmpty()) return "[]"
        return names.joinToString(",", "[", "]") { s ->
            "\"" + s.replace("\\", "\\\\").replace("\"", "\\\"") + "\""
        }
    }

    /** 模型输出的类别数（shape[1] - 4）。 */
    @JvmStatic
    fun yoloClasses(): Int = YoloSession.numClasses

    /** 模型 metadata 里的输入尺寸；0 表示模型没写。 */
    @JvmStatic
    fun yoloImgsz(): Int = YoloSession.modelImgsz

    @JvmStatic
    fun sparklinePoints(id: String): DoubleArray = WidgetStore.sparklinePoints(id)

    /** 折线图时间戳（毫秒），导出 CSV 用。 */
    @JvmStatic
    fun plotTimes(id: String): LongArray = WidgetStore.plotTimes(id).toLongArray()

    /** 推一个点：values 是 1~3 个数（x / x,y / x,y,z）。 */
    @JvmStatic
    fun plotPush(id: String, values: FloatArray) = WidgetStore.pushPlot(id, values)

    @JvmStatic
    fun plotPushMany(id: String, values: FloatArray, stride: Int) =
        WidgetStore.pushPlotMany(id, values, stride)

    @JvmStatic
    fun plotClear(id: String) = WidgetStore.clearPlot(id)

    /** 应用数据根目录（脚本存日志、导出 CSV 用）。 */
    @JvmStatic
    fun dataRoot(): String {
        val ctx = activityRef?.get() ?: return ""
        return Storage.root(ctx).absolutePath
    }

    /** 控件的显示名（Python 侧的 label 是只写的，网页需要读回来）。 */
    @JvmStatic
    fun widgetLabelOf(id: String): String = WidgetStore.find(id)?.label ?: ""

    /** 数值控件的取值范围，返回 "min,max,step"。 */
    @JvmStatic
    fun widgetRange(id: String): String {
        val m = WidgetStore.find(id) ?: return "0,1,0.01"
        return "%s,%s,%s".format(m.min, m.max, m.step)
    }

    /** 网页远程控制用：改滑块/进度条的值（会顺带刷新界面）。 */
    @JvmStatic
    fun widgetSetValue(id: String, value: Double) {
        WidgetStore.setNumberLive(id, value)
    }

    /**
     * 脚本打开相机时指定对焦模式（auto / continuous / infinity / none）。
     * 返回空串表示成功。
     */
    @JvmStatic
    fun setCameraFocus(mode: String): String = CameraController.applyFocus(mode)

    // ------------------------------------------------------------ 网页控制

    /** 脚本抛异常时把 traceback 送到界面。 */
    @JvmStatic
    fun scriptError(text: String) {
        val act = activityRef?.get() ?: return
        act.postScriptError(text)
    }

    /**
     * 网页控制是否开启（设置页的开关）。
     *
     * Python 侧启动脚本时会读它决定要不要起 Web 服务；
     * 运行中关掉开关时，服务线程每秒检查一次，会自己退出。
     */
    @JvmStatic
    fun webEnabled(): Boolean {
        val ctx = activityRef?.get() ?: return false
        return Storage.webEnabled(ctx)
    }

    /** 网页是否需要密码。 */
    @JvmStatic
    fun webUsePassword(): Boolean {
        val ctx = activityRef?.get() ?: return true
        return Storage.webUsePassword(ctx)
    }

    /** 网页访问密码（明文，设置里也能看到）。 */
    @JvmStatic
    fun webPassword(): String {
        val ctx = activityRef?.get() ?: return "123456"
        return Storage.webPassword(ctx)
    }

    /** 设置里关掉开关时调用：让 Python 侧尽快停掉服务。 */
    @JvmStatic
    fun stopWeb() {
        // Python 的服务线程会通过 webEnabled() 发现开关已关，1 秒内自行退出。
        // 这里不需要额外动作，留个方法名方便以后加主动通知。
    }

    /**
     * 本机所有 IPv4 地址（逗号分隔）。
     *
     * Python 侧 socket.if_nameindex() 在 Android 上会抛 PermissionError，
     * 所以网卡枚举放在 Kotlin 做。
     */
    @JvmStatic
    fun localIps(): String {
        val out = ArrayList<String>()
        try {
            val nifs = java.net.NetworkInterface.getNetworkInterfaces() ?: return ""
            for (nif in java.util.Collections.list(nifs)) {
                if (!nif.isUp || nif.isLoopback) continue
                for (addr in java.util.Collections.list(nif.inetAddresses)) {
                    if (addr is java.net.Inet4Address && !addr.isLoopbackAddress) {
                        addr.hostAddress?.let { out.add(it) }
                    }
                }
            }
        } catch (_: Throwable) {
        }
        // 排序：192.168 > 172.16-31（热点）> 其它 > 10.x（移动数据常用）
        return out.distinct().sortedBy { ip ->
            when {
                ip.startsWith("192.168.") -> 0
                ip.startsWith("172.") -> 1
                ip.startsWith("10.") -> 3
                else -> 2
            }
        }.joinToString(",")
    }

    fun droppedFrames(): Long = NativeCamera.droppedFrames()

    // ------------------------------------------------------------------ 停止
    //
    // 只用一个布尔标志是不够的：返回主页后立刻再进同一个程序，旧脚本线程还没
    // 看到标志，新脚本就把 clearStop() 清掉了，于是两个脚本同时跑、同时抢帧，
    // 表现为偶发卡顿/卡死。这里加一个「会话代号」：每开一次新脚本代号 +1，
    // 旧线程发现代号变了就自己退出。

    private val generation = java.util.concurrent.atomic.AtomicInteger(0)

    @JvmStatic
    fun requestStop() {
        // 停止请求不会转移所有权，原任务仍需清理自己的资源。
        stopRequested.set(true)
        // 脚本可能阻塞在第三方库中。立即取消当前会话的音频，异步释放播放器。
        SpeakerOutput.endSession(sessionGen())
        MicrophoneInput.endSession(sessionGen(), false)
        BluetoothHub.endSession(sessionGen(), false)
    }

    /** 开新会话：清掉停止标志并换一个代号，返回给脚本记住。 */
    @JvmStatic
    fun newSession(): Int {
        val id = generation.incrementAndGet()
        stopRequested.set(false)
        return id
    }

    @JvmStatic
    fun clearStop() {
        stopRequested.set(false)
    }

    @JvmStatic
    fun shouldStop(): Boolean = stopRequested.get()

    @JvmStatic
    fun sessionGen(): Int = generation.get()
}
