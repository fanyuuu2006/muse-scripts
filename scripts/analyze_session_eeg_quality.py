"""離線分析 Canonical Raw Session 的 Athena Preset 0 EEG 品質，不連線裝置也不修改 Raw Data。"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from muse_sleep.cli import ChineseArgumentParser
from muse_sleep.eeg_quality import EEG_BOUNDARY_MAX_UV, analyze_eeg_quality
from muse_sleep.inspection import configure_chinese_plot_font, sample_relative_time
from muse_sleep.storage import RawSession


def _json_default(value: object) -> object:
    """將 NumPy scalar 寫成可攜的 JSON 數值。"""
    if isinstance(value, np.generic):
        return value.item()
    raise TypeError(f"無法序列化 {type(value).__name__}")


def _eeg_names(descriptor: dict[str, object]) -> list[str]:
    """從 runtime descriptor 讀取 EEG 名稱，避免在分析端寫死 row index。"""
    names = descriptor.get("eeg_names", [])
    return names.split(",") if isinstance(names, str) else [str(name) for name in names]


def _window_metrics(data: np.ndarray, descriptor: dict[str, object], width: int) -> list[dict[str, object]]:
    """以固定 sample 視窗量化異常比例，讓圖表選擇可重現而非人工挑選。"""
    records: list[dict[str, object]] = []
    for start in range(0, data.shape[1], width):
        end = min(start + width, data.shape[1])
        quality = analyze_eeg_quality(data[:, start:end], descriptor)
        channels = quality["channels"]
        boundary = float(np.mean([item["boundary_values"]["combined_ratio"] for item in channels.values()]))
        jumps = float(np.mean([item["extreme_jumps"]["ratio"] for item in channels.values()]))
        flatline = float(np.mean([item["flatline"]["ratio"] for item in channels.values()]))
        records.append({"start_sample_index": start, "end_sample_index_exclusive": end,
                        "boundary_ratio_mean": boundary, "jump_ratio_mean": jumps,
                        "flatline_ratio_mean": flatline,
                        "combined_abnormal_ratio": boundary + jumps + flatline})
    return records


def _select_windows(records: list[dict[str, object]]) -> dict[str, dict[str, object]]:
    """固定選取最高 boundary、最高 jump 與最低總異常比例的三段視窗。"""
    if not records:
        return {}
    return {
        "相對穩定視窗（最低總異常比例）": min(records, key=lambda item: (item["combined_abnormal_ratio"], item["start_sample_index"])),
        "boundary 較多視窗（最高平均比例）": max(records, key=lambda item: (item["boundary_ratio_mean"], -item["start_sample_index"])),
        "大幅跳變較多視窗（最高平均比例）": max(records, key=lambda item: (item["jump_ratio_mean"], -item["start_sample_index"])),
    }


def _plot(data: np.ndarray, descriptor: dict[str, object], report: dict[str, object], output: Path) -> list[Path]:
    """繪製 Raw 全段、boundary 參考線與演算法選取的短視窗；不變更資料。"""
    import matplotlib
    matplotlib.use("Agg")
    configure_chinese_plot_font(matplotlib)
    import matplotlib.pyplot as plt

    rows = [int(row) for row in descriptor["eeg_channels"]]
    names = _eeg_names(descriptor)
    rate = float(descriptor["sampling_rate"])
    time_axis = sample_relative_time(data.shape[1], rate)
    paths: list[Path] = []

    figure, axes = plt.subplots(len(rows), 1, figsize=(14, 10), sharex=True)
    for axis, row, name in zip(axes, rows, names):
        axis.plot(time_axis, data[row], linewidth=0.4)
        axis.set_ylabel(f"{name}\nµV")
        axis.grid(alpha=0.2)
    axes[-1].set_xlabel("Preset 0 sample-relative time（秒；非裝置精確時間）")
    figure.suptitle("Athena Preset 0 Raw EEG：全段資料，未過濾或修正")
    figure.tight_layout()
    path = output / "eeg-quality-session-full.png"; figure.savefig(path, dpi=150); plt.close(figure); paths.append(path)

    figure, axes = plt.subplots(len(rows), 1, figsize=(14, 10), sharex=True)
    for axis, row, name in zip(axes, rows, names):
        axis.plot(time_axis, data[row], linewidth=0.35, color="0.45")
        axis.axhline(0, color="tab:blue", linewidth=0.8, label="0 µV parser boundary")
        axis.axhline(EEG_BOUNDARY_MAX_UV, color="tab:red", linewidth=0.8, label="6601.208791 µV parser boundary")
        axis.set_ylabel(f"{name}\nµV")
        axis.grid(alpha=0.2)
    axes[0].legend(fontsize=8)
    axes[-1].set_xlabel("Preset 0 sample-relative time（秒；非裝置精確時間）")
    figure.suptitle("Raw EEG 與 14-bit parser 可表示 boundary 參考線")
    figure.tight_layout()
    path = output / "eeg-quality-session-boundaries.png"; figure.savefig(path, dpi=150); plt.close(figure); paths.append(path)

    selections = report["algorithmic_window_selection"]
    figure, axes = plt.subplots(len(rows), len(selections), figsize=(18, 10), squeeze=False)
    for column, (label, record) in enumerate(selections.items()):
        start, end = int(record["start_sample_index"]), int(record["end_sample_index_exclusive"])
        local_time = sample_relative_time(end - start, rate)
        for row_index, (row, name) in enumerate(zip(rows, names)):
            axis = axes[row_index, column]
            axis.plot(local_time, data[row, start:end], linewidth=0.45)
            axis.axhline(0, color="tab:blue", linewidth=0.5)
            axis.axhline(EEG_BOUNDARY_MAX_UV, color="tab:red", linewidth=0.5)
            if row_index == 0:
                axis.set_title(f"{label}\n樣本 {start}–{end - 1}", fontsize=9)
            if column == 0:
                axis.set_ylabel(f"{name}\nµV")
            axis.grid(alpha=0.2)
    figure.suptitle("由固定規則選出的短視窗；僅供比較資料模式")
    figure.tight_layout()
    path = output / "eeg-quality-session-windows.png"; figure.savefig(path, dpi=150); plt.close(figure); paths.append(path)
    return paths


def analyze_session(session_directory: Path, output_directory: Path) -> tuple[Path, dict[str, object]]:
    """讀取 Canonical Session 的 Preset 0，產生可重現的品質報告與圖表。"""
    session = RawSession(session_directory)
    descriptor = session.metadata["descriptors"].get("0")
    if not isinstance(descriptor, dict):
        raise ValueError("Canonical Session 缺少 Preset 0 runtime descriptor")
    data = session.load_preset(0)
    if data.shape[1] == 0:
        raise ValueError("Canonical Session 的 Preset 0 沒有可分析的 Samples")
    original_bytes = data.tobytes()
    quality = analyze_eeg_quality(data, descriptor)
    if data.tobytes() != original_bytes:
        raise RuntimeError("EEG 品質分析不應修改已重新載入的 Raw Data")
    rate = float(descriptor["sampling_rate"])
    records = _window_metrics(data, descriptor, max(1, int(round(rate))))
    report: dict[str, object] = {
        "analysis_kind": "Canonical Session 離線 EEG 品質診斷",
        "session_path": str(session_directory),
        "session_id": session.metadata.get("session_id"),
        "raw_data_immutability": "分析只讀取 reloaded matrix；未排序、去重、插值、重採樣、過濾或修改任何 Raw Sample。",
        "source_facts": quality["source_facts"],
        "diagnostic_heuristic": quality["diagnostic_heuristic"],
        "unconfirmed_interpretation": quality["unconfirmed_interpretation"],
        "descriptor": descriptor,
        "quality": quality,
        "window_selection_rule": "將 Preset 0 依 descriptor sampling rate 切成約 1 秒的 sample-relative 視窗；選擇最低總異常比例、最高 boundary 平均比例與最高 jump 平均比例的視窗。",
        "algorithmic_window_selection": _select_windows(records),
        "recording_context_limit": "此 session 是 Live Monitor smoke test。使用者動作未以可驗證 marker 或 host-side event metadata 保存，不能精確把個別 Sample 對應到眨眼或轉頭。",
        "timeline_limit": session.metadata.get("timeline_limit"),
    }
    output_directory.mkdir(parents=True, exist_ok=True)
    report["figures"] = [str(path) for path in _plot(data, descriptor, report, output_directory)]
    report_path = output_directory / "quality-report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=_json_default), encoding="utf-8")
    return report_path, report


def main() -> int:
    parser = ChineseArgumentParser(description=__doc__)
    parser.add_argument("session", type=Path, help="Canonical Raw Session 資料夾")
    parser.add_argument("--output", type=Path, help="分析結果資料夾；預設為 session 下的 eeg-quality-analysis")
    args = parser.parse_args()
    output = args.output or args.session / "eeg-quality-analysis"
    path, report = analyze_session(args.session, output)
    print(f"EEG 品質離線分析完成：{path}")
    for name, channel in report["quality"]["channels"].items():
        print(f"{name}：{channel['status']}；boundary {channel['boundary_values']['combined_ratio']:.2%}；"
              f"flatline {channel['flatline']['ratio']:.2%}；jump {channel['extreme_jumps']['ratio']:.2%}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
