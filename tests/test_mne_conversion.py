"""Canonical Raw Session 到 MNE RawArray 的回歸測試；不需要 Athena。"""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

import numpy as np

from muse_sleep.mne_conversion import UV_TO_V, raw_session_to_mne
from muse_sleep.storage import CanonicalSessionWriter


DESCRIPTOR = {
    "name": "MuseAthena", "num_rows": 11, "sampling_rate": 123,
    "package_num_channel": 0, "eeg_channels": [1, 2, 3, 4],
    "eeg_names": "TP9,AF7,AF8,TP10", "other_channels": [5, 6, 7, 8],
    "timestamp_channel": 9, "marker_channel": 10,
}


def write_session(root: Path, matrix: np.ndarray) -> Path:
    """建立最小 Canonical Session，讓 conversion test 使用正式 RawSession loader。"""
    writer = CanonicalSessionWriter(root)
    writer.begin({"session_id": "mne-test", "descriptors": {"0": DESCRIPTOR},
                  "timeline_limit": "未處理 Raw Timestamp"})
    writer.write_chunk(0, matrix, {"start_sample_index": 0, "sample_count": matrix.shape[1]})
    writer.finalize({"preset_statistics": {"0": {"sample_count": matrix.shape[1], "chunk_count": 1}}})
    return root


class MneConversionTests(unittest.TestCase):
    def _matrix(self) -> np.ndarray:
        matrix = np.zeros((11, 5), dtype=np.float64)
        matrix[1] = [100.0, 200.0, 300.0, 400.0, 500.0]
        matrix[2] = [-50.0, -25.0, 0.0, 25.0, 50.0]
        matrix[3] = [1.0, 2.0, 3.0, 4.0, 5.0]
        matrix[4] = [9.0, 8.0, 7.0, 6.0, 5.0]
        matrix[5:9] = 999.0
        return matrix

    def test_runtime_mapping_units_sample_order_and_raw_immutability(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "session"
            matrix = self._matrix()
            write_session(root, matrix)
            chunk_path = root / "chunks" / "preset_0" / "chunk_000000.npy"
            before = chunk_path.read_bytes()

            raw, report = raw_session_to_mne(root)

            self.assertEqual(raw.ch_names, ["TP9", "AF7", "AF8", "TP10"])
            self.assertEqual(raw.get_channel_types(), ["eeg"] * 4)
            self.assertEqual(raw.info["sfreq"], 123.0)
            self.assertEqual(raw.n_times, 5)
            self.assertTrue(np.array_equal(raw.get_data(), matrix[[1, 2, 3, 4]] * UV_TO_V))
            self.assertEqual(chunk_path.read_bytes(), before)
            self.assertEqual(report["source_rows"], [1, 2, 3, 4])
            self.assertNotIn("unknown", " ".join(raw.ch_names).lower())
            self.assertIn("sample-relative", report["timeline_mode"])

    def test_nan_is_preserved_without_repair(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "session"
            matrix = self._matrix()
            matrix[1, 2] = np.nan
            write_session(root, matrix)

            raw, _ = raw_session_to_mne(root)

            self.assertTrue(np.isnan(raw.get_data()[0, 2]))

    def test_standard_montage_is_set_only_for_known_runtime_names(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "session"
            write_session(root, self._matrix())

            raw, report = raw_session_to_mne(root)

            self.assertEqual(report["montage"].split("（")[0], "colin27_1020")
            self.assertIsNotNone(raw.get_montage())


if __name__ == "__main__":
    unittest.main()
