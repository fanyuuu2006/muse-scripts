"""不需要 Athena 硬體的資料字典、檢視與頻譜分析測試。"""

import unittest

import numpy as np

from muse_sleep.data_dictionary import channel_definitions, data_dictionary
from muse_sleep.eeg_bands import BANDS, analyze_eeg, integrate_bands, welch_psd
from muse_sleep.inspection import inspection_report, plot_window, sample_relative_time, value_statistics


P0 = {"name": "MuseAthena", "num_rows": 11, "sampling_rate": 256,
      "package_num_channel": 0, "eeg_channels": [1, 2, 3, 4],
      "eeg_names": ["TP9", "AF7", "AF8", "TP10"], "other_channels": [5, 6, 7, 8],
      "timestamp_channel": 9, "marker_channel": 10}
P1 = {"name": "MuseAthenaAux", "num_rows": 9, "sampling_rate": 52,
      "package_num_channel": 0, "accel_channels": [1, 2, 3], "gyro_channels": [4, 5, 6],
      "timestamp_channel": 7, "marker_channel": 8}
P2 = {"name": "MuseAthenaAnc", "num_rows": 20, "sampling_rate": 64,
      "package_num_channel": 0, "optical_channels": list(range(1, 17)), "battery_channel": 17,
      "timestamp_channel": 18, "marker_channel": 19}


class DataDictionaryTests(unittest.TestCase):
    def test_other_channels_are_extra_eeg_without_invented_electrode_names(self):
        definitions = {item.row: item for item in channel_definitions(0, P0)}
        self.assertEqual(definitions[5].brainflow_name, "other_channels")
        self.assertIn("額外 EEG", definitions[5].chinese_name)
        self.assertIn("未知", definitions[5].chinese_name)
        self.assertEqual(definitions[1].unit, "µV")

    def test_dictionary_includes_every_descriptor_row(self):
        dictionary = data_dictionary({0: P0, 1: P1, 2: P2})
        self.assertEqual(len(dictionary), 40)
        optical = [item for item in dictionary if item["brainflow_name"] == "optical_channels"]
        self.assertEqual(len(optical), 16)
        self.assertTrue(all("HbO" not in item["chinese_name"] for item in optical))


class InspectionTests(unittest.TestCase):
    def test_statistics_do_not_mutate_input(self):
        values = np.array([1.0, np.nan, 3.0, 3.0])
        original = values.copy()
        stats = value_statistics(values)
        self.assertEqual(stats["finite"], 3)
        self.assertEqual(stats["nonfinite"], 1)
        self.assertTrue(stats["has_variation"])
        self.assertTrue(np.array_equal(values, original, equal_nan=True))

    def test_relative_time_uses_nominal_rate_only(self):
        np.testing.assert_allclose(sample_relative_time(4, 2), [0, 0.5, 1, 1.5])

    def test_plot_window_limits_only_visual_data(self):
        source = np.arange(100, dtype=float).reshape(1, 100)
        visual, time = plot_window(source, 10, seconds=3)
        self.assertEqual(visual.shape, (1, 30))
        self.assertEqual(time[-1], 2.9)
        self.assertEqual(source.shape, (1, 100))

    def test_report_keeps_timestamp_and_counter_rows(self):
        data = np.zeros((11, 4))
        data[0] = [1, 2, 3, 4]
        data[9] = [100, 101, 100, 102]
        report = inspection_report({0: data}, {0: P0})
        names = [item["brainflow_name"] for item in report["Preset"]["0"]["channels"]]
        self.assertIn("package_num_channel", names)
        self.assertIn("timestamp_channel", names)


class EegBandsTests(unittest.TestCase):
    def test_welch_detects_alpha_tone(self):
        rate = 256
        time = np.arange(rate * 12) / rate
        frequency, psd = welch_psd(np.sin(2 * np.pi * 10 * time), rate)
        powers = integrate_bands(frequency, psd)
        self.assertGreater(powers["Alpha"], powers["Theta"])
        self.assertGreater(powers["Alpha"], powers["Beta"])

    def test_analysis_reports_explicit_relative_denominator(self):
        data = np.zeros((11, 2048))
        time = np.arange(data.shape[1]) / 256
        for row in P0["eeg_channels"]:
            data[row] = np.sin(2 * np.pi * 10 * time)
        report = analyze_eeg(data, P0)
        self.assertEqual(report["bands_hz"], BANDS)
        self.assertIn("0.5–45", report["channels"]["TP9"]["relative_denominator"])


if __name__ == "__main__":
    unittest.main()
