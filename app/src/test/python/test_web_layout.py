"""Regression coverage for live web controls in nested AnsyLab layouts."""
import json
import shutil
import subprocess
import unittest

import test_widget_system as fixtures


class WebLayoutTest(unittest.TestCase):
    def setUp(self):
        fx = fixtures.WidgetSystemTest()
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        self.app, self.bridge, self.web = fx.app, fx.bridge, fx.web
        self.srv = self.web.WebServer(self.app._widget_registry, self.bridge)

    def test_inherited_state_and_hidden_pages(self):
        a = self.app
        tabs = a.TabWidget()
        a.root.addWidget(tabs)
        group = a.GroupBox("controls")
        group.setCheckable(True)
        group.setChecked(False)
        layout = a.VBoxLayout(group)
        btn = a.PushButton("test")
        layout.addWidget(btn)
        tabs.addTab(group, "a")
        tabs.addTab(a.Widget(), "b")

        def click():
            return self.srv.apply(btn.id, "click", 0)[0]

        self.assertFalse(click())
        self.assertTrue(self.srv.apply(group.id, "set_flag", True)[0])
        self.assertTrue(click())
        tabs.setCurrentIndex(1)
        self.assertFalse(click())
        tabs.setCurrentIndex(0)
        tabs.hide()
        self.assertFalse(click())
        tabs.show()
        tabs.disable()
        self.assertFalse(click())
        tabs.enable()
        self.assertTrue(click())

    def test_hiding_stack_releases_joystick_and_rejects_old_holds(self):
        self.bridge.widgetSetJoystick = self.bridge.widgetSetJoystickLocal
        a = self.app
        pages = a.StackedLayout()
        a.root.addLayout(pages)
        pad = a.Joystick()
        pages.addWidget(pad)
        pages.addWidget(a.Label("other"))

        def move(phase, seq):
            return self.srv.apply(pad.id, "set_joystick", [.5, .5],
                                  dict(client="web", seq=seq, phase=phase))[0]
        self.assertTrue(move("begin", 1))
        self.assertEqual(pad.value(), (.5, .5))
        pages.setCurrentIndex(1)
        self.assertFalse(move("hold", 2))
        self.assertEqual(pad.value(), (0., 0.))
        pages.setCurrentIndex(0)
        self.assertFalse(move("hold", 3))
        self.assertTrue(move("begin", 4))
        self.assertTrue(move("end", 5))

    def test_rapid_tab_round_trip_does_not_restore_held_axis(self):
        self.bridge.widgetSetJoystick = self.bridge.widgetSetJoystickLocal
        pad = self.app.Joystick(parent=self.app.root)
        self.bridge.widgetJoystickEpoch = lambda wid: 1

        def move(phase, seq):
            return self.srv.apply(pad.id, "set_joystick", [.2, .3],
                                  dict(client="web", seq=seq, phase=phase))[0]

        self.assertTrue(move("begin", 1))
        # Android switched away and back between two remote messages.
        self.bridge.widgetJoystickEpoch = lambda wid: 2
        self.assertFalse(move("hold", 2))
        self.assertTrue(move("begin", 3))

    def test_detached_page_rejects_input_until_reattached(self):
        a = self.app
        tabs = a.TabWidget(parent=a.root)
        page = a.Widget()
        field = a.LineEdit(parent=page)
        tabs.addTab(page, "page")
        tabs.removeTab(0)
        self.assertFalse(self.srv.apply(field.id, "set_text", "old")[0])
        tabs.addTab(page, "again")
        self.assertTrue(self.srv.apply(field.id, "set_text", "new")[0])

    def test_list_click_on_same_row_still_fires(self):
        choices = self.app.ListWidget(max_height=150)
        self.app.root.addWidget(choices)
        choices.addItems(["one", "two"])
        for _ in range(2):
            self.assertTrue(self.srv.apply(choices.id, "set_index", 1)[0])
            self.assertEqual(choices.currentRow(), 1)
            self.assertTrue(choices.itemClicked)
            self.assertFalse(choices.itemClicked)
        self.assertFalse(self.srv.apply(choices.id, "set_index", 2)[0])
        self.assertFalse(choices.itemClicked)

    def test_read_only_input_does_not_submit(self):
        for cls in (self.app.LineEdit, self.app.TextEdit, self.app.PlainTextEdit):
            field = cls()
            self.app.root.addWidget(field)
            field.setReadOnly(True)
            self.assertFalse(self.srv.apply(field.id, "set_text", "bad")[0])
            self.assertFalse(self.bridge.widgetSubmit(field.id))
            field.setReadOnly(False)
            self.assertTrue(self.srv.apply(field.id, "set_text", "ok")[0])
            self.assertTrue(self.bridge.widgetSubmit(field.id))

    @unittest.skipUnless(shutil.which("node"), "Node.js required for web rendering tests")
    def test_live_client_updates_without_rebuilding(self):
        a = self.app
        tabs = a.TabWidget()
        a.root.addWidget(tabs)
        group = a.GroupBox("controls")
        group.setCheckable(True)
        group.setChecked(True)
        box = a.VBoxLayout(group)
        box.setContentsMargins(1, 2, 3, 4)
        box.addWidget(a.Joystick())
        a.VideoWidget(parent=box)
        tabs.addTab(group, "a")
        tabs.addTab(a.Widget(), "b")
        states = [self.srv.widgets_json()["tree"]]
        tabs.setCurrentIndex(1)
        states.append(self.srv.widgets_json()["tree"])
        tabs.setCurrentIndex(0)
        group.setChecked(False)
        states.append(self.srv.widgets_json()["tree"])
        tabs.hide()
        states.append(self.srv.widgets_json()["tree"])

        # Execute the shipped browser functions, with only the DOM fields they touch.
        script = self.web.PAGE.split("<script>")[1].split("</script>")[0]
        code = script[script.index("function applyDisplay("):script.index("function rebuild(")]
        harness = r"""
const assert = require('node:assert/strict');
const states = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const visible = states.map(t => syncAvailability(t));
assert.deepEqual(visible, [true, false, true, false]);
assert.equal(padCss([1, 2, 3, 4]), '2px 3px 4px 1px');
let released = 0;
const joy = {root: {style: {}, setAttribute(){}, querySelectorAll(){return []}},
             dispose() {released++;}};
const enabled = states.map(t => {
  const group = t.children[0].node.children[0].node;
  const pad = group.children[0].node.children[0].node;
  assert.equal(pad.type, "Joystick");
  updateCommon(joy, pad);
  return !joy.disabled;
});
assert.deepEqual(enabled, [true, false, false, false]);
assert.equal(released, 1);
assert.equal(treeKey(states[0]), treeKey(states[1]));
"""
        proc = subprocess.run(["node", "-e", code + harness], input=json.dumps(states),
                              capture_output=True, encoding="utf8", timeout=10)
        self.assertEqual(proc.returncode, 0, proc.stderr)
