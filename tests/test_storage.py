"""Canonical Raw Session Storage 的離線回歸測試。"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

from muse_sleep.storage import (
    CanonicalSessionWriter,
    RawSession,
    SessionFormatError,
    validate_session,
)


DESCRIPTORS = {
    "0": {"name": "MuseAthena", "num_rows": 3, "sampling_rate": 256,
          "package_num_channel": 0, "eeg_channels": [1], "timestamp_channel": 2,
          "marker_channel": 2},
    "1": {"name": "MuseAthenaAux", "num_rows": 4, "sampling_rate": 52,
          "package_num_channel": 0, "accel_channels": [1], "gyro_channels": [2],
          "timestamp_channel": 3, "marker_channel": 3},
    "2": {"name": "MuseAthenaAnc", "num_rows": 5, "sampling_rate": 64,
          "package_num_channel": 0, "optical_channels": [1, 2], "battery_channel": 3,
          "timestamp_channel": 4, "marker_channel": 4},
}


def session_metadata():
    """建立最小但完整的 Recorder 初始 metadata。"""
    return {
        "session_id": "storage-test", "board_id": 67, "device": "Muse S Athena",
        "brainflow_version": "5.22.2", "recording_start_wall_clock": "2026-09-22T00:00:00+00:00",
        "recording_start_monotonic_reference": 0.0, "requested_duration_seconds": 1,
        "descriptors": DESCRIPTORS,
        "timeline_limit": "保留 Raw Timestamp；不宣稱裝置精確時間或跨 Preset 同步。",
    }


def chunk(rows, start, count=3):
    """建立可辨識 row、順序與 NaN 位元表示的 float64 Raw matrix。"""
    result = np.arange(rows * count, dtype=np.float64).reshape(rows, count) + start * 100
    result[0, 0] = np.nan
    return result


def chunk_metadata(start, count):
    return {"start_sample_index": start, "sample_count": count,
            "host_monotonic_read_start_seconds": start / 100,
            "host_monotonic_read_end_seconds": (start + count) / 100,
            "raw_data_limit": "測試用 metadata；Raw data 未修改。"}


def write_complete_session(root: Path):
    """寫入三個 Preset、Preset 0 兩個 chunks 的 finalized session。"""
    writer = CanonicalSessionWriter(root)
    writer.begin(session_metadata())
    originals = {}
    for preset_text, descriptor in DESCRIPTORS.items():
        preset = int(preset_text)
        first = chunk(descriptor["num_rows"], 0)
        originals[(preset, 0)] = first.copy()
        writer.write_chunk(preset, first, chunk_metadata(0, first.shape[1]))
        if preset == 0:
            second = chunk(descriptor["num_rows"], 3, count=2)
            originals[(preset, 1)] = second.copy()
            writer.write_chunk(preset, second, chunk_metadata(3, second.shape[1]))
    writer.finalize({"stop_reason": "duration_completed", "actual_runtime_seconds": 1.0,
                     "preset_statistics": {"0": {"sample_count": 5, "chunk_count": 2},
                                           "1": {"sample_count": 3, "chunk_count": 1},
                                           "2": {"sample_count": 3, "chunk_count": 1}}})
    return originals


class StorageTests(unittest.TestCase):
    def test_exact_round_trip_keeps_shape_dtype_order_and_nan_bits(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "session"
            originals = write_complete_session(root)
            loaded = RawSession(root).load_preset(0)
            expected = np.concatenate([originals[(0, 0)], originals[(0, 1)]], axis=1)

            self.assertEqual(loaded.shape, expected.shape)
            self.assertEqual(loaded.dtype, expected.dtype)
            self.assertTrue(np.array_equal(loaded, expected, equal_nan=True))
            self.assertEqual(loaded.tobytes(), expected.tobytes())

    def test_iterate_chunks_uses_explicit_chunk_index_order(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "session"
            originals = write_complete_session(root)
            chunks = list(RawSession(root).iterate_chunks(0))

            self.assertEqual(len(chunks), 2)
            self.assertEqual(chunks[0].shape[1], 3)
            self.assertEqual(chunks[1].shape[1], 2)
            self.assertEqual(chunks[0].tobytes(), originals[(0, 0)].tobytes())

    def test_validator_accepts_complete_three_preset_session(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "session"
            write_complete_session(root)
            result = validate_session(root)
            self.assertEqual(result["status"], "PASS")
            self.assertEqual(result["presets"]["0"]["actual_sample_count"], 5)

    def test_missing_chunk_and_metadata_mismatch_fail(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "session"
            write_complete_session(root)
            (root / "chunks" / "preset_0" / "chunk_000001.npy").unlink()
            result = validate_session(root)
            self.assertEqual(result["status"], "FAIL")
            self.assertIn("不存在", "\n".join(result["errors"]))

    def test_final_metadata_total_mismatch_fails(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "session"
            write_complete_session(root)
            session_path = root / "session.json"
            metadata = json.loads(session_path.read_text(encoding="utf-8"))
            metadata["preset_statistics"]["0"]["sample_count"] = 999
            session_path.write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")
            result = validate_session(root)
            self.assertEqual(result["status"], "FAIL")
            self.assertIn("metadata sample_count", "\n".join(result["errors"]))

    def test_duplicate_index_and_overlap_fail(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "session"
            write_complete_session(root)
            sidecar = root / "chunks" / "preset_0" / "chunk_000001.json"
            content = json.loads(sidecar.read_text(encoding="utf-8"))
            content["chunk_index"] = 0
            content["start_sample_index"] = 2
            sidecar.write_text(json.dumps(content, ensure_ascii=False), encoding="utf-8")
            result = validate_session(root)
            self.assertEqual(result["status"], "FAIL")
            self.assertIn("chunk index", "\n".join(result["errors"]))

    def test_checksum_detects_corrupt_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "session"
            write_complete_session(root)
            path = root / "chunks" / "preset_1" / "chunk_000000.npy"
            content = bytearray(path.read_bytes())
            content[-1] ^= 0x01
            path.write_bytes(content)
            result = validate_session(root)
            self.assertEqual(result["status"], "FAIL")
            self.assertIn("SHA-256", "\n".join(result["errors"]))

    def test_incomplete_session_recovers_completed_chunks_and_ignores_temporary_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "session"
            writer = CanonicalSessionWriter(root)
            writer.begin(session_metadata())
            original = chunk(3, 0)
            writer.write_chunk(0, original, chunk_metadata(0, 3))
            (root / "chunks" / "preset_0" / "orphan.npy.tmp").write_bytes(b"partial")

            result = validate_session(root)
            self.assertEqual(result["status"], "WARNING")
            self.assertEqual(result["recoverable_until_sample_exclusive"]["0"], 3)
            loaded = RawSession(root).load_preset(0)
            self.assertEqual(loaded.tobytes(), original.tobytes())
            self.assertIn("暫存檔", "\n".join(result["warnings"]))

    def test_unknown_schema_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "session"
            write_complete_session(root)
            metadata_path = root / "session.json"
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            metadata["raw_session_schema_version"] = 999
            metadata_path.write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")
            with self.assertRaisesRegex(SessionFormatError, "不支援"):
                RawSession(root)


if __name__ == "__main__":
    unittest.main()
