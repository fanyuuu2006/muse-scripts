"""從 ASCII 暫存路徑比對 BLE 載入行為。

複製已安裝套件但不修改第三方內容；子程序執行原有連線 CLI，
成功後執行指定的 acquisition 或 Phase 2 診斷。子程序退出後清除暫存副本，僅供診斷。
"""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import brainflow
from muse_sleep.cli import ChineseArgumentParser


def _wait_for_child(command: list[str], env: dict[str, str]) -> int:
    """Windows Ctrl+C 時等待 child 自己完成 cleanup，避免父程序 traceback 或留下 orphan。"""
    process = subprocess.Popen(command, env=env)
    interrupted = False
    while True:
        try:
            return process.wait()
        except KeyboardInterrupt:
            if not interrupted:
                print("收到 Ctrl+C；正在等待 Recorder 完成安全停止…", flush=True)
                interrupted = True


def main():
    parser = ChineseArgumentParser(description=__doc__)
    parser.add_argument("--acquire-only", action="store_true", help="直接執行真機擷取，不重跑 Phase 1")
    parser.add_argument("--integrity", action="store_true",
                        help="執行 Phase 2 Timestamp/package counter 診斷擷取")
    parser.add_argument("--timeline", action="store_true",
                        help="執行 Phase 2 canonical timeline 長時間 drift 診斷")
    parser.add_argument("--duration", type=float, default=None,
                        help="完整擷取或診斷擷取秒數；Recorder 省略時持續錄製直到 Ctrl+C")
    parser.add_argument("--interval", type=float, default=1,
                        help="診斷擷取讀取 Buffer 間隔秒數，預設 1")
    parser.add_argument("--output", default="docs/diagnostics/athena-integrity",
                        help="診斷資料輸出目錄")
    parser.add_argument("--analyze", action="store_true",
                        help="只離線分析既有完整診斷資料，不連線 Athena")
    parser.add_argument("--json", action="store_true", help="真機摘要使用英文欄位 JSON，供程式核對")
    parser.add_argument("--viewer", action="store_true",
                        help="從 ASCII 暫存 BrainFlow 路徑執行 Athena Raw Data Viewer")
    parser.add_argument("--eeg-quality", action="store_true",
                        help="從 ASCII 暫存 BrainFlow 路徑執行 90 秒 EEG 品質診斷")
    parser.add_argument("--recorder", action="store_true",
                        help="從 ASCII 暫存 BrainFlow 路徑執行 Canonical Session Recorder")
    parser.add_argument("--drain-interval", type=float, default=1,
                        help="Recorder 排空 Buffer 間隔秒數，預設 1")
    parser.add_argument("--progress-interval", type=float, default=30,
                        help="Recorder 顯示進度間隔秒數，預設 30")
    parser.add_argument("--live", action="store_true", help="Recorder 同時啟用 matplotlib Live Monitor")
    parser.add_argument("--live-window", type=float, default=10,
                        help="Live Monitor 每個 Preset 保留的最近秒數，預設 10")
    parser.add_argument("--debug", action="store_true", help="轉送 Recorder 的完整 application 與 BrainFlow 除錯日誌")
    parser.add_argument("--user-facing", action="store_true", help="轉送簡化的使用者摘要；供 live_athena.py 使用")
    parser.add_argument("--discard", action="store_true", help="轉送 Live-only 模式；不建立 Canonical Session")
    args = parser.parse_args()
    temp_root = Path(tempfile.gettempdir()).resolve()
    if not str(temp_root).isascii():
        raise RuntimeError("此對照測試的 TEMP 目錄必須是純 ASCII 路徑")
    project = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="muse_ble_probe_", dir=temp_root) as temporary:
        # 先確認暫存目錄的範圍，避免清除預期範圍以外的檔案。
        target = Path(temporary).resolve()
        if target.parent != temp_root:
            raise RuntimeError("暫存路徑不在預期範圍")
        shutil.copytree(Path(brainflow.__file__).parent, target / "brainflow")
        env = os.environ.copy()
        env["PYTHONPATH"] = str(target)
        env["PYTHONUTF8"] = "1"
        if not args.user_facing:
            print("正在從 ASCII 暫存路徑測試相同版本的 BrainFlow 套件", file=sys.stderr, flush=True)
        if args.integrity or args.timeline:
            script = ("diagnose_athena_integrity.py" if args.integrity
                      else "diagnose_athena_timeline.py")
            return subprocess.run(
                [sys.executable, str(project / "scripts" / script),
                  "--duration", str(args.duration if args.duration is not None else 60), "--interval", str(args.interval),
                 "--output", str(project / args.output)] + (["--analyze"] if args.analyze else []),
                env=env, check=False,
            ).returncode
        if args.viewer:
            return subprocess.run(
                [sys.executable, str(project / "scripts/inspect_athena_data.py"),
                 "--duration", str(args.duration if args.duration is not None else 60), "--interval", str(args.interval),
                 "--output", str(project / args.output)],
                env=env, check=False,
            ).returncode
        if args.eeg_quality:
            return subprocess.run(
                [sys.executable, str(project / "scripts/diagnose_eeg_quality.py"),
                 "--interval", str(args.interval), "--output", str(project / args.output)]
                + (["--analyze"] if args.analyze else []),
                env=env, check=False,
            ).returncode
        if args.recorder:
            command = [sys.executable, str(project / "scripts/record_athena.py"),
                       "--drain-interval", str(args.drain_interval),
                       "--progress-interval", str(args.progress_interval),
                       "--output", str(project / args.output)]
            if args.duration is not None:
                command.extend(["--duration", str(args.duration)])
            if args.live:
                command.extend(["--live", "--live-window", str(args.live_window)])
            if args.debug:
                command.append("--debug")
            if args.user_facing:
                command.append("--user-facing")
            if args.discard:
                command.append("--discard")
            return _wait_for_child(command, env)
        if not args.acquire_only:
            result = subprocess.run(
                [sys.executable, str(project / "scripts/test_connection.py"), "--timeout", "10"],
                env=env, check=False,
            )
            if result.returncode:
                return result.returncode
        return subprocess.run(
            [sys.executable, str(project / "scripts/acquire.py"), "--duration", str(args.duration if args.duration is not None else 60)]
            + (["--json"] if args.json else []),
            env=env, check=False,
        ).returncode


if __name__ == "__main__":
    raise SystemExit(main())
