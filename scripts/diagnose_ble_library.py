"""唯讀 Windows DLL 載入診斷；不建立 Bluetooth 連線。"""

import ctypes
from pathlib import Path

import brainflow
from brainflow.board_shim import BoardShim
from muse_sleep.cli import configure_output


if __name__ == "__main__":
    configure_output()
    BoardShim.enable_dev_board_logger()
    folder = Path(brainflow.__file__).parent / "lib"
    for name in ("simpleble-c.dll", "MuseLib.dll"):
        path = folder / name
        print(f"正在測試 {path}")
        try:
            lib = ctypes.CDLL(str(path))
            print("支援 Unicode 的 ctypes 載入：PASS")
        except OSError as error:
            print(f"支援 Unicode 的 ctypes 載入：FAIL；原始錯誤：{error}")
    short = ctypes.create_unicode_buffer(32768)
    result = ctypes.windll.kernel32.GetShortPathNameW(str(folder), short, len(short))
    print(f"短路徑可用：{'是' if result else '否'}；路徑：{short.value}")
