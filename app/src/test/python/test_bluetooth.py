"""Host tests for the Bluetooth wrapper against a mocked Android bridge."""

import importlib
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch


SOURCE = Path(__file__).resolve().parents[2] / "main/python"
ADDR = "AA:BB:CC:DD:EE:FF"


class BluetoothTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        b = self.bridge = Mock()
        b.appFilesDir.return_value = folder.name
        b.shouldStop.return_value = False
        b.sessionGen.return_value = 41
        b.webEnabled.return_value = False
        b.bluetoothAvailable.return_value = True
        b.bluetoothEnabled.return_value = True
        b.ensureBluetoothPermissions.return_value = "granted"
        b.ensureBluetoothEnabled.return_value = "enabled"
        b.bluetoothScan.return_value = "[]"
        b.bluetoothList.return_value = "[]"
        b.bluetoothPair.return_value = ""
        b.bluetoothOpenClassic.return_value = ""
        b.bluetoothClassicActive.return_value = True
        b.bluetoothClassicConnected.return_value = True
        b.bluetoothClassicError.return_value = ""
        b.bluetoothClassicWrite.return_value = ""
        b.bluetoothClassicRead.return_value = b""
        b.bluetoothClassicAvailable.return_value = 0
        b.bluetoothClassicStats.return_value = json.dumps({"connected": True, "available": 0})
        b.bluetoothOpenBle.return_value = ""
        b.bluetoothBleActive.return_value = True
        b.bluetoothBleConnected.return_value = True
        b.bluetoothBleError.return_value = ""
        b.bluetoothBleServices.return_value = "[]"
        b.bluetoothBleRead.return_value = b""
        b.bluetoothBleWrite.return_value = ""
        b.bluetoothBleSubscribe.return_value = ""
        b.bluetoothBleRecv.return_value = b""
        b.bluetoothBleMtu.return_value = 23
        b.bluetoothBleRequestMtu.return_value = ""
        java = types.ModuleType("java")
        java.jclass = lambda name: b
        modules = patch.dict(sys.modules, {"java": java, "cv2": Mock(), "numpy": Mock()})
        modules.start()
        self.addCleanup(modules.stop)
        path = patch.object(sys, "path", [str(SOURCE), *sys.path])
        path.start()
        self.addCleanup(path.stop)
        for name in ("runner", "ansylab", "ansylab_bluetooth", "ansylab_microphone", "ansylab_speaker"):
            sys.modules.pop(name, None)
        self.app = importlib.import_module("ansylab")
        self.bt = importlib.import_module("ansylab_bluetooth")
        self.app._bind_session()

    def test_exports_and_available(self):
        for name in ("Bluetooth", "BluetoothSerial", "Ble", "BleUart"):
            self.assertIn(name, self.app.__all__)
            self.assertIs(getattr(self.app, name), getattr(self.bt, name))
        self.assertTrue(self.app.Bluetooth.available())
        self.bridge.ensureBluetoothPermissions.assert_not_called()

    def test_scan_permission_validation_and_filter(self):
        devices = [
            {"name": "AnsyLab-ESP32-BLE", "address": ADDR, "rssi": -50, "type": "ble", "bonded": False},
            {"name": "Other", "address": "11:22:33:44:55:66", "rssi": -80, "type": "classic", "bonded": False},
        ]
        self.bridge.bluetoothScan.return_value = json.dumps(devices)
        rows = self.app.Bluetooth.scan(
            duration=2, service_uuids=["ffe0"], name_prefix="ansy"
        )
        self.bridge.ensureBluetoothPermissions.assert_called_once_with(True, 60000)
        self.bridge.bluetoothScan.assert_called_once_with(
            41, 2000, json.dumps(["0000FFE0-0000-1000-8000-00805F9B34FB"])
        )
        self.assertEqual([r["name"] for r in rows], ["AnsyLab-ESP32-BLE"])
        for bad in (0, 31, float("nan")):
            with self.assertRaises(ValueError):
                self.app.Bluetooth.scan(duration=bad)
        with self.assertRaises(ValueError):
            self.app.Bluetooth.scan(service_uuids=["not-a-uuid"])

    def test_permission_and_enable_failures(self):
        self.bridge.ensureBluetoothPermissions.return_value = "denied"
        with self.assertRaises(PermissionError):
            self.app.Bluetooth.scan(1.0)
        self.bridge.ensureBluetoothPermissions.return_value = "timeout"
        with self.assertRaises(TimeoutError):
            self.app.Bluetooth.list()
        self.bridge.ensureBluetoothPermissions.return_value = "granted"
        self.bridge.ensureBluetoothEnabled.return_value = "disabled"
        with self.assertRaisesRegex(RuntimeError, "蓝牙未开启"):
            self.app.Bluetooth.list()
        self.bridge.bluetoothAvailable.return_value = False
        with self.assertRaises(RuntimeError):
            self.app.Bluetooth.list()

    def test_list_pair_and_errors(self):
        self.bridge.bluetoothList.return_value = json.dumps(
            [{"name": "HC-05", "address": ADDR, "type": "classic", "bonded": True}]
        )
        self.assertEqual(self.app.Bluetooth.list()[0]["name"], "HC-05")
        self.assertTrue(self.app.Bluetooth.pair("aa:bb:cc:dd:ee:ff", timeout_ms=5000))
        self.bridge.bluetoothPair.assert_called_once_with(41, ADDR, 5000)
        self.bridge.bluetoothPair.return_value = "配对超时"
        with self.assertRaisesRegex(RuntimeError, "配对超时"):
            self.app.Bluetooth.pair(ADDR)
        with self.assertRaises(ValueError):
            self.app.Bluetooth.pair("bad")

    def test_classic_serial_open_rw_read_line_and_close(self):
        bt = self.app.BluetoothSerial("aa:bb:cc:dd:ee:ff", secure=False, timeout_ms=3000)
        self.assertEqual(bt.address, ADDR)
        self.assertIs(bt.open(), bt)
        self.bridge.bluetoothOpenClassic.assert_called_once_with(
            41, ADDR, self.bt.SPP_UUID, False, 3000
        )
        self.assertTrue(bt.is_open)
        self.assertEqual(bt.write("hello"), 5)
        self.bridge.bluetoothClassicWrite.assert_called_once_with(b"hello")
        self.bridge.bluetoothClassicRead.return_value = b"hello\n"
        self.assertEqual(bt.read_line(timeout_ms=1000), "hello\n")
        self.bridge.bluetoothClassicWrite.return_value = "写入失败"
        with self.assertRaisesRegex(RuntimeError, "写入失败"):
            bt.write("x")
        self.bridge.bluetoothClassicConnected.return_value = False
        self.bridge.bluetoothClassicError.return_value = "连接已断开"
        with self.assertRaisesRegex(RuntimeError, "连接已断开"):
            bt.write("x")
        self.bridge.bluetoothClassicConnected.return_value = True
        self.bridge.bluetoothClassicError.return_value = ""
        bt.reconnect()
        self.assertEqual(self.bridge.bluetoothOpenClassic.call_count, 2)
        self.bridge.bluetoothCloseClassic.reset_mock()
        bt.close()
        self.bridge.bluetoothCloseClassic.assert_called_once_with()
        bt.close()
        self.bridge.bluetoothCloseClassic.assert_called_once_with()

    def test_classic_read_line_waits_and_keeps_pending_remainder(self):
        bt = self.app.BluetoothSerial(ADDR)
        bt.open()
        self.bridge.bluetoothClassicRead.side_effect = [b"par", b"tial\nrest", b""]
        self.assertEqual(bt.read_line(timeout_ms=500), "partial\n")
        self.assertEqual(bt.read(64), b"rest")
        calls = self.bridge.bluetoothClassicRead.call_args_list
        self.assertEqual([len(c.args) for c in calls], [2, 2, 2])
        self.assertEqual(calls[0].args[1], 20)
        self.assertGreater(calls[1].args[1], 0)
        bt.close()

    def test_bleuart_write_validates_timeout(self):
        uart = self.app.BleUart(ADDR)
        uart.connect()
        with self.assertRaises(ValueError):
            uart.write("x", timeout_ms=10)
        self.bridge.bluetoothBleWrite.assert_not_called()
        uart.close()

    def test_classic_open_failure_and_invalid_args(self):
        for kwargs in ({"address": "bad"}, {"address": ADDR, "timeout_ms": 0}):
            with self.assertRaises(ValueError):
                self.app.BluetoothSerial(**kwargs)
        self.bridge.bluetoothOpenClassic.return_value = "连接超时"
        bt = self.app.BluetoothSerial(ADDR)
        with self.assertRaisesRegex(RuntimeError, "连接超时"):
            bt.open()
        self.assertFalse(bt.is_open)

    def test_ble_generic_services_rw_notify_and_mtu(self):
        self.bridge.bluetoothBleServices.return_value = json.dumps([{
            "uuid": self.bt.FFE0_SERVICE,
            "characteristics": [{"uuid": self.bt.FFE1_CHAR, "properties": 0x1E}],
        }])
        ble = self.app.Ble("aa:bb:cc:dd:ee:ff")
        self.assertIs(ble.connect(), ble)
        self.bridge.bluetoothOpenBle.assert_called_once_with(41, ADDR, 10000)
        self.assertTrue(ble.is_connected)
        services = ble.services()
        self.assertEqual(services[0]["uuid"], self.bt.FFE0_SERVICE)
        self.assertEqual(
            set(services[0]["characteristics"][0]["properties"]),
            {"read", "write", "write_no_response", "notify"},
        )
        self.bridge.bluetoothBleRead.return_value = b"abc"
        self.assertEqual(ble.read("ffe1", timeout_ms=500), b"abc")
        self.bridge.bluetoothBleRead.assert_called_once_with(self.bt.FFE1_CHAR, 500)
        self.assertEqual(ble.write("ffe1", "xy", response=True, timeout_ms=300), 2)
        self.bridge.bluetoothBleWrite.assert_called_once_with(
            self.bt.FFE1_CHAR, b"xy", True, 300
        )
        self.assertIs(ble.subscribe("ffe1"), ble)
        self.bridge.bluetoothBleSubscribe.assert_called_once_with(self.bt.FFE1_CHAR, True, 2000)
        self.bridge.bluetoothBleRecv.return_value = b"notify"
        self.assertEqual(ble.recv(64, timeout_ms=100), b"notify")
        self.bridge.bluetoothBleRecv.assert_called_once_with(self.bt.FFE1_CHAR, 64, 100)
        self.bridge.bluetoothBleMtu.return_value = 247
        self.bridge.bluetoothBleRequestMtu.return_value = ""
        self.assertEqual(ble.request_mtu(247), 247)
        self.bridge.bluetoothBleRequestMtu.assert_called_once_with(247, 2000)
        with self.assertRaises(ValueError):
            ble.request_mtu(10)
        ble.close()
        self.bridge.bluetoothCloseBle.assert_called_once_with()

    def test_ble_connect_failure_and_133_retry(self):
        self.bridge.bluetoothOpenBle.side_effect = ["GATT 连接失败（状态 133）", ""]
        ble = self.app.Ble(ADDR)
        with patch.object(self.app, "sleep") as sleep:
            ble.connect()
            sleep.assert_called_once_with(0.4)
        self.assertEqual(self.bridge.bluetoothOpenBle.call_count, 2)
        self.bridge.bluetoothOpenBle.side_effect = None
        self.bridge.bluetoothOpenBle.return_value = "连接超时"
        with self.assertRaisesRegex(RuntimeError, "连接超时"):
            self.app.Ble(ADDR).connect()

    def test_bleuart_presets_chunking_and_reconnect(self):
        with self.assertRaises(ValueError):
            self.app.BleUart(ADDR, preset="bad")
        with self.assertRaises(ValueError):
            self.app.BleUart(ADDR, preset=None)
        uart = self.app.BleUart(ADDR, preset="ffe0", auto_reconnect=False)
        self.assertEqual(uart.service_uuid, self.bt.FFE0_SERVICE)
        self.assertEqual(uart.write_uuid, self.bt.FFE1_CHAR)
        self.assertEqual(uart.notify_uuid, self.bt.FFE1_CHAR)
        uart.connect(mtu=247)
        self.bridge.bluetoothBleRequestMtu.assert_called_once_with(247, 2000)
        self.bridge.bluetoothBleSubscribe.assert_called_once_with(self.bt.FFE1_CHAR, True, 2000)
        self.bridge.bluetoothBleMtu.return_value = 23
        self.assertEqual(uart.write(b"0123456789" * 5), 50)
        writes = [call.args[1] for call in self.bridge.bluetoothBleWrite.call_args_list]
        self.assertEqual([len(w) for w in writes], [20, 20, 10])
        self.assertTrue(all(call.args[0] == self.bt.FFE1_CHAR for call in self.bridge.bluetoothBleWrite.call_args_list))
        self.assertTrue(all(call.args[2] is False for call in self.bridge.bluetoothBleWrite.call_args_list))

        self.bridge.bluetoothOpenBle.reset_mock()
        self.bridge.bluetoothCloseBle.reset_mock()
        uart.reconnect()
        self.bridge.bluetoothCloseBle.assert_called_once_with()
        self.bridge.bluetoothOpenBle.assert_called_once_with(41, ADDR, 10000)
        self.assertEqual(self.bridge.bluetoothBleSubscribe.call_count, 2)
        self.assertEqual(self.bridge.bluetoothBleRequestMtu.call_count, 2)
        uart.close()

    def test_bleuart_read_line_buffers_remaining_bytes(self):
        uart = self.app.BleUart(ADDR, preset="nus")
        uart.connect()
        self.bridge.bluetoothBleRecv.side_effect = [b"first\nta", b"il"]
        self.assertEqual(uart.read_line(timeout_ms=500), "first\n")
        self.assertEqual(uart.read(16, timeout_ms=0), b"tail")
        uart.close()

    def test_ble_auto_reconnect_retries_after_disconnect(self):
        state = {"connected": True}
        self.bridge.bluetoothBleConnected.side_effect = lambda: state["connected"]

        def reopen(*args):
            state["connected"] = True
            return ""

        self.bridge.bluetoothOpenBle.side_effect = reopen
        uart = self.app.BleUart(ADDR, preset="nus", auto_reconnect=True)
        uart.connect()
        state["connected"] = False
        self.assertEqual(uart.write("hello"), 5)
        self.assertEqual(self.bridge.bluetoothOpenBle.call_count, 2)
        self.assertEqual(self.bridge.bluetoothBleSubscribe.call_count, 2)
        uart.close()

    def test_auto_release_on_script_exit(self):
        self.app._track(self.app.BluetoothSerial(ADDR))
        self.app._track(self.app.Ble(ADDR))
        self.app._close_all()
        self.assertEqual(self.bridge.bluetoothCloseClassic.call_count, 1)
        self.assertEqual(self.bridge.bluetoothCloseBle.call_count, 1)


if __name__ == "__main__":
    unittest.main()
