package com.ansylab.vision

import android.content.pm.ActivityInfo
import android.view.Surface

internal object WindowPolicy {
    fun orientation(smallestWidthDp: Int, multiWindow: Boolean): Int =
        if (!multiWindow && smallestWidthDp in 1 until 600) ActivityInfo.SCREEN_ORIENTATION_PORTRAIT
        else ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED

    /** Camera2 输出与 CameraX 的目标方向一致。仅在建立会话时计算，不复制帧。 */
    fun frameRotation(sensor: Int, displayRotation: Int, front: Boolean): Int {
        val degrees = when (displayRotation) {
            Surface.ROTATION_90 -> 90
            Surface.ROTATION_180 -> 180
            Surface.ROTATION_270 -> 270
            else -> 0
        }
        return (sensor + (if (front) degrees else -degrees) + 360) % 360
    }
}
