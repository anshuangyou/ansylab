"""蓝牙示例：扫描经典蓝牙 / BLE 设备，连接并收发数据。

支持：
  - 经典蓝牙 SPP（HC-05/06、ESP32 SPP 等）
  - BLE UART 预设：NUS（Nordic UART）与 FFE0/FFE1（HM-10 等）
  - BLE 通用：按指定写特征 / 通知特征收发
"""

from collections import deque
import time

import ansylab
from ansylab_bluetooth import (
    FFE0_SERVICE, FFE1_CHAR, NUS_NOTIFY, NUS_SERVICE, NUS_WRITE, SPP_UUID,
)

MODES = ["BLE UART · NUS", "BLE UART · FFE0", "BLE 通用", "经典 SPP"]
MAX_LOG_LINES = 80


class BluetoothDemo:
    def __init__(self):
        # ---------------- 页 1：连接与收发 ----------------
        self.status = ansylab.Label("就绪：先扫描并选择设备")
        self.scan_btn = ansylab.PushButton("扫描设备")
        self.bonded_btn = ansylab.PushButton("已配对")
        row_scan = ansylab.HBoxLayout()
        row_scan.addWidget(self.scan_btn, 1)
        row_scan.addWidget(self.bonded_btn, 1)

        self.mode_box = ansylab.ComboBox(items=MODES, index=0)
        row_mode = ansylab.HBoxLayout()
        row_mode.addWidget(ansylab.Label("模式"))
        row_mode.addWidget(self.mode_box, 1)

        self.device_box = ansylab.ComboBox(items=["（还没有设备，先点击扫描）"], index=0)
        row_dev = ansylab.HBoxLayout()
        row_dev.addWidget(ansylab.Label("设备"))
        row_dev.addWidget(self.device_box, 1)

        self.connect_btn = ansylab.PushButton("连接")
        self.connect_btn.setEnabled(False)
        row_conn = ansylab.HBoxLayout()
        row_conn.addWidget(self.connect_btn, 1)

        self.info = ansylab.Label("未连接")
        self.send_input = ansylab.LineEdit("", placeholder="输入要发送的文本")
        self.send_btn = ansylab.PushButton("发送")
        self.send_btn.setEnabled(False)
        row_send = ansylab.HBoxLayout()
        row_send.addWidget(self.send_input, 1)
        row_send.addWidget(self.send_btn)

        self.log_box = ansylab.TextBrowser("", max_height=150)
        main_page = ansylab.VBoxLayout()
        main_page.addWidget(self.status)
        main_page.addLayout(row_scan)
        main_page.addLayout(row_mode)
        main_page.addLayout(row_dev)
        main_page.addLayout(row_conn)
        main_page.addWidget(self.info)
        main_page.addLayout(row_send)
        main_page.addWidget(self.log_box)

        # ---------------- 页 2：参数 ----------------
        param_page = ansylab.VBoxLayout()

        link_box = ansylab.GroupBox("连接参数")
        form = ansylab.FormLayout(link_box)
        self.secure_sw = ansylab.Switch("经典 SPP 安全连接（需先配对）", False)
        self.mtu_sw = ansylab.Switch("BLE 连接后协商 MTU 247", True)
        self.auto_sw = ansylab.Switch("BLE 断线自动重连", True)
        self.pair_btn = ansylab.PushButton("配对选中设备")
        form.addRow("", self.secure_sw)
        form.addRow("", self.mtu_sw)
        form.addRow("", self.auto_sw)
        form.addRow("", self.pair_btn)
        param_page.addWidget(link_box)

        uuid_box = ansylab.GroupBox("BLE 通用模式 UUID（预设模式自动使用内置 UUID）")
        uuid_form = ansylab.FormLayout(uuid_box)
        self.service_edit = ansylab.LineEdit(NUS_SERVICE)
        self.write_edit = ansylab.LineEdit(NUS_WRITE)
        self.notify_edit = ansylab.LineEdit(NUS_NOTIFY)
        uuid_form.addRow("服务 UUID", self.service_edit)
        uuid_form.addRow("写特征 UUID", self.write_edit)
        uuid_form.addRow("通知特征 UUID", self.notify_edit)
        param_page.addWidget(uuid_box)
        param_page.addWidget(ansylab.Label(
            "NUS 预设：服务 6E400001，写入 6E400002，通知 6E400003。\n"
            "FFE0 预设：服务 FFE0，特征 FFE1 同时用于写入和通知。\n"
            "首次扫描/连接时才会申请附近的设备权限。"
        ))

        self.tabs = ansylab.TabWidget()
        self.tabs.addTab(main_page, "连接与收发")
        self.tabs.addTab(param_page, "参数")
        ansylab.root.addWidget(self.tabs)

        self.devices = []
        self.link = None
        self.link_kind = ""
        self.notify_uuid = ""
        self.write_uuid = ""
        self.lines = deque(maxlen=MAX_LOG_LINES)
        self._append_log("等待操作")

    # ------------------------------------------------------------------ 工具

    def _append_log(self, text):
        self.lines.append(str(text))
        self.log_box.setPlainText("\n".join(self.lines))
        print("[bt demo]", text)

    def _set_status(self, text):
        self.status.setText(str(text))

    @staticmethod
    def _format_rx(data):
        try:
            text = data.decode("utf-8")
            if any(ord(ch) < 32 and ch not in "\r\n\t" for ch in text):
                raise ValueError
            return text.replace("\n", "\\n").replace("\r", "\\r")
        except Exception:
            return "HEX " + data.hex(" ").upper()

    def _selected_address(self):
        index = self.device_box.currentIndex()
        if not self.devices or index < 0 or index >= len(self.devices):
            return ""
        return str(self.devices[index].get("address", ""))

    def _selected_mode(self):
        index = max(0, min(len(MODES) - 1, self.mode_box.currentIndex()))
        return index

    def _fill_devices(self, rows, empty_text):
        self.devices = list(rows)
        if not self.devices:
            self.device_box.set_items([empty_text], 0)
            self.connect_btn.setEnabled(False)
            return
        items = []
        for row in self.devices:
            name = row.get("name") or "未命名"
            kind = row.get("type", "?")
            rssi = row.get("rssi", -127)
            bonded = " 已配对" if row.get("bonded") else ""
            if "rssi" in row:
                items.append("%s [%s] %s · %d dBm%s" % (name, kind, row.get("address"), rssi, bonded))
            else:
                items.append("%s [%s] %s%s" % (name, kind, row.get("address"), bonded))
        self.device_box.set_items(items, 0)
        self.connect_btn.setEnabled(True)

    # ------------------------------------------------------------------ 操作

    def _scan(self, bonded=False):
        if self.link is not None:
            self._set_status("请先断开当前连接")
            return
        self.device_box.setEnabled(False)
        self.connect_btn.setEnabled(False)
        try:
            if bonded:
                self._set_status("读取已配对设备…")
                ansylab.sleep(0.05)
                rows = ansylab.Bluetooth.list()
                self._fill_devices(rows, "没有已配对设备")
                self._set_status("已配对设备 %d 个" % len(self.devices))
            else:
                self._set_status("正在扫描 4 秒（BLE + 经典蓝牙）…")
                ansylab.sleep(0.05)
                rows = ansylab.Bluetooth.scan(duration=4.0)
                self._fill_devices(rows, "未发现设备（请确认蓝牙已开启并在附近）")
                self._set_status("扫描完成，发现 %d 个设备" % len(self.devices))
        except PermissionError as exc:
            self._set_status("没有蓝牙权限：%s" % exc)
        except TimeoutError as exc:
            self._set_status("蓝牙权限/开启超时：%s" % exc)
        except Exception as exc:
            self._set_status("扫描失败：%s" % exc)
        finally:
            self.device_box.setEnabled(True)

    def _pair(self):
        addr = self._selected_address()
        if not addr:
            self._set_status("请先扫描并选择设备")
            return
        self._set_status("正在请求配对 %s（请在系统弹窗中确认）…" % addr)
        try:
            ansylab.Bluetooth.pair(addr, timeout_ms=20000)
            self._set_status("配对成功：%s" % addr)
            self._append_log("PAIR 成功 %s" % addr)
        except Exception as exc:
            self._set_status("配对失败：%s" % exc)

    def _connect(self):
        addr = self._selected_address()
        if not addr:
            self._set_status("请先扫描并选择设备")
            return
        mode = self._selected_mode()
        auto = bool(self.auto_sw.isChecked())
        self._set_status("正在连接 %s …" % addr)
        ansylab.sleep(0.05)
        try:
            if mode == 0 or mode == 1:
                preset = "nus" if mode == 0 else "ffe0"
                link = ansylab.BleUart(addr, preset=preset, auto_reconnect=auto)
                mtu = 247 if self.mtu_sw.isChecked() else None
                link.connect(mtu=mtu)
                self.link = link
                self.link_kind = "ble"
                self.notify_uuid = link.notify_uuid
                self.write_uuid = link.write_uuid
                self._append_log("CONNECT %s · BLE UART %s · MTU %d" % (addr, preset, link.mtu))
            elif mode == 2:
                link = ansylab.Ble(addr, auto_reconnect=auto)
                link.connect()
                if self.mtu_sw.isChecked():
                    link.request_mtu(247)
                service = self.service_edit.text().strip()
                write = self.write_edit.text().strip()
                notify = self.notify_edit.text().strip()
                link.subscribe(notify, True)
                self.link = link
                self.link_kind = "ble_generic"
                self.notify_uuid = notify
                self.write_uuid = write
                self._append_log("CONNECT %s · BLE 通用 · 服务 %s · MTU %d"
                                 % (addr, service, link.mtu))
            else:
                link = ansylab.BluetoothSerial(
                    addr, service_uuid=SPP_UUID, secure=bool(self.secure_sw.isChecked())
                )
                link.open()
                self.link = link
                self.link_kind = "spp"
                self.notify_uuid = ""
                self.write_uuid = ""
                self._append_log("CONNECT %s · 经典 SPP" % addr)
            self.connect_btn.setText("断开")
            self.send_btn.setEnabled(True)
            if self.link_kind == "spp":
                self.info.setText("已连接 %s · 经典 SPP" % addr)
            elif self.link_kind == "ble":
                self.info.setText("已连接 %s · BLE UART · MTU %d" % (addr, self.link.mtu))
            else:
                self.info.setText("已连接 %s · BLE 通用 · MTU %d" % (addr, self.link.mtu))
            self._set_status("连接成功")
        except PermissionError as exc:
            self._disconnect("没有蓝牙权限：%s" % exc)
        except TimeoutError as exc:
            self._disconnect("等待权限或开启蓝牙超时：%s" % exc)
        except Exception as exc:
            self._disconnect("连接失败：%s" % exc)

    def _disconnect(self, message="已断开"):
        if self.link is not None:
            try:
                self.link.close()
            except Exception:
                pass
            self.link = None
        self.link_kind = ""
        self.notify_uuid = ""
        self.write_uuid = ""
        self.connect_btn.setText("连接")
        self.send_btn.setEnabled(False)
        self.info.setText("未连接")
        self._set_status(message)

    def _send(self):
        if self.link is None:
            self._set_status("请先连接设备")
            return
        text = self.send_input.text()
        if not text:
            self._set_status("请输入要发送的文本")
            return
        try:
            if self.link_kind == "spp":
                n = self.link.write(text + "\n")
            elif self.link_kind == "ble":
                n = self.link.write(text)
            else:
                n = self.link.write(self.write_uuid, text, response=True)
            self._append_log("TX %d 字节: %s" % (n, text))
            self._set_status("已发送 %d 字节" % n)
        except Exception as exc:
            self._set_status("发送失败：%s" % exc)
            self._append_log("TX 失败：%s" % exc)

    def _poll_rx(self):
        if self.link is None:
            return
        try:
            if self.link_kind == "spp":
                if not self.link.is_open:
                    raise RuntimeError(self.link.last_error or "连接已断开")
                data = self.link.read(512, timeout_ms=0)
            elif self.link_kind == "ble":
                data = self.link.read(512, timeout_ms=0)
            else:
                data = self.link.recv(512, timeout_ms=0, characteristic=self.notify_uuid)
        except Exception as exc:
            self._append_log("RX 连接中断：%s" % exc)
            self._disconnect("连接已断开")
            return
        if data:
            self._append_log("RX: %s" % self._format_rx(data))

    # ------------------------------------------------------------------ 主循环

    def run(self):
        try:
            while ansylab.running():
                if self.scan_btn.clicked:
                    self._scan(False)
                elif self.bonded_btn.clicked:
                    self._scan(True)
                elif self.pair_btn.clicked:
                    self._pair()
                elif self.connect_btn.clicked:
                    if self.link is None:
                        self._connect()
                    else:
                        self._disconnect()
                elif self.send_btn.clicked:
                    self._send()
                self._poll_rx()
                ansylab.sleep(0.04)
        finally:
            self._disconnect("已停止")

    def close(self):
        self._disconnect("已关闭")


def main():
    if not ansylab.Bluetooth.available():
        ansylab.Label("本机没有蓝牙适配器", parent=ansylab.root)
        return
    BluetoothDemo().run()


if __name__ == "__main__":
    main()
