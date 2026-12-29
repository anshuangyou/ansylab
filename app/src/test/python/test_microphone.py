"""Host regression tests for the microphone wrapper; no audio device required."""

import importlib
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch


SOURCE = Path(__file__).resolve().parents[2] / "main/python"


class MicrophoneTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.bridge = Mock()
        self.bridge.appFilesDir.return_value = folder.name
        self.bridge.shouldStop.return_value = False
        self.bridge.sessionGen.return_value = 41
        self.bridge.webEnabled.return_value = False
        self.bridge.microphoneAvailable.return_value = True
        self.bridge.ensureRecordPermission.return_value = "granted"
        self.backend = Mock()
        self.output = self.backend.open.return_value
        self.output.start.return_value = ""
        self.output.read.return_value = b"\x01\x00\x02\x00\x03\x00\x04\x00"
        self.output.error.return_value = ""
        self.output.droppedFrames.return_value = 7
        self.output.isRecording.return_value = True
        java = types.ModuleType("java")
        java.jclass = lambda name: self.backend if name.endswith("MicrophoneInput") else self.bridge
        modules = patch.dict(sys.modules, {"java": java, "cv2": Mock(), "numpy": Mock()})
        modules.start()
        self.addCleanup(modules.stop)
        path = patch.object(sys, "path", [str(SOURCE), *sys.path])
        path.start()
        self.addCleanup(path.stop)
        for name in ("runner", "ansylab", "ansylab_speaker", "ansylab_microphone"):
            sys.modules.pop(name, None)
        self.app = importlib.import_module("ansylab")
        self.runner = importlib.import_module("runner")
        self.app._bind_session()
        self.app._script_dir = str(self.root)

    def run_project(self, code):
        script = self.root / "main.py"
        script.write_text(code, encoding="utf-8")
        self.runner.run_file(str(script), 41)

    def test_available_does_not_request_permission(self):
        self.assertIn("Microphone", self.app.__all__)
        self.assertTrue(self.app.Microphone.available())
        self.bridge.ensureRecordPermission.assert_not_called()
        self.bridge.microphoneAvailable.return_value = False
        self.assertFalse(self.app.Microphone.available())

    def test_open_starts_and_auto_releases_on_script_end(self):
        self.run_project("from ansylab import Microphone\n"
                         "with Microphone(sample_rate=44100, channels=2, source='voice_recognition') as m:\n"
                         "    print(m.sample_rate, m.channels, m.sample_width, m.source, m.is_recording())\n")
        self.bridge.ensureRecordPermission.assert_called_once_with(60000)
        self.backend.open.assert_called_once_with(41, 44100, 2, "voice_recognition")
        self.output.start.assert_called_once_with()
        self.output.close.assert_called_once_with()
        self.output.stop.assert_not_called()
        self.bridge.scriptError.assert_not_called()

    def test_invalid_arguments_fail_before_permission_request(self):
        for kwargs in ({"sample_rate": 7999}, {"sample_rate": 48001},
                       {"channels": 3}, {"source": "bogus"}):
            with self.assertRaises(ValueError):
                self.app.Microphone(**kwargs)
        self.bridge.ensureRecordPermission.assert_not_called()
        self.backend.open.assert_not_called()

    def test_permission_denied_timeout_and_missing_hardware(self):
        self.bridge.ensureRecordPermission.return_value = "denied"
        with self.assertRaises(PermissionError):
            self.app.Microphone()
        self.bridge.ensureRecordPermission.return_value = "timeout"
        with self.assertRaises(TimeoutError):
            self.app.Microphone()
        self.bridge.ensureRecordPermission.return_value = "unavailable"
        with self.assertRaises(RuntimeError):
            self.app.Microphone()
        self.bridge.microphoneAvailable.return_value = False
        with self.assertRaises(RuntimeError):
            self.app.Microphone()
        self.backend.open.assert_not_called()

    def test_start_failure_closes_device_and_releases_tracking(self):
        self.output.start.return_value = "busy"
        with self.assertRaisesRegex(RuntimeError, "busy"):
            self.app.Microphone()
        self.output.close.assert_called_once_with()
        self.assertEqual(self.app._RESOURCES, {})

    def test_read_timeout_stop_and_replacement(self):
        m = self.app.Microphone(sample_rate=8000)
        with self.assertRaises(ValueError):
            m.read(0)
        with self.assertRaises(ValueError):
            m.read(80001)
        with self.assertRaises(ValueError):
            m.read(10, timeout_ms=-1)
        with self.assertRaises(ValueError):
            m.read(10, timeout_ms=3600001)
        m.read(80, timeout_ms=50)
        self.output.read.assert_called_once_with(80, 50)
        self.assertEqual(m.dropped_frames(), 7)

        m.stop()
        self.output.stop.assert_called_once_with()
        with self.assertRaises(RuntimeError):
            m.read(10)
        m.start()
        self.assertEqual(self.output.start.call_count, 2)

        newer = self.app.Microphone()
        with self.assertRaises(RuntimeError):
            m.read(10)
        m.close()
        self.output.close.assert_not_called()
        newer.close()
        self.output.close.assert_called_once_with()

    def test_read_error_and_recording_state(self):
        m = self.app.Microphone()
        m.stop()
        self.output.stop.reset_mock()
        m.start()
        self.output.error.return_value = "dead object"
        with self.assertRaisesRegex(RuntimeError, "dead object"):
            m.read(10)
        self.output.error.return_value = ""
        self.output.isRecording.return_value = False
        self.assertFalse(m.is_recording())
        m.close()


if __name__ == "__main__":
    unittest.main()
