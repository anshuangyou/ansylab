"""PyQt 风格控件/布局/信号系统与磁力计接口的离线测试（仅需 Python 3）。"""
import importlib.util
import math
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

SOURCE = Path(__file__).resolve().parents[2] / "main/python"


class FakeBridge:
    """最小 Kotlin 侧模拟：维护节点树与控件属性，供 ansylab / ansylab_web 调用。"""

    def __init__(self):
        self.seq = 0
        self.nodes = {}          # id -> dict(type, kind, props, children)
        self.root = {"id": "root", "type": "vbox", "kind": "layout", "children": []}
        self.nodes["root"] = self.root
        self.rev = 0
        self.stopped = False
        self.gen = 1
        self.session = 1
        self.mag = {
            "running": False,
            "field": (10.0, 20.0, 30.0),
            "raw": (11.0, 21.0, 31.0),
            "bias": (1.0, 1.0, 1.0),
            "heading": 45.0,
            "inclination": 60.0,
            "accuracy": 3,
            "cal": None,
            "start_err": "",
            "available": "AK09918@100Hz",
        }

    # ---- tree ----
    def _new(self, kind, typ):
        self.seq += 1
        nid = ("w" if kind == "widget" else "l") + str(self.seq)
        self.nodes[nid] = {"id": nid, "kind": kind, "type": typ, "children": [],
                           "label": "", "text": "", "visible": True, "enabled": True,
                           "num": 0.0, "flag": False, "items": [], "index": (-1 if typ == "list" else 0),
                           "min": 0.0, "max": 1.0, "step": 0.01, "group": "",
                           "int": {"decimals": -1, "digits": 4, "orientation": 0,
                                   "align": 0, "maxHeight": 0},
                           "str": {"prefix": "", "suffix": "", "placeholder": "", "group": ""},
                           "bool": {},
                           "clicked": False, "submitted": False, "itemClicked": False}
        return nid

    def widgetNew(self, typ):
        return self._new("widget", typ)

    def layoutNew(self, typ):
        return self._new("layout", typ)

    def _node(self, nid):
        return self.nodes.get(nid)

    def _detach(self, nid):
        n = self.nodes.get(nid)
        if not n:
            return
        for p in self.nodes.values():
            p["children"] = [c for c in p.get("children", []) if c["id"] != nid]
        n["parent"] = None

    def nodeAdd(self, parent, child, stretch, row, col, rowSpan, colSpan, title):
        p, c = self._node(parent), self._node(child)
        if not p or not c:
            return False
        self._detach(child)
        p["children"].append({"id": child, "kind": c["kind"], "stretch": stretch,
                              "row": row, "col": col, "rowSpan": rowSpan,
                              "colSpan": colSpan, "title": title})
        c["parent"] = parent
        self.rev += 1
        return True

    def nodeInsert(self, parent, index, child, stretch, row, col, rowSpan, colSpan, title):
        p, c = self._node(parent), self._node(child)
        if not p or not c:
            return False
        self._detach(child)
        idx = max(0, min(index, len(p["children"])))
        p["children"].insert(idx, {"id": child, "kind": c["kind"], "stretch": stretch,
                                   "row": row, "col": col, "rowSpan": rowSpan,
                                   "colSpan": colSpan, "title": title})
        c["parent"] = parent
        self.rev += 1
        return True

    def nodeAddStretch(self, parent, stretch, row, col, rowSpan, colSpan):
        p = self._node(parent)
        if not p:
            return ""
        self.seq += 1
        sid = "s%d" % self.seq
        p["children"].append({"id": sid, "kind": "spacer", "stretch": stretch, "row": row,
                              "col": col, "rowSpan": rowSpan, "colSpan": colSpan, "title": ""})
        return sid

    def nodeRemove(self, parent, child):
        p = self._node(parent)
        if not p:
            return False
        n = len(p["children"])
        p["children"] = [c for c in p["children"] if c["id"] != child]
        return len(p["children"]) != n

    def widgetRemove(self, nid):
        self._detach(nid)
        self.nodes.pop(nid, None)

    def clearWidgets(self):
        self.nodes = {"root": self.root}
        self.root["children"] = []
        self.rev += 1

    def nodeSetStretch(self, parent, index, stretch):
        p = self._node(parent)
        if p and 0 <= index < len(p["children"]):
            p["children"][index]["stretch"] = stretch

    def nodeSetChildTitle(self, parent, index, title):
        p = self._node(parent)
        if p and 0 <= index < len(p["children"]):
            p["children"][index]["title"] = title

    def nodeSetIndex(self, nid, index):
        n = self._node(nid)
        if n:
            ch = n["children"]
            n["index"] = 0 if not ch else max(0, min(index, len(ch) - 1))

    def nodeIndex(self, nid):
        n = self._node(nid)
        return int(n.get("index", 0)) if n else 0

    def layoutSetSpacing(self, nid, dp):
        if self._node(nid):
            self._node(nid)["spacing"] = dp

    def layoutSetMargins(self, nid, l, t, r, b):
        if self._node(nid):
            self._node(nid)["margins"] = (l, t, r, b)

    def layoutSetStretch(self, nid, is_row, index, stretch):
        if self._node(nid):
            key = "rowStretch" if is_row else "colStretch"
            self._node(nid).setdefault(key, {})[str(index)] = stretch

    # ---- props ----
    def widgetSetInt(self, nid, key, value):
        if self._node(nid):
            self._node(nid)["int"][key] = value

    def widgetInt(self, nid, key):
        n = self._node(nid)
        return int(n["int"].get(key, 0)) if n else 0

    def widgetSetFloat(self, nid, key, value):
        if self._node(nid):
            self._node(nid)[key] = value

    def widgetSetStr(self, nid, key, value):
        n = self._node(nid)
        if n:
            n["str"][key] = value
            if key == "group":
                n["group"] = value

    def widgetStr(self, nid, key):
        n = self._node(nid)
        return str(n["str"].get(key, "")) if n else ""

    def widgetSetBool(self, nid, key, value):
        n = self._node(nid)
        if n:
            n["bool"][key] = bool(value)

    def widgetBoolProp(self, nid, key):
        n = self._node(nid)
        return bool(n["bool"].get(key, False)) if n else False

    def widgetSetRange(self, nid, lo, hi, step):
        n = self._node(nid)
        if n:
            n["min"], n["max"], n["step"] = lo, (hi if hi > lo else lo + 1e-6), step
            n["num"] = self._clamp(n, n["num"])

    def widgetRange(self, nid):
        n = self._node(nid)
        return "%s,%s,%s" % (n["min"], n["max"], n["step"]) if n else "0,1,0.01"

    def _clamp(self, n, v):
        if n["type"] in ("slider", "progress", "spinbox", "dial", "gauge", "sparkline"):
            return max(n["min"], min(n["max"], v))
        return v

    def widgetSetValue(self, nid, v):
        n = self._node(nid)
        if n:
            n["num"] = self._clamp(n, v)
            if n["type"] == "sparkline":
                n["samples"] = (n.get("samples", []) + [n["num"]])[-60:]
            self.rev += 1

    def widgetValue(self, nid):
        n = self._node(nid)
        return float(n["num"]) if n else 0.0

    def progressSet(self, nid, v, indeterminate, set_mode):
        n = self._node(nid)
        if n:
            n["num"] = self._clamp(n, v)
            if set_mode:
                n["indeterminate"] = bool(indeterminate)

    def progressValue(self, nid):
        return self.widgetValue(nid)

    def widgetIndeterminate(self, nid):
        return bool(self._node(nid).get("indeterminate", False)) if self._node(nid) else False

    def widgetSetFlag(self, nid, v):
        n = self._node(nid)
        if n:
            n["flag"] = bool(v)
            self.rev += 1

    def widgetBool(self, nid):
        n = self._node(nid)
        return bool(n["flag"]) if n else False

    def widgetRadioCheck(self, nid, checked):
        n = self._node(nid)
        if not n:
            return
        if checked:
            if n["group"]:
                for other in self.nodes.values():
                    if other.get("type") == "radio" and other is not n and other.get("group") == n["group"]:
                        other["flag"] = False
            n["flag"] = True
        else:
            n["flag"] = False
        self.rev += 1

    def widgetSetText(self, nid, text):
        n = self._node(nid)
        if n:
            n["text"] = text
            self.rev += 1

    def widgetText(self, nid):
        n = self._node(nid)
        return str(n["text"]) if n else ""

    def widgetSetLabel(self, nid, label):
        n = self._node(nid)
        if n:
            n["label"] = label
            self.rev += 1

    def widgetLabelOf(self, nid):
        n = self._node(nid)
        return str(n["label"]) if n else ""

    def widgetSetVisible(self, nid, v):
        n = self._node(nid)
        if n:
            n["visible"] = bool(v)
            self.rev += 1

    def widgetIsVisible(self, nid):
        n = self._node(nid)
        return bool(n["visible"]) if n else False

    def widgetSetEnabled(self, nid, v):
        n = self._node(nid)
        if n:
            n["enabled"] = bool(v)
            self.rev += 1

    def widgetIsEnabled(self, nid):
        n = self._node(nid)
        return bool(n["enabled"]) if n else False

    def widgetSetItems(self, nid, items, index):
        n = self._node(nid)
        if n:
            n["items"] = items.split("\n") if items else []
            if not n["items"]:
                n["index"] = -1 if n["type"] == "list" else 0
            elif n["type"] == "list":
                n["index"] = max(-1, min(index, len(n["items"]) - 1))
            else:
                n["index"] = max(0, min(index, len(n["items"]) - 1))

    def widgetItemsOf(self, nid):
        n = self._node(nid)
        return "\n".join(n["items"]) if n else ""

    def comboIndex(self, nid):
        n = self._node(nid)
        return int(n["index"]) if n else 0

    def comboText(self, nid):
        n = self._node(nid)
        if not n:
            return ""
        return n["items"][n["index"]] if 0 <= n["index"] < len(n["items"]) else ""

    def widgetSetIndex(self, nid, index):
        n = self._node(nid)
        if n:
            if not n["items"]:
                n["index"] = -1 if n["type"] == "list" else 0
            elif n["type"] == "list":
                n["index"] = max(-1, min(index, len(n["items"]) - 1))
            else:
                n["index"] = max(0, min(index, len(n["items"]) - 1))
            self.rev += 1

    def widgetIndex(self, nid):
        n = self._node(nid)
        return int(n["index"]) if n else 0

    def widgetClicked(self, nid):
        n = self._node(nid)
        if n and n.get("clicked"):
            n["clicked"] = False
            return True
        return False

    def widgetClick(self, nid):
        n = self._node(nid)
        if n:
            n["clicked"] = True
            if n["bool"].get("checkable"):
                n["flag"] = not n["flag"]

    def widgetSubmit(self, nid):
        n = self._node(nid)
        if n and n.get("submitted"):
            n["submitted"] = False
            return True
        return False

    def widgetSubmitText(self, nid, text):
        self.widgetSetText(nid, text)
        n = self._node(nid)
        if n:
            n["submitted"] = True

    def widgetItemClicked(self, nid):
        n = self._node(nid)
        if n and n.get("itemClicked"):
            n["itemClicked"] = False
            return True
        return False

    def widgetMarkItemClicked(self, nid):
        n = self._node(nid)
        if n:
            n["itemClicked"] = True

    def plotPush(self, nid, values):
        pass

    def plotPushMany(self, nid, values, stride):
        pass

    def plotClear(self, nid):
        self.nodes[nid]["samples"] = []

    def sparklinePoints(self, nid):
        return self.nodes[nid].get("samples", [])

    def imageSet(self, nid, data):
        pass

    def widgetRevision(self):
        return self.rev

    def joystickX(self, nid, second):
        n = self._node(nid)
        return float(n.get("jx", 0.0)) if n else 0.0

    def joystickY(self, nid, second):
        n = self._node(nid)
        return float(n.get("jy", 0.0)) if n else 0.0

    def widgetSetJoystickLocal(self, nid, x, y, second):
        n = self._node(nid)
        if n:
            n["jx"] = float(x)
            n["jy"] = float(y)

    def widgetSetTable(self, nid, rows, cols, header, cells_json):
        n = self._node(nid)
        if n:
            n["table"] = (rows, cols, header, cells_json)

    def shouldStop(self):
        return self.stopped

    def sessionGen(self):
        return self.gen

    def dataRoot(self):
        return tempfile.gettempdir()

    def externalFilesDir(self):
        return tempfile.gettempdir()

    def log(self, text):
        pass

    def scriptError(self, text):
        pass

    def webEnabled(self):
        return False

    # ---- magnetometer ----
    def magStart(self, rate):
        if self.mag["start_err"]:
            return self.mag["start_err"]
        self.mag["running"] = True
        return ""

    def magStop(self):
        self.mag["running"] = False

    def magRunning(self):
        return self.mag["running"]

    def magValue(self):
        return self.mag["field"]

    def magRaw(self):
        return self.mag["raw"]

    def magBias(self):
        return self.mag["bias"]

    def magHeading(self):
        return self.mag["heading"]

    def magInclination(self):
        return self.mag["inclination"]

    def magAccuracy(self):
        return self.mag["accuracy"]

    def magSetCalibration(self, ox, oy, oz, sx, sy, sz):
        self.mag["cal"] = (ox, oy, oz, sx, sy, sz)

    def magResetCalibration(self):
        self.mag["cal"] = None

    def magAvailable(self):
        return self.mag["available"]


class WidgetSystemTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pass

    def setUp(self):
        self.bridge = FakeBridge()
        java = types.ModuleType("java")
        java.jclass = lambda name: self.bridge
        modules = patch.dict(sys.modules, {"java": java, "cv2": Mock(), "numpy": Mock()})
        modules.start()
        self.addCleanup(modules.stop)
        for name in ("ansylab", "ansylab_web"):
            sys.modules.pop(name, None)
        spec = importlib.util.spec_from_file_location("ansylab", SOURCE / "ansylab.py")
        self.app = importlib.util.module_from_spec(spec)
        sys.modules["ansylab"] = self.app
        spec.loader.exec_module(self.app)
        spec2 = importlib.util.spec_from_file_location("ansylab_web", SOURCE / "ansylab_web.py")
        self.web = importlib.util.module_from_spec(spec2)
        sys.modules["ansylab_web"] = self.web
        spec2.loader.exec_module(self.web)
        self.app._bind_session(1)
        self.addCleanup(lambda: setattr(self.bridge, "stopped", True))

    def test_media_widgets_restore_visibility_without_replacing_content(self):
        image = self.app.ImageWidget()
        video = self.app.VideoWidget()
        self.assertIs(image.show(b"png"), image)
        for widget in (image, video):
            widget.hide()
            self.assertFalse(widget.isVisible())
            widget.show(None)
            self.assertFalse(widget.isVisible())
            widget.show()
            self.assertTrue(widget.isVisible())
        self.assertEqual(b"png", image.pixmap().to_png())
        with patch.object(self.app, "_present_frame") as present:
            video.show(b"frame")
            video.show()
            present.assert_called_once_with(b"frame")

    def test_meters_clamp_preserve_samples_and_sync_with_web(self):
        box = self.app.VBoxLayout()
        for cls in (self.app.Gauge, self.app.Sparkline):
            meter = cls("温度", -60, 70, -10.25, "°C", 2, parent=box)
            self.assertEqual((meter.unit(), meter.decimals(), meter.value()), ("°C", 2, -10.25))
            meter.setValue(80)
            self.assertEqual(meter.value(), 70)
            meter.setRange(-20, 50)
            self.assertEqual((meter.minimum(), meter.maximum(), meter.value()), (-20, 50, 50))
            meter.setDecimals(1)
            meter.setUnit("℃")
            for i in range(70):
                meter.setValue(i - 20)
            state = self.web._describe(meter, self.bridge)
            self.assertEqual((state["value"], state["unit"], state["decimals"]), (49, "℃", 1))
        self.assertEqual(state["points"], list(range(-10, 50)))
        meter.clear()
        self.assertEqual(meter.points(), [])
        self.assertEqual(meter.value(), 49)

    def test_meter_rejects_invalid_range_and_nonfinite_before_registration(self):
        count = len(self.bridge.nodes)
        for args in ({"maximum": 0}, {"value": math.nan}, {"minimum": -math.inf},
                     {"decimals": -1}, {"minimum": -1e308, "maximum": 1e308}):
            with self.assertRaises(ValueError):
                self.app.Gauge(**args)
        self.assertEqual(len(self.bridge.nodes), count)
        meter = self.app.Sparkline()
        with self.assertRaises(ValueError):
            meter.setValue(math.inf)
        self.assertEqual(meter.points(), [0.0])

    def test_plot_ignores_nonfinite_points_and_uses_same_point_limit(self):
        p = self.app.Plot(points=1)
        for v in (1, math.inf, 2, 3, math.nan):
            p.push(v)
        self.assertEqual(p.window_points(), [[2.0], [3.0]])
        self.assertEqual(self.bridge.widgetInt(p.id, "plotPoints"), 2)

    def test_plot_push_many_batches_points_and_validates_width(self):
        p = self.app.Plot(points=2)
        single = Mock()
        self.bridge.plotPushMany = single
        p.push_many([1, math.nan, 2])
        single.assert_called_once_with(p.id, [1.0, 2.0], 1)
        self.assertEqual(p.window_points(), [[1.0], [2.0]])

        multi = self.app.Plot(points=3, channels=2)
        pair = Mock()
        self.bridge.plotPushMany = pair
        multi.push_many([[1, 2], [math.nan, 0], [3, 4], [5, 6]])
        pair.assert_called_once_with(multi.id, [1.0, 2.0, 3.0, 4.0, 5.0, 6.0], 2)
        self.assertEqual(multi.window_points(), [[1.0, 2.0], [3.0, 4.0], [5.0, 6.0]])
        with self.assertRaises(ValueError):
            multi.push_many([[1, 2], [3]])

    def test_short_sleep_uses_remaining_time(self):
        clock = Mock()
        clock.monotonic.side_effect = [0, 0, .001, .005]
        with patch.object(self.app, "time", clock):
            self.app.sleep(.005)
        clock.sleep.assert_called_once_with(.004)

    # ---------------------------------------------------------- 布局
    def test_box_layout_builds_tree_and_stretch(self):
        box = self.app.VBoxLayout(spacing=4)
        row = self.app.HBoxLayout()
        label = self.app.Label("阈值")
        slider = self.app.Slider(self.app.Horizontal, minimum=0, maximum=10, value=3, step=1)
        row.addWidget(label)
        row.addWidget(slider, 1)
        box.addLayout(row)
        box.addStretch(1)
        self.app.root.addLayout(box, 1)

        root = self.bridge.root
        self.assertEqual(len(root["children"]), 1)
        self.assertEqual(root["children"][0]["stretch"], 1)
        box_node = self.bridge.nodes[box.id]
        self.assertEqual(box_node["type"], "vbox")
        self.assertEqual(box_node["spacing"], 4)
        self.assertEqual([c["id"] for c in box_node["children"]], [row.id, "s" + str(self.bridge.seq)])
        row_node = self.bridge.nodes[row.id]
        self.assertEqual([c["id"] for c in row_node["children"]], [label.id, slider.id])
        self.assertEqual(row_node["children"][1]["stretch"], 1)
        self.assertEqual(slider.value(), 3.0)
        slider.setValue(99)
        self.assertEqual(slider.value(), 10.0)  # 夹到最大值

    def test_grid_form_and_containers(self):
        grid = self.app.GridLayout()
        a, b = self.app.Label("a"), self.app.Label("b")
        grid.addWidget(a, 0, 0)
        grid.addWidget(b, 1, 1, 2, 1)
        grid.setColumnStretch(1, 2)
        node = self.bridge.nodes[grid.id]
        self.assertEqual((node["children"][1]["row"], node["children"][1]["col"],
                          node["children"][1]["rowSpan"], node["children"][1]["colSpan"]), (1, 1, 2, 1))
        self.assertEqual(node["colStretch"]["1"], 2)

        form = self.app.FormLayout()
        field = self.app.LineEdit("x")
        form.addRow("名称", field)
        form.addRow(self.app.Label("说明"), self.app.Slider())
        self.assertEqual(self.bridge.nodes[form.id]["children"][0]["title"], "名称")
        self.assertEqual(self.bridge.nodes[form.id]["children"][1]["title"], "说明")

        tabs = self.app.TabWidget()
        page = self.app.VBoxLayout()
        page.addWidget(self.app.Label("第一页"))
        page2 = self.app.VBoxLayout()
        page2.addWidget(self.app.Label("第二页"))
        i0 = tabs.addTab(page, "A")
        i1 = tabs.addTab(page2, "B")
        self.assertEqual((i0, i1, tabs.count()), (0, 1, 2))
        tabs.setCurrentIndex(1)
        self.assertEqual(tabs.currentIndex(), 1)
        tabs.setTabText(0, "甲")
        self.assertEqual(tabs.tabText(0), "甲")

        gb = self.app.GroupBox("参数")
        gl = self.app.VBoxLayout(gb)
        gl.addWidget(self.app.CheckBox("启用", checked=True))
        self.assertIs(gb.layout(), gl)

        scroll = self.app.ScrollArea(height=150)
        inner = self.app.VBoxLayout()
        inner.addWidget(self.app.Label("inside"))
        scroll.setWidget(inner)
        self.assertIs(scroll.widget(), inner)

        stack = self.app.StackedWidget()
        stack.addWidget(self.app.Widget())
        stack.addWidget(self.app.Widget())
        stack.setCurrentIndex(1)
        self.assertEqual(stack.currentIndex(), 1)

    def test_radio_buttons_are_exclusive_within_same_container(self):
        box = self.app.GroupBox("单选")
        col = self.app.VBoxLayout(box)
        r1, r2 = self.app.RadioButton("A"), self.app.RadioButton("B")
        col.addWidget(r1)
        col.addWidget(r2)
        self.assertEqual(r1._signal("toggled")._name, "toggled")
        self.assertEqual(self.bridge.nodes[r1.id]["group"], box.id)
        r2.setChecked(True)
        self.assertTrue(r2.isChecked())
        self.assertFalse(r1.isChecked())
        r1.setChecked(True)
        self.assertTrue(r1.isChecked())
        self.assertFalse(r2.isChecked())

    def test_radio_groups_follow_prebuilt_and_detached_layouts(self):
        a = self.app
        left, right = a.GroupBox("Left"), a.GroupBox("Right")
        a.root.addWidget(left)
        a.root.addWidget(right)
        rows = a.VBoxLayout()
        inner = a.HBoxLayout(rows)
        inner.addStretch()
        first = a.RadioButton("One", inner, checked=True)
        other_rows = a.VBoxLayout()
        second = a.RadioButton("Two", other_rows, checked=True)
        left.setLayout(rows)
        right.setLayout(other_rows)
        second.setChecked(True)
        self.assertTrue(first.isChecked() and second.isChecked())
        self.assertEqual(self.bridge.nodes[first.id]["group"], left.id)
        # The incoming checked option should win when both move into one group.
        other_rows.addLayout(inner)
        self.assertTrue(first.isChecked())
        self.assertFalse(second.isChecked())
        inner.removeWidget(first)
        second.setChecked(True)
        self.assertTrue(first.isChecked() and second.isChecked())
        rows.addWidget(first)
        self.assertEqual(self.bridge.nodes[first.id]["group"], left.id)

    def test_radio_defaults_and_explicit_groups_are_exclusive(self):
        a = self.app
        row = a.HBoxLayout()
        first = a.RadioButton("One", row, checked=True)
        second = a.RadioButton("Two", row, checked=True)
        self.assertFalse(first.isChecked())
        self.assertTrue(second.isChecked())
        first.setGroup("manual")
        first.setChecked(True)
        box = a.GroupBox("Page")
        box.setLayout(row)
        self.assertTrue(first.isChecked() and second.isChecked())
        self.assertEqual(self.bridge.nodes[first.id]["group"], "manual")
        first.setGroup("")
        self.assertTrue(first.isChecked())
        self.assertFalse(second.isChecked())
        self.assertEqual(self.bridge.nodes[first.id]["group"], box.id)

    # ---------------------------------------------------------- 信号
    def test_signals_connect_and_dispatch(self):
        received = []
        btn = self.app.PushButton("确定")
        btn.clicked.connect(lambda: received.append("click"))
        slider = self.app.Slider(minimum=0, maximum=100, value=10, step=1)
        slider.valueChanged.connect(lambda v: received.append(("slider", v)))
        check = self.app.CheckBox("开关")
        check.setChecked(False)
        check.toggled.connect(lambda on: received.append(("toggle", on)))
        combo = self.app.ComboBox(items=["一", "二", "三"])
        combo.currentIndexChanged.connect(lambda i: received.append(("combo", i)))
        line = self.app.LineEdit("")
        line.returnPressed.connect(lambda: received.append(("return", line.text())))
        listw = self.app.ListWidget()
        listw.addItems(["x", "y"])
        listw.currentRowChanged.connect(lambda row: received.append(("row", row)))

        self.bridge.widgetClick(btn.id)
        self.bridge.widgetSetValue(slider.id, 42.0)
        check.setChecked(True)
        combo.setCurrentIndex(2)
        self.bridge.widgetSubmitText(line.id, "hello")
        listw.setCurrentRow(1)
        self.app.process_events()
        self.assertCountEqual(received, ["click", ("slider", 42.0), ("toggle", True),
                                         ("combo", 2), ("return", "hello"), ("row", 1)])
        # 状态没变时不会重复触发
        received.clear()
        self.app.process_events()
        self.assertEqual(received, [])

    def test_poll_style_truthiness_and_exec_loop(self):
        btn = self.app.PushButton("点我")
        self.assertFalse(bool(btn.clicked))
        self.bridge.widgetClick(btn.id)
        self.assertTrue(bool(btn.clicked))
        self.assertFalse(bool(btn.clicked))

        slider = self.app.Slider(value=5)
        self.assertFalse(bool(slider.valueChanged))
        self.bridge.widgetSetValue(slider.id, 6)
        self.assertTrue(bool(slider.valueChanged))
        self.assertFalse(bool(slider.valueChanged))

        calls = []
        far = self.app.PushButton("far")
        far.clicked.connect(lambda: calls.append(1))
        self.bridge.widgetClick(far.id)
        # running() 会顺带派发已连接的信号
        self.assertTrue(self.app.running())
        self.assertEqual(calls, [1])

        calls = []
        stop_btn = self.app.PushButton("停止")
        stop_btn.clicked.connect(lambda: (calls.append(1), setattr(self.bridge, "stopped", True)))
        self.bridge.widgetClick(stop_btn.id)
        self.assertEqual(self.app.exec_(), 0)
        self.assertEqual(calls, [1])
        self.assertFalse(self.app.running())

    def test_stopped_session_does_not_dispatch_old_actions(self):
        btn = self.app.PushButton("run")
        seen = []
        btn.clicked.connect(lambda: seen.append(True))
        self.bridge.widgetClick(btn.id)
        self.bridge.stopped = True
        self.assertFalse(self.app.running())
        self.assertEqual(seen, [])
        btn.clicked.disconnect()
        self.assertNotIn(btn, self.app._poll_owners)

    def test_remove_and_clear(self):
        box = self.app.VBoxLayout()
        label = self.app.Label("x")
        box.addWidget(label)
        self.app.root.addLayout(box)
        label.remove()
        self.assertNotIn(label.id, self.bridge.nodes)
        self.assertEqual(self.bridge.nodes[box.id]["children"], [])
        self.app.clear_widgets()
        self.assertEqual(self.bridge.root["children"], [])

    # ---------------------------------------------------------- 网页 JSON
    def test_web_tree_json(self):
        box = self.app.VBoxLayout()
        box.addWidget(self.app.Label("状态"))
        box.addWidget(self.app.Slider(minimum=0, maximum=50, value=20, step=5))
        self.app.root.addLayout(box)
        srv = self.web.WebServer(registry=self.app._widget_registry, bridge=self.bridge)
        data = srv.widgets_json()
        self.assertIn("revision", data)
        tree = data["tree"]
        self.assertEqual((tree["kind"], tree["type"], tree["id"]), ("layout", "vbox", "root"))
        vbox = tree["children"][0]["node"]
        self.assertEqual(vbox["type"], "vbox")
        kinds = [c["node"]["type"] for c in vbox["children"]]
        self.assertEqual(kinds, ["Label", "Slider"])
        slider = vbox["children"][1]["node"]
        self.assertEqual((slider["min"], slider["max"], slider["step"], slider["value"]),
                         (0.0, 50.0, 5.0, 20.0))
        srv.stop()

    # ---------------------------------------------------------- 磁力计
    def test_widget_parent_and_failed_reparent_keep_tree_consistent(self):
        a = self.app
        page = a.Widget(parent=a.root)
        first = a.Label("one", parent=page)
        second = a.Label("two", parent=page)
        self.assertIs(page.parent, a.root)
        self.assertEqual([c["node"] for c in page.children], [first, second])
        self.assertEqual(self.bridge.nodes[second.id]["parent"], page.id)
        gone = a.VBoxLayout()
        gone.remove()
        self.assertFalse(first._attach_to(gone))
        self.assertIs(first.parent, page)
        self.assertEqual([c["node"] for c in page.children], [first, second])
        self.assertEqual(self.bridge.nodes[first.id]["parent"], page.id)

    def test_detached_pages_can_be_reused_with_children_and_signals(self):
        a = self.app
        for container in (a.TabWidget(), a.StackedWidget()):
            page = a.Widget()
            button = a.PushButton("test", parent=page)
            seen = []
            button.clicked.connect(lambda: seen.append(1))
            if isinstance(container, a.TabWidget):
                container.addTab(page, "tab")
                container.removeTab(0)
                container.addTab(page, "again")
            else:
                container.addWidget(page)
                container.removeWidget(page)
                container.addWidget(page)
            self.assertIs(page.children[0]["node"], button)
            self.assertIn(button, a._widget_registry)
            self.bridge.nodes[button.id]["clicked"] = True
            a.process_events()
            self.assertEqual(seen, [1])

    def test_magnetometer_snapshot_and_unusable_calibration(self):
        mag = self.app.Magnetometer()
        with patch.object(self.bridge, "magValue", side_effect=[(3,4,0), (7,8,9)]) as sample:
            data = mag.read()
            self.assertEqual(data["field"], (3,4,0))
            self.assertEqual(data["strength"], 5.0)
            sample.assert_called_once()
        for bad in (math.nan, math.inf, -math.inf):
            with self.assertRaises(ValueError):
                mag.compute_calibration([(1,2,3), (2,bad,6)])
            with self.assertRaises(ValueError):
                mag.set_calibration((0,0,bad))
            with self.assertRaises(ValueError):
                mag.set_calibration(scale=(bad,1,1))
        with self.assertRaises(ValueError):
            mag.compute_calibration([(1,2,3), (2,3,3)])
        self.assertIsNone(self.bridge.mag["cal"])

    def test_magnetometer_interface(self):
        mag = self.app.Magnetometer()
        self.assertEqual(mag.start(rate_hz=50), "")
        self.assertTrue(mag.running)
        self.assertEqual(mag.field, (10.0, 20.0, 30.0))
        self.assertAlmostEqual(mag.strength, math.sqrt(10.0 ** 2 + 20.0 ** 2 + 30.0 ** 2))
        self.assertEqual(mag.raw, (11.0, 21.0, 31.0))
        self.assertEqual(mag.bias, (1.0, 1.0, 1.0))
        self.assertEqual(mag.heading, 45.0)
        self.assertEqual(mag.azimuth, 45.0)
        self.assertEqual(mag.inclination, 60.0)
        self.assertEqual(mag.accuracy, 3)
        snap = mag.read()
        self.assertEqual(snap["field"], (10.0, 20.0, 30.0))
        mag.set_calibration((1.0, 2.0, 3.0), (1.1, 1.0, 0.9))
        self.assertEqual(self.bridge.mag["cal"], (1.0, 2.0, 3.0, 1.1, 1.0, 0.9))
        mag.reset_calibration()
        self.assertIsNone(self.bridge.mag["cal"])
        mag.close()
        self.assertFalse(mag.running)
        self.assertEqual(self.app.magnetometer_available(), "AK09918@100Hz")

        # 采样失败：返回错误且不处于运行状态
        self.bridge.mag["start_err"] = "本机没有磁力计"
        self.assertEqual(self.app.magnetometer().start(), "本机没有磁力计")

        # 校准计算：椭圆圆心即硬铁偏移，各轴半径归一化
        samples = [(10, 0, 0), (-10, 0, 0), (0, 5, 0), (0, -5, 0), (0, 0, 20), (0, 0, -20)]
        offset, scale = self.app.Magnetometer.compute_calibration(samples)
        self.assertEqual(offset, (0.0, 0.0, 0.0))
        avg = (10.0 + 5.0 + 20.0) / 3.0
        self.assertAlmostEqual(scale[0], avg / 10.0)
        self.assertAlmostEqual(scale[1], avg / 5.0)
        self.assertAlmostEqual(scale[2], avg / 20.0)

    # ---------------------------------------------------------- 旧 API 兼容 / 新功能
    def test_old_factory_compat_layer(self):
        a = self.app
        info = a.label("就绪", region="main")
        info.set("运行中")
        self.assertEqual(info.text, "运行中")
        s = a.slider("阈值", 0, 1, 0.01, 0.5, region="main")
        self.assertAlmostEqual(s.value, 0.5)
        s.value = 0.8
        self.assertAlmostEqual(s.value, 0.8)
        btn = a.button("重置")
        self.bridge.widgetClick(btn.id)
        self.assertTrue(btn.clicked)
        self.assertFalse(btn.clicked)
        tg = a.toggle("开关", True)
        self.assertTrue(tg.value)
        tg.value = False
        self.assertFalse(tg.value)
        cb = a.checkbox("勾选", True)
        self.assertTrue(cb.value)
        tf = a.text_field("名字", "abc")
        self.assertEqual(tf.value, "abc")
        tf.set_text("xyz")
        self.assertEqual(tf.value, "xyz")
        ti = a.text_input("备注", "hi")
        self.assertEqual(ti.value, "hi")
        ti.set_text("yo")
        self.assertEqual(ti.value, "yo")
        to = a.text_output("a")
        to.append("b")
        self.assertEqual(to.text, "a\nb")
        cbx = a.combo_box("模式", ["x", "y", "z"], 1)
        self.assertEqual((cbx.index, cbx.value), (1, "y"))
        cbx.index = 2
        self.assertEqual(cbx.value, "z")
        cbx.set_items(["p", "q"])
        self.assertEqual(cbx.items, ["p", "q"])
        rg = a.radio_group("单选", ["甲", "乙", "丙"], 0)
        self.assertEqual((rg.index, rg.value), (0, "甲"))
        rg.index = 2
        self.assertEqual(rg.value, "丙")
        pb = a.progress_bar("进度", 10, 100)
        self.assertEqual(pb.value, 10)
        pb.set(50)
        self.assertEqual(pb.value, 50)
        j = a.joystick("方向")
        j.set(0.5, -0.25)
        self.assertEqual(j.value, (0.5, -0.25))
        dj = a.double_joystick("双")
        dj.set_left(0.25, 0.5)
        dj.set_right(-0.5, 0.0)
        self.assertEqual(dj.left, (0.25, 0.5))
        self.assertEqual(dj.right, (-0.5, 0.0))
        img = a.image("图", height=100)
        img.show(b"\x89PNG")
        self.assertEqual(img._w.pixmap().to_png(), b"\x89PNG")
        p = a.plot("曲线", points=10, channels=2)
        p.push(1, 2)
        self.assertEqual(p.window_points(), [[1.0, 2.0]])
        v = a.display(region="main")
        v.show(None)
        self.assertIs(v, a.VideoWidget())
        a.divider()
        h = a.header("标题")
        h.set("新标题")
        self.assertEqual(h.text, "新标题")
        self.assertFalse(hasattr(a, "DualJoystick"))

    def test_new_widget_features(self):
        a = self.app
        lbl = a.Label("x")
        lbl.setPixmap(b"\x89PNG")
        self.assertTrue(lbl.pixmap().to_png())
        lbl.clear()
        self.assertIsNone(lbl.pixmap())
        lbl.setToolTip("提示")
        self.assertEqual(lbl.toolTip(), "提示")
        lbl.setFixedSize(10, 20)
        self.assertEqual(self.bridge.widgetInt(lbl.id, "minWidth"), 10)
        self.assertEqual(self.bridge.widgetInt(lbl.id, "minHeight"), 20)

        b = a.PushButton("静音")
        b.setCheckable(True)
        self.assertTrue(b.isCheckable())
        self.bridge.widgetClick(b.id)
        self.assertTrue(b.isChecked())
        b.click()
        self.assertFalse(b.isChecked())
        b.setChecked(True)
        b.toggle()
        self.assertFalse(b.isChecked())

        sl = a.Slider(a.Horizontal)
        sl.setInvertedAppearance(True)
        self.assertTrue(sl.invertedAppearance())
        sp = a.SpinBox()
        sp.setWrapping(1)
        sp.setPrefix("$")
        self.assertEqual((sp.wrapping(), sp.prefix()), (True, "$"))
        d = a.Dial()
        d.setNotchesVisible(True)
        d.setWrapping(True)
        self.assertTrue(d.notchesVisible())
        self.assertTrue(d.wrapping())
        le = a.LineEdit()
        le.setMaxLength(5)
        le.setEchoMode(a.LineEdit.Password)
        le.setReadOnly(True)
        self.assertEqual((le.maxLength(), le.echoMode(), le.isReadOnly()), (5, 2, True))
        te = a.TextEdit()
        te.setReadOnly(True)
        self.assertTrue(te.isReadOnly())
        pgb = a.ProgressBar()
        pgb.setFormat("%p%")
        pgb.setTextVisible(False)
        self.assertEqual(pgb.format(), "%p%")
        self.assertFalse(pgb.isTextVisible())
        lcd = a.LCDNumber()
        lcd.setHexMode()
        self.assertEqual(lcd.mode(), 16)
        cb = a.LineEdit  # noqa
        combo = a.ComboBox(items=["a", "b", "c"], index=1)
        combo.insertItems(1, ["x", "y"])
        self.assertEqual(combo.items(), ["a", "x", "y", "b", "c"])
        combo.setItemText(0, "A")
        self.assertEqual(combo.itemText(0), "A")
        combo.removeItem(1)
        self.assertEqual(combo.findText("b"), 2)
        lw = a.ListWidget()
        self.assertEqual(lw.currentRow(), -1)
        lw.addItems(["r1", "r2"])
        lw.insertItem(1, "mid")
        self.assertEqual(lw.items(), ["r1", "mid", "r2"])
        self.assertEqual(lw.takeItem(1), "mid")
        self.assertEqual(lw.count(), 2)
        # 未选中（-1）时插入条目不应擅自选中第 0 行
        lw.setCurrentRow(-1)
        lw.insertItem(0, "head")
        self.assertEqual(lw.currentRow(), -1)
        lw.clear()
        self.assertEqual(lw.currentRow(), -1)
        tb = a.TableWidget(1, 1)
        tb.setHorizontalHeaderLabels(["h"])
        tb.insertRow(1)
        tb.insertColumn(1)
        tb.setItem(0, 0, "v")
        self.assertEqual((tb.rowCount(), tb.columnCount(), tb.item(0, 0)), (2, 2, "v"))
        self.assertEqual(tb.takeItem(0, 0), "v")
        tb.removeRow(1)
        tb.removeColumn(1)
        self.assertEqual((tb.rowCount(), tb.columnCount()), (1, 1))
        gb = a.GroupBox("组")
        gb.setCheckable(True)
        gb.setChecked(False)
        self.assertTrue(gb.isCheckable())
        self.assertFalse(gb.isChecked())
        tw = a.TabWidget()
        pg1 = a.Widget()
        a.VBoxLayout(pg1)
        tw.addTab(pg1, "t1")
        pg2 = a.Widget()
        a.VBoxLayout(pg2)
        tw.addTab(pg2, "t2")
        self.assertEqual(tw.indexOf(pg2), 1)
        tw.removeTab(0)
        self.assertEqual((tw.count(), tw.tabText(0)), (1, "t2"))
        sw = a.StackedWidget()
        w1 = a.Widget()
        a.VBoxLayout(w1)
        sw.addWidget(w1)
        w2 = a.Widget()
        a.VBoxLayout(w2)
        sw.insertWidget(0, w2)
        self.assertEqual(sw.indexOf(w2), 0)
        sw.setCurrentWidget(w2)
        self.assertIs(sw.currentWidget(), w2)
        sw.removeWidget(w2)
        self.assertEqual(sw.count(), 1)
        split = a.Splitter()
        c1, c2 = a.Label("a"), a.Label("b")
        split.addWidget(c1)
        split.insertWidget(0, c2)
        split.setStretchFactor(0, 2)
        self.assertEqual((split.indexOf(c2), split.widget(0)), (0, c2))
        pl = a.Plot(points=5)
        pl.setPoints(10)
        pl.setYRange(-1, 1)
        pl.setWindow(2.0)
        self.assertEqual(pl.points(), 10)


if __name__ == "__main__":
    unittest.main()
