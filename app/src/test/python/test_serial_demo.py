"""Run the bundled serial assistant with a deterministic clock and an in-memory USB port."""
import importlib.util
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch


DEMO = Path(__file__).resolve().parents[2] / "main/assets/demo/serial/main.py"


class WidgetBase:
    def __init__(self, value=None):
        self.value = value
        self.clicked = self.submitted = False

    def show(self):
        pass

    def hide(self):
        pass


class LabelWidget(WidgetBase):
    def setText(self, value):
        self.value = str(value)

    def text(self):
        return "" if self.value is None else str(self.value)


class OutputWidget(WidgetBase):
    def __init__(self):
        super().__init__("")
        self.updates = 0
        self.peak = 0

    def setText(self, value):
        self.value = str(value)
        self.updates += 1
        self.peak = max(self.peak, len(str(value)))

    text = setText


class ButtonWidget(WidgetBase):
    def setText(self, value):
        self.value = value


class SwitchWidget(WidgetBase):
    def isChecked(self):
        return bool(self.value)

    def setChecked(self, v):
        self.value = bool(v)


class ComboWidget(WidgetBase):
    def __init__(self, items, index=0):
        items = list(items or [])
        index = max(0, min(int(index), len(items) - 1)) if items else 0
        super().__init__(items[index] if items else "")
        self._items = items
        self.index = index

    def currentIndex(self):
        return self.index

    def setCurrentIndex(self, i):
        self.index = int(i)
        if 0 <= self.index < len(self._items):
            self.value = self._items[self.index]

    def currentText(self):
        return self.value

    def items(self):
        return list(self._items)

    def set_items(self, items, index=0):
        self._items = list(items)
        self.index = int(index)
        self.value = self._items[self.index] if self._items else ""


class TextInputWidget(WidgetBase):
    def text(self):
        return "" if self.value is None else str(self.value)

    toPlainText = text

    def setText(self, value):
        self.value = str(value)

    setPlainText = setText


class SliderWidget:
    def __init__(self, value=0.0):
        self._val = value

    def value(self):
        return self._val

    def setValue(self, v):
        self._val = v


class Stub:
    """布局/容器占位：布局在网页与界面测试里不参与断言。"""

    def __init__(self, *args, **kwargs):
        pass

    def __getattr__(self, name):
        return lambda *a, **k: None


class SerialDemoTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name) / "apps/serial"
        self.directory.mkdir(parents=True)
        self.ms = 0
        self.attempts = []
        self.port_indices = []
        self.sent = []
        self.closed = []
        self.widgets = {}
        self.write_ok = True
        self.inbox = bytearray()
        self.dropped = 0
        self.outputs = []
        self.unsupported_baud = 921600
        self.on_open = lambda port: None
        case = self

        class Port:
            @staticmethod
            def list():
                return [{"name": "loopback"}]

            def __init__(self, baud, **kw):
                self.baud = baud
                case.port_indices.append(kw['index'])
                self.is_open = False

            def open(self):
                case.attempts.append((case.ms, self.baud))
                case.on_open(self)
                if self.baud == case.unsupported_baud:
                    return "unsupported baud"
                self.is_open = True
                return ""

            def close(self):
                case.closed.append(case.ms)
                self.is_open = False

            def set_dtr(self, enabled):
                pass

            set_rts = set_dtr

            def write(self, data):
                case.assertTrue(self.is_open)
                case.sent.append((case.ms, data.rstrip().decode("utf-8")))
                return len(data) if case.write_ok else -1

            def read(self, limit):
                case.assertTrue(self.is_open)
                data = bytes(case.inbox[:limit])
                del case.inbox[:limit]
                return data

            def stats(self):
                return {"drop": case.dropped}

        def label(text="", **kwargs):
            obj = LabelWidget(text)
            self.widgets[str(text)] = obj
            return obj

        def switch(text="", checked=False, **kwargs):
            obj = SwitchWidget(bool(checked))
            self.widgets[str(text)] = obj
            return obj

        def button(text="", **kwargs):
            obj = ButtonWidget(text)
            self.widgets[str(text)] = obj
            return obj

        combo_count = [0]

        def combo(items=None, index=0, **kwargs):
            obj = ComboWidget(items or [], index)
            n = combo_count[0]
            combo_count[0] += 1
            name = "串口" if n == 0 else ("波特率" if n == 1 else "combo%d" % n)
            self.widgets[name] = obj
            return obj

        def text_edit(text="", **kwargs):
            obj = TextInputWidget(str(text))
            if kwargs.get("placeholder"):
                self.widgets[str(kwargs["placeholder"])] = obj
            return obj

        def line_edit(text="", **kwargs):
            obj = TextInputWidget(str(text))
            if kwargs.get("placeholder"):
                self.widgets[str(kwargs["placeholder"])] = obj
            return obj

        def output(*args, **kwargs):
            obj = OutputWidget()
            self.outputs.append(obj)
            return obj

        def slider(orientation=0, **kwargs):
            return SliderWidget(float(kwargs.get("value", 0.0)))

        self.api = types.SimpleNamespace(
            Serial=Port, Label=label, Switch=switch, PushButton=button,
            ComboBox=combo, TextEdit=text_edit, LineEdit=line_edit,
            TextBrowser=output, Header=label, Slider=slider,
            Plot=lambda *a, **kw: Stub(), Horizontal=0, Vertical=1,
            VBoxLayout=Stub, HBoxLayout=Stub, FormLayout=Stub, GridLayout=Stub,
            GroupBox=Stub, TabWidget=Stub, root=Stub(),
            log=lambda message: None,
        )
        spec = importlib.util.spec_from_file_location("serial_demo", DEMO)
        self.demo = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"ansylab": self.api}):
            spec.loader.exec_module(self.demo)
        self.demo.app_dir = lambda: str(self.directory)
        self.demo.time = types.SimpleNamespace(
            monotonic=lambda: 400 + self.ms / 1000,
            strftime=lambda fmt: "12:00:00" if ":" in fmt else "20261227_120000",
        )

    def simulate(self, duration_ms, commands="", actions=None, period_ms=20):
        def running():
            if self.ms >= duration_ms:
                return False
            field = next(w for k, w in self.widgets.items() if k.startswith("每行一条"))
            field.value = commands
            self.widgets["发送序列"].clicked = self.ms == 0 and bool(commands)
            if actions:
                actions(self.ms, self.widgets)
            return True

        def sleep(seconds):
            self.ms += max(period_ms, round(seconds * 1000))

        self.api.running = running
        self.api.sleep = sleep
        self.demo.main()

    def test_switch_identical_devices_cancels_old_sequence(self):
        self.api.Serial.list = staticmethod(lambda: [{"name": "Ch34x 1a86:7523"}] * 2)

        def switch(ms, widgets):
            if ms == 20:
                widgets["串口"].index = 1

        self.simulate(100, "40:OLD", switch)
        self.assertEqual(self.port_indices, [0, 1])
        self.assertEqual(self.closed, [20])
        self.assertFalse(self.sent)

    def test_switch_during_reopen_prevents_stale_write(self):
        self.api.Serial.list = staticmethod(lambda: [{"name": "Ch34x 1a86:7523"}] * 2)

        def switch_during_open(port):
            if self.ms == 20:
                self.widgets["串口"].index = 1

        def reconfigure(ms, widgets):
            widgets["发送序列"].clicked = ms == 20
            if ms == 20:
                widgets["波特率"].value = "230400"

        self.on_open = switch_during_open
        self.simulate(100, "0:OLD", reconfigure)
        self.assertEqual(self.port_indices, [0, 0, 1])
        self.assertFalse(self.sent)

    def test_capture_switch_off(self):
        self.check_capture_end("off")

    def test_capture_reconfiguration(self):
        self.check_capture_end("reconfigure")

    def test_capture_disconnect(self):
        self.check_capture_end("disconnect")

    def test_capture_interrupt(self):
        self.check_capture_end("stop")

    def test_capture_normal_exit(self):
        self.check_capture_end("normal")

    def check_capture_end(self, reason):
        case = self
        active = []
        payload = b"\x00\xffTAIL\r\n" * 10000

        class Port(self.api.Serial):
            def open(self):
                active.append(self)
                case.dropped = 0
                return super().open()

            def close(self):
                case.inbox.clear()
                super().close()

            def close_and_drain(self):
                tail = bytes(case.inbox)
                self.close()
                return tail

        self.api.Serial = Port

        def receive(ms, widgets):
            if ms == 0:
                widgets["接收自动保存到文件"].value = True
                self.inbox.extend(b"head")
            if ms == 20:
                self.inbox.extend(payload)
                self.dropped = 123
                if reason == "off":
                    widgets["串口开关"].value = False
                elif reason == "reconfigure":
                    widgets["波特率"].value = "230400"
                elif reason == "disconnect":
                    active[-1].is_open = False
                elif reason == "stop":
                    raise KeyboardInterrupt

        if reason == "stop":
            with self.assertRaises(KeyboardInterrupt):
                self.simulate(40, actions=receive)
        else:
            self.simulate(40, actions=receive)
        folder = self.directory.parents[1] / "logs"
        (log,) = folder.glob("serial_rx_*.log")
        lines = log.read_text(encoding="utf-8").splitlines()
        saved = b"".join(bytes.fromhex(line.partition(" ")[2]) for line in lines
                         if line.startswith("[12:00:00] "))
        self.assertTrue(saved == b"head" + payload, f"saved={len(saved)} bytes")
        self.assertEqual(sum("丢失 123 字节" in line for line in lines), 1)
        self.assertFalse(self.inbox)
        self.assertFalse(any(p.is_open for p in active))

    def test_each_delay_precedes_its_own_command(self):
        self.simulate(400, "200:FIRST\n80:SECOND")
        self.assertEqual(self.sent, [(200, "FIRST"), (280, "SECOND")])
        self.assertEqual(self.attempts, [(0, 115200)])

    def test_zero_delay_and_default_gap(self):
        self.simulate(400, "0:FIRST\nSECOND")
        self.assertEqual(self.sent, [(0, "FIRST"), (300, "SECOND")])

    def test_close_wins_over_config_change_and_cancels_queue(self):
        def update(ms, widgets):
            if ms == 20:
                widgets["串口开关"].value = False
                widgets["波特率"].value = "230400"
            if ms == 60:
                widgets["串口开关"].value = True

        self.simulate(200, "100:OLD", update)
        self.assertEqual(self.attempts, [(0, 115200), (60, 230400)])
        self.assertEqual(self.closed, [20])
        self.assertFalse(self.sent)

    def test_failed_reconfiguration_waits_for_explicit_retry(self):
        def update(ms, widgets):
            if ms == 20:
                widgets["波特率"].value = "921600"
            if ms == 40:
                self.assertFalse(widgets["串口开关"].value)
                widgets["波特率"].value = "115200"
            if ms == 100:
                widgets["串口开关"].value = True

        self.simulate(240, "140:STALE", update)
        self.assertEqual(self.attempts, [(0, 115200), (20, 921600), (100, 115200)])
        self.assertEqual(self.closed, [20])
        self.assertFalse(self.sent)

    def test_close_during_open_does_not_reactivate_switch(self):
        def close_switch(port):
            self.widgets["串口开关"].value = False

        self.on_open = close_switch
        self.simulate(120, "0:DO_NOT_SEND")
        self.assertEqual(self.attempts, [(0, 115200)])
        self.assertFalse(self.widgets["串口开关"].value)
        self.assertEqual(self.closed, [0])
        self.assertFalse(self.sent)

    def test_failed_write_cancels_following_commands(self):
        self.write_ok = False
        self.simulate(100, "0:SETUP\n20:START")
        self.assertEqual(self.sent, [(0, "SETUP")])

    def check_stream(self, baud, period_ms, show_rx):
        self.unsupported_baud = None
        self.demo.load_settings = lambda: {"baud": str(baud), "show_rx": show_rx}
        duration = 20_000
        total = baud * duration // 10_000  # 8N1
        raw = (bytes(range(256)) * (total // 256 + 1))[:total]
        capacity = 256 * 1024

        def receive(ms, widgets):
            if ms == 0:
                widgets["接收自动保存到文件"].value = True
            start = ms * baud // 10_000
            end = (ms + period_ms) * baud // 10_000
            self.inbox.extend(raw[start:end])
            if len(self.inbox) > capacity:
                self.dropped += len(self.inbox) - capacity
                del self.inbox[:-capacity]

        self.simulate(duration, actions=receive, period_ms=period_ms)
        self.assertEqual(self.attempts, [(0, baud)])
        self.assertEqual(self.dropped, 0)
        self.assertFalse(self.inbox)
        folder = self.directory.parents[1] / "logs"
        (log,) = folder.glob("serial_rx_*.log")
        saved = bytearray()
        with log.open(encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("[12:00:00] "):
                    saved.extend(bytes.fromhex(line.partition(" ")[2]))
        self.assertTrue(saved == raw, f"input={len(raw)} bytes, saved={len(saved)} bytes")
        for widget in self.outputs:
            self.assertLessEqual(widget.peak, 8192)
            self.assertLessEqual(widget.updates, 1 + duration // 100)

    def test_460800_autosave_with_live_preview(self):
        self.check_stream(460800, 20, True)

    def test_921600_autosave_with_live_preview(self):
        self.check_stream(921600, 20, True)

    def test_921600_autosave_with_100ms_scheduling_and_hidden_preview(self):
        self.check_stream(921600, 100, False)

    def test_drop_count_visible_and_logged(self):
        def overflow(ms, widgets):
            if ms == 0:
                widgets["接收自动保存到文件"].value = True
                self.dropped = 123

        self.simulate(200, actions=overflow)
        self.assertIn("丢失 123 字节", self.widgets["正在扫描串口 ..."].value)
        folder = self.directory.parents[1] / "logs"
        (log,) = folder.glob("serial_rx_*.log")
        self.assertIn("丢失 123 字节", log.read_text(encoding="utf-8"))

    def test_fragmented_utf8_survives_batched_read(self):
        data = "温度".encode("utf-8")

        def receive(ms, widgets):
            if ms == 0:
                self.inbox.extend(data[:1])
            if ms == 20:
                self.inbox.extend(data[1:])

        self.simulate(200, actions=receive)
        self.assertIn("温度", self.outputs[0].value)
        self.assertNotIn("�", self.outputs[0].value)

    def test_invalid_saved_interval_does_not_start_sending(self):
        self.assertEqual(self.demo.saved_interval({"auto_ms": "300"}), 300)
        for value in (None, "broken", "NaN", "inf", -100, 4000):
            self.assertEqual(self.demo.saved_interval({"auto_ms": value}), 0)

    def test_invalid_measurements_do_not_interrupt_plot(self):
        points = []
        plot = Stub()
        plot.push = lambda *vals: points.append(vals)
        self.api.Plot = lambda *args, **kwargs: plot
        self.demo.load_settings = lambda: {"plot": True}
        self.inbox.extend(b"1,2\nnan,1\ninf,0\n1e60,1\n3,4\n")
        self.simulate(40)
        self.assertEqual(points, [(1, 2), (3, 4)])

    def test_export_keeps_same_second_log(self):
        def export(ms, widgets):
            widgets["导出日志到文件"].clicked = True

        self.simulate(40, actions=export)
        logs = self.directory.parents[1] / "logs"
        self.assertEqual(len(list(logs.glob("serial_*.log"))), 2)

    def test_write_error_disables_autosave(self):
        def enable(ms, widgets):
            if ms == 0:
                widgets["接收自动保存到文件"].value = True

        with patch.object(self.demo.os, "makedirs", side_effect=OSError("disk full")):
            self.simulate(200, actions=enable)
        self.assertFalse(self.widgets["接收自动保存到文件"].value)
        self.assertIn("disk full", self.outputs[0].value)


if __name__ == "__main__":
    unittest.main()
