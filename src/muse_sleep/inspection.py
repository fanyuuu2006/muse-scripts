"""短時 Athena Raw Data 檢視工具使用的純資料函式與繪圖函式。"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from muse_sleep.data_dictionary import channel_definitions


def sample_relative_time(sample_count: int, sampling_rate: float) -> np.ndarray:
    """建立 sample-relative 時間軸；這不是裝置時鐘或跨 Preset 同步時間。"""
    if sampling_rate <= 0:
        raise ValueError("Sampling Rate 必須大於零")
    return np.arange(sample_count, dtype=float) / sampling_rate


def load_npz(path: Path) -> dict[int, np.ndarray]:
    """讀取診斷 NPZ；檔案內容僅供檢視，函式不寫回輸入檔。"""
    with np.load(path, allow_pickle=False) as source:
        return {
            int(key.removeprefix("preset_")): source[key].copy()
            for key in source.files if key.startswith("preset_")
        }


def configure_chinese_plot_font(matplotlib_module: object) -> None:
    """優先使用 Windows 內建的繁中字型，避免使用者看見缺字方塊。"""
    matplotlib_module.rcParams["font.sans-serif"] = ["Microsoft JhengHei", "Noto Sans TC", "DejaVu Sans"]
    matplotlib_module.rcParams["axes.unicode_minus"] = False


def value_statistics(values: np.ndarray) -> dict[str, object]:
    """計算檢視用統計，不排序、去重、補值或修改輸入 Raw Data。"""
    values = np.asarray(values, dtype=float)
    finite = values[np.isfinite(values)]
    changing = bool(finite.size > 1 and np.ptp(finite) > 0)
    return {
        "sample_count": int(values.size), "finite": int(finite.size),
        "nonfinite": int(values.size - finite.size), "has_variation": changing,
        "min": float(np.min(finite)) if finite.size else None,
        "max": float(np.max(finite)) if finite.size else None,
        "mean": float(np.mean(finite)) if finite.size else None,
        "standard_deviation": float(np.std(finite)) if finite.size else None,
    }


def inspection_report(arrays: dict[int | str, np.ndarray], descriptions: dict[int | str, dict[str, object]]) -> dict[str, object]:
    """建立可讀的統計報告；Raw Timestamp 與 package counter 也完整列入。"""
    presets: dict[str, object] = {}
    for preset_key, description in descriptions.items():
        preset = int(preset_key)
        data = np.asarray(arrays[preset_key] if preset_key in arrays else arrays[str(preset)])
        channels = []
        for definition in channel_definitions(preset, description):
            item = definition.to_dict()
            item["statistics"] = value_statistics(data[definition.row])
            channels.append(item)
        presets[str(preset)] = {
            "name": description.get("name"), "sampling_rate": description.get("sampling_rate"),
            "sample_count": int(data.shape[1]), "channels": channels,
        }
    return {
        "說明": "所有圖表的 X 軸為 sample-relative 時間；未修改或取代 Raw Timestamp。",
        "Preset": presets,
    }


def write_report(report: dict[str, object], output_directory: Path) -> Path:
    """以 UTF-8 JSON 寫出檢視結果。"""
    path = output_directory / "inspection-report.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def plot_window(data: np.ndarray, sampling_rate: float, seconds: float = 30.0) -> tuple[np.ndarray, np.ndarray]:
    """取出供觀看的開頭片段；輸入資料與完整統計都不會被截斷。"""
    count = min(data.shape[1], int(round(seconds * sampling_rate)))
    return data[:, :count], sample_relative_time(count, sampling_rate)


def save_plots(arrays: dict[int | str, np.ndarray], descriptions: dict[int | str, dict[str, object]], output_directory: Path, plot_seconds: float = 30.0) -> list[Path]:
    """輸出可閱讀的前段原始波形；繪圖只讀取資料，完整統計仍用所有 Samples。"""
    import matplotlib
    matplotlib.use("Agg")
    configure_chinese_plot_font(matplotlib)
    import matplotlib.pyplot as plt

    output_directory.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    p0 = descriptions.get(0, descriptions.get("0"))
    if p0:
        data = arrays.get(0, arrays.get("0"))
        data, time = plot_window(data, float(p0["sampling_rate"]), plot_seconds)
        rows = p0.get("eeg_channels", [])
        names = p0.get("eeg_names", [str(row) for row in rows])
        if isinstance(names, str):
            names = names.split(",")
        figure, axes = plt.subplots(len(rows), 1, figsize=(12, 2.3 * len(rows)), sharex=True)
        axes = np.atleast_1d(axes)
        for axis, row, name in zip(axes, rows, names):
            axis.plot(time, data[int(row)], linewidth=0.6)
            axis.set_ylabel(f"{name}\nµV")
            axis.grid(alpha=0.25)
        axes[-1].set_xlabel("Sample-relative time（秒；非裝置精確時間）")
        figure.suptitle(f"EEG 原始波形（前 {time[-1]:.1f} 秒；BrainFlow 比例換算後）")
        figure.tight_layout()
        path = output_directory / "eeg-raw.png"
        figure.savefig(path, dpi=150)
        plt.close(figure)
        paths.append(path)
    p1 = descriptions.get(1, descriptions.get("1"))
    if p1:
        data = arrays.get(1, arrays.get("1"))
        data, time = plot_window(data, float(p1["sampling_rate"]), plot_seconds)
        figure, axes = plt.subplots(2, 1, figsize=(12, 7), sharex=True)
        for axis, key, title in zip(axes, ("accel_channels", "gyro_channels"), ("Accelerometer", "Gyroscope")):
            for label, row in zip(("X", "Y", "Z"), p1.get(key, [])):
                axis.plot(time, data[int(row)], label=label, linewidth=0.7)
            axis.set_title(title)
            axis.set_ylabel("BrainFlow 比例換算值\n（物理單位尚未確認）")
            axis.legend(ncol=3)
            axis.grid(alpha=0.25)
        axes[-1].set_xlabel("Sample-relative time（秒；非跨 Preset 同步時間）")
        figure.tight_layout()
        path = output_directory / "motion-raw.png"
        figure.savefig(path, dpi=150)
        plt.close(figure)
        paths.append(path)
    p2 = descriptions.get(2, descriptions.get("2"))
    if p2:
        data = arrays.get(2, arrays.get("2"))
        data, time = plot_window(data, float(p2["sampling_rate"]), plot_seconds)
        figure, axes = plt.subplots(4, 4, figsize=(14, 10), sharex=True)
        for number, (axis, row) in enumerate(zip(axes.flat, p2.get("optical_channels", [])), start=1):
            axis.plot(time, data[int(row)], linewidth=0.55)
            axis.set_title(f"Optical Channel {number}（語意尚未確認）", fontsize=9)
            axis.grid(alpha=0.25)
        for axis in axes[-1]:
            axis.set_xlabel("Sample-relative 秒")
        figure.suptitle(f"Optical 原始波形（前 {time[-1]:.1f} 秒；不可直接解讀為 HbO/HbR）")
        figure.tight_layout()
        path = output_directory / "optical-raw.png"
        figure.savefig(path, dpi=150)
        plt.close(figure)
        paths.append(path)
    return paths
