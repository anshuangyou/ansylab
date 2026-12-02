package com.ansylab.vision

import android.content.Context
import java.io.File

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

    /** 进程内只释放一次：ensure() 调用非常频繁，不能每次都扫 assets + 写 prefs。 */
    @Volatile
    private var demosSeeded = false

    private fun prefs(ctx: Context) =
        ctx.getSharedPreferences(PREF, Context.MODE_PRIVATE)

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
     *  - 目标目录已存在就一律跳过，绝不覆盖用户改过的程序；
     *  - 释放过（或用户本来就删掉）的名字记在 prefs 里，删掉的不会再冒出来。
     */
    @Synchronized
    private fun seedDemos(ctx: Context) {
        if (demosSeeded) return
        demosSeeded = true
        val dir = apps(ctx)
        val names = try {
            ctx.assets.list("demo") ?: emptyArray()
        } catch (_: Throwable) {
            emptyArray()
        }
        if (names.isEmpty()) return

        val p = prefs(ctx)
        val seeded = HashSet(p.getStringSet(KEY_SEEDED_DEMOS, emptySet()) ?: emptySet())
        var copied = 0
        for (name in names) {
            val dst = File(dir, name)
            if (dst.exists()) {
                seeded.add(name)      // 已存在：认下来，以后不再管
                continue
            }
            if (name in seeded) continue   // 释放过但被用户删了，尊重删除
            if (copyAssetDir(ctx, "demo/$name", dst)) {
                seeded.add(name)
                copied++
            }
        }
        p.edit().putStringSet(KEY_SEEDED_DEMOS, seeded).apply()
        if (copied > 0) {
            PyBridge.log("[apps] 已释放 $copied 个内置示例")
        }
    }

    private fun copyAssetDir(ctx: Context, assetPath: String, dst: File): Boolean {
        val children = try {
            ctx.assets.list(assetPath) ?: emptyArray()
        } catch (_: Throwable) {
            emptyArray()
        }
        return try {
            if (children.isEmpty()) {
                dst.parentFile?.mkdirs()
                ctx.assets.open(assetPath).use { input ->
                    dst.outputStream().use { output -> input.copyTo(output) }
                }
                true
            } else {
                dst.mkdirs()
                var any = false
                for (child in children) {
                    if (copyAssetDir(ctx, "$assetPath/$child", File(dst, child))) any = true
                }
                any
            }
        } catch (t: Throwable) {
            PyBridge.log("[apps] 释放示例失败 $assetPath: ${t.message}")
            false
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
            json.put("display_scale", displayScale(ctx))
            json.put("updated_at", System.currentTimeMillis())
            File(root, "settings.json").writeText(json.toString(2))
        } catch (_: Throwable) {
        }
    }

    // ---------------------------------------------------------------- 其他设置

    private const val KEY_SCALE = "display_scale"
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
        prefs(ctx).edit().putString("app_order", names.joinToString(",")).apply()
    }

    /** 界面语言：zh / en（默认中文）。 */
    fun language(ctx: Context): String =
        prefs(ctx).getString("language", "zh") ?: "zh"

    fun setLanguage(ctx: Context, v: String) {
        prefs(ctx).edit().putString("language", v).apply()
    }

    /** 网页控制开关（默认关）。 */
    fun webEnabled(ctx: Context): Boolean = prefs(ctx).getBoolean(KEY_WEB_ON, false)

    fun setWebEnabled(ctx: Context, v: Boolean) {
        prefs(ctx).edit().putBoolean(KEY_WEB_ON, v).apply()
        writeSnapshot(ctx)
    }

    /** 网页访问密码（默认 123456）。 */
    fun webPassword(ctx: Context): String =
        prefs(ctx).getString(KEY_WEB_PW, "123456")?.takeIf { it.isNotBlank() } ?: "123456"

    /** 网页是否需要密码（默认需要）。关掉后任何人可直连。 */
    fun webUsePassword(ctx: Context): Boolean =
        prefs(ctx).getBoolean(KEY_WEB_NEED_PW, true)

    fun setWebUsePassword(ctx: Context, v: Boolean) {
        prefs(ctx).edit().putBoolean(KEY_WEB_NEED_PW, v).apply()
        writeSnapshot(ctx)
    }

    fun setWebPassword(ctx: Context, v: String) {
        prefs(ctx).edit().putString(KEY_WEB_PW, v).apply()
        writeSnapshot(ctx)
    }

    /** 画面缩放：fit / crop / stretch。 */
    fun displayScale(ctx: Context): String =
        prefs(ctx).getString(KEY_SCALE, "fit") ?: "fit"

    fun setDisplayScale(ctx: Context, v: String) {
        prefs(ctx).edit().putString(KEY_SCALE, v).apply()
        writeSnapshot(ctx)
    }

}
