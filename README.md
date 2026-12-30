# AnsyLab

**[下载最新版 APK](https://github.com/anshuangyou/ansylab/releases/latest)** · Android 11 及以上 · arm64-v8a

[导入与示例](#12-功能介绍) · [运行截图](#13-运行截图) · [Python 环境](#2-python环境) · [YOLO 模型](#3-yolo模型) · [硬件 API](#4-硬件api) · [GUI API](#5-gui-api) · [源码构建](#6-源码构建) · [Lint 警告](#61-android-lint-警告)

安装后可直接打开 [内置示例](app/src/main/assets/demo)。`widget` 演示控件，`imu` 查看传感器，`serial` 连接 USB 串口，`yolo` 运行目标检测，`audio` 录音回放并实时显示时域波形与 FFT 频谱，`bluetooth` 扫描并收发经典蓝牙 / BLE 设备。

## 1. 项目介绍
### 1.1 项目简介

AnsyLab 是一个在 Android 上运行 Python 程序的端侧开发平台。它把手机的相机、屏幕、界面控件、传感器、USB 串口、扬声器、麦克风、蓝牙和骁龙 NPU 统一封装成 `ansylab` Python API，开发者只用 Python 编写业务逻辑与页面，把脚本以文件夹或压缩包的形式导入应用即可运行，不需要搭建 Android 工程，也不用重新编译 APK。

应用内置 CPython 3.10 以及 numpy、OpenCV、SciPy、Pillow 等常用库，适合机器视觉、端侧目标检测、传感器采集、硬件控制与交互式工具的快速开发：

- **脚本即程序**：一个程序就是一个包含 `main.py` 的目录或 zip，支持导入、覆盖更新、拖拽排序和卸载，修改脚本后重新导入即可生效。
- **端侧硬件能力**：多镜头相机与多档位采集、零拷贝读帧，姿态传感器与磁力计，USB 转串口，本地音频与提示音播放，麦克风 PCM 录音，经典蓝牙串口与 BLE GATT 通信。
- **用 Python 搭界面**：提供多种布局、容器以及按钮、滑块、旋钮、仪表、趋势线、表格、折线图、视频画面、摇杆等控件，支持信号槽与事件循环。
- **网页镜像**：同一套页面会同步渲染到浏览器，同一局域网内可查看实时画面并远程操作控件，也支持截图与录制。
- **端侧 AI**：`ansylab.YOLO` 基于 ONNX Runtime 的 QNN EP 调用骁龙 Hexagon NPU 运行 YOLO 模型，失败时自动回退 CPU，并附带模型转换、校验与量化工具。
- **示例与配套工具**：内置 `yolo`、`imu`、`audio`、`serial`、`bluetooth`、`widget` 六个示例程序，以及模型转换、数据集转换等脚本。

**NPU 支持说明与实测机型**

NPU 推理以骁龙 888 及以上平台为目标，但目前只在以下机型上实测过，其他机型是否可用需以实际运行结果为准：

| 机型 | 骁龙平台 | Hexagon |
|---|---|---|
| realme RMX2202 | 888（SM8350） | V68 |
| OnePlus 11 | 8 Gen 2（SM8550） | V73 |
| nubia NX769J | 8 Gen 3（SM8650） | V75 |
| vivo V2408A | 8 Elite（SM8750） | V79 |

在脚本中打印 `model.info`，`ep=QNN/HTP` 表示 NPU 已启用，`ep=CPU` 表示当前使用 CPU。

运行环境为 Android 11 及以上、arm64-v8a 设备。

### 1.2 功能介绍

#### 1.2.1 在 Android 上用 Python 写程序与页面

AnsyLab 把 Android 侧的相机、界面、传感器等能力封装成 Python API，业务逻辑只需要写 Python。程序以文件夹或 zip 压缩包的形式导入应用即可运行，不需要 Android Studio，也不用重新编译 APK。

**程序包结构**

导入后的程序存放在 `files/ansylab/apps/<程序名>/`，源目录或压缩包内容如下：

```
myapp/
├─ main.py        # 推荐的入口脚本名
├─ icon.png       # 主页图标（可选）
├─ helper.py      # 自定义 Python 模块（可选）
└─ yolov8n.onnx   # 模型等资源文件（可选）
```

| 规则 | 说明 |
|---|---|
| 程序名 | 默认取目录名或压缩包名。ZIP 中所有文件共用一个顶层目录时会自动去掉这一层 |
| 入口 | 项目根目录至少放一个 UTF-8 编码的 `.py` 文件，可带 BOM。优先运行 `main.py`，否则按文件名忽略大小写排序，取第一个脚本 |
| 文件夹导入 | 保留子目录中的 Python 包、ONNX 模型与 `.onnx.data`、常用配置、图片及音频。跳过 `.git`、`.venv`、`__pycache__`、`__MACOSX`。[完整扩展名列表](app/src/main/java/com/ansylab/vision/ProjectFolder.kt)以外的资源请用 ZIP 导入 |
| 覆盖更新 | 已有的 `settings.json` 和 `commands.json` 优先保留。需要一套独立配置时选择另存副本 |
| 导入校验 | 仅编译入口脚本检查语法，不执行脚本里的设备操作；同名程序可选择覆盖更新或另存副本 |
| 程序管理 | 首页通过「导入项目压缩包 / 导入文件夹」添加程序，长按进入选择模式可卸载，也可拖拽调整顺序 |

**用 Python 创建页面**

界面是一棵以 `ansylab.root` 为根的布局树：布局负责排列，控件通过 `addWidget()` / `addLayout()` 挂入即可显示；支持信号槽和事件循环，页面随脚本逻辑实时更新。

```python
import ansylab
from ansylab import VBoxLayout, HBoxLayout, Label, Slider, PushButton, Horizontal

page = VBoxLayout(spacing=10)
page.addWidget(Label("电机转速"))

row = HBoxLayout()
speed = Slider(Horizontal, minimum=0, maximum=100, value=30)
value = Label("30 %")
speed.valueChanged.connect(lambda v: value.setText(f"{v:.0f} %"))
row.addWidget(speed, 1)
row.addWidget(value)
page.addLayout(row)

reset = PushButton("复位")
reset.clicked.connect(lambda: speed.setValue(30))
page.addWidget(reset)
ansylab.root.addLayout(page)
ansylab.exec_()
```

提供的界面能力：

- 布局：`VBoxLayout`、`HBoxLayout`、`GridLayout`、`FormLayout`、`StackedLayout`
- 容器：`Widget`、`GroupBox`、`ScrollArea`、`TabWidget`、`StackedWidget`、`Splitter`
- 控件：`Label`、`Header`、`Divider`、`PushButton`、`CheckBox`、`RadioButton`、`Switch`、`Slider`、`SpinBox`、`DoubleSpinBox`、`ComboBox`、`ListWidget`、`TableWidget`、`LineEdit`、`TextEdit`、`TextBrowser`、`Dial`、`LCDNumber`、`Gauge`、`Sparkline`、`ProgressBar`、`Plot`、`ImageWidget`、`VideoWidget`、`Joystick`、`Pixmap`

**网页镜像与局域网远程控制**

页面自带网页镜像：同一棵布局树会同步渲染到浏览器，手机端与网页端的控件状态、视频画面保持同步。在「设置 → 网页控制」中开启后（或脚本调用 `ansylab.web()`），同一局域网内的电脑、平板用浏览器打开应用显示的地址 `http://<手机IP>:8080` 并输入访问密码，即可实时查看画面、点击按钮、切换控件、拖动摇杆，无需修改脚本；网页端还支持画面截图与录制。服务只监听本机网卡，仅限可信局域网访问。

#### 1.2.2 传感器与外设 Python API

相机、姿态传感器、磁力计、USB 串口、扬声器、麦克风和蓝牙都封装为 `ansylab` 模块中的 Python 对象，与界面控件一样直接 `import` 使用：

| 硬件 | Python 入口 | 主要能力 |
|---|---|---|
| 相机 | `ansylab.Camera` | 枚举镜头与分辨率 / 帧率档位，分析、预览、高速三种采集模式，RGBA 零拷贝视图、BGR 缓冲复用，闪光灯与对焦控制 |
| 姿态传感器 | `ansylab.imu()` | 加速度、陀螺仪、重力、线性加速度、旋转矢量、四元数与欧拉角，采样率可调 |
| 磁力计 | `ansylab.Magnetometer` | 三轴磁场、磁场总强度、倾斜补偿磁航向与磁倾角，支持硬铁 / 软铁校准 |
| USB 串口 | `ansylab.Serial` | 枚举 CH340 / CP210x / FTDI / PL2303 等 USB 转串口设备，文本 / HEX 收发、按行读取、DTR / RTS 控制 |
| 扬声器 | `ansylab.Speaker` | 播放正弦提示音与本地音频，支持循环、异步播放和独立音量 |
| 麦克风 | `ansylab.Microphone` | 采集 16 位 PCM 音频，采样率、声道数和音频源可调，支持带超时读取与丢帧统计 |
| 蓝牙 | `ansylab.Bluetooth`、`BluetoothSerial`、`Ble`、`BleUart` | 扫描与配对、经典蓝牙 SPP 串口、BLE GATT 读写通知、NUS / FFE0 BLE 串口封装 |

- 打开前可用 `imu_available()`、`magnetometer_available()`、`Camera.list()`、`Serial.list()`、`Microphone.available()`、`Bluetooth.available()` 查询本机可用硬件
- 脚本切换或结束时，框架自动释放本次打开的相机、串口、传感器、扬声器、麦克风和蓝牙连接

#### 1.2.3 端侧 YOLO 与骁龙 NPU 推理

`ansylab.YOLO` 让 Python 直接调用骁龙 NPU 运行目标检测模型：

- **推理后端**：基于 ONNX Runtime 的 QNN EP，默认优先使用 Hexagon NPU（HTP），初始化失败自动回退 CPU；`model.info` 中 `ep=QNN/HTP` 表示 NPU 已生效
- **检测接口**：`model.detect(frame)` 对 BGR 图像完成预处理、推理与 NMS，返回 `[x1, y1, x2, y2, cls, score]` 列表，类别名与数量从模型自动读取
- **性能与自检**：`model.benchmark_npu()` 测量 NPU 帧率与延迟；`ansylab.probe_model(path)` 在部署前检查模型能否被 QNN 完整接管，`ansylab.npu_diag(path)` 逐档排查配置
- **设备与模型**：APK 附带多档 HTP 运行库。支持 YOLOv8 / v11 / v5u 导出的单输出检测模型。[转换工具](tools/model_convert/)负责导出和静态校验，骁龙 888 的 A16W8 量化使用 [quantize_v68.py](tools/quantize_v68.py)。

### 1.3 运行截图

以下八张截图为 `widget`、`imu`、`serial`、`yolo` 四个内置示例在真机上的实际运行画面：前四张为应用内界面，后四张为同一程序在浏览器中打开的网页镜像。每张图由同一示例不同标签页的画面横向拼接而成。

**应用内界面**

`widget`：表单、网格与水平布局，以及下拉框、开关、单选、列表、表格、旋钮、进度条、折线图和摇杆等控件。

![widget 示例应用内界面](image/demo_widget.png)

`imu`：加速度、陀螺仪、姿态与磁力计页面，仪表盘读数配合趋势曲线，支持调节采样率与导出 CSV。

![imu 示例应用内界面](image/demo_imu.png)

`serial`：接收、发送、参数与显示设置，包含文本 / HEX 模式、波特率与校验位、自定义指令、命令序列和收发日志。

![serial 示例应用内界面](image/demo_serial.png)

`yolo`：实时检测、参数设置与统计信息，画面叠加检测框、置信度，以及 NPU 采集 / 推理 / 绘制的实时帧率。

![yolo 示例应用内界面](image/demo_yolo.png)

**网页端**

`widget` 网页镜像：

![widget 示例网页端](image/web_widget.png)

`imu` 网页镜像：

![imu 示例网页端](image/web_imu.png)

`serial` 网页镜像：

![serial 示例网页端](image/web_serial.png)

`yolo` 网页镜像：

![yolo 示例网页端](image/web_yolo.png)


## 2. Python环境

AnsyLab 内置 CPython 3.10（Chaquopy 17.2.0），以原生扩展的方式打包进 APK，运行在 Android arm64-v8a 上。脚本不需要安装 Python，直接 `import` 就能使用设备端预置的库；设备上没有 pip，所有依赖都在构建阶段装入。

### 2.1 已内置的 Python 库

| 库 | 版本 | 用途 | 常用入口 |
|---|---|---|---|
| numpy | 1.23.3 | 数组、矩阵与数值计算 | `import numpy as np` |
| opencv-python | 4.5.1.48 | 图像处理、绘制与编解码 | `import cv2` |
| scipy | 1.8.1 | 信号滤波、插值、优化 | `scipy.signal`、`scipy.ndimage` |
| pillow | 11.0.0 | 图像读写与格式转换 | `from PIL import Image` |
| pyyaml | 6.0.3 | YAML 配置读写 | `import yaml` |
| requests | 2.32.3 | HTTP 客户端 | `import requests` |
| python-dateutil | 2.9.0.post0 | 日期时间解析 | `from dateutil import parser` |
| transforms3d | 0.4.2 | 旋转矩阵、四元数、欧拉角互转 | `import transforms3d` |
| tqdm | 4.67.1 | 进度条与耗时显示 | `from tqdm import tqdm` |

说明：

- `numpy` 固定为 1.23.3，因为 `scipy 1.8.1` 要求 `numpy < 1.25`
- 上面这些库会带上各自的依赖：`certifi`、`charset_normalizer`、`idna`、`urllib3`、`six`，均可直接导入
- `psutil` 不可用（Android 限制 `/proc` 访问）；`filterpy`、`imutils`、`msgpack` 没有 Android wheel，未包含
- 新增依赖需要把 wheel 放进工程根目录的 `wheels/`，并在 `app/build.gradle.kts` 的 `pip { }` 块中登记后重新构建

除上述第三方库外，CPython 3.10 的标准库同样可用，脚本里常用的有：

| 类别 | 模块 | 典型用途 |
|---|---|---|
| 数学 / 随机 | `math`、`statistics`、`random`、`fractions` | 数学函数、均值统计、随机采样 |
| 时间 | `time`、`datetime` | 时间戳、计时、日期格式化 |
| 数据结构 | `collections`、`itertools`、`functools`、`heapq`、`bisect` | 队列、组合迭代、缓存、有序查找 |
| 数据格式 | `json`、`csv`、`struct`、`base64`、`binascii`、`xml.etree.ElementTree` | 解析协议、读写表格、打包字节 |
| 文本 | `re`、`string`、`textwrap`、`unicodedata` | 正则匹配、文本处理 |
| 文件 / 系统 | `os`、`pathlib`、`glob`、`shutil`、`tempfile`、`io` | 路径拼接、目录遍历、内存流 |
| 并发 | `threading`、`queue`、`concurrent.futures` | 后台采集、生产者消费者 |
| 网络 | `socket`、`select`、`urllib`、`http.server` | 自定义网络服务、HTTP 工具 |
| 类型 / 调试 | `typing`、`dataclasses`、`enum`、`traceback`、`logging`、`warnings` | 代码组织与日志 |

### 2.2 最简运行框架

一个程序就是一个目录，入口是 `main.py`。把目录导入应用后，进入程序页会创建一棵以 `ansylab.root` 为根的布局树并运行脚本；返回主页或切页时脚本收到停止信号。

```python
import ansylab

info = ansylab.Label("启动中…")
ansylab.root.addWidget(info)

while ansylab.running():
    info.setText("运行中")
    ansylab.sleep(0.1)
```

上面这份代码可以直接保存为 `apps/demo/main.py` 运行：

- `ansylab.root` 是页面根布局（`VBoxLayout`），控件通过 `addWidget()` / `addLayout()` 加入才会显示
- `while ansylab.running():` 是约定的主循环。切页后 `running()` 变为 `False`，循环自然退出
- 用 `ansylab.sleep()` 代替 `time.sleep()`：切页时会立刻抛出停止信号，不必等睡眠结束，同时会顺带派发已连接的信号
- 脚本结束（正常退出或异常）时，框架会自动释放本次打开的相机、串口、传感器、扬声器、麦克风、蓝牙连接和 YOLO 会话
- 脚本抛出的异常会在界面上显示红色提示条，完整堆栈写入日志

如果界面完全由信号驱动、不需要自己写循环，可以改用事件循环：

```python
import ansylab

btn = ansylab.PushButton("点我")
btn.clicked.connect(lambda: btn.setText("已点击"))
ansylab.root.addWidget(btn)

ansylab.exec_()          # 等价于 ansylab.exec()，切页时返回
```

### 2.3 运行时辅助接口

| 接口 | 说明 |
|---|---|
| `ansylab.running()` | 当前会话是否仍然有效；切页 / 返回后变为 `False` |
| `ansylab.sleep(seconds)` | 可被中断的睡眠，期间派发信号槽，切页立刻结束 |
| `ansylab.log(msg)` | 输出一行到界面日志和 `logs/last_run.log` |
| `ansylab.stats()` | 返回 `(相机帧序号, 帧池丢弃帧数, 显示序号)`，用于观察帧池压力 |
| `ansylab.data_root()` | 应用数据根目录（`<包名>/files/ansylab`）的绝对路径 |
| `ansylab.save_text(name, text)` | 把文本写到外部可访问目录（优先 `/sdcard/Android/data/<包名>/files/`），返回路径，失败返回空串 |
| `ansylab.process_events()` | 手动派发所有已连接的信号 |
| `ansylab.exec_()` / `ansylab.exec()` | 事件循环：阻塞并派发信号，直到脚本被停止 |
| `ansylab.clear_widgets()` | 清空页面上的全部控件和布局（进入程序页时会自动清一次） |
| `ansylab.web(port=8080, token="", fps=15.0, quality=70)` | 启动网页控制台，返回带 `.url`、`.ip`、`.stop()`、`.publish(frame)` 的对象。`token` 仅为兼容旧脚本保留，访问密码在应用设置中管理 |
| `ansylab.probe_model(path)` | 检测 ONNX 模型能否被 QNN 完整接管，返回结果字典 |
| `ansylab.npu_diag(path)` | 逐档测试 QNN 配置并返回报告文本 |
| `ansylab.npu_quick()` | 快速检查本机 NPU 环境，不创建推理会话 |

## 3. YOLO模型

### 3.1 使用YOLO模型

`ansylab.YOLO` 负责 ONNX 模型的加载、预处理、推理和后处理，默认优先使用 Hexagon NPU（QNN/HTP），初始化失败会自动回退 CPU。

```python
import os

import cv2
import ansylab

HERE = os.path.dirname(os.path.abspath(__file__))
model = ansylab.YOLO(os.path.join(HERE, "yolov8n.onnx"), conf=0.25)
print(model.info)              # 例如 ep=QNN/HTP arch=V75 ...，回退时为 ep=CPU

view = ansylab.VideoWidget()
ansylab.root.addWidget(view, 1)

cam = ansylab.Camera(1280, 720, fps=30)
if not cam.open():
    raise RuntimeError("相机打开失败，请检查权限与设备占用")

try:
    while ansylab.running():
        frame = cam.read()
        if frame is None:
            continue
        dets = model.detect(frame, conf=0.3, iou=0.45)
        for x1, y1, x2, y2, cls, score in dets:
            cv2.rectangle(frame, (int(x1), int(y1)), (int(x2), int(y2)), (0, 200, 255), 2)
            label = "%s %.2f" % (model.names[int(cls)], score)
            cv2.putText(frame, label, (int(x1) + 2, int(y1) - 6),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 0, 0), 3)
        view.show(frame)
finally:
    cam.release()
    model.close()
```

**构造参数**

| 参数 | 默认 | 说明 |
|---|---|---|
| `model_path` | 必填 | ONNX 模型文件路径，通常用 `os.path.join(os.path.dirname(__file__), ...)` 定位同目录模型 |
| `conf` | `0.25` | 默认置信度阈值 |
| `iou` | `0.45` | NMS 的 IoU 阈值 |
| `imgsz` | 模型内记录值，缺省 `640` | 预处理边长 |
| `names` | 模型 metadata | 类别名列表，显式传入可覆盖 |
| `use_npu` | `True` | 设为 `False` 时强制使用 CPU |

**属性**

| 属性 | 说明 |
|---|---|
| `model.names` | 类别名列表，取自 ONNX 的 `metadata_props`；模型没写时退化为 `class_0..N` |
| `model.imgsz` | 实际使用的输入边长 |
| `model.info` | 当前会话的一行信息，`ep=QNN/HTP` 表示 NPU 已生效，`ep=CPU` 表示 CPU |
| `model.last_timing` | 最近一次 `detect()` 的 `(预处理, 推理, 后处理)` 耗时，单位毫秒 |
| `model.conf` / `model.iou` / `model.use_npu` | 当前配置 |

**方法**

| 方法 | 说明 |
|---|---|
| `model.detect(img, conf=None, iou=None)` | 对一帧 BGR ndarray 做检测，返回 `[[x1, y1, x2, y2, cls, score], ...]`，坐标为原图像素；两阈值只对本次调用生效；无目标返回空列表，后端未返回结果时抛 `RuntimeError` |
| `model.benchmark_npu(frames=100, warmup=5, progress=None)` | 用全零输入测 QNN/HTP 同步推理，返回 `frames`、`warmup`、`fps`、`mean_ms`、`p50_ms`、`p95_ms`；`progress(已测, 总数)` 返回 `False` 可提前取消；CPU 模式或未用 QNN 时抛 `RuntimeError` |
| `model.info` | 读取会话后端与配置信息 |
| `model.close()` | 释放模型会话；脚本结束时也会自动释放 |

**使用要点**

| 要点 | 说明 |
|---|---|
| 首次初始化 | 需要编译计算图，通常 1.5–6 秒，每次启动脚本都会发生 |
| 输入格式 | BGR ndarray（`cv2` 默认格式），尺寸不需要等于 `imgsz`，内部会做 letterbox |
| 输出格式 | 每项为 `[x1, y1, x2, y2, cls, score]`，`cls` 为整数类别下标，`score` 为 0–1 浮点 |
| 类别数 | 由模型输出维度自动推导（`output[1] - 4`），不假定 80 类 |
| 后端回退 | QNN 初始化失败时尝试 CPU。文件缺失、模型损坏或 CPU 也无法加载时，初始化会报错。加载成功后用 `model.info` 查看后端 |
| 骁龙 888 | 设备识别为 `SM8350` 且内置的原始 `yolov8n.onnx` 校验一致时，NPU 自动改用随包的 `A16W8` 量化图；自定义模型需自行量化（见 3.2） |
| 模型要求 | 建议使用静态输入、batch 1、折叠 BatchNorm 和默认 opset 17。整图能否由 QNN 接管，以目标手机上的 `probe_model()` 为准 |
| 检测头输出 | 官方 YOLOv8/v11/v5u 导出的 `[1, 4+nc, N]` 单输出结构可用；静态形状时会自动走紧凑候选快速路径 |

**模型自检**

部署前可以先用 `probe_model()` 确认模型能否上 NPU，不必先写完整的相机流程：

```python
import os
import ansylab

path = os.path.join(ansylab.data_root(), "apps", "yolo", "yolov8n.onnx")
print(ansylab.probe_model(path))
# {'result': 'ok', 'init_ms': '2247', 'run_ms': '7.3', ...}
```

`result` 的取值：`ok` 表示 QNN 接管全部节点且试跑成功；`strict_fail` 表示严格会话建不起来（后端未启动或图被分段）；`run_fail` 表示会话建好但执行失败。返回的 `model` 字段说明实际测试的是哪张图（`original` 为传入文件，`A16W8` 为内置适配版）。遇到 `strict_fail` 时，再用 `ansylab.npu_diag(path)` 逐档排查 QNN 配置。

### 3.2 YOLO模型转换

#### 3.2.1 `.pt` → `.onnx`

训练产物是 PyTorch 的 `.pt`，手机端运行的是 ONNX，需要用 `tools/model_convert/convert.py` 导出。脚本把参数固定为一套经过验证的组合，并做静态校验和 CPU 试跑。

```
输入：best.pt（PyTorch 权重）
输出：best.onnx（静态形状、opset 17、已简化）
```

环境要求：

| 项 | 要求 | 说明 |
|---|---|---|
| 操作系统 | Windows / WSL / Linux / macOS | 均可 |
| Python | 3.9 – 3.12 | 3.13+ 部分依赖暂无 wheel |
| 内存 / 磁盘 | ≥ 4 GB / ≥ 2 GB | torch 本体约 1.5 GB |
| GPU | 不需要 | 只做导出，不训练 |

```bash
pip install -r tools/model_convert/requirements.txt
# 国内网络
pip install -r tools/model_convert/requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
# 仅导出时可使用 CPU 版 torch，体积更小
pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
```

常用命令：

```bash
# 最简：在权重同目录输出同名 .onnx
python tools/model_convert/convert.py runs/detect/train/weights/best.pt

# 指定输出路径
python tools/model_convert/convert.py best.pt -o apps/mydemo/best.onnx

# 自定义输入尺寸 / opset
python tools/model_convert/convert.py best.pt --imgsz 320 --opset 17

# 跳过 CPU 试跑，只做静态校验
python tools/model_convert/convert.py best.pt --no-verify
```

| 参数 | 默认 | 说明 |
|---|---|---|
| `weights` | 必填 | 输入 `.pt` 权重文件 |
| `-o, --out` | 同目录同名 `.onnx` | 输出路径 |
| `--imgsz` | `640` | 输入边长，必须与训练配置一致 |
| `--opset` | `17` | ONNX opset |
| `--batch` | `1` | 手机端固定为 1 |
| `--no-simplify` | 关闭 | 跳过图简化 |
| `--no-verify` | 关闭 | 跳过 CPU 试跑，只检查静态结构 |

输出示例：

```
[1/3] 导出 best.pt（imgsz=640 opset=17 simplify=True batch=1）
      完成 1.3s -> best.onnx
[2/3] 静态校验
      opset        17
      input        [1, 3, 640, 640]
      output       [1, 84, 8400]
      节点数       261（14 类算子）
      BatchNorm    0
      动态维度     无
[3/3] 运行时校验（CPU）
      执行成功 45.2 ms，输出 [(1, 84, 8400)]
```

退出码：静态校验失败、CPU 试跑失败或缺少试跑依赖都返回 `2`；使用 `--no-verify` 且静态检查通过时返回 `0`，并提示未验证 CPU。NPU 兼容性仍需在真机上用 `probe_model()` 验证。

**静态校验项**

| 检查 | 不通过的含义 |
|---|---|
| 单个 FLOAT32 输入 `[1, 3, S, S]` | 批次、通道或边长与手机端预处理不一致 |
| 单个 FLOAT32 输出 `[1, 4+类别数, 候选框数]` | 手机端无法按 YOLO 检测头解析 |
| 无动态维度 | QNN 无法编译，模型加载失败 |
| `BatchNorm = 0` | 图会被 QNN 分段，HTP 执行报错（6033 / 1007） |
| opset ≤ 20 | 过高时 QNN EP 不支持 |
| CPU 试跑输出非空、有限、形状一致 | 运行环境或模型需要检查 |

**部署与真机自检**

把自己训练并导出的 `best.onnx` 和下面的 `main.py` 放到同一目录。若模型还有外部权重文件，也按原相对路径放入项目。在手机主页点「+」，导入整个目录或 ZIP，再打开该程序。正式版可以直接这样测试，无需 ADB。

```python
import os
import ansylab

path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "best.onnx")
if not os.path.isfile(path):
    raise FileNotFoundError(f"请将模型和 main.py 一起导入，缺少 {path}")
print(ansylab.probe_model(path))  # result=ok 表示严格 NPU 试跑通过
```

运行实时检测时，在 3.1 的示例中把 `"yolov8n.onnx"` 换成实际文件名。文件名大小写要一致，模型输入尺寸和类别名要与训练结果匹配。

**常见问题**

| 现象 | 原因 | 处理 |
|---|---|---|
| `Unrecognized attribute: axis` | opset 太低 | 使用默认 `--opset 17` |
| `BatchNorm 74` | 导出时未折叠 BN | 使用 Ultralytics 官方导出链路重新导出 |
| `存在动态维度` | 导出带了 `dynamic=True` | 脚本已固定 `dynamic=False`，不要手动改导出参数 |
| `执行失败` | 模型结构异常 | 尝试 `--no-simplify` 后重试 |
| `ORT_NO_SUCHFILE` | 手机项目里缺少指定模型或外部权重 | 核对文件名、大小写及相对路径，重新导入完整项目 |
| 首次导出很慢 | 加载 torch、导出和校验模型 | 耗时取决于模型和电脑性能，请等待校验结束 |
| 手机帧率偏低 | `imgsz` 或模型过大 | 换 `yolov8n/s` 或降低 `imgsz` |

#### 3.2.2 骁龙 888 模型量化（A16W8）

SM8350（骁龙 888，Hexagon V68）的 HTP 会拒绝随包浮点 YOLOv8n 的第一层卷积。应用识别到 `SM8350` 或 `lahaina` 后，会核对模型文件的长度和 SHA-256：只有与原始内置模型完全一致时，QNN 才改用随包的 `accelerators/yolov8n_sm8350.onnx`（原始文件不变）。自定义模型按原路径加载，如果需要上 NPU，要用 `tools/quantize_v68.py` 重新量化。

内置 YOLOv8n 的量化版本保留检测头和全部 233 个原始算子，使用 16 位无符号激活和逐通道 8 位有符号卷积权重。输入输出仍为 FLOAT32，形状分别为 `[1, 3, 640, 640]` 和 `[1, 84, 8400]`。自训模型的形状取决于导出尺寸和类别数。量化后请让脚本加载输出文件，例如下面的 `best_a16w8.onnx`，并用自己的样本对比精度。

```bash
python tools/quantize_v68.py --model best.onnx --calib calibration_images --out best_a16w8.onnx
```

| 要点 | 说明 |
|---|---|
| 校准集 | 用有代表性的图片做校准，另留独立图片验证精度 |
| 日志特征 | 成功后应能看到 `ep=QNN/HTP arch=V68 cfg=auto model=A16W8` |
| 内置变体 | 使用 COCO128 压缩包按相对路径排序的前 96 张图片校准，后 32 张用于回归检查 |
| 转换依赖 | 版本见 `python tools/quantize_v68.py --help` |
| 精度验证 | 量化可能改变部分预测，转换后请用自己的检测场景复核再部署 |

内置模型与工具脚本清单：

| 文件 | 作用 |
|---|---|
| `app/src/main/assets/demo/yolo/yolov8n.onnx` | 内置 YOLOv8n 模型（Ultralytics `v8.3.0` 权重，`opset=17, simplify=True, dynamic=False, imgsz=640`，12,851,104 字节） |
| `tools/model_convert/` | `.pt` → `.onnx` 转换与静态校验 |
| `tools/quantize_v68.py` | 骁龙 888 整图 A16W8 量化，保留检测头与原始 I/O |
| `tools/quantize_yolo.py` | INT8 量化（QDQ、per-channel、uint8 激活） |
| `tools/validate_quant.py` | fp32 / int8 精度对比 |
| `tools/diag_quant.py` | 量化异常定位（输出分布、可疑节点） |
| `tools/ndjson_to_yolo.py` | Ultralytics Platform NDJSON → YOLO 数据集（下载图片、写标签、生成 `data.yaml`） |
| `tools/npu_diag.py` | 在 AnsyLab 中运行的 NPU 诊断脚本，逐档输出建会话结果 |
| `tools/demo_npu/` | 界面版 NPU 诊断程序（不预装，压成 zip 后在主页「+」导入） |

## 4. 硬件API

AnsyLab 把手机外设封装成少量 Python 对象，统一通过 `ansylab` 模块导入。

| 硬件 | 类 / 入口 | 能力概要 | 章节 |
|---|---|---|---|
| 相机 | `ansylab.Camera`、`ansylab.Frame` | 枚举镜头与档位、分析 / 预览 / 高速三档采集、零拷贝读帧、闪光灯 | 4.1.1 |
| 扬声器 | `ansylab.Speaker` | 正弦提示音、本地音频文件、循环、异步 / 等待、独立音量 | 4.1.2 |
| 麦克风 | `ansylab.Microphone` | 16 位 PCM 录音、采样率 / 声道 / 音频源可调、带超时读取、丢帧统计 | 4.1.3 |
| 姿态传感器 | `ansylab.imu()`（`ansylab.Imu`） | 加速度、陀螺仪、重力、线性加速度、旋转矢量、四元数、欧拉角 | 4.1.4 |
| 磁力计 | `ansylab.Magnetometer` | 三轴磁场、磁场强度、倾斜补偿磁航向、磁倾角、硬铁 / 软铁校准 | 4.1.5 |
| USB 串口 | `ansylab.Serial` | 枚举 USB 转串口设备、文本 / HEX 收发、按行读取、DTR / RTS 控制 | 4.1.6 |
| 蓝牙 | `ansylab.Bluetooth`、`BluetoothSerial`、`Ble`、`BleUart` | 扫描 / 配对、经典 SPP 串口、BLE GATT 读写与通知、NUS / FFE0 串口封装 | 4.1.7 |

硬件可用性查询：

| 接口 | 说明 |
|---|---|
| `ansylab.Camera.list()` / `ansylab.Camera.describe()` | 本机相机列表 / 多行文本描述 |
| `ansylab.imu_available()` | 本机可用传感器名称与最大采样率 |
| `ansylab.magnetometer_available()` | 磁力计 / 加速度计名称与最大采样率，没有时返回空串 |
| `ansylab.Serial.list()` / `ansylab.Serial.describe()` | USB 串口设备列表 / 多行文本描述 |
| `ansylab.Microphone.available()` | 本机是否有可用的麦克风硬件（不触发权限申请） |
| `ansylab.Bluetooth.available()` / `enabled()` | 是否有蓝牙适配器 / 蓝牙是否已开启 |
| `ansylab.Bluetooth.list()` / `scan()` | 已配对设备 / 扫描附近的经典蓝牙与 BLE 设备 |
| `ansylab.npu_quick()` | 本机 NPU 环境概览（SoC、Hexagon 架构、随包 skel 等） |

### 4.1 各硬件 API 调用方法

#### 4.1.1 Camera 相机

`Camera` 负责打开镜头并持续把帧放进 native 帧池，Python 侧从帧池读取。它支持三种调用维度：**自动选档 / 指定档位**、**三种读帧方式**、**多个镜头与闪光灯控制**。下面逐种给出调用代码。

**常用接口一览**

| 用途 | 写法 |
|---|---|
| 创建 | `ansylab.Camera(width=640, height=480, fps=30, camera_id=None, focus="continuous", capture_mode=None)` |
| 打开 | `cam.open()`，拿到首帧才返回 `True`（默认最多等 8 秒） |
| 读帧 | `cam.read()` / `cam.read_into(buf)` / `cam.frame()` |
| 选档状态 | `cam.capture_mode`、`cam.fps`、`cam.actual_fps`、`cam.target_fps` |
| 闪光灯 | 读取 `cam.torch` 判断是否支持，写入 `cam.torch = True` 请求开启。用 `cam.set_torch(True/False)` 可获取错误信息 |
| 运行状态 | `cam.current_id`、`cam.frame_counts()` |
| 释放 | `cam.release()`；脚本结束时也会自动释放 |

##### 调用方式 1：自动选档 + `read()` 循环

最常用写法，不关心底层档位，由相机自己挑选可用配置：

```python
import ansylab

cam = ansylab.Camera(1280, 720, fps=30)      # 默认后摄、自动选档
view = ansylab.VideoWidget()
ansylab.root.addWidget(view, 1)

if not cam.open():
    raise RuntimeError("相机打开失败")

try:
    while ansylab.running():
        frame = cam.read()                   # 新分配 BGR ndarray，超时返回 None
        if frame is None:
            continue
        view.show(frame)
finally:
    cam.release()
```

自动选档规则：

- 目标 `fps ≤ 30`：直接进入普通分析会话（`analysis`），不枚举、不测速
- 目标 `fps > 30`：枚举镜头能力表后按候选顺序试档：先试帧率等于目标的档，再按帧率升序试更高档；同一帧率下依次试分析、预览、高速
- 每个候选收到首帧后，用约 0.8 秒内 Camera2 完成回调的增量计算采集速度；达到 `目标 - max(1, 目标 × 5%)` 即采用（例如请求 60 FPS 至少需要 57 FPS）
- 都不达标时保留或重新打开实测最快的可用档并记录日志；没有候选或拿不到首帧返回 `False`
- 同一进程内，相同镜头能力表、尺寸和目标会复用所选档与上次测量值

选档结果的含义：

| 属性 | 含义 |
|---|---|
| `cam.target_fps` | 请求的帧率（构造或之后修改的 `fps`） |
| `cam.capture_mode` | 实际选中的会话类型：`analysis` / `preview` / `high_speed`，未选中时为 `auto` |
| `cam.fps` | 实际使用的硬件档位帧率 |
| `cam.actual_fps` | 选档时测到的采集速度（CAP），未测速时为 `None` |

例如请求 `fps=60`，可能得到 `capture_mode="high_speed"`、`fps=240`、`actual_fps=59.8`。选档只决定采集能力，不会限制推理和绘制速度。

##### 调用方式 2：`read_into(buf)` 复用缓冲区

循环里每次调用 `read()` 都会创建 BGR 数组。用 `read_into()` 可以复用兼容的输出缓冲区，减少分配。

```python
import ansylab

cam = ansylab.Camera(640, 480)
view = ansylab.VideoWidget()
ansylab.root.addWidget(view, 1)
if not cam.open():
    raise RuntimeError("相机打开失败")

buf = None
try:
    while ansylab.running():
        frame = cam.read_into(buf)
        if frame is None:
            continue
        buf = frame                         # 尺寸变化时保留新缓冲，超时则继续复用旧缓冲
        view.show(buf)
finally:
    cam.release()
```

`read_into(dst=None, timeout_ms=2000)` 和 `frame.bgr(dst)` 都要使用返回值。可复用的 `dst` 需要可写，类型为 `uint8`，形状为转正后的 `(高, 宽, 3)`，像素和通道连续。尺寸不符、只读或跳列切片时会返回新数组。

##### 调用方式 3：`frame()` 读取受管帧（RGBA 零拷贝 / 多格式）

需要 RGBA 或希望精确控制帧的生命周期时，用 `cam.frame()` 获取 `Frame` 对象。帧会占用帧池槽位，用完必须关闭；推荐用 `with`：

```python
import ansylab

cam = ansylab.Camera(640, 480)
if not cam.open():
    raise RuntimeError("相机打开失败")

try:
    f = cam.frame(timeout_ms=2000)            # 超时返回 None
    if f is not None:
        with f:                              # 离开 with 自动 close()
            rgba = f.rgba                    # (h, w, 4) RGBA 零拷贝视图
            bgr = f.bgr()                    # 转成新的 BGR 数组
            print(f.width, f.height, rgba.shape, bgr.shape)
finally:
    cam.release()
```

下面是已打开相机并创建 `view` 后的循环片段。用 `finally` 归还每一帧，外层仍需释放相机。

```python
buf = None
while ansylab.running():
    frame = cam.frame()
    if frame is None:
        continue
    try:
        buf = frame.bgr(buf)                 # 写入已有数组，避免分配
        view.show(buf)
    finally:
        frame.close()
```

`Frame` 对象：

| 成员 | 说明 |
|---|---|
| `frame.rgba` | 原方向的 RGBA 零拷贝视图。离开 `with` 或调用 `close()` 后失效，需要保留时请提前 `.copy()` |
| `frame.width` / `frame.height` | 转正后的帧尺寸（旋转 90°/270° 时宽高互换） |
| `frame.bgr(dst=None)` | 转为 BGR 数组，可传入已有 `dst` 复用内存 |
| `frame.close()` | 归还帧池槽位；必须调用 |
| `with f:` | 对 `frame()` 返回的受管帧使用，离开代码块自动 `close()` |

##### 调用方式 4：指定镜头、尺寸与采集模式

需要固定使用某个镜头、或者指定 `preview` / `high_speed` 时，从 `Camera.list()` 取镜头 ID 再构造：

```python
import ansylab

for lens in ansylab.Camera.list():
    print(lens["id"], lens["facing"], lens["maxSize"], lens["flash"])

cam = ansylab.Camera(
    1920, 1080,
    fps=120,
    camera_id="0",                # 必须是 Camera.list() 里的 id
    capture_mode="high_speed",    # 跳过自动选档；也可写 "analysis" / "preview" / "auto"
)
if not cam.open():
    raise RuntimeError("该镜头不支持指定档位")

try:
    print("模式", cam.capture_mode, "硬件档位", cam.fps, "实测 CAP", cam.actual_fps)
    frame = cam.read()
    if frame is not None:
        print(frame.shape)        # 预览 / 高速档缩放后按相机会话建立时的屏幕方向转正
finally:
    cam.release()
```

| `capture_mode` | 说明 | 是否需要 `camera_id` | 备注 |
|---|---|---|---|
| `None` / `"auto"` | 自动选档（默认） | 否，省略时优先后摄 | 见调用方式 1 |
| `"analysis"` | 普通分析会话 | 否 | 普通档 ≤30 FPS 可协商近似尺寸；YUV 转 RGBA 后入帧池 |
| `"preview"` | SurfaceTexture 预览会话 | **是** | GPU 把取景缩到宽度不超过 640，再按传感器方向转正；禁用闪光灯 |
| `"high_speed"` | Camera2 受限高速会话 | **是** | 同上，支持高帧率档 |

`Camera.list()` 每项字段：

| 字段 | 说明 |
|---|---|
| `id` | Camera2 相机 ID（`"0"`、`"1"`…） |
| `facing` | `"back"` / `"front"` / `"external"` |
| `focal` | 焦距（mm） |
| `orientation` | 传感器安装方向（0/90/180/270） |
| `flash` | 是否有闪光灯 |
| `level` | `INFO_SUPPORTED_HARDWARE_LEVEL` |
| `maxSize` | 最大输出尺寸，如 `"4032x3024"` |
| `analysisFps` / `previewFps` / `highSpeedFps` | 按尺寸列出的 `[最低, 最高]` 帧率区间，见下 |

```python
for lens in ansylab.Camera.list():
    print("#%s %s" % (lens["id"], lens["facing"]))
    for key in ("analysisFps", "previewFps", "highSpeedFps"):
        print(" ", key, lens.get(key, {}))
# 输出形如：analysisFps {'1920x1080': [[15, 30]], '640x480': [[15, 30]]}
```

##### 调用方式 5：闪光灯、当前镜头、帧计数与实时帧率

```python
import time
import ansylab

cam = ansylab.Camera(1280, 720, fps=30)
if not cam.open():
    raise RuntimeError("相机打开失败")

try:
    print("实际镜头", cam.current_id, "闪光灯可用", cam.torch)

    if cam.torch:
        err = cam.set_torch(True)      # 返回空串表示成功
        if err:
            print("打开闪光灯失败:", err)
        # 也可以直接写属性（失败只记日志）：cam.torch = True

    view = ansylab.VideoWidget()
    buf = None
    cap0, view0 = cam.frame_counts()
    start = time.monotonic()
    while ansylab.running() and time.monotonic() - start < 3.0:
        frame = cam.read_into(buf, timeout_ms=200)
        if frame is not None:
            buf = frame
            view.show(buf)
    cap1, view1 = cam.frame_counts()
    elapsed = time.monotonic() - start
    print("CAP %.1f FPS / VIEW %.1f FPS" %
          ((cap1 - cap0) / elapsed, (view1 - view0) / elapsed))
finally:
    cam.release()
```

- `cam.frame_counts()` 返回 `(Camera2 完成采集数, 本机绘制新帧数)`。分别将两个计数器的增量除以实测秒数。重开相机后重新取基线，未送图时绘制帧率可能为零。
- `cam.current_id` 在未打开或已释放时为空字符串
- 预览 / 高速档会禁用闪光灯，设置无效

##### Camera 参数与注意事项

| 参数 | 默认 | 说明 |
|---|---|---|
| `width` / `height` | `640` / `480` | 请求的取景尺寸；普通档 ≤30 FPS 可协商近似尺寸，高帧率只试指定尺寸 |
| `fps` | `30` | 目标帧率，`0` 表示系统默认；`>30` 时自动选档会测速 |
| `camera_id` | `None` | 镜头 ID，省略时优先后摄 |
| `focus` | `"continuous"` | `auto` / `continuous` / `infinity` / `none`，打开时应用；预览和高速档由相机会话控制 |
| `capture_mode` | `None` | 等同于 `"auto"`，也可显式指定 `"analysis"` / `"preview"` / `"high_speed"` |

| 要点 | 说明 |
|---|---|
| 权限 | 未授予相机权限时 `open()` 返回 `False`，不抛异常；首次启动会请求权限 |
| 首帧耗时 | 每次尝试的首帧等待上限默认为 8 秒，可调 `cam.open_timeout_ms`。高帧率自动选档可能尝试多次并额外测速，总耗时可能超过 8 秒 |
| 独占 | 同一时刻只能被一个脚本占用；切页会停止脚本并释放相机 |
| 超时 | `read()` / `read_into()` / `frame()` 的 `timeout_ms` 默认 2000ms，超时返回 `None` |
| 释放 | 必须调用 `cam.release()`，建议放在 `finally`；脚本结束框架也会兜底释放 |
| 帧池 | 三个帧槽，Python 借用期间不能复用；用 `ansylab.stats()` 观察丢帧数 |
| 旋转 | 预览和高速档先等比缩到宽度最多 640，再按传感器和屏幕的相对角度转正。常见后摄取景 1920×1080，竖屏得到 360×640，横屏可得到 640×360。读帧时以实际 `frame.shape` 为准 |

#### 4.1.2 Speaker 扬声器

`ansylab.Speaker` 是脚本级单通道播放器。默认异步播放提示音或本地音频文件，新声音会替换上一段，脚本结束时自动停止并释放。相对路径从入口脚本所在目录解析。

```python
import ansylab

with ansylab.Speaker(volume=0.3) as speaker:
    speaker.beep(880, 150, wait=True)            # 880 Hz，150 ms，等播完再退出

    # 播放程序目录里的 sounds/ok.wav，循环播放
    speaker.play("sounds/ok.wav", loop=True)

    ansylab.sleep(2.0)
    print("正在播放:", speaker.is_playing())
    speaker.stop()

    # 播完再继续。播放被停止或替换时返回 False，解码失败抛 RuntimeError
    ok = speaker.play("sounds/ok.wav", wait=True)
    if not ok:
        print("未完成:", speaker.last_error)
```

| 成员 | 说明 |
|---|---|
| `ansylab.Speaker(volume=0.5)` | 创建播放器，音量 0–1，只影响本播放器，不改系统音量；支持 `with` |
| `speaker.volume` / `speaker.volume = 0.3` | 读取 / 设置当前音量，超出 0–1 抛 `ValueError` |
| `speaker.beep(frequency=880, duration_ms=150, *, wait=False)` | 正弦提示音，频率 20–20000 Hz，时长 1–10000 整数毫秒 |
| `speaker.play(path, *, loop=False, wait=False)` | 播放本地音频文件，不接受网址；文件不存在立刻抛 `FileNotFoundError` |
| `speaker.is_playing()` | 正在准备或播放时返回 `True` |
| `speaker.wait(timeout=None)` | 等待当前片段结束；正常结束或尚无片段返回 `True`，超时 / 被停止 / 被替换返回 `False`，播放失败抛 `RuntimeError` |
| `speaker.stop()` | 停止当前片段，可继续播放 |
| `speaker.last_error` | 最近一次片段的错误说明，无错误为空字符串 |
| `speaker.close()` / `speaker.release()` | 停止并释放，可重复调用；脚本结束自动调用 |

注意：

- `wait` 和 `loop` 必须按名称传入；`wait=True` 时返回值与 `wait()` 一致（`True` / `False`）
- 默认异步调用只表示「请求已提交」；短脚本不 `wait` 就直接退出会听不到声音
- 切换声音会打断正在播放或准备的片段，建议复用同一个播放器；创建新的 `Speaker` 会关闭旧实例
- 播放使用 Android 当前媒体输出，连接耳机或蓝牙音箱时可能从外设发声

#### 4.1.3 Microphone 麦克风

`ansylab.Microphone` 采集 16 位有符号 PCM（int16，小端），支持 8000–48000 Hz、单声道 / 双声道和多种音频源。创建对象时才会在界面弹出系统录音权限对话框；拒绝或未授权时抛出 `PermissionError`。创建后自动开始采集，脚本结束或切换程序时自动释放。

```python
import ansylab

with ansylab.Microphone(sample_rate=16000, channels=1, source="mic") as mic:
    for _ in range(5):
        data = mic.read(1600, timeout_ms=1000)   # int16 ndarray：单声道 (n,)，双声道 (n, 2)
        print(data.shape, data.dtype, float(abs(data).max()) if len(data) else 0)

    mic.stop()                                    # 暂停并清空未读缓冲
    mic.start()                                   # 重新开始采集
```

| 成员 | 说明 |
|---|---|
| `ansylab.Microphone(sample_rate=16000, channels=1, source="mic")` | 申请权限并打开麦克风，自动开始采集；采样率 8000–48000 Hz，声道数 1 / 2；支持 `with` |
| `ansylab.Microphone.available()` | 查询本机是否有麦克风，不申请权限 |
| `mic.read(frames=None, timeout_ms=2000)` | 读取最多 `frames` 帧 PCM，返回 int16 numpy 数组；默认读取 100 ms；`timeout_ms=0` 不等待；超时返回已收到部分，无数据返回空数组 |
| `mic.start()` / `mic.stop()` | 开始或恢复采集 / 暂停并丢弃未读缓冲，可重复调用 |
| `mic.is_recording()` | 正在采集时返回 `True` |
| `mic.sample_rate` / `mic.channels` / `mic.sample_width` / `mic.source` | 当前配置；`sample_width` 固定为 2 |
| `mic.dropped_frames()` | 因读取不及时被覆盖的旧帧数（内部环形缓冲 2 秒） |
| `mic.last_error` | 最近一次采集错误说明，无错误为空字符串 |
| `mic.close()` / `mic.release()` | 停止并释放，可重复调用；脚本结束自动调用 |

音频源 `source` 可选：`mic`（主麦克风，默认）、`default`、`voice_recognition`、`voice_communication`、`unprocessed`。`frames` 须为 1 至采样率 × 10 的整数帧数；`timeout_ms` 为 0 至 3600000。

注意：

- 权限只在首次使用麦克风时申请；拒绝后抛出 `PermissionError`，等待超过 60 秒抛出 `TimeoutError`，没有麦克风硬件抛出 `RuntimeError`
- 同一时刻保留一个麦克风实例：创建新实例会释放旧实例，旧对象再操作会抛 `RuntimeError`
- 一次只能读一个麦克风；`stop()` 后再 `read()` 会抛 `RuntimeError`，需先 `start()`
- 双声道数据按帧交错，`read()` 返回形如 `(n, 2)` 的数组；`ansylab.Microphone` 只负责采集，保存 WAV、FFT 与时域显示可参考内置 [`audio` 示例](app/src/main/assets/demo/audio/main.py)
- 切页、按返回键或脚本异常退出时，框架会立即唤醒阻塞读取并释放麦克风

#### 4.1.4 Imu 姿态传感器

`ansylab.imu()` 返回 `Imu` 对象。先 `enable()` 订阅需要的通道，再在循环里按需读取；读取频率与采样率解耦。

```python
import ansylab

imu = ansylab.imu()
err = imu.enable("accel", "gyro", "game", rate_hz=50)   # 空串表示成功
if err:
    raise RuntimeError("传感器启动失败: " + err)

try:
    while ansylab.running():
        data = imu.sample()            # 一次 JNI 取回 (加速度, 角速度, 欧拉角)
        if data is not None:
            (ax, ay, az), (gx, gy, gz), (yaw, pitch, roll) = data
            print("acc %.2f %.2f %.2f | gyro %.2f %.2f %.2f | rpy %.1f %.1f %.1f"
                  % (ax, ay, az, gx, gy, gz, yaw, pitch, roll))
        ansylab.sleep(0.02)
finally:
    imu.close()
```

可订阅的通道：

| 通道名 | 含义 | 单位 |
|---|---|---|
| `accel` | 加速度（含重力） | m/s² |
| `gyro` | 角速度 | rad/s |
| `mag` | 地磁 | μT |
| `gravity` | 重力分量 | m/s² |
| `linear` | 去重力后的线性加速度 | m/s² |
| `rotation` | 旋转矢量（含地磁，有绝对航向） | 四元数 `(x, y, z, w)` |
| `game` | 游戏旋转矢量（不含地磁，航向会漂） | 四元数 `(x, y, z, w)` |
| `geomagnetic` | 地磁旋转矢量（不用陀螺，响应慢） | 四元数 `(x, y, z, w)` |

读取接口：

| 成员 | 说明 |
|---|---|
| `imu.enable(*kinds, rate_hz=50)` | 订阅通道；所有通道都注册成功才返回空串，任一失败会撤销本次订阅并返回错误信息；只传 `"accel"` 时只注册加速度 |
| `imu.running` | 是否正在采集 |
| `imu.kinds` / `imu.rate_hz` | 已订阅通道与请求采样率 |
| `imu.acceleration` | `(x, y, z)` 加速度，m/s² |
| `imu.angular_velocity` | `(x, y, z)` 角速度，rad/s |
| `imu.magnetic_field` | `(x, y, z)` 地磁，μT |
| `imu.gravity` / `imu.linear_acceleration` | 重力分量 / 线性加速度，m/s² |
| `imu.rotation_vector` / `imu.game_rotation_vector` | 传感器返回的原始旋转矢量。需要统一的 `(w, x, y, z)` 顺序时读取 `imu.quaternion` 并检查是否为空 |
| `imu.quaternion` | `(w, x, y, z)` 四元数，优先取含地磁的 `rotation` |
| `imu.euler` | `(方位, 俯仰, 横滚)`，单位度 |
| `imu.euler_rad` | 同上，单位弧度 |
| `imu.yaw` / `imu.pitch` / `imu.roll` | 欧拉角分量（度） |
| `imu.accuracy(kind)` | 精度 0–3（0 不可信，3 高） |
| `imu.rotation_matrix()` | 3×3 旋转矩阵，行优先、长度 9 的列表 |
| `imu.sample()` | 一次返回 `((ax,ay,az), (gx,gy,gz), (yaw,pitch,roll))`，拿不到返回 `None` |
| `imu.disable()` / `imu.close()` | 停止采集；脚本结束时自动调用 |
| `ansylab.imu_available()` | 返回本机传感器名称与最大采样率的多行文本 |

注意：

- `enable()` 的通道都是必需项，不会只启用其中一部分；启动失败时返回错误字符串，不抛异常
- `rate_hz` 是请求值，设备可能给出最接近的可用采样率；循环里读得越频繁越耗电
- `rotation_vector` 的原始顺序是 `[x, y, z, w]`，不要自行重排
- 用 `game` 时航向角相对上电朝向，需要绝对航向时用 `rotation` 或独立磁力计

#### 4.1.5 Magnetometer 磁力计

独立的 `ansylab.Magnetometer` 只注册地磁与加速度计（用于倾斜补偿），直接给出磁场强度、磁航向角和磁倾角，并支持硬铁 / 软铁校准。

```python
import ansylab

mag = ansylab.Magnetometer()
err = mag.start(rate_hz=50)          # 同时注册加速度计；空串表示成功
if err:
    raise RuntimeError("磁力计启动失败: " + err)

try:
    while ansylab.running():
        print("磁场 μT", mag.field, "| 强度 %.1f" % mag.strength,
              "| 航向 %.1f°" % mag.heading, "| 倾角 %.1f°" % mag.inclination,
              "| 精度", mag.accuracy)
        ansylab.sleep(0.05)
finally:
    mag.close()
```

| 成员 | 说明 |
|---|---|
| `ansylab.Magnetometer()` | 创建对象；支持 `with`，退出时停止采集 |
| `mag.start(rate_hz=50)` / `mag.enable(rate_hz=50)` | 开始采集，返回空串表示成功 |
| `mag.running` / `mag.rate_hz` | 是否在采集 / 请求采样率 |
| `mag.field` | `(x, y, z)` 校准后的磁场，μT |
| `mag.raw` | 原始磁场 `(x, y, z)`。设备缺少未校准通道时返回系统校准值 |
| `mag.strength`（别名 `mag.magnitude`） | 磁场总强度 `\|B\|`，μT；地表约 25–65 |
| `mag.heading`（别名 `mag.azimuth`） | 磁航向角 0–360°，正北为 0、顺时针增大；需加速度计，拿不到为 `nan` |
| `mag.inclination` | 磁倾角（°），向下为正 |
| `mag.bias` | 系统估计的硬铁偏置 `(x, y, z)`，不可用时返回 `()` |
| `mag.accuracy` | 0–3（0 不可信，3 高） |
| `mag.read()` | 一次取全部：`dict(field, raw, strength, heading, inclination, accuracy)` |
| `mag.set_calibration(offset, scale)` | 应用自定义校准：`field = (raw - offset) * scale` |
| `mag.get_calibration()` | 读取当前校准参数 |
| `mag.reset_calibration()` | 恢复系统校准 |
| `mag.compute_calibration(samples)` | 由样本计算 `(offset, scale)` |
| `mag.close()` / `mag.stop()` / `mag.disable()` | 停止并释放 |
| `ansylab.magnetometer_available()` | 本机磁力计 / 加速度计名称与最大采样率，没有时返回空串 |

**硬铁 / 软铁校准**

校准时远离铁磁物体，绕三个轴转动手机使每个轴都有变化。样本取自 `mag.raw`：

```python
import ansylab

with ansylab.Magnetometer() as mag:
    err = mag.start(rate_hz=50)
    if err:
        raise RuntimeError(err)

    samples = []
    for _ in range(500):             # 约 10 秒，期间转动手机
        field = mag.raw
        if field:
            samples.append(field)
        ansylab.sleep(0.02)

    offset, scale = mag.compute_calibration(samples)   # 样本异常时抛 ValueError
    mag.set_calibration(offset, scale)
    print("校准后:", mag.read())

    # mag.reset_calibration()        # 恢复系统校准
```

说明：

- 磁场单位为 μT，`heading` / `inclination` 单位为度
- `heading` 用加速度计做倾斜补偿，手机不必绝对水平；没有加速度计时返回 `nan`
- 单轴无变化或样本包含非有限值时，`compute_calibration()` 抛 `ValueError`
- 脚本结束时自动停止采集并重置自定义校准，下一个脚本从系统校准开始

#### 4.1.6 Serial USB 串口

`ansylab.Serial` 通过 Android USB Host 访问 CH340/CH341/CH343、CP210x、FTDI、PL2303 等 USB 转串口芯片。首次打开会弹出系统 USB 授权框，必须先允许。

```python
import ansylab

for port in ansylab.Serial.list():
    print(port)                    # {'name', 'vendorId', 'productId', 'deviceName', 'ports', 'hasPermission'}

ser = ansylab.Serial(
    baud=115200,
    index=0,                       # Serial.list() 中的序号
    data_bits=8,
    stop_bits=1,
    parity=ansylab.Serial.PARITY_NONE,
    flow=ansylab.Serial.FLOW_NONE,
)
err = ser.open()                   # 返回空串表示成功
if err:
    raise RuntimeError("串口打开失败: " + err)

try:
    ser.write("AT+RST\r\n")        # 接受 str 或 bytes
    while ansylab.running():
        data = ser.read(256)       # 非阻塞，没数据返回 b""
        if data:
            print("RX:", data)
        ansylab.sleep(0.01)
finally:
    ser.close()
```

**按行读取与整包读取**

以下两个片段在 `ser.open()` 成功后使用。可放到上例的 `try` 内，替换原有读写循环。

```python
ser.write("GET DATA\n")
line = ser.read_line(timeout_ms=1000, max_bytes=4096)   # 到首个换行、超时或上限为止，含换行
packet = ser.read_until(timeout_ms=200, max_bytes=2048) # 读到暂时没有新数据或超时

ser.write_line("hello")                                 # 追加换行后写入
text = ser.read_text(256)                               # 读并 UTF-8 解码
```

**控制线与统计**

```python
print(ser.available)               # 尚未读走的字节数
print(ser.stats())                 # open/name/rx/tx/pending/error 等
print(ser.ctrl_lines)              # (dtr, rts) 当前电平

ser.set_dtr(True)                  # 不少开发板用 DTR 做复位
ser.set_rts(True)
ser.flush_input()                  # 丢弃已缓存的输入

tail = ser.close_and_drain()       # 关闭并取回尚未读取的字节（含 read_line 预读部分）
```

**接口与参数**

| 成员 | 说明 |
|---|---|
| `ansylab.Serial.list()` / `describe()` | 设备列表（`name`、`vendorId`、`productId`、`deviceName`、`ports`、`hasPermission`）/ 多行文本 |
| `ansylab.Serial(baud=115200, index=0, data_bits=8, stop_bits=1, parity=0, flow=0)` | 构造参数；`parity`：0 无 / 1 奇 / 2 偶 / 3 标记 / 4 空格；`flow`：0 无 / 1 RTS-CTS / 2 DSR-DTR / 4 XON-XOFF |
| `ser.open(index=None)` | 打开指定 USB 设备的第一个串口，成功返回空串，失败返回错误信息。传入 `index` 会更新对象保存的设备序号 |
| `ser.is_open` / `ser.name` | 是否已打开 / 当前串口名（如 `"CH34x 1a86:7523"`） |
| `ser.write(data)` | 写入 str（UTF-8）或 bytes，返回写入字节数，失败返回 -1 |
| `ser.write_line(text, ending="\n")` | 写一行并追加结尾 |
| `ser.read(max_bytes=256)` | 非阻塞读取，返回 `bytes`，可能为空 |
| `ser.read_text(max_bytes=256, encoding="utf-8")` | 读取并解码，非法字节用 `replace` 兜底 |
| `ser.read_line(timeout_ms=1000, max_bytes=4096)` | 读到首个换行为止，返回含换行的文本；超时或达到上限返回已读部分 |
| `ser.read_until(timeout_ms=1000, max_bytes=4096)` | 持续读到暂时没有新数据，适合收一整包 |
| `ser.available` | 尚未读走的字节数（含 `read_line` 预读部分） |
| `ser.stats()` | 返回统计字典：`open`、`name`、`rx`、`tx`、`pending`、`error` 等 |
| `ser.flush_input()` | 丢弃调用时已缓存的输入 |
| `ser.set_dtr(on)` / `ser.set_rts(on)` | 设置控制线电平，返回空串表示成功 |
| `ser.ctrl_lines` | `(dtr, rts)` 当前电平，读不到时返回 `()` |
| `ser.close()` / `ser.close_and_drain()` | 关闭串口；后者返回尚未读走的字节（含预读缓冲） |

注意：

- `read()` 是非阻塞的，循环里读不到数据时返回 `b""`，不要忙等，搭配 `ansylab.sleep(0.01)`
- `read_line()` 多读的字节留给下一次读取，计入 `available` 和 `stats()["pending"]`
- `stats()["drop"]` 统计应用环形缓冲区覆盖的字节数，不能反映线缆、芯片或驱动丢失的数据
- 插拔设备会触发系统广播，重新调用 `Serial.list()` 即可枚举到新端口
- 脚本结束或异常退出时框架会兜底关闭串口

#### 4.1.7 Bluetooth 蓝牙

AnsyLab 同时支持**经典蓝牙 SPP 串口**与 **BLE GATT**，两者共用设备扫描与权限申请。首次扫描或连接时才会请求附近的设备权限；Android 11 及以下会请求定位权限用于扫描。蓝牙关闭时会在界面弹出系统开启确认框。

```python
import ansylab

# 同时扫描 BLE 和经典蓝牙（返回 name/address/rssi/type/bonded）
for item in ansylab.Bluetooth.scan(duration=4.0):
    print(item["type"], item["address"], item["name"], item["rssi"])

# 经典蓝牙 SPP：HC-05/06、ESP32 SPP 等
with ansylab.BluetoothSerial("24:62:AB:EF:AD:36", secure=False) as spp:
    spp.write("PING\r\n")
    print(spp.read_line(timeout_ms=2000))

# BLE UART 预设：nus（Nordic UART）或 ffe0 / hm10（服务 FFE0、特征 FFE1）
with ansylab.BleUart("24:62:AB:EF:AD:36", preset="nus", auto_reconnect=True) as uart:
    uart.write("PING")
    print(uart.read(64, timeout_ms=1000))

# 通用 BLE：按特征 UUID 读写与订阅通知
with ansylab.Ble("24:62:AB:EF:AD:36") as ble:
    ble.request_mtu(247)
    ble.subscribe("6E400003-B5A3-F393-E0A9-E50E24DCCA9E", True)
    ble.write("6E400002-B5A3-F393-E0A9-E50E24DCCA9E", b"hello")
    data = ble.recv(64, timeout_ms=1000)
```

**扫描、配对与设备列表**

| 成员 | 说明 |
|---|---|
| `ansylab.Bluetooth.available()` / `enabled()` | 是否有蓝牙适配器 / 蓝牙是否开启 |
| `ansylab.Bluetooth.scan(duration=5.0, service_uuids=None, name_prefix="")` | 同时扫描 BLE 与经典蓝牙，默认 5 秒（0.2–30 秒）；返回 `[{"name", "address", "rssi", "type", "bonded"}]`，`type` 为 `ble` / `classic` / `dual`；`service_uuids` 仅用于 BLE 扫描过滤 |
| `ansylab.Bluetooth.list()` | 返回已配对设备（`name` / `address` / `type` / `bonded`） |
| `ansylab.Bluetooth.pair(address, timeout_ms=15000)` | 发起系统配对并等待完成，可能需要在系统弹窗中确认 |

**经典蓝牙串口：`ansylab.BluetoothSerial`**

```python
spp = ansylab.BluetoothSerial(
    "24:62:AB:EF:AD:36",
    service_uuid="00001101-0000-1000-8000-00805F9B34FB",
    secure=True,
    timeout_ms=10000,
)
spp.open()
spp.write("AT\r\n")
print(spp.read(256, timeout_ms=1000))
spp.close()
```

| 成员 | 说明 |
|---|---|
| `ansylab.BluetoothSerial(address, service_uuid=SPP_UUID, secure=True, timeout_ms=10000)` | `address` 为 `AA:BB:CC:DD:EE:FF`；`secure=False` 使用不加密 RFCOMM（适合未配对且允许不安全连接的模块）；支持 `with` |
| `spp.open(timeout_ms=None)` / `spp.close()` | 连接 / 断开；打开失败抛 `RuntimeError`，权限问题抛 `PermissionError` |
| `spp.is_open` / `spp.available` / `spp.last_error` | 是否已连接 / 尚未读取的字节数 / 最近错误 |
| `spp.write(data)` / `spp.write_line(text, ending="\n")` | 发送 `str`（UTF-8）或 `bytes`，返回写入字节数 |
| `spp.read(max_bytes=256, timeout_ms=0)` | 读取字节；`timeout_ms=0` 非阻塞，`>0` 最多等待指定毫秒；连接断开时抛 `RuntimeError` |
| `spp.read_text(...)` / `spp.read_line(timeout_ms=1000, max_bytes=4096)` / `spp.read_until(...)` | 文本读取、到换行为止（含换行）、读到暂时无新数据 |
| `spp.reconnect(timeout_ms=None)` | 关闭后使用相同参数重新连接 |
| `spp.flush_input()` / `spp.stats()` | 丢弃缓存输入 / 统计字典（`connected`、`available`、`rx`、`tx`、`pending`、`error` 等） |

**BLE GATT：`ansylab.Ble`**

```python
ble = ansylab.Ble("24:62:AB:EF:AD:36", auto_reconnect=True)
ble.connect(timeout_ms=10000)
for svc in ble.services():
    print(svc["uuid"], [(c["uuid"], c["properties"]) for c in svc["characteristics"]])
print("MTU:", ble.request_mtu(247))
ble.subscribe("6E400003-B5A3-F393-E0A9-E50E24DCCA9E")
ble.write("6E400002-B5A3-F393-E0A9-E50E24DCCA9E", b"hello", response=True)
print(ble.recv(64, timeout_ms=1000))
ble.close()
```

| 成员 | 说明 |
|---|---|
| `ansylab.Ble(address, timeout_ms=10000, auto_reconnect=False)` | BLE 设备对象；支持 `with`（进入时自动连接） |
| `ble.connect(timeout_ms=None)` / `ble.open(...)` / `ble.disconnect()` / `ble.close()` | 连接并完成 GATT 服务发现 / 断开释放；连接失败会抛出 `RuntimeError` |
| `ble.is_connected` / `ble.mtu` / `ble.last_error` | 是否已连接 / 当前协商 MTU（初始 23） / 最近错误 |
| `ble.services()` | 返回服务和特征列表，特征属性为 `read`、`write`、`write_no_response`、`notify`、`indicate` 等名称列表 |
| `ble.request_mtu(mtu=247, timeout_ms=2000)` | 协商 MTU（23–517），返回实际协商值 |
| `ble.read(uuid, timeout_ms=2000)` | 读取特征值，返回 `bytes` |
| `ble.write(uuid, data, response=True, timeout_ms=2000)` | 写特征值；单包长度不能超过 `mtu - 3`，超出抛 `RuntimeError` |
| `ble.subscribe(uuid, enable=True, timeout_ms=2000)` / `ble.unsubscribe(uuid)` | 通过 CCCD 开启 / 关闭 notify 或 indicate |
| `ble.recv(max_bytes=256, timeout_ms=0, characteristic=None)` | 从通知缓冲读取字节；只订阅一个特征时可省略 `characteristic` |
| `ble.reconnect(timeout_ms=None)` | 断开后重新连接并重新发现服务 |

**BLE UART 封装：`ansylab.BleUart`**

`BleUart` 是 `Ble` 的子类，把 UART 服务封装成类似串口的读写接口。内置预设：

| `preset` | 服务 UUID | 写特征 UUID | 通知特征 UUID |
|---|---|---|---|
| `"nus"`（默认） | `6E400001-B5A3-F393-E0A9-E50E24DCCA9E` | `6E400002-B5A3-F393-E0A9-E50E24DCCA9E` | `6E400003-B5A3-F393-E0A9-E50E24DCCA9E` |
| `"ffe0"` / `"hm10"` | `0000FFE0-0000-1000-8000-00805F9B34FB` | `0000FFE1-0000-1000-8000-00805F9B34FB` | `0000FFE1-0000-1000-8000-00805F9B34FB` |

也可以设置 `preset=None` 并显式传入 `service_uuid`、`write_uuid`、`notify_uuid`。

```python
uart = ansylab.BleUart("24:62:AB:EF:AD:36", preset="ffe0", auto_reconnect=True)
uart.connect(mtu=247)              # 连接并自动订阅通知；mtu 可省略
uart.write("hello")                # 默认按当前 MTU 负载自动分包、无响应写
print(uart.read(64, timeout_ms=1000))
uart.close()
```

| 成员 | 说明 |
|---|---|
| `ansylab.BleUart(address, preset="nus", service_uuid=None, write_uuid=None, notify_uuid=None, timeout_ms=10000, auto_reconnect=False)` | 创建 BLE UART 对象；`auto_reconnect=True` 时，下次读写发现连接断开会自动重连并重新订阅通知 |
| `uart.connect(timeout_ms=None, mtu=None)` | 连接并自动订阅 `notify_uuid`；传入 `mtu` 时先协商 MTU |
| `uart.write(data, response=False, timeout_ms=2000, chunk=True)` | 发送 `str` / `bytes`，默认按 `mtu - 3` 自动分包；返回发送总字节数 |
| `uart.read(max_bytes=256, timeout_ms=0)` / `read_text` / `read_line` / `read_until` | 从通知缓冲读取，支持行读取与预读残留 |
| `uart.flush_input()` | 丢弃通知缓冲与待读数据 |
| `uart.reconnect()` / `uart.close()` | 重新连接并恢复通知 / 断开释放 |

注意：

- 权限只在首次扫描或连接时申请；拒绝抛 `PermissionError`，超时抛 `TimeoutError`。Android 12 及以上使用 `BLUETOOTH_SCAN` / `BLUETOOTH_CONNECT`（扫描声明 `neverForLocation`），Android 11 使用定位权限扫描。
- 同一时刻只保留一个蓝牙连接：打开新的 `BluetoothSerial` / `Ble` / `BleUart` 会自动关闭上一个连接，旧对象的操作会抛出 `RuntimeError`。
- `BleUart.write()` 的 `response=False` 为无响应写，吞吐更高但不保证对端逐包确认；需要确认时传 `response=True`。
- `Ble` 连接失败时若返回 GATT 133 会自动重试一次；BLE 服务发现、读写、订阅和 MTU 操作均有超时保护。
- 切页、按返回键或脚本异常退出时，框架会自动关闭蓝牙连接；使用 `with` 可确保离开代码块时立即释放。

## 5. GUI API

界面是一棵以 `ansylab.root` 为根的布局树。用 `addWidget()` 放入控件，用 `addLayout()` 嵌套布局。位置和大小由布局和伸缩权重 `stretch` 决定。首次创建 `VideoWidget()` 时，若未指定 `parent`，它会自动挂到根布局。随后可以把它移入其他布局。

```python
import ansylab
from ansylab import VBoxLayout, HBoxLayout, Label, Slider, PushButton, VideoWidget, Horizontal

page = VBoxLayout()
page.addWidget(VideoWidget(), 1)          # stretch=1：占满剩余高度

row = HBoxLayout()
row.addWidget(Label("阈值"))
slider = Slider(Horizontal, minimum=0, maximum=100, value=30)
row.addWidget(slider, 1)
page.addLayout(row)

page.addWidget(PushButton("确定"))
ansylab.root.addLayout(page, 1)           # 根布局本身就是 VBoxLayout
ansylab.exec_()
```

本章示例可分别放入 `main.py`。只演示控件创建或读写的片段省略了事件循环。要让界面持续响应，在脚本末尾调用一次 `ansylab.exec_()`。已有 `while ansylab.running()` 循环的程序无需再调用。

构造布局或控件时可以直接传 `parent`。例如 `VBoxLayout(box)` 等价于 `box.setLayout(VBoxLayout())`，`Label("x", parent=row)` 创建后立即加入 `row`。网格和表单需要指定行列或字段，请显式使用 `grid.addWidget()` 或 `form.addRow()`。

**方向与对齐常量**

| 常量 | 值 | 用于 |
|---|---|---|
| `ansylab.Horizontal` | `0` | `Slider`、`Splitter` 水平方向 |
| `ansylab.Vertical` | `1` | `Slider`、`Splitter` 垂直方向 |
| `ansylab.AlignLeft` / `AlignCenter` / `AlignRight` | `0` / `1` / `2` | `Label.setAlignment()` |
| `ansylab.ScaleFit` / `ScaleCrop` / `ScaleStretch` | `0` / `1` / `2` | `VideoWidget.setScaleMode()` |

**控件与布局的通用规则**

| 规则 | 说明 |
|---|---|
| `stretch` 是伸缩权重 | `addWidget(view, 1)` 让控件参与分配剩余空间；不放视频时用 `addStretch(1)` 占位 |
| 尺寸由布局决定 | 控件默认自适应；需要固定时用 `setFixedHeight()` / `setFixedSize()` 等 |
| 高频更新就地赋值 | 循环里用 `setText()` / `setValue()`，不要反复增删控件 |
| 修改树上结构会重建 | `addWidget()` / `remove()` 会触发整棵页面重建，打断拖动，不要放在每帧循环里 |
| 事件派发需要循环 | `while ansylab.running(): ... ansylab.sleep(...)` 或 `ansylab.exec_()` 会自动派发 `connect` 过的信号 |

### 5.1 布局与容器

| 类 | 类型 | 用途 | 关键方法 |
|---|---|---|---|
| `VBoxLayout(parent=None, spacing=None, margins=None)` | 布局 | 垂直排列，页面根布局 `ansylab.root` 也是它 | `addWidget(w, stretch=0)`、`addLayout(l, stretch=0)`、`addStretch(k)`、`insertWidget(i, w, stretch=0)`、`removeWidget(w)`、`setStretch(i, k)`、`setSpacing(px)`、`setContentsMargins(l, t, r, b)` |
| `HBoxLayout(parent=None, spacing=None, margins=None)` | 布局 | 水平排列 | 同上，方向为水平 |
| `GridLayout(parent=None, spacing=None, margins=None)` | 布局 | 按行列网格摆放 | `addWidget(w, row, col, rowSpan=1, colSpan=1)`、`addLayout(l, row, col, ...)`、`addStretch(row, col, ...)`、`setColumnStretch(col, k)`、`setRowStretch(row, k)`、`removeWidget(w)` |
| `FormLayout(parent=None, spacing=None, margins=None)` | 布局 | 表单：每行「标签 \| 字段」 | `addRow(label, field)`、`addRow(widget)` 整行铺满、`insertRow(i, label, field)`、`removeRow(i)` |
| `StackedLayout(parent=None, spacing=None, margins=None)` | 布局 | 堆叠布局，一次只显示一页 | `addWidget(w)`、`addLayout(l)`、`removeWidget(w)`、`setCurrentIndex(i)`、`currentIndex()`、`setCurrentWidget(w)` |
| `Widget(parent=None, label="")` | 容器 | 通用容器控件，可 `setLayout()` 放入子布局；也是所有控件的基类 | `setLayout(layout)`、`layout()`、`remove()` / `deleteLater()`，以及全部通用控件方法 |
| `GroupBox(title="", parent=None)` | 容器 | 带标题的分组，可设为可勾选 | `setTitle(s)`、`title()`、`setCheckable(b)`、`setChecked(b)`、`isChecked()`、`toggled` 信号 |
| `ScrollArea(parent=None, height=None)` | 容器 | 可滚动区域；不设高度时按内容自然撑开 | `setWidget(layout或控件)`、`widget()`、`takeWidget()` |
| `TabWidget(parent=None)` | 容器 | 标签页容器 | `addTab(page, title)`、`insertTab(i, page, title)`、`removeTab(i)`、`clear()`、`setCurrentIndex(i)`、`currentIndex()`、`setTabText(i, text)`、`count()`、`currentChanged` 信号 |
| `StackedWidget(parent=None)` | 容器 | 堆叠容器，一次只显示一个页面 | `addWidget(page)`、`insertWidget(i, page)`、`removeWidget(w)`、`setCurrentIndex(i)`、`currentIndex()`、`count()`、`currentChanged` 信号 |
| `Splitter(orientation=Horizontal, parent=None)` | 容器 | 可伸缩分割容器，子控件按 `stretch` 比例分配 | `addWidget(w, stretch=0)`、`insertWidget(i, w, stretch=0)`、`setStretchFactor(i, k)`、`setOrientation(o)`、`orientation()`、`count()` |

`TabWidget` 和 `StackedWidget` 的页面可以传控件或布局。传入布局时会自动包成页面控件。`StackedLayout` 直接通过 `addLayout()` 放布局，通过 `addWidget()` 放控件。`GroupBox`、`ScrollArea`、`TabWidget`、`StackedWidget`、`Splitter` 都是控件，加入父布局时用 `addWidget()`；布局嵌套用 `addLayout()`。

#### 5.1.1 逐个 API 使用方法

##### VBoxLayout 垂直布局

垂直布局从上到下排列子项。`stretch` 是伸缩权重：`0` 表示按内容高度，大于 `0` 的项按权重瓜分剩余高度；`addStretch(k)` 插入一段空白弹簧。

```python
import ansylab
from ansylab import VBoxLayout, Label, PushButton

page = VBoxLayout(spacing=10, margins=(12, 12, 12, 12))
page.addWidget(Label("标题"))
page.addWidget(Label("内容 A"))
page.addWidget(Label("内容 B"), 1)      # 和下方弹簧分配剩余高度
page.addStretch(1)                       # 弹簧
page.addWidget(PushButton("确定"))
ansylab.root.addLayout(page)
```

| 方法 | 说明 |
|---|---|
| `addWidget(widget, stretch=0)` | 末尾追加控件；可重复添加同一个控件（会移动到新位置） |
| `addLayout(layout, stretch=0)` | 末尾追加子布局 |
| `addStretch(stretch=0)` | 追加空白占位 |
| `insertWidget(index, widget, stretch=0)` | 在指定位置插入控件 |
| `removeWidget(widget)` | 从布局中移除控件（不销毁对象） |
| `setStretch(index, stretch)` | 修改第 `index` 项的伸缩权重 |
| `setSpacing(px)` / `setContentsMargins(l, t, r, b)` | 间距 / 四边内边距 |

##### HBoxLayout 水平布局

`HBoxLayout` 与 `VBoxLayout` 的接口完全相同，只是从左到右排列；`parent`、`stretch`、`addStretch()` 的语义一致。

```python
import ansylab
from ansylab import HBoxLayout, Label, PushButton

row = HBoxLayout(spacing=8)
row.addWidget(Label("相机"), 1)          # 占据剩余宽度
row.addWidget(Label("已连接"))
row.addWidget(PushButton("停止"))
ansylab.root.addLayout(row)

# 并排的两个摇杆：HBoxLayout + 两个 Joystick
sticks = HBoxLayout()
sticks.addWidget(ansylab.Joystick(label="左"), 1)
sticks.addWidget(ansylab.Joystick(label="右"), 1)
ansylab.root.addLayout(sticks, 1)
```

##### GridLayout 网格布局

按 `(row, col)` 坐标摆放控件，起点为 `(0, 0)`；`rowSpan` / `colSpan` 让控件跨多行多列。列宽 / 行高默认按内容，`setColumnStretch()` / `setRowStretch()` 让某一列或行参与剩余空间分配。

```python
import ansylab
from ansylab import GridLayout, Label, LineEdit

grid = GridLayout(spacing=6)
grid.addWidget(Label("通道"), 0, 0)
grid.addWidget(Label("数值"), 0, 1)
grid.addWidget(Label("单位"), 0, 2)

grid.addWidget(Label("X"), 1, 0)
grid.addWidget(LineEdit("1.25"), 1, 1)
grid.addWidget(Label("m/s²"), 1, 2)

grid.addWidget(Label("Y"), 2, 0)
grid.addWidget(LineEdit("-0.50"), 2, 1)
grid.addWidget(Label("m/s²"), 2, 2)

grid.setColumnStretch(1, 1)             # 第 1 列（下标从 0 开始）占满剩余宽度
ansylab.root.addLayout(grid)

# 跨列：标题横跨 2 列
title = Label("传感器")
grid.addWidget(title, 3, 0, 1, 2)       # row=3, col=0, rowSpan=1, colSpan=2
```

##### FormLayout 表单布局

每行左侧是标签文字、右侧是字段控件；也可以只传一个控件让该行整行铺满。标签可传字符串或临时 `Label`。传入 `Label` 时只取文字，随后会移除该控件。

```python
import ansylab
from ansylab import FormLayout, LineEdit, ComboBox, CheckBox, PushButton

form = FormLayout(spacing=8)
form.addRow("账号", LineEdit(placeholder="请输入账号"))
form.addRow("模式", ComboBox(items=["快速", "精确"]))
form.addRow("启用日志", CheckBox("记录每一帧"))
form.addRow(PushButton("登录"))           # 整行铺满
ansylab.root.addLayout(form)

# 等价写法：标签传 Label
form.addRow(ansylab.Label("备注"), LineEdit())
```

| 方法 | 说明 |
|---|---|
| `addRow(label, field)` | 追加一行「标签 \| 字段」；`field` 可以是控件或布局 |
| `addRow(widget)` | 只有一项：整行铺满 |
| `insertRow(index, label, field)` | 在指定行插入 |
| `removeRow(index)` | 删除指定行 |

##### StackedLayout 堆叠布局

同一个位置叠放多页，只显示 `currentIndex` 指向的那一页；页面可以是控件或布局（用 `addLayout()`）。它和 `StackedWidget` 一样没有标签栏，需要脚本控制换页。

```python
import ansylab
from ansylab import StackedLayout, VBoxLayout, Label, PushButton

page1 = VBoxLayout()
page1.addWidget(Label("第一页"))
page2 = VBoxLayout()
page2.addWidget(Label("第二页"))

stack = StackedLayout()
stack.addLayout(page1)
stack.addLayout(page2)
stack.setCurrentIndex(0)

next_btn = PushButton("下一页")
next_btn.clicked.connect(lambda: stack.setCurrentIndex((stack.currentIndex() + 1) % 2))

ansylab.root.addLayout(stack, 1)
ansylab.root.addWidget(next_btn)
ansylab.exec_()
```

##### Widget 通用容器

`Widget` 是所有控件的基类，同时也是最轻量的通用容器：用 `setLayout()` 装入一个子布局，自身作为普通控件加入父布局。需要把一组控件当作一个整体控制显隐、启用或位置时用它。

```python
import ansylab
from ansylab import Widget, VBoxLayout, Label, Switch

box = Widget()
inner = VBoxLayout(box)                  # 等价于 box.setLayout(inner)
inner.setContentsMargins(12, 12, 12, 12)
inner.setSpacing(8)
inner.addWidget(Label("传感器组合"))
inner.addWidget(Switch("启用", checked=True))

print(box.layout() is inner)             # True
ansylab.root.addWidget(box)
ansylab.root.addStretch(1)

# box.hide() / box.setEnabled(False) 会同时作用于内部所有子控件
```

##### GroupBox 分组框

带标题的分组框，内部用 `setLayout()` 或把 `GroupBox` 传给布局构造函数来放内容。调用 `setCheckable(True)` 后会显示勾选框：未勾选时内部子控件全部不可用，并发出 `toggled(bool)` 信号。

```python
import ansylab
from ansylab import GroupBox, FormLayout, ComboBox, Switch

box = GroupBox("串口参数")
form = FormLayout(box)                   # 等价于 box.setLayout(FormLayout())
form.addRow("波特率", ComboBox(items=["9600", "115200", "921600"], index=1))
form.addRow("自动重连", Switch(checked=True))
ansylab.root.addWidget(box)

# 可勾选分组框
box.setCheckable(True)
box.setChecked(True)
box.toggled.connect(lambda on: print("分组启用" if on else "分组禁用"))
print(box.title())                       # "串口参数"
ansylab.exec_()
```

| 方法 | 说明 |
|---|---|
| `setTitle(s)` / `title()` | 设置 / 读取标题 |
| `setCheckable(b)` / `isCheckable()` | 是否显示勾选框 |
| `setChecked(b)` / `isChecked()` | 勾选状态；未勾选时内部控件不可用 |
| `box.toggled` | 信号：状态变化时回调 `bool` |

##### ScrollArea 滚动区域

用 `setWidget()` 放入一个控件或布局，也可用 `VBoxLayout(scroll)` 直接挂入布局。手机端默认按内容撑开，网页端默认最大高度为 220 px。显式设置 `height` 后，内容超过可视区域时可在区域内部滚动。

```python
import ansylab
from ansylab import ScrollArea, VBoxLayout, CheckBox

scroll = ScrollArea(height=140)
inner = VBoxLayout(scroll)               # 等价于 scroll.setWidget(inner)
for i in range(12):
    inner.addWidget(CheckBox("选项 %d" % (i + 1)))
ansylab.root.addWidget(scroll)

# 取回内容：content = scroll.takeWidget()
```

| 方法 | 说明 |
|---|---|
| `ScrollArea(parent=None, height=None)` | `height` 指定滚动区域高度，手机端单位为 dp |
| `setWidget(layout或控件)` | 设置唯一内容，旧内容会被移除 |
| `widget()` | 读取当前内容 |
| `takeWidget()` | 取出内容并解除挂接 |

##### TabWidget 标签页

顶部标签栏 + 内容区，点击标签切换页面。`addTab(page, title)` 的 `page` 可以是布局、`Widget` 或其他容器控件；切换时发出 `currentChanged(int)` 信号。

```python
import ansylab
from ansylab import TabWidget, VBoxLayout, Label, Plot, Joystick

layout_page = VBoxLayout()
layout_page.addWidget(Label("布局页"))

plot_page = VBoxLayout()
plot_page.addWidget(Plot(channels=2), 1)

tabs = TabWidget()
tabs.addTab(layout_page, "布局")
tabs.addTab(plot_page, "图表")
tabs.addTab(Joystick(), "摇杆")
tabs.currentChanged.connect(lambda i: print("切换到第 %d 页" % i))
tabs.setCurrentIndex(0)
ansylab.root.addWidget(tabs, 1)
ansylab.exec_()
```

| 方法 | 说明 |
|---|---|
| `addTab(page, title)` / `insertTab(i, page, title)` | 追加 / 插入标签页，返回下标 |
| `removeTab(i)` / `clear()` | 删除 / 清空，删除当前页时自动调整当前页 |
| `count()` / `widget(i)` / `indexOf(w)` | 查询页数与页面 |
| `setCurrentIndex(i)` / `currentIndex()` | 切换 / 读取当前页 |
| `setCurrentWidget(w)` / `currentWidget()` | 按控件切换 / 读取 |
| `setTabText(i, text)` / `tabText(i)` | 修改 / 读取标签文字 |
| `tabs.currentChanged` | 信号，回调参数为新的下标 |

##### StackedWidget 堆叠容器

一次只显示一个页面，没有标签栏，常用于配合按钮或列表做向导、分页视图。页面可以是布局或控件；切换时发出 `currentChanged(int)` 信号。

```python
import ansylab
from ansylab import StackedWidget, VBoxLayout, Label, PushButton

def make_page(text):
    page = VBoxLayout()
    page.addWidget(Label(text))
    return page

stack = StackedWidget()
stack.addWidget(make_page("第 1 步：连接设备"))
stack.addWidget(make_page("第 2 步：选择模型"))
stack.addWidget(make_page("第 3 步：开始运行"))
stack.setCurrentIndex(0)

prev_btn = PushButton("上一步")
next_btn = PushButton("下一步")
prev_btn.clicked.connect(lambda: stack.setCurrentIndex(max(0, stack.currentIndex() - 1)))
next_btn.clicked.connect(lambda: stack.setCurrentIndex(min(stack.count() - 1, stack.currentIndex() + 1)))

row = ansylab.HBoxLayout()
row.addWidget(prev_btn)
row.addWidget(next_btn)
ansylab.root.addWidget(stack, 1)
ansylab.root.addLayout(row)
ansylab.exec_()
```

##### Splitter 分割容器

把两个或多个控件按 `stretch` 比例排在一起。用 `setStretchFactor()` 调整比例，目前没有可拖动的分隔条。默认水平排列（左右分布），`setOrientation(Vertical)` 改为上下分布；子控件是普通控件，用 `addWidget()` 加入。

```python
import ansylab
from ansylab import Splitter, Label

split = Splitter(ansylab.Horizontal)
split.addWidget(Label("左侧：曲线"), 1)
split.addWidget(Label("右侧：参数"), 2)   # 宽度按 1:2 分配
ansylab.root.addWidget(split, 1)

# 上下分割
split.setOrientation(ansylab.Vertical)
print(split.orientation())                # 1
split.setStretchFactor(0, 1)              # 修改第 0 个子项的权重
```

### 5.2 控件

可显示的控件都继承自 `Widget`，`Pixmap` 是图片数据对象。控件值由界面同步，脚本可直接读取。各类的 `parent` 参数位置不同，建议用关键字传入初值和标题。

| 类 | 说明 | 主要读取 | 主要写入 / 方法 | 信号 |
|---|---|---|---|---|
| `Label(text="")` | 只读文字 / 图片 | `.text()`、`.pixmap()` | `.setText(s)`、`.setAlignment(AlignLeft/AlignCenter/AlignRight)`、`.setPixmap(Pixmap/ndarray/PNG字节)`、`.clear()` | — |
| `Header(text="")` | 加粗小标题 | `.text()` | `.set(s)` / `.setText(s)` | — |
| `Divider()` | 分隔线 | — | — | — |
| `PushButton(text="")` | 按钮，可设为可勾选 | `.text()`、`.isChecked()`、`.isCheckable()` | `.setText(s)`、`.setCheckable(b)`、`.setChecked(b)`、`.toggle()`、`.click()` | `clicked`、`toggled(bool)` |
| `CheckBox(text="", parent=None, checked=False)` | 复选框 | `.isChecked()`、`.checkState()` | `.setChecked(b)`、`.setCheckState(0/2)`、`.click()` | `toggled(bool)`、`stateChanged(int)` |
| `RadioButton(text="", parent=None, checked=False)` | 单选框，同容器内自动互斥 | `.isChecked()` | `.setChecked(b)`、`.setGroup("名字")` | `toggled(bool)` |
| `Switch(text="", checked=False)` | 滑动开关 | `.isChecked()` | `.setChecked(b)` | `toggled(bool)` |
| `Slider(orientation=Horizontal, parent=None, minimum=0, maximum=100, value=0, step=1)` | 滑块（水平 / 垂直，可反向） | `.value()`、`.minimum()`、`.maximum()`、`.singleStep()`、`.invertedAppearance()` | `.setValue(v)`、`.setRange(a,b)`、`.setSingleStep(s)`、`.setInvertedAppearance(b)`、`.setOrientation(o)` | `valueChanged(float)`、`sliderMoved(float)` |
| `SpinBox(parent=None, minimum=0, maximum=99, value=0, step=1, decimals=-1)` | 整数步进框（− / +） | `.value()`、`.prefix()`、`.suffix()`、`.wrapping()` | `.setValue(v)`、`.setRange`、`.setPrefix(s)`、`.setSuffix(s)`、`.setWrapping(b)` | `valueChanged(int)` |
| `DoubleSpinBox(parent=None, minimum=0.0, maximum=99.99, value=0.0, step=0.1, decimals=2)` | 浮点步进框 | `.value()`、`.decimals()` | `.setValue(v)`、`.setDecimals(n)`、`.setRange`、`.setPrefix`、`.setSuffix` | `valueChanged(float)` |
| `Dial(parent=None, minimum=0, maximum=100, value=0, step=1)` | 圆形旋钮（相对角度拖动） | `.value()`、`.wrapping()`、`.notchesVisible()` | `.setValue(v)`、`.setNotchesVisible(b)`、`.setWrapping(b)`、`.setRange` | `valueChanged(float)` |
| `LCDNumber(digits=4)` | 数码管数字（10/16/8/2 进制） | `.value()`、`.intValue()`、`.digitCount()`、`.mode()` | `.display(v)` / `.setValue(v)`、`.setDigitCount(n)`、`.setMode(k)` / `.setHexMode()` 等 | — |
| `Gauge(title="", minimum=0, maximum=100, value=0, unit="", decimals=1)` | 半圆仪表盘 | `.value()`、`.minimum()`、`.maximum()`、`.unit()`、`.decimals()` | `.setValue(v)`、`.setRange(lo,hi)`、`.setUnit(s)`、`.setDecimals(n)` | 只读 |
| `Sparkline(title="", minimum=0, maximum=100, value=0, unit="", decimals=1)` | 最近 60 点的趋势线，参数同 `Gauge` | 同上 + `.points()` | 同上 + `.clear()` 清历史保留当前读数 | 只读 |
| `ProgressBar(parent=None, minimum=0, maximum=100, value=0)` | 进度条，可显示百分比 / 忙状态 | `.value()`、`.format()`、`.isIndeterminate()` | `.setValue(v)`、`.setRange`、`.setFormat("%p"/"%v"/"%m")`、`.setTextVisible(b)`、`.setIndeterminate(b)`、`.reset()` | — |
| `ComboBox(parent=None, items=None, index=0)` | 下拉框 | `.currentIndex()`、`.currentText()`、`.items()`、`.count()` | `.addItem(s)`、`.addItems(l)`、`.insertItem(i,s)`、`.removeItem(i)`、`.setCurrentText(s)`、`.clear()` | `currentIndexChanged(int)`、`currentTextChanged(str)`、`activated(int)` |
| `ListWidget(parent=None, max_height=None)` | 列表（不设高度时按内容撑开） | `.currentRow()`、`.currentItem()`、`.items()`、`.count()` | `.addItem(s)`、`.addItems(l)`、`.insertItem(i,s)`、`.takeItem(i)`、`.removeItem(i)`、`.setCurrentRow(i)`、`.clear()` | `currentRowChanged(int)`、`itemClicked(int)` |
| `TableWidget(rows=0, cols=0, parent=None, max_height=None)` | 表格 | `.rowCount()`、`.columnCount()`、`.item(r,c)` | `.setItem(r,c,text)`、`.setCellText(r,c,text)`、`.insertRow/removeRow`、`.insertColumn/removeColumn`、`.takeItem(r,c)`、`.setHorizontalHeaderLabels(l)`、`.setRowCount`、`.setColumnCount`、`.clear()` | — |
| `LineEdit(text="", parent=None, placeholder="")` | 单行输入 | `.text()`、`.placeholderText()`、`.maxLength()`、`.isReadOnly()`、`.submitted` | `.setText(s)`、`.setPlaceholderText(s)`、`.setMaxLength(n)`、`.setEchoMode(LineEdit.Normal/Password/NoEcho/PasswordEchoOnEdit)`、`.setReadOnly(b)`、`.clear()` | `textChanged(str)`、`textEdited(str)`、`returnPressed` |
| `TextEdit(text="", parent=None, max_height=None, placeholder="")` / `PlainTextEdit` | 多行输入，带「确定」按钮 | `.toPlainText()`、`.submitted` | `.setPlainText(s)`、`.setPlaceholderText(s)`、`.setReadOnly(b)`、`.append(s)`、`.clear()` | `editingFinished` |
| `TextBrowser(text="", parent=None, max_height=None)` | 只读多行输出 | `.toPlainText()` | `.setText(s)` / `.setPlainText(s)`、`.append(s)`、`.clear()` | — |
| `Plot(points=200, channels=1, y_min=None, y_max=None, window=0.0, title="")` | 折线图，1–5 条曲线 | `.window_points()`、`.points()` | `.push(*values)`、`.push_many(points)`、`.setPoints(n)`、`.setYRange(lo,hi)`、`.setWindow(sec)`、`.clear()`、`.export_csv(path=None)` | — |
| `ImageWidget(parent=None, height=None, title="")` | 静态图片 | `.pixmap()` | `.setImage(ndarray/PNG字节/Pixmap)`、`.setPixmap(p)`、`.clear()` | — |
| `VideoWidget()` | 视频显示（默认完整显示不裁剪，高度跟随画面比例） | `.scaleMode()` | `.show(frame)`、`.setScaleMode(ScaleFit/ScaleCrop/ScaleStretch)` | — |
| `Joystick(parent=None, label="")` | 单摇杆，返回归一化坐标 | `.x()`、`.y()`、`.value()` | `.set(x, y)` | — |
| `Pixmap(source=None)` | 图片对象，用于 `setPixmap` / `setImage` | `.width()`、`.height()`、`.isNull()` | `.load(source)`、`Pixmap.fromFile(path)`、`.to_png()`、`.save(path)` | — |

说明：

- 类名沿用 PyQt 的命名习惯但**不带 `Q` 前缀**（`QLabel` → `Label`、`QSlider` → `Slider`、`QVBoxLayout` → `VBoxLayout`），方便对照 PyQt 文档
- 所有控件通用的显隐、禁用、尺寸、标题、删除方法见 5.3
- 信号支持 `.connect(slot)` / `.disconnect(slot)`。点击和提交事件可轮询读取，数值变化信号则比较相邻两次轮询的状态
- `SpinBox` 的 `valueChanged` 默认传 `int`，`Slider`、`DoubleSpinBox` 和 `Dial` 传 `float`。`PushButton.clicked`、`LineEdit.returnPressed`、`TextEdit.editingFinished` 不带参数

#### 5.2.1 逐个 API 使用方法

##### Label 文字标签

单行或多行只读文字，支持设置文字对齐，也可以在文字下方显示一张图片（`setPixmap`）。`clear()` 同时清空文字和图片。

```python
import ansylab
from ansylab import Label

title = Label("等待数据…")
title.setAlignment(ansylab.AlignCenter)
ansylab.root.addWidget(title)

title.setText("运行中 %d%%" % 42)
print(title.text())                      # "运行中 42%"

# 显示图片：ndarray / PNG 字节 / Pixmap 都可以
# title.setPixmap(frame)                 # BGR ndarray 会编码为 PNG 后显示
# title.setPixmap(ansylab.Pixmap("/path/to/icon.png"))
# title.clear()
```

##### Header 小标题

加粗的分组标题文字，适合在页面里划分小节。`set()` 和 `setText()` 都能修改标题，其中 `set()` 返回自身，支持链式调用。

```python
import ansylab
from ansylab import Header

title = Header("参数设置")
title.set("运行参数")
print(title.text())                      # "运行参数"
ansylab.root.addWidget(title)
```

##### Divider 分隔线

一条水平分隔线，没有参数和方法，用 `addWidget()` 放入布局即可；也可以事后 `hide()` / `show()` 控制显隐。

```python
import ansylab
from ansylab import Divider, Label

ansylab.root.addWidget(Label("采集设置"))
ansylab.root.addWidget(Divider())
ansylab.root.addWidget(Label("输出"))
```

##### PushButton 按钮

普通按钮或可勾选按钮。`clicked` 记录两次轮询之间是否点过，连续点击可能合并。可以连接槽函数，也可用 `if btn.clicked:` 读取一次并清零。可勾选按钮用 `setCheckable(True)`，点击会翻转 `isChecked()` 并发出 `toggled(bool)`。

```python
import ansylab
from ansylab import PushButton

count = 0
def on_click():
    global count
    count += 1
    btn.setText("已点击 %d 次" % count)

btn = PushButton("点我")
btn.clicked.connect(on_click)
ansylab.root.addWidget(btn)

# 可勾选按钮：类似开关式命令
mode = PushButton("连续采集")
mode.setCheckable(True)
mode.setChecked(True)
mode.toggled.connect(lambda on: print("连续采集:", on))
ansylab.root.addWidget(mode)

mode.click()       # 程序模拟一次点击，变为未选中
btn.click()
ansylab.exec_()
```

##### CheckBox 复选框

独立勾选控件，可以同时勾选多个。`toggled(bool)` 在状态变化时触发，`stateChanged(int)` 的参数是 `0`（未勾选）或 `2`（已勾选）；`checkState()` 读取同样的值。`click()` 可在脚本里模拟点击。

```python
import ansylab
from ansylab import CheckBox

cb = CheckBox("启用滤波", checked=True)
cb.toggled.connect(lambda on: print("滤波:", on))
cb.stateChanged.connect(lambda state: print("stateChanged:", state))
ansylab.root.addWidget(cb)

print(cb.isChecked(), cb.checkState())   # True 2
cb.click()                               # 程序切换为未勾选
ansylab.process_events()                 # 先派发此次变化，再恢复勾选
cb.setChecked(True)
ansylab.exec_()
```

##### RadioButton 单选按钮

一组选项里只能选中一个。默认按所属容器自动分组：放在同一个 `GroupBox`、`Widget` 或根布局下的 `RadioButton` 自动互斥；需要自定义分组时调用 `setGroup("组名")`。

```python
import ansylab
from ansylab import RadioButton, GroupBox, VBoxLayout

box = GroupBox("分辨率")
col = VBoxLayout(box)

low = RadioButton("640×480")
mid = RadioButton("1280×720", checked=True)
high = RadioButton("1920×1080")
for r in (low, mid, high):
    col.addWidget(r)
    r.toggled.connect(lambda on, name=r.text(): on and print("选中", name))

ansylab.root.addWidget(box)

# 手动分组（两组互不影响）
r1, r2 = RadioButton("A"), RadioButton("B")
for r in (r1, r2):
    r.setGroup("group1")                 # 传空字符串恢复自动分组
    col.addWidget(r)
r1.setChecked(True)
ansylab.exec_()
```

##### Switch 滑动开关

外观为滑动开关的布尔控件，接口只有 `isChecked()` / `setChecked()` 和 `toggled(bool)` 信号；用法与 `CheckBox` 相同，适合表示「开 / 关」状态。

```python
import ansylab
from ansylab import Switch

sw = Switch("自动重连", checked=True)
sw.toggled.connect(lambda on: print("自动重连:", on))
ansylab.root.addWidget(sw)

sw.setChecked(False)
ansylab.exec_()
```

##### Slider 滑块

数值滑块，方向为 `Horizontal` / `Vertical`，支持小数范围与步长。`valueChanged(float)` 在值变化时触发；`setInvertedAppearance(True)` 让值越大滑块越靠左（手机端垂直时越靠下）。`setValue()` 会自动夹到量程内。

```python
import ansylab
from ansylab import Slider, Horizontal, Vertical

slider = Slider(Horizontal, minimum=0, maximum=100, value=30, step=1)
slider.valueChanged.connect(lambda v: print("水平:", v))
ansylab.root.addWidget(slider)

vert = Slider(Vertical, minimum=0, maximum=10, value=4.0, step=0.5)
ansylab.root.addWidget(vert)

slider.setRange(0, 255)
slider.setValue(128)
slider.setInvertedAppearance(True)      # 值越小越靠右
ansylab.exec_()
```

##### SpinBox 整数步进框

带 − / + 按钮的整数输入框，支持 `setRange`、`setSingleStep`、`setPrefix`、`setSuffix`、`setWrapping`（到达边界后循环回另一端）。默认 `valueChanged` 回调参数为整数。

```python
import ansylab
from ansylab import SpinBox

spin = SpinBox(minimum=0, maximum=100, value=30, step=5)
spin.setPrefix("阈值 ")
spin.setSuffix(" %")
spin.setWrapping(True)
spin.valueChanged.connect(lambda v: print("阈值:", v))
ansylab.root.addWidget(spin)

spin.setValue(95)        # 显示 "阈值 95 %"
print(spin.value())      # 95
ansylab.exec_()
```

##### DoubleSpinBox 浮点步进框

`SpinBox` 的浮点版本：`step` 为浮点步长，`decimals` 控制显示小数位数（构造参数或 `setDecimals()`）。

```python
import ansylab
from ansylab import DoubleSpinBox

spin = DoubleSpinBox(minimum=0.0, maximum=10.0, value=1.5, step=0.1, decimals=2)
spin.setSuffix(" V")
spin.setDecimals(3)
spin.valueChanged.connect(lambda v: print("电压: %.3f" % v))
ansylab.root.addWidget(spin)

print(spin.value(), spin.decimals())     # 1.5 3
ansylab.exec_()
```

##### Dial 圆形旋钮

圆形旋钮，按下后按相对角度拖动（不会因为指针跳到另一侧而突然跳变），支持刻度点 `setNotchesVisible(True)` 和环绕 `setWrapping(True)`。拖到底达到边界时，开启环绕会从另一端继续。

```python
import ansylab
from ansylab import Dial

dial = Dial(minimum=0, maximum=100, value=20, step=1)
dial.setNotchesVisible(True)
dial.setWrapping(False)
dial.valueChanged.connect(lambda v: print("旋钮:", v))
ansylab.root.addWidget(dial)
dial.setValue(65)
ansylab.exec_()
```

##### LCDNumber 数码管数字

数码管风格的数字显示控件，支持十进制、十六进制、八进制、二进制和自定义位数。`display(v)` 与 `setValue(v)` 等价；`intValue()` 返回取整后的值。

```python
import ansylab
from ansylab import LCDNumber

lcd = LCDNumber(digits=6)
lcd.display(42)
ansylab.root.addWidget(lcd)

print(lcd.value(), lcd.intValue())       # 42.0 42

lcd.setHexMode()                          # 也可以 lcd.setMode(LCDNumber.Hex)
lcd.setDigitCount(8)
lcd.setDecMode()

# 常见搭配：滑块联动显示
# slider.valueChanged.connect(lambda v: lcd.display(v))
```

##### Gauge 半圆仪表盘

只读的半圆仪表，显示标题、当前值、单位，支持负数和自定义小数位。量程须满足 `minimum < maximum`，读数自动夹在量程内；`decimals` 取 0–6。它没有信号，由脚本调用 `setValue()` 刷新。

```python
import ansylab
from ansylab import Gauge, Slider, Horizontal

gauge = Gauge("温度", -20, 80, 23.5, "°C", 1)
slider = Slider(Horizontal, minimum=-20, maximum=80, value=23.5, step=0.5)
slider.valueChanged.connect(gauge.setValue)

ansylab.root.addWidget(gauge)
ansylab.root.addWidget(slider)

gauge.setRange(-40, 120)
gauge.setUnit("℃")
gauge.setDecimals(0)
ansylab.exec_()
```

##### Sparkline 趋势线

显示最近 60 个点的迷你折线图，构造参数和 `Gauge` 相同（标题、量程、初始值、单位、小数位）。初始值为第一个点，每次 `setValue(v)` 追加一个点，超过 60 个时移除最旧的点；`points()` 返回历史列表，`clear()` 清空历史但保留当前读数。

```python
import ansylab
from ansylab import Sparkline, Slider, PushButton, Horizontal

trend = Sparkline("提示音频率", 200, 1600, 880, "Hz", 0)
slider = Slider(Horizontal, minimum=200, maximum=1600, value=880, step=10)
reset = PushButton("清空历史")

slider.valueChanged.connect(trend.setValue)
reset.clicked.connect(trend.clear)

ansylab.root.addWidget(trend)
ansylab.root.addWidget(slider)
ansylab.root.addWidget(reset)

print(len(trend.points()), trend.points()[-1])
ansylab.exec_()
```

##### ProgressBar 进度条

显示进度的横条，`setFormat()` 支持 `%p`（百分比）、`%v`（当前值）、`%m`（最大值）三个占位符。`setTextVisible(False)` 隐藏文字，`setIndeterminate(True)` 切换为忙碌动画，`reset()` 把值设回最小值。

```python
import ansylab
from ansylab import ProgressBar

bar = ProgressBar(minimum=0, maximum=100, value=30)
bar.setFormat("%v / %m (%p%)")
bar.setValue(65)
ansylab.root.addWidget(bar)

bar.setFormat("%p%")
bar.setTextVisible(True)

busy = ProgressBar()
busy.setIndeterminate(True)      # 忙碌状态，不显示具体进度
ansylab.root.addWidget(busy)

# 结束时
# bar.reset()
```

##### ComboBox 下拉框

点击整行弹出选项列表。支持增删改选项、按文字查找、读取当前下标与文字；切换时发出 `currentIndexChanged(int)`、`currentTextChanged(str)`、`activated(int)` 信号。`set_items(items, index)` 可一次性替换全部选项。

```python
import ansylab
from ansylab import ComboBox

combo = ComboBox(items=["快速", "精确", "高速"], index=1)
combo.currentIndexChanged.connect(lambda i: print("选中下标:", i))
combo.currentTextChanged.connect(lambda s: print("选中文字:", s))
ansylab.root.addWidget(combo)

combo.addItem("自定义")
combo.setCurrentText("高速")
print(combo.currentIndex(), combo.currentText(), combo.count())   # 2 "高速" 4
combo.removeItem(combo.findText("自定义"))
# combo.clear()                     # 需要清空时再调用
ansylab.exec_()
```

##### ListWidget 列表

可点击的单列列表，点击某行更新 `currentRow()` 并发出 `currentRowChanged(int)`，点击已选中的行时仍可触发 `itemClicked(int)`。不设 `max_height` 时高度随条目数自然撑开；条目多时设置 `max_height` 限制高度。

```python
import ansylab
from ansylab import ListWidget

lst = ListWidget(max_height=160)
lst.addItems(["条目 1", "条目 2", "条目 3"])
lst.addItem("条目 4")
lst.setCurrentRow(1)
lst.currentRowChanged.connect(lambda row: print("当前行:", row, lst.currentItem()))
lst.itemClicked.connect(lambda row: print("点击行:", row))
ansylab.root.addWidget(lst)

print(lst.count(), lst.items(), lst.findText("条目 3"))
lst.takeItem(0)                     # 移除并返回该行文字
# lst.clear()
ansylab.exec_()
```

##### TableWidget 表格

行列式表格，支持表头、单元格读写、增删行列与批量内容清空。`setItem(row, col, text)` 每次都会同步到界面；单元格内容是字符串。

```python
import ansylab
from ansylab import TableWidget

table = TableWidget(3, 3)
table.setHorizontalHeaderLabels(["通道", "值", "单位"])
rows = [("X", "1.25", "m/s²"), ("Y", "-0.50", "m/s²"), ("Z", "9.81", "m/s²")]
for r, (ch, val, unit) in enumerate(rows):
    for c, text in enumerate((ch, val, unit)):
        table.setItem(r, c, text)

ansylab.root.addWidget(table)

print(table.rowCount(), table.columnCount(), table.item(0, 1))   # 3 3 "1.25"
table.insertRow(3)
table.removeRow(3)
table.setCellText(1, 1, "-0.52")
```

##### LineEdit 单行输入

单行文本输入框，支持占位提示、最大长度、回显模式和只读。当前手机与网页均将 `NoEcho`、`Password`、`PasswordEchoOnEdit` 按密码样式显示。按回车或点输入法确认会触发 `returnPressed`（不带参数）；`submitted` 是读一次清零的布尔量，适合轮询写法。

```python
import ansylab
from ansylab import LineEdit

name = LineEdit(placeholder="请输入账号")
name.setMaxLength(12)
name.textChanged.connect(lambda s: print("输入:", s))
name.returnPressed.connect(lambda: print("提交:", name.text()))
ansylab.root.addWidget(name)

pwd = LineEdit(placeholder="密码")
pwd.setEchoMode(LineEdit.Password)
ansylab.root.addWidget(pwd)

# 只读展示
ro = LineEdit("只读内容")
ro.setReadOnly(True)
ansylab.root.addWidget(ro)

ansylab.exec_()
```

##### TextEdit 多行输入

多行文本输入框（`PlainTextEdit` 继承其接口），自带一个「确定」按钮，最小高度约 3 行，不设 `max_height` 时按内容自然撑开。点击「确定」触发 `editingFinished`（不带参数），`submitted` 属性读一次清零。

```python
import ansylab
from ansylab import TextEdit, PushButton

editor = TextEdit("第一行", max_height=120, placeholder="多行输入…")
editor.editingFinished.connect(lambda: print("确定:", editor.toPlainText()))
ansylab.root.addWidget(editor)

editor.append("追加一行")
editor.setPlainText("整体替换")
print(editor.toPlainText())

send = PushButton("读取内容")
send.clicked.connect(lambda: print("当前内容:", editor.toPlainText()))
ansylab.root.addWidget(send)

# editor.setReadOnly(True)
ansylab.exec_()
```

##### TextBrowser 只读输出

只读多行文本显示，内容变多时自动滚动到底部，适合当日志或结果面板。用 `append()` 追加一行，`setPlainText()` 整体替换，`clear()` 清空。

```python
import ansylab
from ansylab import TextBrowser, PushButton

log = TextBrowser("启动完成", max_height=120)
ansylab.root.addWidget(log)
append_btn = PushButton("追加日志", parent=ansylab.root)
append_btn.clicked.connect(lambda: log.append("收到新数据"))

log.append("已连接相机")
log.append("帧率 30 FPS")
print(log.toPlainText())
# log.clear()
ansylab.exec_()
```

##### Plot 折线图

实时折线图，最多 5 条曲线，自动缩放 Y 轴（也可固定范围）。`channels` 指定通道数，每次 `push()` 按通道顺序传入一组数值；高频数据可用 `push_many(points)` 一次批量推入多个点，减少跨语言调用和界面刷新次数（单通道传数值序列，多通道每项为一组等宽数值）。`points` 控制缓存容量，`window` 大于 0 时显示最近一段时间内的数据。

```python
import math
import ansylab
from ansylab import Plot

plot = Plot(points=200, channels=2, y_min=-1.5, y_max=1.5, title="加速度")
ansylab.root.addWidget(plot, 1)

t = 0.0
while ansylab.running():
    plot.push(math.sin(t), math.cos(t))    # 两条曲线，最多 5 条
    t += 0.05
    ansylab.sleep(0.02)

# 其它操作
# rows = plot.window_points()              # 当前窗口内的点
# plot.setYRange(None, None)               # 恢复自动缩放
# plot.setWindow(5.0)                      # 按最近 5 秒裁剪
# path = plot.export_csv()                 # 导出到 captures/，返回路径
# path = plot.export_csv("my.csv")         # 指定有写权限的路径
# plot.clear()
```

| 参数 / 方法 | 说明 |
|---|---|
| `points=200` | 最多保留的点数，超出丢弃最旧的点。`setPoints(n)` 可将容量调整为 2–5000 |
| `channels=1` | 曲线条数 1–5，`push(*values)` 的参数个数应与之一致 |
| `y_min` / `y_max` | 固定 Y 轴范围；传 `None` 恢复自动缩放，也可用 `setYRange()` |
| `window=0.0` | 时间窗口（秒）；大于 0 时按时间裁剪，0 表示按点数；可用 `setWindow()` |
| `title=""` | 控件上方标题 |
| `push(*values)` | 推入一个点；非有限值会被忽略，返回自身 |
| `window_points()` / `points()` | 当前窗口内的点 / 最大点数设置 |
| `clear()` | 清空曲线与缓存 |
| `export_csv(path=None)` | 导出缓存中的全部点，包含显示窗口外仍保留的点（第一列序号，后面每列一条线）。不传路径时写入 `captures/plot_*.csv`，返回路径；无数据时抛 `RuntimeError` |

##### ImageWidget 静态图片

显示静态图片，支持 ndarray（BGR / 灰度）、PNG / JPEG 字节流和 `Pixmap`。图片按比例缩放；不设置 `height` 时按图片比例自然撑开，设置 `height` 则限制最大高度。适合显示图标、截图或结果图。传入 ndarray 时需要编码为 PNG，实时视频建议用 `VideoWidget`。

```python
import cv2
import numpy as np
import ansylab
from ansylab import ImageWidget

img = np.zeros((120, 280, 3), dtype=np.uint8)
for y in range(120):
    img[y, :] = (255 * y // 120, 70, 255 - 255 * y // 120)
cv2.putText(img, "IMG", (100, 74), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255, 255, 255), 2)

widget = ImageWidget(height=140, title="静态图片")
widget.setImage(img)                    # ndarray / PNG 字节 / Pixmap 都可以
ansylab.root.addWidget(widget)

# widget.setPixmap(ansylab.Pixmap.fromFile("/path/to/icon.png"))
# widget.clear()
```

##### VideoWidget 视频显示

显示相机帧或其他 BGR / 灰度 / RGBA ndarray。整页共用一个 native 显示通道，所以 `VideoWidget()` 是**全局单例**：重复创建返回同一个实例。不设置高度时控件高度按画面宽高比自适应；放入布局后由 `stretch` 决定占用的空间。默认 `ScaleFit` 完整显示不裁剪。

```python
import ansylab
from ansylab import VideoWidget, ScaleFit, ScaleCrop, ScaleStretch

view = VideoWidget()               # 首次创建已挂到根布局，默认 stretch=1
view.setScaleMode(ScaleFit)        # 0 完整显示（默认）/ 1 裁切填满 / 2 拉伸填满

cam = ansylab.Camera(1280, 720)
if cam.open():
    try:
        while ansylab.running():
            frame = cam.read()
            if frame is not None:
                view.show(frame)      # 直接传 BGR ndarray
    finally:
        cam.release()

# 需要铺满容器时：view.setScaleMode(ScaleCrop)
# 需要拉伸变形铺满时：view.setScaleMode(ScaleStretch)
```

| 方法 / 常量 | 说明 |
|---|---|
| `VideoWidget(parent=None)` | 创建或取回唯一的视频控件。首次创建且不传 `parent` 时自动挂到 `root` 并设置 `stretch=1` |
| `view.show(frame)` | 输出一帧（BGR / 灰度 / RGBA ndarray）；开启网页控制时自动推流到浏览器 |
| `view.setScaleMode(mode)` / `view.scaleMode()` | `ScaleFit` 完整显示 / `ScaleCrop` 裁切填满 / `ScaleStretch` 拉伸填满 |
| 显示高度 | 跟随画面宽高比；相同宽高比的不同分辨率显示区域一致；需要固定时 `setFixedHeight()` |

##### Joystick 摇杆

单摇杆控件，输出归一化坐标 `x()` / `y()`，范围 `[-1, 1]`，`y` 向上为正；松手自动回到 `(0, 0)`。需要双摇杆时用 `HBoxLayout` 并排放两个 `Joystick`。宽度自适应，并排时自动缩小，上限约 160dp；`set(x, y)` 可由脚本设置坐标。

```python
import ansylab
from ansylab import Joystick, HBoxLayout

stick = Joystick(label="方向")
ansylab.root.addWidget(stick, 1)

while ansylab.running():
    x, y = stick.value()            # 等价于 (stick.x(), stick.y())
    if abs(x) > 0.1 or abs(y) > 0.1:
        print("摇杆 X %+.2f  Y %+.2f" % (x, y))
    ansylab.sleep(0.05)

# 双摇杆（替换上面单摇杆的创建与布局）
# row = HBoxLayout()
# stick = Joystick(label="左")
# right = Joystick(label="右")
# row.addWidget(stick, 1)
# row.addWidget(right, 1)
# ansylab.root.addLayout(row)

# 脚本侧回中 / 设定坐标
# stick.set(0.0, 0.0)
```

##### Pixmap 图片对象

轻量的图片对象，可与 `Label.setPixmap()`、`ImageWidget.setPixmap()` 配合使用。可以由 PNG / JPEG 字节、文件路径、ndarray 创建；ndarray 会编码为 PNG，传入文件或字节时保留原始编码。`to_png()` 返回保存的字节，`save()` 原样写入文件，`width()` / `height()` / `isNull()` 查看状态。

```python
import os

import numpy as np
import ansylab
from ansylab import Pixmap, ImageWidget, Label

HERE = os.path.dirname(os.path.abspath(__file__))

# 从文件创建（项目可不带图标）
icon = os.path.join(HERE, "icon.png")
pm = Pixmap.fromFile(icon) if os.path.isfile(icon) else Pixmap()
print(pm.width(), pm.height(), pm.isNull())

# 从 ndarray 或 PNG 字节创建
img = np.full((120, 280, 3), 200, dtype=np.uint8)
pm2 = Pixmap(img)
# pm2.save(os.path.join(ansylab.data_root(), "out.png"))  # 可选，写出 PNG
data = pm2.to_png()                 # PNG bytes，可塞进 ImageWidget / Label

widget = ImageWidget(height=140)
widget.setPixmap(pm2)
ansylab.root.addWidget(widget)

label = Label("图标")
label.setPixmap(pm2 if pm.isNull() else pm)
ansylab.root.addWidget(label)
```

### 5.3 通用方法、信号与事件循环

#### 5.3.1 所有控件通用方法

`Widget` 子类共享下列接口（布局 `Layout` 也有 `remove()` / `deleteLater()`）：

| 方法 | 说明 |
|---|---|
| `setVisible(True/False)`、`show()`、`hide()`、`isVisible()` | 显示 / 隐藏。`VideoWidget` 和 `ImageWidget` 用 `show(img)` 传图，用无参数的 `show()` 恢复显示 |
| `setEnabled(True/False)`、`enable()`、`disable()`、`isEnabled()` | 启用 / 禁用（禁用后不响应操作） |
| `setLabel(text)`、`widget.label` | 设置 / 读取控件标题。`label` 是属性，标题的显示位置取决于控件类型 |
| `setFixedWidth(w)`、`setFixedHeight(h)` | 固定宽 / 高 |
| `setMinimumWidth(w)`、`setMaximumWidth(w)`、`setMinimumHeight(h)`、`setMaximumHeight(h)` | 分别设置最小 / 最大尺寸 |
| `setFixedSize(w, h)`、`setMinimumSize(w, h)`、`setMaximumSize(w, h)` | 一次设置宽高 |
| `setToolTip(text)`、`toolTip()` | 长按提示文字 |
| `remove()`、`deleteLater()` | 从布局树删除自身及子树（`close()` 同义） |
| `setText(text)`、`text()` | 文本类控件通用读写（按钮、标签、标题、输入框等） |

布局通用方法（`VBoxLayout` / `HBoxLayout` / `GridLayout` / `FormLayout` / `StackedLayout`）：

| 方法 | 说明 |
|---|---|
| `setSpacing(px)` | 子项间距，手机端单位为 dp。常规箱式布局默认 6 dp |
| `setContentsMargins(left, top, right, bottom)` | 四边内边距 |
| `count()` | 子项数量 |
| `addStretch(k)`（VBox/HBox）或 `addStretch(row, col, ...)`（Grid） | 插入空白弹簧 |

#### 5.3.2 信号与事件循环

信号仿照 PyQt：`.connect(slot)` 注册槽函数，`.disconnect(slot)` 或 `.disconnect()` 取消。信号采用**轮询式派发**：`ansylab.sleep()`、`ansylab.running()`、`ansylab.exec_()`、`ansylab.process_events()` 会检查并调用槽函数。两次轮询之间的多次更新可能合并。同一控件的提交信号与 `submitted` 共用一个事件标记，建议选一种方式处理。

```python
import ansylab
from ansylab import VBoxLayout, Label, Slider, PushButton, Horizontal

value_label = Label("值：30")
slider = Slider(Horizontal, minimum=0, maximum=100, value=30, step=1)
reset_btn = PushButton("重置")

def reset():
    slider.setValue(30)

def changed(v):
    value_label.setText("值：%.0f" % v)

reset_btn.clicked.connect(reset)
slider.valueChanged.connect(changed)

col = VBoxLayout()
col.addWidget(value_label)
col.addWidget(slider)
col.addWidget(reset_btn)
ansylab.root.addLayout(col)

ansylab.exec_()        # 阻塞在这里自动派发信号；切页 / 返回时退出并返回 0
```

| 用法 | 说明 |
|---|---|
| `sig.connect(fn)` | 注册槽函数；重复注册同一个函数不会重复添加 |
| `sig.disconnect(fn)` / `sig.disconnect()` | 取消指定槽函数 / 取消全部 |
| `exec_()` / `exec()` | 事件循环，适合完全由事件驱动的界面 |
| `while ansylab.running(): ... ansylab.sleep(dt)` | 需要定时刷新（相机、图表）时使用；`sleep()` 里也会派发信号 |
| `process_events()` | 在耗时操作之间手动派发一次 |
| `if btn.clicked:` | 不 `connect` 时的布尔语义：本次是否触发，读一次清零 |
| `line.submitted` / `text_edit.submitted` | 读一次清零的布尔属性，适合轮询写法 |
| 槽函数抛异常 | 会被捕获并写入日志，不会中断主循环 |

各控件的信号与回调参数：

| 控件 | 信号 | 回调参数 |
|---|---|---|
| `PushButton` | `clicked`、`toggled` | `()` / `(bool,)` |
| `CheckBox` | `toggled`、`stateChanged` | `(bool,)` / `(int: 0 或 2)` |
| `RadioButton` | `toggled` | `(bool,)` |
| `Switch` | `toggled` | `(bool,)` |
| `GroupBox`（可勾选） | `toggled` | `(bool,)` |
| `Slider` | `valueChanged`、`sliderMoved` | `(float,)` |
| `SpinBox` / `DoubleSpinBox` | `valueChanged` | 默认分别为 `(int,)` / `(float,)` |
| `Dial` | `valueChanged` | `(float,)` |
| `ComboBox` | `currentIndexChanged`、`currentTextChanged`、`activated` | `(int,)` / `(str,)` / `(int,)` |
| `ListWidget` | `currentRowChanged`、`itemClicked` | `(int,)` / `(int,)` |
| `LineEdit` | `textChanged`、`textEdited`、`returnPressed` | `(str,)` / `(str,)` / `()` |
| `TextEdit` / `PlainTextEdit` | `editingFinished` | `()` |
| `TabWidget` / `StackedWidget` | `currentChanged` | `(int,)` |

#### 5.3.3 注意事项

| 做法 | 说明 |
|---|---|
| 控件必须加入布局 | 没挂到 `root` 或任何布局上的控件不会显示；已加入的控件用 `remove()` 删除 |
| 高频更新用 `setText()` / `setValue()` | 就地刷新，不重建界面，每帧调用开销很小 |
| 不要在循环里增删控件 | `addWidget()` / `remove()` 会重建整棵界面树，打断拖动等手势；只应在初始化或用户事件里做 |
| 创建是同步的 | `s = Slider(...)` 之后立刻读 `s.value()` 就能拿到初值 |
| 布局在滚动页里 | 根布局放在滚动容器中，`stretch` 分配的是**剩余**高度；内容超出屏幕后整页滚动 |
| 固定尺寸由布局或 `setFixedHeight` 决定 | 控件没有「未布局时的默认固定高度」，不设高度时按内容或比例撑开 |
| `VideoWidget` 只有一个 | 重复 `VideoWidget()` 返回同一实例；视频放进布局，用 `stretch=1` 占满剩余高度 |
| 双摇杆 | 用 `HBoxLayout` 并排两个 `Joystick`，没有单独的 `DualJoystick` 控件 |
| `RadioButton` 分组 | 同一容器（`GroupBox` / `Widget` / 根）内自动互斥；跨容器需要手动 `setGroup("组名")` |
| `TabWidget` 页面 | `addTab()` 可直接传布局或控件。删除当前页优先显示后续页，删除末页则回到前一页 |
| `Plot` 与 `Sparkline` | `Plot` 最多 5 条曲线；`Sparkline` 固定只保留最近 60 点且只读 |
| `TextEdit` / `TextBrowser` | 默认按内容撑开，使用 `max_height` 限制内容区高度并启用内部滚动 |
| 异常退出提示 | 脚本异常会在界面上显示红色错误条和出错行，完整堆栈见 `logs/last_run.log` |
| 网页控制 | 设置里开启「网页控制」后，同一套布局会自动在浏览器中渲染并可远程操作，脚本无需改代码 |

## 6. 源码构建

只写 Python 项目可直接下载 APK。修改 Android 宿主时，准备 JDK 17、Python 3.10、Android SDK 36、NDK `27.2.12479018` 和 CMake `3.22.1`。在 Android Studio 中指定 SDK，或设置 `ANDROID_HOME`。保留仓库的 [wheels](wheels/) 目录。首次构建需要下载 Gradle 和 Android 依赖。

在项目根目录用 Windows PowerShell 运行

```powershell
.\gradlew.bat :app:testDebugUnitTest :app:lintDebug :app:assembleDebug
```

macOS / Linux 使用 `./gradlew`。调试包位于 `app/build/outputs/apk/debug/app-debug.apk`。调试签名无法直接覆盖正式版，建议使用独立测试设备。正式构建的本地签名配置见 [app/build.gradle.kts](app/build.gradle.kts)，仓库不包含发布密钥。

### 6.1 Android Lint 警告

1.15 的 `compileSdk` 和 `targetSdk` 为 36，最低版本仍是 Android 11（API 30）。普通手机全屏保持竖屏，大屏和分屏跟随系统。可在项目根目录同时复查两个构建类型。

```powershell
.\gradlew.bat :app:lintDebug :app:lintRelease
```

1.12 的 57 条警告中，已处理相机和 NPU 3 条、首页和日志 5 条、SDK 和方向适配 3 条、布局与资源及代码维护 44 条。1.13 起保留以下两类分发提示；1.15 仍为 0 个错误。当前环境重新运行 lint 还会提示 `OldTargetApi`、`GradleDependency`、`NewerVersionAvailable` 三条版本更新信息，共 5 条警告，不影响构建与运行。HTML 报告位于 `app/build/reports/lint-results-{debug,release}.html`。

| 保留的警告 | 目前的影响 | 何时需要处理 |
|---|---|---|
| `AppBundleLocaleChanges` | 应用支持中英文切换，GitHub 发布的独立 APK 已包含两种语言资源 | 改用 Android App Bundle 分发时，先配置[语言拆分或按需安装](https://developer.android.com/guide/app-bundle/configure-base)，再验证离线切换 |
| `ChromeOsAbiSupport` | 当前 APK 只包含 `arm64-v8a`，不提供原生 x86_64 构建 | 支持 x86_64 Chromebook 前，需同时核对 Python 扩展、OpenCV、JNI 库及推理后端 |

