import unittest

import numpy as np
from brainflow.board_shim import BoardIds, BoardShim

from muse_sleep.prototype import StreamStats, acquire


class PrototypeTests(unittest.TestCase):
    def setUp(self):
        # 刻意使用不同於 Muse 的排列，才能偵測程式是否偷用固定 Channel index。
        self.desc = {"num_rows": 3, "sampling_rate": 10,
                     "timestamp_channel": 0, "eeg_channels": [2]}

    def test_metadata_indices_and_chunk_boundaries(self):
        stats = StreamStats(self.desc)
        stats.update(np.array([[1, 1.1], [0, 0], [3, 4.]]))
        stats.update(np.array([[1.2, 1.3], [0, 0], [5, 6.]]))
        report = stats.report(0.4)
        self.assertEqual(report["Samples Received"], 4)
        self.assertEqual(report["Status"], "PASS")
        self.assertEqual(report["EEG"]["2"]["max"], 6)

    def test_corrupt_timestamps_across_chunks(self):
        stats = StreamStats(self.desc)
        stats.update(np.array([[1, 1.1], [0, 0], [1, 2.]]))
        stats.update(np.array([[1.1, 1, 5], [0, 0, 0], [3, 4, 5.]]))
        report = stats.report(0.5)
        self.assertEqual(report["Timestamp"]["duplicates"], 1)
        self.assertEqual(report["Timestamp"]["backwards"], 1)
        self.assertEqual(report["Timestamp"]["large_gaps"], 1)
        self.assertEqual(report["Status"], "FAIL")

    def test_bad_eeg(self):
        for values in ([0, 0], [3, 3], [np.nan, np.nan], [np.inf, 1]):
            with self.subTest(values=values):
                stats = StreamStats(self.desc)
                stats.update(np.array([[1, 1.1], [0, 0], values]))
                self.assertEqual(stats.report(0.2)["Status"], "FAIL")

    def test_optional_channels_and_empty_data(self):
        desc = {"num_rows": 1, "sampling_rate": 10, "timestamp_channel": 0}
        stats = StreamStats(desc)
        stats.update(np.empty((1, 0)))
        self.assertEqual(stats.report(1)["Status"], "FAIL")
        stats.update(np.array([[1, 1.1]]))
        self.assertEqual(stats.report(0.2)["EEG"], {})

    def test_shape_mismatch_rejected(self):
        with self.assertRaises(ValueError):
            StreamStats(self.desc).update(np.zeros((2, 4)))

    def test_installed_athena_metadata(self):
        for preset in BoardShim.get_board_presets(BoardIds.MUSE_S_ATHENA_BOARD):
            desc = BoardShim.get_board_descr(BoardIds.MUSE_S_ATHENA_BOARD, preset)
            stats = StreamStats(desc)
            self.assertEqual(stats.description, desc)
            for key, value in desc.items():
                if key.endswith("_channels"):
                    self.assertTrue(all(0 <= row < desc["num_rows"] for row in value))

    def test_invalid_duration_rejected_before_connect(self):
        for duration in (0, -1, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                acquire(duration=duration)

    def test_timestamp_issues_are_independent(self):
        for timestamps, expected, absent in (
            ([1, 1], "重複 Timestamp", "Timestamp 倒退"),
            ([1, 0.9], "Timestamp 倒退", "重複 Timestamp"),
            ([1, 1.5], "異常 Timestamp Gap", "重複 Timestamp"),
            ([1, np.nan], "非有限 Timestamp", "Timestamp 倒退"),
        ):
            with self.subTest(timestamps=timestamps):
                stats = StreamStats(self.desc)
                stats.update(np.array([timestamps, [0, 0], [1, 2]]))
                report = stats.report(.2)
                messages = "\n".join(report["Warnings"] + report["Errors"])
                self.assertIn(expected, messages)
                self.assertNotIn(absent, messages)

    def test_burst_jitter_keeps_gap_warning(self):
        desc = dict(self.desc, sampling_rate=250)
        stats = StreamStats(desc)
        timestamps = np.array([1, 1.0155, 1.0156, 1.0157, 1.0158])
        data = np.vstack([timestamps, np.zeros(5), np.arange(1, 6)])
        stats.update(data[:, :2])
        stats.update(data[:, 2:])
        report = stats.report(.02)
        self.assertEqual(report["Timestamp"]["large_gaps"], 1)
        self.assertEqual(report["Timestamp"]["duplicates"], 0)
        self.assertEqual(report["Status"], "WARNING")

    def test_gap_boundary_and_nonfinite_break(self):
        stats = StreamStats(dict(self.desc, sampling_rate=4))
        stats.update(np.array([[0, .75, 1.5001, np.nan, 9], [0]*5, [1,2,3,4,5]]))
        self.assertEqual(stats.gaps, 1)
        self.assertEqual(stats.invalid_time, 1)

    def test_non_eeg_channels_and_battery(self):
        desc = {"num_rows": 5, "sampling_rate": 10, "timestamp_channel": 0,
                "accel_channels": [1], "gyro_channels": [2],
                "optical_channels": [3], "battery_channel": 4}
        stats = StreamStats(desc)
        data = np.array([[1,1.1], [1,2], [3,4], [100,101], [800,800.]])
        original = data.copy()
        stats.update(data)
        report = stats.report(.2)
        self.assertEqual(report["Status"], "PASS")
        self.assertEqual(report["Channels"]["battery_channel"]["4"]["max"], 800)
        np.testing.assert_array_equal(data, original)
        data[3, 0] = np.inf
        stats.update(data)
        self.assertEqual(stats.report(.4)["Status"], "FAIL")


if __name__ == "__main__":
    unittest.main()
