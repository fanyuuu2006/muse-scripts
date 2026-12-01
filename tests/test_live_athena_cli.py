"""一般使用入口的 CLI 測試；不連線 Athena，也不啟動 matplotlib。"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from muse_sleep.storage import CanonicalSessionWriter
from muse_sleep.recorder import DiscardingChunkWriter
from scripts import live_athena


DESCRIPTORS = {
    "0": {"name": "MuseAthena", "num_rows": 11, "sampling_rate": 256},
    "1": {"name": "MuseAthenaAux", "num_rows": 9, "sampling_rate": 52},
    "2": {"name": "MuseAthenaAnc", "num_rows": 20, "sampling_rate": 64},
}


def write_finalized_session(root: Path) -> None:
    """建立最小 finalized Session，測試一般入口的 summary 與 validation。"""
    writer = CanonicalSessionWriter(root)
    writer.begin({"session_id": "live-cli-test", "descriptors": DESCRIPTORS})
    statistics = {}
    for preset, descriptor in DESCRIPTORS.items():
        matrix = np.arange(int(descriptor["num_rows"]) * 3, dtype=np.float64).reshape(int(descriptor["num_rows"]), 3)
        writer.write_chunk(int(preset), matrix, {"start_sample_index": 0, "sample_count": 3})
        statistics[preset] = {"sample_count": 3, "chunk_count": 1}
    writer.finalize({"preset_statistics": statistics, "actual_runtime_seconds": 3.0,
                     "stop_reason": "duration_completed"})


class LiveAthenaCliTests(unittest.TestCase):
    def test_live_only_sink_creates_no_storage_files_and_retains_no_history(self):
        """Live-only sink 接收 Raw matrix 後不建立 Session、chunk 或歷史 buffer。"""
        writer = DiscardingChunkWriter()
        writer.begin({"descriptors": DESCRIPTORS})
        raw = np.arange(33, dtype=np.float64).reshape(11, 3)
        writer.write_chunk(0, raw, {"sample_count": 3})
        writer.finalize({"stop_reason": "user_interrupt"})
        self.assertFalse(hasattr(writer, "chunks"))
        self.assertFalse(getattr(writer, "persistent", True))

    def test_default_command_enables_live_and_uses_existing_ascii_workaround(self):
        args = SimpleNamespace(duration=None, drain_interval=1, progress_interval=30,
                               live_window=10, debug=False, record=False)
        command = live_athena.recorder_command(args, Path("data/sessions/example"), Path("project"))
        self.assertIn("diagnose_ascii_path.py", command[1])
        self.assertIn("--recorder", command)
        self.assertIn("--live", command)
        self.assertIn("--user-facing", command)
        self.assertIn("--discard", command)
        self.assertNotIn("--duration", command)
        self.assertNotIn("--debug", command)

    def test_duration_and_debug_are_forwarded_without_changing_defaults(self):
        args = SimpleNamespace(duration=30, drain_interval=2, progress_interval=15,
                               live_window=8, debug=True, record=True)
        command = live_athena.recorder_command(args, Path("data/sessions/example"), Path("project"))
        self.assertEqual(command[command.index("--duration") + 1], "30")
        self.assertEqual(command[command.index("--drain-interval") + 1], "2")
        self.assertEqual(command[command.index("--progress-interval") + 1], "15")
        self.assertEqual(command[command.index("--live-window") + 1], "8")
        self.assertIn("--debug", command)

    def test_record_only_uses_ascii_workaround_without_live_monitor(self):
        args = SimpleNamespace(duration=28800, drain_interval=1, progress_interval=300,
                               live_window=10, debug=False, record=True, record_only=True)
        command = live_athena.recorder_command(args, Path("data/sessions/example"), Path("project"))
        self.assertIn("--recorder", command)
        self.assertNotIn("--live", command)
        self.assertNotIn("--discard", command)
        self.assertEqual(command[command.index("--duration") + 1], "28800")

    def test_completed_run_reports_finalized_session_and_storage_pass(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "session"
            write_finalized_session(output)
            with patch("sys.argv", ["live_athena.py", "--record", "--duration", "30", "--output", str(output)]), \
                 patch("scripts.live_athena.subprocess.Popen", return_value=SimpleNamespace(wait=lambda: 0)), \
                 patch("builtins.print") as printed:
                self.assertEqual(live_athena.main(), 0)
            rendered = "\n".join(" ".join(str(item) for item in call.args) for call in printed.call_args_list)
            self.assertIn("Session 已 finalized", rendered)
            self.assertIn("Storage Integrity：PASS", rendered)
            self.assertIn("EEG Samples：3", rendered)

    def test_interrupt_returns_130_without_hiding_it(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "session"
            outcomes = iter([KeyboardInterrupt(), 130])

            def wait():
                outcome = next(outcomes)
                if isinstance(outcome, BaseException):
                    raise outcome
                return outcome

            with patch("sys.argv", ["live_athena.py", "--output", str(output)]), \
                 patch("scripts.live_athena.subprocess.Popen", return_value=SimpleNamespace(wait=wait)), \
                 patch("builtins.print") as printed:
                self.assertEqual(live_athena.main(), 130)
            rendered = "\n".join(" ".join(str(item) for item in call.args) for call in printed.call_args_list)
            self.assertIn("收到 Ctrl+C；正在等待 Live Session 安全停止", rendered)
            self.assertIn("未建立 Raw Data Session", rendered)
            self.assertNotIn("正在停止錄製", rendered)


if __name__ == "__main__":
    unittest.main()
