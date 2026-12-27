"""Remote controls are exercised offline against the actual Python service."""
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch


def load_web():
    path = Path(__file__).resolve().parents[2] / "main/python/ansylab_web.py"
    spec = importlib.util.spec_from_file_location("web_under_test", path)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, cv2=Mock()):
        spec.loader.exec_module(module)
    return module


web = load_web()


class Button:
    id = "btn"
    enabled = True
    visible = True


class DoubleJoystick(Button):
    id = "axis"


class RemoteInputTest(unittest.TestCase):
    def setUp(self):
        self.button = Button()
        self.pad = DoubleJoystick()
        self.bridge = Mock()
        self.server = web.WebServer([self.pad, self.button], self.bridge)
        self.now = 20.0
        clock = patch.object(web, "time", types.SimpleNamespace(monotonic=lambda: self.now))
        clock.start()
        self.addCleanup(clock.stop)

    def move(self, phase, seq, right=False, client="A"):
        return self.server.apply("axis", "set_joystick", [0.4, -0.2, right],
                                 dict(client=client, seq=seq, phase=phase))[0]

    def test_hidden_disabled_removed_and_stopped(self):
        self.button.enabled = False
        self.assertFalse(self.server.apply("btn", "click", None)[0])
        self.button.enabled = True
        self.button.visible = False
        self.assertFalse(self.server.apply("btn", "click", None)[0])
        self.button.visible = True
        self.assertTrue(self.server.apply("btn", "click", None)[0])
        self.server.registry.remove(self.button)
        self.assertFalse(self.server.apply("btn", "click", None)[0])
        self.bridge.widgetClick.assert_called_once_with("btn")
        self.server.stop()
        self.assertFalse(self.move("begin", 1))

    def test_axes_independent_and_no_late_motion(self):
        self.assertTrue(self.move("begin", 1))
        self.assertTrue(self.move("begin", 2, right=True))
        self.assertTrue(self.move("end", 5, right=True))
        self.assertFalse(self.move("hold", 4, right=True))
        self.assertFalse(self.move("hold", 6, right=True))
        self.bridge.widgetSetJoystick.assert_called_with("axis", 0.0, 0.0, True)
        self.assertTrue(self.move("hold", 3))
        self.assertFalse(self.move("hold", 2))
        self.assertTrue(self.move("end", 7))
        self.assertFalse(self.move("begin", 1))
        self.bridge.widgetSetJoystick.assert_called_with("axis", 0.0, 0.0, False)

    def test_hold_expires_and_late_packets_cannot_reclaim(self):
        self.assertTrue(self.move("begin", 1))
        for i in range(2, 12):
            self.now += 0.2
            self.assertTrue(self.move("hold", i))
        self.assertFalse(self.move("begin", 7, client="B"))
        self.now += 1.5
        self.assertFalse(self.move("hold", 12))
        self.assertTrue(self.move("begin", 8, client="B"))
        self.assertFalse(self.move("end", 13, client="A"))
        self.assertTrue(self.move("hold", 9, client="B"))

    def test_legacy_client_and_bad_input(self):
        for bad in ([1.1, 0], [float("nan"), 0], [0], [0, 0, "true"]):
            self.assertFalse(self.server.apply("axis", "set_joystick", bad)[0])
        self.bridge.widgetSetJoystick.assert_not_called()
        self.assertTrue(self.server.apply("axis", "set_joystick", [1, 0])[0])
        self.bridge.widgetSetJoystick.assert_called_once_with("axis", 1.0, 0.0, False)
        self.assertTrue(self.move("begin", 1))
        self.assertFalse(self.server.apply("axis", "set_joystick", [1, 0])[0])


if __name__ == "__main__":
    unittest.main()
