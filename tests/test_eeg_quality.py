"""不需 Athena 硬體的 EEG 品質診斷回歸測試。"""

import unittest
import importlib.util
import json
from pathlib import Path
import tempfile

import numpy as np

from muse_sleep.eeg_quality import (
    EEG_BOUNDARY_MAX_UV,
    EEG_SCALE_FACTOR_UV,
    analyze_eeg_quality,
    quality_for_window,
)
from muse_sleep.storage import CanonicalSessionWriter


SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "analyze_session_eeg_quality.py"
SPEC = importlib.util.spec_from_file_location("analyze_session_eeg_quality", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
SESSION_ANALYZER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SESSION_ANALYZER)

DIAGNOSTIC_SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "diagnose_eeg_quality.py"
DIAGNOSTIC_SPEC = importlib.util.spec_from_file_location("diagnose_eeg_quality", DIAGNOSTIC_SCRIPT_PATH)
assert DIAGNOSTIC_SPEC is not None and DIAGNOSTIC_SPEC.loader is not None
DIAGNOSTIC = importlib.util.module_from_spec(DIAGNOSTIC_SPEC)
DIAGNOSTIC_SPEC.loader.exec_module(DIAGNOSTIC)


DESCRIPTOR = {
    "name": "MuseAthena", "num_rows": 11, "sampling_rate": 256,
    "eeg_channels": [1, 2, 3, 4], "eeg_names": ["TP9", "AF7", "AF8", "TP10"],
}


def eeg_matrix(samples=512):
    """建立有輕微變化、沒有 boundary value 的最小 EEG 矩陣。"""
    data = np.zeros((11, samples), dtype=float)
    time = np.arange(samples) / 256
    for row in DESCRIPTOR["eeg_channels"]:
        data[row] = 100 + row + np.sin(time * 2 * np.pi * 8)
    return data


class EegQualityTests(unittest.TestCase):
    def test_finite_clean_signal_does_not_fail_nonfinite_rule(self):
        """零個 nonfinite Samples 必須通過「任一 nonfinite 即 FAIL」規則。"""
        report = analyze_eeg_quality(eeg_matrix(), DESCRIPTOR)

        self.assertEqual(report["channels"]["TP9"]["rules"][0]["status"], "PASS")
        self.assertEqual(report["channels"]["TP9"]["status"], "PASS")

    def test_boundary_values_are_measured_without_mutating_raw_data(self):
        data = eeg_matrix()
        data[1, :20] = 0.0
        data[1, 20:40] = EEG_BOUNDARY_MAX_UV
        original = data.copy()

        report = analyze_eeg_quality(data, DESCRIPTOR)

        channel = report["channels"]["TP9"]
        self.assertEqual(channel["boundary_values"]["near_zero"]["count"], 20)
        self.assertEqual(channel["boundary_values"]["near_upper"]["count"], 20)
        self.assertTrue(np.array_equal(data, original))
        self.assertIn("14-bit", report["source_facts"]["eeg_raw_encoding"])

    def test_flatline_and_extreme_jump_are_reported_with_positions(self):
        data = eeg_matrix()
        data[2, 100:400] = 250.0
        data[2, 400] = 2000.0

        report = analyze_eeg_quality(data, DESCRIPTOR)

        channel = report["channels"]["AF7"]
        self.assertGreaterEqual(channel["flatline"]["long_run_count"], 1)
        self.assertTrue(any(item["start_sample_index"] == 100 for item in channel["flatline"]["runs"]))
        self.assertGreaterEqual(channel["extreme_jumps"]["count"], 1)
        self.assertEqual(channel["status"], "FAIL")

    def test_simultaneous_boundary_events_are_reported_without_assigning_cause(self):
        data = eeg_matrix()
        data[1:5, 50:100] = 0.0

        report = analyze_eeg_quality(data, DESCRIPTOR)

        simultaneous = report["cross_channel"]["simultaneous_boundary_runs"]
        self.assertTrue(any(item["start_sample_index"] == 50 for item in simultaneous))
        self.assertNotIn("接觸不良", str(report))

    def test_window_gate_is_invalid_when_any_named_channel_fails(self):
        data = eeg_matrix()
        data[3, :200] = EEG_BOUNDARY_MAX_UV

        report = quality_for_window(data[:, :256], DESCRIPTOR)

        self.assertEqual(report["status"], "FAIL")
        self.assertFalse(report["psd_comparison_eligible"])
        self.assertGreater(EEG_SCALE_FACTOR_UV, 0)

    def test_canonical_session_adapter_preserves_raw_and_uses_runtime_mapping(self):
        """Canonical loader 可直接交給既有品質核心，且不改動磁碟上的 Raw matrix。"""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "session"
            writer = CanonicalSessionWriter(root)
            writer.begin({"session_id": "quality-adapter", "descriptors": {"0": DESCRIPTOR},
                          "timeline_limit": "未處理 Timestamp"})
            raw = eeg_matrix(512)
            raw[1, :8] = 0.0
            raw[2, 100] = EEG_BOUNDARY_MAX_UV
            writer.write_chunk(0, raw, {"start_sample_index": 0, "sample_count": 512})
            writer.finalize({"preset_statistics": {"0": {"sample_count": 512, "chunk_count": 1}}})
            before = (root / "chunks" / "preset_0" / "chunk_000000.npy").read_bytes()

            report_path, report = SESSION_ANALYZER.analyze_session(root, root / "analysis")

            self.assertTrue(report_path.is_file())
            self.assertEqual(report["quality"]["channels"]["TP9"]["boundary_values"]["near_zero"]["count"], 8)
            self.assertEqual(report["descriptor"]["eeg_channels"], [1, 2, 3, 4])
            self.assertEqual(before, (root / "chunks" / "preset_0" / "chunk_000000.npy").read_bytes())
            saved = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["quality"]["channels"]["TP9"]["status"], report["quality"]["channels"]["TP9"]["status"])

    def test_controlled_segment_metrics_keep_threshold_and_report_sensitivity(self):
        """受控實驗的分段指標保留正式 500 µV 規則，額外門檻只作敏感度分析。"""
        samples = 90 * 256
        data = eeg_matrix(samples)
        data[1, 60 * 256 + 1:60 * 256 + 20] = 2000.0
        events = {
            "eyes_open_still": {"actual_start_monotonic_seconds": 0, "actual_end_monotonic_seconds": 30},
            "eyes_closed_still": {"actual_start_monotonic_seconds": 30, "actual_end_monotonic_seconds": 60},
            "blink": {"actual_start_monotonic_seconds": 60, "actual_end_monotonic_seconds": 70},
            "turn_head": {"actual_start_monotonic_seconds": 70, "actual_end_monotonic_seconds": 80},
            "recovery_still": {"actual_start_monotonic_seconds": 80, "actual_end_monotonic_seconds": 90},
        }
        segments = DIAGNOSTIC._segment_eeg_metrics(data, DESCRIPTOR, events)

        blink = segments["blink"]["quality_gate"]["quality"]["channels"]["TP9"]
        self.assertEqual(segments["recovery_still"]["sample_relative_window"]["sample_count"], 2560)
        self.assertIn("500", blink["adjacent_absolute_difference_uV"]["sensitivity_ratio"])
        self.assertEqual(blink["extreme_jumps"]["threshold_uV"], 500.0)

    def test_quality_report_json_conversion_handles_psd_arrays(self):
        """通過 quality gate 的 PSD frequency/array 結果必須能寫入 JSON。"""
        self.assertEqual(DIAGNOSTIC._json_default(np.array([1.0, 2.0])), [1.0, 2.0])


if __name__ == "__main__":
    unittest.main()
