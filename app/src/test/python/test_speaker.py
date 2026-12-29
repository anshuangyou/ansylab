"""脚本主机回归，不访问声卡或手机。"""

import importlib
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch


SOURCE = Path(__file__).resolve().parents[2] / "main/python"


class SpeakerTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.audio = self.root / "sounds/提示.wav"
        self.audio.parent.mkdir()
        self.audio.touch()
        self.bridge = Mock()
        self.bridge.appFilesDir.return_value = folder.name
        self.bridge.shouldStop.return_value = False
        self.bridge.sessionGen.return_value = 41
        self.bridge.webEnabled.return_value = False
        self.backend = Mock()
        self.output = self.backend.open.return_value
        self.request = Mock()
        self.request.pending.return_value = False
        self.request.completed.return_value = True
        self.request.error.return_value = ""
        self.output.beep.return_value = self.output.play.return_value = self.request
        java = types.ModuleType("java")
        java.jclass = lambda name: self.backend if name.endswith("SpeakerOutput") else self.bridge
        modules = patch.dict(sys.modules, {"java": java, "cv2": Mock(), "numpy": Mock()})
        modules.start()
        self.addCleanup(modules.stop)
        path = patch.object(sys, "path", [str(SOURCE), *sys.path])
        path.start()
        self.addCleanup(path.stop)
        for name in ("runner", "ansylab", "ansylab_speaker"):
            sys.modules.pop(name, None)
        self.app = importlib.import_module("ansylab")
        self.runner = importlib.import_module("runner")
        self.app._bind_session()
        self.app._script_dir = str(self.root)

    def run_project(self, code):
        script = self.root / "main.py"
        script.write_text(code, encoding="utf-8")
        self.runner.run_file(str(script), 41)

    def test_project_relative_audio_import_and_automatic_release(self):
        self.assertIn("Speaker", self.app.__all__)
        (self.root / "ansylab_speaker.py").write_text("raise Exception('wrong module')", "utf-8")
        self.app._script_dir = "overwritten by runner"
        self.run_project("from ansylab import Speaker\n"
                         "s = Speaker(volume=0.4)\n"
                         "s.play('sounds/提示.wav', loop=True)\n")
        self.bridge.scriptError.assert_not_called()
        self.backend.open.assert_called_once_with(41, 0.4)
        self.output.play.assert_called_once_with(str(self.audio), True)
        self.output.close.assert_called_once_with()

    def test_crash_stops_sound_even_when_local_reference_is_gone(self):
        self.run_project("import ansylab\nansylab.Speaker().beep()\nraise RuntimeError('bad')\n")
        self.bridge.scriptError.assert_called_once()
        self.output.beep.assert_called_once_with(880.0, 150)
        self.output.close.assert_called_once_with()

    def test_invalid_arguments_do_not_replace_working_player(self):
        s = self.app.Speaker()
        for invalid in (-0.1, 2, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                s.volume = invalid
            with self.assertRaises(ValueError):
                self.app.Speaker(invalid)
        for hz, ms in ((0, 10), (20001, 10), (float("nan"), 50), (440, 0), (440, 10001)):
            with self.assertRaises(ValueError):
                s.beep(hz, ms)
        with self.assertRaises(TypeError):
            s.beep(440, 0.1)
        for path in ("missing.mp3", self.audio.parent):
            with self.assertRaises(FileNotFoundError):
                s.play(path)
        self.backend.open.assert_called_once_with(41, 0.5)
        self.output.beep.assert_not_called()
        self.output.play.assert_not_called()
        self.output.setVolume.assert_not_called()

    def test_async_poll_timeout_and_stop(self):
        self.request.pending.return_value = True
        with self.app.Speaker() as s:
            self.assertTrue(s.wait())
            self.assertTrue(s.beep())
            self.assertTrue(s.is_playing())
            self.assertFalse(s.wait(timeout=0))
            for invalid in (-1, float("nan"), float("inf")):
                with self.assertRaises(ValueError):
                    s.wait(invalid)
            s.volume = 0.2
            self.assertEqual(s.volume, 0.2)
            self.output.setVolume.assert_called_once_with(0.2)
            s.stop()
            self.output.stop.assert_called_once_with()
            self.request.pending.return_value = False
            self.request.completed.return_value = False
            self.assertFalse(s.wait())
            self.assertFalse(s.is_playing())
            self.assertEqual(s.last_error, "")
        s.release()
        self.output.close.assert_called_once_with()
        with self.assertRaises(RuntimeError):
            s.beep()

    def test_wait_uses_original_request_and_propagates_errors(self):
        self.request.pending.side_effect = (True, False)
        new = Mock()
        new.pending.return_value = True
        self.output.beep.return_value = new
        s = self.app.Speaker()

        def interrupt(_):
            s.beep()
            self.request.completed.return_value = False

        with patch.object(self.app, "sleep", side_effect=interrupt):
            self.assertFalse(s.play(self.audio, wait=True))
        self.assertTrue(s.is_playing())
        new.pending.return_value = False
        new.error.return_value = "media error"
        self.assertEqual(s.last_error, "media error")
        with self.assertRaisesRegex(RuntimeError, "media error"):
            s.wait()

    def test_replaced_and_expired_owners_cannot_affect_new_playback(self):
        first = self.app.Speaker()
        new = Mock()
        self.backend.open.return_value = new
        latest = self.app.Speaker()
        with self.assertRaises(RuntimeError):
            first.beep()
        first.close()
        new.close.assert_not_called()
        self.bridge.sessionGen.return_value = 42
        with self.assertRaises(KeyboardInterrupt):
            latest.beep()
        self.app._bind_session(42)
        self.app.Speaker()
        latest.close()
        new.close.assert_not_called()
        self.app._close_all()
        new.close.assert_called_once_with()

    def test_wait_interrupts_on_script_stop(self):
        self.request.pending.return_value = True

        def stop(_):
            self.bridge.shouldStop.return_value = True
            self.app._check_stop()

        with self.assertRaises(KeyboardInterrupt), self.app.Speaker() as s:
            with patch.object(self.app, "sleep", side_effect=stop):
                s.beep(wait=True)
        self.output.close.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
