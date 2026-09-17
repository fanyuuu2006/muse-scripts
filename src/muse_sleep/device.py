"""管理 BrainFlow Session 所有權，並在離開時明確嘗試釋放資源。"""

import logging
from brainflow.board_shim import BoardIds, BoardShim, BrainFlowInputParams
from brainflow.exit_codes import BrainFlowError, BrainFlowExitCodes

logger = logging.getLogger(__name__)


class _ExplicitCleanupBoardShim(BoardShim):
    def __del__(self):
        """由 DeviceSession 清理，避免同識別的 shim 誤關閉他人 Session。"""


class DeviceSession:
    """請搭配 with 使用；只釋放自己擁有的 Session。

    原生程式、作業系統錯誤或程序遭強制終止時，無法保證清理成功。
    停止失敗仍嘗試釋放，所有失敗都會留下明確紀錄。
    """

    def __init__(self, board_id=BoardIds.MUSE_S_ATHENA_BOARD, *, name="", timeout=15):
        if not isinstance(timeout, int) or timeout <= 0:
            raise ValueError("連線逾時秒數必須是正整數")
        params = BrainFlowInputParams()
        params.serial_number = name
        params.timeout = timeout
        self.board_id = int(board_id)
        self.board = _ExplicitCleanupBoardShim(board_id, params)
        self._owned = False
        self._streaming = False

    def prepare_session(self):
        if self.board is None:
            raise RuntimeError("DeviceSession 僅供單次使用；釋放後請建立新的 Session")
        if self._owned:
            raise RuntimeError("此 Session 已準備完成")
        # 不同 shim 可能指向同一個原生 Session，因此不得接管已準備的連線。
        if self.board.is_prepared():
            raise RuntimeError("相同識別的 BrainFlow Session 已準備完成或正在使用")
        logger.info("正在準備 BrainFlow Board，Board ID：%s", self.board_id)
        self._owned = True
        try:
            self.board.prepare_session()
            logger.info("BrainFlow Session 已成功建立")
        except BaseException:
            logger.exception(
                "連線失敗。請檢查裝置電源、距離、Windows Bluetooth 與 BLE adapter，"
                "並關閉占用裝置的 App。BrainFlow 錯誤碼不一定能區分未找到裝置、"
                "Bluetooth 不可用或裝置忙碌；下方保留原始 Exception。"
            )
            self._cleanup_preserving_error()
            raise

    def start_stream(self, buffer_size=16384):
        if not self._owned:
            raise RuntimeError("請先準備 Session 再啟動串流")
        if not isinstance(buffer_size, int) or buffer_size <= 0:
            raise ValueError("Buffer 容量必須是正整數")
        logger.info("正在啟動資料串流…")
        self.board.start_stream(buffer_size)
        self._streaming = True
        logger.info("資料串流已啟動（每個 Preset 的 Buffer 容量：%s Samples）", buffer_size)

    def stop_stream(self):
        if self._streaming:
            logger.info("正在停止資料串流…")
            self.board.stop_stream()
            self._streaming = False
            logger.info("資料串流已停止")

    def release_session(self):
        if not self._owned:
            return
        errors = []
        try:
            self.stop_stream()
        except BaseException as error:
            logger.exception("停止串流失敗；仍嘗試釋放 Session")
            errors.append(error)
        try:
            self.board.release_session()
        except BrainFlowError as error:
            # 準備失敗可能未建立原生 Session；只接受明確的未建立錯誤。
            if error.exit_code != BrainFlowExitCodes.BOARD_NOT_CREATED_ERROR.value:
                logger.exception("裝置 Session 釋放失敗")
                errors.append(error)
            else:
                logger.info("目前沒有需要釋放的原生 Session")
                self._owned = False
                self._streaming = False
                self.board = None
        except BaseException as error:
            logger.exception("裝置 Session 釋放失敗")
            errors.append(error)
        else:
            self._owned = False
            self._streaming = False
            # 立即解除對已釋放 shim 的參照，避免後續誤用。
            self.board = None
            logger.info("BrainFlow Session 已安全釋放")
        if errors:
            raise errors[0]

    def _cleanup_preserving_error(self):
        try:
            self.release_session()
        except BaseException:
            logger.exception("清理也發生錯誤；保留最初的 Exception")

    def __enter__(self):
        self.prepare_session()
        return self

    def __exit__(self, exc_type, exc, traceback):
        if exc_type is None:
            self.release_session()
        else:
            self._cleanup_preserving_error()
        return False

