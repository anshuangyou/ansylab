package com.ansylab.vision

import java.io.File
import java.io.IOException
import java.io.InputStream

/** Walk a user-selected document tree. The caller owns the transactional staging directory. */
internal object ProjectFolder {
    data class Entry(val id: String, val name: String, val directory: Boolean, val size: Long? = null)

    private val extensions = setOf(
        "py", "onnx", "txt", "json", "csv", "yaml", "yml", "toml", "ini", "npy", "npz",
        "png", "jpg", "jpeg", "webp", "bmp", "gif",
        "wav", "mp3", "ogg", "flac", "m4a", "aac", "opus", "amr"
    )

    fun copyInto(root: File, source: String, list: (String) -> List<Entry>, open: (String) -> InputStream?) {
        val queue = ArrayDeque<Pair<File, String>>()
        val visited = HashSet<String>()
        queue.add(root to source)
        while (queue.isNotEmpty()) {
            val (dest, id) = queue.removeFirst()
            if (!visited.add(id)) throw IOException("Repeated project directory")
            val children = list(id)
            // Do not copy a gallery or download directory before finding a possible entry script.
            if (dest == root && children.none { !it.directory && it.name.endsWith(".py", true) }) return
            for (child in children) {
                val name = child.name
                if (child.directory) {
                    if (name in setOf("__pycache__", "__MACOSX", ".git", ".venv")) continue
                } else if (name.substringAfterLast('.', "").lowercase() !in extensions &&
                    !name.endsWith(".onnx.data", true)) continue

                val target = AppInstaller.child(dest, name)?.takeUnless { it.exists() }
                    ?: throw IOException("Invalid or duplicate project entry")
                if (child.directory) {
                    if (!target.mkdir()) throw IOException("Cannot create directory: $name")
                    queue.add(target to child.id)
                    continue
                }
                val input = open(child.id) ?: throw IOException("Cannot open $name")
                val count = input.use { src -> target.outputStream().use { src.copyTo(it) } }
                val size = child.size
                if (size != null && size > 0 && size != count) throw IOException("Incomplete file: $name")
            }
        }
    }
}
