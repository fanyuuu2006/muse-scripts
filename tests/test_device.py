import unittest
from unittest.mock import Mock, patch

from brainflow.board_shim import BoardIds
from brainflow.exit_codes import BrainFlowError

from muse_sleep.device import DeviceSession


class DeviceTests(unittest.TestCase):
    def setUp(self):
        self.board = Mock()
        self.board.is_prepared.return_value = False
        self.patch = patch("muse_sleep.device._ExplicitCleanupBoardShim", return_value=self.board)
        self.factory = self.patch.start()
        self.addCleanup(self.patch.stop)
        self.logs = patch("muse_sleep.device.logger")
        self.logs.start()
        self.addCleanup(self.logs.stop)

    def test_athena_default_and_normal_cleanup(self):
        with DeviceSession() as device:
            device.start_stream()
        self.assertEqual(self.factory.call_args.args[0], BoardIds.MUSE_S_ATHENA_BOARD)
        self.board.prepare_session.assert_called_once()
        self.board.stop_stream.assert_called_once()
        self.board.release_session.assert_called_once()

    def test_body_interrupt_releases(self):
        with self.assertRaises(KeyboardInterrupt):
            with DeviceSession() as device:
                device.start_stream()
                raise KeyboardInterrupt()
        self.board.release_session.assert_called_once()

    def test_failed_prepare_releases_partial_session(self):
        self.board.prepare_session.side_effect = BrainFlowError("模擬連線失敗", 7)
        with self.assertRaises(BrainFlowError):
            with DeviceSession():
                self.fail("不應進入 Session")
        self.board.release_session.assert_called_once()

    def test_start_failure_releases(self):
        self.board.start_stream.side_effect = BrainFlowError("模擬啟動失敗", 8)
        with self.assertRaises(BrainFlowError):
            with DeviceSession() as device:
                device.start_stream()
        self.board.release_session.assert_called_once()

    def test_stop_failure_still_releases_and_is_not_hidden(self):
        self.board.stop_stream.side_effect = BrainFlowError("模擬停止失敗", 10)
        with self.assertRaises(BrainFlowError):
            with DeviceSession() as device:
                device.start_stream()
        self.board.release_session.assert_called_once()

    def test_cleanup_failure_does_not_replace_primary_error(self):
        self.board.release_session.side_effect = BrainFlowError("模擬釋放失敗", 17)
        with self.assertRaisesRegex(ValueError, "主要錯誤"):
            with DeviceSession():
                raise ValueError("主要錯誤")

    def test_release_is_idempotent(self):
        with DeviceSession() as device:
            device.start_stream()
        device.release_session()
        self.board.release_session.assert_called_once()

    def test_does_not_release_an_existing_session(self):
        self.board.is_prepared.return_value = True
        with self.assertRaisesRegex(RuntimeError, "已準備完成"):
            with DeviceSession():
                self.fail("不應進入 Session")
        self.board.release_session.assert_not_called()


if __name__ == "__main__":
    unittest.main()
