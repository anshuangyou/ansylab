package com.ansylab.vision

import java.io.File
import java.io.IOException
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class BundledScriptTest {
    @get:Rule val tmp = TemporaryFolder()

    @Test fun updatesOnlyTheUnmodifiedEntryAndRemembersItsNewVersion() {
        val folder = tmp.newFolder("serial")
        val entry = File(folder, "main.py")
        val settings = File(folder, "settings.json")
        val commands = File(folder, "commands.json")
        settings.writeText("my settings")
        commands.writeText("my commands")
        entry.writeText("v1")
        val hash = BundledScript.refresh(entry, "v1".toByteArray(), null)
        assertNotNull(hash)
        val next = BundledScript.refresh(entry, "v2".toByteArray(), hash)
        assertEquals("v2", entry.readText())
        assertNotEquals(hash, next)
        assertNotNull(BundledScript.refresh(entry, "v3".toByteArray(), next))
        assertEquals("v3", entry.readText())
        assertEquals("my settings", settings.readText())
        assertEquals("my commands", commands.readText())
        assertEquals(3, folder.list()!!.size)
    }

    @Test fun editedAndRemovedEntriesAreNeverRecreated() {
        val entry = File(tmp.newFolder("imu"), "main.py")
        entry.writeText("v1")
        val hash = BundledScript.refresh(entry, "v1".toByteArray(), null)
        entry.writeText("my changes")
        assertNull(BundledScript.refresh(entry, "v2".toByteArray(), hash))
        assertEquals("my changes", entry.readText())
        assertTrue(entry.delete())
        assertNull(BundledScript.refresh(entry, "v2".toByteArray(), hash))
        assertFalse(entry.exists())
    }

    @Test fun sensorDemoRenamesBackToImuAndKeepsExistingFiles() {
        val apps = tmp.newFolder("apps")
        val sensor = File(apps, "sensor").apply { mkdir() }
        File(sensor, "main.py").writeText("custom")
        File(sensor, "notes.txt").writeText("keep")
        assertTrue(BundledScript.migrateSensorToImu(apps))
        assertFalse(sensor.exists())
        assertEquals("custom", File(apps, "imu/main.py").readText())
        assertEquals("keep", File(apps, "imu/notes.txt").readText())

        assertTrue(File(apps, "sensor").mkdir())
        assertFalse(BundledScript.migrateSensorToImu(apps))
        assertTrue(File(apps, "sensor").exists())
        assertEquals("custom", File(apps, "imu/main.py").readText())
    }

    @Test fun interruptedModelRepairCanRetryAndNeverReplacesFiles() {
        val folder = tmp.newFolder("yolo")
        val entry = File(folder, "main.py").apply { writeText("v1") }
        val hash = BundledScript.refresh(entry, entry.readBytes(), null)!!
        val model = File(folder, "yolov8n.onnx")
        val failure = runCatching {
            BundledScript.repairLegacyModel(entry, hash) { "".byteInputStream() }
        }.exceptionOrNull()
        assertTrue(failure is IOException)
        assertFalse(model.exists())
        assertTrue(BundledScript.repairLegacyModel(entry, hash) { "model".byteInputStream() })
        assertEquals("model", model.readText())
        model.writeText("mine")
        assertFalse(BundledScript.repairLegacyModel(entry, hash) { error("unexpected copy") })
        assertEquals("mine", model.readText())
        assertEquals("v1", entry.readText())
    }

    @Test fun legacyRepairSkipsChangesDeletionsAndConcurrentImports() {
        val folder = tmp.newFolder("yolo")
        val entry = File(folder, "main.py").apply { writeText("v1") }
        val hash = BundledScript.refresh(entry, entry.readBytes(), null)!!
        val model = File(folder, "yolov8n.onnx")
        fun repair() = BundledScript.repairLegacyModel(entry, hash) { it.byteInputStream() }
        val icon = File(folder, "icon.png").apply { writeText("custom") }
        assertFalse(repair())
        icon.writeText(icon.name)
        val extra = File(folder, "yolov8n_int8.onnx").apply { writeText("custom") }
        assertFalse(repair())
        assertEquals("custom", extra.readText())
        assertTrue(extra.delete())
        entry.writeText("my changes")
        assertFalse(repair())
        assertTrue(entry.delete())
        assertFalse(repair())
        assertFalse(model.exists())
        entry.writeText("v1")
        assertFalse(BundledScript.repairLegacyModel(entry, hash) {
            if (it == model.name) model.writeText("mine")
            it.byteInputStream()
        })
        assertEquals("mine", model.readText())
    }
}
