package com.ansylab.vision

import android.content.Context
import android.net.Uri
import android.provider.DocumentsContract
import android.provider.DocumentsContract.Document
import androidx.documentfile.provider.DocumentFile
import java.io.File
import java.io.IOException

/**
 * 一个「程序」= files/apps/ 下的一个文件夹。
 *
 *   apps/<名字>/
 *       icon.png      主页上显示的图标（可选，没有就用默认图标）
 *       main.py       入口脚本（没有 main.py 就取第一个 .py）
 *       *.onnx        YOLO 模型（脚本里自己写路径）
 *       widgets.json  控件声明（可选）
 *
 * 文件夹名就是主页上显示的程序名。
 */
data class AppEntry(
    val name: String,
    val dir: File,
    val icon: File?,
    val script: File?
)

object AppRepository {

    fun root(context: Context): File = Storage.apps(context)

    /** 主页图标的固定顺序；不在表里的（用户自己导入的）排在后面按名字排。 */
    private val PREFERRED_ORDER = listOf("yolo", "imu", "audio", "serial", "bluetooth", "widget")

    fun list(context: Context): List<AppEntry> {
        val root = root(context)
        val dirs = synchronized(AppInstaller) {
            AppInstaller.recover(root)
            root.listFiles { f -> f.isDirectory }
        } ?: return emptyList()
        val entries = dirs.mapNotNull { dir -> toEntry(dir.name, dir) }
        val saved = Storage.appOrder(context)

        // 用户拖过（saved 非空）就按保存的顺序；没拖过用默认顺序。
        // 名字对不上（已删除）的排在后面，不会残留。
        return entries.sortedWith(
            compareBy(
                { e ->
                    if (saved.isEmpty()) 0
                    else saved.indexOfFirst { it.equals(e.name, ignoreCase = true) }
                        .let { if (it < 0) 900 else it }
                },
                { e ->
                    PREFERRED_ORDER.indexOf(e.name.lowercase())
                        .let { if (it < 0) 99 else it }
                },
                { it.name.lowercase() }
            )
        )
    }

    fun find(context: Context, name: String): AppEntry? {
        val root = root(context)
        return synchronized(AppInstaller) {
            AppInstaller.recover(root)
            AppInstaller.child(root, name)?.takeIf { it.isDirectory }?.let { toEntry(name, it) }
        }
    }

    private fun toEntry(name: String, dir: File): AppEntry {
        val script = AppInstaller.entryScript(dir)
        val icon = File(dir, "icon.png").takeIf { it.isFile }
        return AppEntry(name, dir, icon, script)
    }

    /** 只编译入口检查语法，导入期间不会执行脚本中的设备操作。 */
    private fun validateEntry(file: File) {
        val source = file.readBytes().decodeToString(throwOnInvalidSequence = true).removePrefix("\uFEFF")
        val builtins = com.chaquo.python.Python.getInstance().builtins
        builtins.callAttr("compile", source, file.name, "exec")?.close()
    }

    /** 卸载：直接删掉 apps/<name>/ 整个文件夹。 */
    fun delete(context: Context, name: String): Boolean {
        return AppInstaller.delete(root(context), name)
    }

    /** 首页在后台队列中先确认同名处理方式，避免为弹窗提前复制整个压缩包。 */
    internal fun importSelection(
        context: Context, uri: Uri, folder: Boolean, replace: String? = null, copy: Boolean = false
    ): AppEntry? {
        val raw = if (folder) {
            val doc = DocumentFile.fromTreeUri(context, uri) ?: return null
            doc.name?.trim()
        } else queryName(context, uri)?.substringBeforeLast('.')
        val name = AppInstaller.destination(root(context), sanitize(raw.orEmpty()), replace, copy)
        return if (folder) importTree(context, uri, name) else importZip(context, uri, name)
    }

    /**
     * 导入项目压缩包：解压成 apps/<压缩包名>/。
     *
     * 压缩包里如果只有一层根目录（常见于「右键压缩文件夹」），会自动把这层剥掉，
     * 免得程序里多出一级目录。
     */
    fun importZip(context: Context, uri: Uri, targetName: String? = null): AppEntry? {
        val zipName = targetName ?: queryName(context, uri)?.substringBeforeLast('.') ?: "app"
        val tmp = File.createTempFile("import_", ".zip", context.cacheDir)
        try {
            context.contentResolver.openInputStream(uri)?.use { input ->
                tmp.outputStream().use { output -> input.copyTo(output) }
            } ?: return null
            return importZipFile(context, tmp, zipName)
        } finally {
            tmp.delete()
        }
    }

    /** 从一个本地 zip 文件导入（上位机 / adb 调试通道用）。 */
    fun importZipFile(context: Context, file: File, nameHint: String? = null): AppEntry? {
        if (!file.isFile) return null
        val zipName = nameHint?.takeIf { it.isNotBlank() }
            ?: file.name.substringBeforeLast('.').ifBlank { "app" }
        val dir = AppInstaller.fromZip(root(context), sanitize(zipName), file, ::validateEntry) ?: return null
        Storage.markImported(context, dir.name)
        return toEntry(dir.name, dir)
    }

    /** 文档目录和压缩包共用暂存、校验和回滚流程。 */
    fun importTree(context: Context, uri: Uri, targetName: String? = null): AppEntry? {
        val doc = DocumentFile.fromTreeUri(context, uri) ?: return null
        val name = targetName ?: (doc.name ?: "app").trim().ifBlank { "app" }
        val dir = AppInstaller.install(root(context), sanitize(name), ::validateEntry) { staging ->
            val resolver = context.contentResolver
            ProjectFolder.copyInto(staging, DocumentsContract.getTreeDocumentId(uri),
                list = { id -> projectChildren(context, uri, id) },
                open = { id -> resolver.openInputStream(DocumentsContract.buildDocumentUriUsingTree(uri, id)) })
        } ?: return null
        Storage.markImported(context, dir.name)
        return toEntry(dir.name, dir)
    }

    // 一次查询取得每个子项的名称、类型和长度。读取失败时中止暂存，避免用不完整的项目覆盖旧版。
    private fun projectChildren(ctx: Context, tree: Uri, parent: String): List<ProjectFolder.Entry> {
        val uri = DocumentsContract.buildChildDocumentsUriUsingTree(tree, parent)
        val columns = arrayOf(Document.COLUMN_DOCUMENT_ID, Document.COLUMN_DISPLAY_NAME,
            Document.COLUMN_MIME_TYPE, Document.COLUMN_SIZE)
        return ctx.contentResolver.query(uri, columns, null, null, null)?.use { rows ->
            if (rows.extras.getString(DocumentsContract.EXTRA_ERROR) != null) {
                throw IOException("Cannot read project folder")
            }
            if (rows.extras.getBoolean(DocumentsContract.EXTRA_LOADING)) {
                throw IOException("Project folder is still loading")
            }
            buildList {
                while (rows.moveToNext()) {
                    val id = rows.getString(0) ?: throw IOException("Missing document ID")
                    val name = rows.getString(1) ?: throw IOException("Missing document name")
                    val type = rows.getString(2) ?: throw IOException("Missing document type")
                    add(ProjectFolder.Entry(id, name, type == Document.MIME_TYPE_DIR,
                        if (rows.isNull(3)) null else rows.getLong(3)))
                }
            }
        } ?: throw IOException("Cannot list project folder")
    }

    /** 从 content:// 里取文件名（压缩包名会拿它当程序名）。 */
    @android.annotation.SuppressLint("Recycle")  // 已用 use{} 关闭，lint 识别不到
    private fun queryName(context: Context, uri: Uri): String? {
        var name: String? = null
        try {
            val cursor = context.contentResolver.query(uri, null, null, null, null)
            if (cursor != null) {
                cursor.use { c ->
                    val idx = c.getColumnIndex(android.provider.OpenableColumns.DISPLAY_NAME)
                    if (idx >= 0 && c.moveToFirst()) name = c.getString(idx)
                }
            }
        } catch (_: Throwable) {
        }
        if (name.isNullOrBlank()) name = uri.lastPathSegment
        return name
    }

    /** 文件名里不能出现的字符换成下划线。 */
    private fun sanitize(name: String): String =
        name.replace(Regex("[\\\\/:*?\"<>|]"), "_").take(48).ifBlank { "app" }
}
