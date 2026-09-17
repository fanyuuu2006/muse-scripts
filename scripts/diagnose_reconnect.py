"""最小 Athena 重連診斷：不增加重試或連線等待，連續三次驗證實際資料。"""

import hashlib
import json
import logging
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from importlib.metadata import version

from muse_sleep.cli import ChineseArgumentParser, configure_logging


def run_probe(args):
    """獨立程序中使用現有 DeviceSession；每輪停止及釋放後立即建立下一輪。"""
    import brainflow
    import numpy as np
    from brainflow.board_shim import BoardIds, BoardShim
    from muse_sleep.device import DeviceSession

    configure_logging()
    output = Path(args.output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    native_path = output / f"{stamp}-native.log"
    BoardShim.enable_dev_board_logger()
    # 原生 logger 同樣受中文路徑影響，先寫 ASCII 暫存檔，再複製回診斷目錄。
    native_temp = Path(tempfile.gettempdir()) / f"athena-{stamp}-native.log"
    BoardShim.set_log_file(str(native_temp))
    package = Path(brainflow.__file__).parent
    report = {
        "診斷時間": stamp, "Python 路徑": sys.executable,
        "Python 版本": platform.python_version(), "作業系統": platform.platform(),
        "程序識別": os.getpid(), "工作目錄": str(Path.cwd()),
        "BrainFlow 路徑": str(package), "BrainFlow 版本": version("brainflow"),
        "原生版本": BoardShim.get_version(), "NumPy 版本": version("numpy"),
        "DLL 雜湊": {name: hashlib.sha256((package / "lib" / name).read_bytes()).hexdigest()
                      for name in ("BoardController.dll", "MuseLib.dll", "simpleble-c.dll")},
        "原生紀錄": str(native_path), "各輪": [], "狀態": "FAIL",
    }
    start = time.perf_counter()
    try:
        for cycle in range(1, 4):
            row = {"輪次": cycle, "階段": "建立 wrapper", "階段時間秒": {}}
            report["各輪"].append(row)
            device = DeviceSession(BoardIds.MUSE_S_ATHENA_BOARD, name=args.name, timeout=args.timeout)
            row["BrainFlow 參數"] = json.loads(device.board.input_json)
            row["開始前已準備"] = device.board.is_prepared()
            row["階段"] = "prepare_session"
            with device:
                row["階段時間秒"]["prepare 完成"] = time.perf_counter() - start
                presets = BoardShim.get_board_presets(BoardIds.MUSE_S_ATHENA_BOARD)
                counts = {str(preset): 0 for preset in presets}
                finite = {str(preset): 0 for preset in presets}
                desc = {preset: BoardShim.get_board_descr(BoardIds.MUSE_S_ATHENA_BOARD, preset)
                        for preset in presets}
                row["階段"] = "start_stream"
                device.start_stream()
                row["階段時間秒"]["start 完成"] = time.perf_counter() - start
                row["階段"] = "接收實際 Samples"
                deadline = time.monotonic() + args.sample_timeout
                while not all(counts.values()):
                    for preset in presets:
                        data = device.board.get_board_data(preset=preset)
                        counts[str(preset)] += data.shape[1]
                        finite[str(preset)] += int(np.isfinite(data[desc[preset]["timestamp_channel"]]).sum())
                    if time.monotonic() >= deadline and not all(counts.values()):
                        raise TimeoutError("部分 Preset 在資料等待期限內沒有收到 Sample")
                    if not all(counts.values()):
                        # 僅節制接收資料時的輪詢 CPU；不延後 prepare、重連或重試失敗。
                        time.sleep(.02)
                row["Samples"] = counts
                row["有限 Timestamp Samples"] = finite
                if any(finite[key] != count for key, count in counts.items()):
                    raise ValueError("收到的 Timestamp 含非有限值")
                row["階段時間秒"]["收到資料"] = time.perf_counter() - start
                row["階段"] = "stop_stream"
                device.stop_stream()
                row["階段時間秒"]["stop 完成"] = time.perf_counter() - start
                row["階段"] = "release_session"
            row["階段時間秒"]["release 完成"] = time.perf_counter() - start
            row["wrapper 已釋放"] = device.board is None and not device._owned
            row["階段"] = "PASS"
            logging.info("第 %s 輪成功：各 Preset Samples=%s，Session 已釋放", cycle, counts)
        report["狀態"] = "PASS"
    except BaseException as error:
        report["錯誤"] = {"類型": type(error).__name__, "原始說明": str(error)}
        logging.exception("診斷停止：保留第一個失敗，不增加重試或連線等待")
    finally:
        BoardShim.disable_board_logger()
        if native_temp.exists():
            shutil.copyfile(native_temp, native_path)
        path = output / f"{stamp}-report.json"
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"診斷狀態：{report['狀態']}；報告：{path}；原生紀錄：{native_path}")
    return 0 if report["狀態"] == "PASS" else 1


def main():
    parser = ChineseArgumentParser(description=__doc__)
    parser.add_argument("--ascii-package", action="store_true", help="只改套件載入路徑；從 ASCII 暫存副本啟動相同診斷")
    parser.add_argument("--name", default="", help="裝置廣播名稱；留空採 BrainFlow 自動搜尋")
    parser.add_argument("--timeout", type=int, default=15, help="搜尋逾時秒數，預設 15")
    parser.add_argument("--sample-timeout", type=float, default=10, help="每輪等待實際資料的上限秒數，預設 10")
    parser.add_argument("--output", default="docs/diagnostics/reconnect", help="診斷報告與原生 Log 目錄，不儲存 Raw Data")
    args = parser.parse_args()
    if not 0 < args.sample_timeout <= 60:
        parser.error("資料等待期限必須大於 0 且不超過 60 秒")
    if args.ascii_package:
        import brainflow
        with tempfile.TemporaryDirectory(prefix="athena_probe_") as folder:
            if not folder.isascii():
                raise RuntimeError("暫存目錄不是 ASCII 路徑，無法進行路徑對照")
            shutil.copytree(Path(brainflow.__file__).parent, Path(folder) / "brainflow")
            env = dict(os.environ, PYTHONPATH=folder, PYTHONUTF8="1")
            command = [sys.executable, str(Path(__file__).resolve()), "--name", args.name,
                       "--timeout", str(args.timeout), "--sample-timeout", str(args.sample_timeout),
                       "--output", args.output]
            return subprocess.run(command, env=env, check=False).returncode
    return run_probe(args)


if __name__ == "__main__":
    raise SystemExit(main())
