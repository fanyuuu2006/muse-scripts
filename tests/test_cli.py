"""驗證中文摘要與參數說明，不依賴真機。"""
import contextlib
import io
import unittest
import numpy as np
from muse_sleep.cli import ChineseArgumentParser, format_summary
from muse_sleep.prototype import StreamStats


class CliTests(unittest.TestCase):
    def test_chinese_help(self):
        parser = ChineseArgumentParser(description="擷取測試")
        text = parser.format_help()
        self.assertIn("用法：", text)
        self.assertIn("顯示使用說明", text)
        self.assertNotIn("show this help", text)

    def test_chinese_argument_error(self):
        parser = ChineseArgumentParser()
        parser.add_argument("--duration", type=float)
        output = io.StringIO()
        with contextlib.redirect_stderr(output), self.assertRaises(SystemExit):
            parser.parse_args(["--duration", "abc"])
        self.assertIn("無效的數值", output.getvalue())

    def test_summary_has_separate_issues_and_channel_values(self):
        desc = {"name": "測試", "num_rows": 2, "sampling_rate": 10,
                "timestamp_channel": 0, "eeg_channels": [1], "eeg_names": "TP9"}
        stats = StreamStats(desc)
        stats.update(np.array([[1, 1.5], [1,2]]))
        report = stats.report(.2)
        text = format_summary({"Status": "WARNING", "Recording Duration": .2,
                               "Presets": {"0": {**report, "BrainFlow Descriptor": desc}}})
        self.assertIn("收到 Samples：2", text)
        self.assertIn("數值變化：是", text)
        self.assertIn("TP9", text)
        self.assertIn("異常 Timestamp Gap", text)
        self.assertNotIn("偵測到重複 Timestamp", text)
