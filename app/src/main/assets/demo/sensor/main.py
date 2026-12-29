"""传感器示例。四个标签页共用采集控制，同时记录各可用通道。"""

import math
import os
import time

import ansylab

RATES = ["25", "50", "100", "200"]


class SensorPage:
    """曲线保留三轴原始读数，仪表和文字仅在查看本页时刷新。"""

    def __init__(self, tabs, title, unit, limit, gauge_title):
        self.title = title
        self.unit = unit
        self.angle = unit == "°"
        self.maximum = limit
        self.values = None
        self.has_data = False
        self.displayed = None
        self.message = ""
        self.readout = ansylab.Label()
        self.gauge = ansylab.Gauge(gauge_title, -limit if self.angle else 0, limit, unit=unit)
        self.gauge.hide()
        # window 显示最近 10 秒，固定 y 轴量程，便于对比不同时间的曲线。
        self.plot = ansylab.Plot(points=2000, channels=3, y_min=-limit, y_max=limit,
                                 window=10.0, title="%s (%s)" % (title, unit))
        self.plot.hide()
        page = ansylab.VBoxLayout()
        page.addWidget(self.gauge)
        page.addWidget(self.readout)
        page.addWidget(self.plot)
        tabs.addTab(page, title)

    def tell(self, text):
        if text != self.message:
            self.message = text
            self.readout.setText(text)

    def reset(self, message, clear=False):
        self.values = None
        self.last_sample = time.monotonic()
        if clear:
            self.plot.clear()
            self.has_data = False
        self.plot.hide()
        if self.displayed is not None:
            self.gauge.hide()
            self.displayed = None
        self.tell(message)

    def record(self, values, now):
        if len(values) != 3 or not all(math.isfinite(v) for v in values):
            return False
        self.plot.push(*values)
        if self.values is None:
            self.plot.show()
        self.has_data = True
        self.values = values
        self.last_sample = now
        return True

    def render(self, mag=None):
        if self.values is None:
            return
        if self.angle:
            value = self.values[0]
            text = "方位 %.1f°   俯仰 %.1f°   横滚 %.1f°" % self.values
        else:
            value = math.hypot(*self.values)
            text = "X %.2f   Y %.2f   Z %.2f  %s" % (*self.values, self.unit)
        # 超量程时扩展仪表，避免将限幅值误认成实际读数。
        if value > self.maximum:
            self.maximum = math.ceil(value)
            self.gauge.setRange(0, self.maximum)
        if value != self.displayed:
            self.gauge.setValue(value)
        if self.displayed is None:
            self.gauge.show()
        self.displayed = value
        if mag is not None:
            heading, inclination = mag.heading, mag.inclination
            if math.isfinite(heading) and math.isfinite(inclination):
                text += "\n磁航向 %.1f°   磁倾角 %.1f°" % (heading, inclination)
            else:
                text += "\n暂无倾斜补偿数据"
        self.tell(text)


def open_sensors(imu, mag, pages, available, has_mag, rate):
    """IMU 订阅要求全部成功。某一通道注册失败时，只重试可用的组合。"""
    orientation = "game" if "game" in available else "rotation"
    channels = {"accel": "accel", "gyro": "gyro", "euler": orientation}
    kinds = [kind for kind in channels.values() if kind in available]
    errors = {}
    if kinds and imu.enable(*kinds, rate_hz=rate):
        accepted = []
        for kind in kinds:
            error = imu.enable(*accepted, kind, rate_hz=rate)
            if error:
                errors[kind] = error
            else:
                accepted.append(kind)
        # 最后一个通道注册失败时，Android 会撤销整组订阅。
        if accepted and kinds[-1] not in accepted:
            error = imu.enable(*accepted, rate_hz=rate)
            if error:
                errors.update(dict.fromkeys(accepted, error))
                accepted = []
        kinds = accepted

    enabled = []
    for name, kind in channels.items():
        page = pages[name]
        if kind in kinds:
            enabled.append(name)
            page.reset("等待读数…")
        else:
            page.reset(errors.get(kind, "本机不支持%s" % page.title))

    error = mag.start(rate_hz=rate) if has_mag else "本机没有磁力计"
    if not error:
        enabled.append("mag")
    pages["mag"].reset(error or "等待读数…")
    return enabled


def sample(imu, mag, enabled):
    # 通道齐全时合并跨语言调用。首帧到达时间不同，单项缺数不阻塞其他页。
    snap = imu.sample() if all(k in enabled for k in ("accel", "gyro", "euler")) else None
    if snap:
        yield from zip(("accel", "gyro", "euler"), snap)
    else:
        if "accel" in enabled:
            yield "accel", imu.acceleration
        if "gyro" in enabled:
            yield "gyro", imu.angular_velocity
        if "euler" in enabled:
            yield "euler", imu.euler
    if "mag" in enabled:
        yield "mag", mag.field


def export_csv(pages):
    """每张有数据的曲线各存一份 CSV 到数据目录 captures/ 下。"""
    files = []
    for page in pages.values():
        if page.has_data:
            try:
                files.append("%s · %s" % (page.title, os.path.basename(page.plot.export_csv())))
            except Exception as error:
                files.append("%s 导出失败 %s" % (page.title, error))
    return "captures/\n" + "\n".join(files) if files else "还没有可导出的数据"


def main():
    imu = ansylab.imu()
    mag = ansylab.Magnetometer()
    try:
        _collect(imu, mag)
    finally:
        try:
            imu.close()
        finally:
            mag.close()


def _collect(imu, mag):
    available = {line.partition("=")[0] for line in ansylab.imu_available().splitlines()}
    has_mag = bool(ansylab.magnetometer_available())
    tabs = ansylab.TabWidget()
    pages = {
        "accel": SensorPage(tabs, "加速度", "m/s²", 20, "合加速度（含重力）"),
        "gyro": SensorPage(tabs, "陀螺仪", "rad/s", 10, "合角速度"),
        "euler": SensorPage(tabs, "姿态", "°", 180, "相对方位角" if "game" in available else "方位角"),
        "mag": SensorPage(tabs, "磁力计", "μT", 100, "磁场强度"),
    }
    names = list(pages)
    rate_box = ansylab.ComboBox(items=RATES, index=1)
    run_sw = ansylab.Switch("采集", True)
    zero_btn = ansylab.PushButton("暂停并清零")
    export_btn = ansylab.PushButton("导出 CSV")
    status = ansylab.Label("正在打开传感器…")
    info = ansylab.Label()

    controls = ansylab.HBoxLayout()
    controls.addWidget(ansylab.Label("采样率 (Hz)"))
    controls.addWidget(rate_box, 1)
    controls.addWidget(run_sw)
    buttons = ansylab.HBoxLayout()
    buttons.addWidget(zero_btn, 1)
    buttons.addWidget(export_btn, 1)
    ansylab.root.addWidget(tabs)
    ansylab.root.addWidget(status)
    ansylab.root.addLayout(controls)
    ansylab.root.addLayout(buttons)
    ansylab.root.addWidget(info)

    rate = 0
    enabled = []
    selected = None
    next_ui = next_render = 0.0
    first_open = True
    while ansylab.running():
        now = time.monotonic()
        # 按键轮询最多 25 Hz，仪表刷新最多 10 Hz，与曲线采样率解耦。
        if now >= next_ui:
            next_ui = now + 0.04
            if export_btn.clicked:
                info.setText(export_csv(pages))
            clear = bool(zero_btn.clicked)
            if clear:
                run_sw.setChecked(False)
                for page in pages.values():
                    page.reset("曲线已清零", clear=True)
                info.setText("")
                status.setText("已暂停，曲线已清零")

            requested = int(rate_box.currentText()) if run_sw.isChecked() else 0
            if rate != requested:
                if rate:
                    imu.disable()
                    mag.stop()
                rate = requested
                if rate:
                    enabled = open_sensors(imu, mag, pages, available, has_mag, rate)
                    if not enabled:
                        run_sw.setChecked(False)
                        rate = 0
                        status.setText("没有可用通道，请查看各页提示")
                    else:
                        if first_open:
                            tabs.setCurrentIndex(names.index(enabled[0]))
                            first_open = False
                        status.setText("已开启 %d 路 · 目标 %d Hz" % (len(enabled), rate))
                        now = last_sample = t0 = time.monotonic()
                        count = 0
                        next_render = 0.0
                elif not clear:
                    status.setText("已暂停")
            selected = names[tabs.currentIndex()]

        if not rate:
            pages[selected].render()
            ansylab.sleep(0.1)
            continue

        received = False
        for name, values in sample(imu, mag, enabled):
            if pages[name].record(values, now):
                received = True
        if received:
            last_sample = now
            count += 1
        if now - last_sample >= 3.0:
            imu.disable()
            mag.stop()
            rate = 0
            run_sw.setChecked(False)
            for name in enabled:
                pages[name].reset("3 秒内未收到有效数据")
            status.setText("采集超时，打开采集可重试")
            continue

        if now >= next_render:
            next_render = now + 0.1
            for name in enabled:
                if now - pages[name].last_sample >= 3.0:
                    pages[name].reset("3 秒内未收到有效数据")
            pages[selected].render(mag if selected == "mag" else None)
        if now - t0 >= 0.5:
            status.setText("目标 %d Hz · 有效轮询 %.0f Hz" % (rate, count / (now - t0)))
            count = 0
            t0 = now
        ansylab.sleep(max(0.001, 1 / rate - (time.monotonic() - now)))


if __name__ == "__main__":
    main()
