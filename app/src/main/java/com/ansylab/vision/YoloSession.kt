package com.ansylab.vision

import ai.onnxruntime.OnnxJavaType
import ai.onnxruntime.OnnxTensor
import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtSession
import ai.onnxruntime.TensorInfo
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.FloatBuffer

/**
 * 用 ONNX Runtime 的 QNN Execution Provider 在 Hexagon HTP 上跑 YOLO。
 *
 * 和「离线 qnn-onnx-converter」不同，QNN EP 会在设备上把 ONNX 子图编译成 QNN 图
 * 再交给 HTP 执行，所以只要把 onnx 模型推到手机即可。
 *
 * 依赖：
 *  - jniLibs/arm64-v8a 里的 libQnnHtp.so / libQnnHtpPrepare.so / libQnnSystem.so
 *    以及 V68/V69/V73/V75/V79/V81 六档 Skel/Stub（覆盖骁龙 888 ~ 8 Elite Gen 5）
 *  - useLegacyPackaging=true，skel 必须解压到磁盘，且目录要进 ADSP_LIBRARY_PATH
 *
 * 跨机型的关键（每一条都是踩出来的）：
 *  - **htp_arch 只认数字**（"75"），写成 "v75" 会被判 `Invalid HTP architecture`，
 *    整组配置直接作废。soc_model 同理，只认数字编号。
 *  - **默认不要写 htp_arch / soc_model**：QNN 会自己跟 DSP 对架构，跨机型最稳。
 *    显式指定只在自动失败后作为兜底，写错会让 deviceCreate 直接失败。
 *  - 建会话成功不等于能用：HTP 侧的 6033/1007 只在执行时暴露，所以 NPU 会话
 *    建完先拿零输入跑一次，跑得过才算数。
 *
 * 不做 context 缓存：每次加载都在设备上重新编译（约 1.5–2 秒），
 * 换取「换芯片/换模型不会读到不匹配的缓存」。
 */
object YoloSession {

    /** 排查 EP 分配时置 true（会生成约 1.6 MB 的 profile json）。 */
    private const val PROFILE = false

    /** NPU 会话建好后先用零输入试跑一次。关掉会让 6033 延迟到第一次真推理才炸。 */
    private const val VALIDATE_NPU = true

    private var env: OrtEnvironment? = null
    private var session: OrtSession? = null
    private var benchmarkInput: OnnxTensor? = null
    private var candidateOutput: CandidateOutput? = null
    private var candidatesDisabled = false
    private var inputName: String = "images"
    private var inputShape: LongArray = longArrayOf(1, 3, 640, 640)
    private var outputShape: LongArray = longArrayOf(1, 84, 8400)

    @Volatile
    var lastError: String = ""

    /** NPU 状态：未跑 / 已启用 / 已回退 CPU。 */
    const val NPU_IDLE = 0
    const val NPU_ON = 1
    const val NPU_FALLBACK = 2

    @Volatile
    var usingNpu: Boolean = false

    /** 当前 NPU 状态，供设置页显示。 */
    @Volatile
    var npuState: Int = NPU_IDLE

    /** 上次建会话耗时（毫秒）。 */
    @Volatile
    var lastInitMs: Double = 0.0

    /** 生效的那组 QNN 配置名（auto / htp_arch=73 / ...），排障时一眼看出走了哪条路。 */
    @Volatile
    var lastAttempt: String = ""

    /**
     * 模型自带的类名（ONNX metadata 的 `names`），按索引排好。
     *
     * 不内置任何 COCO 表：类名、类别数、输入尺寸都以模型为准，
     * 换成自定义模型时这里自动就是新模型的类。
     */
    @Volatile
    var modelNames: List<String> = emptyList()
        private set

    /** 输出里的类别数（shape[1] - 4），取不到时退回 modelNames 的数量。 */
    @Volatile
    var numClasses: Int = 0
        private set

    /** 模型 metadata 里的输入尺寸，取不到返回 0。 */
    @Volatile
    var modelImgsz: Int = 0
        private set

    private fun nativeLibDir(): String = PyBridge.nativeLibDir()

    /** 最近一次 NPU 失败的原因摘要，设置页/日志里能看到。 */
    @Volatile
    var npuDiag: String = ""

    private var modelVariant = "original"

    @Synchronized
    fun create(modelPath: String, useNpu: Boolean = true): Boolean {
        close()
        lastError = ""
        lastAttempt = ""
        npuDiag = ""

        if (useNpu) {
            if (tryCreate(modelPath, npu = true)) {
                usingNpu = true
                npuState = NPU_ON
                PyBridge.log(
                    "[yolo] ep=QNN/HTP 架构=${NpuInfo.archLabel()} 配置=$lastAttempt 模型=$modelVariant " +
                        "建会话 ${"%.0f".format(lastInitMs)} ms"
                )
                return true
            }
            // NPU 起不来（架构不匹配 / 驱动缺失 / 图不支持）：回退 CPU 保证脚本还能跑
            npuDiag = lastError
            PyBridge.log("[yolo] NPU 初始化失败，回退 CPU：$lastError")
            PyBridge.log("[yolo] 排障：跑 tools/npu_diag.py 能把每组 QNN 配置的成败列出来")
            close()
            if (tryCreate(modelPath, npu = false)) {
                usingNpu = false
                npuState = NPU_FALLBACK
                PyBridge.log("[yolo] ep=CPU 建会话 ${"%.0f".format(lastInitMs)} ms（已回退）")
                lastError = ""
                return true
            }
            npuState = NPU_FALLBACK
            return false
        }

        if (tryCreate(modelPath, npu = false)) {
            usingNpu = false
            npuState = NPU_IDLE
            PyBridge.log("[yolo] ep=CPU 建会话 ${"%.0f".format(lastInitMs)} ms")
            return true
        }
        return false
    }


    // ---------------------------------------------------------------- QNN

    /** CPU 会话：普通 ORT 配置。 */
    private fun createCpuSession(
        environment: OrtEnvironment,
        modelPath: String
    ): OrtSession {
        return baseOptions("cpu").use { environment.createSession(modelPath, it) }
    }

    private fun baseOptions(tag: String): OrtSession.SessionOptions {
        val options = OrtSession.SessionOptions()
        options.setOptimizationLevel(OrtSession.SessionOptions.OptLevel.ALL_OPT)
        options.setIntraOpNumThreads(2)
        options.setInterOpNumThreads(1)
        if (PROFILE) {
            options.enableProfiling("${PyBridge.appFilesDir()}/yolo_profile_$tag.json")
        }
        return options
    }

    /**
     * 生成 QNN 配置阶梯，**每组都用独立的 SessionOptions**。
     *
     * 顺序按「跨机型成功率」排，不是按性能排：
     *  1. `auto`            —— 不写 arch/soc，QNN 自己问 DSP。绝大多数机型走这条。
     *  2. `auto+noProf`     —— 去掉 profiling 文件，排除写文件/路径问题。
     *  3. `htp_arch=<n>`    —— 显式架构（数字！），自动识别不到架构时的兜底。
     *  4. `soc_model=<n>`   —— 显式芯片编号，绑图用，个别驱动只认这个。
     *  5. `fp16=0`          —— 某些 HTP 对 fp16 转换敏感。
     *  6. `perf=default`    —— 不指定 burst，个别机型不支持 burst。
     *  7. `vtcm=4`          —— VTCM 偏小的机型编译期会溢出，压预算换 spill-fill。
     *  8. `htp_arch=68`     —— 最低档兜底，低档图能向前兼容到更高架构。
     *  9. `backend_only`    —— 全部用 QNN 默认值。
     */
    private fun buildAttempts(): List<Pair<String, Map<String, String>>> {
        val dir = nativeLibDir()
        if (dir.isBlank()) return emptyList()
        val backend = "$dir/libQnnHtp.so"
        if (!java.io.File(backend).exists()) return emptyList()

        val perf = PyBridge.npuPerfMode()
        val arch = NpuInfo.arch()
        val socModel = NpuInfo.socModel()

        fun full(
            archValue: String? = null,
            socValue: String? = null,
            fp16: Boolean = true,
            perfMode: String? = perf
        ): LinkedHashMap<String, String> {
            val m = LinkedHashMap<String, String>()
            m["backend_path"] = backend
            if (!archValue.isNullOrBlank()) m["htp_arch"] = archValue
            if (!socValue.isNullOrBlank()) m["soc_model"] = socValue
            if (!perfMode.isNullOrBlank()) m["htp_performance_mode"] = perfMode
            m["enable_htp_fp16_precision"] = if (fp16) "1" else "0"
            // 图 I/O 的量化/反量化留在 QNN 侧，别让 ORT 往图里插 CPU 节点
            m["offload_graph_io_quantization"] = "0"
            return m
        }

        val out = ArrayList<Pair<String, Map<String, String>>>(8)
        out += "auto" to withProfiling(full())
        out += "auto+noProf" to full()
        if (arch != NpuInfo.ARCH_UNKNOWN) {
            out += "htp_arch=$arch" to withProfiling(full(archValue = arch.toString()))
        }
        if (socModel != 0) {
            out += "soc_model=$socModel" to withProfiling(full(socValue = socModel.toString()))
        }
        out += "fp16=0" to withProfiling(full(fp16 = false))
        out += "perf=default" to withProfiling(full(perfMode = null))
        if (arch != NpuInfo.ARCH_UNKNOWN) {
            // VTCM 紧张的机型（V68/V69 只有 8 MB 甚至更少）在编译期可能报
            // 「VTCM overflow」，把预算压到 4 MB 让编译器改走 spill-fill
            out += "vtcm=4" to withProfiling(
                full(archValue = arch.toString()).apply { put("vtcm_mb", "4") }
            )
        }
        // V68 是这套 SDK 支持的最低档，而低档图能向前兼容到更高架构
        // （V68 上下文在 V73/V75 上照跑）。架构识别不出来时拿它兜底，
        // 代价只是用不到高档算子和更优调度。识别成别的档位时也补一次，
        // 万一是映射表写错了，这一条还能救回来。
        if (NpuInfo.hasSkel(68) && arch != 68) {
            out += "htp_arch=68(兜底)" to withProfiling(full(archValue = "68"))
        }
        out += "backend_only" to LinkedHashMap<String, String>().apply { put("backend_path", backend) }

        // 最后兜底：改用**手机自带**的 QNN 运行时。
        //
        // 主流高通机型会在 /vendor/lib64 里随 ROM 带一整套 QNN（libQnnHtp.so、
        // Prepare、System、对应档位的 Stub，skel 在 /vendor/lib/rfsa/adsp）。
        // 那套东西和该机的 DSP 固件是一起出的，天然匹配。
        //
        // 我们随包的 QNN 是固定版本，遇到「固件比它老/新」的机型可能整个
        // deviceCreate 失败；这时换用厂商这套往往能直接跑起来，代价是要跳过
        // ORT 的 QNN 接口版本检查（厂商版本可能比 ORT 编译时用的旧）。
        val vendorBackend = NpuInfo.vendorQnnPath()
        if (vendorBackend.isNotBlank()) {
            out += "vendor_qnn" to linkedMapOf(
                "backend_path" to vendorBackend,
                "htp_performance_mode" to perf,
                "enable_htp_fp16_precision" to "1",
                "offload_graph_io_quantization" to "0",
                "skip_qnn_version_check" to "1"
            )
        }
        return out
    }

    /**
     * 依次尝试各配置；全部失败时把每组错误拼进 lastError。
     *
     * 失败的会话**一定要 close**：QNN 的 DSP 通道是进程级的，泄漏的会话会让
     * 后面每一组都连带失败。
     */
    private fun createQnnSession(
        environment: OrtEnvironment,
        modelPath: String
    ): OrtSession {
        // skel 靠 ADSP_LIBRARY_PATH 找，必须在 QNN 库 dlopen 之前设好
        NpuInfo.applyAdspLibraryPath()
        PyBridge.log(
            "[yolo] skel 目录=${NpuInfo.ensureSkelOnDisk(NpuInfo.arch())?.absolutePath ?: "未复制（用原生库目录）"} " +
                "adsp=${NpuInfo.adspPath().take(170)}"
        )

        // 先确认后端库本身能加载。加载不了的话后面每组配置都会报同一句
        // 「节点落到 CPU EP」，白等十几秒还看不出原因，不如现在就停。
        val dl = NpuInfo.dlopenError()
        if (dl.isNotBlank()) {
            lastError = "libQnnHtp.so 无法加载：$dl || " + deepInfo()
            throw IllegalStateException(lastError)
        }

        val attempts = buildAttempts()
        if (attempts.isEmpty()) {
            throw IllegalStateException("QNN 运行库缺失：${nativeLibDir()}/libQnnHtp.so 不存在")
        }

        val model = QnnModel.select(modelPath)
        modelVariant = model.variant
        val errors = StringBuilder()
        runCatching { java.io.File(profilePath()).delete() }
        for ((name, cfg) in attempts) {
            val options = baseOptions("npu")
            var s: OrtSession? = null
            try {
                // 走厂商 QNN 那一档时，skel 也要切回厂商目录
                if (name.startsWith("vendor_qnn")) NpuInfo.applyAdspLibraryPath(vendorOnly = true)
                options.addQnn(cfg)
                // 禁止静默回退 CPU：否则失败时 ORT 会悄悄整图跑 CPU，看着「能跑」却没用 NPU
                options.addConfigEntry("session.disable_cpu_ep_fallback", "1")
                val t0 = System.nanoTime()
                s = model.open(environment, options)
                // 建得起来不代表跑得起来：6033/1007 只在第一次执行时暴露
                if (VALIDATE_NPU) {
                    val bad = validate(s, environment)
                    if (bad != null) {
                        throw IllegalStateException("试跑失败：$bad")
                    }
                }
                lastAttempt = name
                PyBridge.log(
                    "[yolo] QNN 配置 $name 成功（${"%.0f".format((System.nanoTime() - t0) / 1_000_000.0)} ms）"
                )
                return s
            } catch (t: Throwable) {
                runCatching { s?.close() }
                val msg = t.message?.lineSequence()?.firstOrNull()?.trim() ?: t.toString()
                if (errors.isNotEmpty()) errors.append(" | ")
                errors.append(name).append(": ").append(msg)
                PyBridge.log("[yolo] QNN 配置 $name 失败：$msg")
            } finally {
                try {
                    options.close()
                } catch (_: Throwable) {
                }
            }
        }
        lastError = (errors.toString() + " || " + hint(errors.toString()) + " || " +
            deepInfo() + " || " + qnnLogTail()).take(1800)
        throw IllegalStateException(lastError)
    }

    /**
     * 把 ORT/QNN 的原始报错翻成人话。
     *
     * 实测（给一条不存在的 backend_path）证明：只要 QNN EP 起不来，ORT 报的就是
     * 「节点落到 CPU EP」那一句，和「图只被认领了一部分」的表现完全一样。
     * 所以这句话不能当成「模型不行」的证据——先看 deepInfo 里的 dlopen/skel。
     */
    private fun hint(raw: String): String = when {
        raw.contains("Invalid HTP architecture", true) ->
            "htp_arch 取值被拒（只认数字 68/69/73/75/79/81）"
        raw.contains("assigned to the default CPU EP", true) ->
            "QNN EP 没起来或被判为不支持：先查 dlopen/skel，再查算子兼容性"
        raw.contains("Failed to load skel", true) || raw.contains("loadRemoteSymbols", true) ->
            "DSP 侧 skel 加载失败：检查该架构档位的 Skel/Stub 是否随包、ADSP_LIBRARY_PATH 是否可读"
        raw.contains("Skel lib id mismatch", true) ->
            "skel 与 libQnnHtp.so 版本不一致：整套 QNN 库必须来自同一个 SDK"
        raw.contains("VTCM", true) ->
            "VTCM 不够：图太大或该机型 VTCM 偏小"
        raw.contains("SocModel", true) || raw.contains("soc_model", true) ->
            "soc_model 与真实芯片不符"
        else -> "未归类，看上面的原始报错"
    }

    /**
     * 用零输入真跑一次，返回 null 表示通过，否则是失败原因。
     *
     * 这一步专门用来提前暴露 HTP 侧的运行时错误（QNN 6033 / 1007 / SSR）。
     * 分段图在这类错误上只会「建会话成功、第一次推理崩」，与其到用户脚本里
     * 炸，不如现在就知道。
     */
    private fun validate(s: OrtSession, environment: OrtEnvironment): String? {
        return try {
            val name = s.inputInfo.keys.firstOrNull() ?: return "没有输入"
            val info = s.inputInfo[name]?.info as? ai.onnxruntime.TensorInfo ?: return "输入不是张量"
            val shape = info.shape ?: return "输入没有形状"
            if (shape.isEmpty() || shape.any { it <= 0 }) return "输入含动态维度 ${shape.joinToString(",")}"
            val count = shape.fold(1L) { a, v -> a * v }
            if (count <= 0 || count > 64L * 1024 * 1024) return "输入尺寸异常 $count"
            val zeros = FloatArray(count.toInt())
            OnnxTensor.createTensor(environment, FloatBuffer.wrap(zeros), shape).use { tensor ->
                s.run(mapOf(name to tensor)).use { result ->
                    if (result.size() == 0) return "没有输出"
                    val out = result[0] as? OnnxTensor ?: return "输出不是张量"
                    val buf = out.floatBuffer
                    var nan = 0
                    var seen = 0
                    while (buf.hasRemaining() && seen < 4096) {
                        if (buf.get().isNaN()) nan++
                        seen++
                    }
                    if (seen > 0 && nan == seen) return "输出全为 NaN"
                }
            }
            null
        } catch (t: Throwable) {
            (t.message ?: t.toString()).replace("\n", " ").take(240)
        }
    }

    /** QNN 自己的日志文件：失败时的真实原因（如 Failed to load skel）会写在这里。 */
    private fun profilePath(): String = "${PyBridge.appFilesDir()}/qnn_profile.csv"

    /**
     * 排障用：把配置阶梯**全部跑一遍**（不提前退出），再补几档固定架构，
     * 逐条记录成败。用来回答「这台机器到底认哪套 QNN 参数」。
     *
     * 正常流程不会调用它；只有在别的机型上回退 CPU、需要定位时，
     * 跑一次把输出发回来即可。
     */
    @Synchronized
    fun diag(modelPath: String): String {
        val environment = OrtEnvironment.getEnvironment()
        NpuInfo.applyAdspLibraryPath()
        val model = QnnModel.select(modelPath)
        val lines = ArrayList<String>()
        lines += "model=${model.variant}"
        lines += "soc=${NpuInfo.soc()} arch=${NpuInfo.archLabel()} socModel=${NpuInfo.socModel()} " +
            "page=${NpuInfo.pageSizeKb()}KB 随包=${NpuInfo.bundledArchs()}"
        lines += "adsp=${NpuInfo.adspPath()}"
        lines += NpuInfo.qnnSelfTest()

        val dir = nativeLibDir()
        val plans = ArrayList<Pair<String, Map<String, String>>>(buildAttempts())
        // 固定架构档：看这台机器接受哪些 arch。V68 的图向前兼容到更高架构，
        // 所以「识别不出架构」时把 v68 当兜底是有依据的。
        for (a in listOf(68, 69, 73, 75, 79, 81)) {
            if (!NpuInfo.hasSkel(a)) continue
            plans += "diag_arch=$a" to linkedMapOf(
                "backend_path" to "$dir/libQnnHtp.so",
                "htp_arch" to a.toString(),
                "htp_performance_mode" to PyBridge.npuPerfMode(),
                "enable_htp_fp16_precision" to "1"
            )
        }
        // 故意给一条坏路径，用来确认「彻底失败时」ORT 报的是什么——
        // 这条必须失败，成功反而说明 QNN 被别的路径兜住了
        plans += "diag_坏路径(应失败)" to linkedMapOf("backend_path" to "$dir/libQnnHtp_不存在.so")

        for ((name, cfg) in plans) {
            val options = baseOptions("diag")
            var s: OrtSession? = null
            try {
                options.addQnn(cfg)
                options.addConfigEntry("session.disable_cpu_ep_fallback", "1")
                val t0 = System.nanoTime()
                s = model.open(environment, options)
                val ms = (System.nanoTime() - t0) / 1_000_000.0
                val bad = validate(s, environment)
                lines += if (bad == null) {
                    "$name: ok ${"%.0f".format(ms)}ms"
                } else {
                    "$name: 建会话成功但试跑失败($bad)"
                }
            } catch (t: Throwable) {
                val msg = t.message?.lineSequence()?.firstOrNull()?.trim() ?: t.toString()
                lines += "$name: 失败(${msg.take(160)})"
            } finally {
                runCatching { s?.close() }
                runCatching { options.close() }
            }
        }
        val out = lines.joinToString("\n")
        PyBridge.log("[yolo-diag] " + out.replace("\n", " | "))
        return out
    }

    /** 给一组 QNN 配置补上 profiling 参数，便于失败后回读日志。 */
    private fun withProfiling(cfg: Map<String, String>): Map<String, String> {
        val m = LinkedHashMap(cfg)
        m["profiling_level"] = "basic"
        m["profiling_file_path"] = profilePath()
        return m
    }

    /** 读取 QNN 日志里带错误关键字的行（末尾若干条）。 */
    private fun qnnLogTail(): String {
        return try {
            val f = java.io.File(profilePath())
            if (!f.exists()) return "qnn_log=missing"
            val lines = f.readLines()
            val hit = lines.filter {
                it.contains("Error", true) || it.contains("Failed", true) ||
                    it.contains("<E>") || it.contains("error", true)
            }.takeLast(4).map { it.trim().take(160) }
            if (hit.isEmpty()) {
                "qnn_log=" + lines.takeLast(2).joinToString(" / ") { it.trim().take(100) }
            } else {
                hit.joinToString(" / ")
            }
        } catch (t: Throwable) {
            "qnn_log_read_fail=" + (t.message ?: "")
        }
    }

    /** 排障信息：页大小、关键库能否 dlopen、skel/stub 是否存在、DSP 实际会读到哪个 skel。 */
    private fun deepInfo(): String {
        val dir = nativeLibDir()
        val page = NpuInfo.pageSizeKb()
        val dl = NpuInfo.dlopenError().take(120)
        val arch = NpuInfo.arch()
        val skel = NpuInfo.hasSkel(arch)
        val stub = if (arch == NpuInfo.ARCH_UNKNOWN) false
        else java.io.File(dir, "libQnnHtpV${arch}Stub.so").exists()
        val copy = NpuInfo.ensureSkelOnDisk(arch)
        val st = NpuInfo.qnnSelfTest()
        return "soc=${NpuInfo.soc()} arch=${NpuInfo.archLabel()} page=${page}KB " +
            "dlopenHtp=${dl.ifBlank { "ok" }} skel=$skel stub=$stub " +
            "stub预载=${NpuInfo.stubPreload.ifBlank { "ok" }} " +
            "skelCopy=${copy?.absolutePath ?: "失败"} 带=${NpuInfo.bundledArchs()} " +
            "adsp=${NpuInfo.adspPath().take(150)} || $st"
    }

    /** 真正建会话；npu=true 时挂 QNN EP。失败返回 false，错误留在 lastError。 */
    private fun tryCreate(modelPath: String, npu: Boolean): Boolean = try {
        val environment = OrtEnvironment.getEnvironment()
        env = environment

        val t0 = System.nanoTime()
        val s = if (npu) createQnnSession(environment, modelPath) else createCpuSession(environment, modelPath)
        lastInitMs = (System.nanoTime() - t0) / 1_000_000.0
        session = s

        val firstInput = s.inputInfo.keys.first()
        inputName = firstInput
        (s.inputInfo[firstInput]?.info as? ai.onnxruntime.TensorInfo)?.shape?.let {
            inputShape = it
        }
        val firstOutput = s.outputInfo.keys.first()
        (s.outputInfo[firstOutput]?.info as? ai.onnxruntime.TensorInfo)?.shape?.let {
            outputShape = it
        }

        // 类名 / 类别数 / imgsz 一律从模型读，不在代码里写死
        val meta = try {
            s.metadata?.customMetadata ?: emptyMap()
        } catch (_: Throwable) {
            emptyMap()
        }
        modelNames = parseNames(meta["names"])
        numClasses = if (outputShape.size >= 2) {
            (outputShape[1] - 4).toInt().coerceAtLeast(0)
        } else {
            modelNames.size
        }
        modelImgsz = parseImgsz(meta["imgsz"])
        if (npu) {
            PyBridge.log(
                "[yolo] 模型元数据：classes=$numClasses names=${modelNames.size} " +
                    "imgsz=${if (modelImgsz > 0) modelImgsz.toString() else "默认"}"
            )
        }
        true
    } catch (t: Throwable) {
        lastError = t.message ?: t.toString()
        close()
        false
    }

    /** 解析 Ultralytics 写进 metadata 的 `{0: 'person', 1: 'car', ...}`。 */
    private fun parseNames(raw: String?): List<String> {
        if (raw.isNullOrBlank()) return emptyList()
        val re = Regex("""(\d+)\s*:\s*['"]([^'"]*)['"]""")
        val found = re.findAll(raw)
            .mapNotNull { m -> m.groupValues[1].toIntOrNull()?.let { it to m.groupValues[2] } }
            .sortedBy { it.first }
            .toList()
        if (found.isEmpty()) return emptyList()
        // 索引不连续时按最大值补齐，避免下游按索引取值越界
        val max = found.last().first
        val out = MutableList(max + 1) { "class_$it" }
        found.forEach { (i, n) -> out[i] = n }
        return out
    }

    /** 解析 `[640, 640]` 这类 imgsz。 */
    private fun parseImgsz(raw: String?): Int {
        if (raw.isNullOrBlank()) return 0
        return Regex("""\d+""").find(raw)?.value?.toIntOrNull() ?: 0
    }

    fun info(): String {
        val shape = inputShape.joinToString(",")
        val oshape = outputShape.joinToString(",")
        val ep = if (npuState == NPU_ON) "QNN/HTP" else "CPU"
        val arch = if (usingNpu) " arch=${NpuInfo.archLabel()} cfg=$lastAttempt model=$modelVariant" else ""
        return "ep=$ep$arch init=%.0fms input=$inputName[$shape] output=[$oshape]"
            .format(lastInitMs)
    }

    /** 输入是已经预处理好的 float32 [1,3,H,W]（NCHW, RGB, 0..1）。 */
    @Synchronized
    fun run(input: ByteArray): ByteArray? {
        val fb: FloatBuffer = ByteBuffer.wrap(input)
            .order(ByteOrder.nativeOrder())
            .asFloatBuffer()
        return runInternal(fb)
    }

    /**
     * 从 native 输入缓冲直接推理：Python 已经把预处理结果写在 [NativeCamera.allocInput]
     * 返回的那块内存里，这里只建一个视图，不再跨语言搬 4.9 MB。
     */
    @Synchronized
    fun runFromNative(): ByteArray? {
        val input = nativeInput() ?: return null
        return runInternal(input)
    }

    /** native 输入缓冲可能重新分配，每帧重新获取视图。 */
    private fun nativeInput(): FloatBuffer? {
        if (inputShape.isEmpty()) return null
        val count = inputShape.fold(1L) { n, dim ->
            if (dim !in 1L..(Int.MAX_VALUE / Float.SIZE_BYTES / n)) return null
            n * dim
        }
        val buffer = NativeCamera.inputBuffer(count.toInt()) ?: return null
        buffer.rewind()
        return buffer.order(ByteOrder.nativeOrder()).asFloatBuffer()
    }

    /** ORT 直接写入这块内存，JNI 在同一把会话锁内读完。Result.close() 不负责释放绑定的输出。 */
    private class CandidateOutput(
        name: String, val classes: Int, val anchors: Int, val buffer: ByteBuffer, val tensor: OnnxTensor
    ) {
        val pinned = mapOf(name to tensor)
    }

    private fun bindCandidates(s: OrtSession, e: OrtEnvironment, classes: Int): CandidateOutput? {
        if (classes !in 1..1024 || s.numOutputs != 1L) return null
        val output = s.outputInfo.entries.singleOrNull() ?: return null
        val info = output.value.info as? TensorInfo ?: return null
        val shape = info.shape
        if (info.type != OnnxJavaType.FLOAT || shape.size != 3 || shape[0] != 1L ||
            shape[1] != 4L + classes || shape[2] !in 1L..100_000L) return null
        val count = shape[1] * shape[2]
        if (count > 16L * 1024 * 1024) return null
        val buffer = ByteBuffer.allocateDirect(count.toInt() * Float.SIZE_BYTES).order(ByteOrder.nativeOrder())
        val tensor = OnnxTensor.createTensor(e, buffer.asFloatBuffer(), shape)
        return try {
            // ORT 若复制了缓冲，JNI 读取原地址就会拿到旧数据。
            check(!tensor.ownsBuffer())
            CandidateOutput(output.key, classes, shape[2].toInt(), buffer, tensor)
        } catch (_: Throwable) {
            tensor.close()
            null
        }
    }

    /** 空数组表示没有候选。null 通知 Python 对当前帧和本会话后续帧使用完整输出。 */
    @Synchronized
    fun runCandidates(threshold: Float, classes: Int): ByteArray? {
        if (candidatesDisabled) return null
        val s = session ?: return null
        val e = env ?: return null
        return try {
            val output = candidateOutput ?: bindCandidates(s, e, classes)?.also { candidateOutput = it }
                ?: return disableCandidates()
            if (output.classes != classes || !threshold.isFinite()) return disableCandidates()
            val input = nativeInput() ?: return disableCandidates()
            OnnxTensor.createTensor(e, input, inputShape).use { tensor ->
                s.run(mapOf(inputName to tensor), output.pinned).use { result ->
                    check(result.size() == 1 && result[0] === output.tensor && !result.isResultOwner(0))
                }
            }
            NativeCamera.selectCandidates(output.buffer, classes, output.anchors, threshold)
                ?: disableCandidates()
        } catch (_: Throwable) {
            disableCandidates()
        }
    }

    private fun releaseCandidates() {
        val output = candidateOutput ?: return
        candidateOutput = null
        runCatching { if (!output.tensor.isClosed) output.tensor.close() }
    }

    private fun disableCandidates(): ByteArray? {
        candidatesDisabled = true
        releaseCandidates()
        PyBridge.log("[yolo] 当前会话无法使用紧凑输出，回退到完整输出")
        return null
    }

    private fun runInternal(fb: FloatBuffer): ByteArray? {
        val s = session ?: return null
        val e = env ?: return null
        return try {
            OnnxTensor.createTensor(e, fb, inputShape).use { tensor ->
                s.run(mapOf(inputName to tensor)).use { result ->
                    val out = result[0] as OnnxTensor
                    val buffer = out.floatBuffer
                    // 直接写入交给 Python 的字节数组，省去每帧一份整张输出的中间拷贝。
                    val bytes = ByteArray(buffer.remaining() * 4)
                    ByteBuffer.wrap(bytes).order(ByteOrder.nativeOrder()).asFloatBuffer().put(buffer)
                    bytes
                }
            }
        } catch (t: Throwable) {
            lastError = t.message ?: t.toString()
            PyBridge.log("[yolo] 推理失败: $lastError")
            null
        }
    }

    /**
     * 单次同步推理，仅计 ORT run。复用独立的全零输入，不读取相机或用户图片，
     * 不复制输出到 Python。每次返回后脚本都能检查停止请求。
     */
    @Synchronized
    fun benchmarkNanos(): Long {
        check(usingNpu && npuState == NPU_ON) { "纯 NPU 测速需要 QNN/HTP 会话" }
        val s = checkNotNull(session)
        val input = benchmarkInput ?: run {
            require(inputShape.isNotEmpty() && inputShape[0] == 1L) { "仅支持静态单张输入" }
            val count = inputShape.fold(1L) { n, dim ->
                require(dim in 1L..(16L * 1024 * 1024 / n)) { "测速输入尺寸异常" }
                n * dim
            }
            val zeros = ByteBuffer.allocateDirect(count.toInt() * 4)
                .order(ByteOrder.nativeOrder()).asFloatBuffer()
            OnnxTensor.createTensor(checkNotNull(env), zeros, inputShape).also { benchmarkInput = it }
        }
        val inputs = mapOf(inputName to input)
        val start = System.nanoTime()
        return s.run(inputs).use { result ->
            val elapsed = System.nanoTime() - start
            check(result.size() > 0 && elapsed > 0) { "测速没有有效输出" }
            elapsed
        }
    }

    @Synchronized
    fun endBenchmark() {
        val input = benchmarkInput
        benchmarkInput = null
        input?.close()
    }

    @Synchronized
    fun close() {
        runCatching { endBenchmark() }
        releaseCandidates()
        candidatesDisabled = false
        try {
            session?.close()
        } catch (_: Throwable) {
        }
        session = null
        usingNpu = false
        modelVariant = "original"
        // 会话已关，状态回到「未运行」；否则设置页会一直显示「已启用」
        npuState = NPU_IDLE
        // 清掉形状，避免会话创建失败后 runFromNative() 还按旧尺寸算
        inputShape = longArrayOf()
        outputShape = longArrayOf()
    }
}
