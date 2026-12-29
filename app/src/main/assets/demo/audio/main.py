"""麦克风 / 扬声器示例：录音、回放，并实时显示时域波形与 FFT 频谱。

- 录音：ansylab.Microphone 采集 int16 PCM，边录边画时域和频域。
- 播放：保存为 WAV 后用 ansylab.Speaker 播放；按播放时间轴同步取出正在播放的
  PCM 片段，实时画时域波形和 FFT 频谱，可选循环播放。
- 参数调节页：设置麦克风采样率、声道数、音频源，以及扬声器音量、循环播放。
- 首次点击「开始录音」时由 Microphone 申请录音权限。
"""

import math
import os
import time
import wave

import ansylab
import numpy as np

READ_FRAMES_MS = 20          # 每次读取 20 ms
TIME_POINTS = 512            # 时域窗口点数
TIME_DECIMATE = 8            # 时域抽取显示
TIME_INITIAL_RANGE = 2048.0  # 时域初始量程（±int16），只放大不频繁变动
TIME_MAX_RANGE = 32768.0
FFT_SIZE = 2048
FFT_BINS = 48
FFT_F_MIN = 50.0
FFT_F_MAX = 7000.0
FFT_DB_MIN = -90.0
FFT_DB_MAX = 0.0
FFT_INTERVAL = 0.1           # 频谱最多 10 Hz 刷新
MAX_RECORD_SECONDS = 30.0
WAV_NAME = "audio_demo.wav"

SAMPLE_RATES = ["8000", "16000", "22050", "44100", "48000"]
CHANNEL_NAMES = ["单声道", "双声道"]
SOURCE_KEYS = ["mic", "default", "voice_recognition", "voice_communication", "unprocessed"]
SOURCE_NAMES = [
    "mic（主麦克风）",
    "default（默认）",
    "voice_recognition（语音识别）",
    "voice_communication（语音通话）",
    "unprocessed（未处理）",
]


class Spectrum:
    """按采样率预计算窗函数与对数分频频段。"""

    def __init__(self, sample_rate):
        self.sample_rate = int(sample_rate)
        self.window = np.hanning(FFT_SIZE).astype(np.float32)
        self.window_sum = float(self.window.sum())
        self.freqs = np.fft.rfftfreq(FFT_SIZE, 1.0 / self.sample_rate)
        self.f_max = min(FFT_F_MAX, self.sample_rate * 0.45)
        edges = np.geomspace(FFT_F_MIN, self.f_max, FFT_BINS + 1)
        self.bands = []
        for i in range(FFT_BINS):
            lo = int(np.searchsorted(self.freqs, edges[i], side="left"))
            hi = int(np.searchsorted(self.freqs, edges[i + 1], side="left"))
            if hi <= lo:
                lo = min(max(lo, 1), len(self.freqs) - 1)
                hi = min(lo + 1, len(self.freqs))
            self.bands.append((lo, hi))

    def analyze(self, samples):
        """返回 (48 段 dBFS 频谱, 电平 dBFS, 峰值频率 Hz, 峰值 dBFS)。"""
        raw = samples.astype(np.float32)
        rms = float(np.sqrt(np.mean(raw * raw))) / 32768.0
        level_db = 20.0 * math.log10(rms + 1e-9)

        x = (raw / 32768.0) * self.window
        mag = np.abs(np.fft.rfft(x)) * (2.0 / self.window_sum)

        bins = np.empty(FFT_BINS, dtype=np.float32)
        for i, (lo, hi) in enumerate(self.bands):
            peak = float(np.max(mag[lo:hi]))
            bins[i] = max(FFT_DB_MIN, min(FFT_DB_MAX, 20.0 * math.log10(peak + 1e-9)))

        peak_index = int(np.argmax(mag[1:])) + 1
        peak_db = 20.0 * math.log10(float(mag[peak_index]) + 1e-9)
        peak_hz = float(self.freqs[peak_index])
        return bins, level_db, peak_hz, peak_db


def save_wav(path, samples, sample_rate, channels):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    data = np.ascontiguousarray(samples, dtype="<i2").tobytes()
    with wave.open(path, "wb") as fp:
        fp.setnchannels(channels)
        fp.setsampwidth(2)
        fp.setframerate(sample_rate)
        fp.writeframes(data)


class AudioDemo:
    def __init__(self):
        self.record_rate = 16000
        self.record_channels = 1
        self.spectrum = Spectrum(self.record_rate)
        self.time_range = TIME_INITIAL_RANGE
        self.volume = 0.7
        self.param_key = None

        # ---------------- 页 1：波形与频谱 ----------------
        self.status = ansylab.Label("就绪：点击「开始录音」，波形与频谱会实时刷新")
        self.info = ansylab.Label("")
        self.record_btn = ansylab.PushButton("开始录音")
        self.play_btn = ansylab.PushButton("播放录音")
        self.play_btn.setEnabled(False)

        row = ansylab.HBoxLayout()
        row.addWidget(self.record_btn, 1)
        row.addWidget(self.play_btn, 1)

        self.time_plot = ansylab.Plot(
            points=TIME_POINTS, channels=1,
            y_min=-TIME_INITIAL_RANGE, y_max=TIME_INITIAL_RANGE,
            title="时域波形",
        )
        self.spec_plot = ansylab.Plot(
            points=FFT_BINS, channels=1, y_min=FFT_DB_MIN, y_max=FFT_DB_MAX,
            title="FFT 频谱",
        )
        main_page = ansylab.VBoxLayout()
        main_page.addWidget(self.status)
        main_page.addLayout(row)
        main_page.addWidget(self.info)
        main_page.addWidget(self.time_plot)
        main_page.addWidget(self.spec_plot)

        # ---------------- 页 2：参数调节 ----------------
        param_page = ansylab.VBoxLayout()

        mic_box = ansylab.GroupBox("麦克风参数（下次开始录音生效）")
        mic_form = ansylab.FormLayout(mic_box)
        self.rate_box = ansylab.ComboBox(items=SAMPLE_RATES, index=SAMPLE_RATES.index("16000"))
        self.channel_box = ansylab.ComboBox(items=CHANNEL_NAMES, index=0)
        self.source_box = ansylab.ComboBox(items=SOURCE_NAMES, index=0)
        mic_form.addRow("采样率 (Hz)", self.rate_box)
        mic_form.addRow("声道数", self.channel_box)
        mic_form.addRow("音频源", self.source_box)
        param_page.addWidget(mic_box)

        spk_box = ansylab.GroupBox("扬声器参数")
        spk_col = ansylab.VBoxLayout(spk_box)
        vol_row = ansylab.HBoxLayout()
        self.volume_slider = ansylab.Slider(
            ansylab.Horizontal, minimum=0, maximum=100, step=5, value=70
        )
        self.volume_value = ansylab.Label("70%")
        vol_row.addWidget(ansylab.Label("音量"))
        vol_row.addWidget(self.volume_slider, 1)
        vol_row.addWidget(self.volume_value)
        spk_col.addLayout(vol_row)
        self.loop_sw = ansylab.Switch("循环播放（下次播放生效）", False)
        spk_col.addWidget(self.loop_sw)
        param_page.addWidget(spk_box)
        param_page.addWidget(ansylab.Label(
            "麦克风采样率 / 声道 / 音频源在下次开始录音时生效；"
            "音量实时生效，不影响系统音量。"
        ))
        ansylab.root.addWidget(self._build_tabs(main_page, param_page))

        self.wav_path = os.path.join(ansylab.data_root(), WAV_NAME)
        self.mic = None
        self.speaker = None
        self.recording = False
        self.playing = False
        self.play_loop = False

        self.recorded = np.zeros(0, dtype=np.int16)
        self.rec_chunks = []
        self.record_start = 0.0

        self.play_start = 0.0
        self.play_pos = 0

        self.fft_buf = np.zeros(FFT_SIZE, dtype=np.int16)
        self.next_fft = 0.0
        self.level_db = -120.0
        self.peak_hz = 0.0
        self.peak_db = -120.0

        self._set_time_range(TIME_INITIAL_RANGE)
        self._update_plot_titles()
        self._reset_wave()
        self._poll_parameters()

    @staticmethod
    def _build_tabs(main_page, param_page):
        tabs = ansylab.TabWidget()
        tabs.addTab(main_page, "波形与频谱")
        tabs.addTab(param_page, "参数调节")
        return tabs

    # ------------------------------------------------------------------ 参数

    def _selected_rate(self):
        return int(self.rate_box.currentText())

    def _selected_channels(self):
        return 1 if self.channel_box.currentIndex() == 0 else 2

    def _selected_source(self):
        index = max(0, min(len(SOURCE_KEYS) - 1, self.source_box.currentIndex()))
        return SOURCE_KEYS[index]

    def _poll_parameters(self):
        volume = max(0.0, min(1.0, float(self.volume_slider.value()) / 100.0))
        if abs(volume - self.volume) >= 0.005:
            self.volume = volume
            self.volume_value.setText("%.0f%%" % round(volume * 100))
            if self.speaker is not None:
                try:
                    self.speaker.volume = volume
                except Exception:
                    pass
        key = (
            self._selected_rate(),
            self._selected_channels(),
            self._selected_source(),
            round(volume, 3),
        )
        if key != self.param_key:
            self.param_key = key
            channel = "单声道" if key[1] == 1 else "双声道"
            self.info.setText(
                "当前参数：%d Hz · %s · %s · 音量 %.0f%%"
                % (key[0], channel, key[2], volume * 100)
            )

    # ------------------------------------------------------------------ 界面

    def _set_time_range(self, value):
        self.time_range = float(value)
        self.time_plot.setYRange(-self.time_range, self.time_range)

    def _update_plot_titles(self):
        window_ms = TIME_POINTS * TIME_DECIMATE * 1000.0 / float(self.record_rate)
        self.time_plot.setLabel(
            "时域波形（最近 %d ms · 量程 ±%d，int16）"
            % (round(window_ms), int(self.time_range))
        )
        self.spec_plot.setLabel(
            "FFT 频谱（%.0f–%.0f Hz 对数分频，%d 点，dBFS）"
            % (FFT_F_MIN, self.spectrum.f_max, FFT_SIZE)
        )

    def _reset_wave(self):
        self.time_plot.clear()
        self.spec_plot.clear()
        for _ in range(FFT_BINS):
            self.spec_plot.push(FFT_DB_MIN)

    def _peak_text(self):
        return ("%.0f Hz" % self.peak_hz) if self.peak_db > -85.0 else "--"

    @property
    def duration(self):
        return self.recorded.shape[0] / float(self.record_rate)

    def _has_recording(self):
        return self.recorded.shape[0] > 0 and os.path.isfile(self.wav_path)

    # ------------------------------------------------------------------ 波形

    @staticmethod
    def _mono(samples):
        if samples.ndim == 2 and samples.shape[1] > 1:
            mixed = samples.astype(np.int32).sum(axis=1) // samples.shape[1]
            return mixed.astype(np.int16)
        if samples.ndim == 2:
            return samples[:, 0]
        return samples

    def _push_time(self, samples):
        if samples.size == 0:
            return
        # 初始量程给得宽一些，只有明显超出时才翻倍放大，避免每帧自动缩放抖动。
        peak = float(np.max(np.abs(samples)))
        if peak > self.time_range * 0.9 and self.time_range < TIME_MAX_RANGE:
            new_range = self.time_range
            while peak > new_range * 0.9 and new_range < TIME_MAX_RANGE:
                new_range = min(TIME_MAX_RANGE, new_range * 2.0)
            if new_range > self.time_range:
                self._set_time_range(new_range)
                self._update_plot_titles()
        # 抽取显示：每 8 个采样画 1 个点，保留原始 int16 幅度。
        for value in samples[::TIME_DECIMATE].tolist():
            self.time_plot.push(value)

    def _push_fft(self, samples):
        count = samples.size
        if count == 0:
            return
        if count >= FFT_SIZE:
            self.fft_buf[:] = samples[-FFT_SIZE:]
        else:
            self.fft_buf[:-count] = self.fft_buf[count:].copy()
            self.fft_buf[-count:] = samples

    def _push_chunk(self, samples):
        if samples.shape[0] == 0:
            return
        mono = self._mono(samples)
        self._push_time(mono)
        self._push_fft(mono)

    def _refresh_analysis(self):
        bins, self.level_db, self.peak_hz, self.peak_db = self.spectrum.analyze(self.fft_buf)
        self.spec_plot.clear()
        for value in bins.tolist():
            self.spec_plot.push(value)

    # ------------------------------------------------------------------ 录音

    def _start_recording(self):
        if self.playing:
            self._stop_playback()
        rate = self._selected_rate()
        channels = self._selected_channels()
        source = self._selected_source()
        self.status.setText("正在申请麦克风权限…")
        # 先让权限说明文案有机会刷新，再阻塞等待系统弹窗结果。
        ansylab.sleep(0.05)
        try:
            self.mic = ansylab.Microphone(sample_rate=rate, channels=channels, source=source)
        except PermissionError as exc:
            self.status.setText("未授予录音权限：%s" % exc)
            self.play_btn.setEnabled(self._has_recording())
            return
        except Exception as exc:
            self.status.setText("无法打开麦克风：%s" % exc)
            self.play_btn.setEnabled(self._has_recording())
            return

        self.record_rate = rate
        self.record_channels = channels
        self.spectrum = Spectrum(rate)
        self.fft_buf = np.zeros(FFT_SIZE, dtype=np.int16)
        self._set_time_range(TIME_INITIAL_RANGE)
        self._update_plot_titles()
        self._reset_wave()

        self.recorded = np.zeros(0, dtype=np.int16)
        self.rec_chunks = []
        self.play_btn.setEnabled(False)
        self.recording = True
        self.record_start = time.monotonic()
        self.next_fft = 0.0
        self.record_btn.setText("停止录音")
        self.status.setText("正在录音 0.0 s")

    def _finish_recording(self, message=None):
        self.recording = False
        if self.mic is not None:
            try:
                self.mic.close()
            except Exception:
                pass
            self.mic = None
        self.record_btn.setText("开始录音")
        if not self.rec_chunks:
            self.status.setText(message or "没有录到数据")
            return
        self.recorded = np.concatenate(self.rec_chunks)
        self.rec_chunks = []
        try:
            save_wav(self.wav_path, self.recorded, self.record_rate, self.record_channels)
        except Exception as exc:
            self.recorded = np.zeros(0, dtype=np.int16)
            self.play_btn.setEnabled(False)
            self.status.setText("保存录音失败：%s" % exc)
            return
        self.play_btn.setEnabled(True)
        self.status.setText(message or "已录制 %.2f 秒，点击「播放录音」回放" % self.duration)

    def _record_tick(self):
        read_frames = max(1, self.record_rate * READ_FRAMES_MS // 1000)
        try:
            chunk = self.mic.read(read_frames, timeout_ms=120)
        except Exception as exc:
            self._finish_recording("录音中断：%s" % exc)
            return
        if chunk.shape[0]:
            chunk = chunk.astype(np.int16, copy=False)
            self.rec_chunks.append(chunk)
            self._push_chunk(chunk)
            elapsed = time.monotonic() - self.record_start
            if elapsed >= MAX_RECORD_SECONDS:
                self._finish_recording("已达到 %.0f 秒上限，自动停止录音" % MAX_RECORD_SECONDS)
                return
            now = time.monotonic()
            if now >= self.next_fft:
                self.next_fft = now + FFT_INTERVAL
                self._refresh_analysis()
                self.status.setText(
                    "录音 %.1f s · %.1f dBFS · 峰值 %s"
                    % (elapsed, self.level_db, self._peak_text())
                )

    # ------------------------------------------------------------------ 播放

    def _start_playback(self):
        if not self._has_recording():
            self.status.setText("还没有可播放的录音")
            return
        self._set_time_range(TIME_INITIAL_RANGE)
        self._update_plot_titles()
        self._reset_wave()
        self.fft_buf.fill(0)
        self.play_loop = bool(self.loop_sw.isChecked())
        try:
            if self.speaker is None:
                self.speaker = ansylab.Speaker(volume=self.volume)
            else:
                self.speaker.volume = self.volume
            self.speaker.play(self.wav_path, loop=self.play_loop)
        except Exception as exc:
            self.status.setText("播放失败：%s" % exc)
            return
        self.playing = True
        self.play_start = time.monotonic()
        self.play_pos = 0
        self.next_fft = 0.0
        self.play_btn.setText("停止播放")
        if self.play_loop:
            self.status.setText("循环播放 0.0 / %.2f s" % self.duration)
        else:
            self.status.setText("播放 0.0 / %.2f s" % self.duration)

    def _stop_playback(self, message=None):
        if self.speaker is not None:
            try:
                self.speaker.stop()
            except Exception:
                pass
        self.playing = False
        self.play_btn.setText("播放录音")
        if message:
            self.status.setText(message)

    def _advance_playback(self, now):
        elapsed = now - self.play_start
        total_frames = self.recorded.shape[0]
        if self.play_loop:
            # 循环播放：按当前经过时间对一段录音取模，跨过结尾时接着画开头。
            cycle = int((elapsed % self.duration) * self.record_rate)
            if cycle > self.play_pos:
                self._push_chunk(self.recorded[self.play_pos:cycle])
            elif cycle < self.play_pos:
                self._push_chunk(self.recorded[self.play_pos:])
                if cycle > 0:
                    self._push_chunk(self.recorded[:cycle])
            self.play_pos = cycle
        else:
            target = min(total_frames, max(0, int(elapsed * self.record_rate)))
            if target > self.play_pos:
                # 按播放时间轴取当前正在播放的 PCM，时域和 FFT 都基于这段真实波形。
                self._push_chunk(self.recorded[self.play_pos:target])
                self.play_pos = target

    def _playback_tick(self):
        now = time.monotonic()
        self._advance_playback(now)

        if now >= self.next_fft:
            self.next_fft = now + FFT_INTERVAL
            self._refresh_analysis()
            prefix = "循环" if self.play_loop else "播放"
            self.status.setText(
                "%s %.1f/%.2f s · %.1f dBFS · 峰值 %s"
                % (prefix, self.play_pos / float(self.record_rate), self.duration,
                   self.level_db, self._peak_text())
            )

        if self.speaker is not None and self.speaker.is_playing():
            return
        total_frames = self.recorded.shape[0]
        if not self.play_loop and self.play_pos < total_frames:
            self._push_chunk(self.recorded[self.play_pos:total_frames])
            self.play_pos = total_frames
        self._refresh_analysis()
        self.playing = False
        self.play_btn.setText("播放录音")
        error = self.speaker.last_error if self.speaker is not None else ""
        if error:
            self.status.setText("播放失败：%s" % error)
        else:
            self.status.setText(
                "播放完成 %.2f s · %.1f dBFS · 峰值 %s"
                % (self.duration, self.level_db, self._peak_text())
            )

    # ------------------------------------------------------------------ 主循环

    def run(self):
        try:
            while ansylab.running():
                self._poll_parameters()
                if self.record_btn.clicked:
                    if self.recording:
                        self._finish_recording()
                    else:
                        self._start_recording()
                elif self.play_btn.clicked and not self.recording:
                    if self.playing:
                        self._stop_playback("播放已停止")
                    else:
                        self._start_playback()

                if self.recording:
                    self._record_tick()
                elif self.playing:
                    self._playback_tick()
                    ansylab.sleep(0.02)
                else:
                    ansylab.sleep(0.03)
        finally:
            self.close()

    def close(self):
        if self.recording and self.mic is not None:
            self._finish_recording()
        if self.mic is not None:
            try:
                self.mic.close()
            except Exception:
                pass
            self.mic = None
        if self.speaker is not None:
            try:
                self.speaker.close()
            except Exception:
                pass
            self.speaker = None


def main():
    if not ansylab.Microphone.available():
        ansylab.Label("本机没有可用的麦克风", parent=ansylab.root)
        return
    AudioDemo().run()


if __name__ == "__main__":
    main()
