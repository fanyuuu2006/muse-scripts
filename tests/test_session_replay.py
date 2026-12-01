from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from muse_sleep.session_replay import ReplayDevice, SessionReplay
from muse_sleep.storage import CanonicalSessionWriter


class SessionReplayTests(unittest.TestCase):
    def test_nominal_pacing_caps_backlog_and_wraps_without_changing_samples(self):
        descriptors = {0: {"sampling_rate": 4}, 1: {"sampling_rate": 2}}
        signals = {0: np.array([[7.0, 8.0, 9.0]]), 1: np.array([[11.0, 12.0]])}
        device = ReplayDevice(signals, descriptors)
        with patch("muse_sleep.session_replay.time.monotonic", return_value=10.0) as clock:
            device.start_stream(capacity=3)
            clock.return_value = 10.5
            np.testing.assert_array_equal(device.get_board_data(preset=0), [[7.0, 8.0]])
            np.testing.assert_array_equal(device.get_board_data(preset=1), [[11.0]])
            self.assertEqual(device.get_board_data(preset=0).shape, (1, 0))
            clock.return_value = 11.75
            np.testing.assert_array_equal(device.get_board_data(preset=0), [[8.0, 9.0, 7.0]])
            np.testing.assert_array_equal(device.get_board_data(preset=1), [[12.0, 11.0]])

    def test_original_provenance_is_distinct_from_replay(self):
        with TemporaryDirectory() as temp:
            source = Path(temp) / "source"
            writer = CanonicalSessionWriter(source)
            writer.begin({"board_id": 67, "session_id": "original",
                          "recording_start_wall_clock": "2026-01-01T01:00:00+00:00",
                          "descriptors": {"0": {"num_rows": 2, "eeg_channels": [0], "sampling_rate": 4}}})
            original = np.array([[1.0, 2.0], [100.0, 101.0]])
            writer.write_chunk(0, original, {"start_sample_index": 0})
            writer.finalize({"preset_statistics": {"0": {"sample_count": 2, "chunk_count": 1}}})
            factory, _, _, _, provenance = SessionReplay(source)()
            self.assertEqual(provenance["data_source"], "canonical_replay")
            self.assertEqual(provenance["replay_source"]["session_id"], "original")
            self.assertEqual(provenance["replay_source"]["original_recording_start"], "2026-01-01T01:00:00+00:00")
            self.assertFalse(provenance["replay_source"]["human_measurement"])
            with factory() as device:
                np.testing.assert_array_equal(device.arrays[0], original)
