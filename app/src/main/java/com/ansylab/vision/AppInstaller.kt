package com.ansylab.vision

import java.io.File
import java.io.IOException
import java.nio.file.Files
import java.util.zip.CRC32
import java.util.zip.CheckedInputStream
import java.util.zip.ZipFile

/** 在 apps 的同级目录准备更新。首页只看得到已提交的程序。 */
internal object AppInstaller {
    private val writer = Any()
    private val savedSettings = setOf("settings.json", "commands.json")

    fun entryScript(dir: File): File? {
        val scripts = dir.listFiles { f -> f.isFile && f.extension.equals("py", true) }
            ?.sortedBy { it.name.lowercase() }.orEmpty()
        return scripts.firstOrNull { it.name.equals("main.py", true) } ?: scripts.firstOrNull()
    }

    fun child(root: File, name: String): File? {
        if (name.isBlank() || name == "." || name == ".." || '/' in name || '\\' in name) return null
        val dir = File(root, name)
        return dir.takeIf { !Files.isSymbolicLink(it.toPath()) && it.canonicalFile.parentFile == root.canonicalFile }
    }

    private fun folder(root: File, type: String) = File(root.parentFile, ".app-import/$type")

    /** 在首次列出程序前修复上次进程在两次改名之间退出的情况。 */
    @Synchronized
    fun recover(root: File) {
        folder(root, "backup").listFiles()?.forEach { old ->
            val dir = child(root, old.name) ?: return@forEach
            if (old.isDirectory && !dir.exists()) old.renameTo(dir)
        }
    }

    class NameConflict(val appName: String) : IOException(appName)

    /** 选择器只允许覆盖刚刚确认的名字。副本使用空闲名称，不继承旧包的设置。 */
    @Synchronized
    fun destination(root: File, name: String, replace: String?, copy: Boolean): String {
        recover(root)
        fun occupied(candidate: String): Boolean {
            val dir = child(root, candidate) ?: throw IOException("Invalid app name")
            return dir.exists() || File(folder(root, "backup"), candidate).exists()
        }
        if (!occupied(name) || replace == name) return name
        if (!copy) throw NameConflict(name)
        var number = 2
        while (true) {
            val suffix = " (${number++})"
            val candidate = name.take(48 - suffix.length) + suffix
            if (!occupied(candidate)) return candidate
        }
    }

    /** 写入和验证阶段不触碰现有目录。只有最后两次同盘改名需要排斥读者。 */
    fun install(
        root: File,
        name: String,
        validate: (File) -> Unit = {},
        fill: (File) -> Unit
    ): File? = synchronized(writer) {
        val dir = child(root, name) ?: return null
        val staging = folder(root, "staging").apply { ensureDir() }
        // writer 同时只允许一个导入，遗留项来自上次异常退出的未提交包。
        staging.listFiles()?.forEach { it.deleteRecursively() }
        val next = Files.createTempDirectory(staging.toPath(), "app-").toFile()
        try {
            fill(next)
            val script = entryScript(next) ?: return null
            if (!script.canRead() || script.length() == 0L) return null
            validate(script)
            val previous = File(folder(root, "backup"), name)
            synchronized(this) {
                if (previous.exists() && !dir.exists()) move(previous, dir)
                if (previous.exists() && !previous.deleteRecursively()) {
                    throw IOException("Cannot clear previous backup")
                }
            }
            if (dir.exists()) {
                if (!dir.isDirectory) return null
                preserveLocalFiles(dir, next)
            }
            synchronized(this) {
                if (dir.exists()) {
                    previous.parentFile!!.ensureDir()
                    move(dir, previous)
                }
                try {
                    move(next, dir)
                } catch (failure: Exception) {
                    // 回滚失败时保留备份，recover() 在下次加载时继续恢复。
                    if (previous.exists() && !dir.exists()) previous.renameTo(dir)
                    throw failure
                }
            }
            // 已提交后，清理旧包失败不应把成功更新报告为失败。
            if (previous.exists()) previous.deleteRecursively()
            return dir
        } finally {
            if (next.exists()) next.deleteRecursively()
        }
    }

    fun delete(root: File, name: String): Boolean = synchronized(writer) {
        val dir = child(root, name) ?: return false
        val old = File(folder(root, "backup"), name)
        if (old.exists() && !old.deleteRecursively()) return false
        !dir.exists() || dir.deleteRecursively()
    }

    private fun File.ensureDir() {
        if (!isDirectory && !mkdirs() && !isDirectory) throw IOException("Cannot create $name")
    }

    private fun move(from: File, to: File) {
        if (!from.renameTo(to)) throw IOException("Cannot install ${to.name}")
    }

    /** 新包提供代码和模型，已有设置与指令优先，其余未随包替换的用户文件也保留。 */
    private fun preserveLocalFiles(from: File, to: File) {
        val files = from.listFiles() ?: throw IOException("Cannot list ${from.name}")
        for (src in files) {
            if (Files.isSymbolicLink(src.toPath())) throw IOException("Invalid existing entry")
            val dest = File(to, src.name)
            if (src.isDirectory) {
                if (src.name == "__pycache__") continue
                dest.ensureDir()
                preserveLocalFiles(src, dest)
                continue
            }
            if (src.extension.equals("py", true) || src.extension.equals("pyc", true)) continue
            if (dest.isDirectory) throw IOException("File and directory conflict")
            val keep = src.name.lowercase() in savedSettings
            if (keep || !dest.exists()) src.copyTo(dest, overwrite = keep)
        }
    }

    fun fromZip(root: File, name: String, file: File, validate: (File) -> Unit = {}): File? {
        if (!file.isFile) return null
        return ZipFile(file).use { zip ->
            // 先扫一遍条目名，判断是否需要剥掉公共根目录
            val entries = zip.entries().asSequence().filterNot { it.isDirectory }
                .map { it to it.name.replace('\\', '/') }
                .filterNot { (_, path) -> path.startsWith("__MACOSX/") }
                .toList()
            if (entries.isEmpty()) return null
            val first = entries.first().second.substringBefore('/') + "/"
            val prefix = if (entries.all { it.second.startsWith(first) }) first else ""
            install(root, name, validate) { staging ->
                for ((entry, raw) in entries) {
                    // 防止 ../ 之类的路径穿越。剥离前检查原始路径，拒绝部分导入。
                    if (raw.split('/').any { it.isEmpty() || it == "." || it == ".." }) {
                        throw IOException("Invalid archive entry")
                    }
                    val target = File(staging, raw.removePrefix(prefix))
                    if (!target.canonicalPath.startsWith(staging.canonicalPath + File.separator) ||
                        target.exists()) throw IOException("Invalid or duplicate archive entry")
                    target.parentFile!!.ensureDir()
                    val crc = CRC32()
                    val bytes = CheckedInputStream(zip.getInputStream(entry), crc).use { input ->
                        target.outputStream().use { input.copyTo(it) }
                    }
                    if (bytes != entry.size || crc.value != entry.crc) {
                        throw IOException("Incomplete archive entry")
                    }
                }
            }
        }
    }
}
