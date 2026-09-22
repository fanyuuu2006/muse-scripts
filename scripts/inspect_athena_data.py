"""擷取或讀取短時 Athena Raw Data，輸出中文統計與原始波形圖。"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
import time

import numpy as np
from brainflow.board_shim import BoardIds, BoardShim

from muse_sleep.cli import ChineseArgumentParser, configure_logging
from muse_sleep.device import DeviceSession
from muse_sleep.inspection import inspection_report, load_npz, save_plots, write_report

logger = logging.getLogger(__name__)


def _descriptions() -> dict[int, dict[str, object]]:
    """讀取官方 runtime descriptor，讓 channel row 永遠以 Board metadata 為準。"""
    descriptions = {}
    for preset in BoardShim.get_board_presets(BoardIds.MUSE_S_ATHENA_BOARD):
        description = BoardShim.get_board_descr(BoardIds.MUSE_S_ATHENA_BOARD, preset)
        description["sampling_rate"] = int(BoardShim.get_sampling_rate(BoardIds.MUSE_S_ATHENA_BOARD, preset))
        descriptions[preset] = description
    return descriptions


def capture_live(duration: float, interval: float, timeout: float) -> tuple[dict[int, np.ndarray], dict[int, dict[str, object]], dict[str, object]]:
    """只為學習檢視擷取短時資料；以定期取出 Buffer 避免持續累積。"""
    if not 1 <= duration <= 30:
        raise ValueError("即時檢視的 duration 必須介於 1 到 30 秒")
    descriptions = _descriptions()
    chunks = {preset: [] for preset in descriptions}
    recording_start = datetime.now(timezone.utc).isoformat()
    with DeviceSession(BoardIds.MUSE_S_ATHENA_BOARD, timeout=timeout) as device:
        capacity = max(int(item["sampling_rate"]) for item in descriptions.values()) * 35
        device.start_stream(capacity)
        start = time.monotonic()
        logger.info("正在擷取 %.0f 秒學習用 Raw Data；不會修改現有正式錄製流程", duration)
        while time.monotonic() - start < duration:
            time.sleep(min(interval, duration - (time.monotonic() - start)))
            for preset in descriptions:
                block = device.board.get_board_data(preset=preset)
                if block.shape[1]:
                    chunks[preset].append(block.copy())
        device.stop_stream()
        for preset in descriptions:
            block = device.board.get_board_data(preset=preset)
            if block.shape[1]:
                chunks[preset].append(block.copy())
    arrays = {preset: np.concatenate(parts, axis=1) if parts else np.empty((int(descriptions[preset]["num_rows"]), 0)) for preset, parts in chunks.items()}
    metadata = {"來源": "即時短時診斷", "開始時間": recording_start, "duration_seconds": duration}
    return arrays, descriptions, metadata


def print_summary(report: dict[str, object]) -> None:
    """輸出給初學者閱讀的統計摘要。"""
    print("\n" + "=" * 56)
    print("Muse S Athena Raw Data 檢視結果")
    print("=" * 56)
    print("說明：圖表採用 sample-relative 時間；Raw Timestamp 與封包計數器未被修改。")
    for preset, item in report["Preset"].items():
        print(f"\nPreset {preset}：{item['name']}；取樣率：{item['sampling_rate']} Hz；Samples：{item['sample_count']:,}")
        for channel in item["channels"]:
            stats = channel["statistics"]
            print(
                f"  Row {channel['row']:>2}｜{channel['chinese_name']}｜{channel['brainflow_name']}｜"
                f"有限值 {stats['finite']:,}/{stats['sample_count']:,}｜"
                f"最小 {stats['min']}｜最大 {stats['max']}｜平均 {stats['mean']}｜"
                f"標準差 {stats['standard_deviation']}｜有變化：{'是' if stats['has_variation'] else '否'}"
            )


def main() -> int:
    parser = ChineseArgumentParser(description="檢視 Muse S Athena 的短時 Raw Data 與原始波形，不做睡眠分析。")
    parser.add_argument("--input", type=Path, help="既有 raw-board-data.npz；指定後不連接裝置")
    parser.add_argument("--duration", type=float, default=15, help="即時擷取秒數，範圍 1–30，預設 15")
    parser.add_argument("--interval", type=float, default=1, help="從 BrainFlow Buffer 取出資料的秒數，預設 1")
    parser.add_argument("--timeout", type=float, default=15, help="搜尋 Athena 的逾時秒數，預設 15")
    parser.add_argument("--output", type=Path, default=Path("docs/diagnostics/athena-viewer"), help="輸出資料夾")
    args = parser.parse_args()
    configure_logging()
    descriptions = _descriptions()
    if args.input:
        arrays = load_npz(args.input)
        metadata = {"來源": str(args.input), "說明": "讀取既有 Raw Data，未連接或修改裝置。"}
    else:
        arrays, descriptions, metadata = capture_live(args.duration, args.interval, args.timeout)
    missing = sorted(set(descriptions) - set(arrays))
    if missing:
        raise ValueError(f"輸入資料缺少 Preset：{missing}")
    args.output.mkdir(parents=True, exist_ok=True)
    report = inspection_report(arrays, descriptions)
    report["診斷中繼資料"] = metadata
    write_report(report, args.output)
    paths = save_plots(arrays, descriptions, args.output)
    print_summary(report)
    print("\n已輸出：")
    print(f"- {args.output / 'inspection-report.json'}")
    for path in paths:
        print(f"- {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
