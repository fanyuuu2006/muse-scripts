"""Live Monitor 資料流測試；不開啟 GUI，也不需要 Athena。"""

from __future__ import annotations

import unittest

import numpy as np

from muse_sleep.live_monitor import LiveMonitorCore
from muse_sleep.recorder import Recorder
from tests.test_recorder import FakeSession, MemoryWriter, fake_descriptors


DESCRIPTORS = {
    "0": {"name": "MuseAthena", "num_rows": 3, "sampling_rate": 8,
          "eeg_channels": [1], "eeg_names": ["TP9"], "timestamp_channel": 2,
          "package_num_channel": 0, "marker_channel": 2},
    "1": {"name": "MuseAthenaAux", "num_rows": 3, "sampling_rate": 4,
          "accel_channels": [1], "gyro_channels": [2], "timestamp_channel": 2,
          "package_num_channel": 0, "marker_channel": 2},
    "2": {"name": "MuseAthenaAnc", "num_rows": 3, "sampling_rate": 2,
          "optical_channels": [1], "battery_channel": 1, "timestamp_channel": 2,
          "package_num_channel": 0, "marker_channel": 2},
}


def metadata():
    """建立 Live Monitor 所需的 recorder session metadata。"""
    return {"descriptors": DESCRIPTORS, "device": "Muse S Athena", "board_id": 67}


class FailingConsumer:
    """模擬 viewer publish failure；Recorder 必須繼續寫入。"""

    def begin(self, value):
        pass

    def publish(self, preset, data, chunk_metadata):
        raise RuntimeError("模擬 viewer failure")

    def finish(self, result):
        pass

    def disable(self, reason):
        self.reason = reason


class LiveMonitorTests(unittest.TestCase):
    def test_rolling_buffer_keeps_only_latest_window_for_each_preset(self):
        monitor = LiveMonitorCore(window_seconds=1, queue_capacity=16)
        monitor.begin(metadata())
        for start in range(0, 40, 4):
            monitor.publish(0, np.arange(start, start + 12, dtype=float).reshape(3, 4), {})
        monitor.consume_pending()

        latest = monitor.snapshot(0)
        self.assertEqual(latest.shape, (3, 8))
        np.testing.assert_array_equal(latest[0], [32, 33, 34, 35, 36, 37, 38, 39])
        self.assertLessEqual(monitor.buffered_sample_count(0), 8)

    def test_publish_copies_display_data_without_mutating_recorder_raw_matrix(self):
        monitor = LiveMonitorCore(window_seconds=2, queue_capacity=8)
        monitor.begin(metadata())
        raw = np.arange(12, dtype=float).reshape(3, 4)
        original = raw.copy()
        monitor.publish(0, raw, {})
        raw[:, :] = -1
        monitor.consume_pending()

        np.testing.assert_array_equal(monitor.snapshot(0), original)

    def test_slow_consumer_drops_display_only_and_bounds_queue(self):
        monitor = LiveMonitorCore(window_seconds=1, queue_capacity=2)
        monitor.begin(metadata())
        for index in range(20):
            monitor.publish(0, np.full((3, 4), index, dtype=float), {})

        self.assertLessEqual(monitor.pending_count, 2)
        self.assertGreater(monitor.dropped_display_chunks, 0)
        monitor.consume_pending()
        self.assertLessEqual(monitor.buffered_sample_count(0), 8)

    def test_recorder_storage_continues_when_live_consumer_fails(self):
        clock = [0.0]

        def monotonic():
            return clock[0]

        def sleep(seconds):
            clock[0] += seconds

        writer = MemoryWriter()
        consumer = FailingConsumer()
        result = Recorder(writer=writer, live_consumer=consumer, device_factory=FakeSession,
                          descriptor_provider=fake_descriptors, monotonic=monotonic, sleeper=sleep).run(
                              duration=2, drain_interval=1, progress_interval=30)

        self.assertEqual(result["stop_reason"], "duration_completed")
        self.assertTrue(writer.chunks)
        self.assertTrue(hasattr(consumer, "reason"))

    def test_live_consumer_does_not_change_writer_raw_values_or_no_live_mode(self):
        clock = [0.0]

        def monotonic():
            return clock[0]

        def sleep(seconds):
            clock[0] += seconds

        monitor = LiveMonitorCore(window_seconds=10, queue_capacity=1)
        writer = MemoryWriter()
        result = Recorder(writer=writer, live_consumer=monitor, device_factory=FakeSession,
                          descriptor_provider=fake_descriptors, monotonic=monotonic, sleeper=sleep).run(
                              duration=1, drain_interval=1, progress_interval=30)
        first = next(data for preset, data, _ in writer.chunks if preset == 0)
        np.testing.assert_array_equal(first[0], [10.0, 11.0])
        self.assertEqual(result["stop_reason"], "duration_completed")

    def test_disabled_or_closed_viewer_does_not_stop_recorder_storage(self):
        clock = [0.0]

        def monotonic():
            return clock[0]

        def sleep(seconds):
            clock[0] += seconds

        monitor = LiveMonitorCore(window_seconds=10, queue_capacity=1)
        monitor.disable("模擬使用者關閉視窗")
        writer = MemoryWriter()
        result = Recorder(writer=writer, live_consumer=monitor, device_factory=FakeSession,
                          descriptor_provider=fake_descriptors, monotonic=monotonic, sleeper=sleep).run(
                              duration=1, drain_interval=1, progress_interval=30)
        self.assertEqual(result["stop_reason"], "duration_completed")
        self.assertTrue(writer.chunks)


if __name__ == "__main__":
    unittest.main()
