"""串口助手。

界面：顶部状态行 + 三个标签页（接收：文本 / HEX；发送：发送框与自定义指令；参数：串口参数与显示选项）
"""

import codecs
from collections import deque
from contextlib import ExitStack
import json
import math
import os
import time

import ansylab

BAUDS = ["1200", "2400", "4800", "9600", "19200", "38400",
         "57600", "115200", "230400", "460800", "921600"]
DATA_BITS = ["8", "7", "6", "5"]
STOP_BITS = ["1", "1.5", "2"]
PARITIES = ["无", "奇", "偶", "标记", "空格"]
FLOWS = ["无", "RTS/CTS", "DSR/DTR", "XON/XOFF"]
ENDINGS = ["无", "\\n", "\\r", "\\r\\n"]

MAX_CMDS = 8          # 固定区里最多放几条自定义指令


# 在 921600、8N1 下，100 ms 可到达 9216 字节。读取与写盘不等界面刷新。
READ_CHUNK = 16 * 1024
MAX_READS = 4
PREVIEW_INTERVAL = 0.1
PREVIEW_CHARS = 8192


def hexdump(data):
    return data.hex(" ").upper()


def preview(lines):
    """只向手机和网页发送近期内容，完整原始字节走接收自动保存。"""
    remaining = PREVIEW_CHARS
    tail = []
    for line in reversed(lines):
        tail.append(line[-remaining:])
        remaining -= len(line) + 1
        if remaining <= 0:
            break
    return "\n".join(reversed(tail))


def app_dir():
    return os.path.dirname(os.path.abspath(__file__))


def cmd_file():
    return os.path.join(app_dir(), "commands.json")


def settings_file():
    return os.path.join(app_dir(), "settings.json")


def load_settings():
    """读上次用的串口参数；读不到就用空字典（走默认值）。"""
    try:
        with open(settings_file(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_settings(data):
    try:
        with open(settings_file(), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
    except Exception as e:
        ansylab.log("保存设置失败: %r" % e)


def pick_index(labels, value, default=0):
    """在选项列表里找 value 的下标，找不到用 default。"""
    try:
        return labels.index(str(value))
    except (ValueError, TypeError):
        return default


def saved_interval(settings):
    """无效或超出范围的历史间隔按自动发送关闭处理。"""
    try:
        ms = float(settings.get("auto_ms", 0))
    except (TypeError, ValueError, OverflowError):
        return 0
    return ms if 0 <= ms <= 3000 else 0


def load_commands():
    try:
        with open(cmd_file(), encoding="utf-8") as f:
            data = json.load(f)
        return [str(x) for x in data][:MAX_CMDS]
    except Exception:
        return []


def save_commands(cmds):
    try:
        with open(cmd_file(), "w", encoding="utf-8") as f:
            json.dump(cmds, f, ensure_ascii=False, indent=1)
    except Exception as e:
        ansylab.log("保存指令失败: %r" % e)


def main():
    with ExitStack() as cleanup:
        run(cleanup)


def run(cleanup):
    # 后登记的串口关闭回调先执行，让停止时的缓冲尾包也能写入日志。
    log_files = cleanup.enter_context(ExitStack())
    # ---------------- 控件 ----------------
    status = ansylab.Label("正在扫描串口 ...")

    hdr_text = ansylab.Header("文本")
    rx_text = ansylab.TextBrowser("", max_height=120)

    hdr_hex = ansylab.Header("HEX")
    rx_hex = ansylab.TextBrowser("", max_height=90)

    # 折线图（默认关闭，开关在「参数」页）
    plot = ansylab.Plot(points=2000, channels=5, window=30.0, title="接收数据")
    plot.hide()

    send_box = ansylab.TextEdit("", max_height=64, placeholder="发送内容（点确定或回车）")

    # ---- 自定义指令 ----
    cmd_empty = ansylab.Label("（还没有指令，在下方输入后点确定添加）")
    cmd_btns = [ansylab.PushButton("指令%d" % (i + 1)) for i in range(MAX_CMDS)]
    for b in cmd_btns:
        b.hide()

    # ---------------- 串口参数 ----------------
    st = load_settings()            # 上次的参数

    ports = ansylab.Serial.list()
    port_labels = [p.get("name", "?") for p in ports] or ["（没有找到设备）"]

    # 按上次用的端口名字找下标（换了设备就退回第一个）
    port_idx = 0
    want_port = str(st.get("port", ""))
    for i, lb in enumerate(port_labels):
        if lb == want_port:
            port_idx = i
            break

    port_sw = ansylab.Switch("串口开关", False)
    port_box = ansylab.ComboBox(items=port_labels, index=port_idx)
    baud_box = ansylab.ComboBox(
        items=BAUDS, index=pick_index(BAUDS, st.get("baud", "115200"), BAUDS.index("115200")))
    data_box = ansylab.ComboBox(
        items=DATA_BITS, index=pick_index(DATA_BITS, st.get("data_bits", "8")))
    stop_box = ansylab.ComboBox(
        items=STOP_BITS, index=pick_index(STOP_BITS, st.get("stop_bits", "1")))
    parity_box = ansylab.ComboBox(
        items=PARITIES, index=pick_index(PARITIES, st.get("parity", "无")))
    flow_box = ansylab.ComboBox(
        items=FLOWS, index=pick_index(FLOWS, st.get("flow", "无")))
    ending_box = ansylab.ComboBox(
        items=ENDINGS, index=pick_index(ENDINGS, st.get("ending", "\\n"), 1))
    hex_send = ansylab.Switch("HEX 发送", bool(st.get("hex_send", False)))
    stamp = ansylab.Switch("时间戳", bool(st.get("timestamp", True)))
    auto_ms = ansylab.Slider(ansylab.Horizontal, minimum=0, maximum=3000, step=100,
                             value=saved_interval(st))
    dtr_sw = ansylab.Switch("DTR", False)
    rts_sw = ansylab.Switch("RTS", False)

    plot_sw = ansylab.Switch('启用折线图("%f,%f,...\\n")', bool(st.get("plot", False)))
    show_rx_sw = ansylab.Switch("显示接收", bool(st.get("show_rx", True)))
    plot_clear_btn = ansylab.PushButton("清空曲线")

    cmd_input = ansylab.LineEdit("", placeholder="新指令")
    edit_sw = ansylab.Switch("编辑模式（点指令=删除）", False)

    seq_input = ansylab.TextEdit(
        "", max_height=90, placeholder="每行一条，按顺序发（可写 200:AT 表示等 200ms 再发 AT）")
    seq_gap = ansylab.Slider(ansylab.Horizontal, minimum=0, maximum=5000, step=100, value=300)
    seq_btn = ansylab.PushButton("发送序列")

    clear_btn = ansylab.PushButton("清空接收")
    export_btn = ansylab.PushButton("导出日志到文件")
    autosave_sw = ansylab.Switch("接收自动保存到文件", False)

    # ---------------- 布局 ----------------
    page = ansylab.VBoxLayout()
    page.addWidget(status)

    tabs = ansylab.TabWidget()

    # 接收页
    recv = ansylab.VBoxLayout()
    recv.addWidget(hdr_text)
    recv.addWidget(rx_text, 1)
    recv.addWidget(hdr_hex)
    recv.addWidget(rx_hex, 1)
    recv.addWidget(plot, 1)
    tabs.addTab(recv, "接收")

    # 发送页
    send_tab = ansylab.VBoxLayout()
    send_tab.addWidget(send_box)
    send_tab.addWidget(ansylab.Header("自定义指令"))
    send_tab.addWidget(cmd_empty)
    cmd_grid = ansylab.GridLayout()
    for i, b in enumerate(cmd_btns):
        cmd_grid.addWidget(b, i // 2, i % 2)
    send_tab.addLayout(cmd_grid)
    cmd_row = ansylab.HBoxLayout()
    cmd_row.addWidget(cmd_input, 1)
    cmd_row.addWidget(edit_sw)
    send_tab.addLayout(cmd_row)
    tabs.addTab(send_tab, "发送")

    # 参数页
    params_tab = ansylab.VBoxLayout()
    port_group = ansylab.GroupBox("串口参数")
    port_form = ansylab.FormLayout(port_group)
    port_form.addRow(port_sw)
    port_form.addRow("串口", port_box)
    port_form.addRow("波特率", baud_box)
    port_form.addRow("数据位", data_box)
    port_form.addRow("停止位", stop_box)
    port_form.addRow("校验位", parity_box)
    port_form.addRow("流控", flow_box)
    port_form.addRow("发送行尾", ending_box)
    port_form.addRow(hex_send)
    port_form.addRow(stamp)
    port_form.addRow("自动发送间隔 (ms，0=关)", auto_ms)
    port_form.addRow(dtr_sw)
    port_form.addRow(rts_sw)
    params_tab.addWidget(port_group)

    view_group = ansylab.GroupBox("显示与折线图")
    view_form = ansylab.FormLayout(view_group)
    view_form.addRow(plot_sw)
    view_form.addRow(show_rx_sw)
    view_form.addRow(plot_clear_btn)
    params_tab.addWidget(view_group)

    seq_group = ansylab.GroupBox("命令序列")
    seq_form = ansylab.FormLayout(seq_group)
    seq_form.addRow(seq_input)
    seq_form.addRow("序列间隔 (ms)", seq_gap)
    seq_form.addRow(seq_btn)
    params_tab.addWidget(seq_group)

    log_group = ansylab.GroupBox("日志")
    log_form = ansylab.FormLayout(log_group)
    log_form.addRow(clear_btn)
    log_form.addRow(export_btn)
    log_form.addRow(autosave_sw)
    params_tab.addWidget(log_group)
    tabs.addTab(params_tab, "参数")

    page.addWidget(tabs, 1)
    ansylab.root.addLayout(page)

    # ---------------- 状态 ----------------
    serial = None
    last_cfg = None
    rx_total = 0
    tx_total = 0
    auto_last = 0.0
    dtr_last = False
    rts_last = False
    last_status = None
    rx_lines = deque(maxlen=300)
    rx_hex_lines = deque(maxlen=300)
    preview_dirty = False
    next_preview = 0.0
    displayed_rx = 0
    dropped = 0
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    last_saved = None               # 上次写盘的设置快照
    last_save_time = 0.0

    cmds = load_commands()          # 当前指令（与按钮槽位按顺序对应）
    shown = 0                       # 有几个槽位正在用
    plot_on = False                 # 折线图是否启用
    show_rx = True                  # 是否把收到的数据写进接收区（关掉只留系统/发送）
    seq_queue = []                  # [(delay_ms, text)]
    seq_at = 0.0                    # 下一条的发送时刻
    autosave_path = ""
    autosave_fp = None
    line_buf = ""                   # 接收文本的行缓冲（按 \n 切分后解析）

    def set_status(text):
        nonlocal last_status
        if text == last_status:
            return
        last_status = text
        status.setText(text)

    def ts():
        return ("[%s] " % time.strftime("%H:%M:%S")) if stamp.isChecked() else ""

    def append_rx_text(line):
        nonlocal preview_dirty
        rx_lines.append(ts() + line)
        preview_dirty = True

    def append_rx_hex(line):
        nonlocal preview_dirty
        rx_hex_lines.append(ts() + line)
        preview_dirty = True

    def refresh_status(note=""):
        state = "已连接" if (serial is not None and serial.is_open) else "未连接"
        set_status("%s %s@%s  收 %d / 发 %d 字节%s%s" % (
            state, port_box.currentText(), baud_box.currentText(), rx_total, tx_total,
            ("  缓冲丢失 %d 字节" % dropped) if dropped else "",
            ("  " + note) if note else ""))

    def cfg():
        # 同型号设备名称可能相同，实际打开串口用的是下标。
        return (port_box.currentIndex(), baud_box.currentText(), data_box.currentText(), stop_box.currentText(),
                parity_box.currentText(), flow_box.currentText())

    def render_cmds():
        """把 cmds 映射到按钮槽位上，多余的隐藏。"""
        nonlocal shown
        if cmds:
            cmd_empty.hide()
        else:
            cmd_empty.show()
        for i, b in enumerate(cmd_btns):
            if i < len(cmds):
                b.setText(cmds[i])
                b.show()
            else:
                b.hide()
        shown = len(cmds)

    def add_cmd(text):
        text = text.strip()
        if not text:
            append_rx_text("[系统] 指令为空")
            return
        if text in cmds:
            append_rx_text("[系统] 指令已存在")
            return
        if len(cmds) >= MAX_CMDS:
            append_rx_text("[系统] 最多 %d 条，先删一条" % MAX_CMDS)
            return
        cmds.append(text)
        save_commands(cmds)
        render_cmds()
        append_rx_text("[系统] 已添加指令：%s" % text)

    def del_cmd(index):
        if 0 <= index < len(cmds):
            text = cmds.pop(index)
            save_commands(cmds)
            render_cmds()
            append_rx_text("[系统] 已删除指令：%s" % text)

    def feed_plot(chunk):
        """把收到的字节拼成行，遇到逗号分隔的数字就推一个点。

        支持 printf("%f,%f,%f\n", a, b, c) 这种格式；
        数字个数决定画几条线（最多 5 条）。
        """
        nonlocal line_buf
        if not plot_on:
            return
        lines = (line_buf + chunk.replace("\r", "")).split("\n")
        # 二进制流可能长期无换行。给超长片段加无效标记，直到下一行再解析。
        line_buf = lines.pop()
        if len(line_buf) > 4096:
            line_buf = "!"
        for row in lines:
            line = row.strip()
            if not line or "," not in line:
                continue
            parts = [p.strip() for p in line.split(",")]
            if not 1 <= len(parts) <= 5:
                continue
            vals = []
            ok = True
            for p in parts:
                try:
                    vals.append(float(p))
                except ValueError:
                    ok = False
                    break
            # 图表在 Android 上以 FloatArray 存储，忽略传感器异常行。
            if ok and all(math.isfinite(v) and abs(v) <= 3.4028234663852886e38 for v in vals):
                plot.push(*vals)

    def autosave_write(text):
        nonlocal autosave_path, autosave_fp
        if not autosave_sw.isChecked() and autosave_fp is None:
            return
        try:
            if autosave_fp is None:
                d = os.path.join(os.path.dirname(os.path.dirname(app_dir())), "logs")
                os.makedirs(d, exist_ok=True)
                autosave_path = os.path.join(
                    d, "serial_rx_%s.log" % time.strftime("%Y%m%d_%H%M%S"))
                autosave_fp = log_files.enter_context(open(autosave_path, "a", encoding="utf-8"))
            autosave_fp.write(text + "\n")
            autosave_fp.flush()
        except Exception as e:
            autosave_sw.setChecked(False)
            append_rx_text("[系统] 自动保存失败：%s" % e)
            ansylab.log("自动保存失败: %r" % e)
            close_log()

    def close_log():
        nonlocal autosave_fp
        autosave_fp = None
        try:
            log_files.close()
        except OSError as e:
            append_rx_text("[系统] 关闭日志失败：%s" % e)

    def parse_sequence(text):
        """每行一条；支持 `200:AT` 这种指定等待毫秒的写法。"""
        out = []
        for raw in text.splitlines():
            line = raw.strip()
            if not line:
                continue
            delay = int(seq_gap.value()) if out else 0
            cmd = line
            if ":" in line:
                head, _, tail = line.partition(":")
                if head.strip().isdigit() and tail.strip():
                    delay = int(head.strip())
                    cmd = tail.strip()
            out.append((delay, cmd))
        return out

    def report_drops(active):
        nonlocal dropped
        # 旧版接口可能没有统计项。只报告当前端口的缓冲覆盖量。
        stats = getattr(active, "stats", None)
        lost = stats().get("drop", dropped) if stats else dropped
        if lost > dropped:
            dropped = lost
            warning = "[系统] 接收缓冲累计丢失 %d 字节" % dropped
            append_rx_text(warning)
            if autosave_fp is not None:
                autosave_write(warning)
            refresh_status()

    def close_serial():
        nonlocal serial, last_cfg, line_buf, rx_total
        old, serial, last_cfg = serial, None, None
        decoder.reset()
        seq_queue.clear()  # 未发指令不能继承到下一个端口或下一次打开。
        line_buf = ""
        if old is not None:
            try:
                if autosave_fp is not None and hasattr(old, "close_and_drain"):
                    tail = old.close_and_drain()
                    if tail:
                        rx_total += len(tail)
                        autosave_write("[%s] %s" % (time.strftime("%H:%M:%S"), hexdump(tail)))
                else:
                    old.close()
                report_drops(old)
            except Exception as e:
                ansylab.log("关闭串口失败: %r" % e)

    def open_serial():
        nonlocal serial, last_cfg, rx_total, tx_total, dropped
        close_serial()
        requested = cfg()
        try:
            idx, baud_name, bits_name, stop_name, parity_name, flow_name = requested
            baud = int(baud_name or "115200")
            dbits = int(bits_name or "8")
            sbits = {"1": 1, "1.5": 3, "2": 2}.get(stop_name, 1)
            par = PARITIES.index(parity_name) if parity_name in PARITIES else 0
            flow = [0, 1, 2, 4][FLOWS.index(flow_name)] if flow_name in FLOWS else 0
            s = ansylab.Serial(baud=baud, index=idx, data_bits=dbits,
                               stop_bits=sbits, parity=par, flow=flow)
            err = s.open()
        except Exception as e:
            err = str(e) or repr(e)
        if err:
            port_sw.setChecked(False)
            append_rx_text("[系统] 打开失败：%s" % err)
            refresh_status("打开失败")
            return

        serial = s
        if not port_sw.isChecked() or cfg() != requested:  # 打开期间开关或参数可能再次变化。
            close_serial()
            refresh_status("已关闭")
            return
        try:
            s.set_dtr(True)
            s.set_rts(True)
            dtr_sw.setChecked(True)
            rts_sw.setChecked(True)
        except Exception:
            pass
        last_cfg = requested
        dropped = 0
        rx_total = 0
        tx_total = 0
        append_rx_text("[系统] 打开 %s @%d %d%s%d 流控=%s" % (
            port_box.currentText(), baud, dbits, ["N", "O", "E", "M", "S"][par],
            sbits, flow_box.currentText()))
        refresh_status()

    def do_send(text):
        nonlocal tx_total
        if not port_sw.isChecked() or serial is None or not serial.is_open or not text:
            return False
        if hex_send.isChecked():
            try:
                payload = bytes(int(x, 16) for x in text.replace(",", " ").split())
            except ValueError:
                append_rx_text("[系统] HEX 格式错误：%s" % text)
                return False
        else:
            payload = text.encode("utf-8") + \
                {"无": b"", "\\n": b"\n", "\\r": b"\r", "\\r\\n": b"\r\n"}[ending_box.currentText()]

        if cfg() != last_cfg or not port_sw.isChecked():
            return False
        n = serial.write(payload)
        if n != len(payload):
            append_rx_text("[系统] 发送失败")
            return False
        tx_total += n
        append_rx_hex("→ " + hexdump(payload))
        if not hex_send.isChecked():
            append_rx_text("→ " + text)
        refresh_status()
        return True

    def finish_capture():
        # 普通串口由运行时统一释放。自动保存必须在日志关闭前先取走尾包。
        if autosave_fp is not None:
            close_serial()

    cleanup.callback(finish_capture)
    render_cmds()

    if not ports:
        append_rx_text("[系统] 没有找到 USB 串口：检查 OTG 连线")
        refresh_status("没有设备")
    else:
        port_sw.setChecked(True)
        open_serial()

    while ansylab.running():
        # 关闭优先于参数变化。失败或断开后等待用户再次明确开启。
        if not port_sw.isChecked():
            if serial is not None:
                close_serial()
                append_rx_text("[系统] 串口已关闭")
                refresh_status("已关闭")
        elif serial is None:
            open_serial()
        elif not serial.is_open:
            close_serial()
            port_sw.setChecked(False)
            refresh_status("连接断开")
        elif cfg() != last_cfg:
            append_rx_text("[系统] 参数变化，重新打开")
            open_serial()

        # 指定的延时属于当前指令，默认间隔只在两条指令之间生效。
        if seq_btn.clicked:
            if serial is None:
                append_rx_text("[系统] 串口未打开")
            else:
                seq_queue = parse_sequence(seq_input.toPlainText())
                if seq_queue:
                    seq_at = time.monotonic() + seq_queue[0][0] / 1000.0
                    append_rx_text("[系统] 开始发送序列，共 %d 条" % len(seq_queue))
                else:
                    append_rx_text("[系统] 序列为空")

        if seq_queue and time.monotonic() >= seq_at:
            _, cmd = seq_queue.pop(0)
            if not do_send(cmd):
                seq_queue.clear()
            elif seq_queue:
                seq_at = time.monotonic() + seq_queue[0][0] / 1000.0

        # 接收自动保存：开关切换时开/关文件
        if bool(autosave_sw.isChecked()) and autosave_fp is None:
            autosave_write("[系统] 开始自动保存")
            if autosave_fp is not None:
                append_rx_text("[系统] 自动保存到 %s" % autosave_path)
        elif not bool(autosave_sw.isChecked()) and autosave_fp is not None:
            close_log()
            append_rx_text("[系统] 已停止自动保存")

        # 显示接收开关（只影响「接收到的数据」，系统和发送内容照常显示）
        show_rx = bool(show_rx_sw.isChecked())

        # 每秒检查一次设置有没有变，变了就写盘（别每帧都读一堆控件）
        now_s = time.monotonic()
        if now_s - last_save_time >= 1.0:
            last_save_time = now_s
            cur = {
                "port": str(port_box.currentText()),
                "baud": str(baud_box.currentText()),
                "data_bits": str(data_box.currentText()),
                "stop_bits": str(stop_box.currentText()),
                "parity": str(parity_box.currentText()),
                "flow": str(flow_box.currentText()),
                "ending": str(ending_box.currentText()),
                "hex_send": bool(hex_send.isChecked()),
                "timestamp": bool(stamp.isChecked()),
                "auto_ms": int(auto_ms.value()),
                "plot": bool(plot_sw.isChecked()),
                "show_rx": bool(show_rx_sw.isChecked()),
            }
            if cur != last_saved:
                last_saved = cur
                save_settings(cur)

        # 折线图开关
        if bool(plot_sw.isChecked()) != plot_on:
            plot_on = bool(plot_sw.isChecked())
            line_buf = ""
            if plot_on:
                plot.show()
                append_rx_text("[系统] 折线图已启用（等待 \"a,b,c\" 格式数据）")
            else:
                plot.hide()
                append_rx_text("[系统] 折线图已关闭")

        if plot_clear_btn.clicked:
            plot.clear()
            append_rx_text("[系统] 曲线已清空")

        if clear_btn.clicked:
            rx_lines.clear()
            rx_hex_lines.clear()
            decoder.reset()
            line_buf = ""
            rx_text.setText("")
            rx_hex.setText("")
            rx_total = 0
            tx_total = 0
            refresh_status("已清空")

        if export_btn.clicked:
            log_dir = os.path.join(os.path.dirname(os.path.dirname(app_dir())), "logs")
            try:
                os.makedirs(log_dir, exist_ok=True)
                # 同一秒内多次导出也保留之前的记录。
                name = "serial_" + time.strftime("%Y%m%d_%H%M%S")
                suffix = 0
                while True:
                    tail = "_%d" % suffix if suffix else ""
                    path = os.path.join(log_dir, name + tail + ".log")
                    try:
                        output = open(path, "x", encoding="utf-8")
                        break
                    except FileExistsError:
                        suffix += 1
                with output as fp:
                    fp.write("=== 文本 ===\n" + "\n".join(rx_lines))
                    fp.write("\n\n=== HEX ===\n" + "\n".join(rx_hex_lines))
                append_rx_text("[系统] 已导出：%s" % path)
            except Exception as e:
                append_rx_text("[系统] 导出失败：%r" % e)

        # 添加新指令
        if cmd_input.submitted:
            add_cmd(cmd_input.text())
            cmd_input.setText("")

        # 指令按钮
        for i, b in enumerate(cmd_btns):
            if i >= len(cmds):
                break
            if b.clicked:
                if bool(edit_sw.isChecked()):
                    del_cmd(i)
                else:
                    do_send(cmds[i])
                break

        if send_box.submitted:
            do_send(send_box.toPlainText().strip())
            send_box.setPlainText("")

        interval = int(auto_ms.value())
        if interval > 0 and serial is not None:
            if (time.monotonic() - auto_last) * 1000 >= interval:
                auto_last = time.monotonic()
                text = send_box.toPlainText().strip()
                if text:
                    do_send(text)

        if bool(dtr_sw.isChecked()) != dtr_last:
            dtr_last = bool(dtr_sw.isChecked())
            if serial is not None and serial.is_open:
                serial.set_dtr(dtr_last)
                append_rx_text("[系统] DTR %s" % ("开" if dtr_last else "关"))
        if bool(rts_sw.isChecked()) != rts_last:
            rts_last = bool(rts_sw.isChecked())
            if serial is not None and serial.is_open:
                serial.set_rts(rts_last)
                append_rx_text("[系统] RTS %s" % ("开" if rts_last else "关"))

        if serial is not None:
            # 每次尽量取完积压，同时限制单轮工作量，保证开关和命令仍能响应。
            for _ in range(MAX_READS):
                data = serial.read(READ_CHUNK)
                if not data:
                    break
                rx_total += len(data)
                if autosave_fp is not None or show_rx:
                    hex_data = hexdump(data)
                    if autosave_fp is not None:
                        autosave_write("[%s] %s" % (time.strftime("%H:%M:%S"), hex_data))
                    if show_rx:
                        append_rx_hex("← " + hex_data)
                text = decoder.decode(data)
                if show_rx:
                    prefix = ts()
                    rx_lines.extend(prefix + line for line in text.splitlines() if line)
                feed_plot(text)
                if len(data) < READ_CHUNK:
                    break

        now = time.monotonic()
        if now >= next_preview:
            next_preview = now + PREVIEW_INTERVAL
            if serial is not None:
                report_drops(serial)
            if displayed_rx != rx_total:
                displayed_rx = rx_total
                refresh_status()
            if preview_dirty:
                rx_text.setText(preview(rx_lines))
                rx_hex.setText(preview(rx_hex_lines))
                preview_dirty = False

        ansylab.sleep(0.02)


if __name__ == "__main__":
    main()
