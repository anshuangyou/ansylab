"""Exercise the bundled widget demo against the Python API and a fake Android bridge."""
import importlib.util
import sys
import types
import unittest
from unittest.mock import Mock, patch

from test_widget_system import FakeBridge, SOURCE


class WidgetDemoTest(unittest.TestCase):
    def test_initial_lcd_follows_slider_and_event_log_is_bounded(self):
        bridge = FakeBridge()
        java = types.SimpleNamespace(jclass=lambda name: bridge)
        with patch.dict(sys.modules, {"java": java, "cv2": Mock(), "numpy": Mock()}):
            spec = importlib.util.spec_from_file_location("ansylab", SOURCE/"ansylab.py")
            app = importlib.util.module_from_spec(spec)
            sys.modules["ansylab"] = app
            spec.loader.exec_module(app)
            app._bind_session(1)
            spec = importlib.util.spec_from_file_location("widget_demo", SOURCE.parent/"assets/demo/widget/main.py")
            demo = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(demo)
            demo.make_image = lambda: None
            app.ImageWidget.setImage = lambda self, image: None
            app.running = lambda: False
            demo.print = Mock()
            demo.main()
            nodes = bridge.nodes.values()
            lcd = next(n for n in nodes if n["type"] == "lcd")
            self.assertEqual(lcd["num"], 30)
            slider = next(n for n in nodes if n["type"] == "slider")
            bridge.widgetSetValue(slider["id"], 42)
            app.process_events()
            self.assertEqual(lcd["num"], 42)
            tone = next(n for n in nodes if n["type"] == "slider" and n["min"] == 200)
            bridge.widgetSetValue(tone["id"], 960)
            app.process_events()
            self.assertEqual(next(n for n in nodes if n["type"] == "gauge")["num"], 960)
            self.assertEqual(next(n for n in nodes if n["type"] == "sparkline")["samples"], [880, 960])
            app.Speaker = Mock()
            audition = next(n for n in nodes if n.get("text") == "试听 150 毫秒")
            bridge.widgetClick(audition["id"])
            app.process_events()
            app.Speaker.return_value.beep.assert_called_once_with(960, 150)
            line = next(n for n in nodes if n["type"] == "text_field")
            log = next(n for n in nodes if n["type"] == "text_output")
            for i in range(102):
                bridge.widgetSubmitText(line["id"], str(i))
                app.process_events()
            self.assertEqual(len(log["text"].splitlines()), 100)
            self.assertTrue(log["text"].endswith("101"))
