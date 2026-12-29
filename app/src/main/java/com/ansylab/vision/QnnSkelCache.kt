package com.ansylab.vision

import java.io.File
import java.io.IOException
import java.nio.file.Files
import java.nio.file.StandardCopyOption

/** 仅初始化时调用。先在同一目录完整写入、收紧权限，再原子替换库，最后更新版本记录。 */
internal object QnnSkelCache {
    @Synchronized
    fun prepare(src: File, dir: File, version: Long, protect: (File) -> Boolean): File {
        val length = src.length()
        if (!src.isFile || length <= 0) throw IOException("Missing QNN library")
        if (!dir.isDirectory && !dir.mkdirs()) throw IOException("Cannot create QNN cache")
        val dst = File(dir, src.name)
        val stamp = File(dir, ".ver")
        // 新格式使已有旧权限的副本在升级时重新生成。
        val want = "private-v1:${src.name}:$length:$version"
        if (dst.isFile && dst.length() == length && dst.canRead() &&
            stamp.isFile && stamp.readText() == want) return dir

        replace(dst) { temp ->
            val copied = src.inputStream().use { input -> temp.outputStream().use { input.copyTo(it) } }
            if (copied != length || !protect(temp) || temp.length() != length) {
                throw IOException("Cannot prepare private QNN library")
            }
        }
        replace(stamp) { it.writeText(want) }
        return dir
    }

    private fun replace(target: File, write: (File) -> Unit) {
        val temp = File.createTempFile("qnn-", ".tmp", target.parentFile)
        try {
            write(temp)
            Files.move(temp.toPath(), target.toPath(),
                StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING)
        } finally {
            temp.delete()
        }
    }
}
