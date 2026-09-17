"""Phase 2：Muse S Athena 資料擷取測試；Raw Data 不永久儲存。"""

import json
import logging

from brainflow.board_shim import BoardIds
from muse_sleep.prototype import acquire
from muse_sleep.cli import ChineseArgumentParser, configure_logging, format_summary


def main():
    parser = ChineseArgumentParser(description=__doc__)
    parser.add_argument("--synthetic", action="store_true", help="使用 Synthetic Board，不連接 BLE 真機")
    parser.add_argument("--duration", type=float, default=60, help="擷取秒數，預設 60 秒")
    parser.add_argument("--interval", type=float, default=1, help="取出 Chunk 的間隔，預設 1 秒，上限 5 秒")
    parser.add_argument("--name", default="", help="指定裝置廣播名稱；預設自動搜尋")
    parser.add_argument("--timeout", type=int, default=15, help="連線搜尋逾時秒數，預設 15 秒")
    parser.add_argument("--json", action="store_true", help="輸出供程式讀取的 JSON（英文欄位識別字）")
    args = parser.parse_args()
    configure_logging()
    if not args.json:
        print("=" * 40 + "\nMuse S Athena 資料擷取測試\n" + "=" * 40,
              f"\n模式：{'Synthetic Board' if args.synthetic else 'Muse S Athena 真機'}"
              f"\nBoard ID：{int(BoardIds.SYNTHETIC_BOARD if args.synthetic else BoardIds.MUSE_S_ATHENA_BOARD)}"
              f"\n測試時間：{args.duration:g} 秒", flush=True)
    try:
        result = acquire(
            duration=args.duration, interval=args.interval, name=args.name,
            timeout=args.timeout,
            board_id=BoardIds.SYNTHETIC_BOARD if args.synthetic else BoardIds.MUSE_S_ATHENA_BOARD,
        )
    except KeyboardInterrupt:
        logging.info("使用者中斷擷取；已嘗試清理 Session。本原型不保存 Raw Data。")
        return 130
    except Exception:
        logging.exception("資料擷取失敗；本次結果不是 PASS，原始錯誤如下")
        return 1
    print(json.dumps(result, indent=2, allow_nan=False, ensure_ascii=False)
          if args.json else format_summary(result))
    return 1 if result["Status"] == "FAIL" else 0


if __name__ == "__main__":
    raise SystemExit(main())
