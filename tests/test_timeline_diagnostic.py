import sys
import unittest
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from diagnose_athena_timeline import _fit_timeline, _segment_fits  # noqa: E402


class TimelineDiagnosticTests(unittest.TestCase):
    def test_fit_reports_rate_drift_without_changing_samples(self):
        checkpoints = [
            {"累積 Sample 數": 100, "host monotonic read-end 秒": 1.01},
            {"累積 Sample 數": 200, "host monotonic read-end 秒": 2.02},
            {"累積 Sample 數": 300, "host monotonic read-end 秒": 3.03},
        ]
        report = _fit_timeline(checkpoints, sampling_rate=100)
        self.assertAlmostEqual(report["線性回歸 host/nominal 斜率"], 1.01)
        self.assertAlmostEqual(report["估計 drift ppm"], 10_000)
        self.assertEqual(checkpoints[0]["累積 Sample 數"], 100)

    def test_fit_requires_multiple_checkpoints(self):
        self.assertIsNone(_fit_timeline([], 256))
        self.assertIsNone(_fit_timeline([
            {"累積 Sample 數": 1, "host monotonic read-end 秒": 1.0},
            {"累積 Sample 數": 2, "host monotonic read-end 秒": 2.0},
        ], 256))

    def test_segment_fits_keeps_early_and_late_measurements_separate(self):
        checkpoints = [
            {"累積 Sample 數": sample, "host monotonic read-end 秒": sample / 100 * 1.01}
            for sample in (100, 200, 300, 400, 500, 600)
        ]
        result = _segment_fits(checkpoints, 100)
        self.assertAlmostEqual(result["前半段"]["估計 drift ppm"], 10_000)
        self.assertAlmostEqual(result["後半段"]["估計 drift ppm"], 10_000)


if __name__ == "__main__":
    unittest.main()
