"""Regression tests for delayed remote inputs, displays and loopback restarts."""
import threading
import unittest
from unittest.mock import Mock, patch

import test_web_lifecycle as fixtures


class ControlLifetimeTest(unittest.TestCase):
    def setUp(self):
        self.fx = fixtures.WebLifecycleTest()
        self.fx.setUp()
        self.addCleanup(self.fx.doCleanups)
        self.app = self.fx.app
        self.module = self.fx.web
        self.bridge = self.fx.bridge
        self.bridge.widgetNew.side_effect = lambda kind: "pad"
        self.pad = self.app.Joystick(parent=self.app.root)
        self.server = self.app.web(port=0)

    def move(self, client, seq, phase, right=False):
        request = dict(client=client, seq=seq, phase=phase)
        return self.server.apply("pad", "set_joystick", [0.7, -0.3, right], request)[0]

    def test_late_down_after_two_people_have_released(self):
        # First release reaches the server before that person's earlier down.
        self.move("A", 2, "end")
        self.assertTrue(self.move("B", 1, "begin"))
        self.assertTrue(self.move("B", 2, "end"))
        self.assertFalse(self.move("A", 1, "begin"))
        self.bridge.widgetSetJoystick.assert_called_with("pad", 0.0, 0.0, False)
        self.assertTrue(self.move("A", 3, "begin"))
        self.assertTrue(self.move("A", 4, "end"))

    def test_end_during_another_hold_blocks_older_down(self):
        self.assertTrue(self.move("B", 1, "begin"))
        self.assertFalse(self.move("A", 4, "end"))
        self.assertTrue(self.move("B", 2, "end"))
        self.assertFalse(self.move("A", 3, "begin"))
        self.assertTrue(self.move("A", 5, "begin"))

    def test_availability_transitions_cancel_holds(self):
        self.bridge.widgetSetEnabled.side_effect = lambda key, v: setattr(
            self.bridge.widgetIsEnabled, "return_value", v)
        self.bridge.widgetSetVisible.side_effect = lambda key, v: setattr(
            self.bridge.widgetIsVisible, "return_value", v)
        for i, prop in enumerate(("enabled", "visible"), 1):
            n = i * 10
            self.assertTrue(self.move("A", n, "begin"))
            self.assertTrue(self.move("A", n, "begin", True))
            setattr(self.pad, prop, False)
            setattr(self.pad, prop, True)
            self.assertFalse(self.move("A", n+1, "hold"))
            self.assertFalse(self.move("A", n+1, "hold", True))
            self.assertFalse(self.move("A", n, "begin"))
            self.assertTrue(self.move("B", n+2, "begin"))
            self.assertTrue(self.move("B", n+3, "end"))

    def test_bounded_history_cleared_on_widget_removal(self):
        for i in range(128):
            self.assertTrue(self.move(str(i), 1, "begin"))
            self.assertTrue(self.move(str(i), 2, "end"))
        self.assertFalse(self.move("127", 1, "begin"))
        self.assertLessEqual(len(self.server._axis_seqs["pad", False]), 64)
        self.pad.remove()
        self.assertFalse(self.server._axis_seqs or self.server._axes)

    def test_display_removed_while_jpeg_encoding(self):
        display = self.app.display()
        server = self.server
        cid = server.new_conn()
        entered = threading.Event()
        release = threading.Event()

        def encode(*args):
            entered.set()
            release.wait(3)
            return True, Mock(tobytes=lambda: b"from-old-display")

        with patch.object(self.module.cv2, "IMWRITE_JPEG_QUALITY", 1), \
             patch.object(self.module.cv2, "imencode", side_effect=encode):
            worker = threading.Thread(target=server.publish, args=(object(),))
            worker.start()
            try:
                self.assertTrue(entered.wait(1))
                display.remove()
            finally:
                release.set()
                worker.join(3)
            self.assertIsNone(server.bus.latest()[0])
        server.drop_conn(cid)

    def test_old_handler_cannot_subscribe_to_running_replacement(self):
        server = self.server
        old_handler = self.module._make_handler(server)
        old_cid = server.new_conn()
        old_signal = server._stop
        server.stop()
        server.start()
        self.assertTrue(old_signal.is_set())
        self.assertFalse(server._stop.is_set())
        self.assertEqual(self.fx.stream(server)[1], 200)
        old = object.__new__(old_handler)
        old._send = Mock()
        old.send_response = old.send_header = old.end_headers = Mock()
        old.wfile = Mock(closed=True)
        old._stream()
        old._send.assert_called_once()
        self.assertEqual(old._send.call_args.args[0], 503)
        server.drop_conn(old_cid)
        self.assertEqual(server.bus.clients, 1)
        self.assertEqual(len(server._conns), 1)

    def test_viewer_identity_is_independent_of_other_browsers(self):
        import http.client
        import json

        first = self.server.new_conn(viewer="one")
        second = self.server.new_conn(viewer="two")
        conn = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=2)
        self.addCleanup(conn.close)

        def active(name):
            conn.request("GET", "/api/webstat?viewer=" + name)
            return json.loads(conn.getresponse().read())["subscribed"]

        self.assertTrue(active("one") and active("two"))
        self.server.drop_conn(first)
        self.assertFalse(active("one"))
        self.assertTrue(active("two"))
        self.server.drop_conn(second)
        self.assertFalse(active("two"))


    def test_end_during_disable_retires_prior_down(self):
        self.bridge.widgetSetEnabled.side_effect = lambda key, v: setattr(
            self.bridge.widgetIsEnabled, "return_value", v)
        self.pad.disable()
        self.assertFalse(self.move("A", 2, "end"))
        self.pad.enable()
        self.assertFalse(self.move("A", 1, "begin"))
        self.bridge.widgetSetJoystick.assert_not_called()

    def test_active_watermark_survives_multiple_clients(self):
        self.assertTrue(self.move("owner", 50, "begin"))
        for i in range(90):
            self.assertFalse(self.move("client-" + str(i), 1, "begin"))
        self.assertFalse(self.move("owner", 35, "hold"))
        self.assertTrue(self.move("owner", 51, "end"))
