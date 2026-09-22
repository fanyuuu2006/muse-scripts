"""Canonical Raw Session Recorder；可選擇同時啟用不阻塞 Storage 的 Live Monitor。"""

from __future__ import annotations

from datetime import datetime, timezone
import logging
from pathlib import Path
import signal
import threading
import time

from brainflow.board_shim import BoardIds, BoardShim

from muse_sleep.cli import ChineseArgumentParser, configure_logging
from muse_sleep.recorder import DiscardingChunkWriter, Recorder
from muse_sleep.storage import CanonicalSessionWriter
from muse_sleep.live_monitor import MatplotlibLiveMonitor


def _default_output() -> Path:
    """以 UTC session id 避免預設輸出覆寫上一次暫存錄製。"""
    session_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return Path("data") / "sessions" / session_id


def _summary(result: dict[str, object], output: Path) -> str:
    """提供停止後可人工核對的精簡中文摘要。"""
    lines = ["=" * 40, "Recorder Session 摘要", "=" * 40,
             f"Session ID：{result['session_id']}",
             f"停止原因：{result['stop_reason']}",
             f"實際執行時間：{result['actual_runtime_seconds']:.3f} 秒",
             f"Canonical Raw Session：{output}",
             "各 Preset："]
    for preset, values in sorted(result["preset_statistics"].items(), key=lambda item: int(item[0])):
        lines.append(f"- Preset {preset}：{values['sample_count']:,} Samples；{values['chunk_count']:,} 個 chunks")
    if result["errors_or_warnings"]:
        lines.extend(["警告／錯誤：", *[f"- {item}" for item in result["errors_or_warnings"]]])
    lines.append("Raw rows 以 lossless NPY chunks 保存；尚未進行 Athena 長時間硬體驗證。")
    return "\n".join(lines)


def _user_summary(result: dict[str, object], output: Path) -> str:
    """提供日常錄製結束摘要，不暴露 chunk、Buffer 等實作細節。"""
    statistics = result["preset_statistics"]
    return "\n".join([
        "=" * 40,
        "錄製完成",
        "=" * 40,
        f"持續時間：{result['actual_runtime_seconds']:.3f} 秒",
        f"EEG Samples：{statistics['0']['sample_count']:,}",
        f"Motion Samples：{statistics['1']['sample_count']:,}",
        f"Optical Samples：{statistics['2']['sample_count']:,}",
        f"Session：{output}",
    ])


def main() -> int:
    parser = ChineseArgumentParser(description=__doc__)
    parser.add_argument("--duration", type=float, default=None,
                        help="錄製秒數；省略則持續錄製直到 Ctrl+C")
    parser.add_argument("--drain-interval", type=float, default=1,
                        help="排空每個 Preset Buffer 的間隔秒數，預設 1，範圍 0–5")
    parser.add_argument("--progress-interval", type=float, default=30,
                        help="顯示累計進度的間隔秒數，預設 30")
    parser.add_argument("--output", type=Path, default=None,
                        help="Canonical Raw Session 輸出資料夾；預設 data/sessions/<UTC session>")
    parser.add_argument("--name", default="", help="指定 Athena 廣播名稱；預設自動搜尋")
    parser.add_argument("--timeout", type=int, default=15, help="BLE 搜尋逾時秒數，預設 15")
    parser.add_argument("--synthetic", action="store_true", help="使用 Synthetic Board 驗證 Recorder，不連線 BLE")
    parser.add_argument("--live", action="store_true", help="同一個 Recorder Session 顯示 bounded Live Monitor")
    parser.add_argument("--discard", action="store_true", help="不建立 Canonical Session；只供 live_athena.py 的 Live-only 模式使用")
    parser.add_argument("--live-window", type=float, default=10,
                        help="Live Monitor 每個 Preset 保留的最近秒數，預設 10，範圍 1–60")
    parser.add_argument("--debug", action="store_true", help="顯示 application 除錯訊息")
    parser.add_argument("--user-facing", action="store_true", help="使用簡化啟動與完成摘要；供一般使用入口使用")
    args = parser.parse_args()
    configure_logging()
    if args.debug:
        logging.getLogger().setLevel(logging.DEBUG)
        BoardShim.enable_dev_board_logger()
    else:
        # 一般錄製只顯示本專案的繁體中文狀態；底層原生日誌由 --debug 才開啟。
        BoardShim.disable_board_logger()
    output = args.output or _default_output()
    board_id = BoardIds.SYNTHETIC_BOARD if args.synthetic else BoardIds.MUSE_S_ATHENA_BOARD
    if not args.user_facing:
        print("=" * 40, "\nMuse S Athena 長時間 Recorder", "\n" + "=" * 40,
              f"模式：{'Synthetic Board' if args.synthetic else 'Muse S Athena 真機'}",
              f"輸出：{output}",
              "Raw Data 將以 chunks 立即保存為 Canonical Raw Session；Recorder 不會在記憶體累積整段資料。",
              f"Live Monitor：{'啟用（display copy）' if args.live else '未啟用'}", sep="\n", flush=True)
    else:
        print("正在啟動資料串流…", flush=True)
    monitor = MatplotlibLiveMonitor(window_seconds=args.live_window) if args.live else None
    stop_event = threading.Event()
    started_monotonic = time.monotonic()
    previous_sigint = signal.getsignal(signal.SIGINT)

    def request_stop(signum, frame):
        """SIGINT handler 只發布 shutdown request；不可在 signal handler 操作 GUI 或 BrainFlow。"""
        if not stop_event.is_set():
            logging.info("收到 Ctrl+C，正在要求安全停止…")
        stop_event.set()

    signal.signal(signal.SIGINT, request_stop)

    def record():
        writer = DiscardingChunkWriter() if args.discard else CanonicalSessionWriter(output)
        return Recorder(writer=writer, board_id=board_id,
                        name=args.name, timeout=args.timeout, live_consumer=monitor).run(
                            duration=args.duration, drain_interval=args.drain_interval,
                            progress_interval=args.progress_interval,
                            stop_requested=stop_event.is_set)

    try:
        if monitor is None:
            result = record()
        else:
            outcome: dict[str, object] = {}
            completed = threading.Event()

            def worker():
                try:
                    outcome["result"] = record()
                except BaseException as error:
                    outcome["error"] = error
                finally:
                    completed.set()

            thread = threading.Thread(target=worker, name="muse-recorder", daemon=False)
            thread.start()
            monitor.run_foreground(completed, started_monotonic, stop_event)
            if monitor._closed:
                if args.discard:
                    logging.info("Live Monitor 已關閉；正在停止 Live-only Session…")
                    stop_event.set()
                else:
                    logging.info("Live Monitor 已關閉；Raw Recording 仍在進行。按 Ctrl+C 可停止並保存錄製。")
            thread.join()
            if "error" in outcome:
                raise outcome["error"]
            result = outcome["result"]
    except Exception:
        logging.exception("Recorder 失敗；原始 Exception 已保留，Session cleanup 已盡力執行")
        return 1
    finally:
        signal.signal(signal.SIGINT, previous_sigint)
    if args.discard:
        print("Live Session 已停止；未建立 Raw Data Session。")
    else:
        print(_user_summary(result, output) if args.user_facing else _summary(result, output))
    return 130 if result["stop_reason"] == "user_interrupt" else 0


if __name__ == "__main__":
    raise SystemExit(main())
