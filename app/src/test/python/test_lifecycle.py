"""Host regressions for script and borrowed-frame ownership. Only Python 3 is required."""

import importlib.util
from pathlib import Path
import sys
import tempfile
import threading
import types
import unittest
from unittest.mock import Mock, patch


SOURCE = Path(__file__).resolve().parents[2] / "main" / "python"


def load_module(name):
    spec = importlib.util.spec_from_file_location(name, SOURCE / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class LifecycleTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.bridge = Mock()
        self.bridge.appFilesDir.return_value = tmp.name
        self.bridge.sessionGen.return_value = 1
        self.bridge.shouldStop.return_value = False
        self.bridge.webEnabled.return_value = False
        self.bridge.serialOpen.return_value = ""
        self.native = Mock()
        self.native.frameSeq.return_value = 1
        self.native.takeFrame.return_value = (42, 100, 3, 2, 90, 16, 1)
        java = types.ModuleType("java")
        java.jclass = lambda n: self.native if n.endswith("NativeCamera") else self.bridge
        modules = patch.dict(sys.modules, {"java": java, "cv2": Mock(), "numpy": Mock()})
        modules.start()
        self.addCleanup(modules.stop)
        self.app = load_module("ansylab")
        self.runner = load_module("runner")
        self.app._bind_session()
        self.app._view = Mock(return_value=object())
        self.stdout, self.stderr = sys.stdout, sys.stderr
        self.addCleanup(self.restore_streams)

    def restore_streams(self):
        sys.stdout, sys.stderr = self.stdout, self.stderr

    def script(self, name, source):
        path = self.directory / name
        path.write_text(source, encoding="utf-8")
        return str(path)

    def test_late_cleanup_cannot_close_the_next_port_or_log(self):
        events = types.ModuleType("events")
        events.first = threading.Event()
        events.second = threading.Event()
        events.done_a = threading.Event()
        events.done_b = threading.Event()
        sys.modules["events"] = events
        a = self.script("a.py",
                        "import events, ansylab\nevents.first.set()\n"
                        "events.done_a.wait(5)\nevents.current = ansylab.running()\n")
        b = self.script("b.py",
                        "import events, ansylab\nport=ansylab.Serial()\nport.open()\n"
                        "events.second.set()\nevents.done_b.wait(5)\nprint('last line')\n")
        old = threading.Thread(target=self.runner.run_file, args=(a, 1))
        new = threading.Thread(target=self.runner.run_file, args=(b, 2))
        try:
            old.start()
            self.assertTrue(events.first.wait(3))
            self.bridge.sessionGen.return_value = 2
            new.start()
            self.assertTrue(events.second.wait(3))
            new_log = sys.stdout
            events.done_a.set()
            old.join(3)
            self.assertFalse(old.is_alive())
            self.assertFalse(events.current)
            self.assertIs(sys.stdout, new_log)
            self.bridge.serialClose.assert_not_called()
        finally:
            events.done_a.set()
            events.done_b.set()
            for thread in (old, new):
                if thread.ident is not None:
                    thread.join(6)
        self.bridge.serialClose.assert_called_once_with()
        self.bridge.scriptError.assert_not_called()
        self.assertIs(sys.stdout, self.stdout)
        self.assertIs(sys.stderr, self.stderr)
        self.assertIn("last line", (self.directory / "logs/last_run.log").read_text("utf-8"))

    def test_script_exception_and_reassigned_outputs_release_function_local_port(self):
        path = self.script("error.py",
                           "import ansylab,sys,io\ndef start():\n"
                           "    port=ansylab.Serial()\n    port.open()\n"
                           "start()\nsys.stdout=sys.stderr=io.StringIO()\nraise ValueError('bad')\n")
        self.runner.run_file(path, 1)
        self.assertIs(sys.stdout, self.stdout)
        self.assertIs(sys.stderr, self.stderr)
        self.bridge.serialClose.assert_called_once_with()
        self.bridge.scriptError.assert_called_once()
        self.assertIn("ValueError: bad", self.bridge.scriptError.call_args.args[0])

    def test_stale_session_is_rejected_and_replaced_owner_is_inert(self):
        path = self.script("old.py", "raise RuntimeError('must not execute')\n")
        self.runner.run_file(path, 0)
        self.bridge.scriptError.assert_not_called()
        old, new = self.app.Serial(), self.app.Serial()
        old.open()
        new.open()
        with self.assertRaises(RuntimeError):
            old.write(b"stale")
        old.close()
        self.bridge.serialWrite.assert_not_called()
        self.bridge.serialClose.assert_not_called()
        new.close()
        self.bridge.serialClose.assert_called_once_with()

    def test_cancel_after_pin_or_failure_building_view_returns_lease(self):
        camera = self.app.Camera()
        camera._opened = True

        def cancel(last_seq):
            self.bridge.shouldStop.return_value = True
            return (21, 100, 3, 2, 90, 16, 1)

        self.native.takeFrame.side_effect = cancel
        with self.assertRaises(KeyboardInterrupt):
            camera.frame(0)
        self.native.releaseFrame.assert_called_once_with(21)
        self.native.releaseFrame.reset_mock()
        self.bridge.shouldStop.return_value = False
        self.native.takeFrame.side_effect = None
        self.app._view.side_effect = ValueError("view failed")
        with self.assertRaises(ValueError):
            camera.frame(0)
        self.native.releaseFrame.assert_called_once_with(42)
        self.assertFalse(self.app._FRAMES)

    def test_current_id_requires_a_live_owner_and_timeout_releases_camera(self):
        self.bridge.cameraCurrentId.return_value = "0"
        self.native.rotationDegrees.return_value = 0
        self.native.frameWidth.return_value = 640
        self.native.frameHeight.return_value = 480
        self.native.frameRowStride.return_value = 2560
        first = self.app.Camera()
        self.assertEqual("", first.current_id)
        self.assertTrue(first.open(timeout_ms=0))
        self.assertEqual("0", first.current_id)
        first.release()
        self.assertEqual("", first.current_id)
        self.bridge.stopCamera.assert_called_once_with()

        self.native.frameSeq.return_value = 0
        second = self.app.Camera(camera_id="1")
        self.assertFalse(second.open(timeout_ms=0))
        self.assertEqual(2, self.bridge.stopCamera.call_count)
        self.assertEqual("", second.current_id)
        self.assertNotIn(type(second), self.app._RESOURCES)
        self.bridge.cameraCurrentId.return_value = "1"
        self.native.frameSeq.return_value = 2
        self.assertTrue(second.open(timeout_ms=0))
        self.assertEqual("1", second.current_id)
        self.assertEqual("", first.current_id)
        second.release()
        self.assertEqual(3, self.bridge.stopCamera.call_count)

    def test_first_frame_is_immediate_and_exit_drains_frame_before_camera(self):
        camera = self.app.Camera()
        self.assertTrue(camera._wait_first_frame(0))
        camera._opened = True
        self.app._track(camera)
        frame = camera.frame(0)
        self.assertEqual((frame.width, frame.height), (2, 3))
        self.bridge.stopCamera.side_effect = lambda: self.native.releaseFrame.assert_called_once_with(42)
        self.app._close_all()
        frame.close()
        self.native.releaseFrame.assert_called_once_with(42)
        self.bridge.stopCamera.assert_called_once_with()
        with self.assertRaises(RuntimeError):
            _ = frame.rgba

    def benchmark_model(self):
        model = self.app.YOLO.__new__(self.app.YOLO)
        model.use_npu = True
        self.app._track(model)
        self.bridge.yoloInfo.return_value = "ep=QNN/HTP arch=V68"
        return model

    def test_npu_timing_discards_warmup_and_excludes_camera(self):
        model = self.benchmark_model()
        self.bridge.yoloBenchmarkNanos.side_effect = [500000000, 30000000, 10000000, 20000000, 40000000]
        got = model.benchmark_npu(frames=4, warmup=1)
        self.assertEqual(dict(frames=4, warmup=1, fps=40, mean_ms=25, p50_ms=25, p95_ms=40), got)
        self.bridge.yoloEndBenchmark.assert_called_once_with()
        self.bridge.startCamera.assert_not_called()
        self.bridge.yoloRunNative.assert_not_called()
        self.bridge.present.assert_not_called()

    def test_benchmark_refuses_cpu_or_invalid_samples(self):
        model = self.benchmark_model()
        with self.assertRaises(ValueError):
            model.benchmark_npu(frames=0)
        with self.assertRaises(ValueError):
            model.benchmark_npu(warmup=-1)
        self.bridge.yoloInfo.return_value = "ep=CPU"
        with self.assertRaisesRegex(RuntimeError, "QNN/HTP"):
            model.benchmark_npu()
        self.bridge.yoloBenchmarkNanos.assert_not_called()

    def test_benchmark_cancel_failure_and_stop_release_input(self):
        model = self.benchmark_model()
        self.bridge.yoloBenchmarkNanos.return_value = 15000000
        self.assertIsNone(model.benchmark_npu(warmup=0, progress=lambda n, total: n < 2))
        self.assertEqual(2, self.bridge.yoloBenchmarkNanos.call_count)
        self.bridge.yoloBenchmarkNanos.return_value = 0
        with self.assertRaises(RuntimeError):
            model.benchmark_npu()
        self.bridge.yoloBenchmarkNanos.side_effect = RuntimeError("backend")
        with self.assertRaisesRegex(RuntimeError, "backend"):
            model.benchmark_npu()
        def stop(done, total):
            self.bridge.shouldStop.return_value = True
        with self.assertRaises(KeyboardInterrupt):
            model.benchmark_npu(progress=stop)
        self.assertEqual(4, self.bridge.yoloEndBenchmark.call_count)

    def test_benchmark_cannot_use_or_clear_a_replacement_session(self):
        model = self.benchmark_model()
        with self.assertRaises(RuntimeError):
            model.benchmark_npu(progress=lambda n, total: self.benchmark_model())
        self.bridge.yoloBenchmarkNanos.assert_not_called()
        self.bridge.yoloEndBenchmark.assert_not_called()

    def test_camera_start_rejection_does_not_wait_for_timeout(self):
        self.native.frameSeq.return_value = 0
        self.bridge.cameraRunning.return_value = False
        camera = self.app.Camera(fps=120, camera_id="2", capture_mode="analysis")
        with patch.object(self.app.time, "sleep", side_effect=AssertionError("should not wait")):
            self.assertFalse(camera.open(timeout_ms=5000))
        self.bridge.startCameraById.assert_called_once_with(640, 480, 120, "2")
        self.bridge.stopCamera.assert_called_once_with()

    def test_texture_modes_require_a_lens_and_reject_unknown_names(self):
        with self.assertRaises(ValueError):
            self.app.Camera(capture_mode="unknown")
        with self.assertRaises(ValueError):
            self.app.Camera(fps=120, capture_mode="high_speed").open()
        self.bridge.startCamera.assert_not_called()
        self.bridge.startPreviewCamera.assert_not_called()

    def test_preview_and_high_speed_use_an_exact_lens_and_release_on_rejection(self):
        self.native.frameSeq.return_value = 0
        self.bridge.cameraRunning.return_value = False
        for mode, fps, high in (("preview", 60, False), ("high_speed", 120, True)):
            cam = self.app.Camera(1280, 720, fps=fps, capture_mode=mode)
            self.assertFalse(cam.open(camera_id=0))
            self.bridge.startPreviewCamera.assert_called_with(1280, 720, fps, "0", high)
            self.assertNotIn(type(cam), self.app._RESOURCES)
        self.bridge.startCameraById.assert_not_called()
        self.assertEqual(2, self.bridge.stopCamera.call_count)

    def test_camera_frame_counts_are_owned_and_distinct(self):
        camera = self.app.Camera()
        self.app._track(camera)
        self.bridge.cameraFrameCounts.return_value = (120, 43)
        self.assertEqual((120, 43), camera.frame_counts())
        camera.release()
        with self.assertRaises(RuntimeError):
            camera.frame_counts()

    def test_conversion_error_unlocks_display_without_presenting(self):
        self.bridge.prepareDisplay.return_value = True
        self.native.beginDraw.return_value = 100
        self.app.np.asarray.return_value = types.SimpleNamespace(ndim=3, shape=(2, 3, 4))
        with patch.object(self.app, "_convert_into", side_effect=ValueError("failed conversion")):
            with self.assertRaises(ValueError):
                self.app._present_frame(object())
        self.native.cancelDraw.assert_called_once_with()
        self.bridge.present.assert_not_called()


if __name__ == "__main__":
    unittest.main()
