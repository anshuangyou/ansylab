"""Exercise the sensor demo against the real Python widgets and a simulated Android bridge."""

import importlib.util
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from test_widget_system import FakeBridge, SOURCE


class SensorDemoTest(unittest.TestCase):
    def setUp(self):
        self.bridge = b = FakeBridge()
        self.clock = 0.0
        self.samples = {
            "accel": (3, 4, 0), "gyro": (2, 0, 0), "euler": (-60, 10, 20),
        }
        b.imuAvailable = lambda: "accel=Accelerometer@200Hz\ngyro=Gyroscope@100Hz\ngame=Game@50Hz"
        b.imuStart = Mock(return_value="")
        b.imuStop = Mock()
        b.imuSample = Mock(return_value=(3, 4, 0, 2, 0, 0, -60, 10, 20))
        b.imuValue = lambda key: self.samples.get(key, ())
        b.imuEuler = lambda: self.samples["euler"]
        b.plotPush = Mock()
        b.plotClear = Mock()
        b.magStart = Mock(wraps=b.magStart)
        b.magStop = Mock(wraps=b.magStop)
        java = types.SimpleNamespace(jclass=lambda name: b)
        modules = patch.dict(sys.modules, {"java": java, "cv2": Mock(), "numpy": Mock()})
        modules.start()
        self.addCleanup(modules.stop)
        spec = importlib.util.spec_from_file_location("ansylab", SOURCE / "ansylab.py")
        self.api = importlib.util.module_from_spec(spec)
        sys.modules["ansylab"] = self.api
        spec.loader.exec_module(self.api)
        self.api._bind_session(1)
        spec = importlib.util.spec_from_file_location("sensor_demo", SOURCE.parent / "assets/demo/sensor/main.py")
        self.demo = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.demo)
        self.demo.time = types.SimpleNamespace(monotonic=lambda: self.clock)
        self.api.sleep = self.sleep

    def sleep(self, seconds):
        self.assertGreater(seconds, 0)
        self.clock += seconds

    def nodes(self, kind):
        return [node for node in self.bridge.nodes.values() if node["type"] == kind]

    def labels(self):
        return "\n".join(n["text"] for n in self.nodes("label"))

    def click(self, text):
        self.bridge.widgetClick(next(n["id"] for n in self.nodes("button") if text in n["text"]))

    def simulate(self, duration, events=()):
        events = list(events)

        def running():
            while events and self.clock >= events[0][0]:
                events.pop(0)[1]()
            return self.clock < duration

        self.api.running = running
        self.demo.main()
        self.assertFalse(events)

    def tab(self, index):
        self.bridge.nodeSetIndex(self.nodes("tabs")[0]["id"], index)

    def set_rate(self, index):
        self.bridge.widgetSetIndex(self.nodes("combo")[0]["id"], index)

    def toggle(self, checked):
        self.bridge.widgetSetFlag(self.nodes("toggle")[0]["id"], checked)

    def test_tabs_maintain_all_plot_histories_and_refresh_only_current_gauge(self):
        self.simulate(.38, [(.15, lambda: self.tab(2))])
        tabs = self.nodes("tabs")[0]
        self.assertEqual(["加速度", "陀螺仪", "姿态", "磁力计"], [item["title"] for item in tabs["children"]])
        self.assertEqual([5, 0, -60, 0], [g["num"] for g in self.nodes("gauge")])
        self.assertIn("俯仰 10.0°", self.labels())
        self.assertTrue(all(p["visible"] for p in self.nodes("plot")))
        self.assertEqual(self.bridge.plotPush.call_count, self.bridge.imuSample.call_count * 4)
        self.bridge.imuStart.assert_called_once_with("accel,gyro,game", 50)
        self.bridge.magStart.assert_called_once_with(50)
        self.bridge.imuStop.assert_called_once_with()
        self.bridge.magStop.assert_called_once_with()

    def test_no_sensors_no_fake_zero_values_or_subscription(self):
        self.bridge.imuAvailable = lambda: ""
        self.bridge.mag["available"] = ""
        self.simulate(.4)
        self.assertIn("没有可用通道", self.labels())
        self.assertIn("本机没有磁力计", self.labels())
        self.assertFalse(any(n["visible"] for n in self.nodes("gauge") + self.nodes("plot")))
        self.bridge.imuStart.assert_not_called()
        self.bridge.magStart.assert_not_called()
        self.bridge.plotPush.assert_not_called()

    def test_magnetometer_only_auto_selects_it_and_handles_missing_heading(self):
        self.bridge.imuAvailable = lambda: ""
        self.bridge.mag.update(field=(0, 0, 134), heading=float("nan"))
        self.simulate(.3)
        self.assertEqual(3, self.nodes("tabs")[0]["index"])
        self.assertIn("暂无倾斜补偿数据", self.labels())
        self.assertNotIn("nan", self.labels())
        gauge = self.nodes("gauge")[3]
        self.assertEqual(134, gauge["num"])
        self.assertGreaterEqual(gauge["max"], 134)
        self.bridge.imuStart.assert_not_called()

    def test_partial_imu_with_rotation_fallback_and_failed_magnetometer(self):
        self.bridge.imuAvailable = lambda: "gyro=Gyro@100Hz\nrotation=Vector@100Hz"
        self.bridge.mag["start_err"] = "磁力计注册失败"
        self.simulate(.2)
        self.bridge.imuStart.assert_called_once_with("gyro,rotation", 50)
        self.assertEqual(1, self.nodes("tabs")[0]["index"])
        self.assertEqual(2.0, self.nodes("gauge")[1]["num"])
        self.assertIn("磁力计注册失败", self.labels())
        self.bridge.imuSample.assert_not_called()
        self.assertEqual([False, True, True, False], [n["visible"] for n in self.nodes("plot")])

    def test_missing_channel_at_registration_keeps_working_imu_channels(self):
        self.bridge.imuStart.side_effect = lambda kinds, rate: "game 注册失败" if "game" in kinds else ""
        self.simulate(.3)
        self.assertIn("game 注册失败", self.labels())
        self.assertEqual(("accel,gyro", 50), self.bridge.imuStart.call_args.args)
        self.assertEqual([True, True, False, True], [n["visible"] for n in self.nodes("plot")])

    def test_missing_first_sample_times_out_per_channel_only(self):
        self.bridge.imuSample.return_value = ()
        self.samples.update(gyro=(), accel=(float("nan"), 0, 0))
        self.simulate(3.3)
        self.assertIn("3 秒", self.labels())
        self.assertTrue(self.nodes("toggle")[0]["flag"])
        self.assertEqual([False, False, True, True], [n["visible"] for n in self.nodes("plot")])

    def test_bad_samples_expire_a_previously_live_gauge_without_stopping_other_pages(self):
        self.bridge.imuSample.return_value = ()
        self.simulate(3.6, [(.2, lambda: self.samples.update(accel=(float("nan"), 0, 0)))])
        self.assertIn("3 秒", self.labels())
        self.assertTrue(self.nodes("toggle")[0]["flag"])
        self.assertFalse(self.nodes("gauge")[0]["visible"])
        self.assertEqual([False, True, True, True], [n["visible"] for n in self.nodes("plot")])

    def empty_sensors(self):
        self.bridge.imuSample.return_value = ()
        self.samples = {"euler": ()}
        self.bridge.mag["field"] = ()

    def test_all_empty_channels_stop_after_timeout(self):
        self.empty_sensors()
        self.simulate(3.2)
        self.assertIn("采集超时", self.labels())
        self.assertFalse(self.nodes("toggle")[0]["flag"])
        self.bridge.imuStop.assert_called_once_with()
        self.bridge.magStop.assert_called_once_with()

    def test_switch_rate_restarts_timeout_and_releases_previous_subscriptions(self):
        self.empty_sensors()
        self.simulate(3.4, [(2.5, lambda: self.set_rate(3))])
        self.assertTrue(self.nodes("toggle")[0]["flag"])
        self.assertEqual(("accel,gyro,game", 200), self.bridge.imuStart.call_args.args)
        self.assertEqual((200,), self.bridge.magStart.call_args.args)
        self.assertEqual(2, self.bridge.imuStop.call_count)
        self.assertEqual(2, self.bridge.magStop.call_count)

    def test_rate_change_registration_errors_visible_and_allow_retry(self):
        self.bridge.imuStart.side_effect = lambda kinds, rate: "gyro 注册失败" if rate == 200 else ""
        self.bridge.mag["available"] = ""
        self.simulate(.5, [(.15, lambda: self.set_rate(3))])
        self.assertIn("gyro 注册失败", self.labels())
        self.assertFalse(self.nodes("toggle")[0]["flag"])
        self.assertFalse(any(g["visible"] for g in self.nodes("gauge")))

    def test_pause_and_clear_all_curves(self):
        self.simulate(.45, [(.11, lambda: self.click("清零"))])
        self.assertIn("清零", self.labels())
        self.assertFalse(self.nodes("toggle")[0]["flag"])
        self.assertFalse(any(p["visible"] for p in self.nodes("plot")))
        self.assertEqual(4, self.bridge.plotClear.call_count)
        self.bridge.imuStop.assert_called_once_with()
        self.bridge.magStop.assert_called_once_with()

    def test_pause_skips_timeout_and_changing_rate_while_paused_waits_for_resume(self):
        self.empty_sensors()
        self.simulate(5.5, [(.1, lambda: self.toggle(False)), (2., lambda: self.set_rate(0)),
                            (5., lambda: self.toggle(True))])
        self.assertNotIn("采集超时", self.labels())
        self.assertTrue(self.nodes("toggle")[0]["flag"])
        self.assertEqual([50, 25], [call.args[1] for call in self.bridge.imuStart.call_args_list])

    def test_csv_includes_all_available_tabs_while_paused(self):
        with tempfile.TemporaryDirectory() as temp:
            self.bridge.dataRoot = lambda: temp
            self.simulate(.7, [(.15, lambda: self.toggle(False)), (.3, lambda: self.click("导出"))])
            paths = list((Path(temp) / "captures").glob("*.csv"))
            self.assertEqual(len(paths), 4)
            self.assertTrue(all(path.name in self.labels() for path in paths))
            self.assertTrue(all(path.read_text().startswith("index,ch1,ch2,ch3\n") for path in paths))

    def test_stop_during_capture_releases_both_devices(self):
        self.bridge.imuSample.side_effect = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.simulate(.5)
        self.bridge.imuStop.assert_called_once_with()
        self.bridge.magStop.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
