"""Exercise the real HTTP service on loopback only. No phone or camera required."""
import concurrent.futures
import http.client
import importlib.util
import json
from pathlib import Path
import socket
import sys
import time
import types
import unittest
from unittest.mock import Mock, patch


def load(name):
    path = Path(__file__).resolve().parents[2] / "main/python" / (name + ".py")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class WebLifecycleTest(unittest.TestCase):
    def setUp(self):
        self.bridge = Mock()
        self.bridge.sessionGen.return_value = 3
        self.bridge.shouldStop.return_value = False
        self.bridge.webEnabled.return_value = True
        self.bridge.webUsePassword.return_value = False
        self.bridge.widgetIsEnabled.return_value = True
        self.bridge.widgetIsVisible.return_value = True
        self.bridge.widgetLabelOf.return_value = "test"
        self.ids = iter(["first", "photo", "second", "img1", "third"])
        self.bridge.widgetNew.side_effect = lambda kind: next(self.ids)
        modules = patch.dict(sys.modules, java=types.SimpleNamespace(jclass=lambda n: self.bridge),
                             cv2=Mock(), numpy=Mock())
        modules.start()
        self.addCleanup(modules.stop)
        self.web = load("ansylab_web")
        self.app = load("ansylab")
        sys.modules.update(ansylab_web=self.web, ansylab=self.app)
        self.app._bind_session()
        httpd = self.web.ThreadingHTTPServer

        def loopback(address, handler):
            return httpd(("127.0.0.1", address[1]), handler)

        self.web.ThreadingHTTPServer = loopback
        self.addCleanup(self.app._shutdown_web)

    def eventually(self, condition):
        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline and not condition():
            time.sleep(0.01)
        self.assertTrue(condition())

    def stream(self, server):
        conn = socket.create_connection(("127.0.0.1", server.port), timeout=2)
        self.addCleanup(conn.close)
        conn.sendall(b"GET /stream HTTP/1.0\r\nHost: localhost\r\n\r\n")
        head = b""
        while b"\r\n\r\n" not in head:
            data = conn.recv(2048)
            self.assertTrue(data)
            head += data
        return conn, int(head.split()[1])

    def test_idle_disconnect_and_new_viewer(self):
        s = self.app.web(port=0, fps=5, quality=45)
        peers = [self.stream(s) for _ in range(3)]
        self.assertEqual([status for _, status in peers], [200] * 3)
        self.assertEqual(self.stream(s)[1], 503)
        peers[1][0].close()
        self.eventually(lambda: s.bus.clients == 2)
        fresh, status = self.stream(s)
        self.assertEqual(status, 200)
        self.assertEqual(len(s._conns), 3)
        with s.bus._lock:
            s.bus._jpeg, s.bus._seq = b"jpeg-data", 1
        data = b""
        while b"jpeg-data" not in data:
            chunk = fresh.recv(512)
            self.assertTrue(chunk)
            data += chunk
        self.assertIn(b"Content-Type: image/jpeg", data)
        s.stop()
        self.eventually(lambda: not s._conns and not s.bus.clients)

    def test_concurrent_admission_and_failed_headers(self):
        s = self.web.WebServer()
        with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
            ids = list(pool.map(lambda _: s.new_conn(), range(32)))
        accepted = [i for i in ids if i is not None]
        self.assertEqual((len(set(accepted)), s.bus.clients), (3, 3))
        for cid in accepted:
            s.drop_conn(cid)
            s.drop_conn(cid)
        cls = self.web._make_handler(s)
        h = object.__new__(cls)
        h.send_response = Mock(side_effect=BrokenPipeError())
        h._stream()
        self.assertEqual((s.bus.clients, s._conns), (0, {}))

    def test_adjust_and_recover_levels(self):
        s = self.web.WebServer(fps=5, quality=45)
        c = s.new_conn()
        other = s.new_conn()
        self.assertEqual((s.conn_interval(c), s.bus._quality), (0.2, 45))
        for cost in [0.9, 0.9]:
            s._conns[c]["last"] -= 2
            s.adapt(c, cost)
        self.assertEqual((s.level, s.bus._quality), (2, 25))
        self.assertEqual(s.conn_interval(other), 0.2)
        self.assertGreater(s.conn_interval(c), s.conn_interval(other))
        for _ in range(20):
            s._conns[c]["last"] -= 2
            s.adapt(c, 0.005)
        self.assertEqual((s.level, s.conn_interval(c), s.bus._quality), (0, 0.2, 45))
        s.drop_conn(c)
        s.drop_conn(other)
        self.assertEqual((s.bus._quality, s.bus.clients), (45, 0))

    def test_settings_auto_stop_manual_restart_same_port(self):
        self.bridge.webEnabled.return_value = False
        self.assertIsNone(self.app._autostart_web())
        self.bridge.webEnabled.return_value = True
        start = self.app._start_web
        with patch.object(self.app, "_start_web",
                          side_effect=lambda *a, **k: start(0, 10, 60, explicit=k["explicit"])):
            auto = self.app._autostart_web()
        self.assertFalse(auto._explicit)
        self.bridge.webEnabled.return_value = False
        self.eventually(lambda: not auto.running)
        second = self.app.web(port=auto.port)
        self.assertTrue(second._explicit)
        second.stop()
        third = self.app.web(port=auto.port)
        self.assertIsNot(second, third)
        self.assertFalse(third._stop.is_set())
        self.assertTrue(third.running)
        self.assertEqual(self.stream(third)[1], 200)

    def test_explicit_call_takes_over_automatic_service(self):
        auto = self.app._start_web(0, 15, 70, explicit=False)
        self.assertIs(self.app.web(port=auto.port), auto)
        self.bridge.webEnabled.return_value = False
        self.assertFalse(auto._stop.wait(0.65))
        self.assertTrue(auto.running)
        self.assertEqual(self.stream(auto)[1], 200)

    def test_explicit_video_settings_supersede_automatic_defaults(self):
        auto = self.app._start_web(0, 15, 70, explicit=False)
        server = self.app.web(auto.port, fps=5, quality=45)
        self.assertFalse(auto.running)
        self.assertTrue(server._explicit)
        self.assertEqual(server.port, auto.port)
        self.assertEqual(self.stream(server)[1], 200)
        self.assertEqual((server.min_interval, server.bus._quality), (0.2, 45))

    def test_display_and_registry_lifetime(self):
        s = self.app.web(port=0)
        one = self.app.display()
        for _ in range(9):
            self.assertIs(self.app.display(), one)
        self.assertEqual(self.bridge.widgetNew.call_count, 1)
        self.assertEqual(self.bridge.widgetNew.call_args.args[0], "display")
        photo = self.app.ImageWidget()
        photo.setImage(b"A")
        self.assertEqual(self.app._image_seq[photo.id], 1)
        photo.remove()
        photo.setImage(b"late")
        self.assertFalse(self.app._image_store or self.app._image_seq)
        one.remove()
        two = self.app.display()
        self.assertIsNot(one, two)
        with patch.object(self.app, "_present_frame") as present:
            one.show(b"obsolete")
            present.assert_not_called()
            two.show(b"new")
            present.assert_called_once_with(b"new")
        self.assertIs(s.registry, self.app._widget_registry)
        self.assertEqual([w for w in s.registry if w.id == two.id], [two])
        self.app.ImageWidget().setImage(b"img")
        self.app.clear_widgets()
        self.assertFalse(s.registry or self.app._image_seq or self.app._image_store)
        self.assertFalse(s.apply("first", "click", True)[0])
        third = self.app.display()
        conn = http.client.HTTPConnection("127.0.0.1", s.port, timeout=2)
        self.addCleanup(conn.close)
        conn.request("GET", "/api/widgets")
        body = json.loads(conn.getresponse().read())
        self.assertEqual(body["tree"]["children"][0]["node"]["id"], third.id)
        self.assertEqual(third.id, "third")


if __name__ == "__main__":
    unittest.main()
