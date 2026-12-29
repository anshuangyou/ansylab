package com.ansylab.vision

import org.junit.After
import org.junit.Assert.*
import org.junit.Test

class WidgetStoreTest {
    private val store = WidgetStore

    @After fun clear() = store.clear()

    private fun add(parent: String, type: String): String {
        val id = if (store.isLayoutType(type)) store.newLayout(type) else store.newWidget(type)
        assertTrue(store.nodeAdd(parent, id, 0, -1, -1, 1, 1, ""))
        return id
    }

    @Test fun movingOffPageCancelsMotionAndPendingInput() {
        for (type in listOf("tabs", "stacked", "stack")) {
            val tabs = add("root", type)
            val page = add(tabs, "page")
            add(tabs, "page")
            val box = add(page, "vbox")
            val stick = add(box, "joystick1")
            val button = add(box, "button")
            val list = add(box, "list")
            val entry = add(box, "text_input")
            store.markClicked(button)
            store.markItemClicked(list)
            store.markSubmitted(entry)
            store.setJoystick(stick, .75f, 0f, false)
            assertEquals(.75f, store.joystickX(stick), 0f)
            val beforeSwitch = store.joystickEpoch(stick)
            store.setStackIndex(tabs, 1)
            assertTrue(store.joystickEpoch(stick) > beforeSwitch)
            assertEquals(0f, store.joystickX(stick), 0f)
            store.setJoystickLive(stick, .9f, .5f, false)
            store.markClicked(button)
            store.setStackIndex(tabs, 0)
            assertFalse(store.takeClick(button))
            assertFalse(store.takeItemClick(list))
            assertFalse(store.takeSubmit(entry))
            assertEquals(0f, store.joystickX(stick), 0f)
            store.markClicked(button)
            assertTrue(store.takeClick(button))
        }
    }

    @Test fun nestedGroupVisibilityAndDetachCancelInput() {
        val group = add("root", "groupbox")
        val layout = add(group, "hbox")
        val stick = add(layout, "joystick1")
        val button = add(layout, "button")
        store.setBoolProp(group, "checkable", true)
        store.setFlagLive(group, true)
        store.markClicked(button)
        store.setJoystick(stick, 1f, 1f, true)
        store.setFlag(group, false)
        store.markClicked(button)
        store.setFlag(group, true)
        assertFalse(store.takeClick(button))
        assertEquals(0f, store.joystickY(stick, true), 0f)
        store.markClicked(button)
        store.setVisible(group, false)
        store.setVisible(group, true)
        assertFalse(store.takeClick(button))
        store.setEnabled(group, false)
        store.markClicked(button)
        store.setEnabled(group, true)
        assertFalse(store.takeClick(button))
        store.markClicked(button)
        store.nodeRemove(group, layout)
        store.markClicked(button)
        store.nodeAdd(group, layout, 0, -1, -1, 1, 1, "")
        assertFalse(store.takeClick(button))
        store.markClicked(button)
        assertTrue(store.takeClick(button))
    }

    @Test fun keepSelectedPageOnInsertAndRemove() {
        val tabs = add("root", "tabs")
        val a = add(tabs, "page")
        val b = add(tabs, "page")
        store.setStackIndex(tabs, 1)
        val c = store.newWidget("page")
        store.nodeInsert(tabs, 0, c, 0, -1, -1, 1, 1, "")
        assertEquals(2, store.stackIndex(tabs))
        store.nodeRemove(tabs, a)
        assertEquals(1, store.stackIndex(tabs))
        store.removeNode(b)
        assertEquals(0, store.stackIndex(tabs))
        assertEquals(c, store.childrenOf(tabs).single().id)
    }
}
