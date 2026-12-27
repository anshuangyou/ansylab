package com.ansylab.vision

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.io.RandomAccessFile
import java.security.MessageDigest

class QnnModelTest {
    private val assets = File("src/main/assets")
    private val original = File(assets, "demo/yolo/yolov8n.onnx")

    @Test fun onlyKnownModelOn888() {
        assertTrue(QnnModel.matches("SM8350", original))
        assertTrue(QnnModel.matches("SM8350-AC", original))
        assertTrue(QnnModel.matches("lahaina", original))
        for (soc in listOf("SM8650", "SM8750", "SM8450", "SHIMA", "unknown", "")) {
            assertFalse(QnnModel.matches(soc, original))
        }
    }

    @Test fun renamedModelMatchesButSameLengthUserModelIsLeftAlone() {
        val copy = File.createTempFile("user-", ".onnx")
        try {
            original.copyTo(copy, overwrite = true)
            assertTrue(QnnModel.matches("SM8350", copy))
            RandomAccessFile(copy, "rw").use { it.writeByte(0) }
            assertFalse(QnnModel.matches("SM8350", copy))
        } finally {
            copy.delete()
        }
        assertFalse(QnnModel.matches("SM8350", copy))
    }

    @Test fun quantizedAssetIsTheOneTestedOnDevice() {
        val file = File(assets, QnnModel.ASSET)
        assertFalse(QnnModel.matches("SM8350", file))
        val sha256 = MessageDigest.getInstance("SHA-256").digest(file.readBytes())
            .joinToString("") { "%02x".format(it) }
        org.junit.Assert.assertEquals(
            "e360e7d71754c5670c3f37943133bdd1792429263ac1ebe064b08302428990d1", sha256
        )
    }
}
