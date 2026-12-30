"""AnsyLab 的 Python 运行时（第二阶段：零拷贝）。

和第一阶段的区别
----------------
第一阶段：Kotlin 每帧 `ByteArray(1.2MB)` → Chaquopy 转成 Python bytes（又一次拷贝）
          → numpy 视图 → cv2 处理 → `tobytes()`（再一次拷贝）→ Kotlin 再拷进 Bitmap。
          一帧下来 5~6 MB 垃圾，30fps 就是 180 MB/s。

第二阶段：相机帧由 native 三缓冲池承载（一次 memcpy，无法避免，因为 CameraX 的
          buffer 必须尽快还回去）；Python 通过 JNI 拿到 native 地址，用 ctypes
          在地址上建 numpy 视图，**像素零拷贝**；显示则直接画进 native 显示缓冲
          （cv2 的 dst 参数），处理完只发一次轻量通知。

          注意这里不用 ctypes.CDLL 打开 .so：AGP 默认 extractNativeLibs=false，
          库没有解压到磁盘，dlopen 会失败，所以指针一律通过 JNI 取。

用法
----
    import ansylab
    cam = ansylab.Camera(640, 480)
    view = ansylab.VideoWidget()      # 视频显示控件（自动挂到页面根布局并拉伸）

    # 零分配写法：写进自己复用的缓冲
    buf = None
    while True:
        frame = cam.read_into(buf)
        if buf is None:
            buf = frame
        view.show(frame)

    # 或者拿一个受管的视图（离开 with 后内存会还给帧池）
    with cam.frame() as f:
        print(f.rgba.shape, f.width, f.height)
"""

import ctypes
import json
import collections
import math
import os
import threading
import time

import cv2
import numpy as np
from java import jclass

_Bridge = jclass("com.ansylab.vision.PyBridge")
_Native = jclass("com.ansylab.vision.NativeCamera")

__all__ = [
    "Camera", "Frame", "display", "clear_widgets", "YOLO", "log", "stats",
    "Imu", "imu", "imu_available", "Magnetometer", "magnetometer", "Speaker",
    "Microphone", "Bluetooth", "BluetoothSerial", "Ble", "BleUart",
    "magnetometer_available", "Serial", "serial_list", "running", "sleep", "web",
    "exec_", "exec", "process_events",
    # 布局
    "Layout", "VBoxLayout", "HBoxLayout", "GridLayout", "FormLayout",
    "StackedLayout", "Widget", "GroupBox", "ScrollArea", "TabWidget",
    "StackedWidget", "Splitter", "root",
    # 方向 / 对齐常量
    "Horizontal", "Vertical", "AlignLeft", "AlignCenter", "AlignRight",
    "ScaleFit", "ScaleCrop", "ScaleStretch", "Pixmap",
    # 控件
    "Label", "Header", "Divider", "PushButton", "CheckBox", "RadioButton",
    "Switch", "Slider", "SpinBox", "DoubleSpinBox", "LineEdit", "TextEdit",
    "PlainTextEdit", "TextBrowser", "ProgressBar", "Dial", "LCDNumber",
    "ComboBox", "ListWidget", "TableWidget", "Plot", "ImageWidget",
    "Joystick", "VideoWidget", "Gauge", "Sparkline",
    # 旧版工厂（兼容老程序）
    "slider", "button", "toggle", "label", "text_input", "text_output",
    "joystick", "double_joystick", "combo_box", "progress_bar", "image",
    "checkbox", "radio_group", "text_field", "plot", "divider", "header",
    "data_root", "probe_model", "npu_diag", "npu_quick", "save_text",
]

_display_cache = None  # (w, h, ndarray)


def __getattr__(name):
    if name == "Speaker":
        from ansylab_speaker import Speaker
        return Speaker
    if name == "Microphone":
        from ansylab_microphone import Microphone
        return Microphone
    if name in ("Bluetooth", "BluetoothSerial", "Ble", "BleUart"):
        import ansylab_bluetooth
        return getattr(ansylab_bluetooth, name)
    raise AttributeError("module 'ansylab' has no attribute %r" % name)


def _view(addr, width, height, row_stride=None):
    """在 native 地址上建一个 (h, w, 4) 的 uint8 视图，不拷贝。

    row_stride 是每行的**字节数**。真机上它常常大于 width*4（行尾 padding），
    这时必须用 strides 建视图，否则每行会读偏，画面呈斜向撕裂。
    """
    if not addr:
        raise RuntimeError("native 返回了空指针")
    if row_stride is None or row_stride < width * 4:
        row_stride = width * 4

    # 最后一行可能没有行尾填充，视图只覆盖实际像素。
    total = row_stride * (height - 1) + width * 4
    buffer = (ctypes.c_uint8 * total).from_address(int(addr))
    if row_stride == width * 4:
        return np.frombuffer(buffer, dtype=np.uint8).reshape((height, width, 4))

    return np.ndarray(
        shape=(height, width, 4),
        dtype=np.uint8,
        buffer=buffer,
        strides=(row_stride, 4, 1),
    )


# 当前脚本的会话代号：PyBridge 每开一次新脚本就 +1。
# 旧脚本线程发现代号变了会自己退出，避免「返回后立刻重进」时两个脚本同时跑。
_session_gen = 0
_thread_session = threading.local()


def _bound_generation():
    # 子线程首次使用时记录所属会话，后续切页不跟随全局代号变化。
    if not hasattr(_thread_session, "generation"):
        _thread_session.generation = _session_gen
    return _thread_session.generation


def _bind_session(generation=None):
    """由 runner 在脚本开始执行前调用。"""
    global _session_gen
    _session_gen = int(_Bridge.sessionGen() if generation is None else generation)
    _thread_session.generation = _session_gen
    # 新会话：旧控件已经随页面清空了，Python 侧镜像和注册表也要重置，
    # 否则网页会列出上一轮已经不存在的控件
    try:
        _reset_widget_tree()
        _RESOURCES.clear()
    except Exception:
        pass

# 网页推流服务（ansylab.web() 创建，全局一个）
_web = None
_web_lock = threading.RLock()



def _check_stop():
    if _Bridge.shouldStop() or int(_Bridge.sessionGen()) != _bound_generation():
        raise KeyboardInterrupt("stop requested")


def running():
    """脚本是否还属于当前会话。

    脚本循环建议写成 `while ansylab.running():`，切页/退出时能自己停下来，
    否则旧线程会一直占着相机、串口等资源，导致下一个程序打不开同一设备。
    循环里若有 connect 过槽函数的信号，会顺带派发已触发的信号。
    """
    try:
        if _Bridge.shouldStop() or int(_Bridge.sessionGen()) != _bound_generation():
            return False
        if _poll_owners:
            process_events()
            # A slot may itself request a stop or launch another program.
            return not _Bridge.shouldStop() and int(_Bridge.sessionGen()) == _bound_generation()
        return True
    except Exception:
        return False


def sleep(seconds):
    """可被中断的 sleep（切页后尽快退出），期间派发信号槽。"""
    end = time.monotonic() + float(seconds)
    while time.monotonic() < end:
        _check_stop()
        if _poll_owners:
            process_events()
        remaining = end - time.monotonic()
        if remaining > 0:
            time.sleep(min(0.01, remaining))


# 旋转用的复用缓冲（同一时刻只有一帧在被处理，所以单块够用）
_rotate_buf = None


def _rotate(rgba, degrees):
    """把 (h, w, 4) 的视图按度数转正，写进复用缓冲，零分配。"""
    global _rotate_buf
    h, w = rgba.shape[:2]
    if degrees == 90:
        code = cv2.ROTATE_90_CLOCKWISE
        shape = (w, h, 4)
    elif degrees == 180:
        code = cv2.ROTATE_180
        shape = (h, w, 4)
    elif degrees == 270:
        code = cv2.ROTATE_90_COUNTERCLOCKWISE
        shape = (w, h, 4)
    else:
        return rgba

    if _rotate_buf is None or _rotate_buf.shape != shape:
        _rotate_buf = np.empty(shape, dtype=np.uint8)
    cv2.rotate(rgba, code, dst=_rotate_buf)
    return _rotate_buf


# --------------------------------------------------------------------------- #
# 相机
# --------------------------------------------------------------------------- #
class Frame:
    """受管的一帧：离开 with 时把 slot 还给帧池。

    注意：`rgba` 是 native 内存的视图，close() 之后内容可能被下一帧覆盖，
    需要长期保存请自己 copy()。

    方向：`width/height` 已经是**转正之后**的尺寸（竖屏时宽高互换），
    `bgr()` 会自动按 CameraX 给的 rotationDegrees 旋转。
    """

    __slots__ = ("_slot", "_rgba", "_generation", "_lock", "width", "height", "rotation")

    def __init__(self, slot, width, height, rotation=0, row_stride=None, *, address=None):
        self._slot = slot
        self._generation = _bound_generation()
        self._lock = threading.Lock()
        self.rotation = int(rotation) % 360
        if address is None:
            address = _Native.framePtr(slot)
        self._rgba = _view(address, width, height, row_stride)
        if self.rotation in (90, 270):
            self.width = height
            self.height = width
        else:
            self.width = width
            self.height = height
        _FRAMES.add(self)

    @property
    def rgba(self):
        if self._slot < 0:
            raise RuntimeError("此帧已归还")
        return self._rgba

    def bgr(self, dst=None):
        """转成 BGR。兼容的可写 uint8 数组可复用，尺寸按转正后算。"""
        with self._lock:
            src = self.rgba
            if self.rotation:
                src = _rotate(src, self.rotation)
            # OpenCV 遇到尺寸或类型不匹配时可能另分配输出，不能直接返回旧 dst。
            # 支持行尾带填充的 ROI，跳列、负步长和只读数组改用新缓冲。
            if (dst is not None and (dst.shape != (self.height, self.width, 3)
                    or dst.dtype != np.uint8 or not dst.flags.writeable
                    or dst.strides[1:] != (3, 1) or dst.strides[0] < self.width * 3)):
                dst = None
            return cv2.cvtColor(src, cv2.COLOR_RGBA2BGR, dst=dst)

    def close(self):
        with self._lock:
            if self._slot >= 0:
                _Native.releaseFrame(self._slot)
                self._slot = -1
                self._rgba = None
                _FRAMES.discard(self)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False


# 同一硬件帧率下，优先保留全尺寸分析帧，再试预览和受限高速会话。
_CAMERA_PROFILES = (("analysis", "analysisFps"), ("preview", "previewFps"),
                    ("high_speed", "highSpeedFps"))
_camera_picks = {}  # 进程内共享，跨脚本保留。值为 (模式, 硬件档位, 探测时 CAP)。


def _camera_candidates(lens, size, target):
    options = set()
    for priority, (_, field) in enumerate(_CAMERA_PROFILES):
        for low, high in (lens.get(field) or {}).get(size, ()):
            if 0 < low <= high and high >= target:
                options.add((high, priority))
    return [(_CAMERA_PROFILES[i][0], high) for high, i in sorted(options)]


class Camera:
    """手机相机。帧数据直接从 native 帧池读取。

    默认自动选档。目标不超过 30 FPS 时直接打开分析会话，0 表示系统默认。
    更高目标只探测同镜头同尺寸的档位。成功后 capture_mode 和 fps 表示所选
    会话及硬件档位，target_fps 保留请求值，actual_fps 是探测值，未探测为 None。
    显式指定 analysis / preview / high_speed 时跳过自动选档。
    """

    def __init__(self, width=640, height=480, fps=30, camera_id=None,
                 focus="continuous", capture_mode=None):
        self.capture_mode = capture_mode
        self.width = int(width)
        self.height = int(height)
        self.fps = fps
        self.actual_fps = None
        # 对焦模式：auto / continuous / infinity / none（open() 时应用）
        self.focus = str(focus or "continuous")
        self.camera_id = None if camera_id is None else str(camera_id)
        self._opened = False
        self._last_seq = -1
        self.open_timeout_ms = 8000

    # 分开保存请求和所选硬件档，释放后重新打开仍按原目标选档。
    @property
    def fps(self):
        return self._hardware_fps

    @fps.setter
    def fps(self, value):
        self.target_fps = self._hardware_fps = int(value)

    @property
    def capture_mode(self):
        return self._mode

    @capture_mode.setter
    def capture_mode(self, value):
        if value not in (None, "auto", "analysis", "preview", "high_speed"):
            raise ValueError("capture_mode 应为 None、auto、analysis、preview 或 high_speed")
        self._requested_mode = self._mode = value or "auto"

    # ---------------------------------------------------------------- 枚举
    @staticmethod
    def list():
        """返回本机相机列表（list[dict]），字段见 CameraCatalog.listJson。"""
        raw = str(_Bridge.cameraList())
        try:
            return json.loads(raw)
        except Exception:
            return []

    @staticmethod
    def describe():
        """把相机列表拼成好读的多行文本（demo 里直接显示）。"""
        rows = Camera.list()
        if not rows:
            return "没有找到相机"
        lines = []
        for c in rows:
            lines.append("#%s %-6s 焦距%.1fmm 旋转%s° %s %s" % (
                c.get("id"), c.get("facing"), c.get("focal", 0),
                c.get("orientation", 0),
                "有闪光灯" if c.get("flash") else "无闪光灯",
                c.get("maxSize", ""),
            ))
        return "\n".join(lines)

    # ---------------------------------------------------------------- 打开
    def open(self, camera_id=None, timeout_ms=None):
        """打开相机，返回是否拿到首帧。timeout_ms 是每次尝试的首帧超时。"""
        _check_stop()
        if self._opened:
            self.release()
        if camera_id is not None:
            self.camera_id = str(camera_id)
        self.actual_fps = None
        self._hardware_fps = self.target_fps
        self._mode = self._requested_mode
        if self._mode in ("preview", "high_speed") and not self.camera_id:
            raise ValueError("预览或高速模式需要指定 camera_id")
        try:
            _Bridge.setCameraFocus(self.focus)
        except Exception:
            pass
        if self._mode == "auto":
            if self.target_fps > 30:
                return self._open_auto(timeout_ms)
            self._mode = "analysis"
        return self._start(self.camera_id, self._mode, self.fps, timeout_ms)

    def _start(self, lens_id, mode, fps, timeout_ms):
        if mode != "analysis":
            _Bridge.startPreviewCamera(self.width, self.height, fps, lens_id, mode == "high_speed")
        elif lens_id:
            _Bridge.startCameraById(self.width, self.height, fps, lens_id)
        else:
            _Bridge.startCamera(self.width, self.height, fps)
        _track(self)
        self._last_seq = -1
        try:
            if not self._wait_first_frame(timeout_ms):
                return False
            actual = str(_Bridge.cameraCurrentId())
            log("[ansylab] rotation=%d° frame=%dx%d rowStride=%d camera=%s"
                % (_Native.rotationDegrees(), _Native.frameWidth(),
                   _Native.frameHeight(), _Native.frameRowStride(), actual or "默认"))
            self._opened = True
            return True
        finally:
            if not self._opened:
                self.release()

    def _sample_capture(self, mode):
        """首帧到达后只用 Camera2 完成计数测速，不计推理和绘制。"""
        initial = self.frame_counts()[0]
        start = time.monotonic()
        deadline = start + 0.8
        while True:
            _check_stop()
            _check_owner(self)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            if mode == "analysis":
                # CameraX 只有归还 ImageProxy 才继续投递。丢弃探测帧，不做像素转换。
                lease = int(_Native.acquireFrame())
                if lease >= 0:
                    _Native.releaseFrame(lease)
            time.sleep(min(remaining, 0.005 if mode == "analysis" else 0.01))
        delta = self.frame_counts()[0] - initial
        elapsed = time.monotonic() - start
        if delta < 0 or not _Bridge.cameraRunning():
            raise RuntimeError("探测期间相机会话已中断")
        return delta / elapsed

    def _try_profile(self, lens_id, mode, fps, timeout_ms, measured=None):
        """命中缓存或恢复已测档时只等首帧。失败和停止都要归还当前会话。"""
        _check_stop()
        keep = False
        try:
            if not self._start(lens_id, mode, fps, timeout_ms):
                return False
            if self.current_id != lens_id:
                raise RuntimeError("实际镜头与申请镜头不一致")
            if measured is None:
                measured = self._sample_capture(mode)
                log("[camera] #%s %s %d 档，实测 CAP %.1f FPS" % (lens_id, mode, fps, measured))
            self._mode, self._hardware_fps, self.actual_fps = mode, fps, measured
            keep = True
            return True
        except Exception as error:
            log("[camera] #%s %s %d 档失败：%s" % (lens_id, mode, fps, error))
            return False
        finally:
            if not keep:
                self.release()

    def _open_auto(self, timeout_ms):
        lenses = self.list()
        if self.camera_id:
            lens = next((c for c in lenses if str(c["id"]) == self.camera_id), None)
        else:
            lens = next((c for c in lenses if c.get("facing") == "back"), None)
            if lens is None and lenses:
                lens = lenses[0]
        if lens is None:
            log("[camera] 未找到目标镜头")
            return False
        lens_id = str(lens["id"])
        size = "%dx%d" % (self.width, self.height)
        target = self.target_fps
        threshold = target - max(1, target * 0.05)
        profiles = [lens.get(field) for _, field in _CAMERA_PROFILES]
        key = (lens_id, json.dumps(profiles, sort_keys=True), size, target)
        cached = _camera_picks.get(key)
        if cached is not None:
            mode, fps, measured = cached
            if self._try_profile(lens_id, mode, fps, timeout_ms, measured):
                log("[camera] 复用 %s %d 档，上次 CAP %.1f FPS%s" %
                    (mode, fps, measured, "，未达目标" if measured < threshold else ""))
                return True
            _camera_picks.pop(key, None)

        options = _camera_candidates(lens, size, target)
        if cached is not None:
            options.remove(cached[:2])  # 本轮已开过，避免再次等同一档超时。
        tested = []
        for i, (mode, fps) in enumerate(options):
            if not self._try_profile(lens_id, mode, fps, timeout_ms):
                continue
            measured = self.actual_fps
            tested.append((mode, fps, measured))
            if measured >= threshold:
                break
            if i + 1 < len(options):
                self.release()

        # 最后一个候选若最快，保留当前会话。否则按实测速率降序恢复可用档。
        for mode, fps, measured in sorted(tested, key=lambda item: -item[2]):
            if self._opened and (self.capture_mode, self.fps) != (mode, fps):
                self.release()
            if not self._opened and not self._try_profile(lens_id, mode, fps, timeout_ms, measured):
                continue
            if measured < threshold:
                log("[camera] 未达目标 %d FPS，采用 %s %d 档，实测 CAP %.1f FPS"
                    % (target, mode, fps, measured))
            if len(_camera_picks) >= 64:
                _camera_picks.pop(next(iter(_camera_picks)))
            _camera_picks[key] = (mode, fps, measured)
            return True
        self._mode, self._hardware_fps, self.actual_fps = "auto", target, None
        log("[camera] #%s %s 目标 %d FPS 无可用档位" % (lens_id, size, target))
        return False

    def _wait_first_frame(self, timeout_ms=None):
        """相机是异步初始化的（模拟器上要 2 秒左右），这里等到第一帧进池。

        不等的话，脚本一开头 read 就会超时返回 None，看起来像"没有权限"。
        循环里必须检查停止标志：否则快速切页时旧脚本会在这里空转最多 8 秒，
        新脚本已经起来，两个脚本同时抢帧。
        """
        total = self.open_timeout_ms if timeout_ms is None else int(timeout_ms)
        # start 可能在进入轮询前已有首帧。CameraX 要等它归还才会继续投递。
        deadline = time.monotonic() + total / 1000.0
        while True:
            _check_stop()
            if int(_Native.frameSeq()) > 0:
                return True
            # 启动失败时控制器已经停止，立即退回给调用方切换档位。
            if not _Bridge.cameraRunning():
                log("[ansylab] 相机启动已中止，请检查镜头、分辨率和帧率")
                return False
            if time.monotonic() >= deadline:
                break
            time.sleep(0.01)
        log("[ansylab] 等待首帧超时（%d ms），可能没有相机权限" % total)
        return False

    # ---------------------------------------------------------------- 闪光灯
    @property
    def torch(self):
        """闪光灯是否可用（只读）。"""
        return bool(_Bridge.cameraTorchAvailable())

    @torch.setter
    def torch(self, on):
        err = _Bridge.cameraTorch(bool(on))
        if err:
            log("[ansylab] 闪光灯: " + str(err))

    def set_torch(self, on):
        """开/关闪光灯，返回空串表示成功。"""
        return str(_Bridge.cameraTorch(bool(on)))

    # ---------------------------------------------------------------- id
    @property
    def current_id(self):
        """当前实际在用的 camera id，尚未打开或已释放时为空。"""
        if not self._opened or _RESOURCES.get(type(self)) is not self:
            return ""
        _check_owner(self)
        return str(_Bridge.cameraCurrentId())

    def _wait(self, timeout_ms):
        """等到一帧比上次新的，返回包含 slot 和几何信息的快照。超时返回 None。"""
        deadline = time.monotonic() + timeout_ms / 1000.0
        while True:
            _check_stop()
            info = _Native.takeFrame(self._last_seq)
            if info is not None:
                return info
            if time.monotonic() >= deadline:
                log("[ansylab] 读帧超时 seq=%d last=%d pinned=0x%x dropped=%d"
                    % (_Native.frameSeq(), self._last_seq, int(_Native.pinnedMask()),
                       int(_Native.droppedFrames())))
                return None
            time.sleep(0.002)

    def frame_counts(self):
        """返回 (Camera2 完成采集数, 本机预览绘制新帧数)。每次开相机后重新取基线。"""
        _check_stop()
        _check_owner(self)
        captured, drawn = _Bridge.cameraFrameCounts()
        return int(captured), int(drawn)

    def frame(self, timeout_ms=2000):
        """返回 Frame（上下文管理器），超时返回 None。"""
        if not self._opened and not self.open():
            return None
        _check_owner(self)
        info = self._wait(timeout_ms)
        if info is None:
            return None
        slot = int(info[0])
        try:
            _, addr, width, height, rotation, stride, self._last_seq = map(int, info)
            # 退出程序页时 native 会释放相机帧；若这里拿到的是空指针，说明那一帧
            # 已经被回收，绝对不能拿去建 numpy 视图（会读到垃圾内存）。
            if width <= 0 or height <= 0 or stride < width * 4 or not addr:
                raise RuntimeError("相机帧地址或尺寸无效")
            _check_stop()
            return Frame(slot, width, height, rotation, stride, address=addr)
        except BaseException:
            _Native.releaseFrame(slot)
            raise

    def read(self, timeout_ms=2000):
        """返回一帧 BGR ndarray；每次都会分配新数组（兼容老脚本）。"""
        frame = self.frame(timeout_ms)
        if frame is None:
            return None
        try:
            return frame.bgr()
        finally:
            frame.close()

    def read_into(self, dst=None, timeout_ms=2000):
        """把下一帧 BGR 写进 dst，缓冲不兼容时返回新数组。"""
        frame = self.frame(timeout_ms)
        if frame is None:
            return None
        try:
            return frame.bgr(dst)
        finally:
            frame.close()

    def release(self):
        if _untrack(self):
            _Bridge.stopCamera()
        self._opened = False

    def __enter__(self):
        return self.open()

    def __exit__(self, exc_type, exc, tb):
        self.release()


# --------------------------------------------------------------------------- #
# 显示
# --------------------------------------------------------------------------- #
def _display_view(width, height):
    """native 显示缓冲的 (h, w, 4) 视图。

    不能只按尺寸缓存：native 的缓冲可能被释放重建（比如退出程序页时），
    同一个尺寸会换到新地址，旧视图就成了野指针。所以每次都比对地址。
    """
    global _display_cache
    addr = _Native.displayResize(width, height)
    if not addr:
        raise RuntimeError("显示缓冲分配失败")
    if _display_cache is not None:
        w, h, cached_addr, arr = _display_cache
        if w == width and h == height and cached_addr == addr:
            return arr
    arr = _view(addr, width, height)
    _display_cache = (width, height, addr, arr)
    return arr


def _present_frame(img):
    """把一帧画到 App 的显示控件上（零分配）。由 Display.show() 调用。"""
    if img is None:
        return

    _check_stop()
    arr = np.asarray(img)
    if arr.ndim not in (2, 3):
        raise ValueError("show() 只接受 HxW、HxWx3、HxWx4 的图像")

    height, width = arr.shape[:2]

    # 优先走硬件显示：直接写进 AHardwareBuffer，Bitmap 只是包了一层，
    # 渲染时不再有 copyPixelsFromBuffer 的整块拷贝。
    if _Bridge.prepareDisplay(width, height):
        addr = _Native.beginDraw()
        if addr:
            try:
                _convert_into(arr, _view(addr, width, height))
                _Bridge.present()      # 解锁 + 交换前后台 + 通知 UI
            except BaseException:
                _Native.cancelDraw()
                raise
            _publish_web(arr)
            return

    # 退路：软件显示缓冲，UI 侧还要拷一次 Bitmap
    _publish_web(arr)
    dst = _display_view(width, height)
    _convert_into(arr, dst)
    _Bridge.present()


def _convert_into(arr, dst):
    """把 BGR/灰度/BGRA 统一写成 RGBA，画进 dst（零分配）。"""
    if arr.ndim == 2:
        cv2.cvtColor(arr, cv2.COLOR_GRAY2RGBA, dst=dst)
    elif arr.shape[2] == 3:
        cv2.cvtColor(arr, cv2.COLOR_BGR2RGBA, dst=dst)
    elif arr.shape[2] == 4 and arr is not dst:
        cv2.cvtColor(arr, cv2.COLOR_BGRA2RGBA, dst=dst)


def log(msg):
    _Bridge.log(str(msg))


def stats():
    """(相机帧序号, 被丢弃帧数, 显示序号)，用来观察帧池压力。"""
    return (
        int(_Native.frameSeq()),
        int(_Native.droppedFrames()),
        int(_Native.displaySeq()),
    )


# --------------------------------------------------------------------------- #
# 控件系统（PyQt 风格）：布局 + 控件 + 信号/事件循环
#
# 页面不再分「固定区 / 折叠区」。所有控件（包括视频显示）都放进布局对象里，
# 由布局决定位置和伸缩比例：
#
#     root = ansylab.root                   # 页面根布局（一个 VBoxLayout）
#     box = VBoxLayout()
#     box.addWidget(VideoWidget(), 1)      # 拉伸权重 1：占满剩余高度
#     row = HBoxLayout()
#     row.addWidget(Label("阈值"))
#     s = Slider(Horizontal, minimum=0, maximum=100, value=30)
#     row.addWidget(s, 1)
#     box.addLayout(row)
#     root.addLayout(box)
#
#     def reset():
#         s.setValue(30)
#     PushButton("重置").clicked.connect(reset)
#     ansylab.exec_()                       # 事件循环：自动派发 clicked / valueChanged 等信号
#
# 也支持旧的轮询写法：`if btn.clicked:`（Signal 在布尔上下文里表示「本次是否触发」）。
#
# 线程说明：脚本跑在工作线程，界面在主线程；控件值都是实时读 JVM 里的字段。
# --------------------------------------------------------------------------- #

# ---------------------------------------------------------------- 资源注册表
#
# 脚本被强制结束时（切页、停止、崩溃），Python 侧持有的 YOLO/串口/相机/IMU/磁力计/扬声器
# 必须逐个 close，否则下一轮会拿到泄漏的 ORT/QNN 会话或打不开同一串口。
# 函数局部变量可能在 finally 前回收。每种设备由一个后端单例提供，保留最近的所有者。
_RESOURCES = {}
_FRAMES = set()


def _resource_key(obj):
    # 派生的串口类仍共用 Android 的同一个连接。
    return Serial if isinstance(obj, Serial) else type(obj)


def _track(obj):
    """登记已打开的设备，同一类型只允许当前所有者关闭后端。"""
    obj._generation = _bound_generation()
    _RESOURCES[_resource_key(obj)] = obj


def _check_owner(obj):
    """已打开的旧对象不能读写被下一个会话接手的设备或推理缓冲。"""
    generation = getattr(obj, "_generation", None)
    if generation is None:
        if isinstance(obj, Serial) and Serial in _RESOURCES:
            raise RuntimeError("串口未打开，当前连接由其他对象持有")
        return
    if generation != int(_Bridge.sessionGen()) or _RESOURCES.get(_resource_key(obj)) is not obj:
        raise RuntimeError("设备已关闭或已切换到其他会话")


def _untrack(obj):
    key = _resource_key(obj)
    if _RESOURCES.get(key) is not obj:
        return False
    if obj._generation != int(_Bridge.sessionGen()):
        return False
    del _RESOURCES[key]
    return True


def _close_all():
    """先归还借用中的帧，再按逆序释放设备，包括函数中未显式关闭的资源。"""
    generation = _bound_generation()
    if generation != int(_Bridge.sessionGen()):
        return
    for frame in list(_FRAMES):
        if frame._generation == generation:
            frame.close()
    for obj in reversed(list(_RESOURCES.values())):
        try:
            (getattr(obj, "close", None) or obj.release)()
        except BaseException as exc:
            log("[ansylab] 清理 %s 失败: %s" % (type(obj).__name__, exc))


_widget_registry = []
_widget_lock = threading.RLock()

# image 控件的原始字节：网页 /api/image 直接从这里取
_image_store = {}
_image_seq = {}

_UNSET = object()


def _encode_image(img):
    """把 ndarray / PNG 字节统一转成 PNG 字节。"""
    if isinstance(img, (bytes, bytearray)):
        return bytes(img)
    arr = np.asarray(img)
    ok, buf = cv2.imencode(".png", arr)
    if not ok:
        raise RuntimeError("图片编码失败")
    return buf.tobytes()


class Pixmap:
    """轻量图片对象（对应 PyQt 的 Pixmap），用于 Label.setPixmap / ImageWidget.setPixmap。

    用法：pm = Pixmap(ndarray 或 PNG 字节或文件路径)
    """

    def __init__(self, source=None):
        self._png = b""
        self._w = 0
        self._h = 0
        if source is not None:
            self.load(source)

    def load(self, source):
        if isinstance(source, Pixmap):
            png = source._png
        elif isinstance(source, (bytes, bytearray)):
            png = bytes(source)
        elif isinstance(source, str):
            with open(source, "rb") as f:
                png = f.read()
        else:
            png = _encode_image(source)
        self._png = png
        try:
            arr = cv2.imdecode(np.frombuffer(png, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
            if arr is not None:
                self._h, self._w = arr.shape[:2]
        except Exception:
            pass
        return self

    def to_png(self):
        return self._png

    def width(self):
        return int(self._w)

    def height(self):
        return int(self._h)

    def isNull(self):
        return not self._png

    def save(self, path):
        with open(str(path), "wb") as f:
            f.write(self._png)
        return True

    @staticmethod
    def fromFile(path):
        return Pixmap(path)

    def __repr__(self):
        return "<Pixmap %dx%d>" % (self._w, self._h)

# 已经 connect 过槽函数的控件对象；sleep()/running()/exec_() 会遍历它们派发信号
_poll_owners = set()
_polling = False


def process_events():
    """派发所有已连接信号的待处理事件（在事件循环里自动调用）。"""
    global _polling
    if _polling:
        return
    _polling = True
    try:
        for owner in list(_poll_owners):
            try:
                owner._poll_connected()
            except Exception as exc:
                log("[signal] 回调异常: %r" % (exc,))
    finally:
        _polling = False


class _Signal:
    """模拟 PyQt 信号：`.connect(slot)` / `.disconnect(slot=None)` / `.emit(...)`。

    轮询式实现：Kotlin 侧是状态模型，这里在 connect 时记下基准值，
    之后每次 poll 发现变化就调用槽函数。也可以直接 `if btn.clicked:` 当布尔用。
    """

    __slots__ = ("_owner", "_name", "_slots", "_state")

    def __init__(self, owner, name):
        self._owner = owner
        self._name = name
        self._slots = []
        self._state = _UNSET

    @property
    def slots(self):
        return list(self._slots)

    def connect(self, slot):
        if not callable(slot):
            raise TypeError("slot 必须是可调用对象")
        if slot not in self._slots:
            self._slots.append(slot)
        _poll_owners.add(self._owner)
        self._owner._signal_baseline(self._name, self)
        return slot

    def disconnect(self, slot=None):
        if slot is None:
            self._slots.clear()
        elif slot in self._slots:
            self._slots.remove(slot)
        if not any(sig._slots for sig in self._owner._signals.values()):
            _poll_owners.discard(self._owner)

    def emit(self, *args):
        for slot in list(self._slots):
            try:
                slot(*args)
            except Exception as exc:
                log("[signal] %s.%s 槽函数异常: %r" % (
                    type(self._owner).__name__, self._name, exc))

    def _poll(self):
        fired, args = self._owner._signal_fire(self._name, self)
        if fired:
            self.emit(*args)
        return fired, args

    def __bool__(self):
        fired, _ = self._poll()
        return bool(fired)


class _Node:
    """布局 / 控件的公共基类：维护 Python 侧镜像树（网页控制台据此还原布局）。"""

    _kind = "widget"
    NODE_TYPE = "page"

    def _setup(self, node_id):
        self.id = str(node_id)
        self.children = []      # [{"node": _Node|_SpacerRef, "stretch", "row", "col", "rowSpan", "colSpan", "title"}]
        self.parent = None
        self._signals = {}
        with _widget_lock:
            _widget_registry.append(self)

    # ---- 镜像树 ----

    def _refresh_radio_groups(self):
        # 整个布局可能在按钮创建后才挂到页面。遇到容器控件时停止，
        # 里面的单选按钮仍归该容器所有，不随外层布局移动。
        if isinstance(self, RadioButton):
            self._apply_group()
        elif isinstance(self, Layout):
            for child in self.children:
                node = child["node"]
                if isinstance(node, (RadioButton, Layout)):
                    node._refresh_radio_groups()

    def _detach_mirror(self, *, regroup=True):
        p = self.parent
        if p is not None:
            p.children[:] = [c for c in p.children if c["node"] is not self]
            self.parent = None
            if regroup:
                self._refresh_radio_groups()

    def _attach_to(self, parent, stretch=0, row=-1, col=-1, rowSpan=1, colSpan=1, title="", index=None):
        if not isinstance(parent, _Node):
            raise TypeError("父节点必须是布局或容器控件")
        p = parent
        while p is not None:
            if p is self:
                raise ValueError("不能把节点放进自己的子树")
            p = p.parent
        stretch_i = int(stretch)
        row_i = int(row)
        col_i = int(col)
        rs = max(1, int(rowSpan))
        cs = max(1, int(colSpan))
        title_s = str(title or "")
        entry = {
            "node": self, "stretch": stretch_i, "row": row_i, "col": col_i,
            "rowSpan": rs, "colSpan": cs, "title": title_s,
        }
        if index is None:
            idx = None
            ok = _Bridge.nodeAdd(parent.id, self.id, stretch_i, row_i, col_i, rs, cs, title_s)
        else:
            idx = max(0, min(int(index), len(parent.children)))
            ok = _Bridge.nodeInsert(parent.id, idx, self.id, stretch_i, row_i, col_i, rs, cs, title_s)
        if not ok:
            return False
        # Keep the existing mirror intact if Android refuses the move.
        self._detach_mirror(regroup=False)
        if idx is None:
            parent.children.append(entry)
        else:
            parent.children.insert(idx, entry)
        self.parent = parent
        self._refresh_radio_groups()
        return True

    def deleteLater(self):
        """从界面上移除自身（及其子树）。"""
        self.remove()

    def close(self):
        self.remove()

    def remove(self):
        _Bridge.widgetRemove(self.id)
        self._detach_mirror(regroup=False)
        _forget_subtree(self)

    def _collect_subtree(self):
        out = [self]
        for c in list(self.children):
            n = c["node"]
            if isinstance(n, _Node):
                out.extend(n._collect_subtree())
        return out


class _SpacerRef:
    """addStretch() 产生的空白占位（只用于网页还原布局）。"""

    def __init__(self, spacer_id, stretch):
        self.id = str(spacer_id)
        self.stretch = int(stretch)


def _forget_subtree(node):
    nodes = node._collect_subtree() if isinstance(node, _Node) else [node]
    ids = {n.id for n in nodes if hasattr(n, "id")}
    with _widget_lock:
        _widget_registry[:] = [w for w in _widget_registry if w not in nodes and getattr(w, "id", None) not in ids]
        for n in nodes:
            _poll_owners.discard(n)
            if hasattr(n, "_signals"):
                n._signals.clear()
            _image_store.pop(getattr(n, "id", None), None)
            _image_seq.pop(getattr(n, "id", None), None)
            if hasattr(n, "children"):
                n.children.clear()
    globals_display = globals().get("_display_widget")
    if globals_display is not None and globals_display in nodes:
        globals()["_display_widget"] = None
    web = _web
    if web is not None:
        for n in nodes:
            wid = getattr(n, "id", None)
            if wid:
                web.forget_widget(wid, display=isinstance(n, VideoWidget))


# 兼容旧名
_Widget = _Node


class Widget(_Node):
    """所有控件的基类；本身也是通用容器（可 setLayout 放子布局）。"""

    NODE_TYPE = "page"

    def __init__(self, parent=None, label=""):
        self._setup(str(_Bridge.widgetNew(self.NODE_TYPE)))
        if label:
            self.setLabel(label)
        if parent is not None:
            self._attach_initial(parent)

    def _attach_initial(self, parent):
        if isinstance(parent, Layout):
            parent.addWidget(self)
        elif isinstance(parent, Widget):
            self._attach_to(parent)
        else:
            raise TypeError("parent 必须是布局或容器控件")

    # ---------------------------------------------------------- PyQt 通用接口
    def setVisible(self, v):
        _Bridge.widgetSetVisible(self.id, bool(v))
        web = _web
        if not v and web is not None:
            web.forget_widget(self.id, suspended=True)

    def isVisible(self):
        return bool(_Bridge.widgetIsVisible(self.id))

    def show(self):
        self.setVisible(True)

    def hide(self):
        self.setVisible(False)

    @property
    def visible(self):
        return self.isVisible()

    @visible.setter
    def visible(self, v):
        self.setVisible(v)

    def setEnabled(self, v):
        _Bridge.widgetSetEnabled(self.id, bool(v))
        web = _web
        if not v and web is not None:
            web.forget_widget(self.id, suspended=True)

    def isEnabled(self):
        return bool(_Bridge.widgetIsEnabled(self.id))

    def enable(self):
        self.setEnabled(True)
        return self

    def disable(self):
        self.setEnabled(False)
        return self

    @property
    def enabled(self):
        return self.isEnabled()

    @enabled.setter
    def enabled(self, v):
        self.setEnabled(v)

    def setLabel(self, text):
        """可选标题（显示在控件上方；不是 Qt 原生接口，方便单独使用控件时用）。"""
        _Bridge.widgetSetLabel(self.id, str(text))

    @property
    def label(self):
        return str(_Bridge.widgetLabelOf(self.id))

    @label.setter
    def label(self, text):
        self.setLabel(text)

    def setFixedWidth(self, w):
        self.setMinimumWidth(w)
        self.setMaximumWidth(w)

    def setFixedHeight(self, h):
        self.setMinimumHeight(h)
        self.setMaximumHeight(h)

    def setMinimumWidth(self, w):
        _Bridge.widgetSetInt(self.id, "minWidth", int(w))

    def setMaximumWidth(self, w):
        _Bridge.widgetSetInt(self.id, "maxWidth", int(w))

    def setMinimumHeight(self, h):
        _Bridge.widgetSetInt(self.id, "minHeight", int(h))

    def setMaximumHeight(self, h):
        _Bridge.widgetSetInt(self.id, "maxHeightPx", int(h))

    def setText(self, text):
        _Bridge.widgetSetText(self.id, str(text))

    def text(self):
        return str(_Bridge.widgetText(self.id))

    def setFixedSize(self, w, h):
        self.setFixedWidth(w)
        self.setFixedHeight(h)

    def setMinimumSize(self, w, h):
        self.setMinimumWidth(w)
        self.setMinimumHeight(h)

    def setMaximumSize(self, w, h):
        self.setMaximumWidth(w)
        self.setMaximumHeight(h)

    def setHidden(self, hidden):
        self.setVisible(not hidden)

    def isHidden(self):
        return not self.isVisible()

    def setToolTip(self, text):
        """长按控件时显示的提示文字。"""
        _Bridge.widgetSetStr(self.id, "tooltip", str(text))

    def toolTip(self):
        return str(_Bridge.widgetStr(self.id, "tooltip"))

    # ---- 内部：通用属性读写 ----
    def _setBool(self, key, value):
        _Bridge.widgetSetBool(self.id, key, bool(value))

    def _getBool(self, key):
        return bool(_Bridge.widgetBoolProp(self.id, key))

    def _setInt(self, key, value):
        _Bridge.widgetSetInt(self.id, key, int(value))

    def _getInt(self, key):
        return int(_Bridge.widgetInt(self.id, key))

    def _setStr(self, key, value):
        _Bridge.widgetSetStr(self.id, key, str(value))

    def _getStr(self, key):
        return str(_Bridge.widgetStr(self.id, key))

    def _imageBytes(self, data):
        """把 PNG 字节写入控件（空字节表示清除图片）。"""
        data = bytes(data)
        with _widget_lock:
            if self not in _widget_registry:
                return
            if data:
                _image_store[self.id] = data
                _image_seq[self.id] = _image_seq.get(self.id, 0) + 1
            else:
                _image_store.pop(self.id, None)
        _Bridge.imageSet(self.id, data)

    def clearImage(self):
        self._imageBytes(b"")
        return self

    # ---- 容器接口 ----
    def setLayout(self, layout):
        if isinstance(layout, Widget):
            raise TypeError("setLayout 需要 Layout（用 TabWidget/StackedWidget 放多个页面）")
        if not isinstance(layout, Layout):
            raise TypeError("setLayout 需要 Layout")
        for c in list(self.children):
            old = c["node"]
            _Bridge.nodeRemove(self.id, old.id)
            old._detach_mirror()
        layout._attach_to(self)

    def layout(self):
        for c in self.children:
            if isinstance(c["node"], Layout):
                return c["node"]
        return None

    # ---- 信号 ----
    def _signal(self, name):
        sig = self._signals.get(name)
        if sig is None:
            sig = _Signal(self, name)
            self._signals[name] = sig
        return sig

    def _signal_baseline(self, name, sig):
        pass

    def _signal_fire(self, name, sig):
        return False, ()

    def _poll_connected(self):
        for name, sig in list(self._signals.items()):
            if sig._slots:
                sig._poll()

    def __repr__(self):
        return "<%s %s>" % (type(self).__name__, self.id)


# --------------------------------------------------------------------------- #
# 布局
# --------------------------------------------------------------------------- #
class Layout(_Node):
    """布局基类。构造函数里传 parent（布局或容器控件）会立即挂上去。"""

    _kind = "layout"
    NODE_TYPE = "vbox"

    def __init__(self, parent=None, spacing=None, margins=None):
        self._setup(str(_Bridge.layoutNew(self.NODE_TYPE)))
        self._spacing = 6
        self._margins = None
        if spacing is not None:
            self.setSpacing(spacing)
        if margins is not None:
            if isinstance(margins, (tuple, list)):
                self.setContentsMargins(*margins)
            else:
                self.setContentsMargins(margins, margins, margins, margins)
        if parent is not None:
            if isinstance(parent, Layout):
                parent.addLayout(self)
            elif isinstance(parent, Widget):
                parent.setLayout(self)
            else:
                raise TypeError("parent 必须是布局或容器控件")

    def setSpacing(self, px):
        self._spacing = int(px)
        _Bridge.layoutSetSpacing(self.id, int(px))

    def setContentsMargins(self, left, top, right, bottom):
        self._margins = (int(left), int(top), int(right), int(bottom))
        _Bridge.layoutSetMargins(self.id, int(left), int(top), int(right), int(bottom))

    def count(self):
        return len(self.children)

    def _detach_child(self, child):
        if getattr(child, "parent", None) is self:
            _Bridge.nodeRemove(self.id, child.id)
            child._detach_mirror()
            return True
        return False

    def _add_stretch(self, stretch=0, row=-1, col=-1, rowSpan=1, colSpan=1):
        sid = str(_Bridge.nodeAddStretch(self.id, int(stretch), int(row), int(col), int(rowSpan), int(colSpan)))
        ref = _SpacerRef(sid, stretch)
        self.children.append({
            "node": ref, "stretch": int(stretch), "row": int(row), "col": int(col),
            "rowSpan": int(rowSpan), "colSpan": int(colSpan), "title": "",
        })

    def __repr__(self):
        return "<%s %s>" % (type(self).__name__, self.id)


class VBoxLayout(Layout):
    """垂直布局（PyQt VBoxLayout）。"""

    _kind = "layout"
    NODE_TYPE = "vbox"

    def addWidget(self, widget, stretch=0):
        if not isinstance(widget, _Node):
            raise TypeError("addWidget 需要控件对象")
        widget._attach_to(self, stretch=stretch)

    def addLayout(self, layout, stretch=0):
        if not isinstance(layout, Layout):
            raise TypeError("addLayout 需要 Layout")
        layout._attach_to(self, stretch=stretch)

    def addStretch(self, stretch=0):
        self._add_stretch(stretch)

    def insertWidget(self, index, widget, stretch=0):
        widget._attach_to(self, stretch=stretch, index=index)

    def removeWidget(self, widget):
        self._detach_child(widget)

    def setStretch(self, index, stretch):
        if 0 <= int(index) < len(self.children):
            self.children[int(index)]["stretch"] = int(stretch)
        _Bridge.nodeSetStretch(self.id, int(index), int(stretch))


class HBoxLayout(VBoxLayout):
    """水平布局（PyQt HBoxLayout）。"""

    NODE_TYPE = "hbox"


class GridLayout(Layout):
    """网格布局（PyQt GridLayout）。"""

    _kind = "layout"
    NODE_TYPE = "grid"

    def __init__(self, parent=None, spacing=None, margins=None):
        self._col_stretch = {}
        self._row_stretch = {}
        super().__init__(parent, spacing, margins)

    def addWidget(self, widget, row, col, rowSpan=1, colSpan=1):
        if not isinstance(widget, _Node):
            raise TypeError("addWidget 需要控件对象")
        widget._attach_to(self, 0, row, col, rowSpan, colSpan)

    def addLayout(self, layout, row, col, rowSpan=1, colSpan=1):
        if not isinstance(layout, Layout):
            raise TypeError("addLayout 需要 Layout")
        layout._attach_to(self, 0, row, col, rowSpan, colSpan)

    def addStretch(self, row, col, rowSpan=1, colSpan=1):
        self._add_stretch(0, row, col, rowSpan, colSpan)

    def removeWidget(self, widget):
        self._detach_child(widget)

    def setColumnStretch(self, col, stretch):
        self._col_stretch[int(col)] = int(stretch)
        _Bridge.layoutSetStretch(self.id, False, int(col), int(stretch))

    def setRowStretch(self, row, stretch):
        self._row_stretch[int(row)] = int(stretch)
        _Bridge.layoutSetStretch(self.id, True, int(row), int(stretch))


class FormLayout(Layout):
    """表单布局（PyQt FormLayout）：每行 [标签 | 字段]。"""

    _kind = "layout"
    NODE_TYPE = "form"

    def addRow(self, label, field=None):
        if field is None:
            # 只有一项：整行铺满
            if not isinstance(label, _Node):
                raise TypeError("addRow(单参数) 需要控件或布局")
            label._attach_to(self, 0, -1, -1, 1, 1, "")
            return
        if isinstance(label, Label):
            title = label.text()
            # 取出文字即可，临时 Label 节点不再挂到界面
            label.remove()
        else:
            title = str(label)
        if not isinstance(field, _Node):
            raise TypeError("addRow 的字段必须是控件或布局")
        field._attach_to(self, 0, -1, -1, 1, 1, title)

    def insertRow(self, row_index, label, field=None):
        # 简化实现：按索引插入
        if field is None:
            item, title = label, ""
        else:
            if isinstance(label, Label):
                title = label.text()
                label.remove()
            else:
                title = str(label)
            item = field
        if not isinstance(item, _Node):
            raise TypeError("insertRow 需要控件或布局")
        item._attach_to(self, 0, -1, -1, 1, 1, title, index=int(row_index))

    def removeRow(self, row_index):
        idx = int(row_index)
        if 0 <= idx < len(self.children):
            child = self.children[idx]["node"]
            if isinstance(child, _Node):
                self._detach_child(child)

    def setRowWrapPolicy(self, policy):
        pass


class StackedLayout(Layout):
    """堆叠布局（PyQt StackedLayout）：一次只显示一页。"""

    _kind = "layout"
    NODE_TYPE = "stack"

    def addWidget(self, widget):
        if not isinstance(widget, _Node):
            raise TypeError("addWidget 需要控件对象")
        widget._attach_to(self)

    def addLayout(self, layout):
        if not isinstance(layout, Layout):
            raise TypeError("addLayout 需要 Layout")
        layout._attach_to(self)

    def removeWidget(self, widget):
        self._detach_child(widget)

    def setCurrentIndex(self, index):
        _Bridge.nodeSetIndex(self.id, int(index))

    def currentIndex(self):
        return int(_Bridge.nodeIndex(self.id))

    def setCurrentWidget(self, widget):
        for i, c in enumerate(self.children):
            if c["node"] is widget:
                self.setCurrentIndex(i)
                return
        raise ValueError("控件不在此布局中")


# ------------------------------------------------ Widget 容器控件（放子布局）


class GroupBox(Widget):
    """带标题边框的分组框（PyQt GroupBox）。用 setLayout 放内部布局。"""

    NODE_TYPE = "groupbox"

    def __init__(self, title="", parent=None):
        super().__init__(parent=None)
        self.setText(str(title))
        if parent is not None:
            self._attach_initial(parent)

    def setTitle(self, title):
        self.setText(str(title))

    def title(self):
        return self.text()

    # ---- 可勾选分组框（PyQt checkable）：未勾选时内部子控件不可用 ----
    def setCheckable(self, on):
        self._setBool("checkable", on)

    def isCheckable(self):
        return self._getBool("checkable")

    def setChecked(self, on):
        _Bridge.widgetSetFlag(self.id, bool(on))

    def isChecked(self):
        return bool(_Bridge.widgetBool(self.id)) if self.isCheckable() else True

    @property
    def toggled(self):
        return self._signal("toggled")

    def _signal_baseline(self, name, sig):
        if name == "toggled" and sig._state is _UNSET:
            sig._state = bool(_Bridge.widgetBool(self.id))

    def _signal_fire(self, name, sig):
        if name == "toggled":
            cur = bool(_Bridge.widgetBool(self.id))
            if sig._state is _UNSET:
                sig._state = cur
                return False, ()
            if cur != sig._state:
                sig._state = cur
                return True, (cur,)
            return False, ()
        return super()._signal_fire(name, sig)


class ScrollArea(Widget):
    """可滚动区域（PyQt ScrollArea）。setWidget 放一个控件或布局。"""

    NODE_TYPE = "scrollarea"

    def __init__(self, parent=None, height=None):
        super().__init__(parent=None)
        if height is not None:
            _Bridge.widgetSetInt(self.id, "maxHeight", int(height))
        if parent is not None:
            self._attach_initial(parent)

    def setWidget(self, content):
        if not isinstance(content, _Node):
            raise TypeError("setWidget 需要控件或布局")
        for c in list(self.children):
            old = c["node"]
            if isinstance(old, _Node):
                _Bridge.nodeRemove(self.id, old.id)
                old._detach_mirror()
        content._attach_to(self)

    def widget(self):
        return self.children[0]["node"] if self.children else None

    def takeWidget(self):
        w = self.widget()
        if w is not None and isinstance(w, _Node):
            _Bridge.nodeRemove(self.id, w.id)
            w._detach_mirror()
        return w


def _wrap_page(page):
    if isinstance(page, Layout):
        holder = Widget()
        holder.setLayout(page)
        return holder
    if isinstance(page, Widget):
        return page
    raise TypeError("页面必须是 Widget 或 Layout")


class TabWidget(Widget):
    """标签页容器（PyQt TabWidget）。addTab(页面, 标题)。"""

    NODE_TYPE = "tabs"

    def __init__(self, parent=None):
        super().__init__(parent=None)
        if parent is not None:
            self._attach_initial(parent)

    def addTab(self, page, title):
        page = _wrap_page(page)
        if not page._attach_to(self, title=str(title)):
            raise ValueError("标签页添加失败")
        return len(self.children) - 1

    def insertTab(self, index, page, title):
        page = _wrap_page(page)
        if not page._attach_to(self, title=str(title), index=index):
            raise ValueError("标签页添加失败")
        return max(0, min(int(index), len(self.children) - 1))

    def count(self):
        return len(self.children)

    def removeTab(self, index):
        idx = int(index)
        if not (0 <= idx < len(self.children)):
            return
        page = self.children[idx]["node"]
        _Bridge.nodeRemove(self.id, page.id)
        page._detach_mirror()
        if self.currentIndex() >= len(self.children) and self.children:
            self.setCurrentIndex(len(self.children) - 1)

    def clear(self):
        for i in range(len(self.children) - 1, -1, -1):
            self.removeTab(i)

    def widget(self, index):
        idx = int(index)
        return self.children[idx]["node"] if 0 <= idx < len(self.children) else None

    def indexOf(self, widget):
        for i, c in enumerate(self.children):
            if c["node"] is widget:
                return i
        return -1

    def setCurrentIndex(self, index):
        _Bridge.nodeSetIndex(self.id, int(index))

    def currentIndex(self):
        return int(_Bridge.nodeIndex(self.id))

    def setCurrentWidget(self, widget):
        i = self.indexOf(widget)
        if i < 0:
            raise ValueError("页面不在此标签页中")
        self.setCurrentIndex(i)

    def currentWidget(self):
        idx = self.currentIndex()
        return self.children[idx]["node"] if 0 <= idx < len(self.children) else None

    def setTabText(self, index, text):
        idx = int(index)
        if 0 <= idx < len(self.children):
            self.children[idx]["title"] = str(text)
        _Bridge.nodeSetChildTitle(self.id, idx, str(text))

    def tabText(self, index):
        idx = int(index)
        return self.children[idx]["title"] if 0 <= idx < len(self.children) else ""

    @property
    def currentChanged(self):
        return self._signal("currentChanged")

    def _signal_baseline(self, name, sig):
        if name == "currentChanged" and sig._state is _UNSET:
            sig._state = self.currentIndex()

    def _signal_fire(self, name, sig):
        if name == "currentChanged":
            cur = self.currentIndex()
            if sig._state is _UNSET:
                sig._state = cur
                return False, ()
            if cur != sig._state:
                sig._state = cur
                return True, (cur,)
        return super()._signal_fire(name, sig)


class StackedWidget(Widget):
    """堆叠容器（PyQt StackedWidget）。一次只显示一个页面。"""

    NODE_TYPE = "stacked"

    def __init__(self, parent=None):
        super().__init__(parent=None)
        if parent is not None:
            self._attach_initial(parent)

    def addWidget(self, page):
        page = _wrap_page(page)
        if not page._attach_to(self):
            raise ValueError("页面添加失败")
        return len(self.children) - 1

    def insertWidget(self, index, page):
        page = _wrap_page(page)
        if not page._attach_to(self, index=index):
            raise ValueError("页面添加失败")
        return max(0, min(int(index), len(self.children) - 1))

    def removeWidget(self, widget):
        for i, c in enumerate(self.children):
            if c["node"] is widget:
                _Bridge.nodeRemove(self.id, widget.id)
                widget._detach_mirror()
                if self.currentIndex() >= len(self.children) and self.children:
                    self.setCurrentIndex(len(self.children) - 1)
                return

    def clear(self):
        for page in [c["node"] for c in list(self.children)]:
            self.removeWidget(page)

    def count(self):
        return len(self.children)

    def widget(self, index):
        idx = int(index)
        return self.children[idx]["node"] if 0 <= idx < len(self.children) else None

    def indexOf(self, widget):
        for i, c in enumerate(self.children):
            if c["node"] is widget:
                return i
        return -1

    def setCurrentIndex(self, index):
        _Bridge.nodeSetIndex(self.id, int(index))

    def currentIndex(self):
        return int(_Bridge.nodeIndex(self.id))

    def setCurrentWidget(self, widget):
        i = self.indexOf(widget)
        if i < 0:
            raise ValueError("页面不在此堆叠容器中")
        self.setCurrentIndex(i)

    def currentWidget(self):
        idx = self.currentIndex()
        return self.children[idx]["node"] if 0 <= idx < len(self.children) else None

    @property
    def currentChanged(self):
        return self._signal("currentChanged")

    def _signal_baseline(self, name, sig):
        if name == "currentChanged" and sig._state is _UNSET:
            sig._state = self.currentIndex()

    def _signal_fire(self, name, sig):
        if name == "currentChanged":
            cur = self.currentIndex()
            if sig._state is _UNSET:
                sig._state = cur
                return False, ()
            if cur != sig._state:
                sig._state = cur
                return True, (cur,)
        return super()._signal_fire(name, sig)


class Splitter(Widget):
    """可伸缩分割容器（PyQt Splitter）：子控件按 stretch 比例分空间。"""

    NODE_TYPE = "splitter"

    def __init__(self, orientation=0, parent=None):
        super().__init__(parent=None)
        _Bridge.widgetSetInt(self.id, "orientation", 1 if int(orientation) == 1 else 0)
        if parent is not None:
            self._attach_initial(parent)

    def addWidget(self, widget, stretch=0):
        if not isinstance(widget, _Node):
            raise TypeError("addWidget 需要控件对象")
        widget._attach_to(self, stretch=stretch)

    def insertWidget(self, index, widget, stretch=0):
        if not isinstance(widget, _Node):
            raise TypeError("insertWidget 需要控件对象")
        widget._attach_to(self, stretch=stretch, index=index)

    def widget(self, index):
        idx = int(index)
        return self.children[idx]["node"] if 0 <= idx < len(self.children) else None

    def indexOf(self, widget):
        for i, c in enumerate(self.children):
            if c["node"] is widget:
                return i
        return -1

    def setStretchFactor(self, index, stretch):
        idx = int(index)
        if 0 <= idx < len(self.children):
            self.children[idx]["stretch"] = int(stretch)
        _Bridge.nodeSetStretch(self.id, idx, int(stretch))

    def setOrientation(self, orientation):
        _Bridge.widgetSetInt(self.id, "orientation", 1 if int(orientation) == 1 else 0)

    def orientation(self):
        return int(_Bridge.widgetInt(self.id, "orientation"))

    def count(self):
        return len(self.children)


# --------------------------------------------------------------------------- #
# 方向 / 对齐常量（直接写在模块顶层，scripts 里用 ansylab.Horizontal 等）
# --------------------------------------------------------------------------- #
Horizontal = 0
Vertical = 1
AlignLeft = 0
AlignCenter = 1
AlignRight = 2

# 视频控件缩放模式（VideoWidget.setScaleMode）
ScaleFit = 0      # 等比缩放完整显示（默认）
ScaleCrop = 1     # 裁切填满
ScaleStretch = 2  # 拉伸填满


# --------------------------------------------------------------------------- #
# 控件
# --------------------------------------------------------------------------- #
class Label(Widget):
    """单行/多行只读文字（PyQt Label）。"""

    NODE_TYPE = "label"

    def __init__(self, text="", parent=None):
        super().__init__(parent=None)
        self.setText(str(text))
        if parent is not None:
            self._attach_initial(parent)

    def setAlignment(self, alignment):
        _Bridge.widgetSetInt(self.id, "align", int(alignment))

    def alignment(self):
        return int(_Bridge.widgetInt(self.id, "align"))

    # ---- 图像显示（PyQt 风格：Label.setPixmap / pixmap / clear）----
    def setPixmap(self, pixmap):
        """在文字下方显示一张图片；pixmap 可以是 Pixmap / ndarray / PNG 字节。"""
        if pixmap is None:
            self.clear()
            return self
        data = pixmap.to_png() if isinstance(pixmap, Pixmap) else _encode_image(pixmap)
        self._imageBytes(data)
        return self

    def pixmap(self):
        data = _image_store.get(self.id)
        return None if not data else Pixmap(data)

    def clear(self):
        """清空文字和图片。"""
        self.setText("")
        self._imageBytes(b"")


class Header(Widget):
    """分组小标题（加粗）。"""

    NODE_TYPE = "header"

    def __init__(self, text="", parent=None):
        super().__init__(parent=None)
        self.setText(str(text))
        if parent is not None:
            self._attach_initial(parent)

    def set(self, text):
        self.setText(str(text))
        return self


class Divider(Widget):
    """一条分隔线。"""

    NODE_TYPE = "divider"

    def __init__(self, parent=None):
        super().__init__(parent=None)
        if parent is not None:
            self._attach_initial(parent)


class PushButton(Widget):
    """按钮（PyQt PushButton）。`.clicked` 是信号：可 connect 也可直接判断。"""

    NODE_TYPE = "button"

    def __init__(self, text="", parent=None):
        super().__init__(parent=None)
        self.setText(str(text))
        if parent is not None:
            self._attach_initial(parent)

    @property
    def clicked(self):
        return self._signal("clicked")

    # ---- 可勾选按钮（PyQt setCheckable）----
    def setCheckable(self, on):
        self._setBool("checkable", on)

    def isCheckable(self):
        return self._getBool("checkable")

    def isChecked(self):
        return bool(_Bridge.widgetBool(self.id)) if self.isCheckable() else False

    def setChecked(self, on):
        _Bridge.widgetSetFlag(self.id, bool(on))

    def toggle(self):
        if self.isCheckable():
            self.setChecked(not self.isChecked())

    def click(self):
        """模拟一次点击（触发 clicked / 翻转 checked）。"""
        _Bridge.widgetClick(self.id)

    @property
    def toggled(self):
        return self._signal("toggled")

    def _signal_baseline(self, name, sig):
        if name == "toggled" and sig._state is _UNSET:
            sig._state = self.isChecked()

    def _signal_fire(self, name, sig):
        if name == "clicked":
            if _Bridge.widgetClicked(self.id):
                return True, ()
            return False, ()
        if name == "toggled":
            cur = self.isChecked()
            if sig._state is _UNSET:
                sig._state = cur
                return False, ()
            if cur != sig._state:
                sig._state = cur
                return True, (cur,)
            return False, ()
        return super()._signal_fire(name, sig)

    def __repr__(self):
        return "<PushButton %r>" % self.text()


class CheckBox(Widget):
    """勾选框（PyQt CheckBox）。"""

    NODE_TYPE = "checkbox"

    def __init__(self, text="", parent=None, checked=False):
        super().__init__(parent=None)
        self.setText(str(text))
        if checked:
            _Bridge.widgetSetFlag(self.id, True)
        if parent is not None:
            self._attach_initial(parent)

    def isChecked(self):
        return bool(_Bridge.widgetBool(self.id))

    def setChecked(self, checked):
        _Bridge.widgetSetFlag(self.id, bool(checked))

    def checkState(self):
        """0 = 未勾选，2 = 已勾选。"""
        return 2 if self.isChecked() else 0

    def setCheckState(self, state):
        self.setChecked(int(state) != 0)

    def click(self):
        self.setChecked(not self.isChecked())

    @property
    def toggled(self):
        return self._signal("toggled")

    @property
    def stateChanged(self):
        return self._signal("stateChanged")

    def _signal_baseline(self, name, sig):
        if name in ("toggled", "stateChanged") and sig._state is _UNSET:
            sig._state = self.isChecked()

    def _signal_fire(self, name, sig):
        if name in ("toggled", "stateChanged"):
            cur = self.isChecked()
            if sig._state is _UNSET:
                sig._state = cur
                return False, ()
            if cur != sig._state:
                sig._state = cur
                if name == "toggled":
                    return True, (cur,)
                return True, (2 if cur else 0,)
        return super()._signal_fire(name, sig)

    def __repr__(self):
        return "<CheckBox %r %s>" % (self.text(), self.isChecked())


class RadioButton(Widget):
    """单选按钮（PyQt RadioButton）：同一容器（GroupBox/Widget 页面）内自动互斥。"""

    NODE_TYPE = "radio"

    def __init__(self, text="", parent=None, checked=False):
        super().__init__(parent=None)
        self._auto_group = True
        self.setText(str(text))
        if checked:
            _Bridge.widgetSetFlag(self.id, True)
        if parent is not None:
            self._attach_initial(parent)

    def _owner_container(self):
        node = self.parent
        # 尚未挂入容器的布局各自成组，避免不同页面在构建时互相取消选中。
        while isinstance(node, Layout) and node.parent is not None:
            node = node.parent
        return node

    def _set_group_id(self, gid):
        _Bridge.widgetSetStr(self.id, "group", gid)
        if gid and self.isChecked():
            # 初始选中或带着选中状态移入新组时，同样执行组内互斥。
            _Bridge.widgetRadioCheck(self.id, True)

    def _apply_group(self):
        if not getattr(self, "_auto_group", True):
            return
        owner = self._owner_container()
        self._set_group_id(owner.id if owner is not None else "")

    def setGroup(self, group):
        """手动指定互斥组名；传空字符串恢复按容器自动分组。"""
        self._auto_group = not group
        if self._auto_group:
            self._apply_group()
        else:
            self._set_group_id(str(group))

    def isChecked(self):
        return bool(_Bridge.widgetBool(self.id))

    def setChecked(self, checked):
        if checked:
            _Bridge.widgetRadioCheck(self.id, True)
        else:
            _Bridge.widgetSetFlag(self.id, False)

    @property
    def toggled(self):
        return self._signal("toggled")

    def _signal_baseline(self, name, sig):
        if name == "toggled" and sig._state is _UNSET:
            sig._state = self.isChecked()

    def _signal_fire(self, name, sig):
        if name == "toggled":
            cur = self.isChecked()
            if sig._state is _UNSET:
                sig._state = cur
                return False, ()
            if cur != sig._state:
                sig._state = cur
                return True, (cur,)
        return super()._signal_fire(name, sig)


class Switch(Widget):
    """滑动开关（非 PyQt 原生，对应旧 toggle 的开关外观）。"""

    NODE_TYPE = "toggle"

    def __init__(self, text="", checked=False, parent=None):
        super().__init__(parent=None)
        self.setText(str(text))
        if checked:
            _Bridge.widgetSetFlag(self.id, True)
        if parent is not None:
            self._attach_initial(parent)

    def isChecked(self):
        return bool(_Bridge.widgetBool(self.id))

    def setChecked(self, checked):
        _Bridge.widgetSetFlag(self.id, bool(checked))

    @property
    def toggled(self):
        return self._signal("toggled")

    def _signal_baseline(self, name, sig):
        if name == "toggled" and sig._state is _UNSET:
            sig._state = self.isChecked()

    def _signal_fire(self, name, sig):
        if name == "toggled":
            cur = self.isChecked()
            if sig._state is _UNSET:
                sig._state = cur
                return False, ()
            if cur != sig._state:
                sig._state = cur
                return True, (cur,)
        return super()._signal_fire(name, sig)


class Slider(Widget):
    """滑块（PyQt Slider）。orientation 用 Horizontal / Vertical。"""

    NODE_TYPE = "slider"

    def __init__(self, orientation=0, parent=None, minimum=0.0, maximum=100.0,
                 value=0.0, step=1.0):
        super().__init__(parent=None)
        _Bridge.widgetSetRange(self.id, float(minimum), float(maximum), float(step))
        _Bridge.widgetSetInt(self.id, "orientation", 1 if int(orientation) == 1 else 0)
        _Bridge.widgetSetValue(self.id, float(value))
        if parent is not None:
            self._attach_initial(parent)

    def orientation(self):
        return int(_Bridge.widgetInt(self.id, "orientation"))

    def setOrientation(self, orientation):
        _Bridge.widgetSetInt(self.id, "orientation", 1 if int(orientation) == 1 else 0)

    def minimum(self):
        parts = str(_Bridge.widgetRange(self.id)).split(",")
        return float(parts[0]) if len(parts) == 3 else 0.0

    def maximum(self):
        parts = str(_Bridge.widgetRange(self.id)).split(",")
        return float(parts[1]) if len(parts) == 3 else 1.0

    def singleStep(self):
        parts = str(_Bridge.widgetRange(self.id)).split(",")
        return float(parts[2]) if len(parts) == 3 else 1.0

    def setRange(self, minimum, maximum):
        _Bridge.widgetSetRange(self.id, float(minimum), float(maximum), self.singleStep())

    def setMinimum(self, minimum):
        self.setRange(float(minimum), self.maximum())

    def setMaximum(self, maximum):
        self.setRange(self.minimum(), float(maximum))

    def setSingleStep(self, step):
        _Bridge.widgetSetRange(self.id, self.minimum(), self.maximum(), float(step))

    def value(self):
        return float(_Bridge.widgetValue(self.id))

    def setValue(self, value):
        """会夹到 [minimum, maximum]（和 PyQt 一致）。"""
        _Bridge.widgetSetValue(self.id, float(value))

    def setInvertedAppearance(self, inverted):
        """反向显示：True 时值越大滑块越靠左（垂直时越靠上）。"""
        self._setBool("inverted", inverted)

    def invertedAppearance(self):
        return self._getBool("inverted")

    # 兼容 Qt 命名
    def sliderPosition(self):
        return self.value()

    def setSliderPosition(self, value):
        self.setValue(value)

    @property
    def valueChanged(self):
        return self._signal("valueChanged")

    @property
    def sliderMoved(self):
        return self._signal("sliderMoved")

    def _signal_baseline(self, name, sig):
        if name in ("valueChanged", "sliderMoved") and sig._state is _UNSET:
            sig._state = self.value()

    def _signal_fire(self, name, sig):
        if name in ("valueChanged", "sliderMoved"):
            cur = self.value()
            if sig._state is _UNSET:
                sig._state = cur
                return False, ()
            if cur != sig._state:
                sig._state = cur
                return True, (cur,)
        return super()._signal_fire(name, sig)

    def __repr__(self):
        return "<Slider %.3f>" % self.value()


class SpinBox(Widget):
    """整数输入框（PyQt SpinBox），带 - / + 按钮。"""

    NODE_TYPE = "spinbox"

    def __init__(self, parent=None, minimum=0, maximum=99, value=0, step=1, decimals=-1):
        super().__init__(parent=None)
        _Bridge.widgetSetInt(self.id, "decimals", int(decimals))
        _Bridge.widgetSetRange(self.id, float(minimum), float(maximum), float(step))
        _Bridge.widgetSetValue(self.id, float(value))
        if parent is not None:
            self._attach_initial(parent)

    def minimum(self):
        return float(str(_Bridge.widgetRange(self.id)).split(",")[0])

    def maximum(self):
        return float(str(_Bridge.widgetRange(self.id)).split(",")[1])

    def singleStep(self):
        return float(str(_Bridge.widgetRange(self.id)).split(",")[2])

    def setRange(self, minimum, maximum):
        _Bridge.widgetSetRange(self.id, float(minimum), float(maximum), self.singleStep())

    def setMinimum(self, minimum):
        self.setRange(float(minimum), self.maximum())

    def setMaximum(self, maximum):
        self.setRange(self.minimum(), float(maximum))

    def setSingleStep(self, step):
        _Bridge.widgetSetRange(self.id, self.minimum(), self.maximum(), float(step))

    def value(self):
        v = float(_Bridge.widgetValue(self.id))
        return int(round(v)) if _Bridge.widgetInt(self.id, "decimals") < 0 else v

    def setValue(self, value):
        _Bridge.widgetSetValue(self.id, float(value))

    def setPrefix(self, text):
        _Bridge.widgetSetStr(self.id, "prefix", str(text))

    def prefix(self):
        return self._getStr("prefix")

    def setSuffix(self, text):
        _Bridge.widgetSetStr(self.id, "suffix", str(text))

    def suffix(self):
        return self._getStr("suffix")

    def setWrapping(self, on):
        """True 时到达最大值后再加回到最小值（反之亦然）。"""
        self._setBool("wrapping", on)

    def wrapping(self):
        return self._getBool("wrapping")

    @property
    def valueChanged(self):
        return self._signal("valueChanged")

    def _signal_baseline(self, name, sig):
        if name == "valueChanged" and sig._state is _UNSET:
            sig._state = self.value()

    def _signal_fire(self, name, sig):
        if name == "valueChanged":
            cur = self.value()
            if sig._state is _UNSET:
                sig._state = cur
                return False, ()
            if cur != sig._state:
                sig._state = cur
                return True, (cur,)
        return super()._signal_fire(name, sig)

    def __repr__(self):
        return "<%s %s>" % (type(self).__name__, self.value())


class DoubleSpinBox(SpinBox):
    """浮点输入框（PyQt DoubleSpinBox）。"""

    def __init__(self, parent=None, minimum=0.0, maximum=99.99, value=0.0, step=0.1, decimals=2):
        super().__init__(parent, minimum, maximum, value, step, decimals=int(decimals))

    def setDecimals(self, decimals):
        _Bridge.widgetSetInt(self.id, "decimals", int(decimals))

    def decimals(self):
        return int(_Bridge.widgetInt(self.id, "decimals"))


class LineEdit(Widget):
    """单行输入框（PyQt LineEdit）。回车或点「确定」触发 returnPressed。"""

    NODE_TYPE = "text_field"
    Normal = 0
    NoEcho = 1
    Password = 2
    PasswordEchoOnEdit = 3

    def __init__(self, text="", parent=None, placeholder=""):
        super().__init__(parent=None)
        if placeholder:
            self.setPlaceholderText(placeholder)
        if text:
            self.setText(str(text))
        if parent is not None:
            self._attach_initial(parent)

    def setPlaceholderText(self, text):
        _Bridge.widgetSetStr(self.id, "placeholder", str(text))

    def placeholderText(self):
        return self._getStr("placeholder")

    def setMaxLength(self, length):
        """限制最多输入多少个字符；0 表示不限。"""
        self._setInt("maxLength", max(0, int(length)))

    def maxLength(self):
        return self._getInt("maxLength")

    def setEchoMode(self, mode):
        """回显模式：Normal / NoEcho / Password / PasswordEchoOnEdit。"""
        self._setInt("echoMode", int(mode))

    def echoMode(self):
        return self._getInt("echoMode")

    def setReadOnly(self, on):
        self._setBool("readOnly", on)

    def isReadOnly(self):
        return self._getBool("readOnly")

    def clear(self):
        _Bridge.widgetSetText(self.id, "")

    @property
    def submitted(self):
        """读一次清零：用户点了确定或回车。"""
        return bool(_Bridge.widgetSubmit(self.id))

    @property
    def textChanged(self):
        return self._signal("textChanged")

    @property
    def textEdited(self):
        return self._signal("textEdited")

    @property
    def returnPressed(self):
        return self._signal("returnPressed")

    def _signal_baseline(self, name, sig):
        if name in ("textChanged", "textEdited") and sig._state is _UNSET:
            sig._state = self.text()

    def _signal_fire(self, name, sig):
        if name in ("textChanged", "textEdited"):
            cur = self.text()
            if sig._state is _UNSET:
                sig._state = cur
                return False, ()
            if cur != sig._state:
                sig._state = cur
                return True, (cur,)
        if name == "returnPressed":
            if _Bridge.widgetSubmit(self.id):
                return True, ()
        return super()._signal_fire(name, sig)

    def __repr__(self):
        return "<LineEdit %r>" % self.text()


class TextEdit(Widget):
    """多行输入框（PyQt TextEdit / PlainTextEdit），自带「确定」按钮。"""

    NODE_TYPE = "text_input"

    def __init__(self, text="", parent=None, max_height=None, placeholder=""):
        super().__init__(parent=None)
        if placeholder:
            _Bridge.widgetSetStr(self.id, "placeholder", str(placeholder))
        if max_height is not None:
            _Bridge.widgetSetInt(self.id, "maxHeight", int(max_height))
        if text:
            self.setText(str(text))
        if parent is not None:
            self._attach_initial(parent)

    def setPlaceholderText(self, text):
        _Bridge.widgetSetStr(self.id, "placeholder", str(text))

    def placeholderText(self):
        return self._getStr("placeholder")

    def setReadOnly(self, on):
        self._setBool("readOnly", on)

    def isReadOnly(self):
        return self._getBool("readOnly")

    def toPlainText(self):
        return self.text()

    def setPlainText(self, text):
        self.setText(str(text))

    def append(self, text):
        cur = self.text()
        self.setText((cur + "\n" + str(text)) if cur else str(text))

    def clear(self):
        self.setText("")

    @property
    def submitted(self):
        """读一次清零：用户点了「确定」。"""
        return bool(_Bridge.widgetSubmit(self.id))

    @property
    def editingFinished(self):
        return self._signal("editingFinished")

    def _signal_fire(self, name, sig):
        if name == "editingFinished":
            if _Bridge.widgetSubmit(self.id):
                return True, ()
        return super()._signal_fire(name, sig)

    def __repr__(self):
        return "<TextEdit %d chars>" % len(self.text())


class PlainTextEdit(TextEdit):
    """与 TextEdit 相同（兼容 PyQt 类名）。"""


class TextBrowser(Widget):
    """只读多行输出框（PyQt TextBrowser）。内容变多时自动跟随到底部。"""

    NODE_TYPE = "text_output"

    def __init__(self, text="", parent=None, max_height=None):
        super().__init__(parent=None)
        if max_height is not None:
            _Bridge.widgetSetInt(self.id, "maxHeight", int(max_height))
        if text:
            self.setText(str(text))
        if parent is not None:
            self._attach_initial(parent)

    def toPlainText(self):
        return self.text()

    def setPlainText(self, text):
        self.setText(str(text))

    def setText(self, text):
        _Bridge.widgetSetText(self.id, str(text))

    def append(self, text):
        cur = self.text()
        self.setText((cur + "\n" + str(text)) if cur else str(text))

    def clear(self):
        self.setText("")

    def __repr__(self):
        return "<TextBrowser %d chars>" % len(self.text())


class ProgressBar(Widget):
    """进度条（PyQt ProgressBar）。"""

    NODE_TYPE = "progress"

    def __init__(self, parent=None, minimum=0, maximum=100, value=0):
        super().__init__(parent=None)
        _Bridge.widgetSetRange(self.id, float(minimum), float(maximum), 1.0)
        _Bridge.progressSet(self.id, float(value), False, False)
        if parent is not None:
            self._attach_initial(parent)

    def minimum(self):
        return float(str(_Bridge.widgetRange(self.id)).split(",")[0])

    def maximum(self):
        return float(str(_Bridge.widgetRange(self.id)).split(",")[1])

    def setRange(self, minimum, maximum):
        _Bridge.widgetSetRange(self.id, float(minimum), float(maximum), 1.0)

    def value(self):
        return float(_Bridge.widgetValue(self.id))

    def setValue(self, value):
        _Bridge.widgetSetValue(self.id, float(value))

    def setIndeterminate(self, on=True):
        _Bridge.progressSet(self.id, self.value(), bool(on), True)

    def isIndeterminate(self):
        return bool(_Bridge.widgetIndeterminate(self.id))

    def setFormat(self, fmt):
        """文本格式：%(p) 百分比、%(v) 当前值、%(m) 最大值，如 "%(p)%" / "%(v)/%(m)"。

        直接写 %p / %v / %m 也可以（PyQt 风格）。
        """
        self._setStr("format", str(fmt))

    def format(self):
        return self._getStr("format")

    def setTextVisible(self, on):
        self._setBool("showText", on)

    def isTextVisible(self):
        return self._getBool("showText")

    def reset(self):
        self.setValue(self.minimum())

    def __repr__(self):
        return "<ProgressBar %.0f>" % self.value()


class _Meter(Widget):
    """只读数值控件。数值按量程截断，decimals 仅控制显示精度。"""

    def __init__(self, title="", minimum=0, maximum=100, value=0,
                 unit="", decimals=1, parent=None):
        lo, hi = self._range(minimum, maximum)
        value = self._finite(value)
        decimals = self._precision(decimals)
        super().__init__(label=title)
        _Bridge.widgetSetRange(self.id, lo, hi, 1.0)
        self.setDecimals(decimals)
        self.setUnit(unit)
        self.setValue(value)
        if parent is not None:
            self._attach_initial(parent)

    @staticmethod
    def _finite(v):
        v = float(v)
        if not math.isfinite(v):
            raise ValueError("仪表数值必须为有限数")
        return v

    @classmethod
    def _range(cls, minimum, maximum):
        lo, hi = cls._finite(minimum), cls._finite(maximum)
        if hi <= lo or not math.isfinite(hi - lo):
            raise ValueError("量程必须有限，且 maximum 大于 minimum")
        return lo, hi

    @staticmethod
    def _precision(n):
        if not 0 <= int(n) <= 6:
            raise ValueError("decimals 应为 0 到 6")
        return int(n)

    def minimum(self):
        return float(str(_Bridge.widgetRange(self.id)).split(",")[0])

    def maximum(self):
        return float(str(_Bridge.widgetRange(self.id)).split(",")[1])

    def setRange(self, minimum, maximum):
        lo, hi = self._range(minimum, maximum)
        _Bridge.widgetSetRange(self.id, lo, hi, 1.0)

    def setValue(self, value):
        _Bridge.widgetSetValue(self.id, self._finite(value))

    def value(self):
        return float(_Bridge.widgetValue(self.id))

    def setUnit(self, unit):
        self._setStr("suffix", str(unit))

    def unit(self):
        return self._getStr("suffix")

    def setDecimals(self, decimals):
        _Bridge.widgetSetInt(self.id, "decimals", self._precision(decimals))

    def decimals(self):
        return int(_Bridge.widgetInt(self.id, "decimals"))


class Gauge(_Meter):
    """半圆仪表盘，可显示负数、单位和当前值。"""
    NODE_TYPE = "gauge"


class Sparkline(_Meter):
    """最近 60 次读数的趋势线，初始值为第一个采样点。"""
    NODE_TYPE = "sparkline"

    def points(self):
        return list(_Bridge.sparklinePoints(self.id))

    def clear(self):
        """清空历史点，保留当前读数。"""
        _Bridge.plotClear(self.id)


class Dial(Widget):
    """圆形旋钮（PyQt Dial）。"""

    NODE_TYPE = "dial"

    def __init__(self, parent=None, minimum=0.0, maximum=100.0, value=0.0, step=1.0):
        super().__init__(parent=None)
        _Bridge.widgetSetRange(self.id, float(minimum), float(maximum), float(step))
        _Bridge.widgetSetValue(self.id, float(value))
        if parent is not None:
            self._attach_initial(parent)

    def minimum(self):
        return float(str(_Bridge.widgetRange(self.id)).split(",")[0])

    def maximum(self):
        return float(str(_Bridge.widgetRange(self.id)).split(",")[1])

    def singleStep(self):
        return float(str(_Bridge.widgetRange(self.id)).split(",")[2])

    def setRange(self, minimum, maximum):
        _Bridge.widgetSetRange(self.id, float(minimum), float(maximum), self.singleStep())

    def setNotchesVisible(self, on):
        """在圆弧内侧画刻度点。"""
        self._setBool("notches", on)

    def notchesVisible(self):
        return self._getBool("notches")

    def setWrapping(self, on):
        """True 时转到底后再转会环绕到另一端。"""
        self._setBool("wrapping", on)

    def wrapping(self):
        return self._getBool("wrapping")

    def value(self):
        return float(_Bridge.widgetValue(self.id))

    def setValue(self, value):
        _Bridge.widgetSetValue(self.id, float(value))

    @property
    def valueChanged(self):
        return self._signal("valueChanged")

    def _signal_baseline(self, name, sig):
        if name == "valueChanged" and sig._state is _UNSET:
            sig._state = self.value()

    def _signal_fire(self, name, sig):
        if name == "valueChanged":
            cur = self.value()
            if sig._state is _UNSET:
                sig._state = cur
                return False, ()
            if cur != sig._state:
                sig._state = cur
                return True, (cur,)
        return super()._signal_fire(name, sig)


class LCDNumber(Widget):
    """数码管风格数字显示（PyQt LCDNumber）。"""

    NODE_TYPE = "lcd"

    def __init__(self, digits=4, parent=None):
        super().__init__(parent=None)
        _Bridge.widgetSetInt(self.id, "digits", int(digits))
        if parent is not None:
            self._attach_initial(parent)

    def setDigitCount(self, n):
        _Bridge.widgetSetInt(self.id, "digits", int(n))

    def digitCount(self):
        return int(_Bridge.widgetInt(self.id, "digits"))

    def display(self, value):
        _Bridge.widgetSetValue(self.id, float(value))

    def setValue(self, value):
        self.display(value)

    def value(self):
        return float(_Bridge.widgetValue(self.id))

    def intValue(self):
        return int(round(self.value()))

    # ---- 进制（PyQt 常量：Dec=10 / Hex=16 / Oct=8 / Bin=2）----
    Dec = 10
    Hex = 16
    Oct = 8
    Bin = 2

    def setMode(self, mode):
        mode = int(mode)
        self._setInt("digitMode", mode if mode in (2, 8, 16) else 10)

    def mode(self):
        return self._getInt("digitMode")

    def setDecMode(self):
        self.setMode(self.Dec)

    def setHexMode(self):
        self.setMode(self.Hex)

    def setOctMode(self):
        self.setMode(self.Oct)

    def setBinMode(self):
        self.setMode(self.Bin)


class ComboBox(Widget):
    """下拉框（PyQt ComboBox）。点整行弹出选项。"""

    NODE_TYPE = "combo"

    def __init__(self, parent=None, items=None, index=0):
        super().__init__(parent=None)
        self._set_items(list(items or []), int(index))
        if parent is not None:
            self._attach_initial(parent)

    def _set_items(self, items, index):
        _Bridge.widgetSetItems(self.id, "\n".join(str(x) for x in items), int(index))

    def _items(self):
        raw = str(_Bridge.widgetItemsOf(self.id))
        return raw.split("\n") if raw else []

    def addItem(self, text):
        items = self._items()
        items.append(str(text))
        self._set_items(items, self.currentIndex())

    def addItems(self, texts):
        items = self._items()
        items.extend(str(x) for x in texts)
        self._set_items(items, self.currentIndex())

    def insertItem(self, index, text):
        items = self._items()
        idx = max(0, min(int(index), len(items)))
        items.insert(idx, str(text))
        cur = self.currentIndex()
        if idx <= cur:
            cur += 1
        self._set_items(items, cur)

    def insertItems(self, index, texts):
        items = self._items()
        idx = max(0, min(int(index), len(items)))
        insert = [str(x) for x in texts]
        items[idx:idx] = insert
        cur = self.currentIndex()
        if idx <= cur:
            cur += len(insert)
        self._set_items(items, cur)

    def removeItem(self, index):
        idx = int(index)
        items = self._items()
        if not (0 <= idx < len(items)):
            return
        items.pop(idx)
        cur = self.currentIndex()
        if idx < cur:
            cur -= 1
        self._set_items(items, max(0, min(cur, len(items) - 1)))

    def setItemText(self, index, text):
        idx = int(index)
        items = self._items()
        if 0 <= idx < len(items):
            items[idx] = str(text)
            self._set_items(items, self.currentIndex())

    def findText(self, text):
        items = self._items()
        try:
            return items.index(str(text))
        except ValueError:
            return -1

    def clear(self):
        self._set_items([], 0)

    def count(self):
        return len(self._items())

    def itemText(self, index):
        items = self._items()
        return items[int(index)] if 0 <= int(index) < len(items) else ""

    def items(self):
        return self._items()

    def currentIndex(self):
        return int(_Bridge.comboIndex(self.id))

    def setCurrentIndex(self, index):
        _Bridge.widgetSetIndex(self.id, int(index))

    def currentText(self):
        return str(_Bridge.comboText(self.id))

    def setCurrentText(self, text):
        items = self._items()
        if str(text) in items:
            self.setCurrentIndex(items.index(str(text)))

    # 便捷别名（非 Qt 命名）：旧代码里常见的 .index / .value / set_items
    @property
    def index(self):
        return self.currentIndex()

    @index.setter
    def index(self, i):
        self.setCurrentIndex(int(i))

    @property
    def value(self):
        return self.currentText()

    def set_items(self, items, index=0):
        self._set_items([str(x) for x in items], int(index))
        return self

    @property
    def currentIndexChanged(self):
        return self._signal("currentIndexChanged")

    @property
    def currentTextChanged(self):
        return self._signal("currentTextChanged")

    @property
    def activated(self):
        return self._signal("activated")

    def _signal_baseline(self, name, sig):
        if name in ("currentIndexChanged", "activated") and sig._state is _UNSET:
            sig._state = self.currentIndex()
        elif name == "currentTextChanged" and sig._state is _UNSET:
            sig._state = self.currentText()

    def _signal_fire(self, name, sig):
        if name in ("currentIndexChanged", "activated"):
            cur = self.currentIndex()
            if sig._state is _UNSET:
                sig._state = cur
                return False, ()
            if cur != sig._state:
                sig._state = cur
                return True, (cur,)
        elif name == "currentTextChanged":
            cur = self.currentText()
            if sig._state is _UNSET:
                sig._state = cur
                return False, ()
            if cur != sig._state:
                sig._state = cur
                return True, (cur,)
        return super()._signal_fire(name, sig)

    def __repr__(self):
        return "<ComboBox %r>" % self.currentText()


class ListWidget(Widget):
    """列表（PyQt ListWidget）：点击选项更新 currentRow。"""

    NODE_TYPE = "list"

    def __init__(self, parent=None, max_height=None):
        super().__init__(parent=None)
        if max_height is not None:
            _Bridge.widgetSetInt(self.id, "maxHeight", int(max_height))
        if parent is not None:
            self._attach_initial(parent)

    def _items(self):
        raw = str(_Bridge.widgetItemsOf(self.id))
        return raw.split("\n") if raw else []

    def addItem(self, text):
        items = self._items()
        items.append(str(text))
        _Bridge.widgetSetItems(self.id, "\n".join(items), self.currentRow())

    def addItems(self, texts):
        items = self._items()
        items.extend(str(x) for x in texts)
        _Bridge.widgetSetItems(self.id, "\n".join(items), self.currentRow())

    def insertItem(self, row, text):
        items = self._items()
        idx = max(0, min(int(row), len(items)))
        items.insert(idx, str(text))
        cur = self.currentRow()
        if cur >= idx and cur >= 0:
            cur += 1
        _Bridge.widgetSetItems(self.id, "\n".join(items), cur)

    def takeItem(self, row):
        """移除并返回该行文字。"""
        idx = int(row)
        items = self._items()
        if not (0 <= idx < len(items)):
            return None
        text = items.pop(idx)
        cur = self.currentRow()
        if idx < cur:
            cur -= 1
        elif idx == cur:
            cur = -1
        _Bridge.widgetSetItems(self.id, "\n".join(items), cur)
        if cur < 0:
            _Bridge.widgetSetIndex(self.id, -1)
        return text

    def removeItem(self, row):
        self.takeItem(row)

    def findText(self, text):
        items = self._items()
        try:
            return items.index(str(text))
        except ValueError:
            return -1

    def clear(self):
        _Bridge.widgetSetItems(self.id, "", 0)

    def count(self):
        return len(self._items())

    def item(self, row):
        items = self._items()
        return items[int(row)] if 0 <= int(row) < len(items) else None

    def items(self):
        return self._items()

    def currentRow(self):
        return int(_Bridge.widgetIndex(self.id))

    def setCurrentRow(self, row):
        _Bridge.widgetSetIndex(self.id, int(row))

    def currentItem(self):
        return self.item(self.currentRow())

    def setCurrentItem(self, text_or_index):
        if isinstance(text_or_index, int):
            self.setCurrentRow(text_or_index)
        else:
            items = self._items()
            if str(text_or_index) in items:
                self.setCurrentRow(items.index(str(text_or_index)))

    @property
    def currentRowChanged(self):
        return self._signal("currentRowChanged")

    @property
    def itemClicked(self):
        return self._signal("itemClicked")

    def _signal_baseline(self, name, sig):
        if name == "currentRowChanged" and sig._state is _UNSET:
            sig._state = self.currentRow()

    def _signal_fire(self, name, sig):
        if name == "currentRowChanged":
            cur = self.currentRow()
            if sig._state is _UNSET:
                sig._state = cur
                return False, ()
            if cur != sig._state:
                sig._state = cur
                return True, (cur,)
        elif name == "itemClicked":
            if _Bridge.widgetItemClicked(self.id):
                return True, (self.currentRow(),)
        return super()._signal_fire(name, sig)

    def __repr__(self):
        return "<ListWidget %d items>" % self.count()


class TableWidget(Widget):
    """表格（PyQt TableWidget 的常用子集）。"""

    NODE_TYPE = "table"

    def __init__(self, rows=0, cols=0, parent=None, max_height=None):
        super().__init__(parent=None)
        self._rows = max(0, int(rows))
        self._cols = max(0, int(cols))
        self._header = []
        self._cells = [["" for _ in range(self._cols)] for _ in range(self._rows)]
        if max_height is not None:
            _Bridge.widgetSetInt(self.id, "maxHeight", int(max_height))
        self._push()
        if parent is not None:
            self._attach_initial(parent)

    def _push(self):
        _Bridge.widgetSetTable(
            self.id, int(self._rows), int(self._cols),
            "\n".join(str(x) for x in self._header),
            json.dumps(self._cells, ensure_ascii=False))

    def _ensure(self, row, col):
        while len(self._cells) <= row:
            self._cells.append(["" for _ in range(self._cols)])
            self._rows = len(self._cells)
        for r in self._cells:
            while len(r) <= col:
                r.append("")
        if col + 1 > self._cols:
            self._cols = col + 1

    def rowCount(self):
        return int(self._rows)

    def columnCount(self):
        return int(self._cols)

    def setRowCount(self, rows):
        rows = max(0, int(rows))
        while len(self._cells) < rows:
            self._cells.append(["" for _ in range(self._cols)])
        del self._cells[rows:]
        self._rows = rows
        self._push()

    def setColumnCount(self, cols):
        cols = max(0, int(cols))
        for r in self._cells:
            while len(r) < cols:
                r.append("")
            del r[cols:]
        self._cols = cols
        self._push()

    def setHorizontalHeaderLabels(self, labels):
        self._header = [str(x) for x in labels]
        self._push()

    def horizontalHeaderLabels(self):
        return list(self._header)

    def setItem(self, row, col, text):
        r, c = int(row), int(col)
        if r < 0 or c < 0:
            raise IndexError("行/列不能为负")
        self._ensure(r, c)
        if hasattr(text, "text"):
            text = text.text()
        self._cells[r][c] = "" if text is None else str(text)
        self._push()

    def setCellText(self, row, col, text):
        self.setItem(row, col, text)

    def item(self, row, col):
        r, c = int(row), int(col)
        if 0 <= r < len(self._cells) and 0 <= c < len(self._cells[r]):
            return self._cells[r][c]
        return None

    def cellText(self, row, col):
        v = self.item(row, col)
        return "" if v is None else v

    def insertRow(self, row):
        idx = max(0, min(int(row), self._rows))
        self._cells.insert(idx, ["" for _ in range(self._cols)])
        self._rows = len(self._cells)
        self._push()

    def removeRow(self, row):
        idx = int(row)
        if 0 <= idx < len(self._cells):
            del self._cells[idx]
            self._rows = len(self._cells)
            self._push()

    def insertColumn(self, col):
        idx = max(0, min(int(col), self._cols))
        for r in self._cells:
            r.insert(idx, "")
        if self._header:
            self._header.insert(min(idx, len(self._header)), "")
        self._cols += 1
        self._push()

    def removeColumn(self, col):
        idx = int(col)
        if not (0 <= idx < self._cols):
            return
        for r in self._cells:
            if idx < len(r):
                del r[idx]
        if idx < len(self._header):
            del self._header[idx]
        self._cols -= 1
        self._push()

    def takeItem(self, row, col):
        r, c = int(row), int(col)
        if 0 <= r < len(self._cells) and 0 <= c < len(self._cells[r]):
            old = self._cells[r][c]
            self._cells[r][c] = ""
            self._push()
            return old
        return None

    def clear(self):
        self._cells = [["" for _ in range(self._cols)] for _ in range(self._rows)]
        self._header = []
        self._push()

    def clearContents(self):
        self._cells = [["" for _ in range(self._cols)] for _ in range(self._rows)]
        self._push()

    def __repr__(self):
        return "<TableWidget %dx%d>" % (self._rows, self._cols)


class Plot(Widget):
    """折线图：最多 5 条曲线，自动缩放。

    用法：
        p = Plot(points=200, channels=3, title="加速度")
        p.push(ax, ay, az)
    """

    NODE_TYPE = "plot"

    def __init__(self, points=200, channels=1, y_min=None, y_max=None,
                 window=0.0, title="", parent=None):
        super().__init__(parent=None)
        self._n = max(2, int(points))
        _Bridge.widgetSetInt(self.id, "plotPoints", self._n)
        _Bridge.widgetSetInt(self.id, "plotChannels", int(channels))
        if y_min is not None:
            _Bridge.widgetSetFloat(self.id, "plotYMin", float(y_min))
        if y_max is not None:
            _Bridge.widgetSetFloat(self.id, "plotYMax", float(y_max))
        if window:
            _Bridge.widgetSetFloat(self.id, "plotWindow", float(window))
        if title:
            self.setLabel(str(title))
        self._ch = max(1, min(5, int(channels)))
        self._y = (y_min, y_max)
        self._win = float(window or 0.0)
        self._plot = collections.deque(maxlen=self._n)
        self._times = collections.deque(maxlen=self._n)
        if parent is not None:
            self._attach_initial(parent)

    def push(self, *values):
        """推一个点：1~5 个数。"""
        vals = [float(v) for v in values[:5]]
        if not vals or not all(math.isfinite(v) for v in vals):
            return self
        self._plot.append(vals)
        self._times.append(time.monotonic())
        _Bridge.plotPush(self.id, vals)
        return self

    def push_many(self, points):
        """批量推入多个等宽点：单通道传数值序列，多通道每项为 1~5 个数。"""
        rows = []
        for item in points:
            try:
                vals = [float(v) for v in item][:5]
            except TypeError:
                vals = [float(item)]
            if vals and all(math.isfinite(v) for v in vals):
                rows.append(vals)
        if not rows:
            return self
        width = len(rows[0])
        if any(len(vals) != width for vals in rows):
            raise ValueError("push_many 中每个点的通道数必须一致")
        now = time.monotonic()
        self._plot.extend(rows)
        self._times.extend([now] * len(rows))
        flat = []
        for vals in rows:
            flat.extend(vals)
        _Bridge.plotPushMany(self.id, flat, width)
        return self

    def clear(self):
        """清空曲线。"""
        self._plot.clear()
        self._times.clear()
        _Bridge.plotClear(self.id)
        return self

    def export_csv(self, path=None):
        """把当前曲线导出成 CSV（第一列是序号，后面每列一条线）。"""
        if not self._plot:
            raise RuntimeError("还没有数据")
        rows = list(self._plot)
        ch = max(len(r) for r in rows)
        if path:
            output = open(path, "w", encoding="utf-8")
        else:
            d = os.path.join(data_root(), "captures")
            os.makedirs(d, exist_ok=True)
            stamp = time.strftime("%Y%m%d_%H%M%S") + "_%03d" % int(time.time() * 1000 % 1000)
            suffix = 0
            while True:
                tail = "_%d" % suffix if suffix else ""
                path = os.path.join(d, "plot_%s%s.csv" % (stamp, tail))
                try:
                    output = open(path, "x", encoding="utf-8")
                    break
                except FileExistsError:
                    suffix += 1
        with output as fp:
            fp.write(",".join(["index"] + ["ch%d" % (i + 1) for i in range(ch)]) + "\n")
            for i, r in enumerate(rows):
                vals = ["%.6f" % v for v in r]
                vals += [""] * (ch - len(vals))
                fp.write(",".join([str(i)] + vals) + "\n")
        return path

    def window_points(self):
        rows = list(self._plot)
        if self._win <= 0 or not rows:
            return rows
        cutoff = self._times[-1] - self._win
        out = []
        for t, r in zip(self._times, rows):
            if t >= cutoff:
                out.append(r)
        return out or rows[-1:]

    def setPoints(self, points):
        """最多保留的点数（2~5000）。"""
        n = max(2, min(5000, int(points)))
        self._n = n
        self._plot = collections.deque(self._plot, maxlen=n)
        self._times = collections.deque(self._times, maxlen=n)
        _Bridge.widgetSetInt(self.id, "plotPoints", n)
        return self

    def points(self):
        return int(self._n)

    def setYRange(self, y_min, y_max):
        """锁定 Y 轴范围；都传 None 恢复自动缩放。"""
        self._y = (y_min, y_max)
        _Bridge.widgetSetFloat(self.id, "plotYMin", float("nan") if y_min is None else float(y_min))
        _Bridge.widgetSetFloat(self.id, "plotYMax", float("nan") if y_max is None else float(y_max))
        return self

    def setWindow(self, seconds):
        """按时间窗口显示（秒）；0 表示按点数。"""
        self._win = float(seconds or 0.0)
        _Bridge.widgetSetFloat(self.id, "plotWindow", self._win)
        return self

    def __repr__(self):
        return "<Plot %s>" % self.id


class ImageWidget(Widget):
    """图像显示控件（区别于视频）。setImage 支持 ndarray / PNG 字节 / Pixmap。"""

    NODE_TYPE = "image"

    def __init__(self, parent=None, height=None, title=""):
        super().__init__(parent=None)
        if height is not None:
            _Bridge.widgetSetInt(self.id, "maxHeight", int(height))
        if title:
            self.setLabel(str(title))
        if parent is not None:
            self._attach_initial(parent)

    def setImage(self, img):
        """显示一张图片（ndarray / PNG 字节 / Pixmap）。"""
        if img is None:
            return self
        data = img.to_png() if isinstance(img, Pixmap) else _encode_image(img)
        self._imageBytes(data)
        return self

    def setPixmap(self, pixmap):
        return self.setImage(pixmap)

    def pixmap(self):
        data = _image_store.get(self.id)
        return None if not data else Pixmap(data)

    def clear(self):
        """清空图片。"""
        self._imageBytes(b"")
        return self

    def show(self, img=_UNSET):
        if img is _UNSET:
            return super().show()
        return self.setImage(img)


class Joystick(Widget):
    """单摇杆：`.x()` / `.y()` 归一化到 [-1, 1]，y 向上为正，松手回 0。"""

    NODE_TYPE = "joystick1"

    def __init__(self, parent=None, label=""):
        super().__init__(parent=None, label=label)
        if parent is not None:
            self._attach_initial(parent)

    def x(self):
        return float(_Bridge.joystickX(self.id, False))

    def y(self):
        return float(_Bridge.joystickY(self.id, False))

    def value(self):
        return (self.x(), self.y())

    def set(self, x, y):
        """脚本设置的坐标保留到下次更新，远程输入另有失联保护。"""
        _Bridge.widgetSetJoystickLocal(self.id, float(x), float(y), False)


_display_widget = None


class VideoWidget(Widget):
    """视频显示控件。`show(frame)` 输出一帧（BGR/灰度/RGBA ndarray）。

    底层只有一条 native 零拷贝显示通道，整页共用一个 VideoWidget（重复创建返回同一实例）。
    默认缩放 ScaleFit（完整显示整幅画面，不裁剪）；未设高度时控件高度跟随画面宽高比，
    分辨率变化不会改变显示区域。可用 setScaleMode() 改为 ScaleCrop（裁切填满）/ ScaleStretch。
    """

    NODE_TYPE = "display"

    def __new__(cls, parent=None):
        global _display_widget
        if _display_widget is None:
            obj = super().__new__(cls)
            obj._setup(str(_Bridge.widgetNew("display")))
            _display_widget = obj
            if parent is None:
                # 不指定父布局时默认挂到页面根布局并拉伸（和旧版 display() 一样开箱即用）
                _root.addWidget(obj, 1)
        return _display_widget

    def __init__(self, parent=None):
        if parent is not None:
            if isinstance(parent, Layout):
                parent.addWidget(self)
            elif isinstance(parent, Widget):
                self._attach_to(parent)

    def show(self, img=_UNSET):
        if img is _UNSET:
            return super().show()
        if img is not None and self is _display_widget:
            _present_frame(img)

    def setScaleMode(self, mode):
        """画面缩放：ScaleFit 完整显示（默认）/ ScaleCrop 裁切填满 / ScaleStretch 拉伸填满。"""
        self._setInt("videoScale", int(mode))

    def scaleMode(self):
        return self._getInt("videoScale")


def display(parent=None, region="main"):
    """创建/取回视频显示控件（全局唯一），等同于 `VideoWidget(parent)`。

    兼容旧版 `ansylab.display(region="main")` 写法，region 参数已忽略。
    """
    if isinstance(parent, str):   # 旧版把 region 当第一个位置参数传
        parent = None
    return VideoWidget(parent)


# --------------------------------------------------------------------------- #
# 旧版 API 兼容层（v1.9 的属性风格控件）
#
# 旧程序里常见的写法：
#     info = ansylab.label("等待", region="main")
#     s = ansylab.slider("阈值", 0, 1, 0.01, 0.5)
#     s.value = 0.8
#     if ansylab.button("重置").clicked: ...
# 这些工厂函数保留下来，内部创建新的 PyQt 风格控件并挂到 root，
# 返回的对象仍然提供 .value / .text / .index / .set_text() 等旧属性。
# 新代码请直接使用 Label / Slider / PushButton 等类。
# --------------------------------------------------------------------------- #
class _OldWidget:
    """旧版控件对象的公共部分：title/visible/enabled/remove 等属性风格接口。"""

    def __init__(self, widget):
        self._w = widget
        self.id = widget.id

    @property
    def label(self):
        return self._w.label

    @label.setter
    def label(self, text):
        self._w.setLabel(text)

    @property
    def visible(self):
        return self._w.isVisible()

    @visible.setter
    def visible(self, v):
        self._w.setVisible(v)

    def show(self):
        self.visible = True
        return self

    def hide(self):
        self.visible = False
        return self

    @property
    def enabled(self):
        return self._w.isEnabled()

    @enabled.setter
    def enabled(self, v):
        self._w.setEnabled(v)

    def enable(self):
        self.enabled = True
        return self

    def disable(self):
        self.enabled = False
        return self

    def remove(self):
        self._w.remove()

    def __getattr__(self, name):
        return getattr(self._w, name)

    def __repr__(self):
        return "<%s %s>" % (type(self).__name__.lstrip("_"), self.id)


class _OldSlider(_OldWidget):
    @property
    def value(self):
        return self._w.value()

    @value.setter
    def value(self, v):
        self._w.setValue(float(v))


class _OldToggle(_OldWidget):
    @property
    def value(self):
        return self._w.isChecked()

    @value.setter
    def value(self, v):
        self._w.setChecked(bool(v))


class _OldCheckBox(_OldToggle):
    """旧 CheckBox：.value 读写勾选状态。"""


class _OldButton(_OldWidget):
    @property
    def clicked(self):
        return bool(self._w.clicked)


class _OldLabel(_OldWidget):
    def set(self, text):
        self._w.setText(str(text))
        return self

    @property
    def text(self):
        return self._w.text()


class _OldHeader(_OldLabel):
    def set(self, text):
        self._w.setText(str(text))
        return self


class _OldDisplay(_OldWidget):
    def show(self, img):
        self._w.show(img)


class _OldTextInput(_OldWidget):
    @property
    def value(self):
        return self._w.text()

    @property
    def submitted(self):
        return bool(self._w.submitted)

    def set_text(self, text):
        self._w.setText(str(text))


class _OldTextOutput(_OldWidget):
    def set(self, text):
        self._w.setText(str(text))
        return self

    def append(self, text):
        self._w.append(str(text))
        return self

    @property
    def text(self):
        return self._w.text()


class _OldTextField(_OldWidget):
    @property
    def value(self):
        return self._w.text()

    @property
    def submitted(self):
        return bool(self._w.submitted)

    def set_text(self, text):
        self._w.setText(str(text))


class _OldJoystick(_OldWidget):
    @property
    def x(self):
        return self._w.x()

    @property
    def y(self):
        return self._w.y()

    @property
    def value(self):
        return (self.x, self.y)

    def set(self, x, y):
        self._w.set(x, y)
        return self


class _OldDoubleJoystick(_OldWidget):
    """兼容旧的 double_joystick()：内部是两个并排的 Joystick + HBoxLayout。"""

    def __init__(self, box, left, right):
        super().__init__(box)
        self._left = left
        self._right = right

    @property
    def label(self):
        return self._w.title()

    @label.setter
    def label(self, text):
        self._w.setTitle(str(text))

    @property
    def left(self):
        return (self._left.x(), self._left.y())

    @property
    def right(self):
        return (self._right.x(), self._right.y())

    def set_left(self, x, y):
        self._left.set(x, y)

    def set_right(self, x, y):
        self._right.set(x, y)


class _OldComboBox(_OldWidget):
    @property
    def index(self):
        return self._w.currentIndex()

    @index.setter
    def index(self, i):
        self._w.setCurrentIndex(int(i))

    @property
    def value(self):
        return self._w.currentText()

    @property
    def items(self):
        return self._w.items()

    def set_items(self, items, index=0):
        self._w.set_items(items, index)
        return self


class _OldProgressBar(_OldWidget):
    @property
    def value(self):
        return self._w.value()

    @value.setter
    def value(self, v):
        self._w.setValue(float(v))

    def set(self, value, indeterminate=None):
        if indeterminate is not None:
            self._w.setIndeterminate(bool(indeterminate))
        self._w.setValue(float(value))
        return self


class _OldImage(_OldWidget):
    def show(self, img):
        self._w.setImage(img)
        return self


class _OldPlot(_OldWidget):
    def push(self, *values):
        self._w.push(*values)
        return self

    def clear(self):
        self._w.clear()
        return self

    def export_csv(self, path=None):
        return self._w.export_csv(path)

    def window_points(self):
        return self._w.window_points()


class _OldRadioGroup(_OldWidget):
    """兼容旧的 radio_group()：一个 GroupBox 里铺开若干 RadioButton。"""

    def __init__(self, box, layout):
        super().__init__(box)
        self._layout = layout
        self._btns = []
        self._items = []

    @property
    def items(self):
        return list(self._items)

    @property
    def index(self):
        for i, b in enumerate(self._btns):
            if b.isChecked():
                return i
        return 0 if self._items else -1

    @index.setter
    def index(self, i):
        idx = int(i)
        if 0 <= idx < len(self._btns):
            self._btns[idx].setChecked(True)

    @property
    def value(self):
        idx = self.index
        return self._items[idx] if 0 <= idx < len(self._items) else ""

    def set_items(self, items, index=0):
        for b in self._btns:
            b.remove()
        self._btns = []
        self._items = [str(x) for x in (items or [])]
        base = self._layout.count()
        for i, text in enumerate(self._items):
            btn = RadioButton(text)
            self._layout.insertWidget(base + i, btn)
            self._btns.append(btn)
        if self._btns:
            idx = max(0, min(int(index), len(self._btns) - 1))
            self._btns[idx].setChecked(True)
        return self


_legacy_display = None


def slider(label, min=0.0, max=1.0, step=0.01, value=None, region="panel"):
    """【旧版接口】创建拖动条（region 参数已忽略，按创建顺序排进页面布局）。"""
    if value is None:
        value = (min + max) / 2.0
    w = Slider(Horizontal, minimum=float(min), maximum=float(max), step=float(step), value=float(value))
    w.setLabel(str(label))
    root.addWidget(w)
    return _OldSlider(w)


def button(label, region="panel"):
    """【旧版接口】创建按钮。"""
    w = PushButton(str(label))
    root.addWidget(w)
    return _OldButton(w)


def toggle(label, value=False, region="panel"):
    """【旧版接口】创建开关。"""
    w = Switch(str(label), bool(value))
    root.addWidget(w)
    return _OldToggle(w)


def label(text="", region="panel"):
    """【旧版接口】创建一行文字。"""
    w = Label(str(text))
    root.addWidget(w)
    return _OldLabel(w)


def header(text="", region="panel"):
    """【旧版接口】创建分组标题。"""
    w = Header(str(text))
    root.addWidget(w)
    return _OldHeader(w)


def divider(region="panel"):
    """【旧版接口】创建分隔线。"""
    w = Divider()
    root.addWidget(w)
    return _OldWidget(w)


def text_input(label="", value="", max_height=120, region="panel"):
    """【旧版接口】创建多行输入框（带「确定」按钮）。"""
    w = TextEdit("", max_height=int(max_height))
    if value:
        w.setText(str(value))
    w.setLabel(str(label))
    root.addWidget(w)
    return _OldTextInput(w)


def text_output(text="", max_height=160, region="panel"):
    """【旧版接口】创建多行输出框。"""
    w = TextBrowser("", max_height=int(max_height))
    if text:
        w.setText(str(text))
    root.addWidget(w)
    return _OldTextOutput(w)


def text_field(label="", value="", region="panel"):
    """【旧版接口】创建单行输入框。"""
    w = LineEdit("")
    if value:
        w.setText(str(value))
    w.setLabel(str(label))
    root.addWidget(w)
    return _OldTextField(w)


def joystick(label="", region="panel"):
    """【旧版接口】创建单摇杆。"""
    w = Joystick(label=str(label))
    root.addWidget(w)
    return _OldJoystick(w)


def double_joystick(label="", region="panel"):
    """【旧版接口】创建双摇杆：用一个水平布局装两个独立摇杆。"""
    box = GroupBox(str(label))
    row = HBoxLayout()
    left = Joystick()
    right = Joystick()
    row.addWidget(left, 1)
    row.addWidget(right, 1)
    box.setLayout(row)
    root.addWidget(box)
    return _OldDoubleJoystick(box, left, right)


def combo_box(label="", items=None, index=0, region="panel"):
    """【旧版接口】创建下拉框。"""
    w = ComboBox(items=list(items or []), index=int(index))
    w.setLabel(str(label))
    root.addWidget(w)
    return _OldComboBox(w)


def progress_bar(label="", value=0, max=100, indeterminate=False, region="panel"):
    """【旧版接口】创建进度条。"""
    w = ProgressBar(minimum=0, maximum=max, value=value)
    if indeterminate:
        w.setIndeterminate(True)
    w.setLabel(str(label))
    root.addWidget(w)
    return _OldProgressBar(w)


def image(label="", height=180, region="main"):
    """【旧版接口】创建静态图像控件。"""
    w = ImageWidget(height=int(height), title=str(label))
    root.addWidget(w)
    return _OldImage(w)


def checkbox(label="", checked=False, region="panel"):
    """【旧版接口】创建勾选框。"""
    w = CheckBox(str(label), checked=bool(checked))
    root.addWidget(w)
    return _OldCheckBox(w)


def radio_group(label="", items=None, index=0, region="panel"):
    """【旧版接口】创建单选组（垂直铺开的一组 RadioButton）。"""
    box = GroupBox(str(label))
    layout = VBoxLayout(box)
    root.addWidget(box)
    rg = _OldRadioGroup(box, layout)
    rg.set_items(items or [], index)
    return rg


def plot(label="", points=200, channels=1, region="panel",
         y_min=None, y_max=None, window=0.0):
    """【旧版接口】创建折线图。"""
    w = Plot(points=points, channels=channels, y_min=y_min, y_max=y_max,
             window=window, title=str(label))
    root.addWidget(w)
    return _OldPlot(w)


# ------------------------------------------------ 页面根布局


class _RootLayout(VBoxLayout):
    """页面根布局的 Python 镜像：id 固定为 "root"，不需要调用 layoutNew。"""

    def __init__(self):
        self.id = "root"
        self.children = []
        self.parent = None
        self._signals = {}
        self._kind = "layout"
        self._spacing = 6
        self._margins = (10, 10, 10, 10)
        self._col_stretch = {}
        self._row_stretch = {}


_root = _RootLayout()
# 页面根布局（VBoxLayout 语义）：所有控件最终都挂在这棵树上
root = _root


def probe_model(path):
    """探测一个 ONNX 能否被 NPU 完整接管（测试用）。

    返回 dict：result = ok / strict_fail（会话建不起来：QNN 后端没启动或图被分段）/
    run_fail（会话建好但执行崩，通常是 HTP 固件报错）。
    """
    raw = str(_Bridge.probeModel(str(path)))
    out = {}
    for part in raw.split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def npu_diag(path):
    """逐条跑 QNN 配置阶梯，返回多行报告（测试用，换机型排障先跑它）。

    输出包含：本机 SoC / 架构 / 页大小 / 随包 skel、原生自检结果，
    以及每组配置的建会话耗时与失败原因。最后一条故意用不存在的库路径，
    用来确认「彻底失败」时的报错形态。
    """
    return str(_Bridge.yoloDiag(str(path)))


def npu_quick():
    """NPU 环境快速体检（不建推理会话），返回多行文本。

    只报「这台机器的 NPU 环境长什么样」：SoC / Hexagon 架构 / 页大小 /
    随包 skel / skel 拷贝目录 / stub 预载 / ADSP 路径 / 原生自检。
    200 ms 以内，适合一打开程序就显示。
    """
    return str(_Bridge.npuQuick())


def save_text(name, text):
    """把文本存成文件，返回路径（失败返回空串）。

    优先写到 `/sdcard/Android/data/<包名>/files/`：不需要任何权限，
    手机上的文件管理器 / USB 连电脑都能直接拿到，方便把排障报告发出去。
    没有外部存储时退回数据根目录。
    """
    base = ""
    try:
        base = str(_Bridge.externalFilesDir())
    except Exception:
        base = ""
    if not base:
        base = data_root()
    try:
        path = os.path.join(base, str(name))
        with open(path, "w", encoding="utf-8") as f:
            f.write(str(text))
        return path
    except Exception:
        return ""


def data_root():
    """应用数据根目录（<package>/files/ansylab）。"""
    try:
        r = str(_Bridge.dataRoot())
        if r:
            return r
    except Exception:
        pass
    return os.path.expanduser("~")


def _web_password():
    try:
        return str(_Bridge.webPassword()) or "123456"
    except Exception:
        return "123456"


def _publish_web(arr):
    """给网页推流用；没人看时直接返回，零开销。"""
    w = _web
    if w is None:
        return
    try:
        w.publish(arr)
    except Exception:
        pass


def _autostart_web():
    """脚本启动时按设置自动开网页服务（不用脚本自己调 web()）。"""
    try:
        if not _Bridge.webEnabled():
            return None
    except Exception:
        return None
    return _start_web(8080, 15.0, 70, explicit=False)


def web(port=8080, token="", fps=15.0, quality=70):
    """启动网页服务：浏览器看画面 + 远程操作控件。

    返回的对象有：
        .url     访问地址。token 仅为兼容旧脚本保留，密码由应用设置管理。
        .ip      本机在局域网里的地址
        .stop()  关闭
        .publish(frame)  手动推一帧（一般不用，display.show() 会自动推）

    视频流地址是 `<url>stream`，`view.show()` 每帧会自动送过去。
    """
    return _start_web(port, fps, quality, explicit=True)


def _start_web(port, fps, quality, explicit):
    global _web
    with _web_lock:
        if _web is not None and _web.reuse(explicit, port, fps, quality):
            return _web
        import ansylab_web
        server = ansylab_web.WebServer(
            registry=_widget_registry, bridge=_Bridge,
            port=int(port), password=_web_password(),
            fps=float(fps), quality=int(quality))
        # 先声明启动方式，避免监听线程刚启动时误停显式服务。
        server._explicit = explicit
        server.start()
        _web = server
        return server


def _shutdown_web():
    """脚本结束时关掉网页服务（由 runner 调用）。"""
    global _web
    with _web_lock:
        w = _web
        _web = None
    if w is not None:
        try:
            w.stop()
        except Exception:
            pass


def _reset_widget_tree():
    """新会话 / clear_widgets：清空 Python 侧镜像。"""
    global _display_widget
    with _widget_lock:
        _widget_registry.clear()
        _poll_owners.clear()
        _image_store.clear()
        _image_seq.clear()
        _display_widget = None
        _root.children.clear()


def clear_widgets():
    """清空页面上的所有控件和布局（程序页每次进入时会自动清一次）。"""
    _Bridge.clearWidgets()
    _reset_widget_tree()
    web = _web
    if web is not None:
        web.forget_widget(None, display=True)


def exec_():
    """事件循环（类似 PyQt 的 app.exec_()）：持续派发信号直到脚本被停止。"""
    _check_stop()
    while running():
        process_events()
        time.sleep(0.005)
    return 0


exec = exec_


# --------------------------------------------------------------------------- #
# 姿态传感器（IMU）
# --------------------------------------------------------------------------- #
class Imu:
    """姿态/运动传感器。

    用法：
        imu = ansylab.imu()
        imu.enable("accel", "gyro", "game", rate_hz=50)
        while True:
            print(imu.acceleration, imu.angular_velocity, imu.euler)
            imu.close()

    可用的传感器名：
        accel     加速度（含重力，m/s²）
        gyro      角速度（rad/s）
        mag       地磁（μT）
        gravity   重力分量（m/s²）
        linear    线性加速度（去重力，m/s²）
        rotation  旋转矢量（含地磁，有绝对航向）
        game      游戏旋转矢量（不含地磁，航向会漂，推荐做平衡控制）
        geomagnetic 地磁旋转矢量（不用陀螺，响应慢）
    """

    def __init__(self):
        self._kinds = []
        self._rate = 0

    def enable(self, *kinds, **kwargs):
        """所选通道均为必需项。全部开启返回空串，任一失败则撤销本次订阅并返回错误。"""
        if len(kinds) == 1 and isinstance(kinds[0], (list, tuple)):
            kinds = tuple(kinds[0])
        rate = int(kwargs.get("rate_hz", 50))
        self._kinds = [str(k) for k in kinds] or ["accel"]
        self._rate = rate
        _check_stop()
        _track(self)
        err = _Bridge.imuStart(",".join(self._kinds), rate)
        return "" if err is None else str(err)

    @property
    def running(self):
        return bool(_Bridge.imuRunning())

    @property
    def kinds(self):
        return list(self._kinds)

    @property
    def rate_hz(self):
        return self._rate

    def _raw(self, kind):
        return tuple(float(v) for v in _Bridge.imuValue(kind))

    @property
    def acceleration(self):
        """(x, y, z) 加速度，含重力，单位 m/s²。"""
        return self._raw("accel")

    @property
    def angular_velocity(self):
        """(x, y, z) 角速度，单位 rad/s。"""
        return self._raw("gyro")

    @property
    def magnetic_field(self):
        """(x, y, z) 地磁，单位 μT。"""
        return self._raw("mag")

    @property
    def gravity(self):
        """(x, y, z) 重力分量，单位 m/s²。"""
        return self._raw("gravity")

    @property
    def linear_acceleration(self):
        """(x, y, z) 去重力后的线性加速度，单位 m/s²。"""
        return self._raw("linear")

    @property
    def rotation_vector(self):
        """(x, y, z, w) 旋转矢量原始值（含地磁）。"""
        return self._raw("rotation")

    @property
    def game_rotation_vector(self):
        """(x, y, z, w) 游戏旋转矢量原始值（不含地磁）。"""
        return self._raw("game")

    @property
    def quaternion(self):
        """(w, x, y, z) 四元数；优先用含地磁的 rotation，没有就用 game。"""
        q = self.rotation_vector
        if len(q) < 4:
            q = self.game_rotation_vector
        if len(q) < 4:
            return ()
        return (q[3], q[0], q[1], q[2])

    @property
    def euler(self):
        """(方位角, 俯仰角, 横滚角)，单位**度**。"""
        return tuple(float(v) for v in _Bridge.imuEuler())

    @property
    def euler_rad(self):
        """同 euler，但单位是弧度。"""
        return tuple(math.radians(v) for v in self.euler)

    @property
    def pitch(self):
        """俯仰角（度）。平衡车主要看这个。"""
        e = self.euler
        return e[1] if len(e) > 1 else 0.0

    @property
    def roll(self):
        """横滚角（度）。"""
        e = self.euler
        return e[2] if len(e) > 2 else 0.0

    @property
    def yaw(self):
        """方位角（度）；用 game 传感器时是相对上电朝向的。"""
        e = self.euler
        return e[0] if len(e) > 0 else 0.0

    def accuracy(self, kind):
        """精度：0=不可信 1=低 2=中 3=高。"""
        return int(_Bridge.imuAccuracy(str(kind)))

    def rotation_matrix(self):
        """3x3 旋转矩阵，行优先，长度 9 的列表。"""
        return [float(v) for v in _Bridge.imuRotationMatrix()]

    def sample(self):
        """一次性取 (加速度, 角速度, 欧拉角)，拿不到返回 None。

        比分别读三个属性快得多（一次 JNI 而不是三次）。
        """
        raw = _Bridge.imuSample()
        if raw is None or len(raw) < 9:
            return None
        return ((float(raw[0]), float(raw[1]), float(raw[2])),
                (float(raw[3]), float(raw[4]), float(raw[5])),
                (float(raw[6]), float(raw[7]), float(raw[8])))

    def close(self):
        if _untrack(self):
            _Bridge.imuStop()

    def disable(self):
        """停掉传感器（和 close 等价，和 enable 对称）。"""
        self.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def __repr__(self):
        return "<Imu %s @%dHz running=%s>" % (",".join(self._kinds), self._rate, self.running)


def imu():
    """创建 IMU 对象（需要自己调 enable()）。"""
    return Imu()


def imu_available():
    """列出本机可用的传感器，形如 "accel=lsm6dso Accelerometer@xxxHz"。"""
    return str(_Bridge.imuAvailable())


# --------------------------------------------------------------------------- #
# 磁力计（独立接口，也可通过 imu.enable("mag") 使用）
# --------------------------------------------------------------------------- #
class Magnetometer:
    """磁力计：地磁三轴、磁场强度、倾斜补偿后的磁航向角与磁倾角。

    用法：
        mag = ansylab.Magnetometer()
        err = mag.start(rate_hz=50)      # 空串表示成功
        if not err:
            print(mag.field, mag.strength, mag.heading, mag.inclination)
        mag.close()

    校准（硬铁偏移 + 软铁比例）：
        offset, scale = ansylab.Magnetometer.compute_calibration(samples)  # 转一圈收集的样本
        mag.set_calibration(offset, scale)
        # 或者手动：mag.set_calibration((ox, oy, oz), (sx, sy, sz))
        # 恢复系统原始读数：mag.reset_calibration()
    """

    def __init__(self):
        self._rate = 0

    def start(self, rate_hz=50):
        """开始采集（同时注册加速度计做倾斜补偿），返回空串表示成功。"""
        _check_stop()
        _track(self)
        self._rate = int(rate_hz)
        err = _Bridge.magStart(self._rate)
        return "" if err is None else str(err)

    # 与 Imu 相同的命名
    def enable(self, rate_hz=50):
        return self.start(rate_hz)

    @property
    def running(self):
        return bool(_Bridge.magRunning())

    @property
    def rate_hz(self):
        return self._rate

    @property
    def field(self):
        """校准后的磁场 (x, y, z)，单位 μT；尚未收到传感器数据时返回 ()。
        默认取系统校准值；调用 set_calibration() 后改为「raw 叠加用户校准参数」。"""
        return tuple(float(v) for v in _Bridge.magValue())

    @property
    def magnetic_field(self):
        return self.field

    @property
    def raw(self):
        """原始磁场 (x, y, z)，单位 μT。无原始通道时退回系统校准值。"""
        return tuple(float(v) for v in _Bridge.magRaw())

    @property
    def bias(self):
        """系统估计的硬铁偏置 (x, y, z)。没有未校准传感器时返回 ()。"""
        return tuple(float(v) for v in _Bridge.magBias())

    @property
    def strength(self):
        """磁场总强度 |B|，单位 μT（地球表面约 25~65 μT）。"""
        f = self.field
        return math.sqrt(sum(v * v for v in f)) if len(f) == 3 else 0.0

    magnitude = strength

    @property
    def heading(self):
        """倾斜补偿后的磁航向角（0~360°），正北为 0、顺时针增大。
        需要加速度计数据；暂时拿不到时返回 nan。"""
        return float(_Bridge.magHeading())

    azimuth = heading

    @property
    def inclination(self):
        """磁倾角（°），向下为正；拿不到时返回 nan。"""
        return float(_Bridge.magInclination())

    @property
    def accuracy(self):
        """精度：0=不可信 1=低 2=中 3=高。"""
        return int(_Bridge.magAccuracy())

    def read(self):
        """一次取全部读数，返回 dict（字段：field/raw/strength/heading/inclination/accuracy）。"""
        field = self.field
        return {
            "field": field,
            "raw": self.raw,
            "strength": math.hypot(*field) if len(field) == 3 else 0.0,
            "heading": self.heading,
            "inclination": self.inclination,
            "accuracy": self.accuracy,
        }

    def set_calibration(self, offset=(0.0, 0.0, 0.0), scale=(1.0, 1.0, 1.0)):
        """设置硬铁偏移（μT）和软铁比例（约 1.0）。返回 self 便于链式调用。"""
        off = list(offset) + [0.0, 0.0, 0.0]
        sc = list(scale) + [1.0, 1.0, 1.0]
        ox, oy, oz = (float(x) for x in off[:3])
        sx, sy, sz = (float(x) for x in sc[:3])
        if not all(math.isfinite(v) and abs(v) <= 3.4028234663852886e38
                   for v in (ox, oy, oz, sx, sy, sz)) or min(sx, sy, sz) <= 0:
            raise ValueError("磁力计校准参数必须为有限数，比例必须大于 0")
        _Bridge.magSetCalibration(ox, oy, oz, sx, sy, sz)
        self._off = (ox, oy, oz)
        self._sc = (sx, sy, sz)
        return self

    def get_calibration(self):
        return {"offset": getattr(self, "_off", (0.0, 0.0, 0.0)),
                "scale": getattr(self, "_sc", (1.0, 1.0, 1.0))}

    def reset_calibration(self):
        """清除自定义校准，恢复原始读数。"""
        _Bridge.magResetCalibration()
        self._off = (0.0, 0.0, 0.0)
        self._sc = (1.0, 1.0, 1.0)
        return self

    @staticmethod
    def compute_calibration(samples):
        """根据一圈旋转收集到的磁场样本计算硬铁偏移与软铁比例。

        samples: [(x, y, z), ...]
        三个轴都需要有变化。返回 (offset, scale)，可直接传给 set_calibration()。
        """
        pts = [tuple(float(v) for v in s[:3]) for s in samples if len(s) >= 3]
        if len(pts) < 2:
            raise ValueError("至少需要两个样本")
        if not all(math.isfinite(v) for point in pts for v in point):
            raise ValueError("磁力计校准样本含非有限数")
        bounds = [(min(axis), max(axis)) for axis in zip(*pts)]
        radii = [(hi - lo) / 2.0 for lo, hi in bounds]
        if not all(math.isfinite(r) and r > 1e-6 for r in radii):
            raise ValueError("请绕三个轴充分转动手机，重新采集磁力计样本")
        avg = sum(radii) / 3.0
        return tuple(lo + r for (lo, _), r in zip(bounds, radii)), tuple(avg / r for r in radii)

    def close(self):
        if _untrack(self):
            _Bridge.magStop()

    def disable(self):
        self.close()

    def stop(self):
        self.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def __repr__(self):
        return "<Magnetometer running=%s rate=%dHz>" % (self.running, self._rate)


def magnetometer():
    """创建磁力计对象（需要自己调 start()）。"""
    return Magnetometer()


def magnetometer_available():
    """列出本机磁力计/加速度计及最大采样率；没有磁力计时返回空串。"""
    return str(_Bridge.magAvailable())


# --------------------------------------------------------------------------- #
# USB 串口
# --------------------------------------------------------------------------- #
class Serial:
    """USB 转串口（CH340/CH341/CH343、CP210x、FTDI、PL2303 等）。

    用法：
        ports = ansylab.Serial.list()      # 列出设备
        ser = ansylab.Serial(baud=115200)
        ser.open()                          # 用第 0 个设备
        ser.write(b"hello\\n")
        data = ser.read(256)                # 非阻塞，没有就返回 b""
        ser.close()

    注意：第一次打开会弹系统的 USB 授权框，必须先允许；没授权时 open() 会返回提示。
    """

    # 校验位：0=无 1=奇 2=偶 3=标记 4=空格
    PARITY_NONE = 0
    PARITY_ODD = 1
    PARITY_EVEN = 2
    PARITY_MARK = 3
    PARITY_SPACE = 4

    # 流控：0=无 1=RTS/CTS 2=DSR/DTR 4=XON/XOFF
    FLOW_NONE = 0
    FLOW_RTS_CTS = 1
    FLOW_DSR_DTR = 2
    FLOW_XON_XOFF = 4

    def __init__(self, baud=115200, index=0, data_bits=8, stop_bits=1,
                 parity=PARITY_NONE, flow=FLOW_NONE):
        self.baud = int(baud)
        self.index = int(index)
        self.data_bits = int(data_bits)
        self.stop_bits = int(stop_bits)
        self.parity = int(parity)
        self.flow = int(flow)
        self._opened = False
        # read_line 预读的下一行也必须能由 read / read_until 取回。
        self._pending = bytearray()

    # ---------------------------------------------------------------- 枚举
    @staticmethod
    def list():
        """返回串口设备列表（list[dict]）。"""
        try:
            return json.loads(str(_Bridge.serialList()))
        except Exception:
            return []

    @staticmethod
    def describe():
        """设备列表拼成可读文本。"""
        rows = Serial.list()
        if not rows:
            return "没有找到 USB 串口设备"
        return "\n".join(
            "#%d %s%s" % (i, r.get("name"), "" if r.get("hasPermission") else "（未授权）")
            for i, r in enumerate(rows)
        )

    # ---------------------------------------------------------------- 打开
    def open(self, index=None):
        """打开串口，返回空串表示成功，否则是错误信息。"""
        if index is not None:
            self.index = int(index)
        _check_stop()
        self._pending.clear()
        err = _Bridge.serialOpen(self.index, self.baud, self.data_bits,
                                 self.stop_bits, self.parity, self.flow)
        err = "" if err is None else str(err)
        self._opened = err == ""
        if self._opened:
            _track(self)
            log("[ansylab] 串口已打开 #%d @%d" % (self.index, self.baud))
        else:
            log("[ansylab] 串口打开失败: " + err)
        return err

    def _owns_port(self):
        # Android 只持有一个串口，旧对象不能误操作另一个设备的复位线。
        return (self._opened and _RESOURCES.get(Serial) is self
                and self._generation == int(_Bridge.sessionGen()))

    @property
    def is_open(self):
        return self._owns_port() and bool(_Bridge.serialIsOpen())

    @property
    def name(self):
        """当前打开的串口名，如 "CH34x 1a86:7523"。"""
        return str(json.loads(str(_Bridge.serialStats())).get("name", ""))

    @property
    def available(self):
        """还没读走的字节数。"""
        return len(self._pending) + int(_Bridge.serialAvailable())

    # ---------------------------------------------------------------- 读写
    def write(self, data):
        """写字节串或 str（str 按 UTF-8 编码）。返回写入字节数，失败 -1。"""
        _check_owner(self)
        if isinstance(data, str):
            data = data.encode("utf-8")
        return int(_Bridge.serialWrite(bytes(data), 1000))

    def write_line(self, text, ending="\n"):
        """写一行并追加换行。"""
        return self.write(str(text) + ending)

    def read(self, max_bytes=256):
        """非阻塞读，返回 bytes（可能为空）。"""
        _check_owner(self)
        size = max(0, int(max_bytes))
        if not size:
            return b""
        if not self._pending:
            return bytes(_Bridge.serialRead(size))
        count = min(size, len(self._pending))
        rest = bytes(_Bridge.serialRead(size - count)) if count < size else b""
        prefix = bytes(self._pending[:count])
        del self._pending[:count]
        return prefix + rest

    def read_text(self, max_bytes=256, encoding="utf-8"):
        """非阻塞读并解码；非法字节用 replace 兜住。"""
        return self.read(max_bytes).decode(encoding, errors="replace")

    def read_line(self, timeout_ms=1000, max_bytes=4096):
        """返回到首个换行为止的文本，含换行。超时或达到总字节上限时返回已读部分。"""
        _check_owner(self)
        limit = max(0, int(max_bytes))
        if not limit:
            return ""
        deadline = time.monotonic() + timeout_ms / 1000.0
        offset = 0
        while True:
            _check_stop()
            newline = self._pending.find(b"\n", offset, limit)
            if newline != -1:
                size = newline + 1
                break
            offset = len(self._pending)
            if offset >= limit or time.monotonic() >= deadline:
                size = min(offset, limit)
                break
            chunk = _Bridge.serialRead(min(limit - offset, 4096))
            if len(chunk):
                self._pending.extend(bytes(chunk))
            else:
                time.sleep(0.005)
        line = bytes(self._pending[:size])
        del self._pending[:size]
        return line.decode("utf-8", errors="replace")

    def read_until(self, timeout_ms=1000, max_bytes=4096):
        """一直读到暂时没有新数据（适合收一整包）。"""
        buf = bytearray()
        deadline = time.monotonic() + timeout_ms / 1000.0
        idle = 0
        while time.monotonic() < deadline:
            _check_stop()
            chunk = self.read(max_bytes)
            if chunk:
                buf.extend(chunk)
                idle = 0
            else:
                idle += 1
                if bytes(buf) and idle > 5:
                    break
                time.sleep(0.005)
        return bytes(buf)

    # ---------------------------------------------------------------- 状态
    def stats(self):
        """返回 dict：open/name/rx/tx/pending/error。"""
        try:
            stats = json.loads(str(_Bridge.serialStats()))
            stats["pending"] = int(stats.get("pending", 0)) + len(self._pending)
            return stats
        except Exception:
            return {}

    def flush_input(self):
        """丢掉调用时已缓存的字节。持续来数也不会一直等待队列为空。"""
        _check_owner(self)
        remaining = self.available
        while remaining > 0:
            _check_stop()
            chunk = self.read(min(4096, remaining))
            if not chunk:
                break
            remaining -= len(chunk)

    # ------------------------------------------------------- 控制线 / 流控
    def set_dtr(self, on):
        """设置 DTR 电平（不少开发板用它做复位）。返回空串表示成功。"""
        if not self._owns_port():
            return "串口没打开"
        return str(_Bridge.serialSetDtr(bool(on)))

    def set_rts(self, on):
        """设置 RTS 电平。"""
        if not self._owns_port():
            return "串口没打开"
        return str(_Bridge.serialSetRts(bool(on)))

    @property
    def ctrl_lines(self):
        """(dtr, rts) 当前电平；读不到返回 ()。"""
        if not self._owns_port():
            return ()
        raw = str(_Bridge.serialCtrlLines())
        if not raw:
            return ()
        parts = raw.split(",")
        return tuple(p == "1" for p in parts)

    def _close(self, drain):
        try:
            if _untrack(self):
                if drain:
                    return bytes(self._pending) + bytes(_Bridge.serialCloseAndDrain())
                _Bridge.serialClose()
            return b""
        finally:
            self._pending.clear()
            self._opened = False

    def close_and_drain(self):
        """关闭并返回已入队、尚未读走的数据，包含 read_line 预读的字节。"""
        return self._close(True)

    def close(self):
        self._close(False)

    def __enter__(self):
        self.open()
        return self

    def __exit__(self, *exc):
        self.close()

    def __repr__(self):
        return "<Serial #%d @%d open=%s>" % (self.index, self.baud, self.is_open)


def serial_list():
    """列出 USB 串口设备。"""
    return Serial.list()


# --------------------------------------------------------------------------- #
# YOLO：ONNX Runtime + QNN EP，推理跑在 Hexagon NPU 上
class YOLO:
    """YOLOv8 检测器，推理走设备 NPU（QNN HTP）。

    用法：
        import ansylab
        model = ansylab.YOLO("/data/user/0/<pkg>/files/models/yolov8n.onnx")
        dets = model.detect(frame)          # [[x1,y1,x2,y2,cls,score], ...]

    frame 是 OpenCV 习惯的 BGR ndarray，返回坐标已映射回原图。
    """

    _compact_output = False

    def __init__(self, model_path, conf=0.25, iou=0.45, imgsz=None, names=None,
                 use_npu=True):
        self.model_path = str(model_path)
        self.conf = float(conf)
        self.iou = float(iou)
        self.use_npu = bool(use_npu)

        _check_stop()
        err = _Bridge.yoloInit(self.model_path, self.use_npu)
        if err:
            raise RuntimeError("YOLO 初始化失败: %s" % err)
        _track(self)
        print("[yolo] %s" % _Bridge.yoloInfo())

        # 类名、类别数、输入尺寸都以模型 metadata 为准，代码里不内置类别表
        self.names = list(names) if names else self._names_from_model()
        self._nc = len(self.names) or int(_Bridge.yoloClasses()) or 1
        if not self.names:
            self.names = ["class_%d" % i for i in range(self._nc)]
        self.imgsz = int(imgsz) if imgsz else (int(_Bridge.yoloImgsz()) or 640)

        self._input = None      # 复用的 float32 CHW 缓冲（旧路径）
        self._canvas = None     # letterbox 画布
        self.last_timing = (0.0, 0.0, 0.0)   # (预处理, 推理, 后处理) ms

        # native 输入缓冲：分配一次，之后每帧只写不搬
        self._in_count = 1 * 3 * self.imgsz * self.imgsz
        self._in_ptr = int(_Native.allocInput(self._in_count))
        self._in_view = None
        if self._in_ptr:
            raw = (ctypes.c_float * self._in_count).from_address(self._in_ptr)
            self._in_view = np.frombuffer(raw, dtype=np.float32).reshape(
                (1, 3, self.imgsz, self.imgsz))
            self._compact_output = True

    @staticmethod
    def _names_from_model():
        """从模型 metadata 读类名；模型没写就返回空列表。"""
        try:
            raw = str(_Bridge.yoloNames())
            if not raw or raw == "[]":
                return []
            return [str(x) for x in json.loads(raw)]
        except Exception:
            return []

    def _preprocess(self, img):
        """旧路径：结果放在 Python 侧数组里，调用时要 tobytes() 传给 Kotlin。"""
        h, w = img.shape[:2]
        s = self.imgsz
        scale = min(s / w, s / h)
        nw, nh = int(round(w * scale)), int(round(h * scale))

        if self._canvas is None or self._canvas.shape[0] != s:
            self._canvas = np.full((s, s, 3), 114, dtype=np.uint8)

        resized = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_LINEAR)
        dx, dy = (s - nw) // 2, (s - nh) // 2
        self._canvas[:] = 114
        self._canvas[dy:dy + nh, dx:dx + nw] = resized

        rgb = cv2.cvtColor(self._canvas, cv2.COLOR_BGR2RGB)
        chw = np.ascontiguousarray(rgb.transpose(2, 0, 1), dtype=np.float32) / 255.0

        if self._input is None:
            self._input = np.empty((1, 3, s, s), dtype=np.float32)
        self._input[0] = chw
        return self._input, scale, dx, dy

    def _preprocess_native(self, img):
        """新路径：预处理结果直接写进 native 缓冲，省掉 tobytes() 和跨语言拷贝。

        复用 letterbox 画布，直接将 BGR→RGB、/255、HWC→CHW 写入输入视图。
        """
        h, w = img.shape[:2]
        s = self.imgsz
        scale = min(s / w, s / h)
        nw, nh = int(round(w * scale)), int(round(h * scale))

        if self._canvas is None or self._canvas.shape[0] != s:
            self._canvas = np.full((s, s, 3), 114, dtype=np.uint8)

        dx, dy = (s - nw) // 2, (s - nh) // 2
        self._canvas[:] = 114
        target = self._canvas[dy:dy + nh, dx:dx + nw]
        if (w, h) == (nw, nh):
            target[:] = img
        else:
            cv2.resize(img, (nw, nh), dst=target, interpolation=cv2.INTER_LINEAR)

        # 等价于 blobFromImage（BGR→RGB、/255、HWC→CHW），
        # 但直接写进预分配的 native 缓冲，不再每帧分配 4.9 MB
        rgb = self._canvas[:, :, ::-1]              # 视图，BGR -> RGB
        np.divide(rgb.transpose(2, 0, 1), 255.0,
                  out=self._in_view[0], dtype=np.float32)
        return scale, dx, dy

    def _postprocess(self, raw, scale, dx, dy, orig_w, orig_h, conf=None, iou=None):
        threshold = self.conf if conf is None else float(conf)
        overlap = self.iou if iou is None else float(iou)
        out = np.frombuffer(raw, dtype=np.float32)
        nc = self._nc
        if nc <= 0 or out.size % (4 + nc) != 0:
            raise RuntimeError(
                "输出维度不匹配：size=%d，类别数=%d（应为 (1, 4+nc, N)）" % (out.size, nc))
        out = out.reshape(1, 4 + nc, -1)[0]                    # (4+nc, N)
        out = out.transpose(1, 0)                              # (N, 4+nc)

        scores_all = out[:, 4:]
        cls = np.argmax(scores_all, axis=1)
        scores = scores_all[np.arange(scores_all.shape[0]), cls]
        keep = scores >= threshold
        if not np.any(keep):
            return []

        return self._decode_boxes(out[keep, :4], cls[keep], scores[keep],
                                  scale, dx, dy, orig_w, orig_h, overlap)

    @staticmethod
    def _decode_boxes(boxes, cls, scores, scale, dx, dy, orig_w, orig_h, overlap):
        """完整张量和紧凑候选共用同一套坐标还原、裁剪、分类 NMS。"""
        # cx,cy,w,h -> x1,y1,x2,y2（letterbox 坐标）
        cx, cy, bw, bh = boxes[:, 0], boxes[:, 1], boxes[:, 2], boxes[:, 3]
        x1 = cx - bw / 2
        y1 = cy - bh / 2
        x2 = cx + bw / 2
        y2 = cy + bh / 2

        # 去掉 padding 并映射回原图
        x1 = np.clip((x1 - dx) / scale, 0, orig_w)
        y1 = np.clip((y1 - dy) / scale, 0, orig_h)
        x2 = np.clip((x2 - dx) / scale, 0, orig_w)
        y2 = np.clip((y2 - dy) / scale, 0, orig_h)

        # 统一约定：(x1, y1, x2, y2, cls, score)；NMS 与调用方都用这个顺序
        dets = np.stack([x1, y1, x2, y2, cls.astype(np.float32), scores], axis=1)
        return _nms(dets, overlap)

    def detect(self, img, conf=None, iou=None):
        if img is None:
            return []
        _check_stop()
        _check_owner(self)
        # 单次阈值只用于本次后处理，默认配置不随调用改变。
        orig_h, orig_w = img.shape[:2]
        t0 = time.monotonic()
        candidates = None
        if self._in_view is not None:
            # 快路径：预处理直接写进 native 缓冲，只传一次指针
            scale, dx, dy = self._preprocess_native(img)
            t1 = time.monotonic()
            if self._compact_output:
                # 静态 YOLO 输出在 native 端按类别取最大值，只传过阈值的行。
                threshold = self.conf if conf is None else float(conf)
                candidates = _Bridge.yoloCandidates(threshold, self._nc)
                if candidates is None:
                    self._compact_output = False
            raw = _Bridge.yoloRunNative() if candidates is None else candidates
        else:
            tensor, scale, dx, dy = self._preprocess(img)
            t1 = time.monotonic()
            raw = _Bridge.yoloRun(tensor.tobytes())
        t2 = time.monotonic()
        if raw is None:
            raise RuntimeError("YOLO 推理失败：后端未返回结果，请检查模型输入与运行日志")
        if candidates is None:
            dets = self._postprocess(raw, scale, dx, dy, orig_w, orig_h, conf=conf, iou=iou)
        elif len(candidates) == 0:
            dets = []
        else:
            if len(candidates) % 24:
                raise RuntimeError("YOLO 候选数据长度异常")
            rows = np.frombuffer(candidates, dtype=np.float32).reshape(-1, 6)
            dets = self._decode_boxes(rows[:, :4], rows[:, 4], rows[:, 5],
                                      scale, dx, dy, orig_w, orig_h,
                                      self.iou if iou is None else float(iou))
        t3 = time.monotonic()
        self.last_timing = ((t1 - t0) * 1000.0, (t2 - t1) * 1000.0, (t3 - t2) * 1000.0)
        return dets

    def benchmark_npu(self, frames=100, warmup=5, progress=None):
        """用全零输入计时 QNN/HTP 同步推理，不含拍摄、预处理、后处理与绘制。

        progress(已测帧数, 总帧数) 返回 False 可提前取消，此时返回 None。
        """
        _check_stop()
        _check_owner(self)
        if not self.use_npu or "ep=QNN/HTP" not in self.info:
            raise RuntimeError("当前未使用 QNN/HTP，无法进行纯 NPU 测速")
        frames, warmup = int(frames), int(warmup)
        if frames < 1 or warmup < 0:
            raise ValueError("测速帧数须大于零，预热帧数不能小于零")
        samples = []
        try:
            for n in range(-warmup, frames):
                if progress is not None and progress(len(samples), frames) is False:
                    return None
                _check_stop()
                _check_owner(self)
                ns = int(_Bridge.yoloBenchmarkNanos())
                if ns <= 0:
                    raise RuntimeError("NPU 测速未返回有效耗时")
                if n >= 0:
                    samples.append(ns / 1_000_000.0)
        finally:
            # 切换脚本后由旧会话的 close 释放张量，不能动新会话。
            if (_RESOURCES.get(type(self)) is self
                    and self._generation == int(_Bridge.sessionGen())):
                _Bridge.yoloEndBenchmark()
        samples.sort()
        mean = sum(samples) / frames
        median = (samples[(frames - 1) // 2] + samples[frames // 2]) / 2
        return dict(frames=frames, warmup=warmup, fps=1000.0 / mean,
                    mean_ms=mean, p50_ms=median, p95_ms=samples[math.ceil(frames * 0.95) - 1])

    @property
    def info(self):
        """一行会话信息：`ep=QNN/HTP arch=V75 cfg=auto init=2200ms ...`。

        `ep` 是 CPU 就说明这次没用上 NPU（脚本能跑，但慢一个数量级）。
        """
        try:
            return str(_Bridge.yoloInfo())
        except Exception:
            return ""

    def close(self):
        if _untrack(self):
            _Bridge.yoloClose()


def _nms(dets, iou_thres):
    """按类 NMS。dets: (N,6) = x1,y1,x2,y2,cls,score（与返回值同序）。"""
    if len(dets) == 0:
        return []
    out = []
    for c in np.unique(dets[:, 4]):
        group = dets[dets[:, 4] == c]
        order = group[:, 5].argsort()[::-1]
        group = group[order]
        keep = []
        while len(group) > 0:
            keep.append(group[0])
            if len(group) == 1:
                break
            rest = group[1:]
            xx1 = np.maximum(group[0, 0], rest[:, 0])
            yy1 = np.maximum(group[0, 1], rest[:, 1])
            xx2 = np.minimum(group[0, 2], rest[:, 2])
            yy2 = np.minimum(group[0, 3], rest[:, 3])
            inter = np.maximum(0.0, xx2 - xx1) * np.maximum(0.0, yy2 - yy1)
            area0 = (group[0, 2] - group[0, 0]) * (group[0, 3] - group[0, 1])
            arear = (rest[:, 2] - rest[:, 0]) * (rest[:, 3] - rest[:, 1])
            iou = inter / np.maximum(1e-6, area0 + arear - inter)
            group = rest[iou <= iou_thres]
        out.extend(keep)
    # 原样返回，保持 (x1, y1, x2, y2, cls, score)
    return [[float(b[0]), float(b[1]), float(b[2]), float(b[3]),
             int(b[4]), float(b[5])] for b in out]
