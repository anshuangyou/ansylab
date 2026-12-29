"""麦克风录音。通过 ansylab.Microphone 使用，脚本结束时由运行时关闭。"""

import math
import operator
import threading

import numpy as np
from java import jclass

import ansylab as _app

_Input = jclass("com.ansylab.vision.MicrophoneInput")
_lock = threading.RLock()
_PERMISSION_TIMEOUT_MS = 60000
_SOURCES = (
    "mic",
    "default",
    "voice_recognition",
    "voice_communication",
    "unprocessed",
)


def _sample_rate(value):
    value = operator.index(value)
    if not 8000 <= value <= 48000:
        raise ValueError("采样率须在 8000 至 48000 Hz 之间")
    return value


def _channels(value):
    value = operator.index(value)
    if value not in (1, 2):
        raise ValueError("声道数只支持 1 或 2")
    return value


def _source(value):
    value = str(value).strip().lower()
    if value not in _SOURCES:
        raise ValueError("source 应为 " + "、".join(_SOURCES) + " 之一")
    return value


class Microphone:
    """单通道麦克风录音，输出 16 位有符号 PCM。

    创建时申请录音权限并自动开始采集。read() 返回 int16 numpy 数组：
    单声道是一维 (帧数,)，双声道是二维 (帧数, 2)。

    with ansylab.Microphone(sample_rate=16000, channels=1) as mic:
        data = mic.read(1600)        # 最多 100 ms，超时返回已有部分
        mic.stop()
        mic.start()
    """

    @staticmethod
    def available():
        """本机是否存在麦克风硬件（不触发权限申请）。"""
        return bool(_app._Bridge.microphoneAvailable())

    def __init__(self, sample_rate=16000, channels=1, source="mic"):
        self._sample_rate = _sample_rate(sample_rate)
        self._channels = _channels(channels)
        self._source = _source(source)
        self._output = None
        self._running = False
        self._closed = False
        with _lock:
            _app._check_stop()
            if not bool(_app._Bridge.microphoneAvailable()):
                raise RuntimeError("本机没有可用的麦克风")
            status = str(_app._Bridge.ensureRecordPermission(_PERMISSION_TIMEOUT_MS))
            if status == "cancelled":
                _app._check_stop()
                raise PermissionError("麦克风权限申请已取消")
            if status == "timeout":
                raise TimeoutError("等待麦克风权限超时，请在系统弹窗中允许录音权限")
            if status == "unavailable":
                raise RuntimeError("当前页面不可用，无法申请麦克风权限")
            if status != "granted":
                raise PermissionError("未授予麦克风权限（RECORD_AUDIO），请在系统设置中允许后重试")
            _app._check_stop()
            self._output = _Input.open(
                _app._bound_generation(), self._sample_rate, self._channels, self._source
            )
            _app._track(self)
            error = str(self._output.start())
            if error:
                _app._untrack(self)
                self._output.close()
                self._closed = True
                raise RuntimeError("打开麦克风失败：" + error)
            self._running = True

    def _check(self):
        _app._check_stop()
        if self._closed:
            raise RuntimeError("麦克风已关闭")
        _app._check_owner(self)

    @property
    def sample_rate(self):
        """采样率，单位 Hz。"""
        return self._sample_rate

    @property
    def channels(self):
        """声道数，1 或 2。"""
        return self._channels

    @property
    def sample_width(self):
        """每个采样的字节数，固定为 2（int16）。"""
        return 2

    @property
    def source(self):
        """音频源名称。"""
        return self._source

    def is_recording(self):
        """正在采集时返回 True。"""
        self._check()
        return bool(self._output.isRecording())

    def start(self):
        """开始或恢复采集，清空暂停前残留的缓冲。"""
        with _lock:
            self._check()
            # Kotlin 侧已在采集时会直接返回空串，因此这里总是调用，
            # 采集异常中断（如设备被占用）后也能通过 start() 恢复。
            error = str(self._output.start())
            if error:
                raise RuntimeError("打开麦克风失败：" + error)
            self._running = True
        return self

    def stop(self):
        """暂停采集并丢弃未读缓冲，可再次 start()。"""
        with _lock:
            self._check()
            if self._running:
                self._output.stop()
                self._running = False
        return self

    def read(self, frames=None, timeout_ms=2000):
        """读取最多 frames 帧 PCM，返回 int16 numpy 数组。

        frames 默认是 100 ms 的采样帧数。timeout_ms 为最多等待的毫秒数，
        0 表示不等待、立即返回缓冲中已有的数据。超时返回已经收到的部分；
        仍未收到数据时返回长度为 0 的数组。
        """
        self._check()
        if not self._running:
            raise RuntimeError("麦克风未在录音，请先 start()")
        if frames is None:
            frames = max(1, self._sample_rate // 10)
        else:
            frames = operator.index(frames)
        limit = self._sample_rate * 10
        if not 1 <= frames <= limit:
            raise ValueError("frames 须为 1 至 %d 的整数" % limit)
        timeout_ms = float(timeout_ms)
        if not math.isfinite(timeout_ms) or timeout_ms < 0 or timeout_ms > 3600000:
            raise ValueError("timeout_ms 须在 0 至 3600000 之间")
        raw = bytes(self._output.read(frames, int(timeout_ms)))
        self._check()
        error = str(self._output.error())
        if error:
            raise RuntimeError("录音失败：" + error)
        frame_bytes = self._channels * 2
        raw = raw[:len(raw) - len(raw) % frame_bytes]
        samples = np.frombuffer(bytearray(raw), dtype="<i2")
        if self._channels > 1:
            samples = samples.reshape(-1, self._channels)
        return samples

    def dropped_frames(self):
        """因读取不及时而丢弃的旧帧数。"""
        self._check()
        return int(self._output.droppedFrames())

    @property
    def last_error(self):
        """最近一次采集的错误说明。无错误时为空字符串。"""
        if self._closed or self._output is None:
            return ""
        return str(self._output.error())

    def close(self):
        """停止并释放麦克风。可重复调用，旧实例不会关闭后续麦克风。"""
        with _lock:
            if _app._untrack(self):
                self._closed = True
                self._running = False
                self._output.close()

    release = close

    def __enter__(self):
        self._check()
        return self

    def __exit__(self, *exc):
        self.close()
        return False
