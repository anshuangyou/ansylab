package com.ansylab.vision

import java.io.File
import java.io.IOException
import java.io.InputStream
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.security.MessageDigest

/** 仅升级可确认的原版入口，并补齐旧版首次安装时漏掉的模型。 */
internal object BundledScript {
    // 首次支持升级前的 v1.7 内置入口。后续版本在成功安装时记录新的指纹。
    val original = mapOf(
        // widget 在 v1.7 到 v1.9 使用相同的入口，之前未参与自动升级。
        "widget" to "39fb4a28c58d9136bbccf50e44eb1455049a53c6f06b24643e17aabaa2a41ce4",
        "yolo" to "86372452f236160d98b3dda6291ecd18f414545db48834add590763f230a90ed",
        "serial" to "c095e96cb3193c080209f37430961eeb0a879711a57365652a16798ef3898cb6",
        "imu" to "29baaa37e7b41155ecd62d4cb6cd2176309a2d3cd76bf85196e543bc15310bc7",
        // sensor 首次安装时记录当前入口的指纹，没有可直接覆盖的旧版本。
        "sensor" to ""
    )

    private fun digest(bytes: ByteArray) = MessageDigest.getInstance("SHA-256")
        .digest(bytes).joinToString("") { "%02x".format(it) }

    /** sensor 是原 imu 的后继示例，已删除旧示例的用户不重复安装。 */
    fun imuWasRemoved(apps: File, seeded: Set<String>): Boolean =
        "imu" in seeded && !File(apps, "imu").exists()

    /** 仅在 sensor 安装成功后归档完全未改动的旧示例。用户项目、额外文件和旧备份均保留原位。 */
    fun archiveOriginalImu(apps: File, recorded: String, icon: ByteArray): Boolean =
        synchronized(AppInstaller) {
            val dir = AppInstaller.child(apps, "imu") ?: return false
            val files = dir.listFiles() ?: return false
            if (files.map { it.name }.toSet() != setOf("main.py", "icon.png") ||
                files.any { Files.isSymbolicLink(it.toPath()) || !it.isFile }) return false
            val entry = File(dir, "main.py")
            val oldIcon = File(dir, "icon.png")
            if (entry.length() > 1024 * 1024 ||
                digest(entry.readBytes()) != recorded.ifEmpty { original.getValue("imu") } ||
                oldIcon.length() != icon.size.toLong() || !oldIcon.readBytes().contentEquals(icon)) return false

            val backup = File(apps.parentFile, ".demo-backup")
            if (Files.isSymbolicLink(backup.toPath()) || (!backup.isDirectory && !backup.mkdir())) return false
            val target = AppInstaller.child(backup, "imu") ?: return false
            if (target.exists()) return false
            Files.move(dir.toPath(), target.toPath())
            true
        }

    /** 仅限旧版已登记、尚未写入新版入口指纹的 yolo。保留已存在的所有文件。 */
    fun repairLegacyModel(entry: File, originalEntry: String, open: (String) -> InputStream): Boolean {
        val dir = entry.parentFile ?: return false
        val model = File(dir, "yolov8n.onnx")
        fun matchesLegacy(): Boolean {
            if (!entry.isFile || entry.length() > 1024 * 1024 || model.exists() ||
                Files.isSymbolicLink(dir.toPath())) return false
            val files = dir.listFiles() ?: return false
            if (files.any { !it.isFile || Files.isSymbolicLink(it.toPath()) ||
                    (it != entry && it.name != "icon.png") }) return false
            if (digest(entry.readBytes()) != originalEntry) return false
            val icon = File(dir, "icon.png")
            if (!icon.exists()) return true
            val bundled = open(icon.name).use { it.readBytes() }
            return icon.length() == bundled.size.toLong() && icon.readBytes().contentEquals(bundled)
        }
        if (!matchesLegacy()) return false
        // 同一文件系统暂存，避免中途失败在示例里留下无法重试的半个模型。
        val tmp = File.createTempFile(".builtin-model-", ".tmp", dir.parentFile)
        try {
            open(model.name).use { input ->
                val expected = input.available().toLong()
                tmp.outputStream().use { output ->
                    val copied = input.copyTo(output)
                    output.fd.sync()
                    if (copied == 0L || copied != tmp.length() || (expected > 0 && copied != expected)) {
                        throw IOException("内置模型复制不完整")
                    }
                }
            }
            synchronized(AppInstaller) {
                if (!matchesLegacy()) return false
                Files.move(tmp.toPath(), model.toPath())
            }
            return true
        } finally {
            tmp.delete()
        }
    }

    /** 返回已确认的版本。目录缺失、已被用户修改或替换时不写入。 */
    fun refresh(file: File, bundled: ByteArray, known: String?): String? {
        if (!file.isFile || file.length() > 1024 * 1024 || bundled.isEmpty()) return null
        if (Files.isSymbolicLink(file.toPath()) || Files.isSymbolicLink(file.parentFile!!.toPath())) return null
        val old = file.readBytes()
        val target = digest(bundled)
        if (old.contentEquals(bundled)) return target
        if (known == null || digest(old) != known) return null

        val tmp = File.createTempFile(".builtin-", ".tmp", file.parentFile)
        try {
            tmp.outputStream().use { it.write(bundled); it.fd.sync() }
            if (!file.isFile || !file.readBytes().contentEquals(old)) return null
            Files.move(tmp.toPath(), file.toPath(),
                StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING)
            return target
        } finally {
            tmp.delete()
        }
    }
}
