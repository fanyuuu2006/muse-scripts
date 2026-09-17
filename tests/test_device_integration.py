"""使用原生 Synthetic Board 的回歸測試；不需要硬體或 BLE。"""

import gc
import unittest
from unittest.mock import patch

from brainflow.board_shim import BoardIds
from muse_sleep.device import DeviceSession
from muse_sleep.prototype import acquire


class NativeOwnershipTests(unittest.TestCase):
    def test_discarding_unowned_shim_keeps_owner_alive(self):
        with DeviceSession(BoardIds.SYNTHETIC_BOARD) as owner:
            owner.start_stream()
            unowned = DeviceSession(BoardIds.SYNTHETIC_BOARD)
            with self.assertRaises(RuntimeError):
                unowned.prepare_session()
            del unowned
            gc.collect()
            self.assertTrue(owner.board.is_prepared())
            owner.board.get_board_data()

    def test_two_independent_sessions(self):
        for _ in range(2):
            with DeviceSession(BoardIds.SYNTHETIC_BOARD) as device:
                device.start_stream()
                self.assertTrue(device.board.is_prepared())

    def test_acquisition_interrupt_cleans_up(self):
        with patch("muse_sleep.prototype.time.sleep", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                acquire(board_id=BoardIds.SYNTHETIC_BOARD)
        with DeviceSession(BoardIds.SYNTHETIC_BOARD) as device:
            device.start_stream()
            self.assertTrue(device.board.is_prepared())

    def test_acquisition_read_failure_cleans_up(self):
        with patch("muse_sleep.prototype.time.sleep"), patch(
            "muse_sleep.device._ExplicitCleanupBoardShim.get_board_data",
            side_effect=RuntimeError("模擬讀取失敗"),
        ):
            with self.assertRaisesRegex(RuntimeError, "模擬讀取失敗"):
                acquire(board_id=BoardIds.SYNTHETIC_BOARD)
        with DeviceSession(BoardIds.SYNTHETIC_BOARD) as device:
            device.start_stream()
            self.assertTrue(device.board.is_prepared())


if __name__ == "__main__":
    unittest.main()
