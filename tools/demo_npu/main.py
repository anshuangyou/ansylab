"""NPU 兼容性诊断程序（不随 APK 预装，按需安装）。

固定区：结论行 + 报告框（可滚动）
折叠区：YOLO 实跑 / 保存报告

换手机、换芯片、或者 YOLO 突然变成 CPU 在跑的时候，装上这个程序点一次
「一键完整诊断」，把结果截图或保存下来的 npu_report.txt 发出去即可。

安装方式：
  1. 把 `demo_npu` 目录压成 zip（zip 内的目录名就是程序名，这里叫 npu），
     主页「+」→ 导入程序，选中这个 zip；
  2. 或者把整个目录放进数据根目录的 `apps/npu/`（需要 root 或调试包）。

依赖：需要一个 .onnx 模型来做实跑测试。优先用隔壁 `apps/yolo/yolov8n.onnx`，
没有的话自动在 `apps/` 下找第一个 `.onnx`。
"""

import os
import time

import numpy as np

import ansylab

HERE = os.path.dirname(os.path.abspath(__file__))
FRAMES = 10


def find_model():
    """找一个能用来实跑的 onnx：优先隔壁 yolo demo 自带的那份。"""
    cand = os.path.abspath(os.path.join(HERE, "..", "yolo", "yolov8n.onnx"))
    if os.path.exists(cand):
        return cand
    root = ansylab.data_root()
    for base, _dirs, files in os.walk(root):
        for name in sorted(files):
            if name.lower().endswith(".onnx"):
                return os.path.join(base, name)
    return ""


def main():
    status = ansylab.label("正在体检 ...", region="main")
    # 主按钮放在固定区：这个 demo 的目的就是「点一下、把结果发出去」，
    # 藏在折叠区里会让人找不到
    diag_btn = ansylab.button("一键完整诊断（约 40 秒）", region="main")
    report_box = ansylab.text_output("", max_height=240, region="main")

    yolo_btn = ansylab.button("YOLO 实跑 %d 帧" % FRAMES)
    save_btn = ansylab.button("保存报告到文件")
    hint = ansylab.label("", region="panel")

    chunks = []

    def add(title, text):
        """追加一段报告：界面、日志同时更新（日志会镜像到外部文件）。"""
        chunks.append("===== %s =====\n%s" % (title, str(text).rstrip()))
        report_box.set("\n\n".join(chunks))
        print("[npu] ===== %s =====" % title)
        for line in str(text).rstrip().splitlines():
            print("[npu] %s" % line)

    def add_line(text):
        chunks.append(str(text))
        report_box.set("\n\n".join(chunks))
        print("[npu] %s" % text)

    # ---- 开场：不建会话的快速体检，200 ms 内出结果 ----------------------
    try:
        add("快速体检", ansylab.npu_quick())
        status.set("体检完成，点下面按钮做完整诊断")
    except Exception as e:
        add("快速体检失败", repr(e))
        status.set("体检失败，看报告")

    model_path = find_model()

    while ansylab.running():
        if diag_btn.clicked:
            if not model_path:
                status.set("没找到 onnx 模型，完整诊断无法进行")
                add_line("没找到 onnx 模型：完整诊断需要建一次推理会话。"
                         "请先导入一个带 .onnx 的程序，或保留自带的 yolo 示例。")
            else:
                status.set("正在逐条尝试 QNN 配置，约 40 秒 ...")
                t0 = time.time()
                try:
                    text = ansylab.npu_diag(model_path)      # 阻塞约 40 秒
                    elapsed = time.time() - t0
                    add("完整诊断（%.0f 秒）" % elapsed, text)
                    status.set("完整诊断完成 · 用时 %.0f 秒" % elapsed)
                except Exception as e:
                    add("完整诊断失败", repr(e))
                    status.set("诊断失败，看报告")
            # 期间如果又点了别的按钮，先丢掉，避免排队跑第二次
            for b in (diag_btn, yolo_btn, save_btn):
                _ = b.clicked

        elif yolo_btn.clicked:
            if not model_path:
                status.set("没找到 onnx 模型，先导入一个程序")
                add_line("没找到 onnx 模型：请先导入一个带 .onnx 的程序，或保留自带的 yolo 示例")
            else:
                status.set("正在实跑 YOLO ...")
                t0 = time.time()
                info, ms, err = "", 0.0, ""
                try:
                    model = ansylab.YOLO(model_path, conf=0.25)
                    info = model.info
                    img = np.full((480, 640, 3), 114, dtype=np.uint8)
                    model.detect(img)                       # 预热，不算进平均
                    t1 = time.time()
                    for _ in range(FRAMES):
                        model.detect(img)
                    ms = (time.time() - t1) * 1000.0 / FRAMES
                    model.close()
                except Exception as e:
                    err = repr(e)

                if err:
                    status.set("实跑失败，看报告")
                    add("YOLO 实跑", "模型：%s\n失败：%s" % (model_path, err))
                else:
                    head = "NPU 已启用" if "ep=QNN" in info else "已回退 CPU"
                    status.set("%s · %.1f ms/帧" % (head, ms))
                    add("YOLO 实跑", "模型：%s\n会话：%s\n平均：%.1f ms/帧（%.0f fps，%d 帧空图）"
                        % (model_path, info, ms, 1000.0 / ms if ms > 0 else 0, FRAMES))
                for b in (diag_btn, yolo_btn, save_btn):
                    _ = b.clicked

        elif save_btn.clicked:
            path = ansylab.save_text("npu_report.txt", "\n\n".join(chunks))
            if path:
                hint.set("已保存：" + path)
                status.set("报告已保存")
                print("[npu] 报告已保存到 %s" % path)
            else:
                hint.set("保存失败，可以直接截图这一页")
                status.set("保存失败")

        time.sleep(0.1)


if __name__ == "__main__":
    main()
