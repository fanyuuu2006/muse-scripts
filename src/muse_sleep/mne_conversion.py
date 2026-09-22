"""將 Canonical Raw Session 的 Preset 0 已知 EEG rows 建立為 MNE RawArray。

這是 derived representation：Canonical Raw Session 仍是不可變的 source of truth。
MNE 時間軸只表示 sample-relative time；它不使用 BrainFlow Raw Timestamp，也不主張
裝置精確時間或與其他 Preset 的 sample-level 同步。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import mne
import numpy as np

from .storage import RawSession


MNE_EEG_UNIT = "V"
BRAINFLOW_EEG_UNIT = "µV"
UV_TO_V = 1e-6


def _session(value: RawSession | str | Path) -> RawSession:
    """接受既有 RawSession 或 session 路徑，不建立第二套 Raw loader。"""
    return value if isinstance(value, RawSession) else RawSession(Path(value))


def _eeg_mapping(descriptor: dict[str, object]) -> tuple[list[int], list[str]]:
    """從 runtime descriptor 取得已命名 EEG rows，拒絕缺少或不一致的 metadata。"""
    rows = descriptor.get("eeg_channels")
    names = descriptor.get("eeg_names")
    if not isinstance(rows, list) or not rows:
        raise ValueError("Preset runtime descriptor 缺少 eeg_channels，無法建立 MNE EEG representation")
    if isinstance(names, str):
        names = names.split(",")
    if not isinstance(names, list) or len(rows) != len(names):
        raise ValueError("Preset runtime descriptor 的 eeg_channels 與 eeg_names 不一致")
    return [int(row) for row in rows], [str(name) for name in names]


def _apply_standard_montage(raw: mne.io.BaseRaw, names: list[str]) -> str:
    """僅在 MNE 現行 10–20 標準 montage 確實有全部名稱時設定標準座標。"""
    # MNE 1.13 已將 standard_1020 標示為 deprecated，colin27_1020 是官方替代名稱。
    montage = mne.channels.make_standard_montage("colin27_1020")
    positions = montage.get_positions()["ch_pos"]
    if not all(name in positions for name in names):
        return "未設定：MNE 10–20 標準 montage 缺少至少一個 runtime EEG 名稱"
    raw.set_montage(montage, match_case=False, on_missing="raise", verbose="ERROR")
    return "colin27_1020（MNE 的現行 10–20 標準參考座標，不是 Muse 實測感測器座標）"


def raw_session_to_mne(
    source: RawSession | str | Path,
    *,
    preset: int = 0,
    set_montage: bool = True,
) -> tuple[mne.io.RawArray, dict[str, Any]]:
    """轉換 Canonical Session 的已知 EEG rows 為 MNE RawArray，不改動來源 Raw matrix。

    MNE 資料單位是 V，來源 BrainFlow Athena EEG 是 µV，因此只在新建的 derived
    matrix 套用 ``× 1e-6``。MNE ``t = 0`` 是此 Preset 重新載入資料的第一個 Sample；
    這不是 device-accurate wall-clock，也不是跨 Preset 同步時間軸。
    """
    session = _session(source)
    descriptor = session.metadata["descriptors"].get(str(preset))
    if not isinstance(descriptor, dict):
        raise ValueError(f"Canonical Session 缺少 Preset {preset} runtime descriptor")
    rows, names = _eeg_mapping(descriptor)
    sampling_rate = float(descriptor["sampling_rate"])
    source_matrix = session.load_preset(preset)
    if source_matrix.ndim != 2 or source_matrix.shape[0] != int(descriptor["num_rows"]):
        raise ValueError("重新載入的 Raw matrix 與 runtime descriptor 不一致")

    # 建立獨立資料矩陣，確保 unit conversion 不會改動 Canonical Raw matrix 或磁碟 chunks。
    eeg_volts = np.array(source_matrix[rows, :], dtype=np.float64, copy=True) * UV_TO_V
    info = mne.create_info(ch_names=names, sfreq=sampling_rate, ch_types=["eeg"] * len(names))
    raw = mne.io.RawArray(eeg_volts, info, copy="auto", verbose="ERROR")
    montage = _apply_standard_montage(raw, names) if set_montage else "未設定：呼叫端要求略過 montage"
    raw.info["description"] = (
        "此 MNE RawArray 為 Canonical Raw Session Preset 0 的衍生表示。時間軸僅為 "
        "sample-relative；BrainFlow Raw Timestamp、package counter 與 marker 均保留在 "
        "Canonical Raw Session。"
    )
    report: dict[str, Any] = {
        "source_session": str(session.root),
        "source_session_id": session.metadata.get("session_id"),
        "preset": int(preset),
        "preset_name": descriptor.get("name"),
        "eeg_channels": names,
        "source_rows": rows,
        "sample_count": int(raw.n_times),
        "sampling_rate_hz": sampling_rate,
        "duration_seconds": float(raw.n_times / sampling_rate),
        "input_unit": BRAINFLOW_EEG_UNIT,
        "mne_unit": MNE_EEG_UNIT,
        "unit_conversion": "BrainFlow EEG µV × 1e-6 = MNE EEG V",
        "channel_type": "eeg",
        "montage": montage,
        "timeline_mode": "sample-relative：sample_index / runtime descriptor sampling_rate",
        "timeline_limit": "Canonical Timeline 為 PARTIAL；不主張 device-accurate wall-clock 或跨 Preset sample-level 同步。",
        "raw_provenance": "BrainFlow Raw Timestamp、package counter 與 marker 未載入 MNE，但完整保留在 Canonical Raw Session。",
    }
    return raw, report
