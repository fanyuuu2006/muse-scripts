"""Explicit developer replay of a short, finalized Athena Canonical Session."""

from __future__ import annotations

from pathlib import Path
import time

import numpy as np

from muse_sleep.storage import RawSession

MAX_SOURCE_BYTES = 128 * 1024**2


class SessionReplay:
    """Present original samples at each preset's nominal rate, with no BLE access."""

    is_replay = True

    def __init__(self, source: Path):
        self.source = source

    def __call__(self):
        from muse_sleep.recorder import read_preset

        session = RawSession(self.source)
        meta = session.metadata
        if meta.get("board_id") != 67 or meta.get("session_state") != "finalized":
            raise ValueError("請選擇已結束的 Muse S Athena Canonical Session。")
        descriptors = {int(p): d for p, d in meta["descriptors"].items()}
        if not descriptors or not any(d.get("eeg_channels") for d in descriptors.values()):
            raise ValueError("來源缺少 Athena EEG 描述。")
        arrays = {}
        total = 0
        for preset in descriptors:
            chunks = []
            for chunk in session.iterate_chunks(preset):
                total += chunk.nbytes
                if total > MAX_SOURCE_BYTES:
                    raise ValueError("回放來源上限為 128 MiB 原始矩陣，請選擇短段 Session。")
                chunks.append(chunk)
            if not chunks:
                raise ValueError(f"來源 Preset {preset} 沒有資料。")
            arrays[preset] = np.concatenate(chunks, axis=1)
            expected = meta.get("preset_statistics", {}).get(str(preset), {}).get("sample_count")
            if expected is not None and arrays[preset].shape[1] != expected:
                raise ValueError(f"來源 Preset {preset} 的樣本數不符。")

        def device_factory(*args, **kwargs):
            return ReplayDevice(arrays, descriptors)

        provenance = {
            "device": "Athena Session Replay",
            "data_source": "canonical_replay",
            "stream_options": {"loop": True, "timing": "nominal_rates"},
            "replay_source": {
                "session_id": meta.get("session_id", self.source.name),
                "original_recording_start": meta.get("recording_start_wall_clock"),
                "original_recording_end": meta.get("recording_end_wall_clock"),
                "original_brainflow_version": meta.get("brainflow_version"),
                "original_eeg_parser": meta.get("athena_eeg_parser"),
                "original_timestamp_rows_preserved": True,
                "human_measurement": False,
            },
        }
        return device_factory, lambda *_: descriptors, read_preset, 67, provenance


class ReplayDevice:
    def __init__(self, arrays: dict, descriptors: dict):
        self.board = self
        self.arrays = arrays
        self.descriptors = descriptors
        self.positions = dict.fromkeys(arrays, 0)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def start_stream(self, capacity: int):
        self.capacity = capacity
        self.started = time.monotonic()

    def get_board_data(self, *, preset: int) -> np.ndarray:
        data = self.arrays[preset]
        rate = self.descriptors[preset]["sampling_rate"]
        end = max(self.positions[preset], int((time.monotonic() - self.started) * rate))
        begin = max(self.positions[preset], end - self.capacity)
        self.positions[preset] = end
        return data[:, np.arange(begin, end, dtype=np.int64) % data.shape[1]]
