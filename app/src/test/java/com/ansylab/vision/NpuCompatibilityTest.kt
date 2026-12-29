package com.ansylab.vision

import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.io.IOException

class NpuCompatibilityTest {
    @get:Rule val tmp = TemporaryFolder()

    @Test fun recognizedChipSkipsLegacyLookup() {
        val key = NpuInfo.selectSoc(listOf("unknown", " sm8350-ab ", "qcom")) { error("unexpected lookup") }
        assertTrue(QnnModel.is888(key))
        assertEquals("SM8650", NpuInfo.selectSoc(listOf("SM8650", "lahaina")) { error("unexpected") })
    }

    @Test fun missingOptionalPropertiesKeepBoardAndAutoModes() {
        assertTrue(QnnModel.is888(NpuInfo.selectSoc(listOf("qcom", "lahaina")) { throw SecurityException() }))
        assertEquals("", NpuInfo.selectSoc(listOf("UNKNOWN", "")) { throw UnsatisfiedLinkError() })
        assertEquals("SM8550", NpuInfo.selectSoc(listOf("kalama")) { listOf("SM8550", "") })
        assertTrue(QnnModel.is888(NpuInfo.selectSoc(listOf("qcom")) { listOf("", "lahaina") }))
    }

    @Test fun permissionFailureCannotPublishOrStampPartialCopy() {
        val source = tmp.newFile("lib.so").apply { writeText("new") }
        val dir = tmp.newFolder("qnn")
        val old = File(dir, source.name).apply { writeText("old") }
        val stamp = File(dir, ".ver").apply { writeText("68:3:29") }
        assertThrows(IOException::class.java) { QnnSkelCache.prepare(source, dir, 30) { false } }
        assertEquals("old", old.readText())
        assertEquals("68:3:29", stamp.readText())
        assertEquals(2, dir.listFiles()!!.size)
        assertEquals(dir, QnnSkelCache.prepare(source, dir, 30) { true })
        assertEquals("new", old.readText())
        assertEquals(dir, QnnSkelCache.prepare(source, dir, 30) { error("cache miss") })
    }

    @Test fun corruptOrStaleLibrariesRebuildEvenWhenFileNameIsUnchanged() {
        val src = tmp.newFile("skel.so").apply { writeText("abc") }
        val dir = tmp.newFolder("cache")
        fun load(version: Long) = QnnSkelCache.prepare(src, dir, version) { true }
        val dst = File(load(29), src.name)
        dst.writeText("a")
        load(29)
        assertEquals("abc", dst.readText())
        src.writeText("xyz")
        load(30)
        assertEquals("xyz", dst.readText())
    }
}
