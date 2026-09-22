"""對既有 Athena Preset 0 Raw EEG 做教學用 PSD 與頻帶功率探索。"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from brainflow.board_shim import BoardIds, BoardShim

from muse_sleep.cli import ChineseArgumentParser, configure_logging
from muse_sleep.eeg_bands import BANDS, analyze_eeg
from muse_sleep.inspection import configure_chinese_plot_font, load_npz, plot_window


def save_plots(data: np.ndarray, description: dict[str, object], report: dict[str, object], output: Path) -> list[Path]:
    """輸出 Raw EEG 與 PSD 圖；頻譜計算不回寫或過濾輸入資料。"""
    import matplotlib
    matplotlib.use("Agg")
    configure_chinese_plot_font(matplotlib)
    import matplotlib.pyplot as plt

    output.mkdir(parents=True, exist_ok=True)
    rate = float(description["sampling_rate"])
    rows, names = description["eeg_channels"], description["eeg_names"]
    if isinstance(names, str):
        names = names.split(",")
    plot_data, time = plot_window(data, rate)
    figure, axes = plt.subplots(len(rows), 1, figsize=(12, 2.3 * len(rows)), sharex=True)
    for axis, row, name in zip(np.atleast_1d(axes), rows, names):
        axis.plot(time, plot_data[int(row)], linewidth=0.6)
        axis.set_ylabel(f"{name}\nµV")
        axis.grid(alpha=0.25)
    np.atleast_1d(axes)[-1].set_xlabel("Sample-relative time（秒；非裝置精確時間）")
    figure.suptitle(f"EEG 原始波形（前 {time[-1]:.1f} 秒；PSD 仍使用完整輸入）")
    figure.tight_layout()
    raw_path = output / "eeg-band-input-raw.png"
    figure.savefig(raw_path, dpi=150)
    plt.close(figure)

    figure, axes = plt.subplots(len(rows), 1, figsize=(12, 2.3 * len(rows)), sharex=True)
    for axis, name in zip(np.atleast_1d(axes), names):
        channel = report["channels"][str(name)]
        axis.semilogy(channel["frequencies"], channel["psd"], linewidth=0.8)
        for band, (low, high) in BANDS.items():
            axis.axvspan(low, high, alpha=0.10, label=band)
        axis.set_xlim(0.5, 45)
        axis.set_ylabel(f"{name}\nµV²/Hz")
        axis.grid(alpha=0.25)
    np.atleast_1d(axes)[0].legend(ncol=5, fontsize=8)
    np.atleast_1d(axes)[-1].set_xlabel("頻率（Hz，1 Hz = 每秒一個週期）")
    figure.suptitle("探索性 Welch PSD（0.5–45 Hz；非醫療或睡眠判讀）")
    figure.tight_layout()
    psd_path = output / "eeg-psd.png"
    figure.savefig(psd_path, dpi=150)
    plt.close(figure)
    return [raw_path, psd_path]


def main() -> int:
    parser = ChineseArgumentParser(description="從既有 Athena Preset 0 Raw EEG 產生教學用 PSD 與頻帶功率。")
    parser.add_argument("--input", type=Path, required=True, help="inspect_athena_data.py 或既有診斷產生的 raw-board-data.npz")
    parser.add_argument("--output", type=Path, default=Path("docs/diagnostics/eeg-bands"), help="圖表與報告輸出資料夾")
    args = parser.parse_args()
    configure_logging()
    arrays = load_npz(args.input)
    description = BoardShim.get_board_descr(BoardIds.MUSE_S_ATHENA_BOARD, 0)
    description["sampling_rate"] = int(BoardShim.get_sampling_rate(BoardIds.MUSE_S_ATHENA_BOARD, 0))
    report = analyze_eeg(arrays[0], description)
    args.output.mkdir(parents=True, exist_ok=True)
    paths = save_plots(arrays[0], description, report, args.output)
    json_report = {
        "說明": "這是探索性頻譜分析。分析副本僅移除 PSD 分段平均值；Raw Data 未被改寫。",
        "頻帶定義": {name: list(bounds) for name, bounds in BANDS.items()},
        "relative_power 分母": "同一 channel 的 0.5–45 Hz PSD 積分",
        "channels": {name: {key: value for key, value in item.items() if key not in {"frequencies", "psd"}} for name, item in report["channels"].items()},
    }
    path = args.output / "eeg-band-report.json"
    path.write_text(json.dumps(json_report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\nEEG 頻帶探索結果（不是睡眠分期或心理狀態判定）")
    for name, item in report["channels"].items():
        values = "、".join(f"{band}={power:.3g} µV²" for band, power in item["absolute_power_uV2"].items())
        print(f"- {name}：{values}")
    print(f"\n已輸出：\n- {path}")
    for image in paths:
        print(f"- {image}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
