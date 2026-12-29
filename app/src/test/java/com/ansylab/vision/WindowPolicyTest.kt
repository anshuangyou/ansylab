package com.ansylab.vision

import android.content.pm.ActivityInfo
import android.view.Surface
import org.junit.Assert.assertEquals
import org.junit.Test

class WindowPolicyTest {
    @Test fun onlyCompactFullScreenUsesPortrait() {
        for (w in listOf(320, 411, 599)) {
            assertEquals(ActivityInfo.SCREEN_ORIENTATION_PORTRAIT, WindowPolicy.orientation(w, false))
            assertEquals(ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED, WindowPolicy.orientation(w, true))
        }
        for (w in listOf(0, 600, 800, 960)) {
            assertEquals(ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED, WindowPolicy.orientation(w, false))
        }
    }

    @Test fun portraitKeepsOriginalSensorDirection() {
        for (sensor in listOf(0, 90, 180, 270)) for (front in listOf(false, true)) {
            assertEquals(sensor, WindowPolicy.frameRotation(sensor, Surface.ROTATION_0, front))
        }
    }

    @Test fun relativeCameraRotationHandlesBothLensesAndAllQuarterTurns() {
        val displays = listOf(Surface.ROTATION_0, Surface.ROTATION_90, Surface.ROTATION_180, Surface.ROTATION_270)
        assertEquals(listOf(90, 0, 270, 180), displays.map { WindowPolicy.frameRotation(90, it, false) })
        assertEquals(listOf(270, 0, 90, 180), displays.map { WindowPolicy.frameRotation(270, it, true) })
    }
}
