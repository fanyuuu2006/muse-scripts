"""驗證 Athena 各 Preset 的 sample-index timeline 與 host monotonic clock 的長時間漂移。

此工具是 Phase 2 診斷，不是正式 Storage Phase。它保留原始 Board rows、
BrainFlow Timestamp、package counter 與 Chunk 的 host 時間，用於事後重建與稽核。
不排序、去重、補值、刪除或重新取樣任何 Sample。
"""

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
from diagnose_athena_integrity import _json_default


def _fit_timeline(checkpoints, sampling_rate):
    """以累積 Sample 與 host monotonic read-end 時間估計有效 rate，不改動資料。"""
    if len(checkpoints) < 3:
        return None
    samples = np.asarray([point["累積 Sample 數"] for point in checkpoints], dtype=float)
    host = np.asarray([point["host monotonic read-end 秒"] for point in checkpoints], dtype=float)
    nominal_seconds = samples / sampling_rate
    slope, intercept = np.polyfit(nominal_seconds, host, 1)
    predicted = slope * nominal_seconds + intercept
    residuals = host - predicted
    first = checkpoints[0]
    last = checkpoints[-1]
    sample_elapsed = (last["累積 Sample 數"] - first["累積 Sample 數"]) / sampling_rate
    host_elapsed = last["host monotonic read-end 秒"] - first["host monotonic read-end 秒"]
    return {
        "分析 checkpoint 數": len(checkpoints),
        "第一個 checkpoint 累積 Sample 數": first["累積 Sample 數"],
        "最後 checkpoint 累積 Sample 數": last["累積 Sample 數"],
        "sample-index 相對時間秒": sample_elapsed,
        "host monotonic 相對時間秒": host_elapsed,
        "端點差異秒（sample-index - host）": sample_elapsed - host_elapsed,
        "線性回歸 host/nominal 斜率": float(slope),
        "估計 drift ppm": float((slope - 1.0) * 1_000_000),
        "估計有效取樣率 Hz": float(sampling_rate / slope),
        "回歸殘差最大絕對值秒": float(np.max(np.abs(residuals))),
        "回歸殘差 p95 絕對值秒": float(np.percentile(np.abs(residuals), 95)),
    }


def _segment_fits(checkpoints, sampling_rate):
    """比較前後半段斜率，辨識 drift 是否隨長度改變，而非只看單一全段值。"""
    if len(checkpoints) < 6:
        return {}
    midpoint = (checkpoints[0]["host monotonic read-end 秒"] +
                checkpoints[-1]["host monotonic read-end 秒"]) / 2
    early = [point for point in checkpoints if point["host monotonic read-end 秒"] <= midpoint]
    late = [point for point in checkpoints if point["host monotonic read-end 秒"] > midpoint]
    return {
        "前半段": _fit_timeline(early, sampling_rate),
        "後半段": _fit_timeline(late, sampling_rate),
    }


def analyze_capture(output_directory):
    """離線分析既有 timeline 診斷資料；不連線裝置也不改寫 NPZ。"""
    capture = json.loads((output_directory / "capture.json").read_text(encoding="utf-8"))
    arrays = np.load(output_directory / "raw-board-data.npz")
    preset_reports = {}
    for preset_text, description in capture["BrainFlow descriptors"].items():
        data = arrays[f"preset_{preset_text}"]
        rate = float(description["sampling_rate"])
        checkpoints = capture["Chunk"][preset_text]
        fit = _fit_timeline(checkpoints, rate)
        timestamp_row = description["timestamp_channel"]
        counter_row = description["package_num_channel"]
        preset_reports[preset_text] = {
            "名稱": description["name"],
            "取樣率 Hz": rate,
            "原始 Sample 數": int(data.shape[1]),
            "sample-index 最後 Sample 相對秒": float((data.shape[1] - 1) / rate) if data.shape[1] else None,
            "BrainFlow Timestamp 首末跨度秒": float(data[timestamp_row, -1] - data[timestamp_row, 0])
            if data.shape[1] else None,
            "package counter 起訖": [int(round(data[counter_row, 0])), int(round(data[counter_row, -1]))]
            if data.shape[1] else None,
            "host monotonic 與 sample-index 比較": fit,
            "前後半段比較": _segment_fits(checkpoints, rate),
        }
    reference = preset_reports.get("0", {}).get("host monotonic 與 sample-index 比較")
    cross_preset = {}
    if reference:
        for preset_text, report in preset_reports.items():
            fit = report["host monotonic 與 sample-index 比較"]
            if fit:
                cross_preset[preset_text] = {
                    "相對 Preset 0 的回歸斜率差 ppm": float(
                        (fit["線性回歸 host/nominal 斜率"] /
                         reference["線性回歸 host/nominal 斜率"] - 1.0) * 1_000_000),
                    "端點 sample-index 時間差秒": float(
                        fit["sample-index 相對時間秒"] -
                        reference["sample-index 相對時間秒"]),
                }
    report = {
        "用途": "Phase 2 canonical analysis timeline 長時間診斷；不是正式 Storage 格式。",
        "時間軸定義": {
            "sample-index timeline": "每個 Preset 獨立使用 sample_index / descriptor_sampling_rate；第一筆 index 為 0。",
            "BrainFlow raw timestamp": "完整保留為 provenance/debug；不作為 device sampling clock。",
            "host monotonic clock": "Python time.monotonic()，僅用於量測經過時間與 drift。",
            "wall-clock recording start": "UTC ISO-8601，供事後對應外部事件；不可取代 monotonic duration。",
        },
        "擷取": capture,
        "Preset": preset_reports,
        "Preset 間比較": cross_preset,
        "判讀限制": [
            "Chunk read-end 是資料已進入 BrainFlow Buffer 的上界時間，不是每筆 BLE notification 的到達時間。",
            "回歸可量測長期 rate drift；單一 checkpoint 的殘差仍包含最多一個讀取 interval 的 Buffer 延遲。",
            "本診斷不宣告 PASS；需在至少三次 10–30 分鐘獨立實驗後，依量測結果定義可接受 drift。",
        ],
    }
    report_path = output_directory / "timeline-report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=_json_default), encoding="utf-8")
    return report_path, report


def capture(duration, interval, output_directory, timeout):
    """以固定小 Chunk 排空 Buffer，保留所有原始 Board rows 與時間證據。"""
    if not math.isfinite(duration) or not 600 <= duration <= 1800:
        raise ValueError("timeline 診斷時間必須介於 600 到 1800 秒（10 到 30 分鐘）")
    if not math.isfinite(interval) or not 0 < interval <= 5:
        raise ValueError("Chunk 間隔必須介於 0 到 5 秒")

    board_id = BoardIds.MUSE_S_ATHENA_BOARD
    presets = BoardShim.get_board_presets(board_id)
    raw_chunks = {preset: [] for preset in presets}
    chunks = {preset: [] for preset in presets}
    descriptions = {}
    output_directory.mkdir(parents=True, exist_ok=True)

    with DeviceSession(board_id, timeout=timeout) as device:
        for preset in presets:
            description = BoardShim.get_board_descr(board_id, preset)
            description["sampling_rate"] = float(device.board.get_board_sampling_rate(preset))
            descriptions[preset] = description
        capacity = int(max(item["sampling_rate"] for item in descriptions.values()) * 30)
        device.start_stream(capacity)
        recording_start_monotonic = time.monotonic()
        recording_start = datetime.now(timezone.utc).isoformat()
        logger = logging.getLogger(__name__)
        logger.info("正在執行 %s 分鐘 canonical timeline 診斷；Raw Board Data 僅供本次分析", duration / 60)
        next_progress = 60
        while time.monotonic() - recording_start_monotonic < duration:
            time.sleep(min(interval, duration - (time.monotonic() - recording_start_monotonic)))
            for preset in presets:
                before = time.monotonic()
                data = device.board.get_board_data(preset=preset)
                after = time.monotonic()
                if data.shape[1]:
                    start = sum(chunk.shape[1] for chunk in raw_chunks[preset])
                    raw_chunks[preset].append(data.copy())
                    chunks[preset].append({
                        "Sample 起點": start,
                        "Sample 數": int(data.shape[1]),
                        "累積 Sample 數": start + int(data.shape[1]),
                        "host monotonic read-start 秒": before - recording_start_monotonic,
                        "host monotonic read-end 秒": after - recording_start_monotonic,
                    })
            elapsed = time.monotonic() - recording_start_monotonic
            if elapsed >= next_progress:
                logger.info("已完成 %.0f 分鐘，持續保留原始資料與時間證據", elapsed / 60)
                next_progress += 60
        caller_window_stop = time.monotonic()
        device.stop_stream()
        for preset in presets:
            before = time.monotonic()
            data = device.board.get_board_data(preset=preset)
            after = time.monotonic()
            if data.shape[1]:
                start = sum(chunk.shape[1] for chunk in raw_chunks[preset])
                raw_chunks[preset].append(data.copy())
                chunks[preset].append({
                    "Sample 起點": start, "Sample 數": int(data.shape[1]),
                    "累積 Sample 數": start + int(data.shape[1]),
                    "host monotonic read-start 秒": before - recording_start_monotonic,
                    "host monotonic read-end 秒": after - recording_start_monotonic,
                    "停止後排空 Buffer": True,
                })
        recording_end = datetime.now(timezone.utc).isoformat()

    metadata = {
        "用途": "Phase 2 canonical timeline 長時間診斷；不是正式 Storage 格式。",
        "Board ID": int(board_id),
        "recording_start": recording_start, "recording_end": recording_end,
        "呼叫端測量時間秒": caller_window_stop - recording_start_monotonic,
        "讀取間隔秒": interval,
        "BrainFlow descriptors": {str(key): value for key, value in descriptions.items()},
        "Chunk": {str(key): value for key, value in chunks.items()},
    }
    (output_directory / "capture.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2, default=_json_default), encoding="utf-8")
    arrays = {f"preset_{preset}": np.concatenate(values, axis=1) for preset, values in raw_chunks.items()}
    with tempfile.NamedTemporaryFile(dir=output_directory, suffix=".npz", delete=False) as temporary:
        np.savez_compressed(temporary, **arrays)
        temporary_path = Path(temporary.name)
    temporary_path.replace(output_directory / "raw-board-data.npz")
    return analyze_capture(output_directory)[0]


def main():
    parser = ChineseArgumentParser(description=__doc__)
    parser.add_argument("--duration", type=float, default=600, help="診斷秒數，預設 600；可用範圍 600–1800")
    parser.add_argument("--interval", type=float, default=1, help="讀取 BrainFlow Buffer 的間隔秒數，預設 1")
    parser.add_argument("--timeout", type=int, default=15, help="BLE 探索逾時秒數，預設 15")
    parser.add_argument("--output", type=Path, required=True, help="診斷輸出目錄")
    parser.add_argument("--analyze", action="store_true", help="只離線分析既有診斷資料，不連線 Athena")
    args = parser.parse_args()
    configure_logging()
    if args.analyze:
        report_path, _ = analyze_capture(args.output)
        print(f"timeline 離線分析完成：{report_path}")
    else:
        report_path = capture(args.duration, args.interval, args.output, args.timeout)
        print(f"timeline 診斷擷取完成：{report_path}")


if __name__ == "__main__":
    main()
