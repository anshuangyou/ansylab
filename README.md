# AnsyLab

在 Android 手机上用 Python 调用相机、骁龙 NPU、传感器、扬声器和 USB 串口。把 `main.py` 和模型放进同一文件夹即可导入运行，修改脚本后无需重新编译 APK。

[下载正式签名 APK](https://github.com/anshuangyou/ansylab/releases/latest) · [快速开始](#3-快速开始) · [Python API](#7-python-api) · [模型要求](#8-模型要求)

**[v1.11 正式版](https://github.com/anshuangyou/ansylab/releases/tag/v1.11) · 仪表、扬声器和多页传感器示例**

- 打开 `widget → 仪表`，拖动滑块查看半圆仪表和最近 60 次调节的趋势，点击「试听 150 毫秒」播放提示音。详见 [扬声器 API](docs/speaker.md)。
- 打开 `sensor`，在加速度、陀螺仪、姿态和磁力计四页间切换。可同时采集可用通道，暂停后查看曲线、导出 CSV。原版 `imu` 的升级规则见 [内置程序](#11-内置程序)。
- 手机和网页减少标签页、分组与控件的重复边框，修复隐藏表单行、只读输入、网页草稿丢失和部分曲线显示问题。版本号 28，沿用原正式签名。

**[v1.10](https://github.com/anshuangyou/ansylab/releases/tag/v1.10) · 自定义界面布局和磁力计**

- 打开内置 `widget` 示例，查看布局、标签页和控件回调。新脚本可用 `VBoxLayout`、`GridLayout` 等组织界面。旧工厂函数仍可使用，`region` 参数不再决定分区。画面缩放改由 `VideoWidget.setScaleMode()` 设置。
- 手机和网页切换标签页、禁用分组或隐藏控件时，摇杆回中，已失效的点击不会带到下一页。重新操作摇杆时请松开后再按。
- 通过 `ansylab.magnetometer_available()` 检查磁力计。设备支持时可读取三轴磁场和强度，磁航向角和磁倾角还需要加速度计数据。参见 [磁力计 API](#761-磁力计独立接口)。
- 修复垂直滑块无法拖动、旋钮慢拖不响应、串口同秒保存覆盖文件等问题。版本号为 27，使用与 v1.9 相同的正式签名。

**[v1.9](https://github.com/anshuangyou/ansylab/releases/tag/v1.9) · 相机自动选档与 YOLO 帧率设置**

内置 `yolo` 把分辨率和帧率分开设置。先选后置主摄和取景分辨率（如 1920×1080），再选目标帧率（如 60）。切换帧率不会改分辨率。切换镜头或尺寸时优先保留仍可用的目标。帧率列表只显示当前尺寸可选的数值和适用的「系统默认」。普通分析、预览、高速会话由相机自动选择。

首次选择 60 FPS 时，相机会在同一尺寸下依次试档。界面分别显示目标帧率、实际使用的模式和硬件档位，以及实时采集 CAP、推理 INF、本机绘制 VIEW。选档只依据 CAP，硬件档位和三项读数可能不同。打开失败或持续断流时，示例只在同一尺寸有可用普通档时回退一次。

此前在 1.8-fps.2 上手选 realme RMX2202 后摄高速 1920×1080、120 档，内置 YOLOv8n 使用 QNN HTP。三个约一秒的窗口内，采集 58.5–59.0 FPS、推理 57.0–58.9 FPS、绘制 57.0–58.5 FPS。这些数据仅代表当时的设备与环境。v1.9 的自动选档已用采集记录回放验证，尚未完成真机复测。

**v1.8 更新**

- 骁龙 888 可用 QNN HTP 运行内置 YOLOv8n。示例在画面上显示实际推理后端。
- 远程摇杆失联后自动归零。已禁用的控件拒绝操作，网页视频在空闲断开后可重新连接。
- 串口命令按各自的延时发送。切换设备取消旧指令，接收自动保存会在关闭前写出已入队的数据。
- 脚本切换会等待设备释放。支持导入同目录 Python 模块，IMU 启动失败时撤销已注册的通道。
- 模型转换工具会报告试跑失败。数据集转换工具会提示训练集和验证集缺失或重复。

**NPU 实测设备**

| 机型 | 骁龙平台 | Hexagon | 测试系统或固件 | 验证结果 |
|---|---|---|---|---|
| realme RMX2202 | 888（SM8350） | V68 | Android 13 | 内置 YOLOv8n 在 QNN HTP 上运行，连续 300 帧预录输入和 96 帧后摄输入通过 |
| [一加 11](https://www.oneplus.com/cn/11/specs)（PHB110） | 8 Gen 2（SM8550） | V73 | `PHB110_16.0.5.701(CN01B110P02)` | 测试者确认内置 YOLO 使用 NPU，未记录帧率 |
| nubia NX769J | 8 Gen 3（SM8650） | V75 | Android 16 | 项目此前实测 30 fps |
| vivo V2408A | 8 Elite（SM8750） | V79 | Android 16 | 项目此前实测 30 fps |

APK 带有 V68、V69、V73、V75、V79、V81 六档 HTP 运行库。表中结果仅对应所列机型和测试条件。V69、V81 仍待实机验证。

在脚本中打印 `model.info`。看到 `ep=QNN/HTP` 表示已启用 NPU，看到 `ep=CPU` 表示当前使用 CPU。骁龙 888 的内置模型适配和自定义模型量化步骤见[第 7.8 节](#78-yolo)。

| 项 | 值 |
|---|---|
| 最低系统 | Android 11（API 30） |
| 架构 | arm64-v8a |
| 语言 | 中文 / English |
| 许可 | AGPL-3.0（因内置 YOLO 模型，见 [许可证](#许可证)）|

**目录**

- [它解决什么问题](#它解决什么问题)
- [运行机制](#运行机制)
- [二次开发](#二次开发)
- [1. 技术栈](#1-技术栈) · [2. 目录结构](#2-目录结构) · [3. 快速开始](#3-快速开始) · [4. 界面](#4-界面) · [5. 程序apps](#5-程序apps) · [6. 数据目录](#6-数据目录)
- [7. Python API](#7-python-api) · [8. 模型要求](#8-模型要求) · [9. 模型工具](#9-模型工具) · [10. 训练流程](#10-训练流程)
- [11. 内置程序](#11-内置程序) · [12. 调试](#12-调试) · [13. 已知限制](#13-已知限制) · [许可证](#许可证)

---

## 它解决什么问题

在 Android 上做视觉或硬件实验，通常要写一整个 App：申请权限、搭预览、处理相机帧、接 JNI、
调 NPU、画图表……每次改业务逻辑都要重新编译安装。

AnsyLab 把这一层固化下来，业务侧只写 Python：

```python
import os
import ansylab
import cv2

model_path = os.path.join(ansylab.data_root(), "apps", "yolo", "yolov8n.onnx")
model = ansylab.YOLO(model_path)
print(model.info)
cam = ansylab.Camera(640, 480)
if not cam.open():
    raise RuntimeError("请检查相机权限和设备占用")
view = ansylab.display()

while ansylab.running():
    frame = cam.read()
    if frame is None:
        continue
    for x1, y1, x2, y2, cls, score in model.detect(frame):
        cv2.rectangle(frame, (int(x1), int(y1)), (int(x2), int(y2)), (0, 200, 255), 2)
        cv2.putText(frame, "%s %.2f" % (model.names[int(cls)], score),
                    (int(x1) + 2, int(y1) - 6),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 0, 0), 3)
    view.show(frame)
```

这段代码直接跑在手机的 NPU 上，同时可以在浏览器里看画面、拖控件。

| 能力 | 说明 |
|---|---|
| 相机 | CameraX 取帧，零拷贝到 Python，支持多摄像头、固定帧率、对焦模式、闪光灯 |
| NPU | ONNX Runtime + QNN EP，Hexagon HTP 上运行；设计覆盖骁龙 888 ~ 8 Elite Gen 5，实测 888 / 8 Gen 2 / 8 Gen 3 / 8 Elite |
| 显示 | `AHardwareBuffer` 零拷贝上屏，支持等比留边 / 铺满 / 裁切 |
| 控件 | PyQt 风格布局（VBox/HBox/Grid/Form/Stacked）+ 容器（分组框/滚动区/标签页/堆叠/分割），支持仪表、趋势线和信号槽 |
| 扬声器 | `ansylab.Speaker` 可播放本地音频与短提示音，支持循环、异步播放和独立音量 |
| 传感器 | IMU（加速度、陀螺仪、旋转矢量、欧拉角）与独立磁力计接口（磁场、强度、航向、倾角、校准），可调采样率 |
| 串口 | USB 转串口（CH340/CP210x/FTDI/PL2303），文本与 HEX |
| 网页 | 局域网内浏览器看画面、操作控件、截图录制，无额外依赖 |
| 脚本管理 | 程序以目录形式存放，支持导入、排序、卸载，无需重新构建 |

---

## 运行机制

### 分层

```
┌──────────────────────────────────────────────┐
│ Python 脚本（apps/<名字>/main.py）            │  业务逻辑：算法、流程、UI 组合
├──────────────────────────────────────────────┤
│ ansylab.py  →  PyBridge（JNI）                │  API 层
├──────────────────────────────────────────────┤
│ Kotlin：相机 / 帧池 / NPU / 串口 / IMU / 控件  │  平台能力
├──────────────────────────────────────────────┤
│ native：AHardwareBuffer 零拷贝帧池与显示缓冲   │
├──────────────────────────────────────────────┤
│ Android：CameraX、USB Host、Sensor、SurfaceView│
└──────────────────────────────────────────────┘
```

### 脚本怎么跑起来

1. 主页选中一个程序 → 进入程序页
2. App 从 `apps/<名字>/` 读取 `main.py`，在独立线程里用 CPython 3.10（Chaquopy 内置）执行
3. 脚本调用 `ansylab` 的 API，通过 JNI 驱动 Kotlin 层；界面更新被投递到主线程
4. 返回主页或切页 → 脚本收到停止信号，`while ansylab.running()` 退出
5. 框架在脚本结束时释放相机、串口、传感器、播放器和 YOLO 会话

同一时刻只运行一个脚本，启动新程序会先停止旧脚本。运行期间可用 `import helper` 导入与 `main.py` 同目录的 `helper.py` 或项目内的包。退出时清理本次项目模块，避免同名文件串用。请避开标准库和运行时保留名称。

内置示例先复制到临时目录，完整安装后才登记。升级时只更新指纹匹配的原版入口脚本，保留用户编辑过的脚本、模型、命令和设置。主动删除的示例不会自动重装。

### 一帧数据怎么走

```
普通档    CameraX ImageAnalysis → ImageProxy ──────────────┐
预览/高速 Camera2 → SurfaceTexture → GPU 缩放 → RGBA 读回 ─┴→ native 帧池
    └─> Python 读取 ndarray → 模型推理 → 绘制
          ├─> 本机预览（优先使用 AHardwareBuffer）
          └─> 网页预览（开启网页控制且有订阅时编码 JPEG）
```

两个入口共用三个帧槽。Python 直接借用 RGBA 内存，归还后该槽才能复用。旋转、BGR 转换和纹理读回仍有开销。

### 程序是什么

一个程序 = 一个目录，目录名即显示名：

```
apps/myapp/
  main.py        入口（缺省取第一个 .py）
  icon.png       图标（可选）
  model.onnx     资源文件（脚本按 __file__ 相对路径加载）
```

导入方式：主页「+」→ 选文件夹或 zip，或通过 adb 拷到数据目录。**不需要重新编译 APK。**

---

## 二次开发

### 改业务逻辑

直接编辑 `main.py`，重新导入即可生效。调试时可以用 adb 下发脚本，免去反复导入：

```bash
adb push test.py /data/local/tmp/x.py
adb shell run-as com.ansylab.vision cp /data/local/tmp/x.py files/ansylab/scripts/x.py
adb shell am start -n com.ansylab.vision/.MainActivity \
    -e script /data/user/0/com.ansylab.vision/files/ansylab/scripts/x.py
```

### 常见扩展方向

| 想做的事 | 做法 |
|---|---|
| 换检测模型 | 放新的 `.onnx` 进程序目录，改 `YOLO(path)`；先跑 `probe_model()` 确认能上 NPU |
| 自己训练模型 | 见第 10 节：标注 → 训练 → `tools/model_convert` 转 ONNX → 导入 |
| 加新的传感器算法 | 用 `imu.sample()` 取原始数据，在 Python 里做滤波 / 融合（自带 scipy） |
| 接硬件协议 | `ansylab.Serial` 收发，自定义帧格式与校验 |
| 自定义界面 | PyQt 风格布局与控件自由组合：`VBoxLayout` / `GridLayout` / `FormLayout` + 仪表、趋势线等控件 + 信号槽 |
| 远程控制 / 看画面 | 设置里打开「网页控制」，浏览器即可操作，脚本无需改代码 |
| 新增一个程序 | 新建目录 + `main.py` + `icon.png`，导入即出现在主页 |

### 能力边界

| 边界 | 说明 |
|---|---|
| 只能跑 arm64 | Chaquopy 与 OpenCV wheel 的限制，模拟器 x86 不可用 |
| 单脚本 | 同一时刻一个程序在跑，切页即停止 |
| NPU 有模型要求 | 图必须能被 QNN 整图接管，否则会回退 CPU 或崩溃，见第 8 节 |
| 网页仅局域网 | 服务监听本机网卡，不做公网穿透 |
| 无 pip | 设备端不能安装新包，依赖在构建期打包，见 7.0 |

---

## 1. 技术栈

| 组件 | 版本 | 说明 |
|---|---|---|
| Kotlin / AGP | 2.4.21 / 8.13.0 | compileSdk 35 / minSdk 30 / targetSdk 35 |
| Gradle | 8.13 | JDK 17 |
| NDK | 27.2.12479018 | 零拷贝帧池 |
| Chaquopy | 17.2.0 | CPython 3.10，打包进 APK |
| numpy / opencv-python | 1.23.3 / 4.5.1.48 | 离线 wheel，位于 `wheels/` |
| ONNX Runtime | onnxruntime-android-qnn 1.29.0 | QNN Execution Provider（Hexagon HTP） |
| usb-serial-for-android | 3.8.1 | JitPack 仓库；CH340/CH341/CH343、CP210x、FTDI、PL2303 |
| CameraX | camera-core / camera2 / lifecycle / view | RGBA_8888 输出 |

ABI 仅 `arm64-v8a`（Chaquopy 与 opencv wheel 均为原生库）。

---

## 2. 目录结构

```
app/src/main/
  java/com/ansylab/vision/
    MainActivity.kt        导航、脚本线程、显示回调、崩溃落盘
    HomeFragment.kt        程序网格、导入菜单、长按排序/卸载
    AppFragment.kt         程序页：布局树渲染（WidgetViews + WidgetStore）
    WidgetStore.kt         控件/布局树模型（PyQt 风格）
    WidgetViews.kt         把布局树渲染成 Android View
    WidgetControls.kt      自绘滑块 / 旋钮
    Magnetometer.kt        磁力计采集（磁场 / 航向 / 倾角 / 校准）
    SettingsFragment.kt    设置页
    LogFragment.kt         日志页
    WidgetStore.kt         控件模型仓库
    WidgetViews.kt         控件视图构建
    MeterView.kt           半圆仪表盘与趋势线
    SpeakerOutput.kt       本地音频播放和提示音
    JoystickView.kt        自绘摇杆
    CameraController.kt    CameraX 取帧、闪光灯、帧率控制
    CameraCatalog.kt       相机枚举、手电筒能力
    YoloSession.kt         ONNX Runtime + QNN EP 会话
    ModelProbe.kt          模型可用性自检
    QnnModel.kt            骁龙 888 内置模型选择
    AppInstaller.kt        示例和用户项目的暂存安装
    ScriptQueue.kt         顺序启动脚本和释放设备
    ImuSensor.kt           姿态传感器采集
    SerialPortManager.kt   USB 串口收发
    Storage.kt             数据根目录、设置项
    DeviceInfo.kt          设备信息
    AppEntry.kt            程序仓库
    LocaleHelper.kt        语言切换
    PyBridge.kt            Python ↔ Kotlin 桥
  python/
    ansylab.py             Python API（相机/显示/控件/传感器/扬声器/串口/YOLO/网页）
    ansylab_speaker.py     扬声器接口与脚本资源管理
    ansylab_web.py         网页控制台（标准库 http.server）
    runner.py              脚本执行器
  cpp/native-lib.cpp       零拷贝帧池、AHardwareBuffer 显示缓冲
app/src/main/assets/demo/  内置示例程序（首次启动释放到 apps/）
app/src/main/assets/accelerators/  骁龙 888 专用的内置 YOLOv8n 量化图
tools/                     模型转换、数据集转换、量化
  model_convert/           .pt → .onnx 转换
.agent/                    临时脚本与示例源码（不参与构建，已 gitignore）
wheels/                    离线 pip 依赖
```

---

## 3. 快速开始

1. 在 [Releases](https://github.com/anshuangyou/ansylab/releases/latest) 下载 `AnsyLab-<版本>.apk`，安装到 Android 11 或以上的 arm64 手机。已安装同签名旧版时可直接覆盖升级。
2. 打开 `yolo`，授权相机。画面左上角显示当前后端和帧率。首次运行需等待模型编译。
3. 主页还有串口助手 `serial`、传感器演示 `sensor` 和控件示例 `widget`。点「+」可导入自己的项目文件夹或 ZIP。
4. 需要远程控制时，在可信局域网内打开「设置 → 网页控制」，设置访问密码，再用浏览器访问应用显示的地址。

### 构建

使用 JDK 17、Android SDK Platform 35、Build Tools 35.0.0、NDK 27.2.12479018、CMake 3.22.1 和 Python 3.10。将 `JAVA_HOME` 指向 JDK，通过 `ANDROID_HOME` 或本地 `local.properties` 中的 `sdk.dir` 指定 SDK。

在仓库根目录执行以下 PowerShell 命令。

```powershell
.\gradlew.bat :app:assembleDebug :app:testDebugUnitTest :app:lintDebug
python -m unittest discover -s app/src/test/python -v
adb install -r app\build\outputs\apk\debug\app-debug.apk
```

Debug 与正式版签名不同。已有正式版数据时请使用单独的测试设备。构建正式版需要本地配置 `keystore/keystore.properties` 和签名文件，这些文件不得提交仓库。

```powershell
.\gradlew.bat :app:testReleaseUnitTest :app:lintRelease :app:assembleRelease
# app\build\outputs\apk\release\app-release.apk
```

Chaquopy 从 `wheels/` 离线安装 Python 依赖。首次构建仍需让 Gradle 下载 Android 依赖与插件，包括 JitPack 上的 USB 串口库。主机 Python 测试若缺少模型工具依赖会跳过相应用例，完整依赖版本见 `python tools/quantize_v68.py --help`。

### QNN 运行库

当前构建通过 `onnxruntime-android-qnn:1.29.0` 引入 `com.qualcomm.qti:qnn-runtime:2.42.0`。正常构建无需手工拷贝 SDK 中的动态库。重复放入 `jniLibs` 可能造成同名库冲突。

用 Android Studio 的 **Analyze APK** 打开安装包，检查 `lib/arm64-v8a/`。应有 `libQnnHtp.so`、`libQnnHtpPrepare.so`、`libQnnSystem.so`，以及六组 `Skel` / `Stub`。

启动日志会列出 APK 内的 HTP 运行库。

```
[app] Hexagon V75 / 随包 skel V68,V69,V73,V75,V79,V81 / 库 已打包
```

---

## 4. 界面

```
MainActivity
├── HomeFragment      程序网格、「+」导入菜单、长按拖动排序/卸载
├── AppFragment       程序页：整页一棵 PyQt 风格布局树（视频也只是普通控件）
├── SettingsFragment  运行 / 网页控制 / 关于 / 本机 / 摄像头 / 系统 / 内存 / 存储
└── LogFragment       native.log 与 last_run.log 查看
```

- 底部导航：应用 / 设置；程序页隐藏底部导航，返回键回主页
- 进入程序页自动运行脚本
- 主页图标支持长按拖动排序，顺序持久化；长按同时进入选择模式
- 程序页不再划分「固定区 / 折叠区」：所有控件（含视频）都放进布局，靠 `stretch` 分配空间；内容超过一屏时整页滚动

设置项：

| 分组 | 项目 |
|---|---|
| 运行 | 语言（中文 / English，默认中文）、日志 |
| 网页控制 | 开关、启用密码、访问密码、访问地址 |
| 关于 | 应用名、版本、Python 版本、包名 |
| 本机 | 运行方式（NPU 架构与状态）、Hexagon 架构、VTCM、SoC 型号、fp16 |
| 摄像头 | 每个相机的朝向、焦距、最大分辨率、闪光灯 |
| 系统 | 设备、芯片、系统版本、ABI |
| 内存 | 总内存、已用、可用 |
| 存储 | 总容量、可用、已用、数据目录占用、数据目录路径 |

---

## 5. 程序（apps）

一个程序对应 `apps/<名字>/` 目录，目录名即显示名。

```
apps/yolo/
  icon.png            图标（可选，缺省使用内置线条图标）
  main.py             入口（缺省取第一个 .py）
  yolov8n.onnx        模型（脚本按 __file__ 相对路径加载）
```

导入（主页「+」）：

| 入口 | 行为 |
|---|---|
| 导入项目文件夹 | SAF 选择目录，仅拷贝 `icon.png` / `*.py` / `*.onnx` |
| 导入项目压缩包 | 解压到 `apps/<zip名>/`，单层根目录自动剥离 |

首次启动会请求相机权限；未授权时 `Camera.open()` 拿不到画面，其余功能正常。

预置示例：APK 内置 `yolo` / `serial` / `sensor` / `widget` 四个程序（`assets/demo/`）。
示例按目录逐项安装。已删除的示例不会随升级恢复。原版入口脚本的更新规则见[内置程序](#11-内置程序)。

卸载：长按图标进入选择模式（显示 ×），点击 × 确认删除；点击空白处或图标退出。

---

## 6. 数据目录

默认根目录 `/data/user/0/com.ansylab.vision/files/ansylab`：

```
<root>/
  apps/<程序名>/            导入的程序
  logs/native.log           Kotlin / 相机 / 串口日志（2 MB 上限，超出重开）
  logs/last_run.log         Python 输出（每次运行覆盖）
  logs/crash_last.txt       Kotlin 未捕获异常堆栈（启动时提示，查看后删除）
  scripts/                  adb 下发的临时脚本
  captures/                 导出文件（CSV 等）
  settings.json             配置快照
```

---

## 7. Python API

脚本就是普通的 `.py` 文件：一个目录（`apps/<名字>/`）放 `main.py` 和可选资源，进入程序页时自动执行。
`import ansylab` 即可使用全部能力。

```python
import ansylab

cam = ansylab.Camera(640, 480)
cam.open()
view = ansylab.display()                 # 已自动挂到页面根布局并拉伸
info = ansylab.Label("启动中 ...")
ansylab.root.addWidget(info)

buf = None
while ansylab.running():
    buf = cam.read_into(buf)      # 复用缓冲区，零分配
    if buf is None:
        continue
    view.show(buf)
    info.setText("运行中")
```

### 7.0 运行环境

解释器为 CPython 3.10（Chaquopy 内置），设备上无 pip，依赖在构建期打包。

| 库 | 版本 | 用途 |
|---|---|---|
| numpy | 1.23.3 | 数值计算 |
| opencv-python | 4.5.1.48 | 图像处理 |
| scipy | 1.8.1 | 信号处理（滤波/插值）、优化 |
| pillow | 11.0.0 | 图像编解码 |
| pyyaml | 6.0.3 | 配置读写 |
| requests | 2.32.3 | HTTP 客户端 |
| python-dateutil | 2.9.0.post0 | 时间解析 |
| transforms3d | 0.4.2 | 旋转矩阵 / 欧拉角转换 |
| tqdm | 4.67.1 | 进度显示 |

说明：

- `numpy` 固定在 1.23.3：`scipy 1.8.1` 要求 `numpy < 1.25`
- `psutil` 不可用（Android 限制 `/proc` 访问）
- `filterpy`、`imutils`、`msgpack` 无 Android wheel，未包含
- 新增依赖需把 wheel 放入 `wheels/` 并在 `app/build.gradle.kts` 的 `pip { }` 中登记

### 7.1 脚本生命周期

```python
import ansylab

ansylab.running()      # 当前会话是否有效；切页/返回后变 False
ansylab.sleep(0.05)    # 可中断 sleep：切页后立刻抛 KeyboardInterrupt
ansylab.log("x")       # 写入界面日志行与 logs/last_run.log
ansylab.stats()        # 帧池序号、帧池满时的丢帧数、显示提交序号
ansylab.data_root()    # 数据根目录绝对路径
```

| 规则 | 说明 |
|---|---|
| 主循环写 `while ansylab.running():` | 否则切页后旧线程仍占用相机/串口 |
| 用 `ansylab.sleep()` 代替 `time.sleep()` | 切页后能立即退出，不必等 sleep 结束 |
| 脚本结束自动释放资源 | 相机、IMU、串口、YOLO 会话由框架统一关闭 |
| 异常会显示红色提示条 | 类型 + 出错行；完整堆栈见 `logs/last_run.log` |
| 不要在脚本里调用 `cv2.imshow` | 已移除，调用会直接抛异常 |

### 7.2 相机

```python
ansylab.Camera.list()       # [{'id','facing','focal','orientation','flash','level','maxSize'}]
ansylab.Camera.describe()   # 同上，多行文本

cam = ansylab.Camera(1920, 1080, fps=60)
if cam.open():              # 收到首帧才返回 True
    print(cam.capture_mode, cam.fps, cam.actual_fps)
```

| 参数 | 取值 | 说明 |
|---|---|---|
| `width` / `height` | 默认 640×480 | 普通档 ≤30 FPS 可协商近似尺寸，高帧率只试指定尺寸 |
| `fps` | 默认 30，0 表示系统默认 | 自动模式下指定采集目标，显式模式传硬件帧率区间上限 |
| `camera_id` | 可从 `Camera.list()` 查看 | 省略时优先后摄。显式预览和高速模式需指定 ID |
| `focus` | `auto` / `continuous` / `infinity` / `none` | 普通分析档使用，预览和高速档由相机会话控制 |
| `capture_mode` | 默认 `None`，等同于 `"auto"` | 也可显式指定 `analysis`、`preview` 或 `high_speed`，跳过自动选档 |

从 v1.9 起，自动模式下，目标 ≤30 FPS 直接进入普通分析会话，不调用 `Camera.list()` 或测速。目标 >30 FPS 时，在当前镜头和尺寸上优先尝试目标值相同的档位，再按帧率升序尝试更高档。同一帧率下依次尝试分析、预览和高速。每个候选收到首帧后，按约 0.8 秒内 Camera2 完成回调的增量计算采集速度。达到 `目标 - max(1, 目标 × 5%)` 即采用，例如请求 60 FPS 时至少需要 57 FPS。都未达标时保留或重新打开实测最快的可用档，并记录日志。没有可用候选或未拿到首帧时返回 `False`。

`cam.target_fps` 保留请求值，`cam.capture_mode` 和 `cam.fps` 表示选中的模式与硬件档位，`cam.actual_fps` 是选档时测到的 CAP，未测速时为 `None`。例如请求 60 可能得到 `high_speed 240 59.8`。选档不会限制推理和绘制的速度。同一进程内，相同镜头能力表、尺寸和目标会复用所选档及上次测量值。缓存档打开失败会重新尝试其余候选。实时速度可用 `cam.frame_counts()` 在不同时间点的差值计算。

输出以 `"1920x1080"` 等尺寸为键，值为 `[下限, 上限]` 的列表。同一帧率可以出现在多种模式中。

```python
for lens in ansylab.Camera.list():
    print(lens["id"], lens["facing"])
    for key in ("analysisFps", "previewFps", "highSpeedFps"):
        print(key, lens.get(key, {}))
```

预览和高速档先在 GPU 上把取景画面等比缩到宽度最多 640，再按传感器方向转正。例如 1920×1080 取景在竖屏上可得到 360×640 的 BGR 帧。两种档位均禁用闪光灯。自定义脚本需要检查 `cam.open()` 的返回值，使用完毕后调用 `cam.release()`。

读取帧的三种方式：

```python
bgr = cam.read()                 # 新分配 ndarray，简单但每帧分配内存
bgr = cam.read_into(buf)         # 复用缓冲区：尺寸不变时零分配
frame = cam.frame(timeout_ms=2000)   # 底层 Frame 对象，可直接取 RGBA
```

循环读取时可复用输出数组。

```python
view = ansylab.display()
buf = None
try:
    while ansylab.running():
        frame = cam.read_into(buf)
        if frame is None:
            continue
        buf = frame
        view.show(frame)
finally:
    cam.release()
```

其它操作：

```python
cam.torch            # 是否有闪光灯（bool）
cam.set_torch(True)  # 开关闪光灯
cam.torch = True     # 同上，属性写法
cam.current_id       # 实际绑定的相机 ID，未打开或释放后为空
cam.frame_counts()   # 采集完成和本机绘制的累计次数，重开相机后重新取基线
cam.release()
```

`Frame` 对象（`cam.frame()` 的返回值）：

```python
frame.rgba            # RGBA ndarray（零拷贝视图）
frame.bgr()           # 转成 BGR
frame.bgr(dst)        # 写入已有数组，避免分配
frame.close()         # 必须关闭，否则该帧不会被回收
with cam.frame() as f:   # 也可用上下文管理器
    ...
```

注意：

- 相机同一时刻只能被一个脚本占用；切页会停止脚本并释放相机
- 首帧通常需要 1–2 秒，`open()` 默认最多等 8 秒
- 未授予相机权限时 `open()` 返回 False，不抛异常

### 7.3 显示

新接口（推荐，视频是一个普通控件，放进布局由布局决定大小）：

```python
from ansylab import VideoWidget, ScaleFit, ScaleCrop, ScaleStretch

view = VideoWidget()          # 放进布局；不设高度时按画面宽高比自适应（没有帧时按 16:9 占位）
view.setScaleMode(ScaleCrop)  # 0=完整显示 Fit（默认）/ 1=裁切填满 Crop / 2=拉伸填满 Stretch
view.show(frame)              # 传 BGR / 灰度 ndarray
```

旧接口仍可用（兼容老程序）：

```python
view = ansylab.display()      # 返回同一个 VideoWidget，自动挂到 root 并拉伸
view.show(frame)
```

- 走 `AHardwareBuffer` 零拷贝，不要每帧再 `cv2.cvtColor`
- 画面高度由布局或画面宽高比决定，与摄像头像素分辨率无关：640×480 与 1920×1080 宽高比相同 → 显示区域完全一致
- 默认 `ScaleFit` 完整显示整幅画面（不裁剪）；需要铺满容器时用 `setScaleMode(ScaleCrop)`
- YOLO 示例使用 `VideoWidget` + `ScaleFit` 且不设拉伸，视频按画面比例完整显示
- 已删除「设置 → 画面缩放」，缩放行为改由控件自身的 `setScaleMode()` 决定
- 网页控制开启时，`show()` 会自动把帧推给浏览器，无需额外代码

### 7.4 控件（PyQt 风格布局 + 信号槽）

控件系统仿照 PyQt：**没有固定区/折叠区**，页面是一棵以 `ansylab.root` 为根的布局树。
所有控件（包括视频 `VideoWidget`）都通过 `addWidget` / `addLayout` 放进布局，位置和拉伸比例由布局决定。

#### 7.4.1 布局与容器

| 类 | 用法 |
|---|---|
| `VBoxLayout(parent=None, spacing=None, margins=None)` | `addWidget(w, stretch=0)` / `addLayout(l, stretch=0)` / `addStretch(k)` / `insertWidget(i, w, stretch=0)` / `removeWidget(w)` / `setStretch(i, k)` / `setSpacing(px)` / `setContentsMargins(l,t,r,b)` |
| `HBoxLayout(...)` | 同上（水平排列） |
| `GridLayout(...)` | `addWidget(w, row, col, rowSpan=1, colSpan=1)` / `addLayout(l, row, col, ...)` / `setColumnStretch(col, k)` / `setRowStretch(row, k)` |
| `FormLayout(...)` | `addRow("标签", 控件或布局)` 一行两列；`addRow(控件或布局)` 整行铺满 |
| `StackedLayout(...)` | `addWidget(w)` / `setCurrentIndex(i)` / `currentIndex()` |
| `Widget(parent=None)` | 通用容器：`setLayout(layout)`、`layout()` |
| `GroupBox(title="", parent=None)` | 带标题边框的分组框，内部用 `setLayout` 或 `VBoxLayout(group_box)` |
| `ScrollArea(parent=None)` | 可滚动区域，`setWidget(layout或控件)`、`takeWidget()`；不设高度时按内容自然撑开 |
| `TabWidget(parent=None)` | `addTab(页面或布局, "标题")` / `setCurrentIndex(i)` / `setTabText(i, text)` / `currentChanged` 信号 |
| `StackedWidget(parent=None)` | `addWidget(页面或布局)` / `setCurrentIndex(i)` / `currentChanged` 信号 |
| `Splitter(orientation=Horizontal)` | 子控件按 `stretch` 比例分配空间 |

布局的 `parent` 参数可以直接传布局或容器控件：`VBoxLayout(box)` 等价于 `box.setLayout(VBoxLayout())`。
`stretch` 是伸缩权重：`addWidget(view, 1)` 让视频占满剩余高度；`addStretch(1)` 是弹簧。

```python
import ansylab
from ansylab import VBoxLayout, HBoxLayout, FormLayout, GroupBox, Horizontal

view = ansylab.display()                  # 未指定父布局时自动挂到 root 并拉伸

page = VBoxLayout()
page.addWidget(view, 1)                   # 视频占满剩余空间

row = HBoxLayout()
row.addWidget(ansylab.Label("阈值"))
slider = ansylab.Slider(Horizontal, minimum=0, maximum=100, value=30, step=1)
row.addWidget(slider, 1)
page.addLayout(row)

box = GroupBox("参数")
form = FormLayout(box)
form.addRow("模式", ansylab.ComboBox(items=["快速", "精确"]))
form.addRow("滤波", ansylab.CheckBox("启用", checked=True))
page.addWidget(box)

ansylab.root.addLayout(page)
```

#### 7.4.2 控件清单

| 类 | 说明 | 主要读取 | 主要写入 / 方法 | 信号 |
|---|---|---|---|---|
| `Label(text="")` | 文字 / 图片 | `.text()`、`.pixmap()` | `.setText(s)`、`.setAlignment(AlignCenter)`、`.setPixmap(Pixmap或ndarray)`、`.clear()` |
| `Header(text="")` | 加粗小标题 | `.text()` | `.set(s)` / `.setText(s)` | — |
| `Divider()` | 分隔线 | — | — | — |
| `PushButton(text="")` | 按钮（可勾选） | `.clicked`、`.isChecked()` | `.setText(s)`、`.setCheckable(b)`、`.setChecked(b)`、`.toggle()`、`.click()` | `clicked`、`toggled(bool)` |
| `CheckBox(text="", checked=False)` | 勾选框 | `.isChecked()`、`.checkState()` | `.setChecked(b)`、`.setCheckState(i)`、`.click()` | `toggled(bool)`、`stateChanged(int)` |
| `RadioButton(text="", checked=False)` | 单选按钮 | `.isChecked()` | `.setChecked(b)`、`.setGroup("g")` | `toggled(bool)` |
| `Switch(text="", checked=False)` | 滑动开关（对应旧 toggle） | `.isChecked()` | `.setChecked(b)` | `toggled(bool)` |
| `Slider(orientation, minimum=0, maximum=100, value=0, step=1)` | 滑块（水平/垂直，可反向显示） | `.value()`、`.minimum()`、`.maximum()`、`.invertedAppearance()` | `.setValue(v)`、`.setRange(a,b)`、`.setSingleStep(s)`、`.setInvertedAppearance(b)` | `valueChanged(float)`、`sliderMoved(float)` |
| `SpinBox(minimum=0, maximum=99, value=0, step=1)` | 整数输入框（−/+） | `.value()`、`.wrapping()` | `.setValue(v)`、`.setRange`、`.setPrefix/.setSuffix`、`.setWrapping(b)` | `valueChanged(float)` |
| `DoubleSpinBox(..., decimals=2)` | 浮点输入框 | `.value()` | `.setDecimals(n)` | `valueChanged(float)` |
| `Dial(minimum=0, maximum=100, value=0, step=1)` | 圆形旋钮：旋钮完整不裁切，相对角度拖动（不会从左侧滑到右侧跳变），可加刻度 / 环绕 | `.value()`、`.wrapping()`、`.notchesVisible()` | `.setValue(v)`、`.setWrapping(b)`、`.setNotchesVisible(b)` | `valueChanged(float)` |
| `LCDNumber(digits=4)` | 数码管数字，支持 10/16/8/2 进制 | `.value()`、`.intValue()`、`.mode()` | `.display(v)` / `.setValue(v)`、`.setDigitCount(n)`、`.setMode(k)` / `.setHexMode()` 等 | — |
| `Gauge(title="", minimum=0, maximum=100, value=0, unit="", decimals=1, parent=None)` | 半圆仪表盘 | `.value()`、`.minimum()`、`.maximum()`、`.unit()`、`.decimals()` | `.setValue(v)`、`.setRange(lo,hi)`、`.setUnit(s)`、`.setDecimals(n)` | 只读 |
| `Sparkline(...)` | 参数同 `Gauge`，显示最近 60 个点 | 同上，`.points()` 读取历史 | 同上，`.clear()` 清空历史、保留当前读数 | 只读 |
| `ProgressBar(minimum=0, maximum=100, value=0)` | 进度条，可自定义文本（`%p` `%v` `%m`）、隐藏文本、忙碌动画 | `.value()`、`.format()` | `.setValue(v)`、`.setRange`、`.setFormat("%p%")`、`.setTextVisible(b)`、`.setIndeterminate(bool)`、`.reset()` | — |
| `ComboBox(items=None, index=0)` | 下拉框 | `.currentIndex()`、`.currentText()`、`.items()`、`.count()` | `.setCurrentIndex(i)`、`.addItem(s)`、`.addItems(l)`、`.insertItems(i, l)`、`.removeItem(i)`、`.setItemText(i, s)`、`.findText(s)`、`.clear()` | `currentIndexChanged(int)`、`currentTextChanged(str)`、`activated(int)` |
| `ListWidget()` | 列表（不设高度时按内容撑开） | `.currentRow()`、`.currentItem()`、`.items()` | `.addItem(s)` / `.addItems(l)`、`.insertItem(i, s)`、`.takeItem(i)`、`.removeItem(i)`、`.findText(s)`、`.setCurrentRow(i)`、`.clear()` | `currentRowChanged(int)`、`itemClicked(int)` |
| `TableWidget(rows=0, cols=0)` | 表格 | `.rowCount()`、`.columnCount()`、`.item(r,c)` | `.setItem(r,c,text)`、`.setCellText`、`.insertRow/removeRow/insertColumn/removeColumn`、`.takeItem(r,c)`、`.setHorizontalHeaderLabels(l)`、`.setRowCount`、`.setColumnCount`、`.clear()` | — |
| `LineEdit(text="", placeholder="")` | 单行输入（最大长度 / 回显模式 / 只读） | `.text()`、`.submitted` | `.setText(s)`、`.clear()`、`.setPlaceholderText(s)`、`.setMaxLength(n)`、`.setEchoMode(LineEdit.Password)`、`.setReadOnly(b)` | `textChanged(str)`、`textEdited(str)`、`returnPressed` |
| `TextEdit(text="")` / `PlainTextEdit` | 多行输入（带确定按钮，最小 3 行，不设高度时自然撑开） | `.toPlainText()`、`.submitted` | `.setPlainText(s)`、`.setPlaceholderText(s)`、`.setReadOnly(b)`、`.append(s)`、`.clear()` | `editingFinished` |
| `TextBrowser(text="")` | 只读多行输出 | `.toPlainText()` | `.setText(s)` / `.setPlainText(s)`、`.append(s)`、`.clear()` | — |
| `Plot(points=200, channels=1, y_min=None, y_max=None, window=0.0, title="")` | 折线图 | `window_points()`、`.points()` | `.push(*values)`、`.setPoints(seq)`、`.setYRange(lo, hi)`、`.setWindow(sec)`、`.clear()`、`.export_csv(path=None)` | — |
| `ImageWidget(title="")` | 静态图片（不设高度时按图片比例自然撑开） | `.pixmap()` | `.setImage(ndarray或PNG字节)`、`.setPixmap(Pixmap)`、`.clear()` | — |
| `VideoWidget()` | 视频控件（默认完整显示不裁剪，高度跟随画面宽高比） | `.scaleMode()` | `.show(frame)`、`.setScaleMode(ScaleFit/ScaleCrop/ScaleStretch)` | — |
| `Joystick(label="")` | 单摇杆 [-1,1]，宽度自适应（并排时自动缩小，上限 160dp） | `.x()`、`.y()`、`.value()` | `.set(x, y)` | — |
| `Pixmap()` | 图片对象，可给 `Label.setPixmap` / `ImageWidget.setPixmap` | `.width()`、`.height()`、`.isNull()` | `.load(路径或字节)` / `.fromFile(...)`、`.to_png()`、`.save(path)` | — |

所有控件（`Widget` 子类）通用：

```python
w.setText("...") / w.text()      # 文字类控件
w.setVisible(False) / w.hide() / w.show() / w.isVisible() / w.setHidden(b) / w.isHidden()
w.setEnabled(False) / w.disable() / w.enable() / w.isEnabled()
w.setLabel("标题")                # 可选：显示在控件上方的标题
w.setToolTip("提示") / w.toolTip()
w.setFixedHeight(120) / w.setMinimumWidth(80) / w.setMaximumHeight(200)
w.setFixedSize(200, 80) / w.setMinimumSize(w, h) / w.setMaximumSize(w, h)
w.remove() / w.deleteLater()     # 从布局树删除（连同子树）
```

类名沿用 PyQt、但**不带 Q 前缀**（PyQt 的 `QLabel` → `Label`、`QSlider` → `Slider`、`QVBoxLayout` → `VBoxLayout`、`Qt.Horizontal` → `Horizontal`），方便直接对照 PyQt 文档；`Widget(parent)`、`PushButton("确定", parent)` 里的 `parent` 可以是布局或容器控件，创建时即挂入。

#### 7.4.3 信号与事件循环

信号仿照 PyQt：`.connect(slot)` 注册槽函数，`.disconnect(slot)` 取消。信号是轮询式派发的——
`ansylab.sleep()`、`ansylab.running()`、`ansylab.exec_()` 和 `ansylab.process_events()` 会自动检查并调用槽函数。

```python
import ansylab
from ansylab import VBoxLayout, Label, Slider, PushButton, Horizontal

lbl = Label("值：30")
slider = Slider(Horizontal, minimum=0, maximum=100, value=30, step=1)
btn = PushButton("重置")

def reset():
    slider.setValue(30)

def changed(v):
    lbl.setText("值：%.0f" % v)

btn.clicked.connect(reset)
slider.valueChanged.connect(changed)

col = VBoxLayout()
col.addWidget(lbl); col.addWidget(slider); col.addWidget(btn)
ansylab.root.addLayout(col)

ansylab.exec_()          # 事件循环：阻塞在这里，自动派发信号；返回主页时退出
```

- 没有 connect 时，信号的布尔值语义仍是「本次是否触发」：`if btn.clicked:` 读一次清零
- `PushButton.clicked` 发射时不带参数；`Slider.valueChanged` 带当前值；`LineEdit.returnPressed` 不带参数
- `LineEdit` / `TextEdit` 的 `.submitted` 是「读一次清零」的布尔属性，适合轮询写法
- `RadioButton` 在同一容器（GroupBox / Widget / 根）内自动互斥；必要时用 `setGroup("名字")` 手动分组
- 用 `while ansylab.running(): ... ansylab.sleep(0.05)` 循环时，`sleep()` 里也会顺带派发信号

#### 7.4.4 完整示例

见内置 `widget` 示例：4 个标签页分别演示布局（Form/Grid/HBox/ScrollArea）、选择控件、数值与图表、摇杆。

#### 7.4.5 注意事项

| 做法 | 说明 |
|---|---|
| 控件创建后要放进布局 | 没挂到 `root` 或任何布局上的控件不会显示（`display()` 例外，会自动挂到 root） |
| 高频更新用 `.setText()` / `.setValue()` | 就地刷新，不重建界面；每帧调用开销很小 |
| 不要在循环里反复 `addWidget` / `remove` | 结构变化会整棵重建，打断正在进行的拖动 |
| 创建是同步的 | `w = Slider(...)` 之后立刻读 `w.value()` 拿到初值 |
| 修改 `items` | `ComboBox` / `ListWidget` 用 `addItem` / `clear`，或整表 `set_items` |
| 表格数据 | `TableWidget` 每次 `setItem` 都会同步到界面；批量修改建议先改完多次调用也可以 |
| 粘性布局问题 | 根布局在 ScrollView 里：`stretch` 用来分配**剩余**高度，超出屏幕后整页滚动 |
| 旧取舍已删除 | `DualJoystick` 已移除（需要双摇杆时用 `HBoxLayout` 放两个 `Joystick`，或旧工厂 `double_joystick`）；控件不再有“没有布局时代”的固定默认高度，尺寸交给布局 / `setFixedHeight` 决定 |

#### 7.4.6 旧版 API 兼容层

为了让上一版（固定区 / 折叠区）写的旧程序不改一行也能跑，`ansylab` 保留了旧工厂函数：
`slider / button / toggle / label / header / divider / text_input / text_output / text_field / joystick / double_joystick / combo_box / progress_bar / image / checkbox / radio_group / plot`，
以及 `display()`（可直接按旧写法定位置，返回 `VideoWidget`，自带 `.visible` / `.label` / `.remove()` 等旧属性）。

- 旧工厂忽略 `region=`（已无固定区 / 折叠区），直接创建对应的新控件并挂到 `root`（按顺序从上到下排），返回带旧属性风格的包装对象
- `double_joystick` 内部用 `GroupBox + HBoxLayout` 放两个 `Joystick` 实现
- 新程序请直接用 7.4 的 `VBoxLayout` + `VideoWidget/Slider/Label...`；兼容层只为老程序保留，网页控制台同样兼容旧接口

#### 仪表与趋势线

两种控件都支持负值。量程须满足 `minimum < maximum`，读数会限制在量程内。`decimals` 取 0 到 6，仅影响显示。趋势线的第一个点为初始值，每次写入新点都保留，含重复读数。

```python
import ansylab as lab

gauge = lab.Gauge("温度", -20, 80, 23.5, "°C", parent=lab.root)
trend = lab.Sparkline("温度趋势", -20, 80, 23.5, "°C", parent=lab.root)
slider = lab.Slider(lab.Horizontal, minimum=-20, maximum=80,
                    value=23.5, step=0.1, parent=lab.root)
slider.valueChanged.connect(gauge.setValue)
slider.valueChanged.connect(trend.setValue)
lab.exec_()
```

### 7.5 折线图

```python
p = ansylab.Plot(points=200, channels=3, title="加速度")
ansylab.root.addWidget(p)
while ansylab.running():
    p.push(ax, ay, az)        # 参数个数决定同时画几条线（最多 5）
    ansylab.sleep(0.02)
```

| 参数 | 默认 | 说明 |
|---|---|---|
| `points` | 200 | 最多保留的点数（超出丢最旧的） |
| `channels` | 1 | 曲线条数，取值 1–5 |
| `y_min` / `y_max` | 自动 | 给定后固定 Y 轴范围 |
| `window` | 0 | 时间窗口（秒）；`> 0` 时按时间裁剪，0 表示按点数 |
| `title` | `""` | 标题 |

```python
p.clear()                  # 清空数据
p.export_csv()             # 在 captures/ 下自动命名，同毫秒重名时追加序号
p.export_csv("/sdcard/my.csv")   # 显式指定路径会覆盖已有文件
p.window_points()          # 当前窗口内的点（列表）
```


### 7.6 IMU

```python
imu = ansylab.imu()
imu.enable("accel", "gyro", "game", rate_hz=50)

imu.acceleration        # (x, y, z) m/s²
imu.angular_velocity    # (x, y, z) rad/s
imu.magnetic_field / imu.gravity / imu.linear_acceleration
imu.rotation_vector     # (x, y, z, w)，含地磁
imu.game_rotation_vector
imu.quaternion          # (w, x, y, z)
imu.euler               # (方位, 俯仰, 横滚) 度
imu.pitch / imu.roll / imu.yaw
imu.accuracy("accel")   # 0~3，0 为不可信
imu.rotation_matrix()   # 3x3 旋转矩阵
imu.sample()            # ((ax,ay,az), (gx,gy,gz), (yaw,pitch,roll))，一次 JNI 取全
imu.disable() / imu.close()

ansylab.imu_available() # 本机可用传感器与最大采样率
```

| 要点 | 说明 |
|---|---|
| 传感器名 | `accel` / `gyro` / `game` / `mag` / `linear` / `gravity` / `rotation` |
| `rate_hz` | 请求采样率，设备可能给最近的可用值 |
| 读取频率 | 与采样率解耦，循环里按需读即可，越频繁越耗电 |
| 申请通道 | `enable()` 要求所选通道全部注册成功。失败会撤销本次订阅并返回错误。只需加速度时可用 `imu.enable("accel")` |
| 采样率上限 | 用 `imu_available()` 查看；通常 100–200 Hz |

注意：`getRotationMatrixFromVector()` 的入参必须是传感器原始 `[x, y, z, w]` 顺序，不可重排。

#### 7.6.1 磁力计（独立接口）

除 `imu.enable("mag")` 外，还提供独立的 `Magnetometer` 接口：只注册地磁（+加速度计做倾斜补偿），
直接给出磁场强度、倾斜补偿后的磁航向角与磁倾角，并支持硬铁/软铁校准。

```python
mag = ansylab.Magnetometer()
err = mag.start(rate_hz=50)        # 同时注册加速度计；空串表示成功
if not err:
    mag.field          # (x, y, z) 校准后的磁场，μT
    mag.strength       # |B| 磁场总强度，μT（地表约 25~65）
    mag.heading        # 磁航向角 0~360°，正北为 0、顺时针增大（需加速度计，拿不到为 nan）
    mag.inclination    # 磁倾角（°），向下为正
    mag.raw            # 优先返回未校准读数，缺少对应通道时返回系统校准值
    mag.bias           # 系统估计的硬铁偏置 (x, y, z)
    mag.accuracy       # 0~3（0=不可信 3=高）
    mag.read()         # 一次取全部：dict(field/raw/strength/heading/inclination/accuracy)
mag.close()            # 或 mag.stop() / mag.disable()

ansylab.magnetometer_available()   # 本机磁力计/加速度计名称与最大采样率，没有时返回空串
```

校准时请远离铁磁物体，绕三个轴转动手机，使每个轴都有变化。单轴无变化或样本包含非有限值时，`compute_calibration()` 会抛出 `ValueError`。

```python
with ansylab.Magnetometer() as mag:
    err = mag.start(rate_hz=50)
    if err:
        raise RuntimeError(err)
    samples = []
    for _ in range(500):
        field = mag.raw
        if field:
            samples.append(field)
        ansylab.sleep(0.02)
    offset, scale = mag.compute_calibration(samples)
    mag.set_calibration(offset, scale)
    print(mag.read())
    # 如需恢复系统校准，可调用 mag.reset_calibration()
```

| 要点 | 说明 |
|---|---|
| 磁场单位 | μT（微特斯拉）；`heading` / `inclination` 单位 ° |
| 航向角 | 用加速度计做倾斜补偿，手机不必绝对水平；需要加速度计可用 |
| `raw` 与 `field` | `raw` 是未校准传感器原始值；默认 `field` 取系统校准后的磁场，调用 `set_calibration()` 后 `field` 改为「`raw` 叠加用户校准参数」，`reset_calibration()` 恢复默认 |
| 校准样本 | `Magnetometer.compute_calibration(samples)` 的样本取自 `mag.raw`，与 `set_calibration` 配套 |
| 自动释放 | 脚本结束时停止采集并重置自定义校准，下一个脚本从系统校准开始 |

### 7.7 串口

```python
ansylab.Serial.list()          # [{'name','vendorId','productId','hasPermission',...}]

ser = ansylab.Serial(baud=115200, index=0, data_bits=8, stop_bits=1,
                     parity=ansylab.Serial.PARITY_NONE, flow=ansylab.Serial.FLOW_NONE)
ser.open()                     # 返回空串表示成功；首次需要系统 USB 授权
ser.write("hi\n")              # 接受 str 或 bytes
ser.read(256)                  # 非阻塞，返回 bytes（可能为空）
ser.read_line(timeout_ms=1000, max_bytes=4096)  # 到首个换行、超时或总字节上限为止
ser.read_until()               # 读到空闲或超时
ser.available                  # 缓冲区字节数
ser.stats()                    # 包括 rx、tx、pending、drop、error 等
ser.set_dtr(True) / ser.set_rts(True) / ser.ctrl_lines
ser.close()
```

| 参数 | 取值 |
|---|---|
| `parity` | 0 无 / 1 奇 / 2 偶 / 3 标记 / 4 空格 |
| `flow` | 0 无 / 1 RTS-CTS / 2 DSR-DTR / 4 XON-XOFF |
| `baud` | 9600 / 115200 / 921600 等 |

注意：

- `read()` 是非阻塞的，循环里读不到数据时返回 `b""`，不要忙等，配 `ansylab.sleep(0.01)`
- `read_line()` 返回包含首个换行的文本。预读的其余字节留给下一次读取，计入 `available` 和 `stats()["pending"]`。
- 串口示例分开处理接收、写盘和预览。`stats()["drop"]` 统计应用环形缓冲区覆盖的字节数，无法反映线缆、芯片或驱动丢失的数据。
- 需要保留已入队的尾包时，用 `tail = ser.close_and_drain()` 代替 `ser.close()`。返回值是尚未读取的字节。
- 命令序列中，`200:AT` 表示等待 200 毫秒再发 `AT`。切换端口或关闭串口会取消待发命令。
- 插拔会触发系统广播，`serial_list()` 重新枚举即可
- 脚本结束时框架会关闭串口；异常退出也会兜底关闭

### 7.8 YOLO

```python
import os
import ansylab

model = ansylab.YOLO(os.path.join(os.path.dirname(__file__), "model.onnx"), conf=0.25)
dets = model.detect(frame, conf=0.3)   # [(x1, y1, x2, y2, cls, score), ...]
model.names                            # 来自模型 metadata
model.close()
```

| 参数 | 默认 | 说明 |
|---|---|---|
| `conf` | 0.25 | 默认置信度阈值 |
| `iou` | 0.45 | NMS 的 IoU 阈值 |
| `imgsz` | 模型内记录值，缺省 640 | 预处理边长 |
| `names` | 模型 metadata | 显式传入可覆盖 |
| `use_npu` | True | False 则强制 CPU |

行为说明：

- 类别名、类别数、输入尺寸全部来自 ONNX 的 `metadata_props`；模型没写时退化为 `class_0..N`
- 输出类别数取 `output[1] - 4`，不假定 80 类
- 优先使用 QNN/HTP；初始化失败自动回退 CPU，脚本不中断
- 首次建会话会编译图（1.5–6 秒），每次启动都会发生
- `model.detect(frame, conf=0.3, iou=0.6)` 的两个阈值仅用于本次调用。无目标返回空列表，推理后端未返回结果时抛出 `RuntimeError`。
- `model.info` 显示实际后端。示例角标同步显示 NPU 或 CPU。

#### 采集、推理和绘制帧率

- `CAP` 统计 Camera2 完成回调，`INF` 统计完成的 `detect()`，`VIEW` 统计本机控件绘制的新帧。在同一时间窗口计数，推理来不及处理时跳过旧帧。
- 切换到「纯 NPU 测速」会先释放相机。脚本可调用 `model.benchmark_npu(frames=100, warmup=5)`，以全零输入测量 QNN/HTP 同步推理，排除拍摄、预后处理和显示。CPU 模式不提供该测速。
- 对支持的静态 YOLO 输出，应用复用输出缓冲并在原生层筛选候选框，再交给 Python 还原坐标和执行 NMS。不支持时自动使用完整输出。

#### 骁龙 888 / SM8350

realme RMX2202 的 HTP 能加载 V68 库，但会拒绝随包浮点 YOLOv8n 的第一层卷积。应用识别到 `SM8350` 或 `lahaina` 后，核对模型长度和 SHA-256。仅在与原版模型完全一致时，QNN 使用随包的 `accelerators/yolov8n_sm8350.onnx`。原始文件不变。指定 `use_npu=False` 或回退 CPU 时仍使用原模型。

量化保留检测头和全部 233 个原始算子，使用 16 位无符号激活和逐通道 8 位有符号卷积权重。输入输出仍为 FLOAT32，形状分别为 `[1,3,640,640]` 和 `[1,84,8400]`。实机建会话时禁用 CPU 算子回退，并先执行一次试推理。日志中应能看到 `ep=QNN/HTP arch=V68 cfg=auto model=A16W8`。

自定义模型按原路径加载。用有代表性的图片进行校准，另留独立图片验证精度。转换依赖版本见 `python tools/quantize_v68.py --help`。

```bash
python tools/quantize_v68.py --model best.onnx --calib calibration_images --out best_a16w8.onnx
```

内置变体使用 [COCO128](https://docs.ultralytics.com/datasets/detect/coco128/) 压缩包按相对路径排序的前 96 张图片校准，后 32 张用于本次回归。原图与量化图均沿用随包 YOLOv8n 的许可证。转换后请用自己的检测场景复核，再部署到目标设备。

在 realme RMX2202 上，v1.8 用上述 32 张图片分别测试 CPU 和 NPU，置信度阈值为 0.25，NMS 的 IoU 阈值为 0.45。下表统计预热后的单张处理时间，包含预处理、推理和后处理，不含模型初始化、取帧和绘图。

| 执行后端 | 模型 | 处理时间中位数 | 检测框总数 |
|---|---|---:|---:|
| CPU | 原始浮点模型 | 158.41 ms | 144 |
| QNN HTP V68 | A16W8 | 23.93 ms | 145 |

同类别按 IoU ≥ 0.5 一对一匹配时，有 141 对匹配框。量化可能改变部分预测。该样本只用于回归检查，完整精度需要在独立验证集上评估。

#### 在手机上自检

将下列脚本保存为 `main.py`，放入独立目录导入。脚本直接读取内置示例中的原始文件。

```python
import os
import ansylab

path = os.path.join(ansylab.data_root(), "apps", "yolo", "yolov8n.onnx")
info = ansylab.probe_model(path)
print(info)
# 骁龙 888 适配成功时可见 model=A16W8、result=ok
# 输入 1,3,640,640，输出 1,84,8400
```

| `result` | 含义 |
|---|---|
| `ok` | QNN 接管全部节点，推理成功 |
| `strict_fail` | 会话建不起来：可能是 QNN 后端没启动，也可能是图被分段 |
| `run_fail` | 会话建立成功但执行失败 |

返回的 `model` 字段说明实际测试了哪张图，`original` 为传入文件，`A16W8` 为内置适配版。若 ORT 报错包含未接管的节点名，结果会带 `node`。遇到 `strict_fail`，可用 `npu_diag` 进一步区分后端初始化和算子支持问题。

```python
print(ansylab.npu_diag("/path/model.onnx"))
# soc=SM8650 arch=V75 socModel=57 page=4KB 随包=V68,V69,V73,V75,V79,V81
# adsp=set htp=ok sys=ok getProviders rc=0 n=1 page=4KB
# auto: ok 1868ms
# auto+noProf: ok 2845ms
# ...
# diag_arch=68: ok 2997ms
# diag_坏路径(应失败): 失败(Error code - ORT_FAIL - message: This session contains ...)
```

它会把 QNN 配置阶梯逐条跑一遍并列出成败，最后一条故意用不存在的库路径，
用来确认「彻底失败时」的报错长什么样。换机型后 NPU 起不来，先跑这个。

模型要求见第 8 节。

### 7.9 网页控制台

入口：设置 → 网页控制。

| 设置项 | 说明 |
|---|---|
| 网页控制 | 开关，打开时显示访问地址与说明 |
| 启用密码 | 关闭后无需登录（默认开启） |
| 访问密码 | 默认 `123456`，可修改 |
| 访问地址 | `http://<局域网IP>:8080` |

服务在运行程序时启动，回主页或切页时停止。地址选择顺序：192.168 > 172.16-31 > 其他 > 10.x。

脚本也可显式启动，此时不受设置开关影响，生命周期由脚本决定：

```python
web = ansylab.web(port=8080, fps=15, quality=70)
print(web.url)          # http://<局域网IP>:8080/
web.stop()
```

- 自动服务跟随设置开关。脚本显式调用 `web()` 后可用 `stop()` 停服，在同一脚本中再次启动。
- 页面只在视频控件可见时订阅。视频以设定帧率和画质为上限，空闲连接被回收后页面会检查并恢复自己的订阅。
- 网页长按摇杆时每 200 毫秒保活一次。失联 1 秒后，对应摇杆归零。脚本设置的坐标独立保留。
- 网页和手机均忽略禁用或隐藏控件的操作。重新启用后，摇杆需要重新按下。

接口：

| 接口 | 说明 |
|---|---|
| `GET /` | 控制台页面（未登录显示登录页） |
| `POST /login` | 密码登录，写入 `ansylab_pw` cookie |
| `GET /stream` | MJPEG 流（`multipart/x-mixed-replace`） |
| `GET /api/widgets` | 控件状态 JSON |
| `GET /api/image?id=` | image 控件的 PNG |
| `POST /api/widget` | 操作控件 `{"id","action","value"}` |
| `GET /api/webstat` | 推流状态 |
| `WS /ws` | 控件状态推送，连接失败时退回 1 秒轮询 |

`action` 取值：`set_value`（滑块）、`set_flag`（开关/勾选）、`set_index`（下拉/单选）、
`set_text`（输入框）、`click`（按钮）、`set_joystick`（摇杆，`value=[x, y]`）；可勾选按钮的 `click` 会翻转选中状态，可勾选 GroupBox 用 `set_flag`。

实现要点：

- 标准库 `http.server`，无额外依赖
- 无客户端时不执行 JPEG 编码
- 每位观众独立降帧，所有观众共享最低档的 JPEG 画质。默认三档为 15 fps / 70、10 fps / 60、7 fps / 50。
- 最多 3 个客户端，超出返回 503
- 控件推送依赖控件层 revision，无变化时不重建 JSON
- 网页按同一棵布局树渲染（VBox/HBox/Grid/Form/Stacked 以及分组框/标签页/滚动区），不再分两栏
- 脚本调用 `ansylab.display()` 后，网页视频下方出现截图 / 录制 / 暂停 / 保存（浏览器端 canvas + MediaRecorder）

---

### 7.10 扬声器

```python
import ansylab

with ansylab.Speaker(volume=0.3) as speaker:
    speaker.beep(880, 150, wait=True)
    # 项目中有 sounds/ok.wav 时可播放文件
    # speaker.play("sounds/ok.wav", wait=True)
```

默认异步播放，脚本退出会停止声音。短脚本可用 `wait=True`。相对路径从入口脚本目录解析。播放器使用 Android 当前媒体输出，连接耳机或蓝牙音箱时可能从外设播放。单通道，新声音会替换上一段，仅调整本播放器音量。详见 [文件播放、循环与停止示例](docs/speaker.md)。

## 8. 模型要求

NPU 通过 ONNX Runtime 的 QNN EP 执行，模型图必须满足以下条件：

| 项 | 要求 | 不满足的后果 |
|---|---|---|
| 整图可接管 | QNN 认领全部节点 | 图分为 QNN 段与 CPU 段，HTP 执行报错（6033 / 1007） |
| 算子 | 仅使用 QNN 支持的算子 | 同上 |
| BatchNorm | 已折叠进 Conv | 图被分段 |
| opset | 使用导出时的原生 opset | 属性被重写后解析失败 |
| 形状 | 输入、输出均为静态维度 | 无法编译 |
| 输入 | 单输入、NCHW、float32 | 需在脚本内转换 |
| 输出 | float32 | 非 float 类型无法传回 Python |

建会话时设置 `session.disable_cpu_ep_fallback=1`，让未被 QNN 接管的节点触发错误。建好会话后还需要执行试推理。

注意：报 `graph nodes assigned to the default CPU EP` 有两种可能——
QNN EP 根本没起来（后端/设备初始化失败），或图只被认领了一部分。
实测把 `backend_path` 指向不存在的文件，报错与「图被分段」一字不差，
所以**不能拿这一句当模型不兼容的证据**，先跑 `ansylab.npu_diag()` 看
`htp=` / `skel=` 和每组配置的成败。

**骁龙 888 及以上机型的配置**

| 项 | 说明 |
|---|---|
| `htp_arch` | 只认数字（`68`/`69`/`73`/`75`/`79`/`81`），写 `v75` 会被判 `Invalid HTP architecture` |
| `soc_model` | 使用数字编号，SM8350 对应 30，SM8650 对应 57 |
| 默认策略 | 不写 `htp_arch`/`soc_model`，让 QNN 自己按 DSP 判断，跨机型最稳 |
| 兜底 | 显式架构 → soc_model → 关 fp16 → 默认性能模式 → VTCM 压到 4 MB → `htp_arch=68`（低档图向前兼容） |
| 建会话后自检 | NPU 会话建好先拿零输入跑一次，6033/1007 这类只在执行时暴露的错误当场就能发现并换下一组 |
| skel 从哪读 | Hexagon skel 是 **DSP 侧 fastrpc 打开**的，不是 App dlopen。所以拷一份到 `<filesDir>/ansylab/qnn`、放开读权限、排在 `ADSP_LIBRARY_PATH` 最前——绕开「DSP 读不到 nativeLibraryDir」和「厂商同名 skel 顶掉」 |
| stub 由谁加载 | `libQnnHtpV*Stub.so` 是 `libQnnHtp.so` 按 soname 找的，厂商 `/vendor/lib64` 有同名库就会抢先命中。启动时用绝对路径先把自己那份推进进程（日志 `stub 预载：ok`） |
| 实机结果 | SM8350（V68）已验证内置 A16W8 模型。一加 11（SM8550、V73）已确认内置 YOLO 使用 NPU。V75 和 V79 的历史实测见页首 |

**兼容性**

导出参数：`opset=17, simplify=True, dynamic=False, imgsz=640`，fp32。

| 模型 | 建会话 | 推理 | 输出形状 | 状态 |
|---|---|---|---|---|
| yolov8n | 2.2 s | 7.3 ms | 1,84,8400 | 可用 |
| yolov8s | 3.3 s | 10.3 ms | 1,84,8400 | 可用 |
| yolov8m | 6.1 s | 18.3 ms | 1,84,8400 | 可用 |
| yolo11n | 2.1 s | 8.7 ms | 1,84,8400 | 可用 |
| yolo11s | 4.0 s | 11.7 ms | 1,84,8400 | 可用 |
| yolov5nu | 2.5 s | 8.6 ms | 1,84,8400 | 可用 |
| YOLOX-Tiny（Renesas 导出） | — | — | — | `strict_fail`（74 个未折叠 BatchNorm） |

---

## 9. 模型工具

### 9.1 转换（tools/model_convert）

`.pt` → `.onnx`，固定参数并做静态校验与 CPU 试跑。

```
输入：best.pt（PyTorch 权重）
输出：best.onnx（静态形状、opset 17、已简化）
```

**环境要求**

| 项 | 要求 | 说明 |
|---|---|---|
| 操作系统 | Windows / WSL / Linux / macOS | 均可 |
| Python | 3.9 – 3.12 | 3.13+ 部分依赖无 wheel |
| 内存 / 磁盘 | ≥ 4 GB / ≥ 2 GB | torch 本体约 1.5 GB |
| GPU | 不需要 | 只导出，不训练 |

```bash
pip install -r tools/model_convert/requirements.txt
# 国内网络
pip install -r tools/model_convert/requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
# 仅导出时可用 CPU 版 torch，体积更小
pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
```

**用法**

```bash
# 最简：同名输出
python tools/model_convert/convert.py runs/detect/train/weights/best.pt

# 指定输出路径
python tools/model_convert/convert.py best.pt -o <demo目录>/best.onnx

# 自定义输入尺寸 / opset
python tools/model_convert/convert.py best.pt --imgsz 320 --opset 17

# 跳过运行时校验
python tools/model_convert/convert.py best.pt --no-verify
```

| 参数 | 默认 | 说明 |
|---|---|---|
| `weights` | 必填 | 输入 `.pt` 权重 |
| `-o, --out` | 同名 `.onnx` | 输出路径 |
| `--imgsz` | 640 | 输入边长，必须与训练一致 |
| `--opset` | 17 | ONNX opset |
| `--batch` | 1 | 手机端固定 1 |
| `--no-simplify` | 关 | 跳过图简化 |
| `--no-verify` | 关 | 跳过 CPU 试跑 |

**输出示例**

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

静态校验或 CPU 试跑失败返回 `2`。缺少试跑依赖也返回 `2`。指定 `--no-verify` 时只检查静态结构，通过后返回 `0` 并提示未验证 CPU。NPU 仍需真机自检。

**校验项**

| 检查 | 不通过的含义 |
|---|---|
| 单个 FLOAT32 输入 `[1,3,S,S]` | 批次、通道或边长与手机端预处理不一致 |
| 单个 FLOAT32 输出 `[1,4+类别数,候选框数]` | 手机端无法按 YOLO 检测头解析 |
| 无动态维度 | QNN 无法编译，App 加载失败 |
| `BatchNorm = 0` | 图会被 QNN 分段，HTP 执行崩溃 |
| opset ≤ 20 | 太新 QNN EP 不支持 |
| CPU 试跑得到非空、有限且形状一致的输出 | 运行环境或模型需要检查 |

**部署与自检**

```bash
# 方式一：App 内「导入项目文件夹」，选中含 main.py / icon.png / best.onnx 的目录
# 方式二：adb
adb push best.onnx /data/local/tmp/
adb shell run-as com.ansylab.vision cp /data/local/tmp/best.onnx files/ansylab/apps/mydemo/
```

```python
info = ansylab.probe_model("/data/user/0/com.ansylab.vision/files/ansylab/apps/mydemo/best.onnx")
# {'result': 'ok', 'init_ms': '2247', 'run_ms': '7.3', ...}
```

`ok` 表示严格会话已通过试跑。`strict_fail` 表示严格会话创建失败，需结合设备和节点日志分析。`run_fail` 表示会话创建成功但试跑失败。

**常见问题**

| 现象 | 原因 | 处理 |
|---|---|---|
| `Unrecognized attribute: axis` | opset 太低 | 用默认 `--opset 17` |
| `BatchNorm 74` | 权重导出时未折叠 BN | 用 Ultralytics 官方导出链路 |
| `存在动态维度` | 导出带了 `dynamic=True` | 脚本已固定为 `False` |
| `执行失败` | 模型结构异常 | 用 `--no-simplify` 重试 |
| 首次导出很慢 | 加载 torch | 正常，后续几百毫秒 |
| 手机帧率偏低 | imgsz 或模型过大 | 换 `yolov8n/s` 或降低 imgsz |

### 9.2 内置模型来源

`app/src/main/assets/demo/yolo/yolov8n.onnx`：

| 项 | 值 |
|---|---|
| 权重 | `yolov8n.pt`（Ultralytics release `v8.3.0`） |
| 导出 | `ultralytics 8.4.207`，`opset=17, simplify=True, dynamic=False, imgsz=640` |
| 大小 / SHA-256 | 12,851,104 字节 / `5ADEE3B8…3D499C06` |
| 许可 | AGPL-3.0 |

复现：

```bash
pip install ultralytics
yolo export model=yolov8n.pt format=onnx opset=17 simplify=True dynamic=False imgsz=640
```

### 9.3 其他辅助脚本

数据集转换与量化脚本位于 `tools/`：

| 脚本 | 作用 |
|---|---|
| `tools/ndjson_to_yolo.py` | Ultralytics Platform NDJSON → YOLO 数据集（下载图片、写标签、生成 data.yaml） |
| `tools/quantize_yolo.py` | INT8 量化（QDQ、per-channel、uint8 激活） |
| `tools/quantize_v68.py` | 骁龙 888 整图 A16W8 量化，保留检测头与原始 I/O |
| `tools/validate_quant.py` | fp32 / int8 精度对比 |
| `tools/diag_quant.py` | 量化异常定位（输出分布、可疑节点） |

权重下载与推送脚本位于 `.agent/tools/`（临时工具，不随仓库发布）：

| 脚本 | 作用 |
|---|---|
| `.agent/tools/prepare_model.py` | 下载官方权重 → 调用 model_convert 导出 → 推送设备 |

## 10. 训练流程

以单类别检测为例：

```bash
# 1. 数据集
python tools/ndjson_to_yolo.py dataset.ndjson -o ~/dataset/demo
# 缺少训练集或独立验证集时，data.yaml 对应项为 null，返回 2。
# 训练集和验证集有同源或字节相同的图片时，val 为 null。下载失败返回 1。
# --check-only 只检查清单和来源，不下载或比对图片内容。

# 2. 训练
yolo detect train model=yolov8n.pt data=~/dataset/demo/data.yaml \
  epochs=200 imgsz=640 batch=16 device=0

# 3. 转 ONNX
python tools/model_convert/convert.py runs/detect/train/weights/best.pt \
  -o <demo目录>/demo.onnx

# 4. 自检（设备端）
# ansylab.probe_model(".../apps/<程序名>/demo.onnx")
```

环境要求：

| 项 | 要求 |
|---|---|
| GPU | 支持 CUDA 的 NVIDIA 显卡；WSL 内 `nvidia-smi` 可见 |
| torch | CUDA 版本（PyPI 的 linux wheel 自带 CUDA） |
| 显存 | yolov8n @640 batch16 约 2.1 GB |
| 数据集划分 | 按视频/场景划分，不按帧随机划分 |

新建 demo 目录：

```
<demo目录>/
  main.py       # 可复制 assets/demo/yolo/main.py，修改 MODEL 指向
  icon.png      # 256x256
  <model>.onnx  # 转换产物
```

把该目录放进 `app/src/main/assets/demo/` 后重新构建，即可随 APK 预置。

---

## 11. 内置程序

| 程序 | 内容 |
|---|---|
| `apps/serial` | 串口助手：文本/HEX 双栏、折线图（`%f,%f,...`，最多 5 路）、自定义指令、命令序列、接收自动保存、导出日志、自动发送、DTR/RTS |
| `apps/yolo` | NPU 检测：摄像头/闪光灯选择、分辨率/帧率下拉、置信度、类别过滤、类别名开关、统计重置 |
| `apps/mouse` | 单类别鼠标检测（yolov8n，自训练；未随 APK 预置，需自行导入） |
| `apps/widget` | 仪表与提示音、布局、选择、图表和摇杆，共 5 页 |
| `apps/sensor` | 用 `TabWidget` 展示加速度、陀螺仪、姿态、磁力计。10 秒曲线，支持暂停、清零、分通道导出 CSV |

四个内置程序来自 `assets/demo/`。`mouse` 需要自行导入。升级时会检查 `serial`、`yolo`、`sensor` 和 `widget` 的入口文件指纹。只有仍与已知原版一致的 `main.py` 才会自动更新，现有模型、命令和设置保持原样。

首次升级到 v1.11，应用会先安装 `sensor`。已登记的原版 `imu` 若入口和图标均未改动，且目录没有额外文件，会归档至数据目录的 `.demo-backup/imu`。改过的 `imu`、同名导入的项目和已有归档均保留。若此前已删除内置 `imu`，则跳过自动安装 `sensor`。可手动导入 [sensor 示例目录](app/src/main/assets/demo/sensor)。原有的 `ansylab.imu()` 接口继续可用。

`sensor` 的 25、50、100、200 Hz 是请求频率。页面显示有效轮询频率，可能包含同一硬件采样的重复读取。游戏旋转向量给出相对方位角，需要磁航向时请查看磁力计页。各页可用性取决于设备硬件。导出时每个有数据的通道各写一份 CSV 到 `captures/`。

旧版首次复制曾中断的 `yolo` 示例可能缺少模型。升级时会检查安装记录、入口及其余文件。符合原版特征且缺少 `yolov8n.onnx` 时会补齐一次。旧版没有单独记录模型删除操作，因此手动只删过原版模型的目录也可能触发此次补齐。删除整个示例或其入口后不会自动恢复。

---

## 12. 调试

Debug 版可通过 adb 下发脚本。以下命令依赖 `run-as`。

```bash
adb push script.py /data/local/tmp/x.py
adb shell run-as com.ansylab.vision cp /data/local/tmp/x.py files/ansylab/scripts/x.py
adb shell am start -n com.ansylab.vision/.MainActivity \
    -e script /data/user/0/com.ansylab.vision/files/ansylab/scripts/x.py
```

日志：

```bash
# release 包不能 run-as，Kotlin/Python 日志都会镜像到外部目录，直接 cat 即可
adb shell cat /sdcard/Android/data/com.ansylab.vision/files/ansylab.log

# 调试包可以进私有目录，Python 的 print 在这里
adb shell run-as com.ansylab.vision cat files/ansylab/logs/last_run.log
```

提交问题时请提供机型、系统版本、应用版本、`model.info` 和错误前后的相关日志。先移除私有路径、网络地址及敏感内容。

`tools/demo_npu/` 是一个**不预装**的诊断程序（界面版）。压成 zip 后在主页「+」导入，
点「一键完整诊断」就能看到本机 SoC / 架构 / 随包 skel / 自检结果 / 每档 QNN 配置的成败，
还能把报告存成文件发出来。适合把 APK 发给不会用 adb 的人。

命令行版（不用装东西）：

```bash
adb push tools/npu_diag.py /sdcard/Android/data/com.ansylab.vision/files/
adb shell am start -n com.ansylab.vision/.MainActivity \
    -e script /sdcard/Android/data/com.ansylab.vision/files/npu_diag.py -e autorun true
```

串口回归可用以下命令运行。测试使用模拟输入，真实吞吐还取决于 OTG、串口芯片、线缆和设备端调度。

```powershell
python -m unittest discover -s app/src/test/python -p "test_serial_demo.py" -v
.\gradlew.bat :app:testDebugUnitTest --tests "com.ansylab.vision.SerialBufferTest"
```

---

## 13. 已知限制

| 限制 | 说明 |
|---|---|
| 仅 arm64-v8a | 模拟器 x86 无法运行（Chaquopy / opencv wheel 限制） |
| 单脚本 | 同一时刻只运行一个脚本，切页会停止旧脚本并释放资源 |
| 推流限局域网 | 服务仅监听本机网卡，不做公网穿透 |
| 无列表控件 | 嵌套滚动冲突，未实现 |
| NPU 性能模式固定 burst | 不提供降频选项 |
| 模型须整图可接管 | 见第 8 节；分段会导致 HTP 执行失败 |
| 无 context 缓存 | 每次启动重新编译图，1.5–6 秒 |
| APK 体积 | v1.11 正式版约 142 MiB，包含 Python 环境、QNN 运行库及内置模型 |
| NPU 机型覆盖 | SM8350（V68）、SM8550（V73）、SM8650（V75）和 SM8750（V79）的实测记录见页首。其他机型和自定义模型需单独验证 |

---

## 许可证

**本项目整体采用 AGPL-3.0**（[LICENSE](LICENSE)）。

原因：项目内置并调用 Ultralytics YOLOv8 模型与其导出产物，而 Ultralytics 的代码与模型均为 AGPL-3.0；
按 AGPL 的传染性，与之结合发布的整体作品需以同一许可开源。

| 内容 | 许可 |
|---|---|
| 本项目源码（Kotlin / Python / 脚本） | **AGPL-3.0** |
| `assets/demo/yolo/yolov8n.onnx` | AGPL-3.0（Ultralytics 预训练权重导出） |
| `assets/accelerators/yolov8n_sm8350.onnx` | 基于上面的 YOLOv8n 量化，沿用 AGPL-3.0 |
| Qualcomm QNN 运行库（Gradle 引入的 `qnn-runtime`） | Qualcomm AI Engine Direct SDK 许可，非开源 |
| 第三方依赖 | MIT / Apache-2.0 / BSD / PSF，见第 1 节 |

AGPL-3.0 的主要义务：

| 场景 | 义务 |
|---|---|
| 自用、内部实验 | 无额外义务 |
| 分发 APK 或修改版 | 提供完整对应源码（含修改），保留版权与许可声明 |
| 通过网络提供服务（SaaS） | 同样需向使用者提供源码（§13） |
| 二次开发后发布 | 衍生作品继续使用 AGPL-3.0，不得改为闭源许可 |

如需闭源商用，需要移除 YOLO 相关组件（改用 Apache-2.0 的检测模型），或向 Ultralytics 购买商业许可。

## 致谢

- [Ultralytics](https://github.com/ultralytics/ultralytics) —— YOLO 实现与预训练权重
- [ONNX Runtime](https://github.com/microsoft/onnxruntime) —— QNN Execution Provider
- [Chaquopy](https://chaquo.com/chaquopy/) —— Android 上的 CPython
- [CameraX](https://developer.android.com/jetpack/androidx/releases/camera)、[usb-serial-for-android](https://github.com/mik3y/usb-serial-for-android)

