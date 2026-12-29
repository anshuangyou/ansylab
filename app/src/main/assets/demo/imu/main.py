"""IMU 姿态 demo：三轴加速度 / 角速度 / 欧拉角实时曲线。

界面（PyQt 风格布局）：
    顶部状态 + 三张曲线图（stretch 平分高度）
    分组框「采集控制」：采样率、采集开关、暂停/导出按钮、姿态读数
"""

import math
import os
import time

import ansylab

RATES = ["25", "50", "100", "200"]


def main():
    imu = ansylab.imu()
    if not ansylab.imu_available():
        ansylab.root.addWidget(ansylab.Label("本机没有可用的运动传感器"))
        return

    try:
        _collect(imu)
    finally:
        imu.close()


def _collect(imu):
    err = imu.enable("accel", "gyro", "game", rate_hz=50)
    if err:
        ansylab.root.addWidget(ansylab.Label("传感器打开失败：%s" % err))
        return

    # ---------------- 曲线区 ----------------
    # window：只显示最近 10 秒，滚动更直观；y_min/y_max：锁定量程，曲线不再忽大忽小
    status = ansylab.Label("采样中 ...")
    plot_acc = ansylab.Plot(points=2000, channels=3, y_min=-20, y_max=20,
                             window=10.0, title="加速度 (m/s²)")
    plot_gyro = ansylab.Plot(points=2000, channels=3, y_min=-10, y_max=10,
                              window=10.0, title="角速度 (rad/s)")
    plot_euler = ansylab.Plot(points=2000, channels=3, y_min=-180, y_max=180,
                               window=10.0, title="姿态角 (°)")

    # ---------------- 控制区 ----------------
    rate_box = ansylab.ComboBox(items=RATES, index=1)
    run_sw = ansylab.Switch("采集开关", True)
    zero_btn = ansylab.PushButton("暂停并清零曲线")
    export_btn = ansylab.PushButton("导出 CSV")
    info = ansylab.Label("")

    page = ansylab.VBoxLayout()
    page.addWidget(status)
    page.addWidget(plot_acc, 1)
    page.addWidget(plot_gyro, 1)
    page.addWidget(plot_euler, 1)

    box = ansylab.GroupBox("采集控制")
    form = ansylab.FormLayout(box)
    form.addRow("采样率 (Hz)", rate_box)
    form.addRow(run_sw)
    buttons = ansylab.HBoxLayout()
    buttons.addWidget(zero_btn)
    buttons.addWidget(export_btn)
    form.addRow(buttons)
    form.addRow(info)
    page.addWidget(box)
    ansylab.root.addLayout(page)

    def export_csv():
        """把三条曲线各存一份 CSV 到数据目录 captures/ 下。"""
        outs = []
        for name, p in (("accel", plot_acc), ("gyro", plot_gyro), ("euler", plot_euler)):
            try:
                outs.append(name + " → " + os.path.basename(p.export_csv()))
            except Exception as e:
                outs.append(name + " 失败：" + repr(e))
        set_info("已导出：" + "，".join(outs))

    running = True
    last_status = None
    last_info = None
    count = 0
    t0 = time.monotonic()

    def set_status(text):
        nonlocal last_status
        if text == last_status:
            return
        last_status = text
        status.setText(text)

    def set_info(text):
        nonlocal last_info
        if text == last_info:
            return
        last_info = text
        info.setText(text)

    # 等第一帧数据（传感器注册是异步的，刚 enable 时读不到值）
    last_sample = time.monotonic()
    prev_rate = rate_box.currentText()

    while ansylab.running():
        if rate_box.currentText() != prev_rate:
            prev_rate = rate_box.currentText()
            imu.disable()
            err = imu.enable("accel", "gyro", "game", rate_hz=int(prev_rate))
            if err:
                set_status("传感器重新打开失败：%s" % err)
                return
            t0 = last_sample = time.monotonic()
            count = 0

        if export_btn.clicked:
            export_csv()

        if zero_btn.clicked:
            running = False
            run_sw.setChecked(False)
            for plot in (plot_acc, plot_gyro, plot_euler):
                plot.clear()
            set_info("")
            set_status("已暂停，曲线已清零")

        if run_sw.isChecked() != running:
            running = run_sw.isChecked()
            set_status("采样中 ..." if running else "已暂停")
            if running:
                last_sample = time.monotonic()
                t0 = last_sample
                count = 0

        if not running:
            ansylab.sleep(0.1)
            continue

        snap = imu.sample()
        if snap is None:
            if time.monotonic() - last_sample >= 3.0:
                set_status("3 秒内未收到完整的加速度、角速度和姿态数据，已停止采集")
                return
            ansylab.sleep(0.02)
            continue
        last_sample = time.monotonic()
        (ax, ay, az), (gx, gy, gz), (yaw, pitch, roll) = snap

        plot_acc.push(ax, ay, az)
        plot_gyro.push(gx, gy, gz)
        plot_euler.push(yaw, pitch, roll)

        count += 1
        now = time.monotonic()
        if now - t0 >= 0.5:
            hz = count / (now - t0)
            count = 0
            t0 = now
            set_status("a=(%.2f, %.2f, %.2f) g=(%.2f, %.2f, %.2f) | 采样 %s Hz / 刷新 %.0f Hz" % (
                ax, ay, az, gx, gy, gz, prev_rate, hz))
            set_info("姿态：方位 %.1f°  俯仰 %.1f°  横滚 %.1f°" % (yaw, pitch, roll))

        # 按采样率决定轮询间隔（比采样周期再快一倍）
        ansylab.sleep(max(0.002, 0.5 / max(1.0, float(prev_rate))))


if __name__ == "__main__":
    main()