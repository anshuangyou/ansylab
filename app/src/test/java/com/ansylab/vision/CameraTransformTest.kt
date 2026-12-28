package com.ansylab.vision

import org.junit.Assert.assertArrayEquals
import org.junit.Test

class CameraTransformTest {
    @Test fun stripsRightAngleRotationAndMirroringButKeepsCrop() {
        // 非居中、长宽不同的裁剪。覆盖后摄四个方向和前摄四种镜像变换。
        val expected = FloatArray(16).apply {
            this[0] = .68f
            this[5] = -.82f
            this[10] = 1f
            this[12] = .07f
            this[13] = .91f
            this[15] = 1f
        }
        for (swap in listOf(false, true)) {
            for (x in listOf(.68f, -.68f)) for (y in listOf(.82f, -.82f)) {
                val transform = FloatArray(16)
                transform[if (swap) 4 else 0] = x
                transform[if (swap) 1 else 5] = y
                transform[10] = 1f
                transform[12] = if (x > 0) .07f else .75f
                transform[13] = if (y > 0) .09f else .91f
                transform[15] = 1f
                normalizeCameraTransform(transform)
                assertArrayEquals(expected, transform, 1e-6f)
            }
        }
    }

    @Test fun retainsNonAxialTransforms() {
        val m = FloatArray(16).apply {
            this[0] = .88f
            this[1] = .11f
            this[4] = -.11f
            this[5] = .88f
        }
        val original = m.copyOf()
        normalizeCameraTransform(m)
        assertArrayEquals(original, m, 0f)
    }
}
