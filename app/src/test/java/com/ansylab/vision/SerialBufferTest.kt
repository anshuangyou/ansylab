package com.ansylab.vision

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Test

class SerialBufferTest {
    private fun assertBalanced(ring: SerialPortManager.ByteRing) {
        assertEquals(ring.putBytes, ring.takenBytes + ring.dropped + ring.size())
    }

    @Test fun wrappedQueueKeepsNewestBytesAndIncludesPreviousContentsInLoss() {
        val ring = SerialPortManager.ByteRing(8)
        ring.put(byteArrayOf(1, 2, 3, 4, 5, 6))
        assertArrayEquals(byteArrayOf(1, 2, 3, 4), ring.take(4))
        ring.put(byteArrayOf(7, 8, 9, 10, 11, 12, 13))
        assertEquals(1L, ring.dropped)
        assertArrayEquals(byteArrayOf(6, 7, 8), ring.take(3))
        assertBalanced(ring)

        ring.put(ByteArray(10) { it.toByte() })
        assertEquals(8L, ring.dropped) // 1 earlier, 5 pending and 2 from this packet.
        assertArrayEquals(ByteArray(8) { (it + 2).toByte() }, ring.take(Int.MAX_VALUE))
        assertBalanced(ring)
        ring.put(byteArrayOf(1, 2, 3))
        ring.put(ByteArray(8))
        assertEquals(11L, ring.dropped)
        assertBalanced(ring)
        ring.clear(resetStats = true)
        assertEquals(0L, ring.putBytes)
        assertBalanced(ring)
    }

    @Test fun bothUsbPacketSizesPreserveOrderAcrossManyWraps() {
        for (packet in listOf(64, 512)) {
            val ring = SerialPortManager.ByteRing()
            val source = java.util.Random(packet.toLong())
            val backlog = java.io.ByteArrayOutputStream()
            repeat(50) {
                backlog.reset()
                // 8N1, 921600 baud. One second of data before the reader wakes.
                var remaining = 92160
                while (remaining > 0) {
                    val bytes = ByteArray(minOf(packet, remaining))
                    source.nextBytes(bytes)
                    ring.put(bytes)
                    backlog.write(bytes)
                    remaining -= bytes.size
                }
                val actual = java.io.ByteArrayOutputStream()
                while (ring.size() > 0) actual.write(ring.take(16384))
                assertArrayEquals(backlog.toByteArray(), actual.toByteArray())
                assertEquals(0L, ring.dropped)
                assertBalanced(ring)
            }
        }
    }
}
