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

    def test_subclasses_have_native_widget_types_and_live_web_actions(self):
        a = self.app

        class Panel(a.Widget):
            pass

        class ActionButton(a.PushButton):
            pass

        class FineTuning(a.DoubleSpinBox):
            pass

        panel = Panel()
        layout = a.VBoxLayout(panel)
        button = ActionButton("Start", parent=layout)
        value = FineTuning(parent=layout, value=1.25)
        a.root.addWidget(panel)
        state = self.srv.widgets_json()["tree"]["children"][0]["node"]
        self.assertEqual(state["type"], "Widget")
        children = state["children"][0]["node"]["children"]
        self.assertEqual(children[0]["node"]["type"], "PushButton")
        self.assertEqual(children[0]["node"]["text"], "Start")
        self.assertEqual(children[1]["node"]["type"], "DoubleSpinBox")
        self.assertTrue(self.srv.apply(button.id, "click", 0)[0])
        self.assertTrue(button.clicked)
        self.assertTrue(self.srv.apply(value.id, "set_value", 2.5)[0])
        self.assertEqual(value.value(), 2.5)
        panel.disable()
        self.assertFalse(self.srv.apply(button.id, "click", 0)[0])

    def test_removing_video_subclass_clears_last_web_frame(self):
        class Monitor(self.app.VideoWidget):
            pass

        self.app._web = self.srv
        video = Monitor()
        self.assertEqual(self.web._describe(video, self.bridge)["type"], "VideoWidget")
        self.srv.bus._jpeg = b"previous frame"
        video.remove()
        self.assertIsNone(self.srv.bus._jpeg)
        self.assertIsNone(self.app._display_widget)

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

    def test_read_only_meters_share_native_ranges_and_history(self):
        a = self.app
        gauge = a.Gauge("温度", -20, 80, 12.34, "℃", 2, parent=a.root)
        line = a.Sparkline("压力", 0, 10, 5, "kPa", 1, parent=a.root)
        self.bridge.sparklinePoints = lambda wid: [1., 4., 5.] if wid == line.id else []
        first, second = [c["node"] for c in self.srv.widgets_json()["tree"]["children"]]
        self.assertEqual([first[k] for k in ("type", "label", "min", "max", "value", "unit", "decimals")],
                         ["Gauge", "温度", -20., 80., 12.34, "℃", 2])
        self.assertNotIn("points", first)
        self.assertEqual(second["points"], [1., 4., 5.])
        for widget in (gauge, line):
            self.assertFalse(self.srv.apply(widget.id, "set_value", 8)[0])
        self.assertEqual((gauge.value(), line.value()), (12.34, 5.))

    def test_downsampled_plots_keep_original_time_span(self):
        chart = self.app.Plot(points=200, parent=self.app.root)
        self.bridge.plotPush = lambda wid, pts: None
        for i in range(200):
            chart.push(i)
        n = self.srv.widgets_json()["tree"]["children"][0]["node"]
        self.assertEqual((n["count"], n["max"], len(n["points"])), (200, 200, 64))
        self.assertEqual((n["points"][0], n["points"][-1]), ([0.], [199.]))

    @unittest.skipUnless(shutil.which("node"), "Node.js required for web rendering tests")
    def test_meters_and_live_form_dom(self):
        # Run the shipped builders. Fake only the DOM and the form submission sink.
        script = self.web.PAGE.split("<script>")[1].split("</script>")[0]
        code = script[script.index("const nodes ="):script.index("let toastTimer")]
        code += script[script.index("function svgElement("):script.index("function rebuild(")]
        harness = r"""
const assert = require('node:assert/strict');
const element = tag => ({
  tag, style:{}, dataset:{}, attrs:{}, events:{}, children:[],
  classList:{toggle(){}, add(){}, remove(){}},
  setAttribute(k, v){this.attrs[k]=String(v);},
  removeAttribute(k){delete this.attrs[k];},
  addEventListener(k, cb){this.events[k]=cb;},
  appendChild(e){this.children.push(e);},
  querySelectorAll(){return [];},
});
const document = {createElement:element, createElementNS:(ns, tag)=>element(tag)};
const sent = [];
const send = (...args) => {sent.push(args); return Promise.resolve(true);};
const gauge = {type:'Gauge', id:'g', label:'温度', value:5, min:-10, max:20, decimals:2, unit:'℃'};
const g = renderNode(gauge);
const arc = g.children[1].children[1];
assert.equal(g.attrs['aria-valuetext'], '5.00 ℃');
assert.equal(arc.attrs['stroke-dasharray'], '50 100');
updateTree({...gauge, value:-10});
assert.equal(arc.style.display, 'none');
updateTree({...gauge, value:20, unit:'V', decimals:0});
assert.equal(arc.attrs['stroke-dasharray'], '100 100');
assert.equal(g.attrs['aria-valuetext'], '20 V');
const line = {...gauge, type:'Sparkline', id:'s', points:[-10,5,20]};
const spark = renderNode(line).children[1];
const path = spark.children[2];
assert.match(path.attrs.d, /M2.00 68.00 L120.00 36.00 L238.00 4.00/);
updateTree({...line, points:[5]});
assert.ok(!/NaN|Infinity/.test(path.attrs.d));
updateTree({...line, points:[]});
assert.equal(path.attrs.d, '');
assert.equal(spark.children[1].attrs.d, '');
const spin = {type:'DoubleSpinBox', id:'spin', value:0.5, decimals:2, visible:false};
const layout = {id:'form', kind:'layout', type:'form', children:[{title:'读数', node:spin}]};
const row = renderNode(layout).children[0];
assert.equal(row.style.display, 'none');
updateTree({...spin, visible:true, label:'速度', prefix:'v', suffix:'km/h'});
assert.equal(row.style.display, '');
const box = row.children[1];
assert.equal(box._title.textContent, '速度');
assert.equal(box.children[1].children[0].textContent, 'v');
assert.equal(box.children[1].children[1].value, '0.50');
assert.equal(box.children[1].children[2].textContent, 'km/h');
for (const type of ['LineEdit','TextEdit']) {
  const text = {type, id:type, text:'old'};
  const [input, confirm] = renderNode(text).children[1].children;
  input.value = 'new'; input.events.input();
  updateTree(text);
  confirm.events.click();
  assert.deepEqual(sent.at(-1), [type,'set_text','new']);
  updateTree({...text, readOnly:true});
  assert.equal(confirm.hidden, true);
  assert.equal(input.value, 'old');
}
"""
        proc = subprocess.run(["node", "-"], input=code + harness, capture_output=True,
                              encoding="utf8", timeout=10)
        self.assertEqual(proc.returncode, 0, proc.stderr)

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
