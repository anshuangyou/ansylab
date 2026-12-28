package com.ansylab.vision

import android.content.Context
import android.graphics.ImageFormat
import android.graphics.SurfaceTexture
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraManager
import android.util.Size
import com.ansylab.vision.CameraRates.Mode
import org.json.JSONArray
import org.json.JSONObject

/**
 * 相机枚举：用 Camera2 的 CameraManager 直接读，不需要先 bind。
 *
 * 返回的是 JSON 字符串数组，字段：
 *   id           Camera2 的 camera id（"0"、"1"...）
 *   facing       "back" / "front" / "external"
 *   focal        焦距（mm，取第一个）
 *   orientation  传感器安装方向（0/90/180/270）
 *   flash        是否有闪光灯
 *   level        INFO_SUPPORTED_HARDWARE_LEVEL（0=limited 1=full 2=legacy 3=3）
 *   maxSize      最大输出尺寸（宽x高）
 *   analysisFps  普通 YUV 分析输出，按尺寸列出可申请的 [最低, 最高] 帧率
 *   previewFps   普通 SurfaceTexture 预览可补充的 >30 fps 档
 *   highSpeedFps 仅限 Camera2 受限高速会话的 SurfaceTexture 预览档
 */
object CameraCatalog {
    // CameraX 的 RGBA 分析帧由相机的 YUV 输出转换而来。
    private const val FORMAT = ImageFormat.YUV_420_888

    /** 枚举和启动复查共用同一套条件，不跨镜头缓存。 */
    private class Streams(private val c: CameraCharacteristics) {
        private val map = c.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP)
        val aeRanges by lazy {
            runCatching {
                c.get(CameraCharacteristics.CONTROL_AE_AVAILABLE_TARGET_FPS_RANGES)
                    ?.map { Mode(it.lower, it.upper) }.orEmpty()
            }.getOrDefault(emptyList())
        }
        val yuvSizes by lazy {
            runCatching { map?.getOutputSizes(FORMAT).orEmpty().toSet() }.getOrDefault(emptySet())
        }
        val textureSizes by lazy {
            runCatching { map?.getOutputSizes(SurfaceTexture::class.java).orEmpty().toSet() }
                .getOrDefault(emptySet())
        }
        val highSpeedSizes by lazy {
            runCatching {
                val caps = c.get(CameraCharacteristics.REQUEST_AVAILABLE_CAPABILITIES)
                val required = CameraCharacteristics.REQUEST_AVAILABLE_CAPABILITIES_CONSTRAINED_HIGH_SPEED_VIDEO
                if (caps?.contains(required) == true) {
                    map?.highSpeedVideoSizes.orEmpty().intersect(textureSizes).sortedBy { size ->
                        when (size) {
                            Size(1280, 720) -> 0
                            Size(1920, 1080) -> 1
                            else -> 2
                        }
                    }
                } else emptyList()
            }.getOrDefault(emptyList())
        }

        fun analysis(size: Size): List<Mode> {
            val streams = map ?: return emptyList()
            if (size !in yuvSizes) return emptyList()
            val duration = runCatching { streams.getOutputMinFrameDuration(FORMAT, size) }.getOrDefault(0L)
            return CameraRates.supported(aeRanges, duration)
        }

        fun preview(size: Size, highSpeed: Boolean): List<Mode> {
            val streams = map ?: return emptyList()
            if (size !in textureSizes) return emptyList()
            return runCatching {
                if (highSpeed) {
                    if (size !in highSpeedSizes) return emptyList()
                    CameraRates.highSpeed(streams.getHighSpeedVideoFpsRangesFor(size).map { Mode(it.lower, it.upper) })
                } else {
                    if (aeRanges.none { it.high > 30 }) return emptyList()
                    val duration = streams.getOutputMinFrameDuration(SurfaceTexture::class.java, size)
                    CameraRates.preview(aeRanges, duration, analysis(size))
                }
            }.getOrDefault(emptyList())
        }
    }

    /** 绑定前按 CameraX 实际选择的镜头复查，不能把副摄的高速档传给主摄。 */
    internal fun analysisMode(ctx: Context, id: String, width: Int, height: Int, fps: Int): CameraRates.Mode? {
        val manager = ctx.getSystemService(Context.CAMERA_SERVICE) as CameraManager
        return Streams(manager.getCameraCharacteristics(id)).analysis(Size(width, height))
            .firstOrNull { it.high == fps }
    }

    internal fun previewMode(
        ctx: Context, id: String, width: Int, height: Int, fps: Int, highSpeed: Boolean
    ): CameraRates.Mode? = runCatching {
        val manager = ctx.getSystemService(Context.CAMERA_SERVICE) as CameraManager
        Streams(manager.getCameraCharacteristics(id)).preview(Size(width, height), highSpeed)
            .firstOrNull { it.high == fps }
    }.getOrNull()

    private fun profiles(
        sizes: Iterable<Size>, includeEmpty: Boolean = false, modes: (Size) -> List<Mode>
    ): JSONObject {
        val result = JSONObject()
        for (size in sizes) {
            val rates = JSONArray()
            for (mode in modes(size)) rates.put(JSONArray().put(mode.low).put(mode.high))
            if (includeEmpty || rates.length() > 0) result.put(size.toString(), rates)
        }
        return result
    }

    fun listJson(ctx: Context): String {
        val out = JSONArray()
        try {
            val manager = ctx.getSystemService(Context.CAMERA_SERVICE) as CameraManager
            for (id in manager.cameraIdList) {
                runCatching {
                    out.put(lensJson(id, manager.getCameraCharacteristics(id)))
                }.onFailure { e ->
                    PyBridge.log("[camera] 镜头 $id 不可用: ${e.message}")
                }
            }
        } catch (t: Throwable) {
            PyBridge.log("[camera] 枚举失败: $t")
        }
        return out.toString()
    }

    private fun lensJson(id: String, c: CameraCharacteristics): JSONObject {
        val streams = Streams(c)
        val o = JSONObject()
        o.put("id", id)
        o.put("facing", facingName(c.get(CameraCharacteristics.LENS_FACING)))
        val fl = c.get(CameraCharacteristics.LENS_INFO_AVAILABLE_FOCAL_LENGTHS)
        o.put("focal", fl?.firstOrNull()?.toDouble() ?: 0.0)
        o.put("orientation", c.get(CameraCharacteristics.SENSOR_ORIENTATION) ?: 0)
        o.put("flash", c.get(CameraCharacteristics.FLASH_INFO_AVAILABLE) == true)
        o.put("level", c.get(CameraCharacteristics.INFO_SUPPORTED_HARDWARE_LEVEL) ?: -1)
        val biggest = streams.yuvSizes.maxByOrNull { it.width.toLong() * it.height }
        o.put("maxSize", biggest?.toString().orEmpty())
        // 设备支持的 AE 目标帧率范围，形如 "15-30,30-30"
        o.put("fpsRanges", streams.aeRanges.joinToString(",") { "${it.low}-${it.high}" })
        o.put("analysisFps", profiles(streams.yuvSizes, includeEmpty = true, modes = streams::analysis))
        o.put("previewFps", profiles(streams.textureSizes) { streams.preview(it, highSpeed = false) })
        o.put("highSpeedFps", profiles(streams.highSpeedSizes) { streams.preview(it, highSpeed = true) })
        return o
    }

    private fun facingName(v: Int?): String = when (v) {
        CameraCharacteristics.LENS_FACING_BACK -> "back"
        CameraCharacteristics.LENS_FACING_FRONT -> "front"
        else -> "external"
    }

    /** 未预览时仍可用最后一次成功绑定的相机控制手电筒。 */
    @Volatile private var lastTorchId: String? = null

    /** 只在实际绑定的生命周期内对外报告相机 ID。 */
    @Volatile
    var currentId: String? = null
        set(value) {
            field = value
            if (value != null) lastTorchId = value
        }

    /** 直接开/关闪光灯（手电筒模式），不依赖相机是否在预览。 */
    fun setTorch(ctx: Context, on: Boolean): String {
        val id = lastTorchId ?: return "还没有打开相机，无法控制闪光灯"
        return try {
            val manager = ctx.getSystemService(Context.CAMERA_SERVICE) as CameraManager
            val c = manager.getCameraCharacteristics(id)
            val has = c.get(CameraCharacteristics.FLASH_INFO_AVAILABLE) == true
            if (!has) return "相机 $id 没有闪光灯"
            manager.setTorchMode(id, on)
            ""
        } catch (t: Throwable) {
            "闪光灯切换失败: ${t.message}"
        }
    }

    fun torchAvailable(ctx: Context): Boolean {
        val id = lastTorchId ?: return false
        return try {
            val manager = ctx.getSystemService(Context.CAMERA_SERVICE) as CameraManager
            manager.getCameraCharacteristics(id)
                .get(CameraCharacteristics.FLASH_INFO_AVAILABLE) == true
        } catch (t: Throwable) {
            false
        }
    }
}
