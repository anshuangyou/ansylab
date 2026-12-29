"""Run the bundled YOLO entry point with independent clocks, camera and UI counters."""
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


SCRIPT = Path(__file__).resolve().parents[2] / "main/assets/demo/yolo/main.py"
BACK = dict(id="0", facing="back", analysisFps={
    "640x480": [[15, 15], [30, 30], [60, 60], [90, 90], [120, 120]],
    "1280x720": [[30, 30], [30, 60]],
    "1920x1080": [[15, 30]],
    "960x540": [[60, 60]],
})
FRONT = dict(id="1", facing="front", analysisFps={"640x480": [[15, 30]]})
FAST = dict(id="2", facing="back", analysisFps={
    "640x480": [[10, 10], [15, 15], [24, 24], [30, 30]],
    "1280x720": [[30, 30], [60, 60]],
}, highSpeedFps={
    "1920x1080": [[120, 120], [30, 120]],
    "1280x720": [[240, 240], [30, 120], [120, 120]],
}, previewFps={
    "1920x1080": [[30, 60], [30, 30]],
    "1280x720": [[60, 60]],
})
FAST_640 = dict(FAST,
                highSpeedFps={**FAST["highSpeedFps"], "640x480": [[120, 120], [240, 240]]},
                previewFps={**FAST["previewFps"], "640x480": [[30, 60]]})
IR = dict(id="4", facing="external", analysisFps={"320x240": [[1, 2]]},
          highSpeedFps={}, previewFps={})


class Control:
    def __init__(self, label, items=(), index=0, **kwargs):
        self.label = label
        self.items = list(items)
        self.index = index
        self.visible = self.enabled = True
        self.clicked = False

    @property
    def value(self):
        return self.items[self.index]

    def currentIndex(self):
        return self.index

    def currentText(self):
        return self.value

    def setCurrentIndex(self, index):
        self.index = index

    def items_(self):
        return list(self.items)

    def set_items(self, items, index=0):
        self.items, self.index = list(items), index

    def setVisible(self, v):
        self.visible = bool(v)

    def setEnabled(self, v):
        self.enabled = bool(v)

    def setText(self, text):
        self.text = text


class Button:
    def __init__(self):
        self.visible = self.enabled = True
        self.clicked = False
        self.text = ""

    def setVisible(self, v):
        self.visible = bool(v)

    def setEnabled(self, v):
        self.enabled = bool(v)

    def setText(self, text):
        self.text = text


class Switch:
    def __init__(self, value):
        self.value = bool(value)
        self.enabled = True
        self.visible = True

    def isChecked(self):
        return self.value

    def setChecked(self, v):
        self.value = bool(v)

    def setEnabled(self, v):
        self.enabled = bool(v)

    def setVisible(self, v):
        self.visible = bool(v)


class Slider:
    def __init__(self, value):
        self._v = float(value)
        self.visible = self.enabled = True

    def setVisible(self, v):
        self.visible = bool(v)

    def setEnabled(self, v):
        self.enabled = bool(v)

    def value(self):
        return self._v

    def setValue(self, v):
        self._v = float(v)


class Stub:
    def __init__(self, *a, **k):
        pass

    def __getattr__(self, name):
        return lambda *a, **k: None


class YoloModesTest(unittest.TestCase):
    def setUp(self):
        self.api = a = Mock()
        self.combos = {}

        def combo(items=None, index=0, **kwargs):
            items = list(items or [])
            if items[:1] == ["实时检测"]:
                label = "运行模式"
            elif items[:1] == ["（全部）"]:
                label = "只看某个类别"
            elif items == ["系统默认"]:
                label = "相机帧率 (FPS)"
            elif items and str(items[0])[0].isdigit() and "x" in str(items[0]) and "." not in str(items[0]):
                label = "分辨率"
            else:
                label = "摄像头"
            self.combos[label] = item = Control(label, items, index)
            return item

        a.ComboBox.side_effect = combo
        self.frames = 0
        self.labels = [Mock(), Mock()]
        a.Label.side_effect = self.labels
        self.retry, self.reset = Button(), Button()
        a.PushButton.side_effect = [self.retry, self.reset]
        self.toggles = {}

        def switch(text="", checked=False, **kwargs):
            self.toggles[text] = item = Switch(checked)
            return item

        a.Switch.side_effect = switch
        a.Slider.side_effect = lambda *args, **kwargs: Slider(kwargs.get("value", 0.0))
        for name in ("VBoxLayout", "HBoxLayout", "FormLayout", "GridLayout", "GroupBox"):
            setattr(a, name, Stub)
        a.Horizontal = 0
        a.Vertical = 1
        a.root = Stub()
        self.display = disp = Mock()
        disp.visible = True
        disp.setVisible.side_effect = lambda v: setattr(disp, "visible", bool(v))
        a.display.return_value = disp
        a.VideoWidget.return_value = disp
        self.model = Mock(info="ep=QNN/HTP arch=V68")
        self.model.names = ["person"]
        self.model.detect.return_value = []
        a.YOLO.return_value = self.model
        self.opened, self.released, self.modes = [], [], []
        self.reject = set()
        a.Camera.list.return_value = [BACK, FRONT]
        a.Camera.side_effect = self.camera
        a.display.return_value.show.side_effect = self.shown
        self.iterations = 0
        def running():
            self.iterations += 1
            return self.iterations <= 18 and self.frames < 8
        a.running.side_effect = running
        spec = importlib.util.spec_from_file_location("demo_yolo", SCRIPT)
        self.demo = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"ansylab": a, "cv2": Mock()}):
            spec.loader.exec_module(self.demo)
        self.demo.time = Mock()
        self.demo.time.monotonic.side_effect = lambda: self.frames * 0.25
        self.demo.print = Mock()

    def camera(self, w, h, fps, camera_id):
        # The demo submits a target only. Simulate the mode chosen inside Camera.open.
        capture_mode = "analysis"
        if camera_id == "2" and fps > 30:
            capture_mode = "preview" if fps == 60 else "high_speed"
        self.opened.append((camera_id, w, h, fps))
        self.modes.append(capture_mode)
        c = Mock(current_id=camera_id, capture_mode=capture_mode, fps=fps, actual_fps=None)
        c.open.return_value = fps not in self.reject
        shape = (h, w, 3) if capture_mode == "analysis" else (640, 360, 3)
        c.read_into.return_value = SimpleNamespace(shape=shape)
        c.release.side_effect = lambda: self.released.append(fps)
        c.frame_counts.side_effect = lambda: (self.frames * 15, self.frames // 2)
        return c

    def shown(self, image):
        self.frames += 1

    def select(self, item, label="相机帧率 (FPS)"):
        control = self.combos[label]
        control.index = control.items.index(item)

    def choose_special_mode(self, item="120"):
        self.api.Camera.list.return_value = [FAST_640, IR]
        def change(frame):
            self.shown(frame)
            if self.frames == 1:
                self.select(item)
        self.api.display.return_value.show.side_effect = change

    def test_camera_switch_and_resolution_rebuild_the_available_rates(self):
        lens, size, rate = Control("lens", ["back", "front"]), Control("size", ["640x480"]), Control("rate")
        options = self.demo.CameraOptions([BACK, FRONT], lens, size, rate)
        self.assertEqual(("0", "640x480", 30), options.read())
        self.assertIn("960x540", size.items)
        self.assertEqual(["15", "30", "60", "90", "120", "系统默认"], rate.items)
        rate.index = rate.items.index("60")
        self.assertEqual(("0", "640x480", 60), options.read())
        size.index = 1
        self.assertEqual(("0", "1280x720", 60), options.read())
        self.assertEqual(["30", "60", "系统默认"], rate.items)
        lens.index = 1
        self.assertEqual(("1", "640x480", 30), options.read())
        self.assertEqual(["30", "系统默认"], rate.items)
        self.assertEqual({0: "系统默认"}, self.demo.camera_rates({}, "640x480"))

    def test_rates_are_per_size_and_never_switch_size(self):
        lens, size, rate = Control("lens", ["fast", "ir"]), Control("size", ["640x480"]), Control("rate")
        options = self.demo.CameraOptions([FAST, IR], lens, size, rate)
        self.assertEqual(("2", "640x480", 30), options.read())
        self.assertEqual(["10", "15", "24", "30", "系统默认"], rate.items)
        self.assertIn("1920x1080", size.items)
        self.assertIn("1280x720", options.tip)
        size.index = size.items.index("1280x720")
        self.assertEqual(("2", "1280x720", 30), options.read())
        self.assertEqual(["30", "60", "120", "240", "系统默认"], rate.items)
        rate.index = rate.items.index("240")
        self.assertEqual(("2", "1280x720", 240), options.read())
        self.assertEqual("1280x720", size.value)
        size.index = size.items.index("1920x1080")
        request = options.read()
        self.assertEqual(("2", "1920x1080", 60), request)
        self.assertEqual(["60", "120"], rate.items)
        self.assertIsNone(options.fallback(request))
        lens.index = 1
        self.assertEqual(("4", "320x240", 2), options.read())
        self.assertEqual(["2", "系统默认"], rate.items)
        self.assertIn("#2", options.tip)

    def test_high_speed_only_adds_target_60_and_displays_chosen_hardware(self):
        self.api.Camera.list.return_value = [
            dict(id="2", facing="back", highSpeedFps={"1920x1080": [[120, 120], [240, 240]]})]
        def create(*args, **kwargs):
            c = self.camera(*args, **kwargs)
            c.capture_mode, c.fps, c.actual_fps = "high_speed", 240, 59.8
            return c
        self.api.Camera.side_effect = create
        self.demo.main()
        self.assertEqual([("2", 1920, 1080, 60)], self.opened)
        self.assertEqual(["60", "120", "240"], self.combos["相机帧率 (FPS)"].items)
        self.assertEqual("1920x1080", self.combos["分辨率"].value)
        self.assertIn("高速取景 1920×1080（240 档）  目标 60 FPS", self.labels[1].setText.call_args.args[0])
        self.assertFalse(self.toggles["闪光灯"].enabled)

    def test_under_target_is_reported_without_replacing_requested_fps(self):
        self.choose_special_mode("60")
        def create(*args, **kwargs):
            c = self.camera(*args, **kwargs)
            if kwargs["fps"] == 60:
                c.capture_mode, c.fps, c.actual_fps = "high_speed", 120, 36.4
            return c
        self.api.Camera.side_effect = create
        self.demo.main()
        self.assertEqual([30, 60], self.released)
        self.assertIn("36.4 FPS，未达目标 60 FPS", self.labels[1].setText.call_args.args[0])
        self.assertEqual("60", self.combos["相机帧率 (FPS)"].value)

    def test_only_slow_lenses_do_not_advertise_invented_rates(self):
        self.api.Camera.list.return_value = [FRONT, IR]
        self.demo.main()
        self.assertEqual(["30", "系统默认"], self.combos["相机帧率 (FPS)"].items)
        self.assertIn("未提供高于 30 FPS", self.labels[1].setText.call_args.args[0])

    def test_analysis_only_lens_suggests_its_faster_resolution(self):
        lens = dict(id="3", facing="back", analysisFps=FAST["analysisFps"])
        self.api.Camera.list.return_value = [lens]
        self.demo.main()
        self.assertEqual([("3", 640, 480, 30)], self.opened)
        self.assertIn("切换到分辨率 1280x720 可选 60 FPS", self.labels[1].setText.call_args.args[0])

    def test_select_preview_high_speed_and_return_to_ordinary(self):
        self.api.Camera.list.return_value = [FAST_640]
        sessions = []
        def create(*args, **kwargs):
            c = self.camera(*args, **kwargs)
            sessions.append(c)
            return c
        self.api.Camera.side_effect = create
        def change(frame):
            self.shown(frame)
            torch = self.toggles["闪光灯"]
            self.assertEqual(self.frames in (1, 8), torch.enabled)
            if self.frames == 1:
                self.select("60")
            if self.frames == 2:
                self.assertIn("预览取景 640×480  目标 60 FPS", self.labels[1].setText.call_args.args[0])
                self.select("120")
            if self.frames == 3:
                torch.value = True  # 模拟切换前已发出的点击迟到。
            if self.frames == 7:
                detail = self.labels[1].setText.call_args.args[0]
                self.assertIn("高速取景 640×480  目标 120 FPS", detail)
                self.assertIn("实际帧 360×640", detail)
                self.assertIn("实测采集 60.0  推理 5.0  本机绘制 2.0 FPS", self.labels[0].setText.call_args.args[0])
                self.select("24")
        self.api.display.return_value.show.side_effect = change
        self.demo.main()
        self.assertEqual([("2", 640, 480, 30), ("2", 640, 480, 60),
                          ("2", 640, 480, 120), ("2", 640, 480, 24)], self.opened)
        self.assertEqual(["analysis", "preview", "high_speed", "analysis"], self.modes)
        self.assertEqual([30, 60, 120, 24], self.released)
        for c in sessions:
            c.set_torch.assert_not_called()
        self.demo.cv2.waitKey.assert_not_called()

    def test_fps_counters_are_independent_and_measured(self):
        cam = Mock()
        cam.frame_counts.side_effect = [(200, 70), (320, 97), (440, 97)]
        rates = self.demo.FrameRates(cam)
        for n in range(45):
            rates.detected(cam, (n + 1)/45)
        self.assertEqual(("120.0", "45.0", "27.0"), rates.text())
        rates.detected(cam, 3)
        self.assertEqual(("60.0", "0.5", "0.0"), rates.text())

    def test_controls_request_every_rate_and_release_each_camera(self):
        def change(frame):
            self.shown(frame)
            control = self.combos["相机帧率 (FPS)"]
            if self.frames <= 5:
                control.index = [4, 3, 2, 0, 5][self.frames - 1]
        self.api.display.return_value.show.side_effect = change
        self.demo.main()
        self.assertEqual([30, 120, 90, 60, 15, 0], [x[-1] for x in self.opened])
        self.assertEqual([30, 120, 90, 60, 15, 0], self.released)
        self.model.close.assert_called_once()
        self.assertEqual(8, self.model.detect.call_count)

    def test_open_failure_falls_back_once_and_updates_the_control(self):
        self.reject.add(30)
        self.demo.main()
        self.assertEqual([30, 0], [x[-1] for x in self.opened])
        self.assertEqual("系统默认", self.combos["相机帧率 (FPS)"].value)
        self.assertIn("回退", self.labels[1].setText.call_args.args[0])
        self.assertEqual(8, self.frames)

    def test_missing_camera_does_not_loop_attempts(self):
        self.reject.update([30, 0])
        self.demo.main()
        self.assertEqual([30, 0], [x[-1] for x in self.opened])
        self.assertTrue(self.retry.visible)
        self.model.detect.assert_not_called()

    def test_stalled_high_rate_falls_back_without_spinning(self):
        self.choose_special_mode()
        def open_cam(*args, **kwargs):
            c = self.camera(*args, **kwargs)
            if kwargs["fps"] == 120:
                c.read_into.return_value = None
            return c
        self.api.Camera.side_effect = open_cam
        self.demo.main()
        self.assertEqual([30, 120, 30], [x[-1] for x in self.opened])
        self.assertIn("没有新帧，回退到 30", self.labels[1].setText.call_args.args[0])
        self.assertEqual(8, self.frames)

    def test_high_speed_open_failure_restores_original_analysis_size(self):
        self.choose_special_mode()
        self.reject.add(120)
        self.demo.main()
        self.assertEqual([("2", 640, 480, 30), ("2", 640, 480, 120), ("2", 640, 480, 30)],
                         self.opened)
        self.assertEqual(["analysis", "high_speed", "analysis"], self.modes)
        self.assertEqual([30, 120, 30], self.released)
        self.assertEqual("30", self.combos["相机帧率 (FPS)"].value)
        self.assertTrue(self.toggles["闪光灯"].enabled)
        self.assertIn("打开失败，回退到 30", self.labels[1].setText.call_args.args[0])
        self.assertEqual(8, self.frames)

    def test_preview_read_error_falls_back_to_analysis(self):
        self.choose_special_mode("60")
        def create(*args, **kwargs):
            c = self.camera(*args, **kwargs)
            if c.capture_mode == "preview":
                c.read_into.side_effect = RuntimeError("stream closed")
            return c
        self.api.Camera.side_effect = create
        self.demo.main()
        self.assertEqual(["analysis", "preview", "analysis"], self.modes)
        self.assertEqual([30, 60, 30], self.released)
        self.assertIn("读帧失败，回退到 30", self.labels[1].setText.call_args.args[0])
        self.assertEqual(8, self.frames)

    def test_high_speed_stall_and_failed_fallback_stop_until_retry(self):
        self.choose_special_mode()
        def create(*args, **kwargs):
            c = self.camera(*args, **kwargs)
            if c.capture_mode == "high_speed":
                c.read_into.side_effect = [c.read_into.return_value, None, None]
                self.reject.add(30)
            return c
        self.api.Camera.side_effect = create
        self.demo.main()
        self.assertEqual(2, self.frames)
        self.assertEqual(["analysis", "high_speed", "analysis"], self.modes)
        self.assertEqual([30, 120, 30], self.released)
        self.assertTrue(self.retry.visible)
        self.assertIn("没有新帧，回退到 30", self.labels[1].setText.call_args.args[0])

    def test_high_speed_stall_resumes_normal_capture(self):
        self.choose_special_mode()
        def create(*args, **kwargs):
            c = self.camera(*args, **kwargs)
            if c.capture_mode == "high_speed":
                c.read_into.side_effect = [c.read_into.return_value, None, None]
            return c
        self.api.Camera.side_effect = create
        self.demo.main()
        self.assertEqual(8, self.frames)
        self.assertEqual(["analysis", "high_speed", "analysis"], self.modes)
        self.assertEqual(("2", 640, 480, 30), self.opened[-1])
        self.assertEqual([30, 120, 30], self.released)
        self.assertFalse(self.retry.visible)
        self.assertIn("没有新帧，回退到 30", self.labels[1].setText.call_args.args[0])

    def test_slow_high_speed_session_reports_measurements_without_reopening(self):
        self.choose_special_mode()
        self.demo.time.monotonic.side_effect = lambda: self.frames * 0.5
        def create(*args, **kwargs):
            c = self.camera(*args, **kwargs)
            c.frame_counts.side_effect = lambda: (self.frames * 6, self.frames // 2)
            return c
        self.api.Camera.side_effect = create
        self.demo.main()
        self.assertEqual(["analysis", "high_speed"], self.modes)
        self.assertEqual([30, 120], self.released)
        self.assertEqual(8, self.frames)
        self.assertIn("实测采集 12.0", self.labels[0].setText.call_args.args[0])
        self.assertIn("目标 120 FPS", self.labels[1].setText.call_args.args[0])
        self.assertIn("采集持续偏低，可降低目标帧率或分辨率", self.labels[1].setText.call_args.args[0])
        self.assertEqual("120", self.combos["相机帧率 (FPS)"].value)

    def test_low_capture_advice_requires_consecutive_windows_and_clears_on_recovery(self):
        cam = Mock()
        cam.frame_counts.side_effect = [(0, 0), (15, 1), (73, 2), (103, 3), (118, 4), (176, 5)]
        rates = self.demo.FrameRates(cam, target=120)
        for second, consecutive in enumerate((1, 0, 1, 2, 0), 1):
            self.assertTrue(rates.detected(cam, second))
            self.assertEqual(consecutive, rates.slow_windows)

    def test_high_speed_only_fails_without_opening_another_size(self):
        self.api.Camera.list.return_value = [dict(id="2", facing="back",
                                                 highSpeedFps={"1920x1080": [[120, 120]]})]
        self.reject.add(60)
        self.demo.main()
        self.assertEqual([("2", 1920, 1080, 60)], self.opened)
        self.assertTrue(self.retry.visible)
        self.assertEqual("1920x1080", self.combos["分辨率"].value)

    def test_low_capture_advice_ignores_ordinary_and_near_target_rates(self):
        for target in (0, 15, 30, 36):
            cam = Mock()
            cam.frame_counts.side_effect = [(0, 0), (29, 1), (58, 2)]
            rates = self.demo.FrameRates(cam, target)
            rates.detected(cam, 1.0)
            rates.detected(cam, 2.0)
            self.assertEqual(0, rates.slow_windows)

    def test_lens_change_during_failed_open_cancels_old_fallback(self):
        self.choose_special_mode()
        def cancelled():
            self.combos["摄像头"].index = 1
            return False
        def create(*args, **kwargs):
            c = self.camera(*args, **kwargs)
            if c.capture_mode == "high_speed":
                c.open.side_effect = cancelled
            return c
        self.api.Camera.side_effect = create
        self.demo.main()
        self.assertEqual([("2", 640, 480, 30), ("2", 640, 480, 120), ("4", 320, 240, 2)],
                         self.opened)
        self.assertEqual(["2", "系统默认"], self.combos["相机帧率 (FPS)"].items)
        self.assertIn("切换到 #2", self.labels[1].setText.call_args.args[0])
        self.assertEqual(8, self.frames)

    def test_manual_rate_change_during_timeout_wins_over_fallback(self):
        self.choose_special_mode()
        def create(*args, **kwargs):
            c = self.camera(*args, **kwargs)
            if c.capture_mode == "high_speed":
                def stalled(*args, **kwargs):
                    if c.read_into.call_count == 2:
                        self.select("15")
                    return None
                c.read_into.side_effect = stalled
            return c
        self.api.Camera.side_effect = create
        self.demo.main()
        self.assertEqual([30, 120, 15], self.released)
        self.assertEqual("15", self.combos["相机帧率 (FPS)"].value)
        self.assertNotIn("回退", self.labels[1].setText.call_args.args[0])

    def test_benchmark_selection_cancels_pending_high_speed_failure(self):
        self.choose_special_mode()
        def cancel():
            self.combos["运行模式"].index = 1
            return False
        def create(*args, **kwargs):
            c = self.camera(*args, **kwargs)
            if c.capture_mode == "high_speed":
                c.open.side_effect = cancel
            return c
        self.api.Camera.side_effect = create
        self.model.benchmark_npu.return_value = dict(fps=50, mean_ms=20, p50_ms=19, p95_ms=22)
        self.demo.main()
        self.assertEqual(["analysis", "high_speed"], self.modes)
        self.assertEqual([30, 120], self.released)
        self.assertFalse(self.api.display.return_value.visible)
        self.model.benchmark_npu.assert_called_once()

    def test_manual_retry_after_terminal_failure_reopens_only_last_selection(self):
        self.reject.update([30, 0])
        def retry(*args):
            self.assertTrue(self.retry.visible)
            self.reject.clear()
            self.retry.clicked = True
        self.api.sleep.side_effect = retry
        self.demo.main()
        self.assertEqual([30, 0, 0], self.released)
        self.assertFalse(self.retry.visible)
        self.assertEqual(8, self.frames)

    def test_ir_tolerates_long_gaps_without_discarding_session(self):
        self.api.Camera.list.return_value = [IR]
        def create(*args, **kwargs):
            c = self.camera(*args, **kwargs)
            c.read_into.side_effect = [None, None] + [c.read_into.return_value] * 8
            return c
        self.api.Camera.side_effect = create
        self.demo.main()
        self.assertEqual([("4", 320, 240, 2)], self.opened)
        self.assertEqual([2], self.released)
        self.assertEqual(8, self.frames)

    def test_cancel_during_open_releases_resource_and_skips_fallback(self):
        self.choose_special_mode()
        def create(*args, **kwargs):
            c = self.camera(*args, **kwargs)
            if c.capture_mode == "high_speed":
                c.open.side_effect = KeyboardInterrupt("stop requested")
            return c
        self.api.Camera.side_effect = create
        with self.assertRaises(KeyboardInterrupt):
            self.demo.main()
        self.assertEqual(["analysis", "high_speed"], self.modes)
        self.assertEqual([30, 120], self.released)
        self.model.close.assert_called_once()

    def test_switch_to_benchmark_releases_camera_and_can_reopen(self):
        def change(frame):
            self.shown(frame)
            if self.frames == 1:
                self.combos["运行模式"].index = 1
        def bench(frames, warmup, progress):
            self.assertEqual([30], self.released)
            self.assertFalse(self.api.display.return_value.visible)
            self.assertEqual((100, 5), (frames, warmup))
            self.assertTrue(progress(10, 100))
            return dict(fps=50, mean_ms=20, p50_ms=19, p95_ms=22)
        def leave(*args):
            self.assertIn("50.0 FPS", self.labels[0].setText.call_args.args[0])
            self.combos["运行模式"].index = 0
        self.model.benchmark_npu.side_effect = bench
        self.api.sleep.side_effect = leave
        self.api.display.return_value.show.side_effect = change
        self.demo.main()
        self.model.benchmark_npu.assert_called_once()
        self.assertEqual([30, 30], self.released)
        self.assertEqual(8, self.frames)

    def test_cpu_fallback_cannot_be_reported_as_npu(self):
        self.model.info = "ep=CPU"
        self.demo.benchmark(self.model, Control("mode"), *self.labels)
        self.model.benchmark_npu.assert_not_called()
        self.assertIn("不可用", self.labels[0].setText.call_args.args[0])

    def test_layout_failure_closes_model_before_camera_open(self):
        self.api.VideoWidget.side_effect = RuntimeError("layout unavailable")
        with self.assertRaisesRegex(RuntimeError, "layout unavailable"):
            self.demo.main()
        self.model.close.assert_called_once()
        self.api.Camera.assert_not_called()

    def test_benchmark_available_with_no_cameras(self):
        self.api.Camera.list.return_value = []
        def change(*args):
            self.assertFalse(self.combos["摄像头"].visible)
            self.assertFalse(self.toggles["闪光灯"].visible)
            self.assertFalse(self.display.visible)
            self.combos["运行模式"].index = 1
        self.api.sleep.side_effect = change
        self.model.benchmark_npu.return_value = dict(fps=50, mean_ms=20, p50_ms=19, p95_ms=22)
        self.demo.main()
        self.api.Camera.assert_not_called()
        self.api.display.return_value.show.assert_not_called()
        self.model.benchmark_npu.assert_called_once()


if __name__ == "__main__":
    unittest.main()
