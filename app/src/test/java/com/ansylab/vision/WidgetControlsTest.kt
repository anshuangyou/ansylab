package com.ansylab.vision

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class WidgetControlsTest {
    @Test fun verticalSliderUsesSignedDistance() {
        assertEquals(0.0, sliderRatio(148f, 148f, 12f, false)!!, 1e-8)
        assertEquals(0.5, sliderRatio(80f, 148f, 12f, false)!!, 1e-8)
        assertEquals(1.0, sliderRatio(12f, 148f, 12f, false)!!, 1e-8)
        assertEquals(0.25, sliderRatio(46f, 148f, 12f, true)!!, 1e-8)
    }

    @Test fun sliderClampsOutsideTouchesAndRejectsZeroSpan() {
        assertEquals(0.0, sliderRatio(-1f, 12f, 80f, false)!!, 1e-8)
        assertEquals(1.0, sliderRatio(101f, 12f, 80f, false)!!, 1e-8)
        assertEquals(1.0, sliderRatio(-1f, 12f, 80f, true)!!, 1e-8)
        assertNull(sliderRatio(0f, 12f, 12f, false))
    }

    @Test fun dialSmallDeltasReachSameValueAsOneMovement() {
        val drag = DialDrag()
        drag.start(0.0)
        var result = 0.0
        repeat(27) { result = drag.move(1.0, 0.0, 10.0, 1.0, false) }
        assertEquals(1.0, result, 1e-8)
        repeat(27) { result = drag.move(-1.0, 0.0, 10.0, 1.0, false) }
        assertEquals(0.0, result, 1e-8)
    }

    @Test fun wrappingDialIncludesBothEndpoints() {
        val drag = DialDrag()
        drag.start(9.0)
        fun turn(degrees: Double) = drag.move(degrees, 0.0, 10.0, 1.0, true)
        assertEquals(10.0, turn(27.0), 1e-8)
        assertEquals(0.0, turn(27.0), 1e-8)
        assertEquals(10.0, turn(-27.0), 1e-8)
    }

    @Test fun nonWrappingDialReversesImmediatelyAtLimit() {
        val drag = DialDrag()
        drag.start(1.0)
        assertEquals(1.0, drag.move(90.0, -1.0, 1.0, 0.25, false), 1e-8)
        assertEquals(0.75, drag.move(-33.75, -1.0, 1.0, 0.25, false), 1e-8)
    }
}
