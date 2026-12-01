"""長時間 Raw Board Data Recorder。

Recorder 只負責 Session、週期性 drain、累計統計與生命週期；每個 Raw chunk 立即交給
Writer，因此 Recorder 本身不會累積整段錄製的歷史資料。Writer 收到的陣列保持原始順序
與數值，不做 Timestamp 修正、排序、去重或任何訊號處理。
"""

from __future__ import annotations

from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version as distribution_version
import logging
import math
from pathlib import Path
import platform
import sys
import time
from typing import Callable, Protocol
import uuid

import numpy as np
from brainflow.board_shim import BoardIds, BoardShim

from muse_sleep.device import DeviceSession
from muse_sleep.storage import CanonicalSessionWriter

logger = logging.getLogger(__name__)

RECORDER_SCHEMA_VERSION = 1
RECORDER_VERSION = "phase-5-recorder-1"


def _installed_brainflow_distribution_version() -> str:
    """從已安裝套件 metadata 取得 BrainFlow Python distribution 版本。"""
    try:
        return distribution_version("brainflow")
    except PackageNotFoundError:
        return "unknown"


def _athena_eeg_parser_semantics(board_id: int, brainflow_python_distribution_version: str,
                                 brainflow_native_library_version: str) -> dict[str, object]:
    """依已確認的版本規則描述 Athena EEG parser，不從數值分布推測版本。"""
    if board_id != int(BoardIds.MUSE_S_ATHENA_BOARD):
        return {
            "profile": "unknown",
            "eeg_unit": None,
            "scale_factor_uV_per_raw_code": None,
            "raw_midpoint_code_offset": None,
            "status": "unknown",
            "reason": "此 Board 不是 Muse S Athena，未套用 Athena parser profile。",
        }
    if brainflow_python_distribution_version != brainflow_native_library_version:
        return {
            "profile": "unknown",
            "eeg_unit": None,
            "scale_factor_uV_per_raw_code": None,
            "raw_midpoint_code_offset": None,
            "status": "unknown",
            "reason": "BrainFlow Python distribution 與 Native Library 版本不一致，未套用 parser profile。",
        }
    if brainflow_python_distribution_version == "5.22.2":
        return {
            "profile": "muse_athena_brainflow_legacy_uncentered",
            "eeg_unit": "uV",
            "scale_factor_uV_per_raw_code": 0.40293040293040294,
            "raw_midpoint_code_offset": 0,
            "status": "confirmed",
            "reason": "已確認的 BrainFlow 5.22.2 Athena parser semantics。",
        }
    if brainflow_python_distribution_version == "5.23.0":
        return {
            "profile": "muse_athena_brainflow_centered",
            "eeg_unit": "uV",
            "scale_factor_uV_per_raw_code": 1450 / 16383,
            "raw_midpoint_code_offset": 8192,
            "status": "confirmed",
            "reason": "已確認的 BrainFlow 5.23.0 Athena parser semantics。",
        }
    return {
        "profile": "unknown",
        "eeg_unit": None,
        "scale_factor_uV_per_raw_code": None,
        "raw_midpoint_code_offset": None,
        "status": "unknown",
        "reason": "未建立此 BrainFlow distribution 版本的 Athena parser profile；未依 EEG 數值分布猜測。",
    }


def _session_provenance(*, board_id: int, python_version: str,
                        brainflow_python_distribution_version: str,
                        brainflow_native_library_version: str) -> dict[str, object]:
    """建立可區分擷取環境與 Athena parser semantics 的 session provenance。"""
    return {
        "python_version": python_version,
        "brainflow_version": brainflow_python_distribution_version,
        "brainflow_python_distribution_version": brainflow_python_distribution_version,
        "brainflow_native_library_version": brainflow_native_library_version,
        "athena_eeg_parser": _athena_eeg_parser_semantics(
            board_id, brainflow_python_distribution_version, brainflow_native_library_version
        ),
    }


class ChunkWriter(Protocol):
    """接收 Raw chunk 的最小介面；實作者不得修改傳入的資料。"""

    def begin(self, metadata: dict[str, object]) -> None:
        """建立 session 初始 metadata。"""

    def write_chunk(self, preset: int, data: np.ndarray, metadata: dict[str, object]) -> None:
        """持久化一個 Preset 的原始 chunk。"""

    def finalize(self, metadata: dict[str, object]) -> None:
        """寫入結束 metadata，讓 session 可獨立檢視。"""


class DiscardingChunkWriter:
    """Live-only 的 bounded sink；立即丟棄已發布的 Raw chunk，不建立任何 Session 檔案。"""

    persistent = False

    def begin(self, metadata: dict[str, object]) -> None:
        return None

    def write_chunk(self, preset: int, data: np.ndarray, metadata: dict[str, object]) -> None:
        return None

    def finalize(self, metadata: dict[str, object]) -> None:
        return None


class LiveDataConsumer(Protocol):
    """可選的 display consumer；不得阻塞或改寫 Canonical Storage 的 Raw chunk。"""

    def begin(self, metadata: dict[str, object]) -> None:
        """接收 Recorder session metadata。"""

    def publish(self, preset: int, data: np.ndarray, chunk_metadata: dict[str, object]) -> None:
        """接收僅供顯示的資料副本。"""

    def finish(self, result: dict[str, object]) -> None:
        """接收 Recorder 結束狀態。"""

    def disable(self, reason: str) -> None:
        """在 consumer 故障時停止顯示端。"""


# 保留 Phase 4 名稱以維持既有 import 相容；實際實作已升級為 Phase 5 canonical writer。
DirectoryChunkWriter = CanonicalSessionWriter


class _PresetStatistics:
    """只保留累計計數，不保留已交給 Writer 的歷史 Raw chunk。"""

    def __init__(self, descriptor: dict[str, object]):
        self.descriptor = descriptor
        self.sample_count = 0
        self.chunk_count = 0

    def add(self, data: np.ndarray) -> tuple[int, int]:
        if data.ndim != 2 or data.shape[0] != self.descriptor["num_rows"]:
            raise ValueError("Raw Chunk 維度與 BrainFlow runtime descriptor 不符")
        start = self.sample_count
        self.sample_count += int(data.shape[1])
        if data.shape[1]:
            self.chunk_count += 1
        return start, int(data.shape[1])

    def report(self) -> dict[str, int]:
        return {"sample_count": self.sample_count, "chunk_count": self.chunk_count}


def runtime_descriptors(board_id: int, board: BoardShim) -> dict[int, dict[str, object]]:
    """從 BrainFlow runtime metadata 取得所有 Preset，禁止自行假設 row index。"""
    result = {}
    for preset in BoardShim.get_board_presets(board_id):
        descriptor = BoardShim.get_board_descr(board_id, preset)
        descriptor["sampling_rate"] = int(board.get_board_sampling_rate(preset))
        result[int(preset)] = descriptor
    return result


def read_preset(board, preset: int, monotonic: Callable[[], float] = time.monotonic
                ) -> tuple[np.ndarray, float, float]:
    """Drain one BrainFlow preset and bracket the read with host monotonic times."""
    before = monotonic()
    data = board.get_board_data(preset=preset)
    return data, before, monotonic()


class Recorder:
    """持續 drain 三個 Athena Preset，並把每個 Raw chunk 交給指定 Writer。"""

    def __init__(self, *, writer: ChunkWriter, board_id: int = BoardIds.MUSE_S_ATHENA_BOARD,
                 name: str = "", timeout: int = 15,
                 live_consumer: LiveDataConsumer | None = None,
                 device_factory: Callable[..., DeviceSession] = DeviceSession,
                 descriptor_provider: Callable[[int, BoardShim], dict[int, dict[str, object]]] = runtime_descriptors,
                 monotonic: Callable[[], float] = time.monotonic,
                 sleeper: Callable[[float], None] = time.sleep):
        self.writer = writer
        self.board_id = int(board_id)
        self.name = name
        self.timeout = timeout
        self.live_consumer = live_consumer
        self.device_factory = device_factory
        self.descriptor_provider = descriptor_provider
        self.monotonic = monotonic
        self.sleeper = sleeper
        self.storage_enabled = bool(getattr(writer, "persistent", True))

    def _drain(self, device: DeviceSession, statistics: dict[int, _PresetStatistics],
               start_monotonic: float, *, final: bool) -> dict[int, int]:
        """讀取每個 Preset 的消費式 Buffer，立即交付 Writer，避免 Recorder 堆積歷史資料。"""
        received = {}
        for preset, state in statistics.items():
            data, before, after = read_preset(device.board, preset, self.monotonic)
            start, count = state.add(data)
            received[preset] = count
            if not count:
                continue
            metadata = {
                "preset": preset,
                "preset_name": state.descriptor["name"],
                "start_sample_index": start,
                "sample_count": count,
                "host_monotonic_read_start_seconds": before - start_monotonic,
                "host_monotonic_read_end_seconds": after - start_monotonic,
                "final_buffer_drain": final,
                "raw_data_limit": "Raw rows 保持 BrainFlow 回傳順序與數值；未排序、去重、插補、重採樣或修正 Timestamp。",
            }
            self.writer.write_chunk(preset, data, metadata)
            # Writer 先收到原始 matrix。Live consumer 只能拿 display copy，且任何失敗不能阻斷 drain。
            if self.live_consumer is not None:
                try:
                    self.live_consumer.publish(preset, np.array(data, copy=True), metadata)
                except BaseException as error:
                    logger.warning("Live Monitor 發布失敗，將停用顯示端但繼續 Raw Recording：%s", error)
                    try:
                        self.live_consumer.disable(str(error))
                    except BaseException:
                        logger.exception("停用 Live Monitor 時發生錯誤；Raw Recording 繼續")
                    self.live_consumer = None
        return received

    def run(self, *, duration: float | None = None, drain_interval: float = 1.0,
            progress_interval: float = 30.0, session_id: str | None = None,
            stop_requested: Callable[[], bool] | None = None) -> dict[str, object]:
        """執行錄製直到指定時間或 Ctrl+C；KeyboardInterrupt 會安全結束並回傳 metadata。"""
        if duration is not None and (not math.isfinite(duration) or duration <= 0):
            raise ValueError("錄製時間必須是有限正數，或省略以等待 Ctrl+C")
        if not math.isfinite(drain_interval) or not 0 < drain_interval <= 5:
            raise ValueError("drain 間隔必須介於 0 到 5 秒")
        if not math.isfinite(progress_interval) or progress_interval <= 0:
            raise ValueError("progress 間隔必須是有限正數")
        stop_requested = stop_requested or (lambda: False)

        session_id = session_id or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
        stop_reason = "exception"
        errors: list[str] = []
        result: dict[str, object] | None = None
        started = False
        start_monotonic: float | None = None
        recording_start: str | None = None
        statistics: dict[int, _PresetStatistics] = {}
        primary_error: BaseException | None = None
        session_metadata: dict[str, object] = {}

        try:
            with self.device_factory(self.board_id, name=self.name, timeout=self.timeout) as device:
                descriptors = self.descriptor_provider(self.board_id, device.board)
                statistics = {preset: _PresetStatistics(descriptor) for preset, descriptor in descriptors.items()}
                capacity = max(int(item["sampling_rate"]) for item in descriptors.values()) * 30
                device.start_stream(capacity)
                started = True
                start_monotonic = self.monotonic()
                recording_start = datetime.now(timezone.utc).isoformat()
                provenance = _session_provenance(
                    board_id=self.board_id,
                    python_version=sys.version,
                    brainflow_python_distribution_version=_installed_brainflow_distribution_version(),
                    brainflow_native_library_version=BoardShim.get_version(),
                )
                session_metadata = {
                    "schema_version": RECORDER_SCHEMA_VERSION,
                    "recorder_version": RECORDER_VERSION,
                    "session_id": session_id,
                    "state": "recording",
                    "device": "Muse S Athena" if self.board_id == int(BoardIds.MUSE_S_ATHENA_BOARD) else "BrainFlow Board",
                    "board_id": self.board_id,
                    **provenance,
                    "os": platform.platform(),
                    "recording_start_wall_clock": recording_start,
                    "recording_start_monotonic_reference": 0.0,
                    "requested_duration_seconds": duration,
                    "recording_configuration": {"drain_interval_seconds": drain_interval,
                                                "progress_interval_seconds": progress_interval,
                                                "per_preset_buffer_capacity_samples": capacity},
                    "descriptors": {str(key): value for key, value in descriptors.items()},
                    "timeline_limit": "保留 BrainFlow Raw Timestamp、package counter、Sample order 與 host monotonic chunk metadata；未宣稱跨 Preset sample-level 同步或 device-accurate absolute time。",
                    "storage_limit": "使用 Phase 5 Canonical Raw Session；不處理訊號，亦不修正 Timestamp。",
                    "storage_enabled": self.storage_enabled,
                }
                self.writer.begin(session_metadata)
                if self.live_consumer is not None:
                    try:
                        self.live_consumer.begin(session_metadata)
                    except BaseException as error:
                        logger.warning("Live Monitor 初始化失敗，將停用顯示端但繼續 Raw Recording：%s", error)
                        self.live_consumer = None
                logger.info("Recorder 已啟動：每 %.3f 秒排空 Buffer；各 Preset 分開保留 Raw rows", drain_interval)
                next_progress = progress_interval
                loop_has_primary_error = False
                try:
                    while duration is None or self.monotonic() - start_monotonic < duration:
                        if stop_requested():
                            raise KeyboardInterrupt()
                        remaining = drain_interval if duration is None else min(drain_interval, duration - (self.monotonic() - start_monotonic))
                        if remaining > 0:
                            self.sleeper(remaining)
                        if stop_requested():
                            raise KeyboardInterrupt()
                        received = self._drain(device, statistics, start_monotonic, final=False)
                        elapsed = self.monotonic() - start_monotonic
                        if elapsed >= next_progress:
                            counts = {preset: state.sample_count for preset, state in statistics.items()}
                            logger.info("已記錄 %.0f 秒；本次 chunk=%s；累計 Samples=%s", elapsed, received, counts)
                            next_progress += progress_interval
                    stop_reason = "duration_completed"
                except KeyboardInterrupt:
                    stop_reason = "user_interrupt"
                    logger.info("收到 Ctrl+C，正在停止串流、排空最後 Buffer 並完成 metadata…")
                except BaseException:
                    loop_has_primary_error = True
                    raise
                finally:
                    final_error: BaseException | None = None
                    if started:
                        try:
                            device.stop_stream()
                            self._drain(device, statistics, start_monotonic, final=True)
                        except BaseException as error:
                            errors.append(f"最後停止或 Buffer drain 失敗：{error}")
                            logger.exception("最後停止或 Buffer drain 失敗")
                            final_error = error
                            if stop_reason != "exception":
                                stop_reason = "exception"
                    elapsed = self.monotonic() - start_monotonic
                    result = {**session_metadata,
                        "schema_version": RECORDER_SCHEMA_VERSION,
                        "recorder_version": RECORDER_VERSION,
                        "session_id": session_id,
                        "state": "completed" if stop_reason != "exception" else "failed",
                        "stop_reason": stop_reason,
                        "recording_start_wall_clock": recording_start,
                        "recording_end_wall_clock": datetime.now(timezone.utc).isoformat(),
                        "actual_runtime_seconds": elapsed,
                        "requested_duration_seconds": duration,
                        "preset_statistics": {str(preset): state.report() for preset, state in statistics.items()},
                        "errors_or_warnings": errors,
                        "finalized": True,
                    }
                    try:
                        self.writer.finalize(result)
                    except BaseException as error:
                        logger.exception("Recorder metadata 寫入失敗")
                        final_error = final_error or error
                    if self.live_consumer is not None:
                        try:
                            self.live_consumer.finish(result)
                        except BaseException as error:
                            logger.warning("Live Monitor 結束通知失敗；Canonical Storage 已完成：%s", error)
                    # 若 loop 已有原始 Exception，讓它繼續向上傳播；cleanup 問題只記錄。
                    # 否則 metadata 已盡力完成後再回報 cleanup 的原始錯誤。
                    if final_error is not None and not loop_has_primary_error:
                        raise final_error
        except BaseException as error:
            primary_error = error
            if not isinstance(error, KeyboardInterrupt):
                logger.exception("Recorder 發生錯誤；Session cleanup 已交由 DeviceSession 處理")
            raise
        finally:
            # 只有正常或 Ctrl+C 路徑會回傳；其他 Exception 維持原始錯誤，不被 cleanup 吞掉。
            if primary_error is None and result is not None:
                logger.info("Recorder 結束：原因=%s；各 Preset Samples=%s", stop_reason,
                            {key: value["sample_count"] for key, value in result["preset_statistics"].items()})
        if result is None:
            raise RuntimeError("Recorder 未建立完整 session metadata")
        return result
