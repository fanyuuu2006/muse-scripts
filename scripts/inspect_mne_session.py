"""將 Canonical Raw Session 的 Preset 0 建立為 MNE RawArray 並輸出轉換摘要。"""

from __future__ import annotations

from pathlib import Path

from muse_sleep.cli import ChineseArgumentParser
from muse_sleep.mne_conversion import raw_session_to_mne


def main() -> int:
    parser = ChineseArgumentParser(description=__doc__)
    parser.add_argument("session", type=Path, help="Canonical Raw Session 資料夾")
    parser.add_argument("--without-montage", action="store_true", help="不設定標準 montage；預設在名稱可匹配時設定")
    args = parser.parse_args()
    raw, report = raw_session_to_mne(args.session, set_montage=not args.without_montage)
    print("=" * 40)
    print("Canonical Raw Session → MNE RawArray 轉換摘要")
    print("=" * 40)
    print(f"來源 Session：{report['source_session_id']}")
    print(f"Preset：{report['preset']} / {report['preset_name']}")
    print(f"EEG 通道：{', '.join(raw.ch_names)}")
    print(f"Samples：{raw.n_times:,}")
    print(f"取樣率：{raw.info['sfreq']:g} Hz")
    print(f"持續時間：{report['duration_seconds']:.3f} 秒")
    print(f"輸入單位：{report['input_unit']}；MNE 單位：{report['mne_unit']}")
    print(f"Montage：{report['montage']}")
    print(f"時間軸：{report['timeline_mode']}")
    print(f"限制：{report['timeline_limit']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
