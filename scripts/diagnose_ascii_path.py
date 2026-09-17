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


def main():
    parser = ChineseArgumentParser(description=__doc__)
    parser.add_argument("--acquire-only", action="store_true", help="直接執行真機擷取，不重跑 Phase 1")
    parser.add_argument("--integrity", action="store_true",
                        help="執行 Phase 2 Timestamp/package counter 診斷擷取")
    parser.add_argument("--timeline", action="store_true",
                        help="執行 Phase 2 canonical timeline 長時間 drift 診斷")
    parser.add_argument("--duration", type=float, default=60,
                        help="完整擷取或診斷擷取秒數；timeline 的可用範圍為 600–1800")
    parser.add_argument("--interval", type=float, default=1,
                        help="診斷擷取讀取 Buffer 間隔秒數，預設 1")
    parser.add_argument("--output", default="docs/diagnostics/athena-integrity",
                        help="診斷資料輸出目錄")
    parser.add_argument("--analyze", action="store_true",
                        help="只離線分析既有完整診斷資料，不連線 Athena")
    parser.add_argument("--json", action="store_true", help="真機摘要使用英文欄位 JSON，供程式核對")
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
        print("正在從 ASCII 暫存路徑測試相同版本的 BrainFlow 套件", file=sys.stderr, flush=True)
        if args.integrity or args.timeline:
            script = ("diagnose_athena_integrity.py" if args.integrity
                      else "diagnose_athena_timeline.py")
            return subprocess.run(
                [sys.executable, str(project / "scripts" / script),
                 "--duration", str(args.duration), "--interval", str(args.interval),
                 "--output", str(project / args.output)] + (["--analyze"] if args.analyze else []),
                env=env, check=False,
            ).returncode
        if not args.acquire_only:
            result = subprocess.run(
                [sys.executable, str(project / "scripts/test_connection.py"), "--timeout", "10"],
                env=env, check=False,
            )
            if result.returncode:
                return result.returncode
        return subprocess.run(
            [sys.executable, str(project / "scripts/acquire.py"), "--duration", str(args.duration)]
            + (["--json"] if args.json else []),
            env=env, check=False,
        ).returncode


if __name__ == "__main__":
    raise SystemExit(main())
