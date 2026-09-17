"""Phase 0：驗證套件匯入與原生 metadata；不開啟 Bluetooth。"""

import json
import platform
import struct
from importlib.metadata import version

from brainflow.board_shim import BoardIds, BoardShim
from muse_sleep.cli import configure_output


def main():
    configure_output()
    board_id = BoardIds.MUSE_S_ATHENA_BOARD
    result = {
        "python": platform.python_version(),
        "架構位元數": struct.calcsize("P") * 8,
        "作業系統": platform.platform(),
        "brainflow": version("brainflow"),
        "BrainFlow 原生版本": BoardShim.get_version(),
        "numpy": version("numpy"),
        "board_id": int(board_id),
        "官方 descriptor": {
            str(preset): BoardShim.get_board_descr(board_id, preset)
            for preset in BoardShim.get_board_presets(board_id)
        },
    }
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
