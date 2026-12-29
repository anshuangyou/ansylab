"""Host tests for serial framing, exported measurements and inference errors."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch


class DataIntegrityTest(unittest.TestCase):
    def setUp(self):
        self.bridge, self.native = Mock(), Mock()
        self.bridge.sessionGen.return_value = 1
        self.bridge.shouldStop.return_value = False
        self.bridge.serialOpen.return_value = ""
        self.queue = bytearray()
        self.bridge.serialRead.side_effect = self.read_bytes
        self.bridge.serialAvailable.side_effect = lambda: len(self.queue)
        self.bridge.serialStats.side_effect = lambda: json.dumps({"pending": len(self.queue)})
        java = types.ModuleType("java")
        java.jclass = lambda n: self.native if n.endswith("NativeCamera") else self.bridge
        path = Path(__file__).resolve().parents[2] / "main/python/ansylab.py"
        spec = importlib.util.spec_from_file_location("api_under_test", path)
        self.app = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, java=java, numpy=Mock(), cv2=Mock()):
            spec.loader.exec_module(self.app)
        self.app._bind_session()
        self.port = self.app.Serial()

    def read_bytes(self, n):
        chunk = self.queue[:n]
        del self.queue[:n]
        return bytes(chunk)

    def test_line_preserves_remaining_binary_and_pending_stats(self):
        self.queue.extend(b"ok\r\n\x00\xff\nmore")
        self.assertEqual(self.port.read_line(), "ok\r\n")
        self.assertEqual(self.port.available, 7)
        self.assertEqual(self.port.stats()["pending"], 7)
        self.queue.extend(b"!")
        self.assertEqual(self.port.read(3), b"\x00\xff\n")
        self.assertEqual(self.port.read(32), b"more!")
        self.assertEqual(self.port.available, 0)

    def test_cap_multiple_lines_and_utf8_across_native_reads(self):
        self.queue.extend("abcdefghi\n你好\nlast\n".encode())
        self.assertEqual(self.port.read_line(max_bytes=0), "")
        self.assertEqual(self.port.read_line(max_bytes=4), "abcd")
        self.assertEqual(self.port.read_line(max_bytes=4), "efgh")
        self.assertEqual(self.port.read_line(max_bytes=2), "i\n")
        self.bridge.serialRead.side_effect = lambda n: self.read_bytes(min(n, 2))
        self.assertEqual(self.port.read_line(), "你好\n")
        self.assertEqual(self.port.read_line(), "last\n")
        self.assertEqual(self.port.read_line(timeout_ms=5), "")

    def test_no_read_ahead_leaks_across_flush_or_reopen(self):
        self.port.open()
        for _ in range(2):
            self.queue.extend(b"first\ntrailing")
            self.assertEqual(self.port.read_line(), "first\n")
            if _ == 0:
                self.port.flush_input()
            else:
                self.port.close()
                self.port.open()
            self.assertEqual(self.port.read(256), b"")

    def test_close_and_drain_returns_pending_and_native_bytes_once(self):
        self.port.open()
        self.queue.extend(b"head\n\xff\x00")
        self.assertEqual(self.port.read_line(), "head\n")
        self.queue.extend(b"tail")
        self.bridge.serialCloseAndDrain.side_effect = lambda: self.read_bytes(len(self.queue))
        self.bridge.shouldStop.return_value = True
        self.assertEqual(self.port.close_and_drain(), b"\xff\x00tail")
        self.assertEqual(self.port.close_and_drain(), b"")
        self.bridge.serialCloseAndDrain.assert_called_once_with()
        self.assertEqual(self.port.available, 0)

    def test_retired_port_cannot_drain_new_session(self):
        self.port.open()
        self.bridge.sessionGen.return_value = 2
        self.assertEqual(self.port.close_and_drain(), b"")
        self.bridge.serialCloseAndDrain.assert_not_called()

    def test_serial_subclass_takes_over_the_same_connection(self):
        class OtherPort(self.app.Serial):
            pass

        self.port.open()
        other = OtherPort()
        other.open()
        for stale in (self.port, self.app.Serial()):
            self.assertTrue(stale.set_dtr(False))
            with self.assertRaises(RuntimeError):
                stale.write(b"stale")
            stale.close()
        self.bridge.serialSetDtr.assert_not_called()
        self.bridge.serialWrite.assert_not_called()
        self.bridge.serialClose.assert_not_called()
        other.close()
        self.bridge.serialClose.assert_called_once()

    def test_only_current_port_can_read_or_toggle_control_lines(self):
        self.bridge.serialIsOpen.return_value = True
        self.bridge.serialSetDtr.return_value = self.bridge.serialSetRts.return_value = ""
        self.bridge.serialCtrlLines.return_value = "1,0"
        self.port.open()
        active = self.app.Serial(index=1)
        active.open()

        def inactive(port):
            self.assertFalse(port.is_open)
            self.assertTrue(port.set_dtr(True))
            self.assertTrue(port.set_rts(False))
            self.assertEqual(port.ctrl_lines, ())

        inactive(self.port)
        inactive(self.app.Serial())
        self.bridge.serialSetDtr.assert_not_called()
        self.bridge.serialSetRts.assert_not_called()
        self.bridge.serialCtrlLines.assert_not_called()
        self.assertTrue(active.is_open)
        self.assertEqual(active.set_dtr(True), "")
        self.assertEqual(active.set_rts(False), "")
        self.assertEqual(active.ctrl_lines, (True, False))
        self.bridge.sessionGen.return_value = 2
        inactive(active)
        self.bridge.serialSetDtr.assert_called_once_with(True)
        self.bridge.serialSetRts.assert_called_once_with(False)
        self.bridge.serialCtrlLines.assert_called_once_with()

    def test_bgr_reuses_compatible_buffer_and_never_returns_stale_pixels(self):
        try:
            import cv2
            import numpy as np
        except ImportError:
            self.skipTest("requires numpy and opencv")
        self.app.cv2, self.app.np = cv2, np
        rgba = np.arange(24, dtype=np.uint8).reshape(2, 3, 4)
        self.app._view = Mock(return_value=rgba)
        camera = self.app.Camera()
        camera._opened = True
        self.native.takeFrame.return_value = (42, 100, 3, 2, 90, 12, 1)
        expected = np.rot90(rgba, -1)[:, :, 2::-1]
        dst = np.zeros((3, 4, 3), dtype=np.uint8)[:, :2]
        self.assertIs(camera.read_into(dst), dst)
        np.testing.assert_array_equal(dst, expected)
        readonly = np.zeros_like(expected)
        readonly.flags.writeable = False
        for bad in (np.zeros((2, 3, 3), np.uint8), np.zeros((3, 2), np.uint8),
                    np.zeros((3, 2, 3), np.float32), readonly, np.zeros_like(expected)[:, ::-1]):
            with camera.frame() as frame:
                output = frame.bgr(bad)
                self.assertIsNot(output, bad)
                np.testing.assert_array_equal(output, expected)
            np.testing.assert_array_equal(camera.read_into(bad), expected)
            self.assertFalse(bad.any())
        self.assertEqual(self.native.releaseFrame.call_count, 11)

    def test_flush_only_discards_data_present_at_entry(self):
        self.port.open()
        self.queue.extend(b"x" * 5000)

        def refill(limit):
            self.assertLessEqual(self.bridge.serialRead.call_count, 2)
            chunk = self.read_bytes(limit)
            self.queue.extend(b"later")
            return chunk

        self.bridge.serialRead.side_effect = refill
        self.port.flush_input()
        self.assertEqual(self.queue, b"laterlater")

    def test_flush_honours_stop_during_continuous_input(self):
        self.port.open()
        self.queue.extend(b"x" * 5000)

        def stop(limit):
            self.bridge.shouldStop.return_value = True
            return self.read_bytes(limit)

        self.bridge.serialRead.side_effect = stop
        with self.assertRaises(KeyboardInterrupt):
            self.port.flush_input()
        self.assertEqual(self.bridge.serialRead.call_count, 1)

    def test_csv_auto_names_survive_clock_collision(self):
        with tempfile.TemporaryDirectory() as root:
            self.bridge.dataRoot.return_value = root
            paths = []
            with patch.object(self.app.time, "time", return_value=12345.678), \
                    patch.object(self.app.time, "strftime", return_value="same"):
                for i in range(3):
                    p = self.app.Plot(str(i))
                    p.push(i)
                    paths.append(Path(p.export_csv()))
            self.assertEqual(len(set(paths)), 3)
            for i, path in enumerate(paths):
                self.assertEqual(path.read_text("utf-8").splitlines()[-1], "0,%.6f" % i)

    def test_confidence_and_iou_are_scoped_to_one_detection(self):
        yolo = self.app.YOLO.__new__(self.app.YOLO)
        yolo.conf, yolo.iou, yolo._nc = 0.25, 0.45, 1
        yolo._in_view = object()
        yolo._preprocess_native = lambda img: (1.0, 0, 0)
        image = types.SimpleNamespace(shape=(100, 100, 3))
        try:
            import numpy as np
        except ImportError:
            yolo._postprocess = Mock(return_value=[])
            self.bridge.yoloRunNative.return_value = b"valid"
            yolo.detect(image, conf=0.0, iou=0.9)
            self.assertEqual(yolo._postprocess.call_args.kwargs, {"conf": 0, "iou": 0.9})
        else:
            self.app.np = np
            self.bridge.yoloRunNative.return_value = np.array(
                [[30, 40], [30, 30], [40, 40], [40, 40], [0.90, 0.80]],
                dtype=np.float32).tobytes()
            self.assertEqual([len(yolo.detect(image, iou=v)) for v in [None, 0.9, None]], [1, 2, 1])
            self.assertEqual(len(yolo.detect(image, iou=0.9, conf=0.95)), 0)
            self.assertEqual(len(yolo.detect(image, iou=0.9, conf=0.0)), 2)
        self.assertEqual((yolo.conf, yolo.iou), (0.25, 0.45))

    def test_compact_candidates_distinguish_empty_fallback_and_damaged_results(self):
        yolo = self.app.YOLO.__new__(self.app.YOLO)
        yolo.conf, yolo.iou, yolo._nc = 0.25, 0.45, 80
        yolo._in_view, yolo._compact_output = object(), True
        yolo._preprocess_native = lambda img: (1.0, 0, 0)
        yolo._postprocess = Mock(return_value=["full"])
        img = types.SimpleNamespace(shape=(48, 64, 3))
        self.bridge.yoloCandidates.side_effect = [b"", b"truncated", None]
        self.assertEqual(yolo.detect(img, conf=0.0), [])
        self.bridge.yoloCandidates.assert_called_once_with(0.0, 80)
        self.bridge.yoloRunNative.assert_not_called()
        with self.assertRaisesRegex(RuntimeError, "候选"):
            yolo.detect(img)
        self.assertEqual(yolo.detect(img), ["full"])
        self.assertEqual(yolo.detect(img), ["full"])
        self.assertEqual(self.bridge.yoloCandidates.call_count, 3)
        self.assertEqual(self.bridge.yoloRunNative.call_count, 2)
        self.assertEqual(yolo.conf, 0.25)

    def test_compact_and_full_outputs_share_clipping_padding_and_nms(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest("requires numpy")
        self.app.np = np
        yolo = self.app.YOLO.__new__(self.app.YOLO)
        yolo.conf, yolo.iou, yolo._nc = 0.25, 0.45, 2
        yolo._in_view, yolo._compact_output = object(), True
        yolo._preprocess_native = lambda img: (2.0, 10, 20)
        img = types.SimpleNamespace(shape=(48, 64, 3))
        source = np.array([[25, 35, 48, 80, 0.90, 0.05],
                           [28, 37, 48, 80, 0.80, 0.07],
                           [60, 88, 20, 72, 0.01, 0.25],
                           [60, 80, 20, 25, 0.01, 0.12]], dtype=np.float32)
        expected = yolo._postprocess(source.T.copy().tobytes(), 2.0, 10, 20, 64, 48)
        self.assertEqual(len(expected), 2)
        compact = source[:3].copy()
        compact[:, 4] = [0, 0, 1]
        compact[:, 5] = [0.9, 0.8, 0.25]
        self.bridge.yoloCandidates.return_value = compact.tobytes()
        self.assertEqual(yolo.detect(img), expected)
        self.assertEqual(len(yolo.detect(img, iou=1.0)), 3)
        self.bridge.yoloRunNative.assert_not_called()

    def test_failed_inference_cannot_masquerade_as_no_detection(self):
        yolo = self.app.YOLO.__new__(self.app.YOLO)
        yolo._in_view = object()
        yolo.conf, yolo.iou = 0.25, 0.45
        yolo._preprocess_native = lambda img: (1.0, 0, 0)
        yolo._postprocess = Mock(return_value=[])
        img = types.SimpleNamespace(shape=(48, 64, 3))
        self.bridge.yoloRunNative.return_value = None
        with self.assertRaisesRegex(RuntimeError, "YOLO"):
            yolo.detect(img, conf=0.85)
        self.assertEqual(yolo.conf, 0.25)
        yolo._postprocess.assert_not_called()
        self.bridge.yoloRunNative.return_value = b"valid"
        self.assertEqual(yolo.detect(img), [])


if __name__ == "__main__":
    unittest.main()
