package com.ansylab.vision

import android.content.Context
import androidx.core.content.edit
import java.io.File
import java.io.IOException

/**
 * 统一的数据根目录。
 *
 * 所有内容都放在一个根目录下：
 *   <root>/apps/<程序名>/     通过三种方式导入的程序
 *   <root>/logs/              运行日志（last_run.log / native.log）
 *   <root>/scripts/           adb 通道下发的临时脚本
 *   <root>/settings.json      配置信息
 *   <root>/yolo_profile_*.json 推理耗时统计
 *
 * 根目录可选「内部存储」（跟随 App 私有目录）或「外部存储」
 * （/sdcard/Android/data/<包名>/files/ansylab，可用文件管理器/USB 访问）。
 *
 * 换位置时会把旧目录里的所有内容整体搬到新目录。
 */
object Storage {

    const val LOCATION_INTERNAL = "internal"
    const val LOCATION_EXTERNAL = "external"

    private const val PREF = "ansylab_prefs"
    private const val KEY_LOCATION = "storage_location"

    /** 已经释放过的内置示例名字，避免用户删掉之后又被塞回来。 */
    private const val KEY_SEEDED_DEMOS = "seeded_demos"
    private const val IMPORTED_ENTRY = "imported"

    private fun entryKey(ctx: Context, name: String) = "demo_entry_${location(ctx)}_$name"

    /** 只在导入提交后记录。即便入口与原版完全相同，也不得自动升级用户导入的项目。 */
    internal fun markImported(ctx: Context, name: String) {
        if (name in BundledScript.original) {
            setString(ctx, entryKey(ctx, name), IMPORTED_ENTRY)
        }
    }

    /** 进程内只释放一次：ensure() 调用非常频繁，不能每次都扫 assets + 写 prefs。 */
    @Volatile
    private var demosSeeded = false

    private fun prefs(ctx: Context) =
        ctx.getSharedPreferences(PREF, Context.MODE_PRIVATE)

    private fun setString(ctx: Context, key: String, value: String) {
        prefs(ctx).edit { putString(key, value) }
    }

    fun location(ctx: Context): String =
        prefs(ctx).getString(KEY_LOCATION, LOCATION_INTERNAL) ?: LOCATION_INTERNAL

    fun isExternal(ctx: Context) = location(ctx) == LOCATION_EXTERNAL

    /** 外部存储是否可用（没插 SD / 未挂载时为 false）。 */
    /** 根目录所在的父目录。 */
    private fun base(ctx: Context): File =
        if (isExternal(ctx)) ctx.getExternalFilesDir(null) ?: ctx.filesDir else ctx.filesDir

    fun root(ctx: Context): File = File(base(ctx), "ansylab")

    fun apps(ctx: Context): File = File(root(ctx), "apps").apply { mkdirs() }

    fun logs(ctx: Context): File = File(root(ctx), "logs").apply { mkdirs() }

    fun scripts(ctx: Context): File = File(root(ctx), "scripts").apply { mkdirs() }

    /**
     * 确保根目录存在，并把散落在 filesDir 根下的旧目录并入新根目录。
     * 每次取路径前都会调用，成本很低（几次 mkdirs + exists）。
     */
    @Synchronized
    fun ensure(ctx: Context): File {
        // 老版本会在根目录留 qnn_ctx_*.onnx（QNN context 缓存）；
        // 该功能已移除，启动时清掉，避免占空间又让人误以为还在用
        root(ctx).listFiles { f -> f.name.startsWith("qnn_ctx_") && f.isFile }
            ?.forEach { it.delete() }
        val root = root(ctx)
        root.mkdirs()
        apps(ctx)
        logs(ctx)
        scripts(ctx)
        migrateLegacy(ctx, root)
        seedDemos(ctx)
        return root
    }

    /**
     * 把内置示例程序释放到 apps/ 下。
     *
     * 按**单个程序**增量释放，而不是只在首次启动时整体释放：
     *  - 版本更新新增的示例，老用户升级后也能看到（否则新 demo 永远发不出去）；
     *  - 目标目录存在时不重新安装，仅允许按原版指纹升级入口脚本；
     *  - 释放过（或用户本来就删掉）的名字记在 prefs 里，删掉的不会再冒出来。
     */
    @Synchronized
    private fun seedDemos(ctx: Context) {
        if (demosSeeded) return
        demosSeeded = true
        val dir = apps(ctx)
        AppInstaller.recover(dir)
        val names = try {
            ctx.assets.list("demo") ?: emptyArray()
        } catch (_: Throwable) {
            emptyArray()
        }
        if (names.isEmpty()) return

        val p = prefs(ctx)
        val previous = p.getStringSet(KEY_SEEDED_DEMOS, emptySet()).orEmpty()
        val seeded = HashSet(previous)
        var copied = 0
        for (name in names) {
            val dst = File(dir, name)
            if (dst.exists()) {
                if (seeded.add(name)) markImported(ctx, name)
                continue
            }
            if (name in seeded) continue   // 释放过但被用户删了，尊重删除
            if (name == "sensor" && BundledScript.imuWasRemoved(dir, previous)) {
                seeded.add(name)
                continue
            }
            // 完整复制并确认目录仍未被用户占用后才提交。失败时不写成功标记，下次启动重试。
            val installed = try {
                AppInstaller.install(dir, name, validate = {
                    AppInstaller.destination(dir, name, replace = null, copy = false)
                }) { staging ->
                    copyAssetDir(ctx, "demo/$name", staging)
                }
            } catch (e: Exception) {
                PyBridge.log("[apps] 释放示例失败 $name: ${e.message}")
                null
            }
            if (installed != null) {
                seeded.add(name)
                copied++
                if (name == "sensor" && "imu" in previous) {
                    try {
                        val known = p.getString(entryKey(ctx, "imu"), "").orEmpty()
                        if (known != IMPORTED_ENTRY &&
                            BundledScript.archiveOriginalImu(dir, known, File(installed, "icon.png").readBytes())) {
                            val order = appOrder(ctx)
                            if ("imu" in order && "sensor" !in order) {
                                setAppOrder(ctx, order.map { if (it == "imu") "sensor" else it })
                            }
                        }
                    } catch (e: Exception) {
                        PyBridge.log("[apps] 已安装 sensor，旧示例 imu 归档失败: ${e.message}")
                    }
                }
            }
        }
        // 旧版只在首次运行时复制示例。仅替换指纹匹配的原版入口，保留自定义内容。
        val updates = mutableMapOf<String, String>()
        for ((name, initial) in BundledScript.original) {
            if (name !in seeded || name !in names) continue
            val entry = File(dir, "$name/main.py")
            if (!entry.isFile) continue
            val key = entryKey(ctx, name)
            try {
                val recorded = p.getString(key, "").orEmpty()
                if (recorded == IMPORTED_ENTRY) continue
                if (name == "yolo" && name in previous && recorded.isEmpty()) {
                    if (BundledScript.repairLegacyModel(entry, initial) { ctx.assets.open("demo/$name/$it") }) {
                        PyBridge.log("[apps] 已补齐旧版内置示例 yolo 的缺失模型")
                    }
                }
                val asset = ctx.assets.open("demo/$name/main.py").use { it.readBytes() }
                val known = recorded.ifEmpty { initial }
                val current = BundledScript.refresh(entry, asset, known)
                if (current != null && known != current) updates[key] = current
            } catch (e: Exception) {
                PyBridge.log("[apps] 内置脚本 $name 更新失败，保留原文件: ${e.message}")
            }
        }

        p.edit {
            for ((key, value) in updates) putString(key, value)
            putStringSet(KEY_SEEDED_DEMOS, seeded)
        }
        if (copied > 0) {
            PyBridge.log("[apps] 已释放 $copied 个内置示例")
        }
    }

    /** 任一子文件复制失败，交由安装器丢弃整个暂存目录。 */
    private fun copyAssetDir(ctx: Context, assetPath: String, dst: File) {
        val children = ctx.assets.list(assetPath) ?: throw IOException("无法读取 $assetPath")
        if (children.isEmpty()) {
            val bytes = ctx.assets.open(assetPath).use { input ->
                dst.outputStream().use { output -> input.copyTo(output) }
            }
            if (bytes != dst.length() || (bytes == 0L && dst.extension in setOf("py", "onnx", "png"))) {
                throw IOException("示例文件不完整: $assetPath")
            }
            return
        }
        if (!dst.isDirectory && !dst.mkdirs()) throw IOException("无法创建 ${dst.name}")
        for (child in children) {
            copyAssetDir(ctx, "$assetPath/$child", File(dst, child))
        }
    }

    /** filesDir 根下的 apps/logs/scripts/models 一并搬到新根目录。 */
    private fun migrateLegacy(ctx: Context, root: File) {
        if (root == ctx.filesDir) return // 理论上不会发生（root 永远带 ansylab 子目录）
        val legacyNames = listOf("apps", "logs", "scripts", "models")
        for (name in legacyNames) {
            val src = File(ctx.filesDir, name)
            if (!src.exists()) continue
            val dst = File(root, name)
            if (!dst.exists()) {
                // 目标还不存在：直接改名（同一分区，几乎零成本）
                if (src.renameTo(dst)) continue
            }
            // 目标已存在：把内容并进去，保留已有文件
            src.listFiles()?.forEach { child ->
                val target = File(dst, child.name)
                if (!target.exists()) {
                    if (!child.renameTo(target)) {
                        child.copyRecursively(target, overwrite = false)
                        child.deleteRecursively()
                    }
                }
            }
            if (src.listFiles()?.isEmpty() != false) src.delete()
        }
        // QNN context / profile 这类零散文件
        ctx.filesDir.listFiles()?.forEach { f ->
            val n = f.name
            if (n.startsWith("yolo_profile_")) {
                val target = File(root, n)
                if (!target.exists()) {
                    if (!f.renameTo(target)) {
                        f.copyTo(target, overwrite = true)
                        f.delete()
                    }
                }
            }
        }
    }

    /** 各子目录的占用（名字 -> 字节数）。 */
    fun usage(ctx: Context): List<Pair<String, Long>> {
        val root = root(ctx)
        val names = listOf("apps", "logs", "scripts")
        val out = ArrayList<Pair<String, Long>>()
        for (n in names) {
            val d = File(root, n)
            out.add(n to sizeOf(d))
        }
        val loose = root.listFiles()
            ?.filter { it.isFile }
            ?.sumOf { it.length() } ?: 0L
        out.add("其他文件" to loose)
        return out
    }

    fun totalUsage(ctx: Context): Long = sizeOf(root(ctx))

    private fun sizeOf(file: File): Long {
        if (!file.exists()) return 0L
        if (file.isFile) return file.length()
        var sum = 0L
        file.listFiles()?.forEach { sum += sizeOf(it) }
        return sum
    }

    fun human(bytes: Long): String = when {
        bytes >= 1L shl 30 -> "%.2f GB".format(bytes / 1073741824.0)
        bytes >= 1L shl 20 -> "%.1f MB".format(bytes / 1048576.0)
        bytes >= 1L shl 10 -> "%.1f KB".format(bytes / 1024.0)
        else -> "$bytes B"
    }

    /** 把当前配置写一份 JSON 到数据目录，方便查看/备份。 */
    fun writeSnapshot(ctx: Context) {
        try {
            val root = ensure(ctx)
            val json = org.json.JSONObject()
            json.put("storage_location", location(ctx))
            json.put("root", root.absolutePath)
            json.put("apps_dir", File(root, "apps").absolutePath)
            json.put("logs_dir", File(root, "logs").absolutePath)
            json.put("updated_at", System.currentTimeMillis())
            File(root, "settings.json").writeText(json.toString(2))
        } catch (_: Throwable) {
        }
    }

    // ---------------------------------------------------------------- 其他设置

    private const val KEY_WEB_ON = "web_enabled"
    private const val KEY_WEB_PW = "web_password"
    private const val KEY_WEB_NEED_PW = "web_need_password"

    /** 主页图标的自定义顺序（逗号分隔的程序名，空表示用默认顺序）。 */
    fun appOrder(ctx: Context): List<String> =
        (prefs(ctx).getString("app_order", "") ?: "")
            .split(",")
            .map { it.trim() }
            .filter { it.isNotEmpty() }

    fun setAppOrder(ctx: Context, names: List<String>) {
        setString(ctx, "app_order", names.joinToString(","))
    }

    /** 界面语言：zh / en（默认中文）。 */
    fun language(ctx: Context): String =
        prefs(ctx).getString("language", "zh") ?: "zh"

    fun setLanguage(ctx: Context, v: String) {
        setString(ctx, "language", v)
    }

    /** 网页控制开关（默认关）。 */
    fun webEnabled(ctx: Context): Boolean = prefs(ctx).getBoolean(KEY_WEB_ON, false)

    fun setWebEnabled(ctx: Context, v: Boolean) {
        prefs(ctx).edit { putBoolean(KEY_WEB_ON, v) }
        writeSnapshot(ctx)
    }

    /** 网页访问密码（默认 123456）。 */
    fun webPassword(ctx: Context): String =
        prefs(ctx).getString(KEY_WEB_PW, "123456")?.takeIf { it.isNotBlank() } ?: "123456"

    /** 网页是否需要密码（默认需要）。关掉后任何人可直连。 */
    fun webUsePassword(ctx: Context): Boolean =
        prefs(ctx).getBoolean(KEY_WEB_NEED_PW, true)

    fun setWebUsePassword(ctx: Context, v: Boolean) {
        prefs(ctx).edit { putBoolean(KEY_WEB_NEED_PW, v) }
        writeSnapshot(ctx)
    }

    fun setWebPassword(ctx: Context, v: String) {
        setString(ctx, KEY_WEB_PW, v)
        writeSnapshot(ctx)
    }

}
