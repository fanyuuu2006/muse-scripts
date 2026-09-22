"""Muse S Athena EEG 品質診斷與 90 秒真人實驗。

這是 diagnostic capture，不是正式 Storage Phase。保存的 Raw Board Data 不會被排序、
去重、補值、重採樣、boundary correction 或 artifact removal。
"""

from __future__ import annotations

import json
import logging
import math
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import time

import numpy as np
from brainflow.board_shim import BoardIds, BoardShim

from muse_sleep.cli import ChineseArgumentParser, configure_logging
from muse_sleep.device import DeviceSession
from muse_sleep.eeg_bands import BANDS, analyze_eeg
from muse_sleep.eeg_quality import (
    DEFAULT_HEURISTIC, EEG_BOUNDARY_MAX_UV, EEG_SCALE_FACTOR_UV,
    analyze_eeg_quality, quality_for_window,
)
from muse_sleep.inspection import configure_chinese_plot_font, sample_relative_time

logger = logging.getLogger(__name__)

PHASES = (
    ("eyes_open_still", 0, 30, "睜眼、坐著、頭部與臉部盡量不動、正常呼吸。"),
    ("eyes_closed_still", 30, 60, "保持不動，輕輕閉上眼睛，不要刻意用力。"),
    ("blink", 60, 70, "保持坐姿，刻意自然地眨眼數次。"),
    ("turn_head", 70, 80, "緩慢左右轉頭；不要快速甩頭。"),
    ("recovery_still", 80, 90, "回到正面，重新保持不動並正常呼吸。"),
)

PHASE_LABELS = {
    "eyes_open_still": "睜眼靜止",
    "eyes_closed_still": "閉眼靜止",
    "blink": "刻意眨眼",
    "turn_head": "緩慢左右轉頭",
    "recovery_still": "恢復靜止",
}


def _json_default(value):
    """讓 BrainFlow descriptor 的 NumPy scalar 可以寫入 UTF-8 JSON。"""
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, np.generic):
        return value.item()
    raise TypeError(f"無法序列化的診斷資料型別：{type(value).__name__}")


def _descriptors(device) -> dict[int, dict[str, object]]:
    """每次 capture 都讀取 runtime descriptor，避免使用 magic row index。"""
    result = {}
    for preset in BoardShim.get_board_presets(BoardIds.MUSE_S_ATHENA_BOARD):
        descriptor = BoardShim.get_board_descr(BoardIds.MUSE_S_ATHENA_BOARD, preset)
        descriptor["sampling_rate"] = int(device.board.get_board_sampling_rate(preset))
        result[preset] = descriptor
    return result


def _phase_message(phase):
    """在每段開始時給真人可立即照做的繁體中文指示。"""
    name, start, end, instruction = phase
    logger.info("第 %g–%g 秒｜%s", start, end, instruction)
    print(f"\n【第 {start}–{end} 秒】{instruction}", flush=True)


def capture(output_directory: Path, interval: float = 1.0, timeout: int = 15) -> Path:
    """擷取固定 90 秒實驗，保存完整三個 Preset 的 Raw Board rows。"""
    if not math.isfinite(interval) or not 0 < interval <= 5:
        raise ValueError("讀取 Buffer 間隔必須介於 0 到 5 秒")
    output_directory.mkdir(parents=True, exist_ok=True)
    chunks: dict[int, list[np.ndarray]] = {}
    chunk_records: dict[int, list[dict[str, object]]] = {}
    with DeviceSession(BoardIds.MUSE_S_ATHENA_BOARD, timeout=timeout) as device:
        descriptors = _descriptors(device)
        chunks = {preset: [] for preset in descriptors}
        chunk_records = {preset: [] for preset in descriptors}
        capacity = max(int(item["sampling_rate"]) for item in descriptors.values()) * 35
        device.start_stream(capacity)
        start_monotonic = time.monotonic()
        recording_start = datetime.now(timezone.utc).isoformat()
        phase_events = []
        active_index = 0
        _phase_message(PHASES[active_index])
        phase_events.append({"name": PHASES[0][0], "display_name": PHASE_LABELS[PHASES[0][0]], "planned_start_seconds": 0,
                             "planned_end_seconds": PHASES[0][2], "actual_start_monotonic_seconds": 0.0,
                             "instruction": PHASES[0][3], "clock": "host-side monotonic clock"})
        while True:
            elapsed = time.monotonic() - start_monotonic
            if elapsed >= 90:
                break
            next_boundary = PHASES[active_index][2]
            time.sleep(min(interval, 90 - elapsed, max(0.01, next_boundary - elapsed)))
            for preset in descriptors:
                before = time.monotonic()
                block = device.board.get_board_data(preset=preset)
                after = time.monotonic()
                if block.shape[1]:
                    offset = sum(item.shape[1] for item in chunks[preset])
                    chunks[preset].append(block.copy())
                    chunk_records[preset].append({"start_sample_index": offset, "sample_count": int(block.shape[1]),
                                                  "host_read_start_seconds": before - start_monotonic,
                                                  "host_read_end_seconds": after - start_monotonic})
            elapsed = time.monotonic() - start_monotonic
            if active_index + 1 < len(PHASES) and elapsed >= PHASES[active_index][2]:
                phase_events[-1]["actual_end_monotonic_seconds"] = elapsed
                active_index += 1
                _phase_message(PHASES[active_index])
                phase_events.append({"name": PHASES[active_index][0], "display_name": PHASE_LABELS[PHASES[active_index][0]], "planned_start_seconds": PHASES[active_index][1],
                                     "planned_end_seconds": PHASES[active_index][2], "actual_start_monotonic_seconds": elapsed,
                                     "instruction": PHASES[active_index][3], "clock": "host-side monotonic clock"})
        stop_monotonic = time.monotonic()
        device.stop_stream()
        for preset in descriptors:
            block = device.board.get_board_data(preset=preset)
            if block.shape[1]:
                offset = sum(item.shape[1] for item in chunks[preset])
                chunks[preset].append(block.copy())
                chunk_records[preset].append({"start_sample_index": offset, "sample_count": int(block.shape[1]),
                                              "host_read_start_seconds": stop_monotonic - start_monotonic,
                                              "host_read_end_seconds": time.monotonic() - start_monotonic,
                                              "buffer_drained_after_stop": True})
        recording_end = datetime.now(timezone.utc).isoformat()
    phase_events[-1]["actual_end_monotonic_seconds"] = stop_monotonic - start_monotonic
    metadata = {"purpose": "EEG Signal Quality diagnostic capture；不是正式 Storage Phase。",
                "board_id": int(BoardIds.MUSE_S_ATHENA_BOARD), "recording_start": recording_start,
                "recording_end": recording_end, "host_measured_duration_seconds": stop_monotonic - start_monotonic,
                "read_interval_seconds": interval, "experiment_events": phase_events,
                "event_time_limit": "事件以 host-side monotonic clock 記錄；不可視為跨 Preset sample-level 同步。",
                "marker_limit": "未依賴尚未驗證的 BrainFlow Marker。",
                "BrainFlow descriptors": {str(key): value for key, value in descriptors.items()},
                "Chunk": {str(key): value for key, value in chunk_records.items()}}
    (output_directory / "capture.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2, default=_json_default), encoding="utf-8")
    arrays = {f"preset_{preset}": np.concatenate(values, axis=1) for preset, values in chunks.items()}
    with tempfile.NamedTemporaryFile(dir=output_directory, suffix=".npz", delete=False) as temp:
        np.savez_compressed(temp, **arrays)
        temporary_path = Path(temp.name)
    temporary_path.replace(output_directory / "raw-board-data.npz")
    return analyze_capture(output_directory)[0]


def _window(data: np.ndarray, rate: float, start: float, end: float) -> np.ndarray:
    """依 host-side 階段的名義相對秒數切片，僅供比較，保持原資料順序與數值。"""
    return data[:, int(round(start * rate)):int(round(end * rate))]


def _adjacent_difference_summary(values: np.ndarray) -> dict[str, object]:
    """量測相鄰 Raw EEG Sample 的絕對差值；只描述分布，不推定其來源。"""
    values = np.asarray(values, dtype=float)
    differences = np.abs(np.diff(values)) if values.size > 1 else np.array([], dtype=float)
    differences = differences[np.isfinite(differences)]
    if not differences.size:
        return {"count": 0, "median_uV": None, "p90_uV": None, "p95_uV": None,
                "p99_uV": None, "maximum_uV": None,
                "sensitivity_ratio": {str(item): 0.0 for item in (100, 250, 500, 1000)}}
    return {
        "count": int(differences.size),
        "median_uV": float(np.percentile(differences, 50)),
        "p90_uV": float(np.percentile(differences, 90)),
        "p95_uV": float(np.percentile(differences, 95)),
        "p99_uV": float(np.percentile(differences, 99)),
        "maximum_uV": float(np.max(differences)),
        "sensitivity_ratio": {str(item): float(np.mean(differences >= item)) for item in (100, 250, 500, 1000)},
    }


def _segment_eeg_metrics(data: np.ndarray, descriptor: dict[str, object], events: dict[str, object]) -> dict[str, object]:
    """依 host-side phase event 比較 Preset 0；sample index 換算只作近似分段。"""
    rate = float(descriptor["sampling_rate"])
    names = descriptor["eeg_names"]
    if isinstance(names, str):
        names = names.split(",")
    result: dict[str, object] = {}
    for name, planned_start, planned_end, _ in PHASES:
        event = events.get(name)
        if not event:
            continue
        start = float(event.get("actual_start_monotonic_seconds", planned_start))
        end = float(event.get("actual_end_monotonic_seconds", planned_end))
        window = _window(data, rate, start, end)
        quality = quality_for_window(window, descriptor)
        channels = quality["quality"]["channels"]
        for row, channel_name in zip(descriptor["eeg_channels"], names):
            channels[str(channel_name)]["adjacent_absolute_difference_uV"] = _adjacent_difference_summary(window[int(row)])
        result[name] = {
            "display_name": PHASE_LABELS[name],
            "planned_start_seconds": planned_start,
            "planned_end_seconds": planned_end,
            "actual_host_monotonic_start_seconds": start,
            "actual_host_monotonic_end_seconds": end,
            "sample_relative_window": {"start_sample_index": int(round(start * rate)),
                                       "end_sample_index_exclusive": int(round(end * rate)),
                                       "sample_count": int(window.shape[1])},
            "quality_gate": quality,
        }
    return result


def _motion_segment_summary(arrays: dict[int, np.ndarray], descriptors: dict[str, dict[str, object]], events: dict[str, object]) -> dict[str, object]:
    """依 host-side 階段粗略整理 Motion；不把它當成與 EEG 精確同步的證據。"""
    if 1 not in arrays or "1" not in descriptors or not events:
        return {"status": "UNAVAILABLE", "reason": "缺少 Aux Raw Data、descriptor 或 host-side 實驗事件。"}
    descriptor = descriptors["1"]
    rate = float(descriptor["sampling_rate"])
    groups = {
        "accelerometer": descriptor.get("accel_channels", []),
        "gyroscope": descriptor.get("gyro_channels", []),
    }
    result: dict[str, object] = {
        "status": "APPROXIMATE",
        "limit": "以 host-side 實驗階段與 Aux 名義取樣率切片；僅可作粗略對照，不代表與 EEG sample-level 精確同步。",
        "segments": {},
    }
    for name, planned_start, planned_end, _ in PHASES:
        event = events.get(name)
        if not event:
            continue
        start = float(event.get("actual_start_monotonic_seconds", planned_start))
        end = float(event.get("actual_end_monotonic_seconds", planned_end))
        window = _window(arrays[1], rate, start, end)
        segment: dict[str, object] = {}
        for group, rows in groups.items():
            values = window[np.asarray(rows, dtype=int)] if rows else np.empty((0, 0))
            if values.size:
                finite = values[np.isfinite(values)]
                segment[group] = {
                    "sample_count_per_channel": int(values.shape[1]),
                    "finite_count": int(finite.size),
                    "min": float(np.min(finite)) if finite.size else None,
                    "max": float(np.max(finite)) if finite.size else None,
                    "mean": float(np.mean(finite)) if finite.size else None,
                    "standard_deviation": float(np.std(finite)) if finite.size else None,
                }
        result["segments"][name] = {"display_name": PHASE_LABELS[name],
                                    "actual_host_monotonic_start_seconds": start,
                                    "actual_host_monotonic_end_seconds": end,
                                    "data": segment}
    return result


def _plot_quality(arrays: dict[int, np.ndarray], descriptors: dict[str, dict[str, object]], metadata: dict[str, object], report: dict[str, object], output: Path) -> list[Path]:
    """輸出品質視覺化；所有 scatter 都只是標示，不修正資料。"""
    import matplotlib
    matplotlib.use("Agg")
    configure_chinese_plot_font(matplotlib)
    import matplotlib.pyplot as plt

    output.mkdir(parents=True, exist_ok=True)
    descriptor = descriptors["0"]
    data, rate = arrays[0], float(descriptor["sampling_rate"])
    names = descriptor["eeg_names"]
    if isinstance(names, str):
        names = names.split(",")
    rows, time_axis = descriptor["eeg_channels"], sample_relative_time(data.shape[1], rate)
    paths = []
    figure, axes = plt.subplots(4, 1, figsize=(14, 10), sharex=True)
    for axis, row, name in zip(axes, rows, names):
        axis.plot(time_axis, data[int(row)], linewidth=0.45)
        axis.set_ylabel(f"{name}\nµV")
        axis.grid(alpha=0.2)
    for _, start, _, _ in PHASES[1:]:
        axes[-1].axvline(start, color="black", alpha=0.35, linewidth=0.7)
    axes[-1].set_xlabel("Preset 0 sample-relative time（秒；非裝置精確時間）")
    figure.suptitle("EEG 品質診斷：完整 90 秒 Raw 波形")
    figure.tight_layout()
    path = output / "eeg-quality-full.png"; figure.savefig(path, dpi=150); plt.close(figure); paths.append(path)

    figure, axes = plt.subplots(4, 5, figsize=(18, 10), sharex="col")
    for column, (phase_name, start, end, _) in enumerate(PHASES):
        segment = _window(data, rate, start, end)
        segment_time = sample_relative_time(segment.shape[1], rate)
        for row_index, (row, name) in enumerate(zip(rows, names)):
            axis = axes[row_index, column]
            axis.plot(segment_time, segment[int(row)], linewidth=0.5)
            if row_index == 0:
                axis.set_title(PHASE_LABELS[phase_name], fontsize=9)
            if column == 0:
                axis.set_ylabel(f"{name}\nµV")
            axis.grid(alpha=0.2)
    figure.suptitle("EEG 品質診斷：五個實驗階段的 Raw 波形")
    figure.tight_layout()
    path = output / "eeg-quality-segments.png"; figure.savefig(path, dpi=150); plt.close(figure); paths.append(path)

    figure, axes = plt.subplots(4, 1, figsize=(14, 10), sharex=True)
    tolerance = float(report["quality"]["diagnostic_heuristic"]["boundary_tolerance_uV"])
    for axis, row, name in zip(axes, rows, names):
        values = data[int(row)]
        lower = np.abs(values) <= tolerance
        upper = np.abs(values - EEG_BOUNDARY_MAX_UV) <= tolerance
        jumps = np.zeros(values.size, dtype=bool); jumps[1:] = np.abs(np.diff(values)) >= float(report["quality"]["diagnostic_heuristic"]["extreme_jump_uV"])
        flatline = np.zeros(values.size, dtype=bool)
        for run in report["quality"]["channels"][str(name)]["flatline"]["runs"]:
            flatline[run["start_sample_index"]:run["end_sample_index_exclusive"]] = True
        axis.plot(time_axis, values, linewidth=0.35, color="0.55")
        axis.scatter(time_axis[lower], values[lower], s=3, c="tab:blue", label="接近 0 的 boundary value")
        axis.scatter(time_axis[upper], values[upper], s=3, c="tab:red", label="接近上界的 boundary value")
        axis.scatter(time_axis[jumps], values[jumps], s=5, c="tab:orange", label="大幅跳變")
        axis.scatter(time_axis[flatline], values[flatline], s=2, c="tab:green", label="長時間相同值")
        axis.set_ylabel(f"{name}\nµV"); axis.grid(alpha=0.2)
    axes[0].legend(ncol=4, fontsize=8)
    axes[-1].set_xlabel("Preset 0 sample-relative time（秒）")
    figure.suptitle("EEG 品質診斷：14-bit boundary 與大幅跳變標示（僅標記、不修正）")
    figure.tight_layout()
    path = output / "eeg-quality-artifacts.png"; figure.savefig(path, dpi=150); plt.close(figure); paths.append(path)

    comparison = report["eyes_open_vs_closed_psd"]
    figure, axes = plt.subplots(4, 1, figsize=(14, 10), sharex=True)
    if comparison["status"] == "VALID":
        for axis, name in zip(axes, names):
            for label, display_name, color in (("eyes_open", "睜眼", "tab:blue"), ("eyes_closed", "閉眼", "tab:orange")):
                channel = comparison[label]["channels"][name]
                axis.semilogy(channel["frequencies"], channel["psd"], label=display_name, color=color)
            axis.set_ylabel(f"{name}\nµV²/Hz"); axis.grid(alpha=0.2)
        axes[0].legend(); axes[-1].set_xlabel("頻率（Hz）")
    else:
        for axis in axes:
            axis.axis("off")
        axes[1].text(0.5, 0.5, "睜眼或閉眼 EEG 品質 gate 非 PASS\nPSD sanity check 標記為 invalid；未產生生理結論。", ha="center", va="center", fontsize=14)
    figure.suptitle("睜眼 vs 閉眼 PSD／Alpha sanity check")
    figure.tight_layout()
    path = output / "eyes-open-vs-closed-psd.png"; figure.savefig(path, dpi=150); plt.close(figure); paths.append(path)

    segments = report["experiment_segments"]
    labels = [item["display_name"] for item in segments.values()]
    channel_names = list(report["quality"]["channels"])
    x = np.arange(len(labels))
    figure, axes = plt.subplots(2, 1, figsize=(14, 9), sharex=True)
    for axis, metric, title in (
        (axes[0], "extreme_jumps", "各階段 large adjacent jump ratio（正式門檻：500 µV）"),
        (axes[1], "boundary_values", "各階段 parser boundary ratio"),
    ):
        for channel_name in channel_names:
            values = []
            for segment in segments.values():
                channel = segment["quality_gate"]["quality"]["channels"][channel_name]
                values.append(channel[metric]["ratio"] if metric == "extreme_jumps" else channel[metric]["combined_ratio"])
            axis.plot(x, values, marker="o", label=channel_name)
        axis.set_ylabel("比例"); axis.set_title(title); axis.grid(alpha=0.2); axis.legend(ncol=4)
    axes[-1].set_xticks(x, labels, rotation=15)
    figure.suptitle("受控實驗的 EEG 品質指標比較；不是生理或醫療結論")
    figure.tight_layout()
    path = output / "eeg-quality-segment-ratios.png"; figure.savefig(path, dpi=150); plt.close(figure); paths.append(path)

    figure, axes = plt.subplots(len(channel_names), 1, figsize=(14, 10), sharex=True)
    summary_keys = ("median_uV", "p90_uV", "p95_uV", "p99_uV", "maximum_uV")
    for axis, channel_name in zip(axes, channel_names):
        for key in summary_keys:
            values = [segment["quality_gate"]["quality"]["channels"][channel_name]["adjacent_absolute_difference_uV"][key]
                      for segment in segments.values()]
            axis.plot(x, values, marker="o", label=key)
        axis.set_ylabel(f"{channel_name}\nµV"); axis.grid(alpha=0.2); axis.legend(ncol=5, fontsize=8)
    axes[-1].set_xticks(x, labels, rotation=15)
    figure.suptitle("相鄰 Raw EEG 絕對差值分布摘要；500 µV 為既有正式 heuristic 門檻")
    figure.tight_layout()
    path = output / "eeg-quality-adjacent-difference-summary.png"; figure.savefig(path, dpi=150); plt.close(figure); paths.append(path)

    if 1 in arrays and "1" in descriptors:
        motion_descriptor = descriptors["1"]
        motion = arrays[1]
        motion_time = sample_relative_time(motion.shape[1], float(motion_descriptor["sampling_rate"]))
        figure, axes = plt.subplots(2, 1, figsize=(14, 7), sharex=True)
        for axis, key, title in ((axes[0], "accel_channels", "Accelerometer Raw"),
                                 (axes[1], "gyro_channels", "Gyroscope Raw")):
            for index, row in enumerate(motion_descriptor.get(key, [])):
                axis.plot(motion_time, motion[int(row)], linewidth=0.5, label=f"{title} {index + 1}")
            for event in metadata.get("experiment_events", [])[1:]:
                axis.axvline(event.get("actual_start_monotonic_seconds", 0), color="black", alpha=0.25, linewidth=0.7)
            axis.set_ylabel("Raw value\n（物理單位未確認）")
            axis.set_title(title); axis.grid(alpha=0.2); axis.legend(ncol=3, fontsize=8)
        axes[-1].set_xlabel("Aux sample-relative time（秒；僅作 host-side segment 粗略對照）")
        figure.suptitle("Motion Raw：不可解讀為與 EEG sample-level 精確同步")
        figure.tight_layout()
        path = output / "motion-segment-context.png"; figure.savefig(path, dpi=150); plt.close(figure); paths.append(path)
    return paths


def analyze_capture(output_directory: Path) -> tuple[Path, dict[str, object]]:
    """離線讀取既有品質診斷 session；不連線、不修改 NPZ。"""
    metadata = json.loads((output_directory / "capture.json").read_text(encoding="utf-8"))
    with np.load(output_directory / "raw-board-data.npz", allow_pickle=False) as source:
        arrays = {int(key.removeprefix("preset_")): source[key].copy() for key in source.files}
    descriptors = metadata["BrainFlow descriptors"]
    quality = analyze_eeg_quality(arrays[0], descriptors["0"])
    rate = float(descriptors["0"]["sampling_rate"])
    events = {item["name"]: item for item in metadata.get("experiment_events", [])}
    # 早期診斷檔以 still_again 命名最後一段；只在讀取 metadata 時相容，Raw Data 不變更。
    if "recovery_still" not in events and "still_again" in events:
        events["recovery_still"] = events["still_again"]
    segments = _segment_eeg_metrics(arrays[0], descriptors["0"], events)
    comparison = {"status": "INVALID", "reason": "缺少睜眼或閉眼 host-side event metadata。"}
    if {"eyes_open_still", "eyes_closed_still"} <= set(segments):
        open_quality = segments["eyes_open_still"]["quality_gate"]
        closed_quality = segments["eyes_closed_still"]["quality_gate"]
        if open_quality["psd_comparison_eligible"] and closed_quality["psd_comparison_eligible"]:
            comparison = {"status": "VALID", "eyes_open": analyze_eeg(_window(arrays[0], rate, 0, 30), descriptors["0"]),
                          "eyes_closed": analyze_eeg(_window(arrays[0], rate, 30, 60), descriptors["0"]),
                          "interpretation_limit": "僅為 Raw EEG → PSD → Alpha 的 sanity check；不推定睡眠、心理狀態或 EEG 完全正常。"}
        else:
            comparison = {"status": "INVALID", "reason": "睜眼或閉眼區段的品質 gate 非 PASS；Raw Data 已保留，未產生生理結論。",
                          "eyes_open_status": open_quality["status"], "eyes_closed_status": closed_quality["status"]}
    report = {"capture_metadata": metadata, "quality": quality, "experiment_segments": segments,
              "segment_mapping_limit": "Segment 起訖來自 host-side monotonic event metadata；以 Preset 0 descriptor sampling rate 換成 sample-relative index，僅供區段比較，不主張裝置精確時間或跨 Preset sample-level 同步。",
              "sensitivity_analysis_limit": "100、250、500、1000 µV 僅用於了解相鄰差值分布；正式品質分類仍只使用既有 500 µV project diagnostic heuristic。",
              "eyes_open_vs_closed_psd": comparison,
              "motion_segment_summary": _motion_segment_summary(arrays, descriptors, events),
              "motion_limit": "Motion 僅可依 host-side 實驗階段作粗略對照；Phase 2 canonical timeline 仍為 PARTIAL，未宣稱 sample-level 精確同步。"}
    report_path = output_directory / "quality-report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=_json_default), encoding="utf-8")
    _plot_quality(arrays, descriptors, metadata, report, output_directory)
    return report_path, report


def main() -> int:
    parser = ChineseArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="診斷輸出資料夾")
    parser.add_argument("--interval", type=float, default=1, help="讀取 BrainFlow Buffer 間隔秒數，預設 1")
    parser.add_argument("--timeout", type=int, default=15, help="BLE 探索逾時秒數，預設 15")
    parser.add_argument("--analyze", action="store_true", help="只離線分析既有品質診斷資料，不連線 Athena")
    args = parser.parse_args()
    configure_logging()
    if args.analyze:
        path, _ = analyze_capture(args.output)
        print(f"EEG 品質離線分析完成：{path}")
    else:
        print("即將開始 90 秒 EEG 品質實驗。請依每段中文提示操作；Raw Data 不會被修改。")
        path = capture(args.output, args.interval, args.timeout)
        print(f"EEG 品質實驗擷取與分析完成：{path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
