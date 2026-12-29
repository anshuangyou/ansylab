"""YOLO 实时检测 demo（NPU），带摄像头选择与闪光灯控制。

程序结构：
    yolo_demo/
        icon.png
        main.py             入口脚本
        yolov8n.onnx        内置模型（可用自备 yolov8n_int8.onnx 覆盖）

界面用 PyQt 风格的布局组织：
    顶部视频（stretch=1 占满剩余高度）
    状态文字（Label）
    一行操作：运行模式 / 重试相机 / 摄像头 / 闪光灯（HBoxLayout）
    参数分组：分辨率、帧率、置信度、类别过滤、显示类别名、重置统计（GroupBox + FormLayout）
"""

import os
import time
from typing import NamedTuple

import cv2

import ansylab

HERE = os.path.dirname(os.path.abspath(__file__))
MODEL = os.path.join(HERE, "yolov8n_int8.onnx")
if not os.path.exists(MODEL):
    MODEL = os.path.join(HERE, "yolov8n.onnx")

COLORS = [
    (255, 56, 56), (255, 157, 151), (255, 112, 31), (255, 178, 29),
    (207, 210, 49), (72, 249, 10), (146, 204, 23), (61, 219, 134),
    (26, 147, 52), (0, 212, 187), (44, 153, 168), (0, 194, 255),
]


def cam_label(c):
    facing = {"front": "前摄", "back": "后摄", "external": "外接"}.get(c.get("facing"), "相机")
    flash = " 闪光" if c.get("flash") else ""
    return "#%s %s %.1fmm%s" % (c.get("id"), facing, float(c.get("focal", 0.0)), flash)


def draw(frame, dets, names, fps, show_names, backend):
    for x1, y1, x2, y2, cls, score in dets:
        color = COLORS[int(cls) % len(COLORS)]
        cv2.rectangle(frame, (int(x1), int(y1)), (int(x2), int(y2)), color, 2)
        if show_names:
            name = names[cls] if cls < len(names) else str(cls)
            label = "%s %.2f" % (name, score)
            cv2.putText(frame, label, (int(x1) + 2, int(y1) - 6),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 0, 0), 4)
            cv2.putText(frame, label, (int(x1) + 2, int(y1) - 6),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.45, color, 1)

    text = "%s  CAP %s  INF %s  VIEW %s" % ((backend,) + fps)
    scale = min(0.68, max(0.25, (frame.shape[1] - 20) / 690.0))
    for color, thickness in [((0, 0, 0), 4), ((255, 255, 255), 1)]:
        cv2.putText(frame, text, (10, 26), cv2.FONT_HERSHEY_SIMPLEX, scale,
                    color, thickness)
    return frame


STANDARD_SIZES = ("640x480", "1280x720", "1920x1080")
PROFILES = {"analysis": "analysisFps", "high_speed": "highSpeedFps", "preview": "previewFps"}
MODE_NAMES = {"analysis": "分析", "high_speed": "高速", "preview": "预览"}


def camera_sizes(camera):
    """分辨率单独选择，保留仅预览或高速会话支持的尺寸。"""
    analysis = camera.get("analysisFps") or {}
    # 只要能用常见尺寸，就省略那些仅支持低帧率的非常用分析尺寸。
    sizes = set(STANDARD_SIZES).intersection(analysis) or set(analysis)
    for field in PROFILES.values():
        for size, ranges in (camera.get(field) or {}).items():
            if any(0 < low <= high and high > 30 for low, high in ranges):
                sizes.add(size)
    common = [size for size in STANDARD_SIZES if size in sizes]
    extra = sorted(sizes.difference(common), key=lambda s: tuple(map(int, s.split("x"))))
    return common + extra or list(STANDARD_SIZES)


def camera_intervals(camera, size, mode):
    ranges = {}
    for low, high in (camera.get(PROFILES[mode]) or {}).get(size, []):
        if 0 < low <= high:
            ranges[high] = max(low, ranges.get(high, 0))
    return ranges


def camera_rates(camera, size):
    """菜单只列当前尺寸的目标值。只有更高硬件档时也可以申请 60。"""
    targets = set(camera_intervals(camera, size, "analysis"))
    for mode in ("preview", "high_speed"):
        targets.update(fps for fps in camera_intervals(camera, size, mode) if fps > 30)
    if any(fps >= 60 for fps in targets):
        targets.add(60)
    rates = {fps: str(fps) for fps in sorted(targets)}
    if size in (camera.get("analysisFps") or {}) or not targets:
        rates[0] = "系统默认"
    return rates


class CameraRequest(NamedTuple):
    camera_id: str
    size: str
    fps: int


class CameraOptions:
    def __init__(self, cameras, lens, size, rate):
        self.cameras, self.lens, self.size, self.rate = cameras, lens, size, rate
        self.lens_index = self.size_key = None
        self.requests = []

    def select_rate(self, target):
        self.rate.set_items(list(self.rates.values()), self.requests.index(target))

    def hint(self, index):
        if max(self.by_fps) > 30:
            return ""
        for i in [index] + [j for j in range(len(self.cameras)) if j != index]:
            camera = self.cameras[i]
            for other in camera_sizes(camera):
                targets = camera_rates(camera, other)
                if max(targets) > 30:
                    lens = "" if i == index else " #%s，" % camera["id"]
                    fps = 60 if 60 in targets else max(targets)
                    return "切换到%s分辨率 %s 可选 %d FPS" % (lens, other, fps)
        return "本镜头未提供高于 30 FPS 的档位"

    def read(self):
        index = self.lens.index
        camera = self.cameras[index]
        if index != self.lens_index:
            sizes = camera_sizes(camera)
            current = self.size.value
            self.size.set_items(sizes, sizes.index(current) if current in sizes else 0)
            self.lens_index = index
        size = self.size.value
        if (index, size) != self.size_key:
            previous = self.requests[self.rate.index].fps if self.requests else None
            self.size_key = (index, size)
            self.rates = camera_rates(camera, size)
            self.by_fps = {fps: CameraRequest(str(camera["id"]), size, fps) for fps in self.rates}
            self.requests = list(self.by_fps.values())
            self.tip = self.hint(index)
            default = max((fps for fps in self.rates if fps <= 30), default=min(self.rates))
            self.select_rate(self.by_fps.get(previous, self.by_fps[default]))
        return self.requests[self.rate.index]

    def fallback(self, request):
        # 不为回退悄悄改变尺寸。仅高速尺寸没有安全的普通档。
        if request.fps <= 30:
            return self.by_fps.get(0) if request.fps else None
        safe = max((fps for fps in self.by_fps if fps <= 30), default=None)
        return self.by_fps.get(safe)


class FrameRates:
    """同一个单调时钟窗口内，分别统计完成采集、检测和本机预览绘制的帧。"""
    def __init__(self, camera, target=0):
        self.captured, self.drawn = camera.frame_counts()
        self.target = target
        self.slow_windows = 0
        self.start = time.monotonic()
        self.completed = 0
        self.values = (None, None, None)

    def detected(self, camera, now):
        self.completed += 1
        elapsed = now - self.start
        if elapsed < 1.0:
            return False
        captured, drawn = camera.frame_counts()
        self.values = (
            (captured - self.captured) / elapsed if captured >= self.captured and captured else None,
            self.completed / elapsed,
            (drawn - self.drawn) / elapsed if drawn >= self.drawn else None,
        )
        # 只依据实际采集数提示，短时波动、慢推理或慢绘制都不触发换档。
        actual = self.values[0]
        slow = self.target > 30 and actual is not None and actual <= min(30, self.target * 0.75)
        self.slow_windows = self.slow_windows + 1 if slow else 0
        self.start, self.completed = now, 0
        self.captured, self.drawn = captured, drawn
        return True

    def text(self):
        return tuple("--" if v is None else "%.1f" % v for v in self.values)


def benchmark(model, mode, info, detail):
    """无摄像头、绘制和 Python 预后处理。只在确认是 NPU 时运行。"""
    if "ep=QNN/HTP" not in model.info:
        info.setText("纯 NPU 测速不可用")
        detail.setText("当前使用 CPU 或后端未就绪，请检查模型和运行日志。")
        return
    info.setText("纯 NPU 测速 · 正在预热 5 帧")
    detail.setText("全零输入 · 只计 QNN/HTP 会话推理时间")

    def progress(done, count):
        if mode.index != 1 or not ansylab.running():
            return False
        if done and done % 10 == 0:
            info.setText("纯 NPU 测速 · %d / %d" % (done, count))
        return True

    try:
        result = model.benchmark_npu(frames=100, warmup=5, progress=progress)
    except Exception as error:
        info.setText("纯 NPU 测速失败")
        detail.setText(str(error))
        print("[demo] NPU benchmark error", error)
        return
    if result is not None:
        summary = "纯 NPU  %.1f FPS  ·  平均 %.2f ms" % (result["fps"], result["mean_ms"])
        stats = "100 次推理  ·  P50 %.2f ms  ·  P95 %.2f ms" % (result["p50_ms"], result["p95_ms"])
        info.setText(summary)
        detail.setText(stats + "\n仅计会话推理，未计相机、预后处理和显示。")
        print("[demo]", summary, stats)


def main():
    cams = ansylab.Camera.list()
    labels = [cam_label(c) for c in cams] or ["（没有找到相机）"]
    default_lens = next((i for i, c in enumerate(cams) if c.get("facing") == "back"), 0)

    model = ansylab.YOLO(MODEL, conf=0.25)
    try:
        _run(model, cams, labels, default_lens)
    finally:
        model.close()


def _run(model, cams, labels, default_lens):
    session = model.info
    backend = "NPU" if "ep=QNN/HTP" in session else ("CPU" if "ep=CPU" in session else "YOLO")
    view = ansylab.VideoWidget()
    view.setScaleMode(ansylab.ScaleFit)       # 完整显示整幅画面，不裁剪

    info = ansylab.Label("等待第一帧 ...")
    detail = ansylab.Label("")
    mode = ansylab.ComboBox(items=["实时检测", "纯 NPU 测速"])
    again = ansylab.PushButton("重试相机")
    again.setVisible(False)
    cam_box = ansylab.ComboBox(items=labels, index=default_lens)
    torch_sw = ansylab.Switch("闪光灯", False)

    res_box = ansylab.ComboBox(items=list(STANDARD_SIZES))
    fps_box = ansylab.ComboBox(items=["系统默认"])
    options = CameraOptions(cams, cam_box, res_box, fps_box)
    conf_slider = ansylab.Slider(ansylab.Horizontal, minimum=0.10, maximum=0.90,
                                  value=0.25, step=0.05)
    # 类别下拉：按「模型里有哪些类」初始化，跑起来不重建控件
    names = ["（全部）"] + ["%d %s" % (i, n) for i, n in enumerate(model.names)]
    class_box = ansylab.ComboBox(items=names)
    show_names = ansylab.Switch("显示类别名", True)
    reset_btn = ansylab.PushButton("重置统计")

    # ---- 布局 -------------------------------------------------------------
    page = ansylab.VBoxLayout()
    page.addWidget(view)                          # 视频高度跟随画面宽高比（完整不裁剪）
    page.addWidget(info)
    page.addWidget(detail)
    bar = ansylab.HBoxLayout()
    bar.addWidget(mode, 1)
    bar.addWidget(again)
    bar.addWidget(torch_sw)
    page.addLayout(bar)
    page.addWidget(cam_box)                       # 摄像头名较长，单独占一行
    box = ansylab.GroupBox("参数")
    form = ansylab.FormLayout(box)
    form.addRow("分辨率", res_box)
    form.addRow("相机帧率 (FPS)", fps_box)
    form.addRow("置信度阈值", conf_slider)
    form.addRow("只看某个类别", class_box)
    form.addRow(show_names)
    form.addRow(reset_btn)
    page.addWidget(box)
    ansylab.root.addLayout(page)

    # 整组显示/隐藏，避免测速时留下分组标题和表单的静态标签。
    live_widgets = (view, cam_box, torch_sw, box)

    cam = None
    torch_on = False
    active = None
    in_benchmark = False
    notice = ""
    pending_fallback = None
    frames = total = 0
    buf = None
    last_report = time.monotonic()

    def close_camera():
        nonlocal cam, torch_on, buf
        if cam is not None:
            cam.release()
            cam = None
        buf = None
        torch_on = False
        torch_sw.setChecked(False)

    def open_camera(request):
        nonlocal cam
        w, h = map(int, request.size.split("x"))
        try:
            cam = ansylab.Camera(w, h, fps=request.fps, camera_id=request.camera_id)
            cam.open_timeout_ms = 5000
            return cam.open()
        except Exception as error:
            print("[demo] camera open error", error)
            return False

    def camera_failed(request, reason, can_fallback):
        nonlocal active, pending_fallback
        close_camera()
        # 打开或读帧期间用户可能已经换档。旧请求不能覆盖新选择。
        if mode.index != 0 or options.read() != request:
            active = None
            return
        view.setVisible(False)
        safe = options.fallback(request) if can_fallback else None
        if safe is not None:
            message = "%s 档%s，回退到 %s" % (options.rates[request.fps], reason, options.rates[safe.fps])
            pending_fallback = (safe, message)
            options.select_rate(safe)
            info.setText(message)
            print("[demo]", message)
        else:
            info.setText("相机%s，请检查镜头和相机权限" % reason)
            hint = notice or options.tip
            detail.setText((hint + "\n" if hint else "") + "可换一个档位、重试相机或切换到纯 NPU 测速。")
            again.setVisible(True)

    if not cams:
        for widget in live_widgets:
            widget.setVisible(False)
        info.setText("没有可用相机，可切换至纯 NPU 测速。")

    try:
        while ansylab.running():
            selected = mode.index == 1
            changed = selected != in_benchmark
            if changed:
                close_camera()
                active = None
                pending_fallback = None
                in_benchmark = selected
                for widget in live_widgets:
                    widget.setVisible(bool(cams) and not selected)
                again.setText("重新测速" if selected else "重试相机")
                again.setVisible(selected)
                if not selected and not cams:
                    info.setText("没有可用相机，可切换至纯 NPU 测速。")
                    detail.setText("")

            if in_benchmark:
                if again.clicked or changed:
                    again.setEnabled(False)
                    try:
                        benchmark(model, mode, info, detail)
                    finally:
                        again.setEnabled(True)
                ansylab.sleep(0.08)
                continue

            if not cams:
                ansylab.sleep(0.15)
                continue

            # ---- 切换摄像头 / 分辨率 / 帧率：只重开一次，失败后等待用户选择。
            request = options.read()
            retry = cam is None and again.clicked
            if request != active or pending_fallback is not None or retry:
                close_camera()
                again.setVisible(False)
                active = request
                is_fallback = pending_fallback is not None and pending_fallback[0] == request
                notice = pending_fallback[1] if is_fallback else ""
                pending_fallback = None
                cid, size, target = request
                torch_sw.setEnabled(False)
                camera = cams[options.lens_index]
                target_label = options.rates[target] + (" FPS" if target else "")
                info.setText("正在打开 #%s  %s  ·  目标 %s" % (cid, size.replace("x", "×"), target_label))
                detail.setText(notice or ("正在自动选择相机档位…" if target > 30 else options.tip))
                if not open_camera(request):
                    camera_failed(request, "打开失败", target > 0 and not is_fallback)
                    continue
                # 探测期间可以改控件。只呈现仍在使用的请求。
                if mode.index != 0 or options.read() != request:
                    close_camera()
                    active = None
                    continue
                capture_mode = cam.capture_mode
                torch_sw.setEnabled(capture_mode == "analysis")
                source = "%s取景 %s" % (MODE_NAMES[capture_mode], size.replace("x", "×"))
                if cam.fps != target:
                    source += "（%d 档）" % cam.fps
                if cam.actual_fps is not None and cam.actual_fps < target - max(1, target * 0.05):
                    notice = "选档时采集 %.1f FPS，未达目标 %d FPS" % (cam.actual_fps, target)
                view.setVisible(True)
                actual_id = cam.current_id or cid
                if actual_id != cid:
                    notice = "镜头 #%s 不可用，已切到 #%s" % (cid, actual_id)
                rates = FrameRates(cam, target)
                last_report = time.monotonic()
                last_status = None
                timeouts = 0
                # 红外等慢镜头可能一秒才有一帧，分段等候以便切换模式。
                minimum = camera_intervals(camera, size, capture_mode).get(cam.fps, 1)
                timeout_limit = 4 if minimum <= 2 else 2
                continue

            if cam is None:
                ansylab.sleep(0.1)
                continue

            # ---- 闪光灯
            if capture_mode == "analysis" and torch_sw.isChecked() != torch_on:
                torch_on = torch_sw.isChecked()
                err = cam.set_torch(torch_on)
                if err:
                    notice = "闪光灯：" + str(err)
                    torch_sw.setChecked(False)
                    torch_on = False

            try:
                frame = cam.read_into(buf, timeout_ms=800)
            except Exception as error:
                print("[demo] camera read error", error)
                camera_failed(request, "读帧失败", target > 30)
                continue
            if frame is None:
                timeouts += 1
                info.setText("读帧超时 · 正在等待相机")
                if timeouts >= timeout_limit:
                    camera_failed(request, "没有新帧", target > 30)
                continue
            timeouts = 0
            buf = frame
            frames += 1

            if reset_btn.clicked:
                total = 0
                rates = FrameRates(cam, target)

            dets = model.detect(frame, conf=conf_slider.value())
            now = time.monotonic()
            updated = rates.detected(cam, now)

            # 类别过滤：下拉选了某一类就只画那一类
            pick = class_box.index
            if pick > 0:
                dets = [d for d in dets if int(d[4]) == pick - 1]
            total += len(dets)

            if updated or last_status is None or now - last_status >= 0.25:
                last_status = now
                info.setText("%s  实测采集 %s  推理 %s  本机绘制 %s FPS" % ((backend,) + rates.text()))
                actual = "%d×%d" % (frame.shape[1], frame.shape[0])
                scaled = capture_mode != "analysis" and max(frame.shape[:2]) < max(map(int, size.split("x")))
                status = "#%s  %s  目标 %s\n%s实际帧 %s" % (
                    actual_id, source, target_label, "缩放后" if scaled else "", actual)
                status += "  ·  本帧 %d 个  累计 %d 个" % (len(dets), total)
                tip = options.tip
                if rates.slow_windows >= 2:
                    tip = "采集持续偏低，可降低目标帧率或分辨率"
                if notice or tip:
                    status += "\n" + (notice or tip)
                detail.setText(status)

            if now - last_report >= 5.0:
                print("[demo] capture=%s infer=%s display=%s" % rates.text(),
                      "frames=%d total=%d cam=%s mode=%s source=%s target=%s frame=%dx%d" % (
                          frames, total, actual_id, capture_mode, size, target, frame.shape[1], frame.shape[0]))
                last_report = now

            draw(frame, dets, model.names, rates.text(), show_names.isChecked(), backend)
            view.show(frame)
    finally:
        close_camera()


if __name__ == "__main__":
    main()
