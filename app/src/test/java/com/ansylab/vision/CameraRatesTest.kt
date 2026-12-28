package com.ansylab.vision

import com.ansylab.vision.CameraRates.Mode
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class CameraRatesTest {
    private val modes = listOf(
        Mode(15, 30), Mode(30, 60), Mode(60, 60), Mode(15, 15),
        Mode(30, 30), Mode(90, 90), Mode(120, 120)
    )

    @Test fun retainsAllAvailableRatesAndPrefersFixed() {
        assertEquals(listOf(15, 30, 60, 90, 120).map { Mode(it, it) },
            CameraRates.supported(modes, 8_333_334L))
    }

    @Test fun honoursEachYuvSizeAndFractionalFrameRates() {
        fun at(ns: Long) = CameraRates.supported(modes, ns).map { it.high }
        assertEquals(listOf(15, 30), at(33_366_667L))
        assertEquals(listOf(15, 30, 60), at(16_683_334L))
        assertEquals(listOf(15, 30, 60, 90), at(11_111_112L))
        assertEquals(listOf(15), at(66_666_667L))
    }

    @Test fun preservesVariableRangeAndNeverInventsHighSpeedVideoModes() {
        val variable = listOf(Mode(15, 60), Mode(30, 60), Mode(15, 30))
        assertEquals(listOf(Mode(15, 30), Mode(30, 60)), CameraRates.supported(variable, 0))
        assertEquals(listOf(Mode(15, 30)), CameraRates.supported(variable, 33_333_333L))
        assertTrue(CameraRates.supported(emptyList(), 0).isEmpty())
        assertTrue(CameraRates.supported(listOf(Mode(30, 15), Mode(0, 0)), 0).isEmpty())
    }

    @Test fun previewOnlyAddsFasterOrdinaryModesMissingFromThisYuvSize() {
        val yuv30 = CameraRates.supported(modes, 33_333_333L)
        assertEquals(listOf(Mode(60, 60)), CameraRates.preview(modes, 16_683_334L, yuv30))
        val yuv60 = listOf(Mode(30, 60))
        assertEquals(listOf(Mode(90, 90)), CameraRates.preview(modes, 11_111_112L, yuv60))
        assertTrue(CameraRates.preview(modes, 33_333_333L, emptyList()).isEmpty())
    }

    @Test fun ordinaryPreviewRequiresBothAeRangeAndKnownTextureDuration() {
        val ae30 = listOf(Mode(15, 30), Mode(30, 30))
        assertTrue(CameraRates.preview(ae30, 8_333_333L, emptyList()).isEmpty())
        assertTrue(CameraRates.preview(modes, 0L, emptyList()).isEmpty())
        assertTrue(CameraRates.preview(emptyList(), 8_333_333L, emptyList()).isEmpty())
        val variable = listOf(Mode(15, 60), Mode(30, 60))
        assertEquals(listOf(Mode(30, 60)), CameraRates.preview(variable, 16_666_667L, emptyList()))
    }

    @Test fun highSpeedUsesOnlyDeclaredUpperBoundsAndPrefersFixed120() {
        val ranges = listOf(Mode(30, 240), Mode(60, 120), Mode(120, 120), Mode(30, 120),
            Mode(60, 240), Mode(120, 120))
        assertEquals(listOf(Mode(120, 120), Mode(60, 240)), CameraRates.highSpeed(ranges))
        assertEquals(listOf(Mode(30, 120)), CameraRates.highSpeed(listOf(Mode(30, 120))))
        assertTrue(CameraRates.highSpeed(listOf(Mode(60, 60), Mode(0, 120), Mode(240, 120))).isEmpty())
        assertTrue(CameraRates.highSpeed(emptyList()).isEmpty())
    }
}
