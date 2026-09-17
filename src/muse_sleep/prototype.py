"""即時擷取診斷；不儲存 Raw Data，也不進行離線資料驗證。"""

import logging
import math
import time
from datetime import datetime, timezone

import numpy as np
from brainflow.board_shim import BoardIds, BoardShim

from muse_sleep.device import DeviceSession

logger = logging.getLogger(__name__)


class StreamStats:
    """每個 Stream 只保留累計統計，不保留或修改原始 Chunk。"""

    def __init__(self, description):
        self.description = description
        self.count = 0
        self.first = None
        self.last = None
        self.previous = None
        self.invalid_time = self.duplicates = self.backwards = self.gaps = 0
        self.groups = {}
        for key, rows in description.items():
            if key.endswith("_channels"):
                self.groups[key] = {
                    str(row): {"finite": 0, "nonfinite": 0, "nonzero": 0,
                               "min": None, "max": None} for row in rows
                }
        if "battery_channel" in description:
            self.groups["battery_channel"] = {
                str(description["battery_channel"]): {
                    "finite": 0, "nonfinite": 0, "nonzero": 0, "min": None, "max": None}
            }
        self.eeg = self.groups.get("eeg_channels", {})
        self.delta_count = 0
        self.delta_sum = 0.0
        self.delta_min = self.delta_max = None

    def update(self, data):
        if data.ndim != 2 or data.shape[0] != self.description["num_rows"]:
            raise ValueError("Raw Chunk 維度與 BrainFlow descriptor 不符")
        self.count += data.shape[1]
        timestamps = data[self.description["timestamp_channel"]]
        # 保留上一筆 Timestamp，才不會漏掉跨 Chunk 的時間不連續。
        for value in timestamps:
            if not np.isfinite(value):
                self.invalid_time += 1
                self.previous = None
                continue
            value = float(value)
            if self.first is None:
                self.first = value
            if self.previous is not None:
                delta = value - self.previous
                self.delta_count += 1
                self.delta_sum += delta
                self.delta_min = delta if self.delta_min is None else min(self.delta_min, delta)
                self.delta_max = delta if self.delta_max is None else max(self.delta_max, delta)
                self.duplicates += int(delta == 0)
                self.backwards += int(delta < 0)
                self.gaps += int(delta > 3 / self.description["sampling_rate"])
            self.previous = self.last = value
        for channels in self.groups.values():
            for row, stats in channels.items():
                values = data[int(row)]
                finite = values[np.isfinite(values)]
                stats["finite"] += int(finite.size)
                stats["nonfinite"] += int(values.size - finite.size)
                stats["nonzero"] += int(np.count_nonzero(finite))
                if finite.size:
                    low, high = float(finite.min()), float(finite.max())
                    stats["min"] = low if stats["min"] is None else min(stats["min"], low)
                    stats["max"] = high if stats["max"] is None else max(stats["max"], high)

    def report(self, duration):
        errors, warnings = [], []
        if not self.count:
            errors.append("未收到任何 Sample")
        if self.invalid_time:
            errors.append(f"偵測到非有限 Timestamp：{self.invalid_time:,} 筆")
        if self.backwards:
            errors.append(f"偵測到 Timestamp 倒退：{self.backwards:,} 次")
        if self.duplicates:
            warnings.append(f"偵測到重複 Timestamp：{self.duplicates:,} 次")
        if self.gaps:
            warnings.append(
                f"偵測到異常 Timestamp Gap：{self.gaps:,} 次（超過 "
                f"{3000 / self.description['sampling_rate']:.3f} ms）；"
                "這是時間間隔異常，不能單憑此判定掉樣"
            )
        for row, stats in self.eeg.items():
            if (stats["nonfinite"] or not stats["finite"] or not stats["nonzero"]
                    or stats["min"] == stats["max"]):
                errors.append(f"EEG Channel {row}：包含非有限值、無有效值、全零或無訊號變化")
        for group, channels in self.groups.items():
            if group == "eeg_channels":
                continue
            for row, values in channels.items():
                if values["nonfinite"] or not values["finite"]:
                    errors.append(f"{group} Channel {row}：包含非有限值或無有效值")
                elif values["min"] == values["max"] and group in (
                    "accel_channels", "gyro_channels", "optical_channels", "ppg_channels"
                ):
                    warnings.append(f"{group} Channel {row}：本次沒有數值變化，需檢查裝置狀態")
        expected = duration * self.description["sampling_rate"]
        # 啟停容差只作粗略計數診斷，不足以證明沒有遺失封包。
        # Battery 或其他狀態欄位可能合理維持常數，不任意假設單位或生理語意。
        tolerance = max(expected * 0.1, 2 * self.description["sampling_rate"])
        if abs(self.count - expected) > tolerance:
            warnings.append("Sample 數量超出 10% 或 2 秒啟停容差（取較大者）")
        return {
            "Status": "FAIL" if errors else "WARNING" if warnings else "PASS",
            "Sampling Rate": self.description["sampling_rate"],
            "Samples Received": self.count,
            "Expected Samples": expected,
            "Timestamp": {"first": self.first, "last": self.last,
                          "nonfinite": self.invalid_time, "duplicates": self.duplicates,
                          "backwards": self.backwards, "large_gaps": self.gaps,
                          "sampling_interval": 1 / self.description["sampling_rate"],
                          "gap_threshold": 3 / self.description["sampling_rate"],
                          "delta_min": self.delta_min, "delta_max": self.delta_max,
                          "delta_mean": self.delta_sum / self.delta_count if self.delta_count else None},
            "EEG": self.eeg,
            "Channels": self.groups,
            "Sample Ratio": self.count / expected if expected else None,
            "Warnings": warnings,
            "Errors": errors,
        }


def acquire(*, duration=60.0, interval=1.0,
            board_id=BoardIds.MUSE_S_ATHENA_BOARD, name="", timeout=15):
    """依官方 descriptor 分別取出每個 Preset 的資料。

    正常結束先停止，再取出 Buffer 剩餘資料並釋放 Session。
    Ctrl+C 或 Exception 透過 with 清理；本原型不永久儲存資料。
    """
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("擷取時間必須是有限的正數")
    if not math.isfinite(interval) or not 0 < interval <= 5:
        raise ValueError("Chunk 間隔必須是有限正數，且不得超過 5 秒")
    stats = {}
    with DeviceSession(board_id, name=name, timeout=timeout) as device:
        for preset in sorted(BoardShim.get_board_presets(board_id)):
            description = BoardShim.get_board_descr(board_id, preset)
            description["sampling_rate"] = int(device.board.get_board_sampling_rate(preset))
            stats[preset] = StreamStats(description)
            logger.info("Preset %s（%s）：取樣率 %s Hz；已讀取官方 Channel 資訊",
                        preset, description["name"], description["sampling_rate"])
        # 固定容量按最快 Preset 的 30 秒資料量配置，不隨錄製時間增加。
        capacity = max(s.description["sampling_rate"] for s in stats.values()) * 30
        device.start_stream(capacity)
        start = time.monotonic()
        recording_start = datetime.now(timezone.utc).isoformat()
        last_received = {preset: start for preset in stats}
        next_progress = 10
        logger.info("正在擷取資料…各 Preset 依自身取樣率計數，不以 Sample index 對齊")
        while True:
            remaining = duration - (time.monotonic() - start)
            if remaining <= 0:
                break
            time.sleep(min(interval, remaining))
            for preset, stream in stats.items():
                chunk = device.board.get_board_data(preset=preset)
                stream.update(chunk)
                now = time.monotonic()
                if chunk.shape[1]:
                    last_received[preset] = now
                elif now - last_received[preset] > max(10, 3 * interval):
                    raise RuntimeError(f"Preset {preset}：超過 {max(10, 3 * interval):g} 秒未收到資料，可能已斷線")
            if time.monotonic() - start >= next_progress:
                logger.info("已完成 %.0f 秒", time.monotonic() - start)
                next_progress += 10
        device.stop_stream()
        elapsed = time.monotonic() - start
        for preset, stream in stats.items():
            stream.update(device.board.get_board_data(preset=preset))
        recording_end = datetime.now(timezone.utc).isoformat()
    reports = {str(preset): stream.report(elapsed) for preset, stream in stats.items()}
    status = "PASS"
    if any(r["Status"] == "FAIL" for r in reports.values()):
        status = "FAIL"
    elif any(r["Status"] == "WARNING" for r in reports.values()):
        status = "WARNING"
    return {
        "Status": status,
        "Board ID": int(board_id),
        "Synthetic": board_id == BoardIds.SYNTHETIC_BOARD,
        "Recording Start": recording_start,
        "Recording End": recording_end,
        "Recording Duration": elapsed,
        "Raw Data Persisted": False,
        "Presets": {
            str(preset): {
                "Available EEG Channels": stream.description.get("eeg_channels", []),
                "Available PPG Channels": stream.description.get("ppg_channels", []),
                "Available Optical Channels": stream.description.get("optical_channels", []),
                "Available Accelerometer Channels": stream.description.get("accel_channels", []),
                "Available Gyroscope Channels": stream.description.get("gyro_channels", []),
                "BrainFlow Descriptor": stream.description,
                **reports[str(preset)],
            } for preset, stream in stats.items()
        },
    }
