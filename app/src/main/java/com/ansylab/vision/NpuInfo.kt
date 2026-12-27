package com.ansylab.vision

import android.os.Build

/**
 * 本机 Hexagon HTP 架构与 NPU 运行状态。
 *
 * 两个约定，改动前务必看清楚：
 *
 * 1. **架构一律用数字表示**（68/69/73/75/79/81），它同时是
 *    `QnnHtpDevice_Arch_t` 的枚举值和 ONNX Runtime QNN EP `htp_arch`
 *    选项唯一接受的形式。写成 "v75" 会被 EP 直接判为
 *    `Invalid HTP architecture`，整组配置跳过——之前的版本就栽在这里。
 * 2. **识别不出来不是错误**。宁可返回 0（未知）让 QNN 自己去问 DSP，
 *    也不要猜一个错的架构：猜错会让 deviceCreate 失败，整条 NPU 路径作废。
 */
object NpuInfo {

    /** 未知架构。QNN 侧对应 QNN_HTP_DEVICE_ARCH_NONE，即「让后端自己判断」。 */
    const val ARCH_UNKNOWN = 0

    /**
     * SoC 型号 → Hexagon 架构。覆盖骁龙 888 ~ 8 Elite Gen 5。
     *
     * 只收录打包了对应 skel 的档位：设备落到这里之外时走「自动」，不会更差。
     */
    private val ARCH_BY_SOC: Map<String, Int> = mapOf(
        "SM8350" to 68,   // 888 / 888+
        "SM8450" to 69,   // 8 Gen 1
        "SM8475" to 69,   // 8+ Gen 1
        "SM8550" to 73,   // 8 Gen 2
        "SM8635" to 73,   // 8s Gen 3
        "SM7675" to 73,   // 7+ Gen 3（同为 V73）
        "SM8650" to 75,   // 8 Gen 3
        "SM8750" to 79,   // 8 Elite
        "SM8845" to 81,   // 8 Gen 5
        "SM8850" to 81    // 8 Elite Gen 5
    )

    /**
     * 板级/内核代号 → 架构。
     *
     * Android 11（本 App 的 minSdk）没有 `Build.SOC_MODEL`，那时
     * `ro.board.platform` 是唯一可靠的线索，值是 kona/lahaina/kalama 这类代号。
     */
    private val ARCH_BY_CODENAME: Map<String, Int> = mapOf(
        "LAHAINA" to 68, "SHIMA" to 68, "YUPIK" to 68,          // 888 系
        "WAIPIO" to 69, "CAPE" to 69, "DIAMOND" to 69,          // 8 Gen 1
        "KALAMA" to 73, "TARO" to 73, "SCOUT" to 73,            // 8 Gen 2
        "PINEAPPLE" to 75, "CROW" to 75,                        // 8 Gen 3
        "SUN" to 79, "MOON" to 79,                              // 8 Elite
        "SUNPEAK" to 81, "SUNPEAKP" to 81                       // 8 Elite Gen 5
    )

    /**
     * SoC 型号 → QNN 的 soc_model 编号（`QnnHtpDevice_SocModel_t`）。
     *
     * 只用于兜底尝试：soc_model 会把图和某一颗芯片绑定，QNN 发现对不上就拒绝。
     * 拿不准的干脆不写，不要猜。
     */
    private val SOC_MODEL_BY_SOC: Map<String, Int> = mapOf(
        "SM8350" to 30,
        "SM8450" to 36,
        "SM8475" to 42,
        "SM8550" to 43,
        "SM8650" to 57,
        "SM8750" to 69,
        "SM8845" to 97,
        "SM8850" to 87
    )

    /** 本机 SoC 型号（如 SM8650），取不到返回空串。 */
    fun soc(): String = socKey()

    /**
     * 优先采用能识别的 SoC 标识，跳过厂商填入的 unknown 或无关主板名称。
     *
     * 顺序按可靠性排：SOC_MODEL（Android 12+ 的系统属性）> BOARD（ro.product.board）
     * > HARDWARE > ro.board.platform（反射读系统属性）。
     */
    private fun socKey(): String {
        val candidates = ArrayList<String>(5)
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) candidates += Build.SOC_MODEL
        } catch (_: Throwable) {
        }
        candidates += Build.BOARD
        candidates += Build.HARDWARE
        candidates += systemProp("ro.soc.model")
        candidates += systemProp("ro.board.platform")
        val keys = candidates.map { it.trim().uppercase() }.filter { it.isNotEmpty() && it != "UNKNOWN" }
        return keys.firstOrNull { key -> ARCH_BY_SOC.keys.any { key.startsWith(it) } }
            ?: keys.firstOrNull { key -> ARCH_BY_CODENAME.keys.any { key.startsWith(it) } }
            ?: keys.firstOrNull().orEmpty()
    }

    /** 读系统属性；反射失败返回空串（Android 9+ 对非公开 API 有告警，捕获掉即可）。 */
    private fun systemProp(key: String): String = try {
        val cls = Class.forName("android.os.SystemProperties")
        val get = cls.getMethod("get", String::class.java)
        (get.invoke(null, key) as? String) ?: ""
    } catch (_: Throwable) {
        ""
    }

    /** 本机 Hexagon 架构编号；未知返回 [ARCH_UNKNOWN]。 */
    fun arch(): Int {
        val key = socKey()
        if (key.isBlank()) return ARCH_UNKNOWN
        // SM8650-AB / SM8650P 这类后缀不影响架构，按前缀匹配；
        // 长的先匹配，否则 "SUNPEAK" 会被 "SUN" 抢走
        ARCH_BY_SOC.entries.sortedByDescending { it.key.length }
            .firstOrNull { key.startsWith(it.key) }?.let { return it.value }
        ARCH_BY_CODENAME.entries.sortedByDescending { it.key.length }
            .firstOrNull { key.startsWith(it.key) }?.let { return it.value }
        return ARCH_UNKNOWN
    }

    /** 架构的展示名：`V75` / `未知`。 */
    fun archLabel(): String = if (arch() == ARCH_UNKNOWN) "未知" else "V${arch()}"

    /** 本机 soc_model 编号；未收录返回 0。 */
    fun socModel(): Int {
        val key = socKey()
        if (key.isBlank()) return 0
        return SOC_MODEL_BY_SOC.entries.firstOrNull { key.startsWith(it.key) }?.value ?: 0
    }

    /** 期望架构对应的 skel 是否随包发了（缺了等于 NPU 必然起不来）。 */
    fun hasSkel(arch: Int = arch()): Boolean {
        if (arch == ARCH_UNKNOWN) return false
        return try {
            java.io.File(PyBridge.nativeLibDir(), "libQnnHtpV${arch}Skel.so").exists()
        } catch (_: Throwable) {
            false
        }
    }

    /**
     * 把 skel 复制到 App 私有目录，返回该目录；失败返回 null。
     *
     * 为什么要多这一份拷贝：
     *
     * Hexagon skel 是**由 DSP 侧的 fastrpc 去 open 的**，不是 App 自己 dlopen。
     * 而 `nativeLibraryDir`（/data/app/.../lib/arm64）在很多机型上 DSP 读不到，
     * 这时 QNN 会继续往 ADSP_LIBRARY_PATH 的下一项找——通常就落到
     * `/vendor/lib/rfsa/adsp`，用上**厂商自带的那份 skel**。
     *
     * 厂商那份的版本由 ROM 决定，和我们随包的 libQnnHtp.so 未必匹配；不匹配就
     * 报 `Skel lib id mismatch` / 1008，deviceCreate 失败，整个 QNN EP 起不来。
     * 这正是「换个芯片就只剩 CPU」的成因：8 Gen 3 那台机器的厂商 skel 恰好对得上。
     *
     * `filesDir` 是 DSP 读得到的（同 UID 的非签名 PD），所以把当前架构那一份
     * 复制过去、放开读权限，并排在 ADSP_LIBRARY_PATH 最前面。
     */
    fun ensureSkelOnDisk(arch: Int): java.io.File? {
        if (arch == ARCH_UNKNOWN) return null
        return try {
            val src = java.io.File(PyBridge.nativeLibDir(), "libQnnHtpV${arch}Skel.so")
            if (!src.isFile || src.length() <= 0) return null
            val dir = java.io.File(PyBridge.appFilesDir(), "qnn")
            if (!dir.isDirectory && !dir.mkdirs()) return null
            val dst = java.io.File(dir, src.name)
            // 用「文件长度 + 当前版本号」判断是否需要重拷：换包后必须重来一遍
            val stamp = java.io.File(dir, ".ver")
            val want = "${arch}:${src.length()}:${appVersionCode()}"
            val ok = dst.isFile && dst.length() == src.length() &&
                stamp.isFile && stamp.readText().trim() == want
            if (!ok) {
                src.copyTo(dst, overwrite = true)
                // DSP 跑在 App 之外的 UID 上，0600 等于不存在
                dst.setReadable(true, false)
                stamp.writeText(want)
            }
            if (dst.isFile && dst.length() == src.length()) dir else null
        } catch (_: Throwable) {
            null
        }
    }

    private fun appVersionCode(): Long = try {
        val ctx = PyBridge.appContext()
        ctx?.packageManager?.getPackageInfo(ctx.packageName, 0)?.longVersionCode ?: 0L
    } catch (_: Throwable) {
        0L
    }

    /**
     * 把 skel 目录写进 ADSP_LIBRARY_PATH。
     *
     * Hexagon skel 是 fastrpc 层按这个环境变量找的，而且必须在 QNN 库被
     * dlopen 之前设好；Java 改不了 env，走 native。
     *
     * 顺序（重要，别随手调）：
     *   1. filesDir/qnn      —— 我们随包的那份，DSP 读得到，版本和 libQnnHtp.so 对齐
     *   2. nativeLibraryDir  —— 有些机型 DSP 也能读，作为第二选择
     *   3. 厂商目录           —— 最后兜底；版本通常对不上，只在前面都失败时才该用到
     */
    fun applyAdspLibraryPath(vendorOnly: Boolean = false) {
        try {
            val dir = PyBridge.nativeLibDir()
            if (dir.isBlank()) return
            val parts = ArrayList<String>(5)
            if (vendorOnly) {
                // 走厂商自带 QNN 时，skel 也必须用厂商那份，否则版本对不上
                parts += "/vendor/lib/rfsa/adsp"
                parts += "/vendor/dsp/cdsp"
                parts += "/system/lib/rfsa/adsp"
            } else {
                ensureSkelOnDisk(arch())?.let { parts += it.absolutePath }
                parts += dir
                parts += "/vendor/lib/rfsa/adsp"
                parts += "/vendor/dsp/cdsp"
                parts += "/system/lib/rfsa/adsp"
            }
            NativeCamera.setEnv("ADSP_LIBRARY_PATH", parts.joinToString(";"))

            // stub 硬依赖 libcdsprpc.so（FastRPC 客户端）。它在 /vendor/lib64，
            // 正常机型会列进 public.libraries.txt，个别 ROM 不会——那时 stub
            // 直接 dlopen 失败，表现同样是「QNN EP 起不来」。
            // 这里补一下环境变量，并用自检报告它到底能不能加载。
            val ld = try {
                System.getenv("LD_LIBRARY_PATH") ?: ""
            } catch (_: Throwable) {
                ""
            }
            if (!ld.contains("/vendor/lib64")) {
                NativeCamera.setEnv("LD_LIBRARY_PATH", "/vendor/lib64:/system/lib64:$ld")
            }

            // 关键：QNN 的 libQnnHtp.so 是用 **soname** 去 dlopen stub 的，
            // 而厂商经常在 /vendor/lib64 里放一份同名 stub。谁的先被解析到
            // 取决于 linker 的搜索顺序——换个 ROM 就变，版本一错 deviceCreate
            // 直接失败。这里用绝对路径先把我们这份抢先进进程，后续按 soname
            // 查找就会命中已经加载的这一份。
            val a = arch()
            if (!vendorOnly && a != ARCH_UNKNOWN) {
                stubPreload = NativeCamera.preloadLib("$dir/libQnnHtpV${a}Stub.so")
            }
        } catch (_: Throwable) {
        }
    }

    /** 上一次 stub 预加载的结果：空串=成功，否则是原因。排障用。 */
    @Volatile
    var stubPreload: String = ""

    /** 当前实际生效的 ADSP_LIBRARY_PATH（日志/排障用）。 */
    fun adspPath(): String = try {
        System.getenv("ADSP_LIBRARY_PATH") ?: ""
    } catch (_: Throwable) {
        ""
    }

    /**
     * 快速体检：不建推理会话，只报「这台机器的 NPU 环境长什么样」。
     *
     * 耗时在 200 ms 以内（首次会拷一次 skel，约 16 MB），
     * 适合 demo 一打开就展示，或者出问题时第一眼看。
     */
    fun quickReport(): String {
        applyAdspLibraryPath()
        val sb = StringBuilder()
        sb.append("设备：${Build.MANUFACTURER} ${Build.MODEL} / Android ${Build.VERSION.RELEASE}\n")
        sb.append("SoC：${soc().ifBlank { "未知" }}（soc_model=${socModel()}）\n")
        sb.append("Hexagon：${archLabel()} / 页大小 ${pageSizeKb()}KB / ${Build.SUPPORTED_ABIS.firstOrNull() ?: "?"}\n")
        sb.append("随包 skel：${bundledArchs()} / 运行库：${if (hasQnn()) "已打包" else "缺失"}\n")
        sb.append("skel 拷贝：${ensureSkelOnDisk(arch())?.absolutePath ?: "失败"}\n")
        sb.append("stub 预载：${stubPreload.ifBlank { "ok" }}\n")
        sb.append("ADSP 路径：${adspPath()}\n")
        sb.append("原生自检：${qnnSelfTest()}\n")
        return sb.toString()
    }

    /**
     * 厂商自带的 QNN 后端路径；没有或读不到返回空串。
     *
     * 主流高通机型会在 /vendor/lib64 随 ROM 带一整套 QNN，和该机 DSP 固件一起
     * 发布，天然匹配。但多数 ROM 的 SELinux 不给第三方 App 读这个目录
     * （本机就是 `stat: Permission denied`），所以这里探不到就安静跳过。
     */
    fun vendorQnnPath(): String = try {
        val f = java.io.File("/vendor/lib64/libQnnHtp.so")
        if (f.exists()) f.absolutePath else ""
    } catch (_: Throwable) {
        ""
    }

    /** 跑一次 QNN 原生自检（dlopen 后端 + getProviders），返回一行诊断文本。 */
    fun qnnSelfTest(): String = try {
        NativeCamera.qnnSelfTest(PyBridge.nativeLibDir())
    } catch (t: Throwable) {
        "selftest_fail=" + (t.message ?: "")
    }

    /** 系统页大小（KB）。16KB 页的设备对 .so 对齐有额外要求，排障时很有用。 */
    fun pageSizeKb(): Int = try {
        (android.system.Os.sysconf(android.system.OsConstants._SC_PAGESIZE) / 1024).toInt()
    } catch (_: Throwable) {
        0
    }

    /** 试 dlopen 关键 QNN 库；返回空串表示能加载，否则是失败原因。 */
    fun dlopenError(): String = try {
        val dir = PyBridge.nativeLibDir()
        NativeCamera.dlopenTest("$dir/libQnnHtp.so")
    } catch (_: Throwable) {
        ""
    }

    /** 是否带 QNN 运行库（能跑 NPU 的前提）。 */
    fun hasQnn(): Boolean = try {
        java.io.File(PyBridge.nativeLibDir(), "libQnnHtp.so").exists()
    } catch (_: Throwable) {
        false
    }

    /** 随包发出的 skel 档位，日志里打出来便于确认「这个包到底带了哪几档」。 */
    fun bundledArchs(): String {
        val dir = try {
            java.io.File(PyBridge.nativeLibDir())
        } catch (_: Throwable) {
            return "?"
        }
        val list = dir.listFiles()?.mapNotNull { f ->
            Regex("""libQnnHtpV(\d+)Skel\.so""").find(f.name)?.groupValues?.get(1)
        }?.sortedBy { it.toIntOrNull() ?: 0 } ?: emptyList()
        return if (list.isEmpty()) "无" else list.joinToString(",") { "V$it" }
    }

    /**
     * 一行状态，给设置页用：
     *   "V75（SM8650）· 已启用 · 4KB 页"
     *   "V73（SM8550）· 已回退 CPU"
     *   "SM7650 · 架构未收录，交给 QNN 自动判断"
     */
    fun status(): String {
        val s = soc()
        val a = arch()
        val page = pageSizeKb()
        val suffix = if (page > 0) " · ${page}KB 页" else ""

        if (!hasQnn()) {
            return "${s.ifBlank { "未知 SoC" }} · 没有 NPU 运行库"
        }
        val where = if (a == ARCH_UNKNOWN) {
            "${s.ifBlank { "未知 SoC" }} · 架构未收录，交给 QNN 自动判断"
        } else {
            "V$a（${s}）"
        }
        return when (YoloSession.npuState) {
            YoloSession.NPU_ON -> "$where · 已启用$suffix"
            YoloSession.NPU_FALLBACK -> {
                val d = YoloSession.npuDiag.take(200)
                "$where · 已回退 CPU$suffix" + if (d.isBlank()) "" else "\n$d"
            }
            else -> "$where · 待运行$suffix"
        }
    }
}
