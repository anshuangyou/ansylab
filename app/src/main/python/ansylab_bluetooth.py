"""蓝牙 API：经典 SPP 串口与 BLE GATT / BleUart。"""

import json
import math
import re
import time
import uuid as _uuidlib

import ansylab as _app

_PERMISSION_TIMEOUT_MS = 60000
_ENABLE_TIMEOUT_MS = 60000
_ADDRESS_RE = re.compile(r"^[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5}$")

SPP_UUID = "00001101-0000-1000-8000-00805F9B34FB"
NUS_SERVICE = "6E400001-B5A3-F393-E0A9-E50E24DCCA9E"
NUS_WRITE = "6E400002-B5A3-F393-E0A9-E50E24DCCA9E"
NUS_NOTIFY = "6E400003-B5A3-F393-E0A9-E50E24DCCA9E"
FFE0_SERVICE = "0000FFE0-0000-1000-8000-00805F9B34FB"
FFE1_CHAR = "0000FFE1-0000-1000-8000-00805F9B34FB"


def _address(value):
    if isinstance(value, dict):
        value = value.get("address", "")
    text = str(value).strip().upper()
    if not _ADDRESS_RE.match(text):
        raise ValueError("蓝牙地址格式应为 AA:BB:CC:DD:EE:FF")
    return text


def _uuid(value):
    raw = str(value).strip()
    if len(raw) == 4:
        raw = "0000" + raw + "-0000-1000-8000-00805F9B34FB"
    elif len(raw) == 8:
        raw = raw + "-0000-1000-8000-00805F9B34FB"
    try:
        return str(_uuidlib.UUID(raw)).upper()
    except (ValueError, AttributeError):
        raise ValueError("UUID 格式无效: %r" % (value,))


def _timeout(value, name="timeout_ms", minimum=100, maximum=120000):
    try:
        value = int(float(value))
    except (TypeError, ValueError, OverflowError):
        raise ValueError("%s 必须是数字" % name)
    if not minimum <= value <= maximum:
        raise ValueError("%s 须在 %d 至 %d 之间" % (name, minimum, maximum))
    return value


def _json_response(raw, default):
    try:
        data = json.loads(str(raw))
    except Exception as exc:
        raise RuntimeError("蓝牙返回数据解析失败: %s" % exc)
    if isinstance(data, dict) and data.get("error"):
        raise RuntimeError(str(data["error"]))
    return data if data is not None else default


def _prepare(scan=False):
    """在首次扫描/连接时申请蓝牙权限并确认蓝牙已开启。"""
    _app._check_stop()
    if not bool(_app._Bridge.bluetoothAvailable()):
        raise RuntimeError("本机没有蓝牙适配器")
    status = str(_app._Bridge.ensureBluetoothPermissions(bool(scan), _PERMISSION_TIMEOUT_MS))
    if status == "cancelled":
        _app._check_stop()
        raise PermissionError("蓝牙权限申请已取消")
    if status == "timeout":
        raise TimeoutError("等待蓝牙权限超时")
    if status == "unavailable":
        raise RuntimeError("当前页面不可用，无法申请蓝牙权限")
    if status != "granted":
        need = "蓝牙扫描与连接权限" if scan else "蓝牙连接权限"
        raise PermissionError("未授予%s，请在系统设置中允许附近的设备权限" % need)
    _app._check_stop()
    enabled = str(_app._Bridge.ensureBluetoothEnabled(_ENABLE_TIMEOUT_MS))
    if enabled == "cancelled":
        _app._check_stop()
        raise RuntimeError("蓝牙开启请求已取消")
    if enabled == "timeout":
        raise TimeoutError("等待开启蓝牙超时")
    if enabled == "unavailable":
        raise RuntimeError("本机没有蓝牙适配器")
    if enabled != "enabled":
        raise RuntimeError("蓝牙未开启")
    _app._check_stop()


def _close_other_bluetooth(keep):
    for obj in list(_app._RESOURCES.values()):
        if obj is keep:
            continue
        if isinstance(obj, (BluetoothSerial, Ble)):
            try:
                obj.close()
            except Exception:
                pass


class Bluetooth:
    """蓝牙扫描、已配对设备与配对辅助。"""

    @staticmethod
    def available():
        """本机是否有蓝牙适配器（不申请权限）。"""
        return bool(_app._Bridge.bluetoothAvailable())

    @staticmethod
    def enabled():
        """蓝牙是否已开启；Android 12 及以上未授权时返回 False。"""
        return bool(_app._Bridge.bluetoothEnabled())

    @staticmethod
    def list():
        """返回已配对设备列表，每项包含 name / address / type / bonded。"""
        _prepare(False)
        return _json_response(_app._Bridge.bluetoothList(), [])

    @staticmethod
    def scan(duration=5.0, service_uuids=None, name_prefix=""):
        """同时扫描 BLE 与经典蓝牙设备，返回列表（按 RSSI 从高到低）。"""
        duration = float(duration)
        if not math.isfinite(duration) or not 0.2 <= duration <= 30.0:
            raise ValueError("duration 须在 0.2 至 30 秒之间")
        uuids = []
        if service_uuids:
            if isinstance(service_uuids, str):
                service_uuids = [service_uuids]
            uuids = [_uuid(u) for u in service_uuids]
        prefix = str(name_prefix or "").strip()
        _prepare(True)
        generation = _app._bound_generation()
        raw = _app._Bridge.bluetoothScan(
            generation, int(duration * 1000), json.dumps(uuids)
        )
        rows = _json_response(raw, [])
        if prefix:
            lower = prefix.lower()
            rows = [r for r in rows if str(r.get("name", "")).lower().startswith(lower)]
        return rows

    @staticmethod
    def pair(address, timeout_ms=15000):
        """发起系统配对并等待完成（可能需要在系统弹窗中确认）。"""
        addr = _address(address)
        timeout = _timeout(timeout_ms, "timeout_ms", 500, 120000)
        _prepare(False)
        err = str(_app._Bridge.bluetoothPair(_app._bound_generation(), addr, timeout))
        if err:
            raise RuntimeError("蓝牙配对失败：" + err)
        return True


class BluetoothSerial:
    """经典蓝牙 SPP（RFCOMM）串口。"""

    def __init__(self, address, service_uuid=SPP_UUID, secure=True, timeout_ms=10000):
        self.address = _address(address)
        self.service_uuid = _uuid(service_uuid)
        self.secure = bool(secure)
        self.timeout_ms = _timeout(timeout_ms)
        self._opened = False
        self._generation = None
        self._pending = bytearray()

    def _owns(self):
        return (
            self._opened
            and self._generation == int(_app._Bridge.sessionGen())
            and _app._RESOURCES.get(BluetoothSerial) is self
            and bool(_app._Bridge.bluetoothClassicActive())
        )

    def _check(self):
        _app._check_stop()
        if not self._opened:
            raise RuntimeError("蓝牙串口未打开")
        _app._check_owner(self)
        if not bool(_app._Bridge.bluetoothClassicActive()):
            raise RuntimeError("蓝牙串口已关闭或已切换到其他连接")
        if not bool(_app._Bridge.bluetoothClassicConnected()):
            error = str(_app._Bridge.bluetoothClassicError())
            raise RuntimeError(error or "蓝牙串口未连接")

    def open(self, timeout_ms=None):
        """连接经典蓝牙 SPP 设备并开始接收数据。"""
        if self._opened:
            self.close()
        timeout = _timeout(self.timeout_ms if timeout_ms is None else timeout_ms)
        _prepare(False)
        _close_other_bluetooth(self)
        err = str(_app._Bridge.bluetoothOpenClassic(
            _app._bound_generation(), self.address, self.service_uuid,
            self.secure, timeout,
        ))
        if err:
            raise RuntimeError("经典蓝牙连接失败：" + err)
        self._opened = True
        self._pending.clear()
        _app._track(self)
        _app.log("[ansylab] 蓝牙串口已连接 %s" % self.address)
        return self

    @property
    def is_open(self):
        return self._owns() and bool(_app._Bridge.bluetoothClassicConnected())

    @property
    def available(self):
        if not self._owns():
            return 0
        return len(self._pending) + int(_app._Bridge.bluetoothClassicAvailable())

    @property
    def last_error(self):
        if not self._opened:
            return ""
        return str(_app._Bridge.bluetoothClassicError())

    def write(self, data):
        """发送字节串或 str（UTF-8）。返回写入字节数。"""
        self._check()
        if isinstance(data, str):
            data = data.encode("utf-8")
        payload = bytes(data)
        err = str(_app._Bridge.bluetoothClassicWrite(payload))
        if err:
            raise RuntimeError("发送失败：" + err)
        return len(payload)

    def write_line(self, text, ending="\n"):
        return self.write(str(text) + ending)

    def _read_native(self, size, timeout_ms):
        return bytes(_app._Bridge.bluetoothClassicRead(size, timeout_ms))

    def read(self, max_bytes=256, timeout_ms=0):
        """读取字节。timeout_ms=0 非阻塞；>0 最多等待指定毫秒。"""
        self._check()
        size = int(max_bytes)
        if size <= 0:
            return b""
        timeout = _timeout(timeout_ms, "timeout_ms", 0, 120000)
        if self._pending:
            chunk = bytes(self._pending[:size])
            del self._pending[:len(chunk)]
            if len(chunk) < size:
                chunk += self._read_native(size - len(chunk), 0)
            return chunk
        return self._read_native(size, timeout)

    def read_text(self, max_bytes=256, timeout_ms=0, encoding="utf-8"):
        return self.read(max_bytes, timeout_ms).decode(encoding, errors="replace")

    def read_line(self, timeout_ms=1000, max_bytes=4096):
        """读到首个换行为止的文本，含换行；超时返回已读部分。"""
        self._check()
        limit = int(max_bytes)
        if limit <= 0:
            return ""
        deadline = time.monotonic() + float(timeout_ms) / 1000.0
        offset = 0
        while True:
            _app._check_stop()
            newline = self._pending.find(b"\n", offset, limit)
            if newline != -1:
                size = newline + 1
                break
            offset = len(self._pending)
            remaining = deadline - time.monotonic()
            if offset >= limit or remaining <= 0:
                size = min(offset, limit)
                break
            wait_ms = max(1, min(20, int(remaining * 1000)))
            chunk = self._read_native(min(limit - offset, 4096), wait_ms)
            if chunk:
                self._pending.extend(chunk)
            else:
                self._check()
        line = bytes(self._pending[:size])
        del self._pending[:size]
        return line.decode("utf-8", errors="replace")

    def read_until(self, timeout_ms=1000, max_bytes=4096):
        """持续读取，直到暂时没有新数据或超时。"""
        self._check()
        buf = bytearray()
        deadline = time.monotonic() + float(timeout_ms) / 1000.0
        idle = 0
        while time.monotonic() < deadline:
            _app._check_stop()
            chunk = self.read(max_bytes, timeout_ms=20)
            if chunk:
                buf.extend(chunk)
                idle = 0
            else:
                idle += 1
                if buf and idle > 5:
                    break
        return bytes(buf)

    def stats(self):
        try:
            data = json.loads(str(_app._Bridge.bluetoothClassicStats()))
            data["pending"] = int(data.get("available", 0)) + len(self._pending)
            return data
        except Exception:
            return {}

    def flush_input(self):
        self._check()
        self._pending.clear()
        while int(_app._Bridge.bluetoothClassicAvailable()) > 0:
            _app._check_stop()
            _app._Bridge.bluetoothClassicRead(4096, 0)

    def reconnect(self, timeout_ms=None):
        """断开后使用相同参数重新连接。"""
        _app._check_stop()
        self.close()
        return self.open(timeout_ms)

    def close(self):
        if _app._untrack(self):
            _app._Bridge.bluetoothCloseClassic()
        self._opened = False
        self._pending.clear()

    def __enter__(self):
        return self.open()

    def __exit__(self, *exc):
        self.close()
        return False

    def __repr__(self):
        return "<BluetoothSerial %s open=%s>" % (self.address, self.is_open)


class Ble:
    """BLE GATT 连接，按特征读写与订阅通知。"""

    def __init__(self, address, timeout_ms=10000, auto_reconnect=False):
        self.address = _address(address)
        self.timeout_ms = _timeout(timeout_ms)
        self.auto_reconnect = bool(auto_reconnect)
        self._opened = False
        self._generation = None
        self._subscribed = []
        self._mtu = None

    def _owns(self):
        return (
            self._opened
            and self._generation == int(_app._Bridge.sessionGen())
            and _app._RESOURCES.get(type(self)) is self
            and bool(_app._Bridge.bluetoothBleActive())
        )

    def _check(self):
        _app._check_stop()
        if not self._opened:
            raise RuntimeError("BLE 未连接")
        _app._check_owner(self)
        if not bool(_app._Bridge.bluetoothBleActive()):
            raise RuntimeError("BLE 连接已关闭或已切换到其他连接")
        if not bool(_app._Bridge.bluetoothBleConnected()):
            error = str(_app._Bridge.bluetoothBleError())
            raise RuntimeError(error or "BLE 未连接")

    @property
    def is_connected(self):
        return self._owns() and bool(_app._Bridge.bluetoothBleConnected())

    @property
    def mtu(self):
        if not self._owns():
            return 23
        return int(_app._Bridge.bluetoothBleMtu())

    @property
    def last_error(self):
        if not self._opened:
            return ""
        return str(_app._Bridge.bluetoothBleError())

    def connect(self, timeout_ms=None):
        """申请权限并连接 BLE 设备，完成服务发现后返回自身。"""
        if self._opened:
            self.close()
        timeout = _timeout(self.timeout_ms if timeout_ms is None else timeout_ms)
        _prepare(False)
        _close_other_bluetooth(self)
        err = ""
        for attempt in range(2):
            err = str(_app._Bridge.bluetoothOpenBle(
                _app._bound_generation(), self.address, timeout
            ))
            if not err or "133" not in err or attempt == 1:
                break
            _app.sleep(0.4)
        if err:
            raise RuntimeError("BLE 连接失败：" + err)
        self._opened = True
        self._subscribed = []
        _app._track(self)
        _app.log("[ansylab] BLE 已连接 %s" % self.address)
        return self

    open = connect

    def disconnect(self):
        if _app._untrack(self):
            _app._Bridge.bluetoothCloseBle()
        self._opened = False
        self._subscribed = []

    close = disconnect
    release = disconnect

    def reconnect(self, timeout_ms=None):
        _app._check_stop()
        self.close()
        return self.connect(timeout_ms)

    def services(self):
        """返回服务与特征列表；特征属性转换为可读名称列表。"""
        self._check()
        rows = _json_response(_app._Bridge.bluetoothBleServices(), [])
        names = {
            0x02: "read", 0x04: "write_no_response", 0x08: "write",
            0x10: "notify", 0x20: "indicate", 0x01: "broadcast",
            0x40: "signed_write",
        }
        result = []
        for svc in rows:
            chars = []
            for char in svc.get("characteristics", []):
                props = int(char.get("properties", 0))
                chars.append({
                    "uuid": char.get("uuid", ""),
                    "properties": [name for bit, name in names.items() if props & bit],
                })
            result.append({"uuid": svc.get("uuid", ""), "characteristics": chars})
        return result

    def request_mtu(self, mtu=247, timeout_ms=2000):
        self._check()
        mtu = int(mtu)
        if not 23 <= mtu <= 517:
            raise ValueError("MTU 须在 23 至 517 之间")
        timeout = _timeout(timeout_ms, "timeout_ms", 100, 60000)
        err = str(_app._Bridge.bluetoothBleRequestMtu(mtu, timeout))
        if err:
            raise RuntimeError("MTU 协商失败：" + err)
        return int(_app._Bridge.bluetoothBleMtu())

    def _with_auto(self, operation):
        try:
            return operation()
        except RuntimeError:
            if not (self.auto_reconnect and self._opened and not self.is_connected):
                raise
            self.reconnect()
            return operation()

    def read(self, characteristic, timeout_ms=2000):
        """读取特征值，返回 bytes。"""
        char_uuid = _uuid(characteristic)
        timeout = _timeout(timeout_ms, "timeout_ms", 100, 60000)

        def op():
            self._check()
            raw = _app._Bridge.bluetoothBleRead(char_uuid, timeout)
            if raw is None:
                raise RuntimeError("BLE 读取失败：" + str(_app._Bridge.bluetoothBleError()))
            return bytes(raw)

        return self._with_auto(op)

    def write(self, characteristic, data, response=True, timeout_ms=2000):
        """写特征值。response=True 等待设备确认；返回写入字节数。"""
        char_uuid = _uuid(characteristic)
        if isinstance(data, str):
            data = data.encode("utf-8")
        payload = bytes(data)
        timeout = _timeout(timeout_ms, "timeout_ms", 100, 60000)

        def op():
            self._check()
            err = str(_app._Bridge.bluetoothBleWrite(
                char_uuid, payload, bool(response), timeout
            ))
            if err:
                raise RuntimeError("BLE 写入失败：" + err)
            return len(payload)

        return self._with_auto(op)

    def subscribe(self, characteristic, enable=True, timeout_ms=2000):
        """开启或关闭指定特征的通知。"""
        char_uuid = _uuid(characteristic)
        timeout = _timeout(timeout_ms, "timeout_ms", 100, 60000)

        def op():
            self._check()
            err = str(_app._Bridge.bluetoothBleSubscribe(
                char_uuid, bool(enable), timeout
            ))
            if err:
                raise RuntimeError("通知配置失败：" + err)
            if enable and char_uuid not in self._subscribed:
                self._subscribed.append(char_uuid)
            if not enable and char_uuid in self._subscribed:
                self._subscribed.remove(char_uuid)
            return self

        return self._with_auto(op)

    def unsubscribe(self, characteristic, timeout_ms=2000):
        return self.subscribe(characteristic, False, timeout_ms)

    def recv(self, max_bytes=256, timeout_ms=0, characteristic=None):
        """从通知缓冲读取字节；默认读取唯一已订阅的特征。"""
        size = int(max_bytes)
        if size <= 0:
            return b""
        timeout = _timeout(timeout_ms, "timeout_ms", 0, 120000)
        if characteristic is None:
            if len(self._subscribed) == 1:
                char_uuid = self._subscribed[0]
            elif not self._subscribed:
                raise RuntimeError("尚未订阅通知特征")
            else:
                raise ValueError("订阅了多个特征，请指定 characteristic")
        else:
            char_uuid = _uuid(characteristic)

        def op():
            self._check()
            return bytes(_app._Bridge.bluetoothBleRecv(char_uuid, size, timeout))

        return self._with_auto(op)

    def __enter__(self):
        return self.connect()

    def __exit__(self, *exc):
        self.close()
        return False

    def __repr__(self):
        return "<Ble %s connected=%s mtu=%d>" % (self.address, self.is_connected, self.mtu)


class BleUart(Ble):
    """基于 BLE GATT 的串口风格封装。

    支持预设：
      - nus：Nordic UART Service（6E400001 / 6E400002 / 6E400003）
      - ffe0：服务 FFE0，特征 FFE1 同时用于写入和通知（HM-10 等模块常见）
    也可显式传入 service_uuid / write_uuid / notify_uuid。
    """

    PRESETS = {
        "nus": (NUS_SERVICE, NUS_WRITE, NUS_NOTIFY),
        "ffe0": (FFE0_SERVICE, FFE1_CHAR, FFE1_CHAR),
        "hm10": (FFE0_SERVICE, FFE1_CHAR, FFE1_CHAR),
    }

    def __init__(self, address, preset="nus", service_uuid=None, write_uuid=None,
                 notify_uuid=None, timeout_ms=10000, auto_reconnect=False):
        key = str(preset).lower() if preset else None
        defaults = self.PRESETS.get(key) if key else None
        if key and defaults is None and service_uuid is None:
            raise ValueError("preset 应为 nus、ffe0 / hm10，或设为 None 并显式传入 UUID")
        if defaults:
            service_uuid = service_uuid or defaults[0]
            write_uuid = write_uuid or defaults[1]
            notify_uuid = notify_uuid or defaults[2]
        if not service_uuid or not write_uuid or not notify_uuid:
            raise ValueError("需要提供 service_uuid、write_uuid 和 notify_uuid")
        super().__init__(address, timeout_ms=timeout_ms, auto_reconnect=auto_reconnect)
        self.service_uuid = _uuid(service_uuid)
        self.write_uuid = _uuid(write_uuid)
        self.notify_uuid = _uuid(notify_uuid)
        self._rxbuf = bytearray()

    def connect(self, timeout_ms=None, mtu=None):
        if mtu is not None:
            mtu = int(mtu)
            if not 23 <= mtu <= 517:
                raise ValueError("MTU 须在 23 至 517 之间")
            self._mtu = mtu
        super().connect(timeout_ms)
        try:
            if self._mtu is not None:
                self.request_mtu(self._mtu)
            self.subscribe(self.notify_uuid, True)
        except Exception:
            self.close()
            raise
        return self

    open = connect

    def disconnect(self):
        super().disconnect()
        self._rxbuf.clear()

    close = disconnect
    release = disconnect

    def reconnect(self, timeout_ms=None):
        _app._check_stop()
        self.close()
        return self.connect(timeout_ms)

    def write(self, data, response=False, timeout_ms=2000, chunk=True):
        """发送数据；默认按当前 MTU 自动分包（无响应写）。"""
        if isinstance(data, str):
            data = data.encode("utf-8")
        payload = bytes(data)
        if not payload:
            return 0
        timeout = _timeout(timeout_ms, "timeout_ms", 100, 60000)

        def op():
            self._check()
            limit = max(1, int(_app._Bridge.bluetoothBleMtu()) - 3)
            step = limit if chunk else len(payload)
            if not chunk and len(payload) > limit:
                raise ValueError("单包长度 %d 超过当前 MTU 负载上限 %d" % (len(payload), limit))
            sent = 0
            while sent < len(payload):
                part = payload[sent:sent + step]
                err = str(_app._Bridge.bluetoothBleWrite(
                    self.write_uuid, part, bool(response), timeout
                ))
                if err:
                    raise RuntimeError("BLE 写入失败：" + err)
                sent += len(part)
            return len(payload)

        return self._with_auto(op)

    def read(self, max_bytes=256, timeout_ms=0):
        """从通知缓冲读取数据（优先返回 read_line 预读的部分）。"""
        size = int(max_bytes)
        if size <= 0:
            return b""
        if self._rxbuf:
            chunk = bytes(self._rxbuf[:size])
            del self._rxbuf[:len(chunk)]
            if len(chunk) >= size:
                return chunk
            rest = self._recv_notify(size - len(chunk), timeout_ms)
            return chunk + rest
        return self._recv_notify(size, timeout_ms)

    def _recv_notify(self, size, timeout_ms):
        timeout = _timeout(timeout_ms, "timeout_ms", 0, 120000)

        def op():
            self._check()
            return bytes(_app._Bridge.bluetoothBleRecv(self.notify_uuid, size, timeout))

        return self._with_auto(op)

    def read_text(self, max_bytes=256, timeout_ms=0, encoding="utf-8"):
        return self.read(max_bytes, timeout_ms).decode(encoding, errors="replace")

    def read_line(self, timeout_ms=1000, max_bytes=4096):
        limit = int(max_bytes)
        if limit <= 0:
            return ""
        deadline = time.monotonic() + float(timeout_ms) / 1000.0
        offset = 0
        while True:
            _app._check_stop()
            newline = self._rxbuf.find(b"\n", offset, limit)
            if newline != -1:
                size = newline + 1
                break
            offset = len(self._rxbuf)
            if offset >= limit or time.monotonic() >= deadline:
                size = min(offset, limit)
                break
            chunk = self._recv_notify(limit - offset, 20)
            if chunk:
                self._rxbuf.extend(chunk)
            else:
                _app._check_stop()
        line = bytes(self._rxbuf[:size])
        del self._rxbuf[:size]
        return line.decode("utf-8", errors="replace")

    def read_until(self, timeout_ms=1000, max_bytes=4096):
        buf = bytearray()
        deadline = time.monotonic() + float(timeout_ms) / 1000.0
        idle = 0
        while time.monotonic() < deadline:
            _app._check_stop()
            chunk = self.read(max_bytes, timeout_ms=20)
            if chunk:
                buf.extend(chunk)
                idle = 0
            else:
                idle += 1
                if buf and idle > 5:
                    break
        return bytes(buf)

    def flush_input(self):
        self._check()
        self._rxbuf.clear()
        while True:
            chunk = bytes(_app._Bridge.bluetoothBleRecv(self.notify_uuid, 4096, 0))
            if not chunk:
                break

    def __enter__(self):
        return self.connect()

    def __exit__(self, *exc):
        self.close()
        return False

    def __repr__(self):
        return "<BleUart %s connected=%s mtu=%d>" % (
            self.address, self.is_connected, self.mtu
        )
