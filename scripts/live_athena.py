"""Muse S Athena 的一般使用入口：即時查看並安全保存 Raw Data。"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import uuid

from muse_sleep.cli import ChineseArgumentParser, configure_output
from muse_sleep.storage import validate_session


def default_output() -> Path:
    """產生不覆寫既有 Session 的預設輸出路徑。"""
    session_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
    return Path("data") / "sessions" / session_id


def recorder_command(args: object, output: Path, project: Path) -> list[str]:
    """組合既有 ASCII workaround 指令；不複製其 BrainFlow 套件處理實作。"""
    command = [
        sys.executable, str(project / "scripts" / "diagnose_ascii_path.py"),
        "--recorder", "--user-facing",
        "--drain-interval", str(args.drain_interval),
        "--progress-interval", str(args.progress_interval),
        "--live-window", str(args.live_window),
        "--output", str(output),
    ]
    if not getattr(args, "record_only", False):
        command.append("--live")
    if args.duration is not None:
        command.extend(["--duration", str(args.duration)])
    if args.debug:
        command.append("--debug")
    if not args.record:
        command.append("--discard")
    return command


def _recording_summary(output: Path) -> list[str]:
    """從 finalized metadata 讀取使用者摘要；不載入或改動 Raw chunks。"""
    metadata = json.loads((output / "session.json").read_text(encoding="utf-8"))
    values = metadata["preset_statistics"]
    return [
        f"持續時間：{metadata['actual_runtime_seconds']:.3f} 秒",
        f"EEG Samples：{values['0']['sample_count']:,}",
        f"Motion Samples：{values['1']['sample_count']:,}",
        f"Optical Samples：{values['2']['sample_count']:,}",
    ]


def _validate(output: Path) -> str:
    """執行輕量 storage validation；只檢查檔案與 schema，不判讀訊號品質。"""
    return str(validate_session(output)["status"])


def main() -> int:
    parser = ChineseArgumentParser(description=__doc__)
    parser.add_argument("--duration", type=float, default=None,
                        help="錄製秒數；省略則持續錄製直到 Ctrl+C")
    parser.add_argument("--record", action="store_true", help="同時保存 Canonical Raw Session；預設只即時查看")
    parser.add_argument("--record-only", action="store_true",
                        help="\u50c5\u9304\u88fd Canonical Raw Session\uff1b\u9700\u8207 --record \u4e00\u8d77\u4f7f\u7528\uff0c\u4e0d\u958b\u555f Live Monitor\u3002")
    parser.add_argument("--output", type=Path, default=None,
                        help="Session 輸出資料夾；預設自動建立 data/sessions/<session-id>")
    parser.add_argument("--drain-interval", type=float, default=1,
                        help="進階：排空 Buffer 的秒數，預設 1；一般不需修改")
    parser.add_argument("--progress-interval", type=float, default=30,
                        help="進階：進度顯示秒數，預設 30；一般不需修改")
    parser.add_argument("--live-window", type=float, default=10,
                        help="進階：Live Monitor 顯示最近秒數，預設 10")
    parser.add_argument("--debug", action="store_true", help="顯示完整 application 與 BrainFlow 除錯日誌")
    args = parser.parse_args()
    if args.record_only and not args.record:
        parser.error("--record-only 必須與 --record 一起使用")
    configure_output()
    output = args.output or default_output()
    project = Path(__file__).resolve().parents[1]

    print(("Muse S Athena Raw Recorder" if args.record_only else "Muse S Athena Live Monitor") + "\n" + "=" * 26)
    print("正在搜尋 Muse S Athena…")
    if args.record:
        print(f"Session：{output}")
    else:
        print("模式：Live only，不會建立 Raw Data Session。")
    print("按 Ctrl+C 可安全停止並保存資料。" if args.record else "按 Ctrl+C 或關閉視窗可安全停止。", flush=True)
    process = subprocess.Popen(recorder_command(args, output, project))
    interrupted = False
    while True:
        try:
            returncode = process.wait()
            break
        except KeyboardInterrupt:
            if not interrupted:
                print("\n收到 Ctrl+C；正在等待 Live Session 安全停止…", flush=True)
                interrupted = True
    completed = type("Completed", (), {"returncode": returncode})()
    if completed.returncode not in (0, 130):
        print("✗ 錄製失敗；上方已保留原始錯誤資訊。")
        return completed.returncode
    if not args.record:
        print("✓ Live Monitor 已停止\n✓ Athena 已安全釋放\n未建立 Raw Data Session。")
        return completed.returncode
    if not (output / "session.json").exists():
        print("✗ 找不到 Session metadata，無法確認錄製結果。")
        return 1
    try:
        metadata = json.loads((output / "session.json").read_text(encoding="utf-8"))
        print("✓ Athena 已連線\n✓ EEG、Motion、Optical 資料串流已啟動\n✓ Live Monitor 已開啟")
        print("正在停止錄製…")
        print("✓ Raw Data 已保存")
        print("✓ Session 已 finalized" if metadata.get("session_state") == "finalized" else "✗ Session 尚未 finalized")
        print("✓ Athena 已安全釋放")
        print("\n" + "\n".join(_recording_summary(output)))
        print(f"Storage Integrity：{_validate(output)}")
        print(f"Session：{output}")
    except Exception as error:
        print(f"✗ 無法讀取或驗證錄製結果：{error}")
        return 1
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
