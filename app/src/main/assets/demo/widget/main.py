"""控件总览 demo：PyQt 风格布局 + 控件 + 信号。

演示：
    - 布局：VBoxLayout / HBoxLayout / GridLayout / FormLayout / StackedLayout
    - 容器：GroupBox / ScrollArea / TabWidget / StackedWidget / Splitter
    - 控件：Label / PushButton / CheckBox / RadioButton / Switch / ComboBox /
            Slider / SpinBox / DoubleSpinBox / Dial / LCDNumber / LineEdit /
            TextEdit / TextBrowser / ProgressBar / ListWidget / TableWidget /
            Gauge / Sparkline / Plot / ImageWidget / Joystick（两个并排）
    - 信号：clicked.connect / valueChanged.connect / toggled.connect ...
"""

from collections import deque
import math

import ansylab
import cv2
import numpy as np


def make_image(w=280, h=120):
    img = np.zeros((h, w, 3), dtype=np.uint8)
    for y in range(h):
        img[y, :] = (int(255 * y / h), 70, int(255 * (h - y) / h))
    cv2.putText(img, "IMG", (100, 72), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255, 255, 255), 3)
    return img


def main():
    # 全局状态和事件记录
    status = ansylab.Label("就绪")
    log = ansylab.TextBrowser("", max_height=72)

    recent = deque(maxlen=100)

    def add_log(text):
        recent.append(text)
        log.setPlainText("\n".join(recent))
        print("[widget demo]", text)

    # ======================= 页 1：布局 =======================
    layout_page = ansylab.VBoxLayout()

    form_box = ansylab.GroupBox("表单")
    form = ansylab.FormLayout(form_box)
    line = ansylab.LineEdit("hello", placeholder="单行输入")
    text_in = ansylab.TextEdit("", max_height=64, placeholder="多行输入")
    form.addRow("单行输入", line)
    form.addRow("多行输入", text_in)
    layout_page.addWidget(form_box)

    grid_box = ansylab.GroupBox("网格")
    grid = ansylab.GridLayout(grid_box)
    spin = ansylab.SpinBox(minimum=0, maximum=100, value=30)
    dspin = ansylab.DoubleSpinBox(minimum=0.0, maximum=10.0, value=1.5, step=0.1, decimals=2)
    lcd = ansylab.LCDNumber(4)
    grid.addWidget(ansylab.Label("整数"), 0, 0)
    grid.addWidget(spin, 0, 1)
    grid.addWidget(ansylab.Label("小数"), 1, 0)
    grid.addWidget(dspin, 1, 1)
    grid.addWidget(ansylab.Label("数码管"), 2, 0)
    grid.addWidget(lcd, 2, 1)
    grid.setColumnStretch(1, 1)
    layout_page.addWidget(grid_box)

    row_box = ansylab.GroupBox("操作")
    row = ansylab.HBoxLayout(row_box)
    reset_btn = ansylab.PushButton("重置")
    echo_btn = ansylab.PushButton("记录状态")
    row.addWidget(reset_btn, 1)
    row.addWidget(echo_btn, 1)
    layout_page.addWidget(row_box)

    scroll_box = ansylab.GroupBox("滚动区域")
    scroll_layout = ansylab.VBoxLayout(scroll_box)
    scroll = ansylab.ScrollArea(height=110)
    scroll_inner = ansylab.VBoxLayout(scroll)
    checks = []
    for i in range(6):
        cb = ansylab.CheckBox("复选项 %d" % (i + 1), checked=(i % 2 == 0))
        checks.append(cb)
        scroll_inner.addWidget(cb)
    scroll_layout.addWidget(scroll)
    layout_page.addWidget(scroll_box)

    # ======================= 页 2：选择 =======================
    choice_page = ansylab.VBoxLayout()

    combo = ansylab.ComboBox(items=["下拉 1", "下拉 2", "下拉 3"], index=1)
    switch = ansylab.Switch("滑动开关 Switch", False)
    choice_page.addWidget(combo)
    choice_page.addWidget(switch)

    radio_group = ansylab.GroupBox("RadioButton（同一容器内自动互斥）")
    radio_col = ansylab.VBoxLayout(radio_group)
    radios = [ansylab.RadioButton(name) for name in ("选项 A", "选项 B", "选项 C")]
    radios[1].setChecked(True)
    for r in radios:
        radio_col.addWidget(r)
    choice_page.addWidget(radio_group)

    list_box = ansylab.GroupBox("ListWidget 列表")
    list_col = ansylab.VBoxLayout(list_box)
    listw = ansylab.ListWidget(max_height=140)
    listw.addItems(["条目 1", "条目 2", "条目 3", "条目 4"])
    listw.setCurrentRow(0)
    list_col.addWidget(listw)
    choice_page.addWidget(list_box)

    table_box = ansylab.GroupBox("TableWidget 表格")
    table_col = ansylab.VBoxLayout(table_box)
    table = ansylab.TableWidget(3, 3)
    table.setHorizontalHeaderLabels(["通道", "值", "单位"])
    data = [("X", "1.25", "m/s²"), ("Y", "-0.50", "m/s²"), ("Z", "9.81", "m/s²")]
    for r, row_data in enumerate(data):
        for c, val in enumerate(row_data):
            table.setItem(r, c, val)
    table_col.addWidget(table)
    choice_page.addWidget(table_box)

    # ======================= 页 3：数值与图表 =======================
    value_page = ansylab.VBoxLayout()

    slider = ansylab.Slider(ansylab.Horizontal, minimum=0, maximum=100, value=30, step=1)
    value_page.addWidget(slider)

    dial_row = ansylab.HBoxLayout()
    dial_box = ansylab.GroupBox("Dial 旋钮")
    dial_col = ansylab.VBoxLayout(dial_box)
    dial = ansylab.Dial(minimum=0, maximum=100, value=20, step=1)
    dial_col.addWidget(dial)
    dial_row.addWidget(dial_box, 1)

    prog_box = ansylab.GroupBox("ProgressBar 进度条")
    prog_col = ansylab.VBoxLayout(prog_box)
    prog = ansylab.ProgressBar(minimum=0, maximum=100, value=0)
    prog_ind = ansylab.ProgressBar(value=0)
    prog_ind.setIndeterminate(True)
    prog_col.addWidget(prog)
    prog_col.addWidget(prog_ind)
    dial_row.addWidget(prog_box, 1)
    value_page.addLayout(dial_row)

    plot = ansylab.Plot(points=150, channels=2, title="Plot 正弦 / 余弦", parent=None)
    value_page.addWidget(plot, 1)

    img = ansylab.ImageWidget(height=120, title="ImageWidget 静态图片")
    img.setImage(make_image())
    value_page.addWidget(img)

    # ======================= 页 4：摇杆 =======================
    stick_page = ansylab.VBoxLayout()
    stick = ansylab.Joystick(label="Joystick 单摇杆")
    stick_page.addWidget(stick)
    # 双摇杆不再单独做控件：两个 Joystick 放进一个 HBoxLayout 即可
    dual_row = ansylab.HBoxLayout()
    stick_left = ansylab.Joystick(label="左摇杆")
    stick_right = ansylab.Joystick(label="右摇杆")
    dual_row.addWidget(stick_left, 1)
    dual_row.addWidget(stick_right, 1)
    stick_page.addLayout(dual_row)

    # 仪表与声音共用同一频率。只在用户按下试听时播放短提示音。
    meters = ansylab.VBoxLayout(spacing=10)
    frequency = ansylab.Gauge("提示音频率", 200, 1600, 880, "Hz", 0, parent=meters)
    tone = ansylab.Slider(ansylab.Horizontal, minimum=200, maximum=1600, value=880, step=10)
    meters.addWidget(tone)
    history = ansylab.Sparkline("最近 60 次调节", 200, 1600, 880, "Hz", 0, parent=meters)
    audition = ansylab.PushButton("试听 150 毫秒", parent=meters)
    speaker = None

    def play_tone():
        nonlocal speaker
        try:
            if speaker is None:
                speaker = ansylab.Speaker(volume=0.3)
            speaker.beep(tone.value(), 150)
            add_log("提示音 %.0f Hz" % tone.value())
        except Exception as exc:
            add_log("无法播放提示音 %s" % exc)

    tone.valueChanged.connect(frequency.setValue)
    tone.valueChanged.connect(history.setValue)
    audition.clicked.connect(play_tone)

    # ======================= 组装页面 =======================
    tabs = ansylab.TabWidget()
    tabs.addTab(meters, "仪表")
    tabs.addTab(layout_page, "布局")
    tabs.addTab(choice_page, "选择")
    tabs.addTab(value_page, "图表")
    tabs.addTab(stick_page, "摇杆")

    page = ansylab.VBoxLayout()
    page.addWidget(tabs)
    page.addWidget(status)
    page.addWidget(ansylab.Header("事件日志"))
    page.addWidget(log)
    ansylab.root.addLayout(page)

    # ======================= 信号（槽函数） =======================
    def on_reset():
        slider.setValue(30)
        dial.setValue(20)
        add_log("重置：滑块=30，旋钮=20")

    def on_slider(v):
        lcd.display(v)

    reset_btn.clicked.connect(on_reset)
    slider.valueChanged.connect(on_slider)
    on_slider(slider.value())
    combo.currentIndexChanged.connect(lambda i: add_log("下拉选中 #%d：%s" % (i, combo.currentText())))
    switch.toggled.connect(lambda on: add_log("滑动开关：%s" % ("开" if on else "关")))
    listw.currentRowChanged.connect(lambda row: add_log("列表选中第 %d 行：%s" % (row, listw.currentItem())))
    line.returnPressed.connect(lambda: add_log("单行输入：%s" % line.text()))
    text_in.editingFinished.connect(lambda: add_log("多行输入：%s" % text_in.toPlainText()))
    for r in radios:
        r.toggled.connect(lambda on, rb=r: on and add_log("单选：%s" % rb.text()))
    echo_btn.clicked.connect(lambda: add_log(
        "滑块=%.0f 旋钮=%.0f 整数=%s 浮点=%.2f 摇杆=%+.2f,%+.2f"
        % (slider.value(), dial.value(), spin.value(), dspin.value(), stick.x(), stick.y())))

    # ======================= 主循环（定时刷新） =======================
    progress = 0.0
    t = 0.0
    while ansylab.running():
        progress = (progress + 1.5) % 100
        prog.setValue(progress)
        plot.push(math.sin(t * 2.0), math.cos(t * 2.0))
        index = tabs.currentIndex()
        if index == 0:
            status.setText("拖动滑块调节频率，点击试听。")
        elif index == 4:
            status.setText("摇杆 X %+.2f  Y %+.2f" % (stick.x(), stick.y()))
        else:
            status.setText("滑块 %.0f · 旋钮 %.0f · 进度 %.0f%%"
                           % (slider.value(), dial.value(), progress))
        t += 0.05
        ansylab.sleep(0.05)


if __name__ == "__main__":
    main()
