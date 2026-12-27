package com.ansylab.vision

import ai.onnxruntime.OnnxTensor
import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtSession
import java.nio.FloatBuffer

/**
 * 模型可用性自检：一次性判断某个 ONNX 能否被 Hexagon NPU 完整接管。
 *
 * 判断依据（比「跑起来再说」可靠）：
 *  1. 用 `disable_cpu_ep_fallback=1` 建 QNN 会话 —— 能建成功说明 QNN 认领了整张图；
 *  2. 用全零输入真正跑一次 —— QNN 的崩溃（SSR / 6033）只会在执行时暴露。
 *
 * 注意：建会话失败**不等于**模型不行。QNN EP 后端没起来时，ORT 报的是同一句
 * 「节点落到 CPU EP」。要分清是哪种，跑 [YoloSession.diag]（Python 侧是
 * `ansylab.npu_diag()`），它会把每组配置的结果都列出来。
 *
 * 只用于测试，不参与业务逻辑。返回 `key=value;` 形式，方便脚本解析。
 */
object ModelProbe {

    @JvmStatic
    fun probe(path: String): String {
        val sb = StringBuilder()
        val env = OrtEnvironment.getEnvironment()
        var session: OrtSession? = null
        val options = OrtSession.SessionOptions()
        try {
            val model = QnnModel.select(path)
            sb.append("model=${model.variant};")
            options.setOptimizationLevel(OrtSession.SessionOptions.OptLevel.ALL_OPT)
            // skel 要靠 ADSP_LIBRARY_PATH 找，且必须在 QNN 库 dlopen 之前就位
            NpuInfo.applyAdspLibraryPath()
            options.addQnn(
                mutableMapOf(
                    "backend_path" to "${PyBridge.nativeLibDir()}/libQnnHtp.so",
                    "htp_performance_mode" to PyBridge.npuPerfMode(),
                    "enable_htp_fp16_precision" to "1",
                    "offload_graph_io_quantization" to "0"
                )
            )
            // 关键：禁止回退。能建会话 = QNN 整图接管；否则说明会被分段（分段后大概率崩）
            options.addConfigEntry("session.disable_cpu_ep_fallback", "1")

            val t0 = System.nanoTime()
            val s = model.open(env, options)
            session = s
            val initMs = (System.nanoTime() - t0) / 1e6

            val inputName = s.inputInfo.keys.first()
            val info = s.inputInfo[inputName]?.info as? ai.onnxruntime.TensorInfo
            val shape = info?.shape ?: longArrayOf()
            require(shape.isNotEmpty() && shape.all { it > 0 }) { "需要静态输入形状" }
            val count = shape.fold(1L) { acc, v ->
                require(v <= 64L * 1024 * 1024 / acc) { "输入尺寸异常" }
                acc * v
            }.toInt()

            val t1 = System.nanoTime()
            val zeros = FloatArray(count.coerceAtLeast(1))
            OnnxTensor.createTensor(env, FloatBuffer.wrap(zeros), shape).use { tensor ->
                s.run(mapOf(inputName to tensor)).use { result ->
                    val n = result.size()
                    val shapes = (0 until n).joinToString("+") {
                        val ti = (result[it] as OnnxTensor).info as ai.onnxruntime.TensorInfo
                        ti.shape.joinToString(",")
                    }
                    sb.append("result=ok;")
                    sb.append("init_ms=${"%.0f".format(initMs)};")
                    sb.append("run_ms=${"%.1f".format((System.nanoTime() - t1) / 1e6)};")
                    sb.append("input=${shape.joinToString(",")};")
                    sb.append("outputs=$shapes;")
                }
            }
        } catch (t: Throwable) {
            val msg = (t.message ?: t.toString()).replace(";", ",").replace("\n", " ")
            val kind = if (session == null) "strict_fail" else "run_fail"
            sb.append("result=$kind;")
            // ORT 的布局转换异常通常包含第一个未被接管的节点名。
            val node = Regex("Node '([^']+)'").find(msg)?.groupValues?.get(1)
            if (node != null) sb.append("node=${node.take(200)};")
            if (session == null && QnnModel.is888(NpuInfo.soc())) {
                sb.append("hint=骁龙 888 请检查整图 QDQ 量化（A16W8），包括检测头;")
            }
            sb.append("error=${msg.take(300)};")
        } finally {
            try {
                session?.close()
            } catch (_: Throwable) {
            }
            runCatching { options.close() }
        }
        val out = sb.toString()
        PyBridge.log("[probe] ${path.substringAfterLast('/')} $out")
        return out
    }
}
