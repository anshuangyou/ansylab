package com.ansylab.vision

import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtSession
import java.io.File
import java.io.IOException
import java.security.MessageDigest

/** 888 的 HTP 可以执行 A16W8 整图，无法认领内置浮点模型的卷积。
 * 仅对已知模型按内容选图。CPU 始终打开调用者指定的文件。
 */
internal class QnnModel private constructor(
    private val path: String,
    private val quantized: ByteArray?
) {
    val variant: String get() = if (quantized != null) "A16W8" else "original"

    fun open(env: OrtEnvironment, options: OrtSession.SessionOptions): OrtSession =
        if (quantized != null) env.createSession(quantized, options) else env.createSession(path, options)

    companion object {
        const val ASSET = "accelerators/yolov8n_sm8350.onnx"
        private const val ORIGINAL_BYTES = 12851104L
        private const val ORIGINAL_SHA256 =
            "5adee3b8fa9aa738d3c5c5fd1b0b6e07d20b85baf50bcfeab2b9b2003d499c06"

        fun is888(soc: String): Boolean =
            soc.startsWith("SM8350", ignoreCase = true) || soc.startsWith("LAHAINA", ignoreCase = true)

        internal fun matches(soc: String, source: File): Boolean {
            if (!is888(soc) || !source.isFile || source.length() != ORIGINAL_BYTES) return false
            val hash = MessageDigest.getInstance("SHA-256")
            source.inputStream().buffered().use { stream ->
                val block = ByteArray(64 * 1024)
                while (true) {
                    val n = stream.read(block)
                    if (n < 0) break
                    hash.update(block, 0, n)
                }
            }
            return hash.digest().joinToString("") { "%02x".format(it) } == ORIGINAL_SHA256
        }

        fun select(path: String): QnnModel {
            val source = File(path)
            val bytes = try {
                if (matches(NpuInfo.soc(), source)) {
                    PyBridge.appContext()?.assets?.open(ASSET)?.use { it.readBytes() }
                } else null
            } catch (e: IOException) {
                PyBridge.log("[yolo] 读取 888 量化模型失败，尝试原文件：${e.message}")
                null
            }
            return QnnModel(path, bytes)
        }
    }
}
