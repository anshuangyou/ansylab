# 扬声器 API

`ansylab.Speaker` 在手机端播放本地音频或生成短提示音，使用 Android 当前的媒体输出。接入耳机或蓝牙音箱时，声音可能从这些设备播放。网页端只负责触发控件，音频留在手机端。系统媒体音量及输出设备保持原设置。

## 最小示例

把下列代码保存为 `main.py`，运行后会播放一声 150 毫秒的提示音。脚本退出会释放播放器，因此短脚本请传 `wait=True`。

```python
import ansylab

with ansylab.Speaker(volume=0.3) as speaker:
    speaker.beep(880, 150, wait=True)
```

## 随项目导入音频

将 `main.py` 和 `sounds/ok.wav` 一起打包为 ZIP，或导入整个程序目录。相对路径从入口脚本所在目录解析。也可传入应用能读取的本地绝对路径。音频编码须受手机系统支持，不接受网址。

```python
import ansylab as lab

with lab.Speaker(volume=0.4) as speaker:
    lab.PushButton("提示音", parent=lab.root).clicked.connect(
        lambda: speaker.beep(660, 180))
    lab.PushButton("循环播放", parent=lab.root).clicked.connect(
        lambda: speaker.play("sounds/ok.wav", loop=True))
    lab.PushButton("停止", parent=lab.root).clicked.connect(speaker.stop)
    lab.exec_()
```

按钮回调采用默认的异步播放。切换声音时，新的片段会中断正在播放或准备的片段。建议复用同一个播放器。创建新的 `Speaker` 会关闭旧实例，旧实例的 `close()` 不会影响新实例。

## 接口

| 用法 | 行为 |
| --- | --- |
| `s = ansylab.Speaker(volume=0.5)` | 创建单通道播放器。音量范围为 0 到 1。 |
| `s.volume = 0.25` | 只调节本播放器的音量。可用 `s.volume` 读取。 |
| `s.beep(frequency=880, duration_ms=150, wait=False)` | 频率为 20 至 20000 Hz，时长为 1 至 10000 整数毫秒。 |
| `s.play(path, loop=False, wait=False)` | 播放本地音频。循环播放建议搭配异步模式和停止按钮。 |
| `s.is_playing()` | 正在准备或播放时返回 `True`。 |
| `s.wait(timeout=None)` | 等待调用时的片段，超时单位为秒。正常结束或尚无片段返回 `True`。停止、替换或超时返回 `False`。超时后仍可继续播放。 |
| `s.last_error` | 最近一次片段的播放错误说明。无错误时为空字符串。 |
| `s.stop()` | 停止，可再次播放。 |
| `s.close()` 或 `s.release()` | 停止并释放，可重复调用。支持 `with`。 |

`play` 和 `beep` 的可选参数 `wait`、`loop` 需按名称传入，其中 `loop` 仅用于 `play`。默认返回 `True` 表示请求已提交。传 `wait=True` 时，返回值与 `wait()` 一致。

找不到本地文件时，`play()` 立即抛出 `FileNotFoundError`。文件损坏或解码失败时，等待中的调用会抛出 `RuntimeError`。异步调用可在播放结束后读取 `last_error`。如果听不到声音，先检查媒体音量和耳机连接，再确认脚本未提前结束。
