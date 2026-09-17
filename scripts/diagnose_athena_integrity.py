"""擷取短期 Athena 診斷資料，保留 Raw Board rows、Chunk 邊界與時間資訊。

這不是正式 Storage Phase：輸出只供 Timestamp 與 package counter 根因分析，
不會修改任何 Sample，也不是正式 recording session 格式。
"""

import argparse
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


def _json_default(value):
    """保留 runtime descriptor 數值語意，同時支援 BrainFlow 回傳的 NumPy scalar。"""
    if isinstance(value, np.generic):
        return value.item()
    raise TypeError(f"無法序列化的診斷 metadata 型別：{type(value).__name__}")


def _quantiles(values):
    if not values.size:
        return None
    return {
        "最小值": float(np.min(values)), "最大值": float(np.max(values)),
        "平均值": float(np.mean(values)), "中位數": float(np.median(values)),
        "p95": float(np.percentile(values, 95)), "p99": float(np.percentile(values, 99)),
        "p99.9": float(np.percentile(values, 99.9)),
    }


def _runs(indices):
    """把相鄰事件合併，避免數千筆 duplicate 位置淹沒診斷報告。"""
    if not len(indices):
        return []
    result = []
    start = previous = int(indices[0])
    for value in indices[1:]:
        value = int(value)
        if value != previous + 1:
            result.append((start, previous))
            start = value
        previous = value
    result.append((start, previous))
    return result


def _value_runs(values):
    """摘要相鄰相同 counter 的 run；同 payload 多 Sample 時這是預期現象。"""
    if not len(values):
        return [], 0
    lengths, seen, repeated_after_break = [], set(), 0
    previous = int(values[0])
    length = 1
    seen.add(previous)
    for value in values[1:]:
        value = int(value)
        if value == previous:
            length += 1
            continue
        lengths.append(length)
        if value in seen:
            repeated_after_break += 1
        seen.add(value)
        previous, length = value, 1
    lengths.append(length)
    return lengths, repeated_after_break


def _boundary_distance(index, boundary_starts):
    if not boundary_starts:
        return None
    return min(abs(index - boundary) for boundary in boundary_starts)


def _event_examples(indices, deltas, timestamps, counters, boundary_starts, limit=20):
    examples = []
    for index in indices[:limit]:
        index = int(index)
        examples.append({
            "目前 Sample index": index + 1,
            "前一筆 Timestamp": float(timestamps[index]),
            "目前 Timestamp": float(timestamps[index + 1]),
            "delta 秒": float(deltas[index]),
            "前一筆 package counter": int(counters[index]),
            "目前 package counter": int(counters[index + 1]),
            "package counter 是否前進": bool(counters[index + 1] != counters[index]),
            "距最近 Chunk 起點的 Sample 距離": _boundary_distance(index + 1, boundary_starts),
        })
    return examples


def analyze_preset(data, description, chunks):
    """只分析原始副本，保留 duplicate、倒退與 Gap，不排序、不補值。"""
    timestamp_row = description["timestamp_channel"]
    counter_row = description["package_num_channel"]
    timestamps = data[timestamp_row]
    counters = np.rint(data[counter_row]).astype(np.int64)
    deltas = np.diff(timestamps)
    threshold = 3 / description["sampling_rate"]
    duplicate_indices = np.flatnonzero(deltas == 0)
    backwards_indices = np.flatnonzero(deltas < 0)
    gap_indices = np.flatnonzero(deltas > threshold)
    boundary_starts = [chunk["Sample 起點"] for chunk in chunks if chunk["Sample 起點"]]
    counter_changed = counters[1:] != counters[:-1]
    packet_indices = counters >> 8
    packet_changes = np.flatnonzero(packet_indices[1:] != packet_indices[:-1])
    packet_deltas = ((packet_indices[1:] - packet_indices[:-1]) & 0xFFFF)[packet_changes]
    packet_previous = packet_indices[:-1][packet_changes]
    packet_current = packet_indices[1:][packet_changes]
    counter_run_lengths, counter_repeated_after_break = _value_runs(counters)

    def issue_summary(indices):
        distances = [_boundary_distance(int(index) + 1, boundary_starts) for index in indices]
        at_boundary = sum(distance == 0 for distance in distances)
        near_boundary = sum(distance is not None and distance <= 2 for distance in distances)
        groups = _runs(indices)
        lengths = [end - start + 1 for start, end in groups]
        return {
            "事件數": int(len(indices)),
            "連續事件群組數": len(groups),
            "群組 delta 長度分布": {str(length): lengths.count(length) for length in sorted(set(lengths))},
            "剛好在 Chunk 邊界": int(at_boundary),
            "距 Chunk 邊界兩個 Sample 以內": int(near_boundary),
            "counter 改變": int(np.count_nonzero(counter_changed[indices])),
            "counter 未改變": int(len(indices) - np.count_nonzero(counter_changed[indices])),
            "前 20 個事件": _event_examples(indices, deltas, timestamps, counters, boundary_starts),
        }

    return {
        "名稱": description["name"],
        "取樣率": description["sampling_rate"],
        "Sample 數": int(data.shape[1]),
        "Timestamp channel": timestamp_row,
        "package counter channel": counter_row,
        "Gap 門檻秒": threshold,
        "Timestamp delta 分布秒": _quantiles(deltas),
        "異常 Gap delta 分布秒": _quantiles(deltas[gap_indices]),
        "重複 Timestamp": issue_summary(duplicate_indices),
        "Timestamp 倒退": issue_summary(backwards_indices),
        "異常 Gap": issue_summary(gap_indices),
        "package counter": {
            "最小值": int(counters.min()) if counters.size else None,
            "最大值": int(counters.max()) if counters.size else None,
            "相鄰 Sample counter 改變次數": int(np.count_nonzero(counter_changed)),
            "相鄰 Sample counter 不變次數": int(len(counter_changed) - np.count_nonzero(counter_changed)),
            "相鄰 Sample counter 數值倒退次數": int(np.count_nonzero(counters[1:] < counters[:-1])),
            "唯一 package counter 數": int(len(np.unique(counters))),
            "同一 counter 連續 Sample 數分布": {
                str(length): counter_run_lengths.count(length) for length in sorted(set(counter_run_lengths))
            },
            "counter 離開後再次出現次數": counter_repeated_after_break,
            "packet index 改變次數": int(len(packet_changes)),
            "packet index wrap-around 次數": int(np.count_nonzero(
                (packet_current < packet_previous) & ((packet_previous - packet_current) > 32768))),
            "packet index 遞增一的次數": int(np.count_nonzero(packet_deltas == 1)),
            "packet index 非遞增一的次數": int(np.count_nonzero(packet_deltas != 1)),
            "packet index 模組差值分布": {
                str(value): int(count) for value, count in zip(*np.unique(packet_deltas, return_counts=True))
            },
            "注意": "同一個 payload 產生的多個 Sample 共享 package counter；不能假設每個 Sample counter 都加一。",
        },
        "Chunk": {
            "讀取次數": len(chunks),
            "每次讀取": chunks,
        },
    }


def capture(duration, interval, output_directory, timeout):
    """在有限診斷時間內保留完整 Board rows，以供離線分析。"""
    if not math.isfinite(duration) or not 0 < duration <= 120:
        raise ValueError("診斷時間必須大於 0 且不得超過 120 秒")
    if not math.isfinite(interval) or not 0 < interval <= 5:
        raise ValueError("Chunk 間隔必須介於 0 到 5 秒")

    board_id = BoardIds.MUSE_S_ATHENA_BOARD
    raw_chunks = {preset: [] for preset in BoardShim.get_board_presets(board_id)}
    chunk_records = {preset: [] for preset in raw_chunks}
    descriptions = {}
    output_directory.mkdir(parents=True, exist_ok=True)

    with DeviceSession(board_id, timeout=timeout) as device:
        for preset in raw_chunks:
            description = BoardShim.get_board_descr(board_id, preset)
            description["sampling_rate"] = device.board.get_board_sampling_rate(preset)
            descriptions[preset] = description
        # BrainFlow descriptor 可能以浮點數表示取樣率；Buffer API 則要求整數容量。
        capacity = int(max(item["sampling_rate"] for item in descriptions.values()) * 30)
        device.start_stream(capacity)
        caller_window_start = time.monotonic()
        recording_start = datetime.now(timezone.utc).isoformat()
        logger = logging.getLogger(__name__)
        logger.info("正在擷取診斷 Raw Board Data；不會修改或永久保存正式 Session")
        while time.monotonic() - caller_window_start < duration:
            time.sleep(min(interval, duration - (time.monotonic() - caller_window_start)))
            for preset in raw_chunks:
                before = time.monotonic()
                data = device.board.get_board_data(preset=preset)
                after = time.monotonic()
                if data.shape[1]:
                    start = sum(chunk.shape[1] for chunk in raw_chunks[preset])
                    raw_chunks[preset].append(data.copy())
                    chunk_records[preset].append({
                        "Sample 起點": start,
                        "Sample 數": int(data.shape[1]),
                        "讀取開始單調秒": before,
                        "讀取結束單調秒": after,
                    })
        caller_window_stop = time.monotonic()
        device.stop_stream()
        for preset in raw_chunks:
            before = time.monotonic()
            data = device.board.get_board_data(preset=preset)
            after = time.monotonic()
            if data.shape[1]:
                start = sum(chunk.shape[1] for chunk in raw_chunks[preset])
                raw_chunks[preset].append(data.copy())
                chunk_records[preset].append({
                    "Sample 起點": start, "Sample 數": int(data.shape[1]),
                    "讀取開始單調秒": before, "讀取結束單調秒": after,
                    "停止後排空 Buffer": True,
                })
        recording_end = datetime.now(timezone.utc).isoformat()

    capture_metadata = {
        "用途": "Phase 2 Timestamp／package counter 診斷；不是正式 Storage 格式。",
        "Board ID": int(board_id), "recording_start": recording_start, "recording_end": recording_end,
        "呼叫端測量時間秒": caller_window_stop - caller_window_start,
        "讀取間隔秒": interval, "BrainFlow descriptors": {str(key): value for key, value in descriptions.items()},
        "Chunk": {str(key): value for key, value in chunk_records.items()},
    }
    # 先保存 Chunk 邊界，讓後續分析即使中斷也能區分讀取邊界與資料本身的行為。
    (output_directory / "capture.json").write_text(
        json.dumps(capture_metadata, indent=2, ensure_ascii=False, default=_json_default), encoding="utf-8")
    arrays = {f"preset_{preset}": np.concatenate(chunks, axis=1) for preset, chunks in raw_chunks.items()}
    with tempfile.NamedTemporaryFile(dir=output_directory, suffix=".npz", delete=False) as temporary:
        np.savez_compressed(temporary, **arrays)
        raw_path = Path(temporary.name)
    final_raw = output_directory / "raw-board-data.npz"
    raw_path.replace(final_raw)
    report_path, report = analyze_capture(output_directory)
    return final_raw, report_path, capture_metadata | {"分析": report}


def analyze_capture(output_directory):
    """離線分析既有診斷 Raw Data；不建立 BLE 連線，也不改寫 NPZ。"""
    capture_path = output_directory / "capture.json"
    raw_path = output_directory / "raw-board-data.npz"
    capture_metadata = json.loads(capture_path.read_text(encoding="utf-8"))
    arrays = np.load(raw_path)
    report = {}
    for preset_text, description in capture_metadata["BrainFlow descriptors"].items():
        preset = int(preset_text)
        report[preset_text] = analyze_preset(
            arrays[f"preset_{preset}"], description, capture_metadata["Chunk"][preset_text])
    report_path = output_directory / "report.json"
    report_path.write_text(json.dumps({"擷取": capture_metadata, "分析": report}, indent=2, ensure_ascii=False,
                                      default=_json_default),
                           encoding="utf-8")
    return report_path, report


def main():
    parser = ChineseArgumentParser(description=__doc__)
    parser.add_argument("--duration", type=float, default=60, help="診斷擷取秒數，預設 60，最大 120")
    parser.add_argument("--interval", type=float, default=1, help="讀取 BrainFlow Buffer 的間隔秒數，預設 1")
    parser.add_argument("--timeout", type=int, default=15, help="BLE 探索逾時秒數，預設 15")
    parser.add_argument("--output", type=Path, required=True, help="診斷輸出目錄")
    parser.add_argument("--analyze", action="store_true", help="只離線分析既有 NPZ 與 capture.json，不連線裝置")
    args = parser.parse_args()
    configure_logging()
    if args.analyze:
        report_path, _ = analyze_capture(args.output)
        print(f"離線分析完成：分析報告：{report_path}")
    else:
        raw_path, report_path, metadata = capture(args.duration, args.interval, args.output, args.timeout)
        print("診斷擷取完成："
              f"呼叫端測量時間 {metadata['呼叫端測量時間秒']:.3f} 秒；"
              f"Raw Board Data：{raw_path}；分析報告：{report_path}")


if __name__ == "__main__":
    main()
