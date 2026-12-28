package com.ansylab.vision

/** 每个镜头、输出尺寸和会话类型分别计算可用帧率。 */
internal object CameraRates {
    data class Mode(val low: Int, val high: Int)

    /**
     * 普通图像分析会话的 AE 区间。录像专用的 constrained high speed 档位不可用于此处。
     * 同一帧率优先固定区间，其次选下限最高的可变区间。
     * 最小帧时长为 0 代表设备未提供数据。允许 1% 的容差以涵盖 29.97/59.94 等时基。
     */
    fun supported(ranges: List<Mode>, minDurationNs: Long): List<Mode> =
        preferred(ranges).filter { minDurationNs <= 0 || minDurationNs <= 1_010_000_000L / it.high }

    /** 普通 SurfaceTexture 预览只补充同尺寸 YUV 缺失且有帧时长依据的高帧率档。 */
    fun preview(aeRanges: List<Mode>, minDurationNs: Long, analysis: List<Mode>): List<Mode> {
        if (minDurationNs <= 0) return emptyList()
        return supported(aeRanges, minDurationNs).filter { mode ->
            mode.high > 30 && analysis.none { it.high == mode.high }
        }
    }

    /** 仅接受该尺寸的高速会话区间。普通流的最小帧时长不适用于高速会话。 */
    fun highSpeed(ranges: List<Mode>): List<Mode> =
        preferred(ranges).filter { it.high >= 120 }

    private fun preferred(ranges: List<Mode>): List<Mode> = ranges
        .filter { it.low > 0 && it.high >= it.low }
        .sortedWith(compareBy<Mode> { it.high }.thenByDescending { it.low })
        .distinctBy { it.high }
}
