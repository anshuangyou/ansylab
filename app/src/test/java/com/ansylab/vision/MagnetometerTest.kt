package com.ansylab.vision

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class MagnetometerTest {
    @Test fun accelerometerAloneIsNotAMagnetometer() {
        val channels = Magnetometer.Channels(null, null, "accel")
        assertTrue(channels.available().isEmpty())
        assertFalse(channels.register { error("无需注册加速度计") })
    }

    @Test fun accelerationCannotHideMagneticRegistrationFailure() {
        val channels = Magnetometer.Channels("field", "raw", "accel")
        val calls = mutableListOf<String>()
        assertFalse(channels.register { calls.add(it); it == "accel" })
        assertEquals(listOf("field", "raw"), calls)
    }

    @Test fun subscribeBothFieldSensorsAndKeepAccelerationOptional() {
        val channels = Magnetometer.Channels("field", "raw", "accel")
        for (working in listOf("field", "raw")) {
            val calls = mutableListOf<String>()
            assertTrue(channels.register { calls.add(it); it == working })
            assertEquals(listOf("field", "raw", "accel"), calls)
        }
        val raw = Magnetometer.Channels(null, "raw", null)
        assertEquals(listOf("raw"), raw.available())
        assertTrue(raw.register { it == "raw" })
    }
}
