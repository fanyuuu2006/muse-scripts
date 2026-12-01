"""不需 Athena 硬體的長時間 Recorder 回歸測試。"""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

import numpy as np

from muse_sleep.recorder import (
    DirectoryChunkWriter,
    Recorder,
    _session_provenance,
)


DESCRIPTORS = {
    0: {"name": "MuseAthena", "num_rows": 3, "sampling_rate": 8,
        "package_num_channel": 0, "eeg_channels": [1], "timestamp_channel": 2,
        "marker_channel": 2},
    1: {"name": "MuseAthenaAux", "num_rows": 3, "sampling_rate": 4,
        "package_num_channel": 0, "accel_channels": [1], "timestamp_channel": 2,
        "marker_channel": 2},
    2: {"name": "MuseAthenaAnc", "num_rows": 3, "sampling_rate": 2,
        "package_num_channel": 0, "optical_channels": [1], "battery_channel": 1,
        "timestamp_channel": 2, "marker_channel": 2},
}


class FakeBoard:
    """每次 drain 都產生三個 Preset 的 Raw rows，模擬 BrainFlow 消費式 Buffer。"""

    def __init__(self):
        self.calls = {preset: 0 for preset in DESCRIPTORS}

    def get_board_sampling_rate(self, preset):
        return DESCRIPTORS[preset]["sampling_rate"]

    def get_board_data(self, preset=0):
        self.calls[preset] += 1
        count = 2
        start = self.calls[preset] * 10
        values = np.vstack((np.arange(start, start + count),
                            np.arange(start + 100, start + 100 + count),
                            np.arange(start + 200, start + 200 + count))).astype(float)
        return values


class FakeSession:
    instances = []

    def __init__(self, *args, **kwargs):
        self.board = FakeBoard()
        self.started = self.stopped = self.released = False
        self.__class__.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.release_session()
        return False

    def start_stream(self, capacity):
        self.started = True
        self.capacity = capacity

    def stop_stream(self):
        self.stopped = True

    def release_session(self):
        self.released = True


class MemoryWriter:
    """測試 writer 只保留收到的 reference，讓測試驗證 Recorder 沒改 Raw Data。"""

    def __init__(self, fail_after=None):
        self.started = self.final_metadata = None
        self.chunks = []
        self.fail_after = fail_after

    def begin(self, metadata):
        self.started = metadata

    def write_chunk(self, preset, data, metadata):
        if self.fail_after is not None and len(self.chunks) >= self.fail_after:
            raise OSError("模擬 writer 失敗")
        self.chunks.append((preset, data, metadata))

    def finalize(self, metadata):
        self.final_metadata = metadata


def fake_descriptors(board_id, board):
    """使測試不依賴 BrainFlow 裝置 descriptor。"""
    return {preset: dict(description) for preset, description in DESCRIPTORS.items()}


class RecorderTests(unittest.TestCase):
    def setUp(self):
        FakeSession.instances = []
        self.clock = [0.0]

    def monotonic(self):
        return self.clock[0]

    def sleep(self, seconds):
        self.clock[0] += seconds

    def make_recorder(self, writer, **kwargs):
        return Recorder(
            writer=writer, device_factory=FakeSession, descriptor_provider=fake_descriptors,
            monotonic=self.monotonic, sleeper=self.sleep, **kwargs,
        )

    def test_normal_completion_drains_each_preset_without_recorder_history(self):
        writer = MemoryWriter()
        result = self.make_recorder(writer).run(duration=3, drain_interval=1, progress_interval=30)

        self.assertEqual(result["stop_reason"], "duration_completed")
        self.assertEqual(set(item[0] for item in writer.chunks), {0, 1, 2})
        self.assertTrue(all(result["preset_statistics"][str(preset)]["sample_count"] > 0 for preset in DESCRIPTORS))
        self.assertFalse(hasattr(result, "chunks"))
        self.assertEqual(result["preset_statistics"]["0"]["chunk_count"], 4)
        self.assertTrue(FakeSession.instances[-1].stopped)
        self.assertTrue(FakeSession.instances[-1].released)

    def test_raw_values_and_order_reach_writer_unchanged(self):
        writer = MemoryWriter()
        self.make_recorder(writer).run(duration=1, drain_interval=1, progress_interval=30)

        first_preset_zero = next(data for preset, data, _ in writer.chunks if preset == 0)
        np.testing.assert_array_equal(first_preset_zero[0], [10.0, 11.0])
        np.testing.assert_array_equal(first_preset_zero[1], [110.0, 111.0])

    def test_interrupt_final_drains_flushes_and_records_reason(self):
        writer = MemoryWriter()

        def interrupting_sleep(seconds):
            raise KeyboardInterrupt()

        result = Recorder(writer=writer, device_factory=FakeSession, descriptor_provider=fake_descriptors,
                          monotonic=self.monotonic, sleeper=interrupting_sleep).run(
                              duration=None, drain_interval=1, progress_interval=30)

        self.assertEqual(result["stop_reason"], "user_interrupt")
        self.assertTrue(writer.final_metadata["finalized"])
        self.assertEqual(set(item[0] for item in writer.chunks), {0, 1, 2})
        self.assertTrue(FakeSession.instances[-1].released)

    def test_writer_error_is_not_hidden_and_session_is_released(self):
        writer = MemoryWriter(fail_after=0)
        with self.assertRaisesRegex(OSError, "模擬 writer 失敗"):
            self.make_recorder(writer).run(duration=1, drain_interval=1, progress_interval=30)
        self.assertIsNotNone(writer.final_metadata)
        self.assertEqual(writer.final_metadata["stop_reason"], "exception")
        self.assertTrue(FakeSession.instances[-1].released)

    def test_canonical_writer_persists_separate_chunks_and_session_metadata(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "session"
            writer = DirectoryChunkWriter(root)
            result = self.make_recorder(writer).run(duration=1, drain_interval=1, progress_interval=30)

            self.assertTrue((root / "session.json").is_file())
            self.assertTrue((root / "chunks" / "preset_0" / "chunk_000000.npy").is_file())
            saved = np.load(root / "chunks" / "preset_0" / "chunk_000000.npy", allow_pickle=False)
            np.testing.assert_array_equal(saved[0], [10.0, 11.0])
            self.assertEqual(result["preset_statistics"]["0"]["chunk_count"], 2)
            import json
            metadata = json.loads((root / "session.json").read_text(encoding="utf-8"))
            self.assertEqual(metadata["board_id"], 67)
            self.assertEqual(set(metadata["descriptors"]), {"0", "1", "2"})
            self.assertEqual(metadata["raw_session_schema_version"], 1)
            self.assertEqual(metadata["session_state"], "finalized")
            self.assertIn("brainflow_python_distribution_version", metadata)
            self.assertIn("brainflow_native_library_version", metadata)
            self.assertIn("athena_eeg_parser", metadata)

    def test_parser_provenance_maps_confirmed_legacy_and_centered_versions(self):
        legacy = _session_provenance(
            board_id=67, python_version="Python test", brainflow_python_distribution_version="5.22.2",
            brainflow_native_library_version="5.22.2",
        )
        centered = _session_provenance(
            board_id=67, python_version="Python test", brainflow_python_distribution_version="5.23.0",
            brainflow_native_library_version="5.23.0",
        )

        self.assertEqual(legacy["brainflow_version"], "5.22.2")
        self.assertEqual(legacy["athena_eeg_parser"]["profile"], "muse_athena_brainflow_legacy_uncentered")
        self.assertEqual(legacy["athena_eeg_parser"]["eeg_unit"], "uV")
        self.assertEqual(legacy["athena_eeg_parser"]["scale_factor_uV_per_raw_code"], 0.40293040293040294)
        self.assertEqual(legacy["athena_eeg_parser"]["raw_midpoint_code_offset"], 0)
        self.assertEqual(centered["athena_eeg_parser"]["profile"], "muse_athena_brainflow_centered")
        self.assertEqual(centered["athena_eeg_parser"]["eeg_unit"], "uV")
        self.assertEqual(centered["athena_eeg_parser"]["scale_factor_uV_per_raw_code"], 1450 / 16383)
        self.assertEqual(centered["athena_eeg_parser"]["raw_midpoint_code_offset"], 8192)

    def test_unknown_or_mismatched_versions_are_not_misclassified(self):
        unknown = _session_provenance(
            board_id=67, python_version="Python 3.12.10", brainflow_python_distribution_version="5.24.0",
            brainflow_native_library_version="5.24.0",
        )
        mismatch = _session_provenance(
            board_id=67, python_version="Python 3.12.10", brainflow_python_distribution_version="5.23.0",
            brainflow_native_library_version="5.22.2",
        )

        self.assertEqual(unknown["athena_eeg_parser"]["profile"], "unknown")
        self.assertIsNone(unknown["athena_eeg_parser"]["scale_factor_uV_per_raw_code"])
        self.assertIsNone(unknown["athena_eeg_parser"]["raw_midpoint_code_offset"])
        self.assertEqual(mismatch["brainflow_python_distribution_version"], "5.23.0")
        self.assertEqual(mismatch["brainflow_native_library_version"], "5.22.2")
        self.assertEqual(mismatch["athena_eeg_parser"]["profile"], "unknown")
        self.assertIn("版本不一致", mismatch["athena_eeg_parser"]["reason"])


if __name__ == "__main__":
    unittest.main()
