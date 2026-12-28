"""YOLO 实时检测 demo（NPU），带摄像头选择与闪光灯控制。

程序结构：
    yolo_demo/
        icon.png
        main.py             入口脚本
        yolov8n.onnx        内置模型（可用自备 yolov8n_int8.onnx 覆盖）

固定区：画面 + 三项实测帧率 + 运行模式 + 摄像头下拉框 + 闪光灯开关
折叠区：分辨率和帧率、置信度滑块、显示类别名、重置统计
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
    """优先显示常见尺寸，同时保留镜头公布的其他高速分析尺寸。"""
    profiles = camera.get("analysisFps") or {}
    if not profiles:
        return list(STANDARD_SIZES)
    common = [size for size in STANDARD_SIZES if size in profiles]
    extra = [size for size, modes in profiles.items() if size not in common
             and (not common or any(high > 30 for low, high in modes))]
    return common + sorted(extra, key=lambda size: abs(int(size.split("x")[0]) - 640))


def camera_intervals(camera, size, mode):
    # 和 Camera2 保持一致，同一上限优先固定档，其次取下限最高的区间。
    ranges = {}
    for low, high in (camera.get(PROFILES[mode]) or {}).get(size, []):
        if 0 < low <= high:
            ranges[high] = max(low, ranges.get(high, 0))
    return ranges


def camera_rates(camera, size, mode="analysis"):
    """键是申请的上限，显示文字区分固定帧率和实际可变的 AE 区间。"""
    ranges = camera_intervals(camera, size, mode)
    rates = {high: str(high) if low == high else "%d–%d" % (low, high)
             for high, low in sorted(ranges.items())}
    if mode == "analysis":
        rates[0] = "系统默认"
    return rates


class CameraRequest(NamedTuple):
    camera_id: str
    size: str
    fps: int
    capture_mode: str = "analysis"

    def priority(self):
        # 手选优先列出 1080p 120，其次 720p 120。更高帧率只列在常用档之后。
        return (self.fps > 120, abs(120 - self.fps),
                self.size != "1920x1080", self.size != "1280x720", self.size, self.capture_mode)


def extra_rates(camera):
    """特殊会话自带取景尺寸，不受普通分析分辨率限制。"""
    requests = []
    for mode in ("high_speed", "preview"):
        for size in camera.get(PROFILES[mode]) or {}:
            ordinary = camera_intervals(camera, size, "analysis")
            for fps in camera_intervals(camera, size, mode):
                if fps > 30 and not (mode == "preview" and fps in ordinary):
                    requests.append(CameraRequest(str(camera["id"]), size, fps, mode))
    return {r: "%s %d · %s" % (MODE_NAMES[r.capture_mode], r.fps, r.size.replace("x", "×"))
            for r in sorted(requests, key=CameraRequest.priority)}


def fastest(camera):
    return max((high for key in PROFILES.values()
                for modes in (camera.get(key) or {}).values()
                for low, high in modes if 0 < low <= high), default=0)


class CameraOptions:
    def __init__(self, cameras, lens, size, rate):
        self.cameras, self.lens, self.size, self.rate = cameras, lens, size, rate
        self.lens_index = self.size_key = None
        self.limits = [fastest(camera) for camera in cameras]

    def select_rate(self, target):
        self.rate.set_items(list(self.rates.values()), self.requests.index(target))

    def hint(self, index, size):
        if self.extra:
            return "「相机帧率」可手选 %s，档位为申请目标" % next(iter(self.extra.values()))
        if self.limits[index] > 30:
            camera = self.cameras[index]
            if max(camera_rates(camera, size)) <= 30:
                best = next(s for s in camera_sizes(camera)
                            if self.limits[index] in camera_rates(camera, s))
                return "切换分辨率到 %s 可选 %d FPS" % (best, self.limits[index])
            return ""
        best = self.limits.index(max(self.limits))
        if self.limits[best] > 30:
            return "本镜头未提供高帧率，可切换到 #%s（最高目标 %d FPS）" % (
                self.cameras[best]["id"], self.limits[best])
        return "本镜头未提供高于 30 FPS 的档位"

    def slow_hint(self, request):
        preferred = CameraRequest(request.camera_id, "1920x1080", 120, "high_speed")
        if preferred in self.extra and request != preferred:
            return "采集持续偏低，可手选 %s 或普通档" % self.extra[preferred]
        return "采集持续偏低，可手选普通档"

    def read(self):
        index = self.lens.index
        camera = self.cameras[index]
        if index != self.lens_index:
            sizes = camera_sizes(camera)
            current = self.size.value
            self.size.set_items(sizes, sizes.index(current) if current in sizes else 0)
            self.extra = extra_rates(camera)
            self.lens_index = index
        size = self.size.value
        if (index, size) != self.size_key:
            self.size_key = (index, size)
            ordinary = camera_rates(camera, size)
            self.normal = {fps: CameraRequest(str(camera["id"]), size, fps) for fps in ordinary}
            self.rates = {self.normal[fps]: label for fps, label in ordinary.items()}
            self.rates.update(self.extra)
            self.requests = list(self.rates)
            self.tip = self.hint(index, size)
            # 初始化和切换镜头/尺寸时优先用该组合能申请的最高档。
            self.select_rate(self.normal[max(ordinary)])
        return self.requests[self.rate.index]

    def fallback(self, request):
        safe = max(fps for fps in self.normal if fps <= 30) if request.fps > 30 else 0
        return self.normal[safe]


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
        info.set("纯 NPU 测速不可用")
        detail.set("当前使用 CPU 或后端未就绪，请检查模型和运行日志。")
        return
    info.set("纯 NPU 测速 · 正在预热 5 帧")
    detail.set("全零输入 · 只计 QNN/HTP 会话推理时间")

    def progress(done, count):
        if mode.index != 1 or not ansylab.running():
            return False
        if done and done % 10 == 0:
            info.set("纯 NPU 测速 · %d / %d" % (done, count))
        return True

    try:
        result = model.benchmark_npu(frames=100, warmup=5, progress=progress)
    except Exception as error:
        info.set("纯 NPU 测速失败")
        detail.set(str(error))
        print("[demo] NPU benchmark error", error)
        return
    if result is not None:
        summary = "纯 NPU  %.1f FPS  ·  平均 %.2f ms" % (result["fps"], result["mean_ms"])
        stats = "100 次推理  ·  P50 %.2f ms  ·  P95 %.2f ms" % (result["p50_ms"], result["p95_ms"])
        info.set(summary)
        detail.set(stats + "\n仅计会话推理，未计相机、预后处理和显示。")
        print("[demo]", summary, stats)


def main():
    cams = ansylab.Camera.list()
    labels = [cam_label(c) for c in cams] or ["（没有找到相机）"]
    default_lens = next((i for i, c in enumerate(cams) if c.get("facing") == "back"), 0)

    model = ansylab.YOLO(MODEL, conf=0.25)
    session = model.info
    backend = "NPU" if "ep=QNN/HTP" in session else ("CPU" if "ep=CPU" in session else "YOLO")
    view = ansylab.display()

    # ---- 固定区 -----------------------------------------------------------
    info = ansylab.label("等待第一帧 ...", region="main")
    detail = ansylab.label("", region="main")
    mode = ansylab.combo_box("运行模式", ["实时检测", "纯 NPU 测速"], 0, region="main")
    again = ansylab.button("重试相机", region="main")
    again.visible = False
    cam_box = ansylab.combo_box("摄像头", labels, default_lens, region="main")
    torch_sw = ansylab.toggle("闪光灯", False, region="main")

    # ---- 折叠区 -----------------------------------------------------------
    res_box = ansylab.combo_box("分辨率", list(STANDARD_SIZES), 0)
    fps_box = ansylab.combo_box("相机帧率 (FPS)", ["系统默认"], 0)
    options = CameraOptions(cams, cam_box, res_box, fps_box)
    conf_slider = ansylab.slider("置信度阈值", 0.10, 0.90, 0.05, 0.25)
    # 类别下拉：按「模型里有哪些类」初始化，跑起来不重建控件
    names = ["（全部）"] + ["%d %s" % (i, n) for i, n in enumerate(model.names)]
    class_box = ansylab.combo_box("只看某个类别", names, 0)
    show_names = ansylab.toggle("显示类别名", True)
    reset_btn = ansylab.button("重置统计")
    live_widgets = (view, cam_box, torch_sw, res_box, fps_box, conf_slider,
                    class_box, show_names, reset_btn)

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
        torch_sw.value = False

    def open_camera(request):
        nonlocal cam
        w, h = map(int, request.size.split("x"))
        try:
            cam = ansylab.Camera(w, h, fps=request.fps, camera_id=request.camera_id,
                                 capture_mode=request.capture_mode)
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
        view.visible = False
        if can_fallback:
            safe = options.fallback(request)
            message = "%s 档%s，回退到 %s" % (options.rates[request], reason, options.rates[safe])
            pending_fallback = (safe, message)
            options.select_rate(safe)
            info.set(message)
            print("[demo]", message)
        else:
            info.set("相机%s，请检查镜头和相机权限" % reason)
            hint = notice or options.tip
            detail.set((hint + "\n" if hint else "") + "可换一个档位、重试相机或切换到纯 NPU 测速。")
            again.visible = True

    if not cams:
        view.visible = False
        info.set("没有可用相机，可切换至纯 NPU 测速。")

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
                    widget.visible = bool(cams) and not selected
                again.label = "重新测速" if selected else "重试相机"
                again.visible = selected
                if not selected and not cams:
                    info.set("没有可用相机，可切换至纯 NPU 测速。")
                    detail.set("")

            if in_benchmark:
                if again.clicked or changed:
                    again.enabled = False
                    try:
                        benchmark(model, mode, info, detail)
                    finally:
                        again.enabled = True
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
                again.visible = False
                active = request
                is_fallback = pending_fallback is not None and pending_fallback[0] == request
                notice = pending_fallback[1] if is_fallback else ""
                pending_fallback = None
                cid, size, target, capture_mode = request
                torch_sw.enabled = capture_mode == "analysis"
                res_box.label = "分辨率" if capture_mode == "analysis" else "普通分辨率"
                camera = cams[options.lens_index]
                bounds = camera_rates(camera, size, capture_mode)[target]
                source = "%s取景 %s" % (MODE_NAMES[capture_mode], size.replace("x", "×"))
                info.set("正在打开 #%s  %s  ·  目标 %s" % (cid, source, bounds))
                detail.set(notice or (options.tip if capture_mode == "analysis" else ""))
                if not open_camera(request):
                    camera_failed(request, "打开失败", target > 0 and not is_fallback)
                    continue
                view.visible = True
                actual_id = cam.current_id or cid
                if actual_id != cid:
                    notice = "镜头 #%s 不可用，已切到 #%s" % (cid, actual_id)
                rates = FrameRates(cam, target)
                last_report = time.monotonic()
                last_status = None
                timeouts = 0
                # 红外等慢镜头可能一秒才有一帧，分段等候以便切换模式。
                minimum = camera_intervals(camera, size, capture_mode).get(target, 1)
                timeout_limit = 4 if minimum <= 2 else 2
                continue

            if cam is None:
                ansylab.sleep(0.1)
                continue

            # ---- 闪光灯
            if capture_mode == "analysis" and bool(torch_sw.value) != torch_on:
                torch_on = bool(torch_sw.value)
                err = cam.set_torch(torch_on)
                if err:
                    notice = "闪光灯：" + str(err)
                    torch_sw.value = False
                    torch_on = False

            try:
                frame = cam.read_into(buf, timeout_ms=800)
            except Exception as error:
                print("[demo] camera read error", error)
                camera_failed(request, "读帧失败", target > 30)
                continue
            if frame is None:
                timeouts += 1
                info.set("读帧超时 · 正在等待相机")
                if timeouts >= timeout_limit:
                    camera_failed(request, "没有新帧", target > 30)
                continue
            timeouts = 0
            buf = frame
            frames += 1

            if reset_btn.clicked:
                total = 0
                rates = FrameRates(cam, target)

            dets = model.detect(frame, conf=conf_slider.value)
            now = time.monotonic()
            updated = rates.detected(cam, now)

            # 类别过滤：下拉选了某一类就只画那一类
            pick = class_box.index
            if pick > 0:
                dets = [d for d in dets if int(d[4]) == pick - 1]
            total += len(dets)

            if updated or last_status is None or now - last_status >= 0.25:
                last_status = now
                info.set("%s  实测采集 %s  推理 %s  本机绘制 %s FPS" % ((backend,) + rates.text()))
                actual = "%d×%d" % (frame.shape[1], frame.shape[0])
                if capture_mode == "analysis":
                    status = "#%s  %s  目标 %s" % (actual_id, actual, bounds)
                    tip = options.tip
                else:
                    scaled = max(frame.shape[:2]) < max(map(int, size.split("x")))
                    status = "#%s  %s  目标 %s FPS\n%s实际帧 %s" % (
                        actual_id, source, bounds, "缩放后" if scaled else "", actual)
                    tip = ""
                status += "  ·  本帧 %d 个  累计 %d 个" % (len(dets), total)
                if rates.slow_windows >= 2:
                    tip = options.slow_hint(request)
                if notice or tip:
                    status += "\n" + (notice or tip)
                detail.set(status)

            if now - last_report >= 5.0:
                print("[demo] capture=%s infer=%s display=%s" % rates.text(),
                      "frames=%d total=%d cam=%s mode=%s source=%s target=%s frame=%dx%d" % (
                          frames, total, actual_id, capture_mode, size, bounds, frame.shape[1], frame.shape[0]))
                last_report = now

            draw(frame, dets, model.names, rates.text(), show_names.value, backend)
            view.show(frame)
    finally:
        try:
            close_camera()
        finally:
            model.close()


if __name__ == "__main__":
    main()
