package com.ansylab.vision

import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.io.IOException
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream

class AppInstallerTest {
    @get:Rule val tmp = TemporaryFolder()

    private val apps by lazy { tmp.newFolder("apps") }
    private val app get() = File(apps, "demo")
    private fun installOld() {
        app.mkdirs()
        File(app, "main.py").writeText("print('old')")
        File(app, "settings.json").writeText("local settings")
        File(app, "commands.json").writeText("local commands")
    }

    private fun checkOld() {
        assertEquals("print('old')", File(app, "main.py").readText())
        assertEquals("local settings", File(app, "settings.json").readText())
        assertEquals("local commands", File(app, "commands.json").readText())
        assertEquals(listOf("demo"), apps.list()!!.toList())
    }

    private fun zip(vararg rows: Pair<String, String>): File {
        val archive = tmp.newFile()
        ZipOutputStream(archive.outputStream()).use { z ->
            for ((path, value) in rows) {
                z.putNextEntry(ZipEntry(path))
                z.write(value.toByteArray())
                z.closeEntry()
            }
        }
        return archive
    }

    @Test fun missingEntryAndEmptyTreeDoNotReplaceInstalledApp() {
        installOld()
        assertNull(AppInstaller.fromZip(apps, "demo", zip("notes.txt" to "notes")))
        assertNull(AppInstaller.install(apps, "demo") {})
        assertNull(AppInstaller.install(apps, "demo") { File(it, "main.py").createNewFile() })
        checkOld()
    }

    @Test fun interruptedTreeCopyLeavesAllOriginalFiles() {
        installOld()
        val failure = runCatching {
            AppInstaller.install(apps, "demo") {
                File(it, "main.py").writeText("part")
                throw IOException("simulated interrupted copy")
            }
        }.exceptionOrNull()
        assertTrue(failure is IOException)
        checkOld()
    }

    @Test fun rejectedEntryCannotReplaceExistingFiles() {
        installOld()
        val bad = zip("main.py" to "def broken(")
        val failure = runCatching {
            AppInstaller.fromZip(apps, "demo", bad) { throw IllegalArgumentException("SyntaxError") }
        }.exceptionOrNull()
        assertTrue(failure is IllegalArgumentException)
        checkOld()
    }

    @Test fun corruptedArchiveIsRejectedAsAUnit() {
        installOld()
        val broken = zip("main.py" to "new", "asset.bin" to "example")
        java.io.RandomAccessFile(broken, "rw").use { it.setLength(it.length() - 18) }
        assertTrue(runCatching { AppInstaller.fromZip(apps, "demo", broken) }.isFailure)
        checkOld()
    }

    @Test fun updatePreservesLocalStateReplacesCodeAndStripsOuterFolder() {
        installOld()
        File(app, "legacy.py").writeText("old")
        File(app, "local.onnx").writeText("local model")
        File(app, "captures").mkdir()
        File(app, "captures/data.csv").writeText("private")
        val file = zip("pkg/main.py" to "new", "pkg/settings.json" to "defaults",
            "pkg/commands.json" to "defaults", "pkg/models/y.onnx" to "model")
        assertEquals(app, AppInstaller.fromZip(apps, "demo", file))
        assertEquals("new", File(app, "main.py").readText())
        assertEquals("model", File(app, "models/y.onnx").readText())
        assertEquals("private", File(app, "captures/data.csv").readText())
        assertEquals("local settings", File(app, "settings.json").readText())
        assertEquals("local commands", File(app, "commands.json").readText())
        assertFalse(File(app, "legacy.py").exists())
        assertEquals("local model", File(app, "local.onnx").readText())
        assertEquals(listOf("demo"), apps.list()!!.toList())
    }

    @Test fun interruptedRenameRecoversOldAppAndCompletedRenameKeepsNewApp() {
        installOld()
        val backup = File(tmp.root, ".app-import/backup/demo")
        backup.parentFile!!.mkdirs()
        assertTrue(app.renameTo(backup))
        AppInstaller.recover(apps)
        checkOld()
        assertTrue(app.renameTo(backup))
        app.mkdir()
        File(app, "main.py").writeText("new")
        AppInstaller.recover(apps)
        assertEquals("new", File(app, "main.py").readText())
        assertTrue(AppInstaller.delete(apps,"demo"))
        AppInstaller.recover(apps)
        assertFalse(app.exists())
    }

    @Test fun firstInstallAllowsOtherPythonFileAndPrefersMain() {
        assertNotNull(AppInstaller.fromZip(apps, "demo", zip("other.py" to "pass")))
        assertEquals("other.py", AppInstaller.entryScript(app)?.name)
        assertNotNull(AppInstaller.fromZip(apps, "demo", zip("a.py" to "pass", "MAIN.py" to "pass")))
        assertEquals("MAIN.py", AppInstaller.entryScript(app)?.name)
    }

    @Test fun pickedUpdateMustMatchTheConfirmedNameAndCopiesKeepOriginalFiles() {
        installOld()
        fun choose(replace: String? = null, copy: Boolean = false) =
            AppInstaller.destination(apps, "demo", replace, copy)
        for (approved in listOf(null, "other")) {
            val err = runCatching { choose(approved) }.exceptionOrNull()
            assertTrue(err is AppInstaller.NameConflict)
            checkOld()
        }
        assertEquals("demo", choose("demo"))
        val copy = choose(copy = true)
        assertEquals("demo (2)", copy)
        val saved = AppInstaller.fromZip(apps, copy, zip("main.py" to "pass"))!!
        assertEquals("pass", File(saved, "main.py").readText())
        assertFalse(File(saved, "settings.json").exists())
        assertEquals("local settings", File(app, "settings.json").readText())
        assertEquals("print('old')", File(app, "main.py").readText())
        assertEquals("demo (3)", choose(copy = true))
    }

    @Test fun invalidDirectoryNamesCannotReplaceAppsRoot() {
        installOld()
        assertNull(AppInstaller.install(apps, ".") { fail("must not write") })
        assertNull(AppInstaller.install(apps, "..") { fail("must not write") })
        checkOld()
    }
}
