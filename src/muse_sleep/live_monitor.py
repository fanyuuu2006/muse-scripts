"""Recorder 的非阻塞 Live Monitor consumer。

Live Monitor 只接收 display copy。它可以丟棄過時畫面資料，但永遠不持有、修改或決定
Canonical Writer 的 Raw chunk。matplotlib GUI 僅在主執行緒更新，Recorder 在另一執行緒繼續 drain。
"""

from __future__ import annotations

from collections import deque
import logging
import queue
import threading
import time
from typing import Iterator

import numpy as np

from muse_sleep.inspection import configure_chinese_plot_font, sample_relative_time

logger = logging.getLogger(__name__)


class _RollingBuffer:
    """以固定 sample 上限保存單一 Preset 的最近 display chunks。"""

    def __init__(self, rows: int, maximum_samples: int):
        self.rows = rows
        self.maximum_samples = maximum_samples
        self._chunks: deque[np.ndarray] = deque()
        self.sample_count = 0

    def append(self, data: np.ndarray) -> None:
        if data.ndim != 2 or data.shape[0] != self.rows:
            raise ValueError("Live Monitor 收到的 Raw Chunk 維度與 descriptor 不符")
        # display copy 在進 queue 前建立，這裡再不改寫其內容。
        self._chunks.append(data)
        self.sample_count += data.shape[1]
        while self._chunks and self.sample_count > self.maximum_samples:
            excess = self.sample_count - self.maximum_samples
            oldest = self._chunks[0]
            if oldest.shape[1] <= excess:
                self._chunks.popleft()
                self.sample_count -= oldest.shape[1]
            else:
                self._chunks[0] = oldest[:, excess:]
                self.sample_count -= excess

    def snapshot(self) -> np.ndarray:
        if not self._chunks:
            return np.empty((self.rows, 0), dtype=np.float64)
        return np.concatenate(tuple(self._chunks), axis=1)


class LiveMonitorCore:
    """bounded display queue 與各 Preset rolling buffer，不依賴 GUI。"""

    def __init__(self, *, window_seconds: float = 10.0, queue_capacity: int = 16):
        if not 1 <= window_seconds <= 60:
            raise ValueError("Live Monitor window 必須介於 1 到 60 秒")
        if queue_capacity <= 0:
            raise ValueError("Live Monitor queue capacity 必須是正整數")
        self.window_seconds = float(window_seconds)
        self._queue: queue.Queue[tuple[int, np.ndarray, dict[str, object]]] = queue.Queue(maxsize=queue_capacity)
        self._buffers: dict[int, _RollingBuffer] = {}
        self.descriptors: dict[str, dict[str, object]] = {}
        self.totals: dict[int, int] = {}
        self.last_update_monotonic: dict[int, float] = {}
        self.dropped_display_chunks = 0
        self.storage_status = "尚未開始"
        self.enabled = True
        self.disabled_reason: str | None = None
        self._lock = threading.Lock()
        self._display_generations: dict[int, int] = {}

    def begin(self, metadata: dict[str, object]) -> None:
        """由 Recorder 傳入 runtime descriptor；不在此連線或建立第二個 Board。"""
        descriptors = metadata.get("descriptors")
        if not isinstance(descriptors, dict):
            raise ValueError("Live Monitor 缺少 runtime descriptors")
        with self._lock:
            self.descriptors = {str(key): value for key, value in descriptors.items()}
            self._buffers = {
                int(preset): _RollingBuffer(int(description["num_rows"]),
                                             max(1, int(round(float(description["sampling_rate"]) * self.window_seconds))))
                for preset, description in self.descriptors.items()
            }
            self.totals = {int(preset): 0 for preset in self.descriptors}
            self.last_update_monotonic = {}
            self._display_generations = dict.fromkeys(self._buffers, 0)
            self.storage_status = "正在錄製" if metadata.get("storage_enabled", True) else "未保存（Live only）"

    def publish(self, preset: int, data: np.ndarray, chunk_metadata: dict[str, object]) -> None:
        """非阻塞發布 display copy；queue 滿時只丟棄最舊的顯示資料。"""
        if not self.enabled:
            return
        display_copy = np.array(data, copy=True)
        preset = int(preset)
        item = (preset, display_copy, {**chunk_metadata, "display_generation": self._display_generations.get(preset, 0)})
        try:
            self._queue.put_nowait(item)
        except queue.Full:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                pass
            else:
                self.dropped_display_chunks += 1
            try:
                self._queue.put_nowait(item)
            except queue.Full:
                # 其他 consumer 競爭時寧可失去 display update，絕不阻塞 Recorder。
                self.dropped_display_chunks += 1

    def reset_on_next_sample(self, preset: int) -> None:
        """Clear a stale display buffer and ignore queued chunks from before the gap."""
        with self._lock:
            buffer = self._buffers.get(preset)
            if buffer is not None:
                self._display_generations[preset] += 1
                self._buffers[preset] = _RollingBuffer(buffer.rows, buffer.maximum_samples)

    @property
    def pending_count(self) -> int:
        return self._queue.qsize()

    def consume_pending(self) -> int:
        """在 GUI thread 消費目前所有 display chunks，回傳本次更新數量。"""
        count = 0
        while True:
            try:
                preset, data, metadata = self._queue.get_nowait()
            except queue.Empty:
                return count
            with self._lock:
                buffer = self._buffers.get(preset)
                if buffer is None or metadata["display_generation"] != self._display_generations[preset]:
                    self.dropped_display_chunks += 1
                    continue
                buffer.append(data)
                self.totals[preset] += data.shape[1]
                self.last_update_monotonic[preset] = time.monotonic()
            count += 1

    def snapshot(self, preset: int) -> np.ndarray:
        """回傳目前 rolling display matrix；這不是 storage reload API。"""
        with self._lock:
            buffer = self._buffers.get(int(preset))
            if buffer is None:
                raise KeyError(f"Live Monitor 不包含 Preset {preset}")
            return buffer.snapshot()

    def buffered_sample_count(self, preset: int) -> int:
        with self._lock:
            return self._buffers[int(preset)].sample_count

    def finish(self, result: dict[str, object]) -> None:
        """更新 storage 狀態；Recorder 已停止時 GUI 可顯示最後摘要。"""
        self.storage_status = f"已結束：{result.get('stop_reason', '未知')}"

    def disable(self, reason: str) -> None:
        """停用顯示端，不影響 Recorder、Writer 或已在 queue 的 storage chunk。"""
        self.enabled = False
        self.disabled_reason = reason
        logger.warning("Live Monitor 已停用：%s；Recorder 與 Canonical Storage 繼續執行", reason)


class MatplotlibLiveMonitor(LiveMonitorCore):
    """使用 matplotlib 的第一版 Live Monitor；僅顯示 Raw data，不作訊號解讀。"""

    def __init__(self, *, window_seconds: float = 10.0, queue_capacity: int = 16, refresh_hz: float = 5.0):
        super().__init__(window_seconds=window_seconds, queue_capacity=queue_capacity)
        if not 1 <= refresh_hz <= 10:
            raise ValueError("Live Monitor refresh rate 必須介於 1 到 10 Hz")
        self.refresh_hz = refresh_hz
        self._closed = False

    def _eeg_names(self, descriptor: dict[str, object]) -> list[str]:
        names = descriptor.get("eeg_names", [])
        return names.split(",") if isinstance(names, str) else list(names)

    def _build_figure(self):
        """在主執行緒建立圖表；不在 Recorder thread 呼叫 matplotlib。"""
        import matplotlib.pyplot as plt

        figure, axes = plt.subplots(6, 1, figsize=(12, 12), sharex=False)
        figure.canvas.mpl_connect("close_event", lambda event: setattr(self, "_closed", True))
        figure.suptitle("Muse S Athena — LIVE（Raw Data，未 filtering / preprocessing）")
        return plt, figure, axes

    def _draw(self, axes, elapsed_seconds: float) -> None:
        """以 rolling snapshots 更新圖表；繪圖慢只會讓 display queue 丟棄舊資料。"""
        for axis in axes:
            axis.clear()
        p0 = self.descriptors.get("0")
        if p0 and 0 in self._buffers:
            data = self.snapshot(0)
            rate = float(p0["sampling_rate"])
            rows = list(p0.get("eeg_channels", []))[:4]
            names = self._eeg_names(p0)[:len(rows)]
            time_axis = sample_relative_time(data.shape[1], rate) - (data.shape[1] / rate)
            for axis, row, name in zip(axes[:4], rows, names):
                axis.plot(time_axis, data[int(row)], linewidth=0.7)
                axis.set_ylabel(f"{name}\nµV")
                axis.set_title("Raw EEG，未 filtering / preprocessing")
                axis.grid(alpha=0.2)
            axes[3].set_xlabel("Live window 內相對秒數（非裝置精確時間）")
        else:
            axes[0].text(0.5, 0.5, "尚未收到 Preset 0 EEG 資料", ha="center")

        p1 = self.descriptors.get("1")
        if p1 and 1 in self._buffers:
            data = self.snapshot(1)
            rate = float(p1["sampling_rate"])
            time_axis = sample_relative_time(data.shape[1], rate) - (data.shape[1] / rate)
            for row, name in zip(p1.get("accel_channels", []), ("Accelerometer X", "Accelerometer Y", "Accelerometer Z")):
                axes[4].plot(time_axis, data[int(row)], linewidth=0.7, label=name)
            for row, name in zip(p1.get("gyro_channels", []), ("Gyroscope X", "Gyroscope Y", "Gyroscope Z")):
                axes[4].plot(time_axis, data[int(row)], linewidth=0.7, label=name)
            axes[4].set_title("Motion Raw values（物理單位尚未確認）")
            axes[4].set_xlabel("Live window 內相對秒數（非裝置精確時間）")
            axes[4].legend(ncol=3, fontsize=8)
            axes[4].grid(alpha=0.2)
        else:
            axes[4].text(0.5, 0.5, "尚未收到 Preset 1 Motion 資料", ha="center")

        p2 = self.descriptors.get("2")
        lines = ["Muse S Athena — LIVE", f"已錄製：{elapsed_seconds:.1f} 秒", f"Storage：{self.storage_status}"]
        for preset, label in ((0, "EEG / Preset 0"), (1, "Motion / Preset 1"), (2, "Optical / Preset 2")):
            age = None if preset not in self.last_update_monotonic else time.monotonic() - self.last_update_monotonic[preset]
            status = "正在接收" if age is not None and age <= 3 else "近期沒有資料"
            lines.append(f"{label}：{status}；Samples：{self.totals.get(preset, 0):,}；最後更新：{age:.1f} 秒前" if age is not None else f"{label}：近期沒有資料")
        if p2:
            lines.append(f"Optical：Channels {len(p2.get('optical_channels', []))}；只顯示接收狀態")
            if 2 in self._buffers and self.snapshot(2).shape[1] and "battery_channel" in p2:
                battery = self.snapshot(2)[int(p2["battery_channel"]), -1]
                lines.append(f"Battery Raw / BrainFlow-scaled value：{battery:.6g}（絕對意義未完整驗證）")
        lines.append(f"Display queue 丟棄舊 chunks：{self.dropped_display_chunks}")
        axes[5].axis("off")
        # 不強制 monospace，才能沿用 configure_chinese_plot_font 的繁體中文字型 fallback。
        axes[5].text(0.01, 0.95, "\n".join(lines), va="top")

    def run_foreground(self, recording_done: threading.Event, started_monotonic: float | None = None,
                       stop_requested: threading.Event | None = None) -> None:
        """在 CLI 主執行緒刷新 GUI；關閉視窗只停用 viewer，不要求 Recorder 停止。"""
        try:
            import matplotlib.pyplot as plt
            configure_chinese_plot_font(__import__("matplotlib"))
            figure = None
            while not recording_done.is_set() and not self._closed and not (stop_requested and stop_requested.is_set()):
                if self.descriptors and figure is None:
                    plt, figure, axes = self._build_figure()
                    plt.show(block=False)
                if figure is not None:
                    self.consume_pending()
                    elapsed = 0.0 if started_monotonic is None else time.monotonic() - started_monotonic
                    self._draw(axes, elapsed)
                    figure.canvas.draw_idle()
                    plt.pause(1 / self.refresh_hz)
                else:
                    time.sleep(0.05)
            if figure is not None and not self._closed:
                self.consume_pending()
                self._draw(axes, 0.0 if started_monotonic is None else time.monotonic() - started_monotonic)
                figure.canvas.draw_idle()
                plt.pause(0.05)
        except BaseException as error:
            self.disable(f"matplotlib rendering failure：{error}")
        if self._closed:
            self.disable("使用者已關閉 Live Monitor 視窗")
