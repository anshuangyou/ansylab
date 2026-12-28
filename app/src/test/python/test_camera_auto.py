"""Exercise Camera.open against a simulated bridge, clocks and Camera2 counters."""
import importlib.util
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


SOURCE = Path(__file__).resolve().parents[2] / "main/python/ansylab.py"
SIZE = "1920x1080"


class AutoCameraTest(unittest.TestCase):
    def setUp(self):
        self.bridge = b = Mock()
        self.native = n = Mock()
        b.sessionGen.return_value = 1
        b.shouldStop.return_value = False
        b.cameraCurrentId.return_value = "0"
        b.cameraRunning.return_value = True
        n.frameSeq.return_value = 1
        n.acquireFrame.return_value = -1
        n.rotationDegrees.return_value = 90
        n.frameWidth.return_value = 640
        n.frameHeight.return_value = 360
        n.frameRowStride.return_value = 2560
        java = SimpleNamespace(jclass=lambda name: n if name.endswith("NativeCamera") else b)
        spec = importlib.util.spec_from_file_location("ansylab", SOURCE)
        self.api = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, java=java, cv2=Mock(), numpy=Mock()):
            spec.loader.exec_module(self.api)
        self.api._bind_session()
        self.Camera = self.api.Camera
        self.clock = 0.0
        self.api.time = SimpleNamespace(monotonic=lambda: self.clock, sleep=self.sleep)
        self.back = dict(id="0", facing="back", analysisFps={SIZE: [[30, 30]]},
                         previewFps={}, highSpeedFps={SIZE: [[240, 240], [120, 120], [30, 120]]})
        self.lenses = [dict(id="1", facing="front"), self.back]
        b.cameraList.side_effect = lambda: json.dumps(self.lenses)
        self.opened = []
        b.startCameraById.side_effect = lambda w, h, f, i: self.opened.append(("analysis", f, i))
        b.startPreviewCamera.side_effect = lambda w, h, f, i, high: self.opened.append(
            ("high_speed" if high else "preview", f, i))
        self.addCleanup(self.api._close_all)

    def sleep(self, seconds):
        self.clock += seconds

    def samples(self, *deltas):
        # Each probe starts at a nonzero counter. VIEW is deliberately unrelated.
        self.bridge.cameraFrameCounts.side_effect = [
            pair for delta in deltas for pair in [(500, 2), (500 + delta, 900)]]

    def make(self, **kwargs):
        return self.Camera(1920, 1080, fps=60, **kwargs)

    def test_default_and_low_fps_never_enumerate_or_sample(self):
        for fps in (0, 10, 24, 30):
            cam = self.Camera(fps=fps)
            self.assertTrue(cam.open())
            self.bridge.startCamera.assert_called_with(640, 480, fps)
            self.assertEqual(("analysis", fps, None), (cam.capture_mode, cam.fps, cam.actual_fps))
            cam.release()
        cam = self.Camera(fps=30, capture_mode="auto")
        self.assertTrue(cam.open(camera_id=0))
        self.bridge.startCameraById.assert_called_once_with(640, 480, 30, "0")
        self.bridge.cameraList.assert_not_called()
        self.bridge.cameraFrameCounts.assert_not_called()
        self.assertEqual(0, self.clock)

    def test_explicit_modes_bypass_auto(self):
        for mode in ("analysis", "preview", "high_speed"):
            cam = self.Camera(fps=120, camera_id=0, capture_mode=mode)
            self.assertTrue(cam.open())
            self.assertEqual((mode, 120, "0"), self.opened[-1])
            self.assertIsNone(cam.actual_fps)
            cam.release()
        self.bridge.cameraList.assert_not_called()
        self.bridge.cameraFrameCounts.assert_not_called()

    def test_exact_order_then_ascending_higher_rates_with_ties(self):
        self.back["analysisFps"][SIZE] += [[30, 60], [60, 60], [90, 90], [120, 120]]
        self.back["previewFps"] = {SIZE: [[90, 90], [60, 60], [120, 120], [0, 70]]}
        self.back["highSpeedFps"][SIZE] += [[60, 60]]
        self.back["highSpeedFps"]["1280x720"] = [[75, 75]]
        self.assertEqual([
            ("analysis", 60), ("preview", 60), ("high_speed", 60),
            ("analysis", 90), ("preview", 90), ("analysis", 120),
            ("preview", 120), ("high_speed", 120), ("high_speed", 240)],
            self.api._camera_candidates(self.back, SIZE, 60))

    def test_camera2_cap_only_uses_elapsed_time_and_releases_analysis_leases(self):
        self.back["analysisFps"][SIZE].append([60, 60])
        self.native.acquireFrame.side_effect = [15, 21] + [-1] * 200
        self.samples(46)
        cam = self.make()
        self.assertTrue(cam.open())
        self.assertEqual([("analysis", 60, "0")], self.opened)
        self.assertAlmostEqual(0.8, self.clock)
        self.assertAlmostEqual(57.5, cam.actual_fps)
        self.assertEqual([(15,), (21,)], [c.args for c in self.native.releaseFrame.call_args_list])
        self.bridge.stopCamera.assert_not_called()

    def test_preview_can_recover_slow_or_rejected_exact_analysis(self):
        self.back["analysisFps"][SIZE].append([60, 60])
        self.back["previewFps"][SIZE] = [[30, 60]]
        self.samples(45, 46)
        cam = self.make()
        self.assertTrue(cam.open())
        self.assertEqual([("analysis", 60, "0"), ("preview", 60, "0")], self.opened)
        self.assertEqual("preview", cam.capture_mode)
        self.bridge.stopCamera.assert_called_once()
        self.assertAlmostEqual(1.6, self.clock)

    def test_redmagic_120_slow_240_passes_then_reuses_without_sampling(self):
        self.samples(29, 48)
        self.back["highSpeedFps"][SIZE].append([480, 480])
        cam = self.make(capture_mode="auto")
        for instance in (cam, cam, self.make()):
            self.assertTrue(instance.open())
            self.assertEqual(("high_speed", 240, 60), (instance.capture_mode, instance.fps, instance.target_fps))
            self.assertAlmostEqual(60, instance.actual_fps)
            instance.release()
        self.assertEqual([120, 240, 240, 240], [x[1] for x in self.opened])
        self.assertEqual(4, self.bridge.cameraFrameCounts.call_count)
        self.assertAlmostEqual(1.6, self.clock)

    def test_threshold_is_inclusive_and_tied_to_request(self):
        cam = self.make()
        with patch.object(cam, "_sample_capture", return_value=57.0):
            self.assertTrue(cam.open())
        self.assertEqual(120, cam.fps)
        self.assertEqual(1, len(self.opened))
        cam.release()
        cam.fps = 120
        with patch.object(cam, "_sample_capture", side_effect=[113.99, 114.0]):
            self.assertTrue(cam.open())
        self.assertEqual(240, cam.fps)

    def test_all_slow_restores_fastest_and_logs_shortfall(self):
        self.samples(41, 30)
        cam = self.make()
        self.assertTrue(cam.open())
        self.assertEqual([120, 240, 120], [x[1] for x in self.opened])
        self.assertEqual(2, self.bridge.stopCamera.call_count)
        self.assertAlmostEqual(51.25, cam.actual_fps)
        self.assertIn("未达目标 60", self.bridge.log.call_args.args[0])
        cam.release()
        self.assertTrue(self.make().open())
        self.assertEqual(4, self.bridge.cameraFrameCounts.call_count)

    def test_fastest_last_stays_open(self):
        self.samples(20, 32)
        cam = self.make()
        self.assertTrue(cam.open())
        self.assertEqual(2, len(self.opened))
        self.assertEqual(240, cam.fps)
        self.bridge.stopCamera.assert_called_once()

    def test_reopen_failure_tries_next_measured_profile(self):
        self.samples(40, 30)
        cam = self.make()
        with patch.object(cam, "_wait_first_frame", side_effect=[True, True, False, True]):
            self.assertTrue(cam.open())
        self.assertEqual([120, 240, 120, 240], [x[1] for x in self.opened])
        self.assertEqual(240, cam.fps)
        self.assertAlmostEqual(37.5, cam.actual_fps)

    def test_failed_cache_entry_is_evicted_and_alternatives_are_probed(self):
        self.samples(48, 47)
        cam = self.make()
        self.assertTrue(cam.open())
        cam.release()
        with patch.object(cam, "_wait_first_frame", side_effect=[False, True]):
            self.assertTrue(cam.open())
        self.assertEqual([120, 120, 240], [x[1] for x in self.opened])
        self.assertEqual(240, cam.fps)
        self.assertAlmostEqual(58.75, cam.actual_fps)

    def test_cache_key_includes_lens_capabilities_size_and_target(self):
        self.back["highSpeedFps"]["1280x720"] = [[120, 120]]
        self.samples(48, 48, 48, 48, 48)
        for w, h, target in ((1920, 1080, 60), (1280, 720, 60), (1920, 1080, 50)):
            cam = self.Camera(w, h, fps=target)
            self.assertTrue(cam.open())
            cam.release()
        self.back["analysisFps"][SIZE].append([60, 60])
        cam = self.make()
        self.assertTrue(cam.open())
        self.assertEqual("analysis", cam.capture_mode)
        cam.release()
        self.lenses.append(dict(self.back, id="2"))
        self.bridge.cameraCurrentId.return_value = "2"
        self.assertTrue(cam.open(camera_id=2))
        self.assertEqual(("analysis", 60, "2"), self.opened[-1])
        self.assertEqual(10, self.bridge.cameraFrameCounts.call_count)

    def test_no_eligible_profile_does_not_switch_lens_or_size(self):
        self.back["highSpeedFps"] = {"1280x720": [[120, 120]]}
        self.assertFalse(self.make().open())
        self.assertFalse(self.make(camera_id="unknown").open())
        self.assertFalse(self.opened)
        self.bridge.cameraFrameCounts.assert_not_called()

    def test_start_rejection_and_first_frame_timeout_dont_poison_cache(self):
        cam = self.make()
        self.bridge.startPreviewCamera.side_effect = [RuntimeError("busy"), None]
        self.native.frameSeq.return_value = 0
        self.assertFalse(cam.open(timeout_ms=0))
        self.assertFalse(cam._opened)
        self.assertNotIn(self.Camera, self.api._RESOURCES)
        self.assertFalse(self.api._camera_picks)
        self.bridge.stopCamera.assert_called_once()

    def test_stop_during_probe_releases_without_retry_or_cache(self):
        self.samples(48)
        self.bridge.shouldStop.side_effect = lambda: self.clock >= 0.15
        cam = self.make()
        with self.assertRaises(KeyboardInterrupt):
            cam.open()
        self.assertFalse(cam._opened)
        self.assertFalse(self.api._camera_picks)
        self.assertEqual(1, len(self.opened))
        self.bridge.stopCamera.assert_called_once()

    def test_mismatched_camera_id_is_never_cached(self):
        self.bridge.cameraCurrentId.return_value = "1"
        self.assertFalse(self.make().open())
        self.assertFalse(self.api._camera_picks)
        self.assertEqual(2, self.bridge.stopCamera.call_count)
        self.bridge.cameraFrameCounts.assert_not_called()


if __name__ == "__main__":
    unittest.main()
