"""Worker for the Windows recorder. One thread owns the device and temporary session."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
import ctypes
import errno
from importlib import metadata, util
import logging
from pathlib import Path
from queue import Empty, Queue
import shutil
import sys
import tempfile
import threading
import time
from uuid import uuid4

import numpy as np

from muse_sleep.data_dictionary import data_dictionary
from muse_sleep.live_monitor import LiveMonitorCore
from muse_sleep.storage import CanonicalSessionWriter, _sha256

LOG = logging.getLogger(__name__)
BRAINFLOW_VERSION = "5.23.0"
POLL_SECONDS = 0.25
CHUNK_SECONDS = 5.0
STALE_SECONDS = 4.0
EEG_TIMEOUT = 12.0
POLL_GAP_SECONDS = 5.0
MIN_FREE_BYTES = 128 * 1024**2
PENDING_DIR = ".muse-pending"
LEGACY_INFO_FIELDS = {"name": "experiment", "user_code": "participant_code", "tags": "condition", "notes": "notes"}


@dataclass(frozen=True)
class Stamp:
    utc: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    mono: float = field(default_factory=time.monotonic)

    def json(self) -> dict:
        return {"utc": self.utc.isoformat(), "host_monotonic_seconds": self.mono}


@dataclass(frozen=True)
class Command:
    number: int
    action: str
    details: dict
    stamp: Stamp = field(default_factory=Stamp)


def _prevent_idle_sleep(active: bool) -> bool:
    if sys.platform != "win32":
        return True
    flags = 0x80000000 | (0x00000001 if active else 0)
    call = ctypes.windll.kernel32.SetThreadExecutionState
    call.argtypes = [ctypes.c_uint32]
    call.restype = ctypes.c_uint32
    return bool(call(flags))


def _check_space(path: Path) -> None:
    if shutil.disk_usage(path).free < MIN_FREE_BYTES:
        raise OSError("暫存磁碟剩餘空間低於 128 MiB，請釋出空間或更換資料夾。")


def recording_folders(base: Path) -> list[Path]:
    pending = base.resolve() / PENDING_DIR
    try:
        return sorted(
            (p for p in pending.iterdir() if p.is_dir() and not p.is_symlink()
             and ((p / "session.json").is_file() or (p / "chunks").is_dir())),
            key=lambda p: p.name, reverse=True,
        )
    except FileNotFoundError:
        return []


def save_recording(source: Path, destination: Path, *, staging_base: Path) -> str:
    """Publish a whole session. Cross-volume copies are verified before publication."""
    staging = (staging_base / PENDING_DIR).resolve(strict=True)
    source, destination = source.resolve(strict=True), destination.absolute()
    if source.parent != staging or not source.name.startswith("muse-"):
        raise ValueError("只能保存目前錄製工具的暫存 Session。")
    if destination.exists():
        raise FileExistsError("保存位置已有同名資料夾，請改用新的 Session 名稱。")
    target = destination.resolve()
    if target == source or source in target.parents or PENDING_DIR.casefold() in {part.casefold() for part in target.parts}:
        raise ValueError("請選擇暫存區外的保存位置。")
    try:
        source.rename(destination)
        return ""
    except OSError as exc:
        if exc.errno != errno.EXDEV and getattr(exc, "winerror", None) != 17:
            raise

    with tempfile.TemporaryDirectory(prefix=".muse-copy-", dir=destination.parent) as temporary:
        staged = Path(temporary) / "session"
        shutil.copytree(source, staged)
        for original in source.rglob("*"):
            if original.is_file() and _sha256(original) != _sha256(staged / original.relative_to(source)):
                raise OSError(f"複製驗證失敗：{original.name}。原始暫存已保留。")
        if destination.exists():
            raise FileExistsError("保存位置已有同名資料夾。原始暫存已保留。")
        staged.rename(destination)

    # Only the resolved direct child of the verified staging directory is removed.
    try:
        if source.resolve(strict=True).parent != staging:
            return "跨磁碟保存完成，原始暫存仍保留。"
        shutil.rmtree(source)
    except OSError:
        LOG.exception("Could not remove verified staging copy")
        return "保存完成，原始暫存副本仍保留。"
    return ""


class Capture:
    """Batch frequent reads into bounded, durable per-preset chunks."""

    def __init__(self, base: Path, recording_info: dict, device_info: dict, descriptors: dict,
                 requested: Stamp, connected: Stamp, buffer_capacity: int):
        base = base.resolve()
        base.mkdir(parents=True, exist_ok=True)
        _check_space(base)
        self.start = Stamp()
        prefix = "muse-replay" if device_info.get("data_source") == "canonical_replay" else "muse"
        session_id = f"{prefix}-{self.start.utc:%Y%m%dT%H%M%SZ}-{uuid4().hex[:8]}"
        self.writer = CanonicalSessionWriter(base / PENDING_DIR / session_id)
        self.descriptors = descriptors
        self.effective_start = self.start.mono
        self.started_segment_at: float | None = None
        self.active_seconds = 0.0
        self.ended: Stamp | None = None
        self.phase = "starting"
        self.next_flush = self.start.mono + CHUNK_SECONDS
        self.counts = dict.fromkeys(descriptors, 0)
        self.chunks = dict.fromkeys(descriptors, 0)
        self.segments = dict.fromkeys(descriptors, 0)
        self.timestamp_issues = {p: Counter() for p in descriptors}
        self.previous_timestamp: dict[int, float] = {}
        self.pending = {p: [] for p in descriptors}
        self.payload_bytes = 0
        self.issues: Counter[str] = Counter()
        self.sleep_required = False
        self.manifest_ready = False
        legacy_info = {old: recording_info.get(key, "") for key, old in LEGACY_INFO_FIELDS.items()}
        self.initial = {
            "schema_version": 1,
            "recorder_version": "muse-data-recorder-1",
            "session_id": session_id,
            "device": "Muse S Athena",
            **device_info,
            "state": "recording",
            "recording_start_wall_clock": self.start.utc.isoformat(),
            "recording_start_monotonic_reference": 0.0,
            "clock_anchor": self.start.json(),
            "connection_established": connected.json(),
            "recording_start_requested": requested.json(),
            "recording_info": {**recording_info, "name": recording_info.get("name") or session_id},
            "experiment": legacy_info,
            "descriptors": {str(key): value for key, value in descriptors.items()},
            "channel_dictionary": data_dictionary(descriptors),
            "motion_units": {
                "accel_channels": "g",
                "gyro_channels": "degree/s",
                "basis": "Inferred from Muse S Athena specifications and BrainFlow 5.23.0 scale factors.",
            },
            "recording_configuration": {
                "drain_interval_seconds": POLL_SECONDS,
                "chunk_interval_seconds": CHUNK_SECONDS,
                "per_preset_buffer_capacity_samples": buffer_capacity,
                "stream_warning_seconds": STALE_SECONDS,
                "required_eeg_timeout_seconds": EEG_TIMEOUT,
            },
            "timeline_limit": (
                "Preserves BrainFlow timestamps and original sample order. Monotonic read bounds "
                "and events refer to the host clock. Pause boundaries are host buffer boundaries."
            ),
            "events_file": "events.jsonl",
        }

    def begin(self, requested: Stamp, counts: dict[int, int], stamp: Stamp) -> None:
        self.effective_start = stamp.mono
        self.initial["recording_start_wall_clock"] = stamp.utc.isoformat()
        self.initial["recording_start_monotonic_reference"] = stamp.mono - self.start.mono
        self.writer.begin(self.initial)
        self.manifest_ready = True
        self.started_segment_at = stamp.mono
        self.phase = "recording"
        self.next_flush = stamp.mono + CHUNK_SECONDS
        self.event("recording_start", stamp, requested=requested.json(), discarded_boundary_samples=counts)
        self.sleep_required = _prevent_idle_sleep(True)
        if not self.sleep_required:
            self.issue("idle_sleep_guard_failed", Stamp())

    def event(self, name: str, stamp: Stamp, *, source: str = "recorder", **details) -> None:
        self.writer.append_event(
            {"event": name, **stamp.json(), "elapsed_seconds": stamp.mono - self.start.mono,
             "source": source, "event_kind": "manual" if source == "manual" else "system", **details}
        )

    def issue(self, name: str, stamp: Stamp, **details) -> None:
        self.issues[name] += 1
        self.event(name, stamp, **details)

    def accept(self, preset: int, data: np.ndarray, before: float, after: float) -> None:
        self.pending[preset].append((data, before, after))
        raw_timestamps = data[int(self.descriptors[preset]["timestamp_channel"])]
        times = raw_timestamps
        previous = self.previous_timestamp.get(preset)
        if previous is not None:
            times = np.concatenate(([previous], times))
        diff = np.diff(times)
        self.timestamp_issues[preset].update({
            "nonfinite": int(np.count_nonzero(~np.isfinite(raw_timestamps))),
            "duplicate": int(np.count_nonzero(diff == 0)),
            "backwards": int(np.count_nonzero(diff < 0)),
            "gap_over_one_second": int(np.count_nonzero(diff > 1.0)),
        })
        self.previous_timestamp[preset] = float(times[-1])

    def flush_preset(self, preset: int) -> None:
        parts = self.pending[preset]
        if not parts:
            return
        data = parts[0][0] if len(parts) == 1 else np.concatenate([part[0] for part in parts], axis=1)
        self.writer.write_chunk(preset, data, {
            "preset_name": self.descriptors[preset]["name"],
            "start_sample_index": self.counts[preset],
            "segment_index": self.segments[preset],
            "host_monotonic_read_start_seconds": parts[0][1] - self.start.mono,
            "host_monotonic_read_end_seconds": parts[-1][2] - self.start.mono,
            "drain_count": len(parts),
        })
        self.counts[preset] += data.shape[1]
        self.chunks[preset] += 1
        self.payload_bytes += data.nbytes
        parts.clear()

    def flush(self) -> None:
        for preset in self.pending:
            self.flush_preset(preset)
        self.next_flush = time.monotonic() + CHUNK_SECONDS

    def cut(self, monotonic_time: float) -> None:
        if self.started_segment_at is not None:
            self.active_seconds += max(0.0, monotonic_time - self.started_segment_at)
            self.started_segment_at = None

    def pause(self, requested: Stamp, stamp: Stamp) -> None:
        self.cut(stamp.mono)
        self.flush()
        self.event("recording_pause", stamp, requested=requested.json(),
                   saved_samples=dict(self.counts))
        self.phase = "paused"

    def resume(self, requested: Stamp, stamp: Stamp, counts: dict[int, int]) -> None:
        for preset in self.segments:
            self.segments[preset] += 1
        self.previous_timestamp.clear()
        self.event("recording_resume", stamp, requested=requested.json(), saved_samples=dict(self.counts),
                   discarded_boundary_samples=counts, segment_indices=dict(self.segments))
        self.started_segment_at = stamp.mono
        self.next_flush = stamp.mono + CHUNK_SECONDS
        self.phase = "recording"

    def finish(self, stamp: Stamp, reason: str, *, requested: Stamp | None = None,
               discarded: dict[int, int] | None = None, error: str = "") -> None:
        self.cut(stamp.mono)
        self.ended = stamp
        self.phase = "finished"
        storage_error = ""
        if self.manifest_ready:
            # A failure publishing one preset must not prevent publishing the remaining presets.
            for preset in self.pending:
                try:
                    self.flush_preset(preset)
                except OSError as exc:
                    storage_error = str(exc)
                    LOG.exception("Final chunk could not be published for preset %s", preset)
            if storage_error:
                self.issues["write_failed"] += 1
            detail = "／".join(part for part in (error, storage_error) if part)
            try:
                self.event("recording_end", stamp, stop_reason=reason, error=detail,
                           requested=requested.json() if requested else None,
                           discarded_boundary_samples=discarded or {}, saved_samples=dict(self.counts))
            except OSError as exc:
                storage_error = str(exc)
                self.issues["write_failed"] += 1
                LOG.exception("End event could not be saved")
            try:
                self.writer.finalize({
                    **self.initial,
                    "state": "completed" if reason == "user_stopped" and not storage_error else "interrupted",
                    "stop_reason": reason if not storage_error else "write_failed",
                    "recording_end_wall_clock": stamp.utc.isoformat(),
                    "actual_runtime_seconds": max(0.0, stamp.mono - self.effective_start),
                    "active_recording_seconds": self.active_seconds,
                    "preset_statistics": {
                        str(p): {"sample_count": self.counts[p], "chunk_count": self.chunks[p]}
                        for p in self.counts
                    },
                    "presets_without_data": [str(p) for p, count in self.counts.items() if not count],
                    "timestamp_anomalies": {str(p): dict(issues) for p, issues in self.timestamp_issues.items()},
                    "capture_issue_counts": dict(self.issues),
                    "errors_or_warnings": [message for message in (error, storage_error) if message],
                    "raw_payload_bytes": self.payload_bytes,
                    "unwritten_samples": {
                        str(p): sum(part[0].shape[1] for part in self.pending[p]) for p in self.pending
                    },
                })
            except OSError as exc:
                storage_error = str(exc)
                self.issues["write_failed"] += 1
                LOG.exception("Session manifest could not be finalized")
        self.reason = "write_failed" if storage_error else reason
        self.error = "／".join(part for part in (error, storage_error) if part)
        # Buffers retained after a failed write are explicitly reported above and can be released.
        for parts in self.pending.values():
            parts.clear()
        if self.sleep_required:
            _prevent_idle_sleep(False)
            self.sleep_required = False

    def report(self) -> dict:
        stamp = self.ended or Stamp()
        active = self.active_seconds
        if self.started_segment_at is not None:
            active += max(0.0, stamp.mono - self.started_segment_at)
        return {
            "path": self.writer.root,
            "phase": self.phase,
            "recording_name": self.initial["recording_info"]["name"],
            "counts": dict(self.counts),
            "bytes": self.payload_bytes,
            "started": self.initial["recording_start_wall_clock"],
            "ended": self.ended.utc.isoformat() if self.ended else None,
            "elapsed": max(0.0, stamp.mono - self.effective_start),
            "active": active,
            "reason": getattr(self, "reason", ""),
            "error": getattr(self, "error", ""),
            "issues": dict(self.issues),
            "timestamp_issues": sum(sum(counts.values()) for counts in self.timestamp_issues.values()),
            "published": self.manifest_ready,
        }


class RecorderWorker:
    """Connect, poll and serialize every operation on the BoardShim owner's thread."""

    def __init__(self, name: str, timeout: int = 15, *, backend=None):
        self.name, self.timeout = name, timeout
        self.backend = backend or _load_backend
        self.monitor = LiveMonitorCore()
        self.commands: Queue[Command] = Queue()
        self.thread = threading.Thread(target=self._run, name="muse-device")
        self.status: dict = {"connection": "connecting", "done": False}
        self.connection = "connecting"
        self.last_command = 0
        self.message = ""
        self.descriptors: dict[int, dict] = {}
        self.last_data: dict[int, float] = {}
        self.gaps: set[int] = set()
        self.capture: Capture | None = None
        self.battery: float | None = None
        self.eeg_preset: int | None = None

    def _snapshot(self, *, done: bool = False) -> None:
        now = time.monotonic()
        streams = {}
        for preset in self.descriptors:
            last = self.last_data.get(preset)
            if last is None:
                streams[preset] = "stale" if preset in self.gaps else "waiting"
            else:
                streams[preset] = "receiving" if now - last < STALE_SECONDS else "stale"
        self.status = {
            "connection": self.connection,
            "last_command": self.last_command,
            "message": self.message,
            "descriptors": self.descriptors,
            "streams": streams,
            "eeg_ready": self.eeg_preset is not None and streams.get(self.eeg_preset) == "receiving",
            "battery": self.battery,
            "capture": self.capture.report() if self.capture else None,
            "done": done,
        }

    def _drain(self, device, *, save: bool = True) -> dict[int, int]:
        received = {}
        active = self.capture if self.capture and self.capture.phase == "recording" else None
        for preset, descriptor in self.descriptors.items():
            data, before, after = self.read_preset(device.board, preset)
            if data.ndim != 2 or data.shape[0] != int(descriptor["num_rows"]):
                raise ValueError(f"Preset {preset} 資料列與裝置描述不同")
            count = data.shape[1]
            received[preset] = count
            if not count:
                continue
            if save and active and count >= self.capacity:
                self._stream_gap(preset, Stamp(), "buffer_full")
            self.last_data[preset] = after
            if preset in self.gaps:
                self.gaps.remove(preset)
                if self.capture and self.capture.phase in {"recording", "paused"}:
                    recovered = Stamp()
                    self.capture.event("stream_resumed", recovered, preset=preset)
                    if preset == self.eeg_preset and active:
                        active.started_segment_at = recovered.mono
            if save and active:
                active.accept(preset, data, before, after)
            battery = descriptor.get("battery_channel")
            if isinstance(battery, int):
                values = data[battery]
                valid = values[np.isfinite(values) & (values > 0) & (values <= 100)]
                if valid.size:
                    self.battery = float(valid[-1])
            try:
                self.monitor.publish(preset, data, {})
            except Exception:
                LOG.exception("Live display failed for preset %s", preset)
                self.monitor.disable("無法更新即時畫面")
        return received

    def _stream_gap(self, preset: int, stamp: Stamp, reason: str) -> None:
        self.gaps.add(preset)
        self.monitor.reset_on_next_sample(preset)
        if "battery_channel" in self.descriptors[preset]:
            self.battery = None
        session = self.capture
        if session and session.phase in {"recording", "paused"}:
            previous = self.last_data.get(preset)
            if preset == self.eeg_preset:
                session.cut(previous if previous is not None else stamp.mono)
            session.issue(reason, stamp, preset=preset,
                          last_received_monotonic_seconds=previous,
                          sample_boundary=session.counts[preset] + sum(
                              part[0].shape[1] for part in session.pending[preset]
                          ))
            session.flush_preset(preset)
            session.segments[preset] += 1
            session.previous_timestamp.pop(preset, None)

    def _command(self, device, command: Command) -> bool:
        action, params = command.action, command.details
        session = self.capture
        recording = bool(session and session.phase in {"recording", "paused"})
        if action == "disconnect":
            if recording:
                boundary = self._drain(device)
                stamp = Stamp()
                session.issue("user_disconnect", stamp, requested=command.stamp.json())
                session.finish(stamp, "user_disconnect", requested=command.stamp,
                               discarded=boundary if session.phase == "paused" else None)
            return False

        if action == "start":
            if recording or not self.status.get("eeg_ready"):
                raise ValueError("請等候 EEG 收到資料，再開始錄製。")
            info = params.get("recording_info")
            if info is None:
                legacy = params.get("experiment", {})
                info = {key: legacy[old] for key, old in LEGACY_INFO_FIELDS.items() if legacy.get(old)}
            candidate = Capture(params["base"], info, self.device_info, self.descriptors,
                                command.stamp, self.connected, self.capacity)
            discarded = self._drain(device, save=False)
            try:
                candidate.begin(command.stamp, discarded, Stamp())
            except OSError as exc:
                if candidate.manifest_ready:
                    self.capture = candidate
                    candidate.finish(Stamp(), "write_failed", error=str(exc))
                raise
            self.capture = candidate
            for preset in self.gaps:
                candidate.issue("stream_missing_at_start", Stamp(), preset=preset)
            return True

        if not recording:
            raise ValueError("目前沒有進行中的錄製。")
        if action == "event":
            session.event(params["event"], command.stamp, source="manual",
                          note=params["note"], timing="button_press",
                          recording_phase=session.phase, segment_indices=dict(session.segments))
        elif action == "pause" and session.phase == "recording":
            self._drain(device)
            session.pause(command.stamp, Stamp())
        elif action == "resume" and session.phase == "paused":
            if not self.status.get("eeg_ready"):
                raise ValueError("EEG 尚未恢復，請等候資料或結束錄製。")
            discarded = self._drain(device, save=False)
            session.resume(command.stamp, Stamp(), discarded)
        elif action == "stop":
            boundary = self._drain(device)
            session.finish(Stamp(), "user_stopped", requested=command.stamp,
                           discarded=boundary if session.phase == "paused" else None)
        else:
            raise ValueError("目前的錄製狀態無法執行這個操作。")
        return True

    def _poll(self, device, previous_poll: float) -> bool:
        stamp = Stamp()
        if stamp.mono - previous_poll >= POLL_GAP_SECONDS:
            if self.capture and self.capture.phase in {"recording", "paused"}:
                self.capture.issue("host_poll_gap", stamp, last_poll_monotonic_seconds=previous_poll)
                self.capture.cut(previous_poll)
                self.capture.finish(stamp, "host_poll_gap")
                self.message = "收樣執行中斷，可能因電腦睡眠或系統停頓。請保存已錄製資料，再重新連線。"
                self.connection = "interrupted"
                return False
            # Clear a possible stale backlog before offering another recording.
            self._drain(device, save=False)
        for preset in self.descriptors:
            last = self.last_data.get(preset, self.connected.mono)
            if stamp.mono - last >= STALE_SECONDS and preset not in self.gaps:
                self._stream_gap(preset, stamp, "stream_stalled")
        self._drain(device)
        last_eeg = self.last_data.get(self.eeg_preset, self.connected.mono)
        if self.eeg_preset in self.gaps:
            self.connection = "stalled"
        else:
            self.connection = "receiving" if self.eeg_preset in self.last_data else "waiting"
        if stamp.mono - last_eeg >= EEG_TIMEOUT and self.eeg_preset in self.gaps:
            if self.capture and self.capture.phase in {"recording", "paused"}:
                self.capture.issue("device_link_lost", stamp, last_eeg_monotonic_seconds=last_eeg)
                self.capture.finish(Stamp(), "eeg_timeout")
            self.message = "EEG 已停止傳輸。請檢查頭帶電量、距離與藍牙，再重新連線。"
            self.connection = "interrupted"
            return False
        if self.capture and self.capture.phase == "recording" and stamp.mono >= self.capture.next_flush:
            _check_space(self.capture.writer.root)
            self.capture.flush()
        return True

    def _acquire(self, device, board_id: int, get_descriptors, provenance: dict) -> None:
        self.descriptors = get_descriptors(board_id, device.board)
        self.eeg_preset = next(p for p, d in self.descriptors.items() if d.get("eeg_channels"))
        self.capacity = 30 * max(int(d["sampling_rate"]) for d in self.descriptors.values())
        device.start_stream(self.capacity)
        self.connected = Stamp()
        self.device_info = {
            "board_id": board_id,
            "data_source": "muse_athena",
            "device_name_requested": self.name or None,
            "stream_options": {"muse_preset": "p1041", "low_latency": True, "ble_timeout_seconds": self.timeout},
            **provenance,
        }
        self.monitor.begin({"descriptors": self.descriptors, "storage_enabled": False})
        self.connection = "waiting"
        self._snapshot()
        last_poll = self.connected.mono
        next_poll = last_poll
        keep_running = True
        while keep_running:
            if time.monotonic() >= next_poll:
                poll_started = time.monotonic()
                keep_running = self._poll(device, last_poll)
                next_poll = poll_started + POLL_SECONDS
                last_poll = poll_started
                self._snapshot()
                if not keep_running:
                    break
            try:
                command = self.commands.get(timeout=max(0, next_poll - time.monotonic()))
            except Empty:
                continue
            self.message = ""
            try:
                keep_running = self._command(device, command)
            except ValueError as exc:
                self.message = str(exc)
            except OSError as exc:
                if self.capture and self.capture.phase in {"recording", "paused"}:
                    raise
                self.message = str(exc)
            finally:
                self.last_command = command.number
            self._snapshot()

    def _finish_after_error(self, exc: Exception) -> None:
        if self.capture and self.capture.phase in {"recording", "paused"}:
            reason = "write_failed" if isinstance(exc, OSError) else "stream_failed"
            stamp = Stamp()
            try:
                self.capture.issue(reason, stamp, error=str(exc))
            except OSError:
                LOG.exception("Could not publish interruption event")
            self.capture.finish(stamp, reason, error=str(exc))

    def _run(self) -> None:
        try:
            device_factory, get_descriptors, self.read_preset, board_id, provenance = self.backend()
            with device_factory(board_id, name=self.name, timeout=self.timeout) as device:
                try:
                    self._acquire(device, board_id, get_descriptors, provenance)
                except Exception as exc:
                    # Preserve staged chunks before calling native release on an unstable connection.
                    self._finish_after_error(exc)
                    raise
        except Exception as exc:
            LOG.exception("Recorder worker stopped")
            connected = self.connection != "connecting"
            self.connection = "interrupted" if connected else "failed"
            if getattr(self.backend, "is_replay", False):
                self.message = f"回放失敗。{exc}"
            elif connected:
                self.message = f"收樣已中斷。已寫入的暫存仍可保留。{exc}"
            else:
                self.message = f"連線失敗。請開啟頭帶與 Windows 藍牙、關閉 Muse App，並檢查裝置名稱。{exc}"
        finally:
            if self.capture and self.capture.sleep_required:
                _prevent_idle_sleep(False)
            if self.connection not in {"interrupted", "failed"}:
                self.connection = "disconnected"
            self._snapshot(done=True)


def _load_backend():
    spec = util.find_spec("brainflow")
    if spec is None or spec.origin is None:
        raise RuntimeError("缺少 BrainFlow，請依啟動說明完成一次性安裝。")
    if not str(Path(spec.origin).resolve()).isascii():
        raise RuntimeError("BrainFlow 安裝路徑含非 ASCII 字元。請依安裝說明改用 ASCII 路徑的錄製環境。")
    from brainflow.board_shim import BoardIds, BoardShim

    from muse_sleep.device import DeviceSession
    from muse_sleep.recorder import _session_provenance, read_preset, runtime_descriptors

    python_version = metadata.version("brainflow")
    native_version = BoardShim.get_version()
    if python_version != BRAINFLOW_VERSION or native_version != BRAINFLOW_VERSION:
        raise RuntimeError(f"需要 BrainFlow {BRAINFLOW_VERSION}，目前 Python／原生版本為 {python_version}／{native_version}。")
    board_id = int(BoardIds.MUSE_S_ATHENA_BOARD)
    provenance = _session_provenance(
        board_id=board_id, python_version=sys.version,
        brainflow_python_distribution_version=python_version,
        brainflow_native_library_version=native_version,
    )
    return DeviceSession, runtime_descriptors, read_preset, board_id, provenance
