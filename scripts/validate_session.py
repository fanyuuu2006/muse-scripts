"""驗證 Canonical Raw Session 的 storage schema 與磁碟完整性。"""

from __future__ import annotations

from pathlib import Path

from muse_sleep.cli import ChineseArgumentParser, configure_logging
from muse_sleep.storage import validate_session


def _summary(result: dict[str, object]) -> str:
    """輸出人可讀的 storage integrity 結果，不混入 EEG 或 Timestamp 生理判讀。"""
    lines = ["=" * 40, "Raw Session 儲存完整性驗證", "=" * 40,
             f"狀態：{result['status']}", f"Session 狀態：{result['session_state']}",
             "各 Preset："]
    for preset, report in sorted(result["presets"].items(), key=lambda item: int(item[0])):
        lines.append(f"- Preset {preset}：{report['chunk_count']:,} 個 chunks；"
                     f"實際 {report['actual_sample_count']:,} Samples；"
                     f"可恢復至 Sample {report['recoverable_until_sample_exclusive']:,}")
    if result["warnings"]:
        lines.extend(["警告：", *[f"- {item}" for item in result["warnings"]]])
    if result["errors"]:
        lines.extend(["錯誤：", *[f"- {item}" for item in result["errors"]]])
    lines.append("本工具只驗證 storage schema、檔案、chunk sequence 與 checksum；不判讀 EEG 品質或 Timestamp 生理意義。")
    return "\n".join(lines)


def main() -> int:
    parser = ChineseArgumentParser(description=__doc__)
    parser.add_argument("session", type=Path, help="Canonical Raw Session 資料夾")
    args = parser.parse_args()
    configure_logging()
    result = validate_session(args.session)
    print(_summary(result))
    return 1 if result["status"] == "FAIL" else 0


if __name__ == "__main__":
    raise SystemExit(main())
