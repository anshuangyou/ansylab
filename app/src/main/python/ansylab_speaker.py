"""本地媒体与提示音。通过 ansylab.Speaker 使用，脚本结束时由运行时关闭。"""

import math
import operator
import os
import threading
import time

from java import jclass
import ansylab as _app

_Output = jclass("com.ansylab.vision.SpeakerOutput")
_lock = threading.RLock()


def _volume(value):
    value = float(value)
    if not 0.0 <= value <= 1.0:
        raise ValueError("音量必须在 0 到 1 之间")
    return value


class Speaker:
    """脚本单通道播放器。默认异步，调用 play 或 beep 会替换上一段声音。

    with ansylab.Speaker(volume=0.4) as speaker:
        speaker.beep(880, 150, wait=True)
        speaker.play("sounds/ok.wav", wait=True)
    """

    def __init__(self, volume=0.5):
        self._volume = _volume(volume)
        self._playback = None
        with _lock:
            _app._check_stop()
            self._root = getattr(_app, "_script_dir", None) or os.getcwd()
            self._output = _Output.open(_app._bound_generation(), self._volume)
            _app._track(self)

    def _check(self):
        _app._check_stop()
        _app._check_owner(self)

    @property
    def volume(self):
        """当前通道的播放音量，范围 0 至 1，不修改手机系统音量。"""
        return self._volume

    @volume.setter
    def volume(self, value):
        value = _volume(value)
        with _lock:
            self._check()
            self._output.setVolume(value)
            self._volume = value

    def play(self, path, *, loop=False, wait=False):
        """播放本地文件。相对路径以入口脚本所在目录为准。"""
        self._check()
        path = os.path.abspath(os.path.join(self._root, os.fsdecode(path)))
        if not os.path.isfile(path):
            raise FileNotFoundError("找不到音频文件 " + path)
        with _lock:
            self._check()
            request = self._output.play(path, bool(loop))
            self._playback = request
        return self._wait(request, None) if wait else True

    def beep(self, frequency=880, duration_ms=150, *, wait=False):
        """播放 20 至 20000 Hz 的正弦提示音，时长 1 至 10000 整数毫秒。"""
        frequency = float(frequency)
        duration_ms = operator.index(duration_ms)
        if not 20 <= frequency <= 20000 or not 1 <= duration_ms <= 10000:
            raise ValueError("频率须在 20 至 20000 Hz 之间，时长须在 1 至 10000 ms 之间")
        with _lock:
            self._check()
            request = self._output.beep(frequency, duration_ms)
            self._playback = request
        return self._wait(request, None) if wait else True

    def is_playing(self):
        """正在准备或播放时返回 True。"""
        self._check()
        request = self._playback
        return bool(request is not None and request.pending())

    @property
    def last_error(self):
        """最近一次播放的错误说明。无错误时为空字符串。"""
        request = self._playback
        return str(request.error()) if request is not None else ""

    def wait(self, timeout=None):
        """等待当前片段。超时、停止或被替换返回 False，播放失败抛 RuntimeError。"""
        self._check()
        if timeout is not None:
            timeout = float(timeout)
            if not math.isfinite(timeout) or timeout < 0:
                raise ValueError("timeout 必须是非负秒数或 None")
        return self._wait(self._playback, timeout)

    @staticmethod
    def _wait(request, timeout):
        if request is None:
            return True
        end = None if timeout is None else time.monotonic() + timeout
        while request.pending():
            if end is not None and time.monotonic() >= end:
                return False
            _app.sleep(0.01)
        _app._check_stop()
        error = request.error()
        if error:
            raise RuntimeError("播放失败 " + str(error))
        return bool(request.completed())

    def stop(self):
        """停止当前片段，保留播放器以便再次播放。"""
        with _lock:
            self._check()
            self._output.stop()

    def close(self):
        """停止并释放本实例。可重复调用，旧实例不会关闭后续播放器。"""
        with _lock:
            if _app._untrack(self):
                self._output.close()

    release = close

    def __enter__(self):
        self._check()
        return self

    def __exit__(self, *exc):
        self.close()
