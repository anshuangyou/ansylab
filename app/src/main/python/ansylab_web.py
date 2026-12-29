"""网页推流 + 远程控制（纯标准库实现，不依赖 aiohttp/fastapi）。

为什么不用 aiohttp：Chaquopy 的包仓库里没有它的纯 Python 依赖
（attrs / charset-normalizer / async-timeout / aiosignal / idna），
要么手工往 wheels/ 里凑、要么破掉离线构建；而这里要的功能
（MJPEG 推流 + JSON 控制）用标准库 300 行就能写完。

用法（脚本里）：

    view = ansylab.display()
    web = ansylab.web(port=8080)      # 启动后返回访问地址
    ansylab.log("浏览器打开 %s" % web.url)

    while ansylab.running():
        frame = cam.read()
        view.show(frame)              # show() 会自动把这一帧推给网页

接口：
    GET  /               控制台页面（视频 + 控件）
    GET  /stream         MJPEG 视频流（<img src="/stream">）
    GET  /api/widgets    控件状态 JSON
    POST /api/widget     操作控件 {"id","action","value"}
"""

import json
import math
import select
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import cv2

# --------------------------------------------------------------------------- #
# 本机地址
#
# Android 上按 8.8.8.8 查路由通常会选中移动数据，拿到的是运营商内网地址，
# 连热点的电脑根本访问不到。所以这里枚举所有网卡，再按「像不像局域网」排序。
# --------------------------------------------------------------------------- #
def local_ips(bridge=None):
    """本机所有 IPv4，热点/局域网排前面。

    Python 的 socket.if_nameindex() 在 Android 上会抛 PermissionError，
    所以优先问 Kotlin 侧（PyBridge.localIps），拿不到再退回到路由探测。
    """
    ips = []
    if bridge is not None:
        try:
            raw = str(bridge.localIps() or "")
            ips = [x for x in raw.split(",") if x]
        except Exception:
            ips = []

    if not ips:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            ips = [s.getsockname()[0]]
            s.close()
        except Exception:
            ips = ["127.0.0.1"]

    def rank(ip):
        # 热点一般是 192.168.x / 172.16-31.x；移动数据常是 10.x
        if ip.startswith("192.168."):
            return 0
        if ip.startswith("172."):
            try:
                if 16 <= int(ip.split(".")[1]) <= 31:
                    return 1
            except Exception:
                pass
        if ip.startswith("10."):
            return 3
        return 2

    return sorted(set(ips), key=rank)


# --------------------------------------------------------------------------- #
# 最新帧槽：主循环写、HTTP 线程读，覆盖式写入（慢客户端不会拖慢主循环）
# --------------------------------------------------------------------------- #
class FrameBus:
    def __init__(self, quality=70):
        self._lock = threading.Lock()
        self._jpeg = None
        self._seq = 0
        self._epoch = 0
        self.set_quality(quality)
        self.clients = 0          # 当前有几个流客户端（0 时跳过编码，零开销）

    def set_quality(self, q):
        self._quality = max(1, min(95, int(q)))

    def clear(self):
        with self._lock:
            self._jpeg = None
            self._epoch += 1
            self._seq += 1

    def publish(self, arr):
        with self._lock:
            if self.clients <= 0 or arr is None:
                return
            epoch = self._epoch
        try:
            ok, buf = cv2.imencode(
                ".jpg", arr, [int(cv2.IMWRITE_JPEG_QUALITY), self._quality])
        except Exception:
            return
        if not ok:
            return
        with self._lock:
            # 编码期间若已移除画面或最后一位观众离开，不再重新发布旧帧。
            if self._epoch != epoch or self.clients <= 0:
                return
            self._jpeg = buf.tobytes()
            self._seq += 1

    def latest(self):
        with self._lock:
            return self._jpeg, self._seq


# --------------------------------------------------------------------------- #
# 控件树 → JSON
# --------------------------------------------------------------------------- #
def _app():
    import ansylab as _a
    return _a


def _as_int(value, default=0):
    try:
        return int(value)
    except Exception:
        return default


def _range_of(bridge, wid):
    lo, hi, step = 0.0, 100.0, 1.0
    try:
        parts = str(bridge.widgetRange(wid)).split(",")
        if len(parts) == 3:
            lo, hi, step = float(parts[0]), float(parts[1]), float(parts[2])
    except Exception:
        pass
    return lo, hi, step


def _widget_props(node, t, bridge, a):
    """控件特有字段。"""
    wid = node.id
    if t == "Slider":
        lo, hi, step = _range_of(bridge, wid)
        return dict(value=float(node.value()), min=lo, max=hi, step=step,
                    orientation=int(bridge.widgetInt(wid, "orientation")),
                    inverted=bool(bridge.widgetBoolProp(wid, "inverted")))
    if t in ("SpinBox", "DoubleSpinBox"):
        lo, hi, step = _range_of(bridge, wid)
        return dict(value=float(node.value()), min=lo, max=hi, step=step,
                    decimals=int(bridge.widgetInt(wid, "decimals")),
                    prefix=str(bridge.widgetStr(wid, "prefix")),
                    suffix=str(bridge.widgetStr(wid, "suffix")),
                    wrapping=bool(bridge.widgetBoolProp(wid, "wrapping")))
    if t == "Dial":
        lo, hi, step = _range_of(bridge, wid)
        return dict(value=float(node.value()), min=lo, max=hi, step=step,
                    wrapping=bool(bridge.widgetBoolProp(wid, "wrapping")),
                    notches=bool(bridge.widgetBoolProp(wid, "notches")))
    if t == "LCDNumber":
        return dict(value=float(node.value()), digits=int(bridge.widgetInt(wid, "digits")),
                    mode=int(bridge.widgetInt(wid, "digitMode")))
    if t in ("Gauge", "Sparkline"):
        lo, hi, _step = _range_of(bridge, wid)
        data = dict(value=float(node.value()), min=lo, max=hi,
                    unit=str(node.unit()), decimals=int(node.decimals()))
        if t == "Sparkline":
            data["points"] = list(node.points())
        return data
    if t == "ProgressBar":
        lo, hi, _step = _range_of(bridge, wid)
        fmt = str(bridge.widgetStr(wid, "format"))
        show_text = bool(bridge.widgetBoolProp(wid, "showText"))
        span = hi - lo
        pct = ((float(node.value()) - lo) / span * 100.0) if span > 0 else 0.0
        shown = fmt.replace("%p", "%.0f" % pct).replace("%v", "%.0f" % float(node.value())) \
                   .replace("%m", "%.0f" % hi) if show_text else ""
        return dict(value=float(node.value()), min=lo, max=hi, format=fmt,
                    textVisible=show_text, displayText=shown,
                    indeterminate=bool(bridge.widgetIndeterminate(wid)))
    if t in ("Switch", "CheckBox"):
        return dict(value=bool(node.isChecked()), text=str(node.text()))
    if t == "RadioButton":
        return dict(value=bool(node.isChecked()), text=str(node.text()),
                    group=str(bridge.widgetStr(wid, "group")))
    if t == "PushButton":
        return dict(text=str(node.text()),
                    checkable=bool(bridge.widgetBoolProp(wid, "checkable")),
                    checked=bool(node.isChecked()))
    if t == "Header":
        return dict(text=str(node.text()))
    if t == "Label":
        return dict(text=str(node.text()), align=int(bridge.widgetInt(wid, "align")),
                    imgSeq=int(a._image_seq.get(wid, 0)), hasImage=(wid in a._image_store))
    if t == "LineEdit":
        return dict(text=str(node.text()),
                    placeholder=str(bridge.widgetStr(wid, "placeholder")),
                    readOnly=bool(bridge.widgetBoolProp(wid, "readOnly")),
                    maxLength=int(bridge.widgetInt(wid, "maxLength")),
                    echoMode=int(bridge.widgetInt(wid, "echoMode")))
    if t in ("TextEdit", "PlainTextEdit", "TextBrowser"):
        return dict(text=str(node.text()), maxHeight=int(bridge.widgetInt(wid, "maxHeight")),
                    placeholder=str(bridge.widgetStr(wid, "placeholder")),
                    readOnly=bool(bridge.widgetBoolProp(wid, "readOnly")))
    if t == "ComboBox":
        return dict(index=int(node.currentIndex()), items=list(node.items()),
                    text=str(node.currentText()))
    if t == "ListWidget":
        return dict(index=int(node.currentRow()), items=list(node.items()),
                    maxHeight=int(bridge.widgetInt(wid, "maxHeight")))
    if t == "TableWidget":
        return dict(rows=int(node.rowCount()), cols=int(node.columnCount()),
                    maxHeight=int(bridge.widgetInt(wid, "maxHeight")),
                    header=list(node.horizontalHeaderLabels()),
                    cells=[list(r) for r in getattr(node, "_cells", [])])
    if t == "Plot":
        rows = node.window_points() if hasattr(node, "window_points") else []
        count = len(rows)
        rows = _downsample(rows, 64)
        y0, y1 = getattr(node, "_y", (None, None))
        return dict(channels=int(getattr(node, "_ch", 1)),
                    max=int(getattr(node, "_n", 200)), count=count,
                    window=float(getattr(node, "_win", 0.0) or 0.0),
                    yMin=(None if y0 is None else float(y0)),
                    yMax=(None if y1 is None else float(y1)),
                    points=[list(p) for p in rows])
    if t == "ImageWidget":
        return dict(imgSeq=int(a._image_seq.get(wid, 0)), hasImage=(wid in a._image_store))
    if t == "Joystick":
        x, y = node.value()
        return dict(x=float(x), y=float(y))
    if t == "GroupBox":
        return dict(text=str(node.title()),
                    checkable=bool(bridge.widgetBoolProp(wid, "checkable")),
                    checked=bool(bridge.widgetBool(wid)))
    if t == "VideoWidget":
        return dict(scaleMode=int(bridge.widgetInt(wid, "videoScale")))
    if t == "ScrollArea":
        return dict(maxHeight=int(bridge.widgetInt(wid, "maxHeight")),
                    orientation=0)
    if t == "Splitter":
        return dict(orientation=int(bridge.widgetInt(wid, "orientation")))
    return dict()


def _child_json(entry, bridge):
    node = entry.get("node")
    out = {
        "stretch": int(entry.get("stretch", 0)),
        "row": int(entry.get("row", -1)),
        "col": int(entry.get("col", -1)),
        "rowSpan": int(entry.get("rowSpan", 1)),
        "colSpan": int(entry.get("colSpan", 1)),
        "title": str(entry.get("title", "")),
    }
    if node is None or type(node).__name__ == "_SpacerRef" or not hasattr(node, "id"):
        out["spacer"] = True
        out["node"] = None
        return out
    out["spacer"] = False
    out["node"] = _describe(node, bridge)
    return out


def _widget_type(node):
    """让用户自定义控件沿用最近的内置控件的网页渲染与操作。"""
    for cls in type(node).__mro__:
        if cls.__module__ == "ansylab":
            return cls.__name__
    return type(node).__name__


def _describe(node, bridge=None):
    """把一个控件/布局对象连同子树转成网页要的 JSON（PyQt 布局树）。"""
    a = _app()
    kind = getattr(node, "_kind", "widget")
    if kind == "layout":
        t = getattr(node, "NODE_TYPE", "vbox")
        margins = getattr(node, "_margins", None)
        return {
            "kind": "layout", "id": str(node.id), "type": t,
            "spacing": int(getattr(node, "_spacing", 8 if t == "form" else 6)),
            "margins": list(margins) if margins else None,
            "currentIndex": _as_int(bridge.nodeIndex(node.id)) if bridge is not None else 0,
            "colStretch": {str(k): int(v) for k, v in getattr(node, "_col_stretch", {}).items()},
            "rowStretch": {str(k): int(v) for k, v in getattr(node, "_row_stretch", {}).items()},
            "children": [_child_json(c, bridge) for c in getattr(node, "children", [])],
        }
    t = _widget_type(node)
    d = {"kind": "widget", "id": str(node.id), "type": t}
    try:
        d["label"] = str(bridge.widgetLabelOf(node.id)) if bridge is not None else ""
        d["visible"] = bool(node.isVisible())
        d["enabled"] = bool(node.isEnabled())
        d["tooltip"] = str(bridge.widgetStr(node.id, "tooltip")) if bridge is not None else ""
    except Exception:
        pass
    try:
        d.update(_widget_props(node, t, bridge, a))
    except Exception as e:
        d["error"] = str(e)
    if t in ("Widget", "GroupBox", "ScrollArea", "TabWidget", "StackedWidget", "Splitter"):
        d["children"] = [_child_json(c, bridge) for c in getattr(node, "children", [])]
    if t in ("TabWidget", "StackedWidget"):
        d["currentIndex"] = _as_int(bridge.nodeIndex(node.id)) if bridge is not None else 0
    return d


def _available(node):
    """Check live state again when an event arrives after a page change."""
    while node is not None:
        if getattr(node, "_kind", "widget") != "layout" and not (node.enabled and node.visible):
            return False
        parent = getattr(node, "parent", None)
        if parent is None:
            # Detached pages retain their controls for re-use, but cannot take input.
            return not hasattr(node, "parent") or node.id == "root"
        kind = getattr(parent, "NODE_TYPE", None)
        if kind == "groupbox" and not parent.isChecked():
            return False
        if kind in ("tabs", "stack", "stacked"):
            idx = parent.currentIndex()
            children = parent.children
            if not (0 <= idx < len(children) and children[idx]["node"] is node):
                return False
        node = parent
    return True


def _downsample(rows, limit):
    """等间隔抽稀，保留首尾点，避免曲线形状失真。"""
    n = len(rows)
    if n <= limit or limit < 2:
        return rows
    step = (n - 1) / float(limit - 1)
    idx = sorted({int(round(i * step)) for i in range(limit)} | {0, n - 1})
    return [rows[i] for i in idx if 0 <= i < n]


class WebServer:
    def __init__(self, registry=None, bridge=None, port=8080, password="123456",
                 fps=15.0, quality=70):
        self.registry = registry if registry is not None else []
        self.bridge = bridge
        self.port = int(port)
        self._password = password or "123456"
        fps = max(1.0, float(fps))
        if not math.isfinite(fps):
            raise ValueError("fps 必须是有限值")
        self.min_interval = 1.0 / fps
        quality = max(1, min(95, int(quality)))
        self.bus = FrameBus(quality)

        # 自适应档位以脚本指定的上限为基准；默认仍是 15/70、10/60、7/50。
        floor = min(20, quality)
        self._levels = [(fps, quality), (max(1, fps * 2 / 3), max(floor, quality - 10)),
                        (max(1, fps * 7 / 15), max(floor, quality - 20))]
        self._lifecycle = threading.RLock()
        self._conn_lock = threading.Lock()
        self._conns = {}            # conn_id -> {"level":0, "ewma":0.0, "last":ts}
        self._conn_seq = 0
        self.max_clients = 3
        self._httpd = None
        self._thread = None
        self._stop = threading.Event()
        # 脚本自己调 ansylab.web() 时置 True：生命周期由脚本管，
        # 不被「设置里关掉了网页控制」这个条件停掉
        self._explicit = False
        # 两个摇杆各自记录当前操作者与序列号，防止迟到的请求覆盖松手。
        self._axis_lock = threading.Lock()
        self._axes = {}
        # 每侧只保留最近 64 个页面的序号，切换操作者后仍能识别乱序输入。
        self._axis_seqs = {}

    # ---------------------------------------------------------------- 生命周期
    def start(self):
        with self._lifecycle:
            if self._httpd is not None:
                return self
            if self._stop.is_set():
                # 已停止的请求始终保留旧停止信号和帧槽，不能复用它们。
                self._stop = threading.Event()
                self.bus = FrameBus(self._levels[0][1])
            try:
                return self._start_locked()
            except BaseException:
                self._stop.set()
                raise

    def _start_locked(self):
        handler = _make_handler(self)
        # 端口偶尔还没释放干净，重试几次
        last = None
        for _ in range(20):
            try:
                self._httpd = ThreadingHTTPServer(("0.0.0.0", self.port), handler)
                break
            except OSError as e:
                last = e
                time.sleep(0.15)
        if self._httpd is None:
            raise last or OSError("bind failed")
        self._httpd.daemon_threads = True
        self.port = self._httpd.server_port
        self._thread = threading.Thread(
            target=self._httpd.serve_forever, args=(0.1,), name="ansylab-web", daemon=True)
        self._thread.start()
        threading.Thread(target=self._watch, args=(self._stop,), name="ansylab-web-watch",
                         daemon=True).start()
        return self

    def _watch(self, stopped=None):
        """设置里把开关关掉后，1 秒内自己停掉（端口不留着）。"""
        if stopped is None:
            stopped = self._stop
        while not stopped.wait(0.5):
            with self._lifecycle:
                if stopped.is_set() or self._explicit:
                    return
                if not self.enabled():
                    self.stop()
                    return

    def reuse(self, explicit, port, fps, quality):
        with self._lifecycle:
            if self._stop.is_set():
                return False
            if explicit and not self._explicit:
                # 自动服务先于脚本启动，不能吞掉脚本首次指定的端口或视频参数。
                if (self.port != int(port) or
                        self._levels[0] != (float(fps), int(quality))):
                    self.stop()
                    return False
                self._explicit = True
            return True

    def stop(self):
        with self._lifecycle:
            self._stop.set()
            server = self._httpd
            self._httpd = self._thread = None
            if server is not None:
                try:
                    server.shutdown()
                finally:
                    server.server_close()
            with self._conn_lock:
                self._conns.clear()
                self._sync_quality()
            self.forget_widget(None, display=True)

    def forget_widget(self, widget_id, display=False, *, suspended=False):
        """删除控件时同时释放本服务记录的控制者和旧画面。"""
        with self._axis_lock:
            if widget_id is None:
                self._axes.clear()
                self._axis_seqs.clear()
            else:
                for second in (False, True):
                    key = (widget_id, second)
                    self._axes.pop(key, None)
                    if not suspended:
                        self._axis_seqs.pop(key, None)
        if display:
            self.bus.clear()

    @property
    def running(self):
        return self._httpd is not None

    # ------------------------------------------------------------------ 推流
    def publish(self, frame):
        self.bus.publish(frame)

    # ---------------------------------------------------------------- 自适应
    def new_conn(self, stopped=None, viewer=""):
        """限额检查和占用名额在同一把锁内完成。"""
        with self._conn_lock:
            if stopped is not None and stopped is not self._stop:
                return None
            if self._stop.is_set() or len(self._conns) >= self.max_clients:
                return None
            self._conn_seq += 1
            cid = self._conn_seq
            self._conns[cid] = {"level": 0, "ewma": 0.0, "last": time.monotonic(),
                                "viewer": viewer[:96]}
            self._sync_quality()
            return cid

    def has_viewer(self, viewer):
        with self._conn_lock:
            return bool(viewer) and any(st["viewer"] == viewer for st in self._conns.values())

    def drop_conn(self, cid):
        with self._conn_lock:
            if self._conns.pop(cid, None) is None:
                return
            self._sync_quality()
            if not self._conns:
                self.bus.clear()

    def conn_interval(self, cid):
        with self._conn_lock:
            st = self._conns.get(cid)
            return 1.0 / self._levels[st["level"]][0] if st else self.min_interval

    def adapt(self, cid, cost):
        """按每个连接自己的发送耗时调档；慢的降自己的帧率，不拖累别人。"""
        with self._conn_lock:
            st = self._conns.get(cid)
            if st is None:
                return
            st["ewma"] = st["ewma"] * 0.7 + cost * 0.3 if st["ewma"] else cost
            now = time.monotonic()
            if now - st["last"] < 1.5:
                return
            st["last"] = now
            if st["ewma"] > 0.12 and st["level"] < len(self._levels) - 1:
                st["level"] += 1
                self._sync_quality()
            elif st["ewma"] < 0.03 and st["level"] > 0:
                st["level"] -= 1
                self._sync_quality()

    def _sync_quality(self):
        """调用方持有 _conn_lock。只编码一次，选择在线客户端中最低的质量。"""
        self.bus.clients = len(self._conns)
        level = max((st["level"] for st in self._conns.values()), default=0)
        self.bus.set_quality(self._levels[level][1])

    @property
    def level(self):
        with self._conn_lock:
            return max((st["level"] for st in self._conns.values()), default=0)

    # ------------------------------------------------------------------ 密码
    def password(self):
        """当前密码：优先读设置页（运行中改密码立即生效）。"""
        try:
            if self.bridge is not None:
                pw = str(self.bridge.webPassword())
                if pw:
                    self._password = pw
        except Exception:
            pass
        return self._password

    def use_password(self):
        try:
            if self.bridge is not None:
                return bool(self.bridge.webUsePassword())
        except Exception:
            pass
        return True

    def pw_hash(self):
        import hashlib
        return hashlib.sha256(self.password().encode("utf-8")).hexdigest()

    def enabled(self):
        """设置里的开关。读不到时按开启处理（脚本自己调 web() 的场景）。"""
        try:
            if self.bridge is not None:
                return bool(self.bridge.webEnabled())
        except Exception:
            pass
        return True

    # ------------------------------------------------------------------ 地址
    @property
    def ips(self):
        """本机所有可用 IPv4（热点/局域网在前，移动数据在后）。"""
        return local_ips(self.bridge)

    @property
    def ip(self):
        ips = self.ips
        return ips[0] if ips else "127.0.0.1"

    @property
    def url(self):
        return "http://%s:%d/" % (self.ip, self.port)

    @property
    def urls(self):
        return ["http://%s:%d/" % (ip, self.port) for ip in self.ips]

    # -------------------------------------------------------------- 控件读写
    def find(self, widget_id):
        for w in list(self.registry):
            if getattr(w, "id", None) == widget_id:
                return w
        return None

    def widgets_json(self):
        """返回整棵布局树的 JSON：{"revision": n, "tree": root}。"""
        root = _app()._root
        rev = 0
        if self.bridge is not None:
            try:
                rev = int(self.bridge.widgetRevision())
            except Exception:
                rev = 0
        return {"revision": rev, "tree": _describe(root, self.bridge)}

    def _move_axis(self, w, value, control):
        if not isinstance(value, list) or len(value) not in (2, 3):
            return False, "摇杆需要两个坐标"
        x, y = map(float, value[:2])
        second = value[2] if len(value) == 3 else False
        if not isinstance(second, bool):
            return False, "摇杆编号无效"
        if not all(math.isfinite(v) and -1 <= v <= 1 for v in (x, y)):
            return False, "摇杆坐标越界"
        with self._axis_lock:
            if self._stop.is_set() or self.find(w.id) is not w:
                return False, "控件不可用"
            key = (w.id, second)
            epoch_reader = getattr(self.bridge, "widgetJoystickEpoch", None)
            epoch = epoch_reader(w.id) if epoch_reader else 0
            owner, seen, previous_epoch = self._axes.get(key, (None, None, None))
            if epoch != previous_epoch:
                self._axes.pop(key, None)
                owner = seen = None
            available = _available(w)
            now = time.monotonic()
            held = seen is not None and now - seen < 1.0
            if not available and held:
                # A hidden ancestor doesn't clear the pad's own enabled flag.
                # Retire the hold, keeping its sequence watermark.
                self._axes.pop(key, None)
                self.bridge.widgetSetJoystick(w.id, 0.0, 0.0, second)
            if control is None:
                # 兼容使用原有三字段协议的客户端，手机端同样对无刷新坐标归零。
                if not available:
                    return False, "控件不可用"
                if held:
                    return False, "摇杆已由其他页面控制"
            else:
                client, seq, phase = control["client"], control["seq"], control["phase"]
                if not isinstance(client, str) or not 0 < len(client) <= 128 or type(seq) is not int or not 1 <= seq < 2 ** 53:
                    return False, "无效的摇杆请求"
                if phase not in ("begin", "hold", "end"):
                    return False, "无效的摇杆状态"
                # 禁用期间收到的松手也应使该页面更早发送的按下失效。
                if not available and key not in self._axis_seqs and phase != "end":
                    return False, "控件不可用"
                recent = self._axis_seqs.setdefault(key, {})
                if seq <= recent.get(client, 0):
                    return False, "已过期的摇杆请求"
                recent.pop(client, None)
                recent[client] = seq
                if len(recent) > 64:
                    # 当前控制者的序号不能因其他页面的尝试而被逐出。
                    oldest = next(c for c in recent if not held or c != owner)
                    del recent[oldest]
                if not available:
                    return False, "控件不可用"
                if held and owner != client:
                    return False, "摇杆已由其他页面控制"
                if phase == "hold" and (not held or owner != client):
                    return False, "请松开后重新操作摇杆"
                if phase == "end":
                    if owner != client or not held:
                        return True, ""
                    x = y = 0.0
                self._axes[key] = (client, None if phase == "end" else now, epoch)
            self.bridge.widgetSetJoystick(w.id, x, y, second)
            return True, ""

    def apply(self, widget_id, action, value, control=None):
        if self._stop.is_set():
            return False, "服务已停止"
        w = self.find(widget_id)
        if w is None:
            return False, "控件不存在"
        t = _widget_type(w)
        try:
            if action == "set_joystick" and t == "Joystick":
                return self._move_axis(w, value, control)
            if not _available(w):
                return False, "控件不可用"
            if action == "set_value" and t in ("Slider", "SpinBox", "DoubleSpinBox",
                                               "Dial", "ProgressBar", "LCDNumber"):
                w.setValue(float(value))
            elif action == "set_flag" and t in ("Switch", "CheckBox", "RadioButton"):
                w.setChecked(bool(value))
            elif action == "set_flag" and t == "GroupBox":
                if w.isCheckable():
                    w.setChecked(bool(value))
            elif action == "set_index" and t == "ListWidget":
                row = int(value)
                if not 0 <= row < w.count():
                    return False, "列表项已不存在"
                w.setCurrentRow(row)
                self.bridge.widgetMarkItemClicked(w.id)
            elif action == "set_index" and t in ("ComboBox", "TabWidget", "StackedWidget"):
                w.setCurrentIndex(int(value))
            elif action == "set_text" and t in ("LineEdit", "TextEdit", "PlainTextEdit"):
                # 网页上的「确定」= 写内容 + 标记提交，否则脚本读不到 submitted
                if w.isReadOnly():
                    return False, "输入框为只读"
                self.bridge.widgetSubmitText(w.id, str(value))
            elif action == "click" and t == "PushButton":
                self.bridge.widgetClick(w.id)
            else:
                return False, "不支持的操作 %s/%s" % (t, action)
        except Exception as e:
            return False, str(e)
        return True, ""


# --------------------------------------------------------------------------- #
# HTTP 处理
# --------------------------------------------------------------------------- #
def _make_handler(srv):
    stopped, bus = srv._stop, srv.bus

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):      # 不刷屏
            pass

        # ------------------------------------------------------------ 鉴权
        def _cookie_pw(self):
            raw = self.headers.get("Cookie") or ""
            for part in raw.split(";"):
                k, _, v = part.strip().partition("=")
                if k == "ansylab_pw":
                    return v.strip()
            return ""

        def _authed(self):
            if not srv.use_password():
                return True
            return self._cookie_pw() == srv.pw_hash()

        def _send(self, code, body, ctype="text/plain; charset=utf-8"):
            data = body.encode("utf-8") if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        # ------------------------------------------------------------- 图片
        def _image(self):
            q = parse_qs(urlparse(self.path).query)
            wid = q.get("id", [""])[0]
            try:
                import ansylab as _a
                data = _a._image_store.get(wid)
            except Exception:
                data = None
            if not data:
                self._send(404, b"", "image/png")
                return
            self._send(200, data, "image/png")

        # -------------------------------------------------------------- GET
        def do_GET(self):
            if stopped.is_set():
                self.close_connection = True
                self._send(503, "服务已停止")
                return
            path = urlparse(self.path).path
            if path == "/" and not self._authed():
                self._send(200, LOGIN.replace("{{ERR}}", ""),
                           "text/html; charset=utf-8")
                return
            if not self._authed():
                self._send(401, "请先登录")
                return
            if path == "/":
                self._send(200, PAGE, "text/html; charset=utf-8")
            elif path == "/stream":
                self._stream()
            elif path == "/api/image":
                self._image()
            elif path == "/ws":
                self._ws()
            elif path == "/api/webstat":
                jpg, seq = bus.latest()
                self._send(200, json.dumps({
                    "clients": bus.clients,
                    "subscribed": srv.has_viewer(self._viewer()),
                    "seq": seq,
                    "hasFrame": jpg is not None,
                    "level": srv.level,
                    "interval": srv.min_interval,
                    "bound": _is_bound(),
                }), "application/json; charset=utf-8")
            elif path == "/api/widgets":
                self._send(200, json.dumps(srv.widgets_json()),
                           "application/json; charset=utf-8")
            else:
                self._send(404, "not found")

        # ------------------------------------------------------------- POST
        def do_POST(self):
            if stopped.is_set():
                self.close_connection = True
                self._send(503, "服务已停止")
                return
            path = urlparse(self.path).path
            if path == "/login":
                self._login()
                return
            if not self._authed():
                self._send(401, "请先登录")
                return
            if path != "/api/widget":
                self._send(404, "not found")
                return
            try:
                n = int(self.headers.get("Content-Length") or 0)
                payload = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            except Exception as e:
                self._send(400, "bad json: %s" % e)
                return
            if not isinstance(payload, dict):
                self._send(400, "expected object")
                return
            with srv._lifecycle:
                if stopped.is_set():
                    ok, msg = False, "服务已停止"
                else:
                    ok, msg = srv.apply(payload.get("id"), payload.get("action"),
                                        payload.get("value"), payload.get("control"))
            self._send(200 if ok else 400,
                       json.dumps({"ok": ok, "msg": msg}),
                       "application/json; charset=utf-8")

        # ------------------------------------------------------------- 登录
        def _login(self):
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n).decode("utf-8", "replace")
                form = parse_qs(body)
                pwd = (form.get("pwd") or [""])[0]
            except Exception:
                pwd = ""
            if pwd and pwd == srv.password():
                cookie = "ansylab_pw=%s; Path=/; Max-Age=604800; SameSite=Lax" \
                    % srv.pw_hash()
                body = json.dumps({"ok": True}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Set-Cookie", cookie)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self._send(200, json.dumps({"ok": False, "msg": "密码不正确"}),
                       "application/json; charset=utf-8")

        # ----------------------------------------------------------- WebSocket
        def _ws(self):
            """极简 WebSocket：只做「服务器 → 浏览器」的控件状态推送。

            浏览器发来的数据一律忽略（控件操作仍走 POST），
            这样不用实现完整的帧解析，够用且稳。
            """
            key = self.headers.get("Sec-WebSocket-Key")
            if not key:
                self._send(400, "need websocket key")
                return
            import base64
            import hashlib
            accept = base64.b64encode(hashlib.sha1(
                (key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()
            ).digest()).decode()
            self.send_response(101, "Switching Protocols")
            self.send_header("Upgrade", "websocket")
            self.send_header("Connection", "Upgrade")
            self.send_header("Sec-WebSocket-Accept", accept)
            self.end_headers()

            conn = self.connection
            conn.settimeout(0.2)
            last = ""
            last_rev = -1
            try:
                while not stopped.is_set():
                    try:
                        data = conn.recv(4096)
                        if not data:
                            break
                        # 客户端发来 close / ping 时简单回应
                        op = data[0] & 0x0F
                        if op == 0x8:
                            break
                        if op == 0x9:
                            conn.sendall(b"\x8a\x00")
                    except socket.timeout:
                        pass
                    except OSError:
                        break

                    if stopped.is_set():
                        break
                    # 控件层维护 revision：没变化就不重建 JSON（否则每 150ms 重算一次全量）
                    rev = -1
                    try:
                        rev = int(srv.bridge.widgetRevision())
                    except Exception:
                        rev = -1
                    payload = None
                    # 控件可能刚在 Kotlin 建好，Python 包装对象稍后才登记。
                    # 同时核对当前编号，防止错过只发生一次的增删。
                    signature = (rev, tuple(w.id for w in list(srv.registry)))
                    if signature != last_rev or rev < 0:
                        last_rev = signature
                        payload = json.dumps(srv.widgets_json())
                    if payload is not None and payload != last:
                        last = payload
                        raw = payload.encode("utf-8")
                        n = len(raw)
                        if n < 126:
                            header = bytes([0x81, n])
                        elif n < 65536:
                            header = bytes([0x81, 126]) + n.to_bytes(2, "big")
                        else:
                            header = bytes([0x81, 127]) + n.to_bytes(8, "big")
                        conn.sendall(header + raw)
                    time.sleep(0.15)
            except Exception:
                pass
            finally:
                try:
                    conn.close()
                except Exception:
                    pass

        # ------------------------------------------------------------ MJPEG
        def _viewer(self):
            return parse_qs(urlparse(getattr(self, "path", "")).query).get("viewer", [""])[0]

        def _stream(self):
            self.close_connection = True
            cid = srv.new_conn(stopped, self._viewer())
            if cid is None:
                self._send(503, "同时观看人数已达上限（%d）" % srv.max_clients)
                return
            try:
                conn = getattr(self, "connection", None)
                if conn is not None:
                    conn.settimeout(4.0)
                self.send_response(200)
                self.send_header("Connection", "close")
                self.send_header(
                    "Content-Type", "multipart/x-mixed-replace; boundary=frame")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                last_seq = -1
                last_sent = time.monotonic()
                while not stopped.is_set():
                    if self.wfile.closed:
                        break
                    jpg, seq = bus.latest()
                    if jpg is None or seq == last_seq:
                        # 无新帧时没有写操作。检测 TCP 断开，并回收静默掉线的连接。
                        if time.monotonic() - last_sent >= 30.0:
                            break
                        if conn is not None:
                            ready, _, bad = select.select([conn], [], [conn], 0.025)
                            # 只写连接变为可读，表示对端已关闭或送来下一条请求。
                            if ready or bad:
                                break
                        else:
                            time.sleep(0.025)
                        continue
                    last_seq = seq
                    t0 = time.monotonic()
                    self.wfile.write(b"--frame\r\n")
                    self.wfile.write(b"Content-Type: image/jpeg\r\n")
                    self.wfile.write(b"Content-Length: %d\r\n\r\n" % len(jpg))
                    self.wfile.write(jpg)
                    self.wfile.write(b"\r\n")
                    last_sent = time.monotonic()
                    srv.adapt(cid, last_sent - t0)
                    stopped.wait(srv.conn_interval(cid))
            except (ConnectionResetError, BrokenPipeError, OSError):
                pass          # 客户端正常断开
            except Exception:
                import traceback
                traceback.print_exc()
            finally:
                srv.drop_conn(cid)

    return Handler


# --------------------------------------------------------------------------- #
# 页面（黑白极简，和 App 风格一致）
# --------------------------------------------------------------------------- #
def _is_bound():
    try:
        import ansylab as _a
        return _a._web is not None
    except Exception:
        return False


LOGIN = """<!DOCTYPE html>
<html lang="zh"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>AnsyLab</title>
<link rel="icon" href="data:,">
<style>
*{box-sizing:border-box}
body{margin:0;height:100vh;display:flex;align-items:center;justify-content:center;
 background:#fff;color:#111;font:15px/1.5 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif}
.box{width:min(360px,86vw);border:1px solid #e6e6e6;border-radius:14px;padding:26px 24px}
h1{margin:0 0 6px;font-size:18px;font-weight:600;letter-spacing:.5px}
p{margin:0 0 18px;color:#888;font-size:13px}
input{width:100%;border:1px solid #e6e6e6;border-radius:10px;padding:11px 13px;
 font-size:15px;outline:none;font-family:inherit;letter-spacing:.12em;
 -webkit-text-security:disc;-moz-text-security:disc;text-security:disc}
input:focus{border-color:#bbb}
button{width:100%;margin-top:12px;background:#111;color:#fff;border:0;border-radius:10px;
 padding:12px;font-size:15px;cursor:pointer;font-family:inherit}
.err{margin-top:12px;color:#c0392b;font-size:13px;min-height:18px}
</style></head><body>
<div class="box">
  <h1>AnsyLab</h1>
  <p>请输入访问密码</p>
  <input id="pwd" type="text" autocomplete="off" autocapitalize="off"
         autocorrect="off" spellcheck="false" inputmode="text" placeholder="密码">
  <button id="go" type="button">进入</button>
  <div class="err" id="err">{{ERR}}</div>
</div>
<script>
// 不用 <form> 提交、也不用 type=password：
// 浏览器（含 Edge/Chrome 密码管理器）就是靠这两点弹「保存密码」的。
const inp = document.getElementById('pwd');
const err = document.getElementById('err');
const go = document.getElementById('go');
async function submit() {
  const pwd = inp.value.trim();
  if (!pwd) { err.textContent = '请输入密码'; return; }
  go.disabled = true;
  try {
    const r = await fetch('/login', {
      method: 'POST',
      headers: {'Content-Type': 'application/x-www-form-urlencoded'},
      body: 'pwd=' + encodeURIComponent(pwd)
    });
    const j = await r.json();
    if (j.ok) { location.href = '/'; return; }
    err.textContent = j.msg || '密码不正确';
  } catch (e) {
    err.textContent = '网络错误';
  }
  go.disabled = false;
  inp.select();
}
go.addEventListener('click', submit);
inp.addEventListener('keydown', e => { if (e.key === 'Enter') submit(); });
inp.focus();
</script>
</body></html>
"""

PAGE = """<!DOCTYPE html>
<html lang="zh"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>AnsyLab</title>
<link rel="icon" href="data:,">
<style>
:root{color-scheme:light dark;--bg:#fff;--ink:#152a28;--muted:#526765;--line:#dce6e4;
 --field:#f4f8f7;--accent:#00796b;--soft:#e2f4ef;--on:#fff;--off:#afbfbc;--track:#e2ebe9}
@media(prefers-color-scheme:dark){
 :root{--bg:#101917;--ink:#e3eeeb;--muted:#a3b9b3;--line:#2b403b;--field:#1a2926;
 --accent:#69d8c1;--soft:#173933;--on:#0a2924;--off:#596d68;--track:#2b403b}
}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);-webkit-text-size-adjust:100%;
 font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}
header,main{width:min(100%,920px);margin:auto;padding-inline:clamp(14px,4vw,32px)}
header{padding-block:16px 12px;display:flex;align-items:center;gap:12px}
header h1{margin:0;font-size:19px;letter-spacing:-.4px;font-weight:650}
#stat{margin-left:auto;color:var(--muted);font-size:13px;display:flex;align-items:center;gap:7px}
#stat::before{content:"";width:7px;height:7px;border-radius:50%;background:var(--off)}
#stat.online::before{background:var(--accent)}
main{padding-block:6px 32px}
#view{width:100%;background:#000;border-radius:8px;display:none}
#vtools{display:none;flex-wrap:wrap;gap:8px;align-items:center;margin:8px 0}
#vtools button{padding:7px 12px;font-size:13px}
#vtools button:disabled{opacity:.5;cursor:default}
#vtip,.videohint{color:var(--muted);font-size:13px}
.videohint{text-align:center}
#toast{position:fixed;left:50%;bottom:28px;transform:translateX(-50%);
 background:var(--ink);color:var(--bg);padding:10px 18px;border-radius:8px;font-size:13px;
 opacity:0;pointer-events:none;transition:opacity .2s;max-width:80vw;z-index:99}
#toast.show{opacity:.95}

/* 控件、分组和布局共享一个平面。仅用标题与留白划分区域。 */
#widgets{overflow-wrap:anywhere}
.field{min-width:0;padding-block:3px}
.title{font-size:13px;color:var(--muted);margin-bottom:5px}
.row,.opt,.formrow,.gtitle{display:flex;align-items:center;gap:10px;min-width:0}
.name{flex:1;min-width:0;text-align:left;font-size:14px}
.val{color:var(--muted);font-variant-numeric:tabular-nums;font-size:13px}
h3,.gtitle{margin:12px 0 6px;font-weight:600;font-size:15px}
hr{border:0;border-top:1px solid var(--line);width:100%;margin:8px 0}
pre{margin:0;white-space:pre-wrap;word-break:break-all;font-size:13px;color:var(--muted);
 max-height:220px;overflow:auto;font-family:inherit}
input,textarea,select,button{font:inherit;color:inherit;min-width:0;accent-color:var(--accent)}
input:not([type=range]),textarea,select{border:1px solid var(--line);border-radius:7px;
 padding:8px 10px;font-size:14px;background:var(--field);width:100%}
textarea{resize:vertical;min-height:64px;display:block}
select{cursor:pointer}
.name:not(:empty)+select{max-width:60%}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
input:focus-visible,textarea:focus-visible,select:focus-visible{outline-offset:-1px}
input[readonly],textarea[readonly]{color:var(--muted)}
button{background:var(--soft);color:var(--accent);border:0;border-radius:7px;
 padding:9px 16px;font-size:14px;font-weight:550;cursor:pointer;
 flex:0 0 auto;user-select:none;-webkit-user-select:none;-webkit-tap-highlight-color:transparent}
button:active{filter:brightness(.9)}
button.wide{width:100%;padding:10px}
button[aria-pressed="true"]{color:var(--on);background:var(--accent)}
#widgets [aria-disabled="true"]{pointer-events:none;opacity:.5}
#widgets [aria-disabled="true"] [aria-disabled="true"]{opacity:1}
.opt,.listrow{color:inherit;font-weight:400;background:none;border-radius:0;
 width:100%;text-align:left;padding:9px 0;min-height:40px}
.opt{flex:0 1 auto}
.switch{width:44px;height:26px;border-radius:14px;background:var(--off);position:relative;
 transition:background .15s;flex:none}
.switch.on{background:var(--accent)}
.switch .thumb{position:absolute;top:3px;left:3px;width:20px;height:20px;border-radius:50%;
 background:#fff;transition:left .15s;box-shadow:0 1px 2px rgba(0,0,0,.2)}
.switch.on .thumb{left:21px}
.dot,.box{width:17px;height:17px;border:1.5px solid var(--muted);position:relative;flex:none}
.dot{border-radius:50%}
.dot.on{border-color:var(--accent)}
.dot.on:after{content:"";position:absolute;inset:3px;border-radius:50%;background:var(--accent)}
.box{border-radius:4px}
.box.on{border-color:var(--accent);background:var(--accent)}
.box.on:after{content:"";position:absolute;left:5px;top:1px;width:4px;height:9px;
 border:2px solid var(--on);border-top:0;border-left:0;transform:rotate(42deg)}
input[type=range]{width:100%;margin:6px 0 0;min-height:24px;cursor:pointer}
.shot{display:block;width:100%;border-radius:6px;margin-top:6px;background:var(--field)}
.plot{display:block;width:100%;height:auto;margin-top:6px}
.bar{position:relative;height:7px;background:var(--track);border-radius:4px;overflow:hidden;margin-top:8px}
.bar>i{display:block;height:100%;background:var(--accent);transition:width .12s linear}
.bar.ind>i{width:35%;animation:slide 1.15s infinite linear}
@keyframes slide{0%{transform:translateX(-110%)}100%{transform:translateX(320%)}}

/* 仪表与趋势图 */
.gauge{text-align:center}
.gauge svg{display:block;width:min(100%,260px);margin:auto}
.gauge text{fill:var(--muted);font-size:12px}
.gauge .gauge-readout{fill:var(--ink);font-size:26px;font-weight:600}
.sparkline svg{display:block;width:100%;height:72px;margin-top:6px}
.sparkline .val{color:var(--accent);font-size:17px;font-weight:600}
.gauge,.sparkline{font-variant-numeric:tabular-nums}
.track{stroke:var(--track)}
.mark{stroke:var(--muted)}
.trace{stroke:var(--accent);stroke-linecap:round;stroke-linejoin:round}
.tint{fill:var(--accent)}

/* 摇杆 */
.pads,.padwrap{display:flex;align-items:center;justify-content:center}
.padwrap{flex-direction:column;gap:6px;width:100%}
.pad{position:relative;width:min(128px,100%);aspect-ratio:1;border:1.5px solid var(--accent);
 border-radius:50%;background:var(--field);cursor:pointer;touch-action:none;
 user-select:none;-webkit-user-select:none;-webkit-touch-callout:none;-webkit-tap-highlight-color:transparent}
.pad:before,.pad:after{content:"";position:absolute;background:var(--line);pointer-events:none}
.pad:before{left:8%;right:8%;top:calc(50% - .5px);height:1px}
.pad:after{top:8%;bottom:8%;left:calc(50% - .5px);width:1px}
.knob{position:absolute;left:50%;top:50%;width:32%;height:32%;border-radius:50%;
 background:var(--accent);transform:translate(-50%,-50%);pointer-events:none;z-index:1}
body.dragging{user-select:none;-webkit-user-select:none;cursor:grabbing}

/* 布局树 */
.lay,.scrollbox{display:flex;flex-direction:column;gap:6px;min-width:0}
.lay.hrow{flex-direction:row;align-items:center}
.lay.hrow>button{width:auto;flex-shrink:1}
.lay.grid{display:grid;align-items:center}
.lay.form{gap:8px}
.lay.stack{position:relative}
.flabel{color:var(--muted);font-size:13px;flex:0 0 30%;max-width:180px}
.spacer{flex:1 1 0;min-width:0;min-height:0}
.groupbox,.tabs{min-width:0}
.groupbox .groupbox .gtitle{font-size:14px;color:var(--muted)}
.scrollbox{overflow:auto;overscroll-behavior:contain}
.scrollbox>*{flex-shrink:0}
.tabbar{display:flex;gap:clamp(12px,4vw,26px);overflow-x:auto;margin-bottom:8px;
 border-bottom:1px solid var(--line);scrollbar-width:thin}
.tab{border-bottom:3px solid transparent;background:none;border-radius:0;white-space:nowrap;
 padding:10px 2px 9px;color:var(--muted)}
.tab.on{color:var(--accent);border-color:currentColor;font-weight:650}
.tab:focus-visible,.listrow:focus-visible{outline-offset:-2px}
.list{overflow:auto;max-height:200px}
.listrow{display:block;padding-inline:10px;border-radius:5px}
.listrow.on{background:var(--soft);color:var(--accent);font-weight:600}
table.tbl{border-collapse:collapse;width:100%;font-size:13px}
table.tbl td,table.tbl th{border-bottom:1px solid var(--line);padding:7px 10px;text-align:left;white-space:nowrap}
table.tbl th{background:var(--field);color:var(--muted);font-weight:600}
.lcd{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:24px;letter-spacing:2px;
 background:#102824;color:#85ecd1;border-radius:6px;padding:5px 10px;text-align:center;white-space:pre;overflow:auto}
@media(max-width:480px){
 .formrow{flex-direction:column;align-items:stretch;gap:3px}
 .flabel{flex:auto;max-width:none}
 .formrow>[data-nid]{flex:none!important}
 .row{gap:6px}
 button{padding-inline:10px}
 input:not([type=range]),textarea,select{font-size:16px}
 .tabbar{scrollbar-width:none}
 .tabbar::-webkit-scrollbar{display:none}
}
@media(prefers-reduced-motion:reduce){
 .bar>i,.switch,.switch .thumb{transition:none}
 .bar.ind>i{animation:none}
}
</style></head><body>
<header><h1>AnsyLab</h1><span id="stat" role="status">连接中…</span></header>
<main>
  <img id="view" alt="camera" style="display:none">
  <div id="vtools">
    <button id="vshot" type="button">截图</button>
    <button id="vrec" type="button">录制</button>
    <button id="vpause" type="button" disabled>暂停</button>
    <button id="vsave" type="button" disabled>保存</button>
    <span id="vtip"></span>
  </div>
  <div id="widgets"></div>
  <div id="toast" role="status"></div>
</main>
<script>
const TOKEN = new URLSearchParams(location.search).get('t') || '';
const api = p => p + (TOKEN ? (p.includes('?') ? '&' : '?') + 't=' + TOKEN : '');
const view = document.getElementById('view');
let wantsStream = false;
let streamRetry = 0;
let streamViewer = '', streamSequence = 0;
function updateStream() {
  if (!wantsStream || document.hidden) {
    clearTimeout(streamRetry);
    streamRetry = 0;
    streamViewer = '';
    if (view.hasAttribute('src')) view.removeAttribute('src');
  } else if (!streamRetry && !view.hasAttribute('src')) {
    streamViewer = controllerId + '-' + (++streamSequence);
    view.src = api('/stream?viewer=' + encodeURIComponent(streamViewer));
  }
}
view.addEventListener('error', () => {
  if (!wantsStream || document.hidden || streamRetry) return;
  streamViewer = '';
  view.removeAttribute('src');
  streamRetry = setTimeout(() => { streamRetry = 0; updateStream(); }, 1500);
});
document.addEventListener('visibilitychange', updateStream);

// Chrome 收过有效 JPEG 后，MJPEG 超时断开可能保留最后一帧且不触发 error。
// 只核对本页面的订阅，不能因另一个观众仍在线就错过重连。
setInterval(async () => {
  const id = streamViewer;
  if (!id || document.hidden) return;
  const abort = new AbortController();
  const timer = setTimeout(() => abort.abort(), 3500);
  try {
    const r = await fetch(api('/api/webstat?viewer=' + encodeURIComponent(id)),
                          {signal: abort.signal, cache: 'no-store'});
    if (!r.ok) return;
    const info = await r.json();
    if (id === streamViewer && info.subscribed === false) {
      view.removeAttribute('src');
      updateStream();
    }
  } catch (_) {
    // 等连接恢复再核对。
  } finally {
    clearTimeout(timer);
  }
}, 4000);

const nodes = new Map();      // 控件 id -> builder 结果
const nodeEls = new Map();    // 任意节点 id -> 根 DOM 元素
let layoutKey = '';

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}
function field(w) {
  const c = el('div', 'field');
  if (w) {
    c._title = el('div', 'title');
    c.appendChild(c._title);
  }
  return c;
}

let toastTimer = 0;
function toast(msg) {
  const t = document.getElementById('toast');
  if (!t) return;
  t.textContent = msg;
  t.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove('show'), 2600);
}

async function send(id, action, value, control) {
  if (nodes.get(id)?.disabled && control?.phase !== 'end') return false;
  try {
    const r = await fetch(api('/api/widget'), {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({id, action, value, control}),
      keepalive: control?.phase === 'end'
    });
    let j = null;
    try { j = await r.json(); } catch (e) {}
    if (!r.ok || (j && j.ok === false)) {
      toast('操作失败：' + ((j && j.msg) || ('HTTP ' + r.status)));
    } else if (!j) {
      toast('操作已发送，但服务端没有返回结果');
    } else {
      return true;
    }
  } catch (e) {
    toast('网络错误：' + (e && e.message ? e.message : '连接失败'));
  }
  return false;
}

// ---------------------------------------------------------------- 控件构建
// 每种控件返回 {root, update(n), dispose?}。布局/容器由 renderNode 递归构建。
function svgElement(name, attrs = {}) {
  const e = document.createElementNS('http://www.w3.org/2000/svg', name);
  for (const [key, value] of Object.entries(attrs)) e.setAttribute(key, value);
  return e;
}

function buildMeter(w) {
  const gauge = w.type === 'Gauge';
  const c = field();
  c.classList.add(gauge ? 'gauge' : 'sparkline');
  c.setAttribute('role', gauge ? 'meter' : 'img');
  const row = el('div', gauge ? 'title' : 'row');
  const title = el('span', gauge ? '' : 'name');
  row.appendChild(title);
  const svg = svgElement('svg', {'aria-hidden': 'true', fill: 'none'});
  c.appendChild(row);
  c.appendChild(svg);

  let value, low, high, arc, area, line;
  if (gauge) {
    svg.setAttribute('viewBox', '0 0 240 140');
    const path = {d: 'M22 108 A98 98 0 0 1 218 108', 'stroke-width': 12, 'stroke-linecap': 'round'};
    svg.appendChild(svgElement('path', {...path, class: 'track'}));
    arc = svgElement('path', {...path, class: 'trace', pathLength: 100});
    svg.appendChild(arc);
    for (let i = 0; i <= 10; i++) {
      svg.appendChild(svgElement('line', {class: 'mark', x1: 34, y1: 108, x2: i % 5 ? 38 : 43,
                                          y2: 108, transform: 'rotate(' + (18 * i) + ' 120 108)'}));
    }
    value = svgElement('text', {class: 'gauge-readout', x: 120, y: 102, 'text-anchor': 'middle'});
    low = svgElement('text', {x: 12, y: 132});
    high = svgElement('text', {x: 228, y: 132, 'text-anchor': 'end'});
    svg.appendChild(value);
    svg.appendChild(low);
    svg.appendChild(high);
  } else {
    value = el('span', 'val');
    row.appendChild(value);
    svg.setAttribute('viewBox', '0 0 240 72');
    svg.setAttribute('preserveAspectRatio', 'none');
    svg.appendChild(svgElement('path', {class: 'track', d: 'M0 36 H240', 'stroke-dasharray': '3 4'}));
    area = svgElement('path', {class: 'tint', opacity: .12});
    line = svgElement('path', {class: 'trace', 'stroke-width': 2, 'vector-effect': 'non-scaling-stroke'});
    svg.appendChild(area);
    svg.appendChild(line);
  }

  function draw(n) {
    if (n._hidden) return;
    const lo = Number(n.min), hi = Number(n.max), v = Number(n.value);
    const fraction = p => hi > lo ? Math.max(0, Math.min(1, (p - lo) / (hi - lo))) : 0;
    const digits = Math.max(0, Math.min(10, Number(n.decimals) || 0));
    const text = v.toFixed(digits) + (n.unit ? ' ' + n.unit : '');
    if (title.textContent !== n.label) title.textContent = n.label || '';
    if (value.textContent !== text) value.textContent = text;
    if (gauge) {
      c.setAttribute('aria-label', n.label || '仪表盘');
      c.setAttribute('aria-valuemin', lo);
      c.setAttribute('aria-valuemax', hi);
      c.setAttribute('aria-valuenow', v);
      c.setAttribute('aria-valuetext', text);
      value.style.fontSize = Math.min(26, 202 / Math.max(1, text.length)) + 'px';
      low.textContent = lo;
      high.textContent = hi;
      arc.setAttribute('stroke-dasharray', (100 * fraction(v)) + ' 100');
      arc.style.display = v <= lo ? 'none' : '';
    } else {
      c.setAttribute('aria-label', (n.label || '趋势图') + ' ' + text);
      const pts = n.points || [];
      const coords = pts.map((p, i) => {
        const x = pts.length === 1 ? 238 : 2 + 236 * i / (pts.length - 1);
        return x.toFixed(2) + ' ' + (68 - 64 * fraction(p)).toFixed(2);
      });
      const path = coords.length ? 'M' + coords.join(' L') + (coords.length === 1 ? ' h0.1' : '') : '';
      line.setAttribute('d', path);
      area.setAttribute('d', coords.length > 1 ? path + ' L238 72 H2 Z' : '');
    }
  }
  return {root: c, update: draw};
}

function buildOption(w) {
  const toggle = w.type === 'Switch', radio = w.type === 'RadioButton';
  const row = el('button', 'opt');
  row.type = 'button';
  row.setAttribute('role', toggle ? 'switch' : radio ? 'radio' : 'checkbox');
  const mark = el('span', toggle ? 'switch' : radio ? 'dot' : 'box');
  const name = el('span', 'name');
  if (toggle) {
    mark.appendChild(el('span', 'thumb'));
    row.appendChild(name);
    row.appendChild(mark);
  } else {
    row.appendChild(mark);
    row.appendChild(name);
  }
  let val = false;
  row.addEventListener('click', () => {
    if (!radio || !val) send(w.id, 'set_flag', !val);
  });
  return {root: row, update(n) {
    val = !!n.value;
    row.setAttribute('aria-checked', String(val));
    mark.classList.toggle('on', val);
    name.textContent = n.text || n.label || (toggle ? '开关' : radio ? '选项' : '勾选');
  }};
}

function buildButton(w) {
  const b = el('button', 'wide');
  b.addEventListener('click', () => send(w.id, 'click', 0));
  return {root: b, update(n) {
    b.textContent = n.text || n.label || '点击';
    if (n.checkable) b.setAttribute('aria-pressed', String(!!n.checked));
    else b.removeAttribute('aria-pressed');
  }};
}

function buildSlider(w) {
  const c = field(), row = el('div', 'row');
  const nm = el('span', 'name'), val = el('span', 'val');
  row.appendChild(nm); row.appendChild(val);
  const r = el('input');
  r.type = 'range';
  c.appendChild(row); c.appendChild(r);
  let dragging = false;
  const paint = () => { val.textContent = r.value; };
  // Focus can outlive a drag indefinitely. Only protect the live gesture.
  r.addEventListener('pointerdown', () => { dragging = true; });
  for (const event of ['pointerup', 'pointercancel', 'lostpointercapture', 'blur']) {
    r.addEventListener(event, () => { dragging = false; });
  }
  r.addEventListener('input', paint);
  r.addEventListener('change', () => {
    dragging = false;
    send(w.id, 'set_value', Number(r.value));
  });
  return {
    root: c,
    update(n) {
      nm.textContent = n.label || '';
      const vertical = Number(n.orientation) === 1;
      r.setAttribute('aria-label', n.label || (n.type === 'Dial' ? '旋钮' : '滑块'));
      r.setAttribute('aria-orientation', vertical ? 'vertical' : 'horizontal');
      r.style.writingMode = vertical ? 'vertical-lr' : '';
      r.style.direction = vertical !== !!n.inverted ? 'rtl' : '';
      r.style.width = vertical ? 'auto' : '';
      r.style.height = vertical ? '140px' : '';
      if (n._inactive) dragging = false;
      if (dragging) return;
      r.min = n.min; r.max = n.max; r.step = n.step; r.value = n.value;
      paint();
    }
  };
}

function buildSpinBox(w) {
  const c = field(w);
  const row = el('div', 'row');
  const prefix = el('span', 'val'), suffix = el('span', 'val');
  const inp = el('input');
  inp.type = 'number';
  inp.style.textAlign = 'center';
  row.appendChild(prefix); row.appendChild(inp); row.appendChild(suffix);
  c.appendChild(row);
  inp.addEventListener('change', () => {
    if (inp.value !== '') send(w.id, 'set_value', Number(inp.value));
  });
  inp.addEventListener('keydown', ev => {
    if (!w.wrapping) return;
    const up = ev.key === 'ArrowUp' && Number(inp.value) >= w.max;
    const down = ev.key === 'ArrowDown' && Number(inp.value) <= w.min;
    if (up || down) {
      ev.preventDefault();
      inp.value = up ? w.min : w.max;
      send(w.id, 'set_value', Number(inp.value));
    }
  });
  return {
    root: c,
    update(n) {
      w = n;
      prefix.hidden = !n.prefix; prefix.textContent = n.prefix || '';
      suffix.hidden = !n.suffix; suffix.textContent = n.suffix || '';
      inp.setAttribute('aria-label', n.label || '数值');
      inp.min = n.min; inp.max = n.max; inp.step = n.step;
      if (document.activeElement !== inp) {
        inp.value = Number(n.value).toFixed(Math.max(0, Math.min(10, n.decimals || 0)));
      }
    }
  };
}

function buildLcd(w) {
  const c = field(w);
  const d = el('div', 'lcd', '');
  c.appendChild(d);
  const fmt = n => {
    const v = Number(n.value) || 0;
    const base = Number(n.mode) || 10;
    let raw;
    if (base === 16) raw = Math.round(v).toString(16).toUpperCase();
    else if (base === 8) raw = Math.round(v).toString(8);
    else if (base === 2) raw = Math.round(v).toString(2);
    else raw = Math.abs(v - Math.round(v)) < 1e-9 ? String(Math.round(v)) : v.toFixed(2);
    return raw.padStart(Math.max(1, n.digits || 4), ' ');
  };
  d.textContent = fmt(w);
  return {root: c, update(n) { d.textContent = fmt(n); }};
}

function buildSelect(w) {
  const c = field(), row = el('div', 'row');
  const nm = el('span', 'name', w.label || '');
  row.appendChild(nm);
  const sel = el('select');
  c.appendChild(row); row.appendChild(sel);
  const fill = (items, index) => {
    sel.innerHTML = '';
    items.forEach((it, i) => {
      const o = el('option', '', it);
      o.value = i;
      if (i === index) o.selected = true;
      sel.appendChild(o);
    });
  };
  sel.addEventListener('change', () => send(w.id, 'set_index', Number(sel.value)));
  return {
    root: c,
    update(n) {
      nm.textContent = n.label || ''; nm.style.display = n.label ? '' : 'none';
      const sig = JSON.stringify(n.items || []);
      if (sig !== sel._sig) { sel._sig = sig; fill(n.items || [], n.index); }
      if (sel.selectedIndex !== n.index) sel.selectedIndex = n.index;
      sel.setAttribute('aria-label', n.label || '选项');
    }
  };
}

function buildText(w) {
  const single = w.type === 'LineEdit';
  const c = field(w);
  const row = el('div', single ? 'row' : 'lay');
  const inp = el(single ? 'input' : 'textarea');
  const btn = el('button', single ? '' : 'wide', '确定');
  row.appendChild(inp); row.appendChild(btn);
  c.appendChild(row);
  // A state push may arrive between blur and the confirm click.
  let draft = false;
  inp.addEventListener('input', () => { draft = true; });
  const submit = async () => {
    if (inp.readOnly) return;
    const text = inp.value;
    if (await send(w.id, 'set_text', text) && inp.value === text) draft = false;
  };
  btn.addEventListener('click', submit);
  inp.addEventListener('keydown', e => {
    if (e.isComposing) return;
    if (single && e.key === 'Enter') submit();
    if (e.key === 'Escape') { draft = false; inp.value = w.text || ''; }
  });
  return {
    root: c,
    update(n) {
      w = n;
      if (single) {
        const mode = n.echoMode ? 'password' : 'text';
        if (inp.type !== mode) inp.type = mode;
        if (n.maxLength > 0) inp.maxLength = n.maxLength; else inp.removeAttribute('maxlength');
      } else {
        inp.style.maxHeight = n.maxHeight > 0 ? n.maxHeight + 'px' : '';
      }
      inp.readOnly = !!n.readOnly;
      inp.placeholder = n.placeholder || (single ? '输入内容' : '');
      inp.setAttribute('aria-label', n.label || inp.placeholder || '多行输入');
      btn.hidden = inp.readOnly;
      if (inp.readOnly) draft = false;
      if (!draft && inp.value !== (n.text || '')) inp.value = n.text || '';
    }
  };
}

function buildOutput(w) {
  const c = field(w);
  const pre = el('pre');
  pre.style.whiteSpace = 'pre-wrap';
  pre.style.wordBreak = 'break-all';
  c.appendChild(pre);
  return {
    root: c,
    update(n) {
      const t = n.text == null ? '' : String(n.text);
      pre.style.maxHeight = n.maxHeight > 0 ? n.maxHeight + 'px' : '';
      if (pre.textContent === t) return;
      pre.textContent = t;
      pre.scrollTop = pre.scrollHeight;
    }
  };
}

function buildProgress(w) {
  const c = field(), row = el('div', 'row');
  const name = el('span', 'name');
  row.appendChild(name);
  const val = el('span', 'val', '');
  row.appendChild(val);
  c.appendChild(row);
  const bar = el('div', 'bar'), fill = el('i');
  bar.appendChild(fill);
  c.appendChild(bar);
  return {
    root: c,
    update(n) {
      name.textContent = n.label || '';
      const ind = !!n.indeterminate;
      bar.classList.toggle('ind', ind);
      if (ind) {
        fill.style.width = '';
        val.textContent = '进行中';
      } else {
        const min = Number(n.min) || 0;
        const max = Number(n.max) > min ? Number(n.max) : 100;
        const p = Math.max(0, Math.min(1, ((Number(n.value) || 0) - min) / (max - min)));
        fill.style.width = (p * 100).toFixed(1) + '%';
        val.textContent = n.displayText != null ? n.displayText
          : (Math.round(n.value || 0) + ' / ' + Math.round(max));
      }
    }
  };
}

function buildPlot(w) {
  const c = field(w);
  const cv = el('canvas', 'plot');
  cv.width = 640; cv.height = 260;
  c.appendChild(cv);
  const ctx = cv.getContext('2d');
  const dark = window.matchMedia('(prefers-color-scheme: dark)');

  function draw(n) {
    if (n._hidden) return;
    const pts = n.points || [];
    const ch = Math.max(1, Math.min(5, n.channels || 1));
    const W = cv.width, H = cv.height;
    ctx.clearRect(0, 0, W, H);
    const COLORS = dark.matches ? ['#69d8c1', '#ff8982', '#79baf5', '#c1d997', '#fab762']
                                : ['#00796b', '#d94743', '#276fca', '#709319', '#ce7a0a'];
    ctx.strokeStyle = dark.matches ? '#2b403b' : '#dce6e4';
    ctx.lineWidth = 1;
    for (let i = 1; i <= 3; i++) {
      const y = H * i / 4;
      ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(W, y); ctx.stroke();
    }
    if (pts.length < 2) {
      ctx.fillStyle = '#999';
      ctx.font = '20px sans-serif';
      ctx.fillText('等待数据…', 12, 30);
      return;
    }
    let lo = Infinity, hi = -Infinity;
    for (const p of pts) {
      for (let k = 0; k < Math.min(ch, p.length); k++) {
        lo = Math.min(lo, p[k]);
        hi = Math.max(hi, p[k]);
      }
    }
    if (n.yMin != null && n.yMax != null && n.yMax > n.yMin) {
      lo = n.yMin; hi = n.yMax;
    } else if (hi - lo < 0.5) {
      const mid = (hi + lo) / 2;
      lo = mid - 0.25; hi = mid + 0.25;
    }
    const pad = (hi - lo) * 0.12;
    lo -= pad; hi += pad;
    const span = hi - lo;
    const maxPts = Math.max(2, n.max || 200);
    // 抽稀后保留原始采样点的时间跨度，满窗口时末点应在右边缘。
    const fraction = n.window > 0 ? 1 : Math.min(1, ((n.count || pts.length) - 1) / (maxPts - 1));
    const stepX = W * fraction / (pts.length - 1);

    for (let k = 0; k < ch; k++) {
      ctx.beginPath();
      ctx.strokeStyle = COLORS[k];
      ctx.lineWidth = 2;
      let started = false;
      for (let i = 0; i < pts.length; i++) {
        const p = pts[i];
        if (k >= p.length) continue;
        const x = i * stepX;
        const y = H - (p[k] - lo) / span * H;
        if (!started) { ctx.moveTo(x, y); started = true; }
        else ctx.lineTo(x, y);
      }
      if (started) ctx.stroke();
    }

    const lastP = pts[pts.length - 1];
    const names = ['x', 'y', 'z', 'c4', 'c5'];
    let txt = '';
    for (let k = 0; k < Math.min(ch, lastP.length); k++) {
      if (k) txt += '  ';
      txt += names[k] + '=' + Number(lastP[k]).toFixed(2);
    }
    ctx.fillStyle = dark.matches ? '#a3b9b3' : '#526765';
    ctx.font = '18px sans-serif';
    ctx.fillText(txt, 8, 22);
  }

  return {root: c, update: draw};
}

function buildImage(w) {
  const c = field(w);
  const img = el('img', 'shot');
  c.appendChild(img);
  let seq = -1;
  const load = n => {
    if (!n.hasImage) { img.style.display = 'none'; return; }
    if (n.imgSeq === seq) return;
    seq = n.imgSeq;
    img.style.display = 'block';
    img.src = api('/api/image?id=' + encodeURIComponent(n.id) + '&v=' + seq);
  };
  load(w);
  return {root: c, update: load};
}

function buildVideo(w) {
  const d = el('div', 'videohint', '视频画面显示在上方');
  return {root: d, update() {}};
}

// 序号跨布局重建递增，左右两侧由各自的按压指针控制。
const controllerId = Date.now().toString(36) + '-' + Math.random().toString(36).slice(2);
let axisSeq = 0;
const activePads = new Set();

function buildJoystick(w) {
  const c = field(w);
  const wrap = el('div', 'pads');
  const updaters = [];

  function makePad(second, x0, y0) {
    const pad = el('div', 'pad');
    const knob = el('div', 'knob');
    pad.appendChild(knob);
    const val = el('span', 'val', fmt(x0, y0));
    let pointer = null, timer = 0, heartbeat = 0, pending = false, generation = 0;
    let busy = false;
    let holdUntil = 0;
    let cx = x0, cy = y0;

    function fmt(x, y) {
      return (x >= 0 ? '+' : '') + Number(x).toFixed(2) + ', ' +
             (y >= 0 ? '+' : '') + Number(y).toFixed(2);
    }
    function paint(x, y) {
      cx = x; cy = y;
      knob.style.left = (50 + x * 34) + '%';
      knob.style.top = (50 - y * 34) + '%';
      val.textContent = fmt(x, y);
    }
    function pos(ev) {
      const r = pad.getBoundingClientRect();
      const mx = r.left + r.width / 2, my = r.top + r.height / 2;
      let dx = ev.clientX - mx, dy = ev.clientY - my;
      const maxR = Math.max(1, r.width / 2 - r.width * 0.16);
      const d = Math.hypot(dx, dy);
      if (d > maxR) { dx = dx / d * maxR; dy = dy / d * maxR; }
      return [Math.max(-1, Math.min(1, dx / maxR)),
              Math.max(-1, Math.min(1, -dy / maxR))];
    }
    async function transmit(phase) {
      if (phase === 'hold' && (busy || pointer === null)) return;
      const ticket = generation;
      pending = false;
      busy = true;
      const ok = await send(w.id, 'set_joystick', [cx, cy, second],
                            {client: controllerId, seq: ++axisSeq, phase});
      if (ticket !== generation) return;
      busy = false;
      if (!ok && pointer !== null) stop();
    }
    function stop(ev) {
      if (pointer === null || (ev && ev.pointerId != null && ev.pointerId !== pointer)) return;
      pointer = null;
      generation++;
      activePads.delete(pad);
      document.body.classList.toggle('dragging', activePads.size > 0);
      clearTimeout(timer);
      clearInterval(heartbeat);
      timer = heartbeat = 0;
      pending = busy = false;
      document.removeEventListener('pointerup', stop, true);
      document.removeEventListener('pointercancel', stop, true);
      document.removeEventListener('visibilitychange', onVisibility);
      window.removeEventListener('blur', stop);
      window.removeEventListener('pagehide', stop);
      paint(0, 0);
      holdUntil = Date.now() + 400;
      transmit('end');
    }
    function onVisibility() { if (document.hidden) stop(); }
    pad.addEventListener('pointerdown', ev => {
      if (pointer !== null || document.hidden || nodes.get(w.id)?.disabled) return;
      ev.preventDefault();
      generation++;
      pointer = ev.pointerId;
      activePads.add(pad);
      document.body.classList.add('dragging');
      try { pad.setPointerCapture(pointer); } catch (e) {}
      document.addEventListener('pointerup', stop, true);
      document.addEventListener('pointercancel', stop, true);
      document.addEventListener('visibilitychange', onVisibility);
      window.addEventListener('blur', stop);
      window.addEventListener('pagehide', stop);
      paint(...pos(ev));
      transmit('begin');
      heartbeat = setInterval(() => transmit('hold'), 200);
    });
    pad.addEventListener('pointermove', ev => {
      if (ev.pointerId !== pointer) return;
      ev.preventDefault();
      paint(...pos(ev));
      pending = true;
      if (!timer) timer = setTimeout(() => {
        timer = 0;
        if (pending) transmit('hold');
      }, 50);
    });
    pad.addEventListener('lostpointercapture', stop);

    paint(x0, y0);
    updaters.push({
      paint, stop,
      isDragging: () => pointer !== null,
      isHolding: () => Date.now() < holdUntil,
      second
    });
    return [pad, val];
  }

  const [p1, v1] = makePad(false, w.x || 0, w.y || 0);
  const w1 = el('div', 'padwrap');
  w1.appendChild(p1); w1.appendChild(v1);
  wrap.appendChild(w1);
  c.appendChild(wrap);

  return {
    root: c,
    dispose() { for (const u of updaters) u.stop(); },
    update(n) {
      for (const u of updaters) {
        if (u.isDragging() || u.isHolding()) continue;
        u.paint(u.second ? (n.x2 || 0) : (n.x || 0),
                u.second ? (n.y2 || 0) : (n.y || 0));
      }
    }
  };
}

function buildList(w) {
  const c = field(w);
  const box = el('div', 'list');
  c.appendChild(box);
  let sig = '';
  let selected = -1;
  return {
    root: c,
    update(n) {
      box.style.maxHeight = n.maxHeight > 0 ? n.maxHeight + 'px' : '';
      const s = JSON.stringify(n.items || []);
      if (s !== sig) {
        sig = s;
        selected = -1;
        box.innerHTML = '';
        (n.items || []).forEach((item, i) => {
          const row = el('button', 'listrow', item);
          row.addEventListener('click', () => send(w.id, 'set_index', i));
          box.appendChild(row);
        });
      }
      if (selected !== n.index) {
        box.children[selected]?.classList.remove('on');
        box.children[n.index]?.classList.add('on');
        selected = n.index;
      }
    }
  };
}

function buildTable(w) {
  const c = field(w);
  const wrap = el('div');
  wrap.style.overflowX = 'auto';
  c.appendChild(wrap);
  const draw = n => {
    wrap.style.maxHeight = n.maxHeight > 0 ? n.maxHeight + 'px' : '';
    const sig = JSON.stringify([n.cols, n.header, n.cells]);
    if (sig === wrap._sig) return;
    wrap._sig = sig;
    wrap.innerHTML = '';
    const tbl = el('table', 'tbl');
    const cols = n.cols || 0;
    if (!cols) return;
    const head = n.header || [];
    if (head.length) {
      const tr = el('tr');
      for (let i = 0; i < cols; i++) tr.appendChild(el('th', '', head[i] || ''));
      tbl.appendChild(tr);
    }
    (n.cells || []).forEach(row => {
      const tr = el('tr');
      for (let i = 0; i < cols; i++) tr.appendChild(el('td', '', (row && row[i]) || ''));
      tbl.appendChild(tr);
    });
    wrap.appendChild(tbl);
  };
  draw(w);
  return {root: c, update: draw};
}

const BUILDERS = {
  Label: w => {
    const d = el('div');
    d.style.padding = '4px';
    const tx = el('div', '', w.text || w.label || '');
    const img = el('img', 'shot');
    img.style.display = 'none';
    d.appendChild(img); d.appendChild(tx);
    let seq = -1;
    const load = n => {
      const t = n.text || n.label || '';
      if (tx.textContent !== t) tx.textContent = t;
      d.style.textAlign = ['left', 'center', 'right'][n.align || 0] || 'left';
      if (!n.hasImage) { img.style.display = 'none'; return; }
      if (n.imgSeq === seq) return;
      seq = n.imgSeq;
      img.style.display = 'block';
      img.src = api('/api/image?id=' + encodeURIComponent(n.id) + '&v=' + seq);
    };
    load(w);
    return {root: d, update: load};
  },
  Header: w => {
    const d = el('h3', '', w.text || w.label || '');
    return {root: d, update(n) { d.textContent = n.text || n.label || ''; }};
  },
  Divider: w => ({root: el('hr'), update() {}}),
  PushButton: buildButton,
  Switch: buildOption,
  CheckBox: buildOption,
  RadioButton: buildOption,
  Slider: buildSlider,
  SpinBox: buildSpinBox,
  DoubleSpinBox: buildSpinBox,
  Dial: buildSlider,
  LCDNumber: buildLcd,
  Gauge: buildMeter,
  Sparkline: buildMeter,
  ComboBox: buildSelect,
  ListWidget: buildList,
  TableWidget: buildTable,
  LineEdit: buildText,
  TextEdit: buildText,
  PlainTextEdit: buildText,
  TextBrowser: buildOutput,
  ProgressBar: buildProgress,
  Plot: buildPlot,
  ImageWidget: buildImage,
  VideoWidget: buildVideo,
  Joystick: buildJoystick,
};

// ---------------------------------------------------------------- 布局树渲染

function applyDisplay(ele, w) {
  const hidden = ele._stackHidden || (w && w.visible === false);
  ele.style.display = hidden ? 'none' : '';
  if (ele._formRow) ele._formRow.style.display = hidden ? 'none' : '';
}

function updateCommon(n, w) {
  if (!n || !w) return;
  applyDisplay(n.root, w);
  n.root.title = w.tooltip || '';
  if (n.root._title) {
    n.root._title.hidden = !w.label;
    if (n.root._title.textContent !== (w.label || '')) n.root._title.textContent = w.label || '';
  }
  const disabled = w._inactive || w.enabled === false;
  if (disabled !== n.disabled) {
    if (disabled && n.dispose) n.dispose();
    n.disabled = disabled;
    n.root.inert = disabled;
    n.root.setAttribute('aria-disabled', String(disabled));
    if ('disabled' in n.root) n.root.disabled = disabled;
    n.root.querySelectorAll('button,input,select,textarea').forEach(e => {
      if (e.closest('[data-nid]') === n.root) e.disabled = disabled;
    });
  }
  if (n.update) n.update(w);
}

function isExpandingNode(node) {
  if (!node) return false;
  if (node.kind === 'layout') return node.type !== 'form';
  const t = node.type;
  return ['Gauge', 'Sparkline', 'Slider', 'ProgressBar', 'LineEdit', 'TextEdit', 'PlainTextEdit',
          'TextBrowser', 'ComboBox', 'Plot', 'ImageWidget', 'ListWidget',
          'TableWidget', 'SpinBox', 'DoubleSpinBox', 'ScrollArea', 'Widget',
          'GroupBox', 'TabWidget', 'StackedWidget', 'Splitter'].indexOf(t) >= 0;
}

function applyGrow(ele, c, node, parentType) {
  const s = Number(c.stretch) || 0;
  if (parentType === 'vbox') {
    if (s > 0) ele.style.flexGrow = String(s);
  } else if (parentType === 'hbox' || parentType === 'splitter') {
    if (s > 0) ele.style.flexGrow = String(s);
    else if (parentType === 'splitter') ele.style.flexGrow = '1';
    else if (isExpandingNode(node)) ele.style.flexGrow = '1';
    ele.style.minWidth = '0';
  }
}

function renderChild(c, parentType, parentNode) {
  if (c.spacer || !c.node) {
    const sp = el('div', 'spacer');
    sp.style.flexGrow = String(Math.max(1, Number(c.stretch) || 1));
    return sp;
  }
  const node = c.node;
  const ele = renderNode(node);
  applyGrow(ele, c, node, parentType);

  if (parentType === 'grid') {
    const col = Math.max(0, Number(c.col) || 0);
    const row = Math.max(0, Number(c.row) || 0);
    ele.style.gridColumn = (col + 1) + ' / span ' + Math.max(1, Number(c.colSpan) || 1);
    ele.style.gridRow = (row + 1) + ' / span ' + Math.max(1, Number(c.rowSpan) || 1);
    ele.style.minWidth = '0';
  }
  return ele;
}

function padCss(margins) {
  if (!margins) return '';
  const [left, top, right, bottom] = margins;
  return [top, right, bottom, left].map(m => Math.max(0, Number(m) || 0) + 'px').join(' ');
}

function renderLayoutChildren(container, node, cls, dir) {
  container.className = 'lay ' + cls;
  if (node.spacing != null) container.style.gap = (Number(node.spacing) || 0) + 'px';
  if (node.margins) container.style.padding = padCss(node.margins);
  for (const c of node.children || []) {
    container.appendChild(renderChild(c, node.type, node));
  }
}

function renderLayout(node) {
  let root;
  if (node.type === 'vbox') {
    root = el('div');
    renderLayoutChildren(root, node, 'vbox', 'column');
  } else if (node.type === 'hbox') {
    root = el('div');
    renderLayoutChildren(root, node, 'hbox', 'row');
    root.classList.add('hrow');
  } else if (node.type === 'grid') {
    root = el('div');
    root.className = 'lay grid';
    if (node.spacing != null) root.style.gap = (Number(node.spacing) || 0) + 'px';
    if (node.margins) root.style.padding = padCss(node.margins);
    const children = node.children || [];
    let cols = 1;
    for (const c of children) {
      cols = Math.max(cols, Math.max(0, Number(c.col) || 0) + Math.max(1, Number(c.colSpan) || 1));
    }
    const weights = {};
    for (const k in (node.colStretch || {})) weights[Number(k)] = Number(node.colStretch[k]);
    for (const c of children) {
      if (c.node && !c.spacer && isExpandingNode(c.node)) {
        const col = Math.max(0, Number(c.col) || 0);
        if (!weights[col]) weights[col] = 1;
      }
    }
    const spec = [];
    for (let i = 0; i < cols; i++) spec.push(weights[i] ? ('minmax(0,' + weights[i] + 'fr)') : 'auto');
    root.style.gridTemplateColumns = spec.join(' ');
    for (const c of children) root.appendChild(renderChild(c, 'grid', node));
  } else if (node.type === 'form') {
    root = el('div');
    root.className = 'lay form';
    if (node.spacing != null) root.style.gap = (Number(node.spacing) || 0) + 'px';
    if (node.margins) root.style.padding = padCss(node.margins);
    for (const c of node.children || []) {
      if (c.spacer || !c.node) continue;
      const row = el('div', 'formrow');
      if (c.title) row.appendChild(el('div', 'flabel', c.title));
      const ele = renderChild(c, 'form', node);
      ele._formRow = row;
      applyDisplay(ele, c.node);
      ele.style.flex = '1 1 0';
      ele.style.minWidth = '0';
      row.appendChild(ele);
      root.appendChild(row);
    }
  } else if (node.type === 'stack') {
    root = el('div');
    root.className = 'lay stack';
    if (node.margins) root.style.padding = padCss(node.margins);
    const pages = [];
    for (const c of node.children || []) {
      if (c.spacer || !c.node) continue;
      const ele = renderNode(c.node);
      ele.style.minWidth = '0';
      root.appendChild(ele);
      pages.push({ele, node: c.node});
    }
    const update = n => {
      const idx = Number(n.currentIndex) || 0;
      pages.forEach((p, i) => {
        p.ele._stackHidden = i !== idx;
        if (p.node.kind === 'layout') p.ele.style.display = p.ele._stackHidden ? 'none' : '';
        else applyDisplay(p.ele, p.node);
      });
    };
    update(node);
    layoutUpdaters.set(node.id, update);
  } else {
    root = el('div');
    renderLayoutChildren(root, node, 'vbox', 'column');
  }
  root.dataset.nid = node.id;
  nodeEls.set(node.id, root);
  return root;
}

function renderChildrenVbox(container, node, gap) {
  container.classList.add('lay', 'vbox');
  container.style.gap = (gap == null ? 6 : gap) + 'px';
  container.style.minWidth = '0';
  for (const c of node.children || []) container.appendChild(renderChild(c, 'vbox', node));
}

function renderTabs(node) {
  const root = el('div', 'tabs');
  const bar = el('div', 'tabbar');
  bar.setAttribute('role', 'tablist');
  root.appendChild(bar);
  const pages = [];
  const tabs = [];
  (node.children || []).forEach((c, i) => {
    const tab = el('button', 'tab', c.title || ('页 ' + (i + 1)));
    tab.type = 'button';
    tab.setAttribute('role', 'tab');
    tab.addEventListener('keydown', ev => {
      const delta = ev.key === 'ArrowLeft' ? -1 : ev.key === 'ArrowRight' ? 1 : 0;
      if (delta) {
        ev.preventDefault();
        const next = tabs[(i + delta + tabs.length) % tabs.length];
        next.focus();
        next.click();
      }
    });
    tab.addEventListener('click', () => send(node.id, 'set_index', i));
    bar.appendChild(tab);
    tabs.push(tab);
    if (c.node) {
      const ele = renderNode(c.node);
      root.appendChild(ele);
      pages.push({ele, node: c.node});
    }
  });
  let selected = -1;
  const update = n => {
    const idx = Number(n.currentIndex) || 0;
    tabs.forEach((t, i) => {
      const label = n.children[i].title || ('页 ' + (i + 1));
      if (t.textContent !== label) t.textContent = label;
      t.classList.toggle('on', i === idx);
      t.setAttribute('aria-selected', String(i === idx));
      t.tabIndex = i === idx ? 0 : -1;
    });
    if (idx !== selected && tabs[idx]) {
      selected = idx;
      // Select the matching tab after mounting without scrolling the page.
      requestAnimationFrame(() => {
        if (idx !== selected || !bar.isConnected) return;
        const target = tabs[idx].getBoundingClientRect();
        const viewport = bar.getBoundingClientRect();
        if (target.left < viewport.left) bar.scrollLeft += target.left - viewport.left;
        else if (target.right > viewport.right) bar.scrollLeft += target.right - viewport.right;
      });
    }
    pages.forEach((p, i) => {
      p.ele._stackHidden = i !== idx;
      if (p.node.kind === 'layout') p.ele.style.display = p.ele._stackHidden ? 'none' : '';
      else applyDisplay(p.ele, p.node);
    });
  };
  update(node);
  return {root, update};
}

function renderStacked(node) {
  const root = el('div', 'lay stack');
  const pages = [];
  (node.children || []).forEach(c => {
    if (!c.node) return;
    const ele = renderNode(c.node);
    root.appendChild(ele);
    pages.push({ele, node: c.node});
  });
  const update = n => {
    const idx = Number(n.currentIndex) || 0;
    pages.forEach((p, i) => {
      p.ele._stackHidden = i !== idx;
      if (p.node.kind === 'layout') p.ele.style.display = p.ele._stackHidden ? 'none' : '';
      else applyDisplay(p.ele, p.node);
    });
  };
  update(node);
  return {root, update};
}

function renderContainerWidget(node) {
  const t = node.type;
  if (t === 'Widget') {
    const box = el('div');
    renderChildrenVbox(box, node, 6);
    return {root: box, update() {}};
  }
  if (t === 'GroupBox') {
    const box = el('div', 'groupbox');
    const title = el('div', 'gtitle');
    const cb = el('span', 'box');
    const titleTx = el('span', '', node.text || node.label || '');
    title.appendChild(cb); title.appendChild(titleTx);
    let checkable = !!node.checkable, checked = !!node.checked;
    title.addEventListener('click', () => {
      if (checkable) send(node.id, 'set_flag', !checked);
    });
    title.addEventListener('keydown', ev => {
      if (checkable && (ev.key === 'Enter' || ev.key === ' ')) {
        ev.preventDefault();
        title.click();
      }
    });
    box.appendChild(title);
    const body = el('div');
    renderChildrenVbox(body, node, 6);
    box.appendChild(body);
    return {
      root: box,
      update(st) {
        checkable = !!st.checkable;
        checked = !!st.checked;
        const tx = st.text || st.label || '';
        titleTx.textContent = tx;
        title.style.display = (tx || checkable) ? '' : 'none';
        cb.hidden = !checkable;
        cb.classList.toggle('on', checked);
        if (checkable) {
          title.tabIndex = 0;
          title.setAttribute('role', 'checkbox');
          title.setAttribute('aria-checked', String(checked));
        } else {
          title.removeAttribute('tabindex');
          title.removeAttribute('role');
          title.removeAttribute('aria-checked');
        }
        title.style.cursor = checkable ? 'pointer' : '';
      }
    };
  }
  if (t === 'ScrollArea') {
    const box = el('div', 'scrollbox');
    for (const c of node.children || []) box.appendChild(renderChild(c, 'vbox', node));
    return {root: box, update(n) { box.style.maxHeight = (Number(n.maxHeight) || 220) + 'px'; }};
  }
  if (t === 'TabWidget') return renderTabs(node);
  if (t === 'StackedWidget') return renderStacked(node);
  if (t === 'Splitter') {
    const box = el('div', 'lay');
    box.classList.add(Number(node.orientation) === 1 ? 'vbox' : 'hrow');
    box.style.gap = '6px';
    const ptype = Number(node.orientation) === 1 ? 'vbox' : 'splitter';
    for (const c of node.children || []) box.appendChild(renderChild(c, ptype, node));
    return {root: box, update() {}};
  }
  const d = el('div');
  return {root: d, update() {}};
}

const layoutUpdaters = new Map();

function renderNode(node) {
  if (!node) return el('div');
  if (node.kind === 'layout') return renderLayout(node);
  const t = node.type;
  if (['Widget', 'GroupBox', 'ScrollArea', 'TabWidget', 'StackedWidget', 'Splitter'].indexOf(t) >= 0) {
    const n = renderContainerWidget(node);
    n.type = t;
    n.root.dataset.nid = node.id;
    updateCommon(n, node);
    nodes.set(node.id, n);
    nodeEls.set(node.id, n.root);
    return n.root;
  }
  const builder = BUILDERS[t];
  if (!builder) {
    const d = el('div');
    nodeEls.set(node.id, d);
    return d;
  }
  const n = builder(node);
  n.type = t;
  nodes.set(node.id, n);
  nodeEls.set(node.id, n.root);
  n.root.dataset.nid = node.id;
  updateCommon(n, node);
  return n.root;
}

// Each state message is a fresh snapshot. Traverse hidden branches too so
// held joysticks are released when a parent is hidden or a tab changes.
function syncAvailability(node, visible = true, enabled = true) {
  if (!node) return false;
  visible = visible && node.visible !== false;
  enabled = enabled && node.enabled !== false;
  node._inactive = !visible || !enabled;
  node._hidden = !visible;
  if (node.type === 'GroupBox' && node.checkable && !node.checked) enabled = false;
  const stack = ['TabWidget', 'StackedWidget', 'stack'].includes(node.type);
  const index = Number(node.currentIndex) || 0;
  let video = visible && node.type === 'VideoWidget';
  (node.children || []).forEach((c, i) => {
    if (syncAvailability(c.node, visible && (!stack || i === index), enabled)) video = true;
  });
  return video;
}

function childKey(c) {
  if (c.spacer || !c.node) return '_' + (c.stretch || 0);
  return [c.stretch, c.row, c.col, c.rowSpan, c.colSpan, c.title || ''].join('/') + '=' + treeKey(c.node);
}

function treeKey(node) {
  if (!node) return '';
  if (node.kind === 'layout') {
    return node.id + ':' + node.type + ':' + node.spacing + ':' + JSON.stringify(node.margins) +
           ':' + JSON.stringify(node.colStretch || {}) + ':' + JSON.stringify(node.rowStretch || {}) +
           '[' + (node.children || []).map(childKey).join(',') + ']';
  }
  let k = node.id + ':' + node.type;
  if (node.type === 'Splitter') k += ':' + node.orientation;
  if (node.type === 'TabWidget') k += '[' + (node.children || []).map(c => treeKey(c.node)).join(',') + ']';
  else if (node.children) k += '[' + node.children.map(childKey).join(',') + ']';
  return k;
}

function updateTree(node) {
  if (!node) return;
  if (node.kind === 'layout') {
    const up = layoutUpdaters.get(node.id);
    if (up) up(node);
    for (const c of node.children || []) if (c.node) updateTree(c.node);
    return;
  }
  const n = nodes.get(node.id);
  if (n) updateCommon(n, node);
  if (node.children) for (const c of node.children) if (c.node) updateTree(c.node);
}

function rebuild(tree) {
  for (const n of nodes.values()) if (n.dispose) n.dispose();
  layoutUpdaters.clear();
  const box = document.getElementById('widgets');
  box.innerHTML = '';
  nodes.clear();
  nodeEls.clear();
  if (tree) box.appendChild(renderNode(tree));
}

function applyTree(msg) {
  const tree = msg && msg.tree;
  if (!tree) return;
  wantsStream = syncAvailability(tree);
  view.style.display = wantsStream ? 'block' : 'none';
  updateStream();
  if (window.__acSetVideoTools) window.__acSetVideoTools(wantsStream);
  const key = treeKey(tree);
  if (key !== layoutKey) {
    layoutKey = key;
    rebuild(tree);
  } else {
    updateTree(tree);
  }
  const stat = document.getElementById('stat');
  if (stat.textContent !== '已连接') stat.textContent = '已连接';
  stat.classList.add('online');
}

async function refresh() {
  try {
    const r = await fetch(api('/api/widgets'));
    const msg = JSON.parse(await r.text());
    if (!wsOk) applyTree(msg);
  } catch (e) {
    if (!wsOk) {
      const stat = document.getElementById('stat');
      stat.textContent = '断开';
      stat.classList.remove('online');
    }
  }
}

// ---------------------------------------------------------------- 实时通道
// 优先用 WebSocket 推送控件状态；连不上就退回 1 秒轮询。
let wsOk = false;

function connectWs() {
  let ws;
  try {
    const proto = location.protocol === 'https:' ? 'wss://' : 'ws://';
    ws = new WebSocket(proto + location.host + '/ws');
  } catch (e) {
    return;
  }
  ws.onopen = () => { wsOk = true; };
  ws.onmessage = ev => {
    try { applyTree(JSON.parse(ev.data)); } catch (e) {}
  };
  ws.onclose = () => {
    wsOk = false;
    setTimeout(connectWs, 3000);
  };
  ws.onerror = () => { try { ws.close(); } catch (e) {} };
}

refresh();
connectWs();
setInterval(() => { if (!wsOk) refresh(); }, 1000);

// ------------------------------------------------------------------ 视频工具
// 这几个按钮只跟着视频控件走：截图/录制都在浏览器本地完成，和 demo 无关。
(function () {
  const img = document.getElementById('view');
  const bar = document.getElementById('vtools');
  const bShot = document.getElementById('vshot');
  const bRec = document.getElementById('vrec');
  const bPause = document.getElementById('vpause');
  const bSave = document.getElementById('vsave');
  const tip = document.getElementById('vtip');
  if (!img || !bar) return;

  const cv = document.createElement('canvas');
  const ctx = cv.getContext('2d');
  let rec = null, chunks = [], timer = 0, paused = false, recMime = '';

  function frame() {
    const w = img.naturalWidth || img.width;
    const h = img.naturalHeight || img.height;
    if (!w || !h) return false;
    if (cv.width !== w || cv.height !== h) { cv.width = w; cv.height = h; }
    try { ctx.drawImage(img, 0, 0, w, h); } catch (e) { return false; }
    return true;
  }

  function stamp() {
    const d = new Date();
    const p = n => String(n).padStart(2, '0');
    return d.getFullYear() + p(d.getMonth() + 1) + p(d.getDate()) + '_' +
           p(d.getHours()) + p(d.getMinutes()) + p(d.getSeconds());
  }

  function download(blob, name) {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = name;
    document.body.appendChild(a);
    a.click();
    setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
  }

  function setBusy(recording) {
    bRec.disabled = recording;
    bSave.disabled = !recording;
    bPause.disabled = !recording;
    if (!recording) { bPause.textContent = '暂停'; paused = false; }
  }

  bShot.addEventListener('click', () => {
    if (!frame()) { tip.textContent = '还没有画面'; return; }
    cv.toBlob(b => {
      if (b) { download(b, 'ansylab_' + stamp() + '.png'); tip.textContent = '截图已下载'; }
    }, 'image/png');
  });

  bRec.addEventListener('click', () => {
    if (typeof MediaRecorder === 'undefined') {
      tip.textContent = '这个浏览器不支持录制';
      return;
    }
    if (!frame()) { tip.textContent = '还没有画面'; return; }
    try {
      const stream = cv.captureStream(10);
      // 优先 MP4（Chrome 126+ 支持 H.264 in MP4），不支持再退回 WebM
      const CANDIDATES = [
        'video/mp4;codecs=avc1.42E01E',
        'video/mp4;codecs=avc1',
        'video/mp4',
        'video/webm;codecs=vp9',
        'video/webm'
      ];
      const mime = CANDIDATES.find(t => MediaRecorder.isTypeSupported(t)) || '';
      recMime = mime;
      rec = new MediaRecorder(stream, mime
        ? { mimeType: mime, videoBitsPerSecond: 4000000 }
        : { videoBitsPerSecond: 4000000 });
    } catch (e) {
      tip.textContent = '录制启动失败：' + e.message;
      return;
    }
    chunks = [];
    rec.ondataavailable = e => { if (e.data && e.data.size) chunks.push(e.data); };
    rec.onstop = () => {
      clearInterval(timer);
      timer = 0;
      const isMp4 = recMime.indexOf('mp4') >= 0;
      const blob = new Blob(chunks, { type: isMp4 ? 'video/mp4' : 'video/webm' });
      chunks = [];
      rec = null;
      setBusy(false);
      if (blob.size > 0) {
        download(blob, 'ansylab_' + stamp() + (isMp4 ? '.mp4' : '.webm'));
        tip.textContent = '录像已下载（' + Math.round(blob.size / 1024) + ' KB）';
      } else {
        tip.textContent = '没有录到内容';
      }
    };
    rec.start(200);
    timer = setInterval(frame, 100);   // 10fps 把 MJPEG 画面画进 canvas
    setBusy(true);
    tip.textContent = '录制中…';
  });

  bPause.addEventListener('click', () => {
    if (!rec) return;
    if (rec.state === 'paused') {
      rec.resume();
      paused = false;
      bPause.textContent = '暂停';
      tip.textContent = '录制中…';
    } else {
      rec.pause();
      paused = true;
      bPause.textContent = '继续';
      tip.textContent = '已暂停';
    }
  });

  bSave.addEventListener('click', () => {
    if (!rec) return;
    tip.textContent = '正在保存…';
    rec.stop();
  });

  // 有视频控件才显示这排按钮
  window.__acSetVideoTools = show => {
    bar.style.display = show ? 'flex' : 'none';
  };
})();

console.log('AnsyLab page v5');
</script></body></html>
"""
