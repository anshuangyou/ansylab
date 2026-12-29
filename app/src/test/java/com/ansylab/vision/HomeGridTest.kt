package com.ansylab.vision

import androidx.recyclerview.widget.ListUpdateCallback
import org.junit.Assert.*
import org.junit.Test
import java.io.File

class HomeGridTest {
    private fun tile(name: String, time: Long = 1, size: Long = 100): HomeTile {
        val dir = File(name)
        return HomeTile(AppEntry(name, dir, File(dir, "icon.png"), File(dir, "main.py")), time, size)
    }

    private class Changes : ListUpdateCallback {
        val changed = mutableListOf<Int>()
        var added = 0
        var removed = 0
        var moved = 0

        override fun onInserted(position: Int, count: Int) { added += count }
        override fun onRemoved(position: Int, count: Int) { removed += count }
        override fun onMoved(fromPosition: Int, toPosition: Int) { moved++ }
        override fun onChanged(position: Int, count: Int, payload: Any?) {
            changed.addAll(position until position + count)
        }
    }

    @Test fun unchangedGridDoesNotRebindAndOnlyReplacedIconIsUpdated() {
        val grid = HomeGrid()
        grid.replace(listOf(tile("a"), tile("b")))
        assertNull(grid.replace(listOf(tile("a"), tile("b"))))

        val revised = listOf(tile("a"), tile("b", time = 2))
        val updates = Changes()
        grid.replace(revised)!!.dispatchUpdatesTo(updates)
        assertEquals(listOf(1), updates.changed)
        assertEquals(0, updates.added + updates.removed + updates.moved)

        // Same path, size and file timestamp after a quick overwrite still need a new image.
        val imported = Changes()
        grid.replace(revised, imported = "a")!!.dispatchUpdatesTo(imported)
        assertEquals(listOf(0), imported.changed)
        assertEquals(0, imported.added + imported.removed + imported.moved)
    }

    @Test fun insertAndDeletePreserveOtherTilesAndHandleEmptyGrid() {
        val grid = HomeGrid()
        grid.replace(listOf(tile("a"), tile("b")))
        val updates = Changes()
        grid.replace(listOf(tile("b"), tile("c")))!!.dispatchUpdatesTo(updates)
        assertEquals(1, updates.added)
        assertEquals(1, updates.removed)
        assertTrue(updates.changed.isEmpty())
        assertEquals(listOf("b", "c"), grid.names())
        grid.replace(emptyList())
        assertEquals(0, grid.size)
    }

    @Test fun dragMovesBothDirectionsWithoutInvalidIndicesOrDuplicateMoves() {
        val grid = HomeGrid()
        val list = listOf(tile("a"), tile("b"), tile("c"))
        grid.replace(list)
        assertTrue(grid.move(0, 2))
        assertEquals(listOf("b", "c", "a"), grid.names())
        assertFalse(grid.move(-1, 1))
        assertFalse(grid.move(0, 3))
        assertFalse(grid.move(1, 1))
        assertTrue(grid.move(2, 0))
        assertNull(grid.replace(list))
    }

    @Test fun reloadArrivingDuringDragCannotUndoNewOrder() {
        val loads = HomeReload()
        val before = loads.request()!!
        loads.beginDrag()
        assertFalse(loads.accept(before))
        assertNull(loads.request())
        assertNull(loads.request())
        assertTrue(loads.finishDrag())
        val after = loads.request()!!
        assertFalse(loads.accept(before))
        assertTrue(loads.accept(after))
        assertFalse(loads.accept(after))
        loads.beginDrag()
        assertFalse(loads.finishDrag())
    }

    @Test fun onlyLatestReloadWinsIncludingLateResultsAfterDrag() {
        val loads = HomeReload()
        val first = loads.request()!!
        val newer = loads.request()!!
        assertFalse(loads.accept(first))
        loads.beginDrag()
        assertTrue(loads.finishDrag())
        assertFalse(loads.accept(newer))
        assertTrue(loads.accept(loads.request()!!))
    }

    @Test fun iconDecodeUsesPowerOfTwoSampleForLongestSide() {
        assertEquals(1, iconSampleSize(128, 128, 168))
        assertEquals(1, iconSampleSize(300, 300, 168))
        assertEquals(2, iconSampleSize(336, 336, 168))
        assertEquals(32, iconSampleSize(8192, 1, 168))
        assertEquals(32, iconSampleSize(1, 8192, 168))
    }
}
