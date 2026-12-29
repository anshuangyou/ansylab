package com.ansylab.vision

import java.nio.ByteBuffer
import java.nio.ByteOrder
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class SpeakerOutputTest {
    @Test fun toneHasPcmHeaderRequestedPitchDurationAndSoftEdges() {
        val bytes = SpeakerTone.wav(880.0, 100)
        val wav = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
        assertEquals("RIFF", String(bytes, 0, 4))
        assertEquals(bytes.size - 8, wav.getInt(4))
        assertEquals("WAVEfmt ", String(bytes, 8, 8))
        assertEquals(1, wav.getShort(20).toInt())
        assertEquals(1, wav.getShort(22).toInt())
        assertEquals(44100, wav.getInt(24))
        assertEquals(16, wav.getShort(34).toInt())
        assertEquals("data", String(bytes, 36, 4))
        assertEquals(4410 * 2, wav.getInt(40))
        assertEquals(44 + 4410 * 2, bytes.size)
        val pcm = List(4410) { wav.getShort(44 + it * 2).toInt() }
        assertEquals(0, pcm.first())
        assertEquals(0, pcm.last())
        assertTrue(pcm.all { it in -16000..16000 })
        assertEquals(88, pcm.zipWithNext().count { (a, b) -> a <= 0 && b > 0 })
    }

    @Test fun invalidTonesFailBeforeAllocatingTheWave() {
        assertEquals(44 + 44 * 2, SpeakerTone.wav(20.0, 1).size)
        for ((hz, ms) in listOf(19.0 to 1, 20001.0 to 1, Double.NaN to 1,
            440.0 to 0, 440.0 to Int.MAX_VALUE)) {
            assertTrue(runCatching { SpeakerTone.wav(hz, ms) }.exceptionOrNull() is IllegalArgumentException)
        }
    }

    @Test fun staleCallbacksCannotChangeStopOrErrorToSuccess() {
        val first = SpeakerPlayback()
        val second = SpeakerPlayback()
        assertTrue(first.pending())
        first.finish("cancelled")
        first.finish("done")
        assertFalse(first.pending())
        assertFalse(first.completed())
        assertTrue(first.error().isEmpty())
        assertTrue(second.pending())
        second.finish("error:bad codec")
        second.finish("done")
        assertEquals("bad codec", second.error())
        assertFalse(second.completed())
        val third = SpeakerPlayback()
        third.finish("done")
        third.finish("cancelled")
        assertTrue(third.completed())
        assertFalse(third.pending())
        assertTrue(third.error().isEmpty())
    }
}
