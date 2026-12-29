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

    @Test fun pausedPlotRespectsNewTimeAndPointLimits() {
        val id = add("root", "plot")
        val m = store.find(id)!!
        for (i in 0..6) {
            m.plotData.addLast(floatArrayOf(i.toFloat()))
            m.plotTimes.addLast(i * 1000L)
        }
        store.setFloatProp(id, "plotWindow", 3.0)
        assertEquals(listOf(3f, 4f, 5f, 6f), store.plotSnapshot(id).map { it.first() })
        store.setIntProp(id, "plotPoints", 2)
        assertEquals(listOf(5f, 6f), store.plotSnapshot(id).map { it.first() })
    }

    @Test fun metersKeepFiniteBoundedSamplesAndAllowRepeats() {
        val id = add("root", "sparkline")
        store.setRange(id, -30.0, 50.0, 1.0)
        repeat(100) { store.setValueLive(id, it - 40.0) }
        store.setValueLive(id, Double.NaN)
        val values = store.sparklinePoints(id)
        assertEquals(60, values.size)
        assertEquals(0.0, values.first(), 0.0)
        assertEquals(50.0, values[58], 0.0)
        assertEquals(50.0, values[59], 0.0)
        store.clearPlot(id)
        assertTrue(store.sparklinePoints(id).isEmpty())
        assertEquals(50.0, store.value(id), 0.0)
        val gauge = add("root", "gauge")
        store.setRange(gauge, -20.0, 80.0, 1.0)
        store.setValueLive(gauge, -50.0)
        assertEquals(-20.0, store.value(gauge), 0.0)
        assertEquals(.25f, meterFraction(5.0, -20.0, 80.0), .00001f)
        assertEquals(0f, meterFraction(Double.NaN, -20.0, 80.0), .00001f)
        assertEquals(1f, meterFraction(500.0, -20.0, 80.0), .00001f)
    }

    @Test fun lateSubmitCannotOverwriteHiddenFieldAndLengthDoesNotSplitSurrogates() {
        val id = add("root", "text_field")
        store.setText(id, "中\uD83D\uDE00A")
        store.setIntProp(id, "maxLength", 2)
        assertEquals("中", store.textValue(id))
        store.submitText(id, "ABC")
        assertTrue(store.takeSubmit(id))
        assertEquals("AB", store.textValue(id))
        store.setVisible(id, false)
        store.submitText(id, "late")
        assertFalse(store.takeSubmit(id))
        assertEquals("AB", store.textValue(id))
    }

    @Test fun readOnlyClearsPendingConfirmAndRejectsLocalEdits() {
        for (type in listOf("text_input", "text_field")) {
            val id = add("root", type)
            store.setInputText(id, "ok")
            store.markSubmitted(id)
            store.setBoolProp(id, "readOnly", true)
            assertFalse(store.takeSubmit(id))
            store.setInputText(id, "ignored")
            store.submitText(id, "ignored")
            store.markSubmitted(id)
            assertEquals("ok", store.textValue(id))
            assertFalse(store.takeSubmit(id))
            store.setText(id, "script")
            assertEquals("script", store.textValue(id))
        }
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
