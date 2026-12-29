# 麦克风 API

`ansylab.Microphone` 在手机端采集 16 位有符号 PCM 音频（int16，小端），支持 8000–48000 Hz、单声道 / 双声道和多种音频源。首次创建对象时才会弹出系统录音权限对话框；脚本结束、切换程序或按返回键时自动停止采集并释放麦克风。

## 最小示例

创建对象后自动开始采集。`read()` 返回 int16 numpy 数组：单声道是一维 `(帧数,)`，双声道是二维 `(帧数, 2)`。

```python
import ansylab

with ansylab.Microphone(sample_rate=16000, channels=1) as mic:
    for _ in range(5):
        data = mic.read(1600, timeout_ms=1000)    # 最多读 100 ms
        print(data.shape, data.dtype)
```

## 权限与录制循环

权限只在首次使用麦克风时申请；拒绝后创建对象抛出 `PermissionError`。在界面按钮回调或循环里创建即可：

```python
import ansylab

mic = None

def toggle_record():
    global mic
    if mic is None:
        try:
            mic = ansylab.Microphone(sample_rate=16000, source="mic")
        except PermissionError as exc:
            ansylab.log("未授予录音权限: %s" % exc)
            return
        ansylab.log("开始录音")
    else:
        mic.close()
        mic = None
        ansylab.log("已停止录音")

ansylab.PushButton("开始 / 停止录音", parent=ansylab.root).clicked.connect(toggle_record)

while ansylab.running():
    if mic is not None:
        data = mic.read(1600, timeout_ms=200)
        if len(data):
            # 这里可以处理 int16 采样，例如送入 numpy / scipy 或写入 WAV
            pass
    ansylab.sleep(0.02)
```

保存 WAV、实时时域与 FFT 频谱显示可参考内置 [`audio` 示例](../app/src/main/assets/demo/audio/main.py)。

## 接口

| 用法 | 行为 |
| --- | --- |
| `ansylab.Microphone(sample_rate=16000, channels=1, source="mic")` | 申请录音权限、打开并自动开始采集。采样率 8000–48000 Hz，声道数 1 或 2；`source` 可选 `mic`、`default`、`voice_recognition`、`voice_communication`、`unprocessed`。 |
| `ansylab.Microphone.available()` | 本机是否有麦克风硬件，不申请权限。 |
| `mic.read(frames=None, timeout_ms=2000)` | 读取最多 `frames` 帧 PCM，返回 int16 numpy 数组。`frames` 默认是 100 ms 的帧数；`timeout_ms=0` 立即返回缓冲中已有数据。超时返回已收到的部分，无数据返回空数组。 |
| `mic.start()` | 开始或恢复采集，清空暂停前的残留缓冲。 |
| `mic.stop()` | 暂停采集并丢弃未读缓冲，可再次 `start()`。 |
| `mic.is_recording()` | 正在采集时返回 `True`。 |
| `mic.sample_rate` / `mic.channels` / `mic.sample_width` / `mic.source` | 当前配置，`sample_width` 固定为 2。 |
| `mic.dropped_frames()` | 因读取不及时被覆盖的旧帧数。内部环形缓冲为 2 秒。 |
| `mic.last_error` | 最近一次采集的错误说明，无错误为空字符串。 |
| `mic.close()` 或 `mic.release()` | 停止并释放，可重复调用。支持 `with`。 |

`frames` 须为 1 至采样率 × 10 的整数帧数；`timeout_ms` 须在 0 至 3600000 之间。

## 注意

- 权限只在首次创建麦克风时申请；拒绝抛出 `PermissionError`，等待权限弹窗超过 60 秒抛出 `TimeoutError`，没有可用麦克风抛出 `RuntimeError`。
- 同一时刻保留一个麦克风实例：创建新实例会释放旧实例，旧对象再调用会抛出 `RuntimeError`。
- `stop()` 后再 `read()` 会抛出 `RuntimeError`，需要先 `start()`。采集异常中断后也可以调用 `start()` 重新打开。
- 双声道数据按帧交错，`read()` 返回形如 `(n, 2)` 的数组；单声道返回 `(n,)`。
- 停止、切页或脚本退出时，阻塞中的 `read()` 会被唤醒并释放麦克风，不需要手动轮询停止标志。
