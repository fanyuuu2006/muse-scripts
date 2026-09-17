"""Phase 1：執行兩次獨立 Session，驗證連線、串流、釋放與重連。"""

import logging
import time

from brainflow.board_shim import BoardIds

from muse_sleep.device import DeviceSession
from muse_sleep.cli import ChineseArgumentParser, configure_logging


def main():
    parser = ChineseArgumentParser(description=__doc__)
    parser.add_argument("--synthetic", action="store_true", help="使用 Synthetic Board；不連接 BLE")
    parser.add_argument("--name", default="", help="選填：指定裝置廣播名稱")
    parser.add_argument("--timeout", type=int, default=15, help="搜尋逾時秒數，預設 15 秒")
    args = parser.parse_args()
    configure_logging()
    board_id = BoardIds.SYNTHETIC_BOARD if args.synthetic else BoardIds.MUSE_S_ATHENA_BOARD
    try:
        for attempt in range(2):
            with DeviceSession(board_id, name=args.name, timeout=args.timeout) as device:
                device.start_stream()
                time.sleep(2)
            logging.info("第 %s 次連線、啟動、停止與釋放驗證成功", attempt + 1)
    except KeyboardInterrupt:
        logging.info("使用者中斷；已嘗試清理 Session")
        return 130
    except Exception:
        logging.exception("連線測試失敗；原始錯誤如下")
        return 1
    print(f"PASS：兩次 Session 驗證成功；Board ID：{int(board_id)}；"
          f"模式：{'Synthetic Board' if args.synthetic else 'Muse S Athena 真機'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
