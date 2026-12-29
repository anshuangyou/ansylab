package com.ansylab.vision

import com.ansylab.vision.ProjectFolder.Entry
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.io.IOException

class ProjectFolderTest {
    @get:Rule val temp = TemporaryFolder()

    @Test fun folderImportKeepsPackagesSoundsAndSettings() {
        val nodes = mapOf(
            "root" to listOf(Entry("m", "main.py", false), Entry("lib", "lib", true),
                Entry("media", "sounds", true), Entry("cache", "__pycache__", true),
                Entry("ignore", "capture.mp4", false), Entry("cfg", "settings.json", false)),
            "lib" to listOf(Entry("p", "__init__.py", false), Entry("l", "labels.TXT", false),
                Entry("a", "data.onnx", false), Entry("b", "data.onnx.data", false)),
            "media" to listOf(Entry("s", "ok.WAV", false, 1))
        )
        val apps = temp.newFolder("apps")
        val dir = AppInstaller.install(apps, "demo") {
            ProjectFolder.copyInto(it, "root", nodes::getValue) { key ->
                check(key != "ignore")
                key.byteInputStream()
            }
        }!!
        assertEquals("main.py", AppInstaller.entryScript(dir)?.name)
        assertEquals("s", File(dir,"sounds/ok.WAV").readText())
        assertEquals("p", File(dir,"lib/__init__.py").readText())
        assertEquals("b", File(dir,"lib/data.onnx.data").readText())
        assertEquals("l", File(dir,"lib/labels.TXT").readText())
        assertEquals("cfg", File(dir,"settings.json").readText())
        assertFalse(File(dir,"__pycache__").exists())
    }

    @Test fun missingEntryDoesNotCopyUnrelatedFiles() {
        val dir = temp.newFolder("empty")
        ProjectFolder.copyInto(dir, "root", { listOf(Entry("x","a.mp3",false)) }) { fail(); null }
        assertTrue(dir.listFiles()!!.isEmpty())
    }

    @Test fun incompleteOrDuplicateContentCannotReplaceInstalledProgram() {
        val apps = temp.newFolder("apps")
        val main = File(apps, "demo/main.py").apply { parentFile!!.mkdirs(); writeText("old") }
        for (extra in listOf(Entry("truncated","ok.wav",false,72), Entry("duplicate","main.py",false),
                             Entry("root","lib",true), Entry("missing","order.csv",false))) {
            assertThrows(IOException::class.java) {
                AppInstaller.install(apps,"demo") { stage ->
                    ProjectFolder.copyInto(stage,"root", { listOf(Entry("new","main.py",false), extra) }) {
                        if (it == "missing") null else it.byteInputStream()
                    }
                }
            }
            assertEquals("old",main.readText())
        }
    }
}
