"""Muse Data Recorder — the Windows desktop entry point."""

from __future__ import annotations

import argparse
import ctypes
from datetime import datetime
import hashlib
import logging
import os
from pathlib import Path, PureWindowsPath
import queue
import re
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

PROJECT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT / "src"))

from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure
import numpy as np

from muse_sleep.desktop_recorder import Command, RecorderWorker, recording_folders, save_recording
from muse_sleep.inspection import configure_chinese_plot_font
from muse_sleep.storage import RawSession


DEFAULT_OUTPUT = PROJECT / "data" / "sessions"
REPLAY_OUTPUT = PROJECT / "data" / "replay-sessions"
NO_DESCRIPTORS = {}
BG, PANEL, INK, MUTED, ACCENT = "#eef2f5", "#ffffff", "#142533", "#496174", "#086a61"
COLORS = ("#0b786e", "#235db0", "#aa4825", "#773db4")
EVENT_HISTORY_LIMIT = 20
CONNECTION_LABELS = {
    "disconnected": "未連線", "connecting": "連線中…", "waiting": "已連線，等待資料",
    "receiving": "已連線，接收中", "stalled": "仍在連線，EEG 暫停傳輸",
    "interrupted": "資料連線中斷", "failed": "連線失敗",
}
STOP_LABELS = {
    "user_stopped": "錄製結束", "user_disconnect": "已中斷連線", "eeg_timeout": "EEG 停止傳輸",
    "host_poll_gap": "系統或收樣停頓", "write_failed": "寫入失敗", "stream_failed": "資料串流失敗",
}
PRESET_LABELS = {"eeg_channels": "EEG", "accel_channels": "動作", "optical_channels": "光學"}


def _preset_label(descriptor: dict) -> str:
    return next((label for key, label in PRESET_LABELS.items() if descriptor.get(key)), descriptor["name"])


def _duration(seconds: float) -> str:
    whole = max(0, int(seconds))
    return f"{whole // 3600:02d}:{whole % 3600 // 60:02d}:{whole % 60:02d}"


def _wall_time(value: str | None) -> str:
    return datetime.fromisoformat(value).astimezone().strftime("%Y-%m-%d %H:%M:%S") if value else "—"


class Waveforms:
    """Update a fixed set of artists with a bounded display copy."""

    def __init__(self, parent):
        configure_chinese_plot_font(__import__("matplotlib"))
        self.figure = Figure(figsize=(7, 5), facecolor=PANEL, layout=None)
        self.figure.subplots_adjust(left=0.115, right=0.97, top=0.92, bottom=0.095, hspace=0.68, wspace=0.38)
        axes = self.figure.subplots(3, 2).flatten()
        self.axes = axes
        self.canvas = FigureCanvasTkAgg(self.figure, master=parent)
        self.canvas.get_tk_widget().pack(fill="both", expand=True)
        self.plots = []
        self.descriptors = None
        self.configure(NO_DESCRIPTORS)

    def configure(self, descriptors: dict):
        if descriptors is self.descriptors:
            return
        self.descriptors = descriptors
        self.plots.clear()
        eeg = next(((p, d) for p, d in descriptors.items() if d.get("eeg_channels")), (None, {}))
        eeg_preset, eeg_desc = eeg
        names = eeg_desc.get("eeg_names", [])
        if isinstance(names, str):
            names = names.split(",")
        rows = eeg_desc.get("eeg_channels", [])
        for index, axis in enumerate(self.axes[:4]):
            row = rows[index:index + 1]
            channel = names[index].strip() if row and index < len(names) else ""
            title = f"EEG · {channel}" if channel else f"EEG {index + 1}"
            self._plot(axis, eeg_preset, row, title, "µV", (COLORS[index],))
        for index, (key, title, unit) in enumerate((
            ("accel_channels", "加速度 XYZ", "g*"), ("gyro_channels", "陀螺儀 XYZ", "°/s*"),
        )):
            preset, desc = next(((p, d) for p, d in descriptors.items() if d.get(key)), (None, {}))
            self._plot(self.axes[4 + index], preset, desc.get(key, []), title, unit, COLORS[:3], "XYZ")
        self.canvas.draw_idle()

    def _plot(self, axis, preset, rows, title, unit, colors, labels=""):
        axis.clear()
        axis.set_title(title, loc="left", color=INK, fontsize=10, pad=7, fontweight="bold")
        axis.set_ylabel(unit if rows else "", color=MUTED, fontsize=8)
        axis.set_xlim(-10, 0)
        axis.set_xticks((-10, -5, 0), ("-10", "-5", "0 s"))
        axis.tick_params(axis="both", labelsize=7, colors=MUTED, length=0)
        axis.tick_params(axis="y", labelleft=False)
        axis.grid(False, axis="y")
        axis.grid(True, axis="x", alpha=0.28, color="#9eb3c0", linewidth=0.6)
        for edge in ("top", "right"):
            axis.spines[edge].set_visible(False)
        for edge in ("left", "bottom"):
            axis.spines[edge].set_color("#b7c7ce")
        lines = [axis.plot([], [], color=color, linewidth=0.85,
                           label=labels[i] if labels else None)[0] for i, (row, color) in enumerate(zip(rows, colors))]
        if labels and lines:
            axis.legend(loc="upper right", ncol=len(lines), frameon=False, fontsize=7)
        hint = axis.text(0.5, 0.48, self._waiting_text(rows), ha="center", va="center",
                         transform=axis.transAxes, fontsize=9, color=MUTED)
        self.plots.append((axis, preset, rows, lines, hint))

    def _waiting_text(self, rows, state=None):
        if not self.descriptors:
            return "等待連線"
        if not rows:
            return "裝置未提供"
        return {"receiving": "等待有效資料", "stale": "資料暫停傳輸"}.get(state, "等待資料")

    def update(self, monitor, states: dict):
        if monitor is not None:
            monitor.consume_pending()
        snapshots = {}
        changed = False
        for axis, preset, rows, lines, hint in self.plots:
            state = states.get(preset)
            if state == "receiving" and monitor is not None:
                if preset not in snapshots:
                    snapshots[preset] = monitor.snapshot(preset)
                data = snapshots[preset]
                if data.shape[1]:
                    rate = float(self.descriptors[preset]["sampling_rate"])
                    x = (np.arange(data.shape[1]) - data.shape[1] + 1) / rate
                    finite = []
                    for row, line in zip(rows, lines):
                        y = data[int(row)]
                        line.set_data(x, y)
                        valid = y[np.isfinite(y)]
                        if valid.size:
                            finite.append((float(valid.min()), float(valid.max())))
                    if finite:
                        low = min(pair[0] for pair in finite)
                        high = max(pair[1] for pair in finite)
                        pad = max(0.05, (high - low) * 0.08)
                        axis.set_ylim(low - pad, high + pad)
                        if hint.get_visible():
                            axis.tick_params(axis="y", labelleft=True)
                            axis.grid(True, axis="y", alpha=0.28, color="#9eb3c0", linewidth=0.6)
                        hint.set_visible(False)
                        changed = True
                        continue
            caption = self._waiting_text(rows, state)
            if hint.get_text() != caption or not hint.get_visible():
                for line in lines:
                    line.set_data([], [])
                axis.tick_params(axis="y", labelleft=False)
                axis.grid(False, axis="y")
                hint.set_text(caption)
                hint.set_visible(True)
                changed = True
        if changed:
            self.canvas.draw_idle()


class RecorderApp:
    def __init__(self, root: tk.Tk, output: Path = DEFAULT_OUTPUT, worker_factory=RecorderWorker, *, replay=False):
        self.root = root
        self.replay = replay
        self.output = output.resolve()
        self.destination = self.output
        self.worker_factory = worker_factory
        self.worker = None
        self.command_no = 0
        self.command_pending = 0
        self.pending_event: str | None = None
        self.marker_return_down = False
        self.event_history: list[str] = []
        self.capture = None
        self.saved_path = None
        self.last_published_path = None
        self.saving = False
        self.save_results = queue.SimpleQueue()
        self.closing = False
        self.notice = ""
        self.last_worker_message = ""
        self.last_summary_path = None
        self.closed = False
        self.refresh_job = None
        self.logged_plot_error = False
        self.build()
        try:
            self._recovery_count()
        except OSError as exc:
            self.notice = f"無法讀取暫存區。{exc}"
        self.refresh()

    def build(self):
        self.root.title("Muse Data Recorder — 回放測試" if self.replay else "Muse Data Recorder")
        width = min(1200, self.root.winfo_screenwidth() - 44)
        height = min(790, self.root.winfo_screenheight() - 78)
        self.root.geometry(f"{width}x{height}+20+20")
        self.root.minsize(min(860, width), min(520, height))
        self.root.configure(bg=BG)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", font=("Microsoft JhengHei UI", 9))
        style.configure("TFrame", background=BG)
        style.configure("Panel.TFrame", background=PANEL)
        style.configure("TLabel", foreground=INK, background=BG)
        style.configure("Panel.TLabel", foreground=INK, background=PANEL)
        style.configure("Muted.TLabel", foreground=MUTED, background=PANEL)
        style.configure("RecordState.TLabel", foreground=ACCENT, background=PANEL,
                        font=("Microsoft JhengHei UI", 12, "bold"))
        style.configure("PanelHead.TLabel", background=PANEL, foreground=INK,
                        font=("Microsoft JhengHei UI", 11, "bold"))
        style.configure("Title.TLabel", foreground=INK, font=("Segoe UI", 25, "bold"))
        style.configure("Status.TLabel", background=BG, foreground=ACCENT,
                        font=("Microsoft JhengHei UI", 11, "bold"))
        style.configure("TButton", padding=(7, 3), background="#e4ecee", bordercolor="#d1dce0")
        style.map("TButton", background=[("active", "#d7e5e8")])
        style.configure("Primary.TButton", background=ACCENT, foreground="white",
                        bordercolor=ACCENT, padding=(7, 3))
        style.map("Primary.TButton", background=[("disabled", "#dce6e7"), ("active", "#075950")],
                  foreground=[("disabled", "#4f666a")])
        style.configure("Quiet.TButton", padding=(5, 1))
        style.configure("TEntry", padding=3, fieldbackground="#f7fafb")
        style.configure("TCombobox", padding=3, fieldbackground="#f7fafb")

        shell = ttk.Frame(self.root, padding=(20, 13, 20, 10))
        shell.pack(fill="both", expand=True)
        if self.replay:
            ttk.Label(shell, text="回放測試 · 非本次真人量測", foreground="#9b3529").pack(fill="x", pady=(0, 4))
        head = ttk.Frame(shell)
        head.pack(fill="x", pady=(0, 10))
        ttk.Label(head, text="Muse Data Recorder", style="Title.TLabel").pack(side="left")
        self.connection_label = ttk.Label(head, style="Status.TLabel")
        self.connection_label.pack(side="right", padx=(12, 0))
        self.footer = ttk.Label(shell, foreground=MUTED, justify="left")
        self.footer.pack(side="bottom", fill="x", pady=(7, 0))
        self.footer.bind("<Configure>", lambda event: self.footer.configure(wraplength=event.width))

        body = ttk.Frame(shell)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, minsize=300)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)
        self.controls = ttk.Frame(body, style="Panel.TFrame", padding=(12, 9))
        self.controls.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        self.controls.columnconfigure(1, weight=1)

        self.name = tk.StringVar()
        self.recording_info = {key: tk.StringVar() for key in ("name", "user_code", "tags", "notes")}
        self.path = tk.StringVar(value=str(self.destination))

        self._section("裝置", 0)
        self.name_button = ttk.Button(self.controls, text="指定裝置…", command=self.choose_device_name,
                                      style="Quiet.TButton")
        if not self.replay:
            self.name_button.grid(row=0, column=1, sticky="e")
        self.connect_button, self.disconnect_button = self._buttons(
            1, ("開始回放" if self.replay else "連線", self.connect, True),
            ("停止回放" if self.replay else "中斷連線", self.disconnect, False))
        self.device_label = ttk.Label(self.controls, style="Muted.TLabel", wraplength=264)
        self.device_label.grid(row=2, column=0, columnspan=2, sticky="w", pady=(2, 0))

        self._section("錄製", 3)
        self.info_button = ttk.Button(self.controls, text="錄製資訊（選填）…",
                                      command=self.edit_recording_info, style="Quiet.TButton")
        self.info_button.grid(row=3, column=1, sticky="e", pady=(4, 0))
        self.start_button, self.pause_button, self.stop_button = self._buttons(
            4, ("開始錄製", self.start_recording, True), ("暫停", self.toggle_pause, False),
            ("結束", self.stop_recording, False))
        self.record_state = ttk.Label(self.controls, style="RecordState.TLabel")
        self.record_state.grid(row=5, column=0, sticky="w", pady=(2, 0))
        self.summary_button = ttk.Button(self.controls, text="摘要…", command=self.show_summary, style="Quiet.TButton")
        self.summary_button.grid(row=5, column=1, sticky="e", pady=(2, 0))

        self._section("保存", 6)
        ttk.Entry(self.controls, textvariable=self.path, state="readonly", width=22).grid(
            row=7, column=0, columnspan=2, sticky="ew")
        self.save_button, self.folder_button = self._buttons(
            8, ("保存資料", self.save, True), ("選擇資料夾", self.choose_folder, False))
        self.open_button, self.recover_button = self._buttons(
            9, ("開啟位置", self.open_location, False), ("找回暫存", self.recover, False))

        self.metrics = ttk.Label(self.controls, style="Muted.TLabel", wraplength=264, justify="left")
        self.metrics.grid(row=10, column=0, columnspan=2, sticky="nw", pady=(5, 0))

        display = ttk.Frame(body, style="Panel.TFrame", padding=(12, 9))
        display.grid(row=0, column=1, sticky="nsew")
        ttk.Label(display, text="即時感測器資料", style="PanelHead.TLabel").pack(fill="x")
        self.stream_label = ttk.Label(display, style="Muted.TLabel", padding=(0, 4, 0, 0), justify="left")
        self.stream_label.pack(fill="x")
        self.stream_label.bind("<Configure>", lambda event: self.stream_label.configure(wraplength=event.width))

        events = ttk.Frame(display, style="Panel.TFrame")
        events.pack(side="bottom", fill="x", pady=(6, 0))
        self.make_event_controls(events)
        ttk.Label(display, text="近 10 秒，依各流名義取樣率顯示。* 動作單位依 Athena 規格推定。",
                  style="Muted.TLabel", wraplength=385).pack(side="bottom", fill="x", pady=(2, 0))
        plot = ttk.Frame(display, style="Panel.TFrame")
        plot.pack(fill="both", expand=True, pady=(4, 0))
        self.waveforms = Waveforms(plot)

    def _section(self, text, row):
        ttk.Label(self.controls, text=text, style="PanelHead.TLabel").grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(4 if row else 0, 2))

    @staticmethod
    def _field(parent, label, variable, row):
        ttk.Label(parent, text=label, style="Panel.TLabel").grid(row=row, column=0, sticky="w", padx=(0, 5))
        entry = ttk.Entry(parent, textvariable=variable, width=15)
        entry.grid(row=row, column=1, sticky="ew", pady=1)
        return entry

    def _buttons(self, row, *choices):
        group = ttk.Frame(self.controls, style="Panel.TFrame")
        group.grid(row=row, column=0, columnspan=2, sticky="ew", pady=1)
        buttons = []
        for index, (text, action, primary) in enumerate(choices):
            button = ttk.Button(group, text=text, command=action, style="Primary.TButton" if primary else "TButton")
            button.grid(row=0, column=index, sticky="ew", padx=(0 if index == 0 else 4, 0))
            group.columnconfigure(index, weight=1)
            buttons.append(button)
        return buttons

    def edit_recording_info(self):
        if self.active or self.command_pending or self.saving or self.closing:
            return
        dialog = tk.Toplevel(self.root)
        dialog.title("錄製資訊（選填）")
        dialog.transient(self.root)
        dialog.grab_set()
        form = ttk.Frame(dialog, style="Panel.TFrame", padding=14)
        form.pack(fill="both", expand=True)
        form.columnconfigure(1, weight=1)
        fields = {key: tk.StringVar(dialog, value=original.get()) for key, original in self.recording_info.items()}
        labels = ("錄製名稱", "使用者代號", "自訂標籤", "備註")
        entries = [self._field(form, label, field, i)
                   for i, (label, field) in enumerate(zip(labels, fields.values()))]
        ttk.Label(form, text="留空仍可錄製。錄製名稱留空時會使用 Session ID。",
                  style="Muted.TLabel", wraplength=320).grid(row=4, column=0, columnspan=2, sticky="w", pady=(6, 0))

        def apply():
            for key, field in fields.items():
                self.recording_info[key].set(field.get().strip())
            dialog.destroy()

        actions = ttk.Frame(form, style="Panel.TFrame")
        actions.grid(row=5, column=0, columnspan=2, sticky="e", pady=(8, 0))
        ttk.Button(actions, text="取消", command=dialog.destroy).pack(side="left", padx=(0, 5))
        ttk.Button(actions, text="完成", command=apply, style="Primary.TButton").pack(side="left")
        dialog.bind("<Escape>", lambda _: dialog.destroy())
        dialog.bind("<Return>", lambda _: apply())
        entries[0].focus_set()

    def make_event_controls(self, parent):
        self.event_name = tk.StringVar()
        self.event_note = tk.StringVar()
        self.event_toggle = ttk.Button(parent, text="顯示事件標記（選用）", command=self.toggle_event_controls)
        self.event_toggle.pack(anchor="w")
        self.event_form = ttk.Frame(parent, style="Panel.TFrame")
        self.event_form.columnconfigure(0, weight=1)
        self.event_form.columnconfigure(1, weight=1)
        ttk.Label(self.event_form, text="事件名稱", style="Muted.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(self.event_form, text="備註（選填）", style="Muted.TLabel").grid(row=0, column=1, sticky="w")
        self.event_picker = ttk.Combobox(self.event_form, textvariable=self.event_name, width=13)
        self.event_picker.grid(row=1, column=0, sticky="ew", padx=(0, 5))
        note = ttk.Entry(self.event_form, textvariable=self.event_note, width=13)
        note.grid(row=1, column=1, sticky="ew", padx=(0, 5))
        self.mark_button = ttk.Button(self.event_form, text="加入標記", command=self.mark_event)
        self.mark_button.grid(row=1, column=2, sticky="ew")
        for widget in (self.event_picker, note):
            widget.bind("<Return>", self.mark_event_on_return)
            widget.bind("<KeyRelease-Return>", self.release_marker_key)
            widget.bind("<FocusOut>", self.release_marker_key)
        self.event_name.trace_add("write", lambda *_: self.update_mark_button())

    def toggle_event_controls(self):
        if self.event_form.winfo_manager():
            self.event_form.pack_forget()
            self.event_toggle.configure(text="顯示事件標記（選用）")
        else:
            self.event_form.pack(fill="x", pady=(4, 0))
            self.event_toggle.configure(text="收合事件標記")
            self.event_picker.focus_set()

    def update_mark_button(self):
        busy = self.command_pending or self.closing or self.saving
        self._enable(self.mark_button, self.active and not busy and bool(self.event_name.get().strip()))

    @property
    def status(self):
        return self.worker.status if self.worker else {}

    @property
    def active(self):
        return bool(self.capture and self.capture["phase"] in {"recording", "paused"})

    def choose_device_name(self):
        if self.worker and not self.status.get("done"):
            return
        value = simpledialog.askstring(
            "指定裝置", "輸入頭帶的藍牙廣播名稱。留空會搜尋附近的 Athena。",
            initialvalue=self.name.get(), parent=self.root,
        )
        if value is not None:
            self.name.set(value.strip())

    def connect(self):
        if self.worker and not self.status.get("done"):
            return
        self.notice = "正在讀取回放來源。" if self.replay else "正在搜尋 Athena，請保持頭帶開機。"
        self.last_worker_message = ""
        self.logged_plot_error = False
        self.worker = self.worker_factory(self.name.get().strip())
        self.worker.thread.start()

    def _send(self, action, **details):
        if not self.worker or self.status.get("done") or self.command_pending:
            return False
        self.command_no += 1
        self.command_pending = self.command_no
        self.worker.commands.put(Command(self.command_no, action, details))
        return True

    def disconnect(self):
        if self.active and not messagebox.askyesno("中斷連線", "這會結束錄製並保留暫存資料。要中斷連線嗎？",
                                                   parent=self.root, default="no"):
            return
        self._send("disconnect")

    def start_recording(self):
        if self.capture and self.capture["phase"] == "finished" and not self.saved_path:
            answer = messagebox.askyesnocancel(
                "尚有未保存的錄製", "要先保存上一筆錄製嗎？\n選「否」會保留上一筆暫存，並開始新的錄製。",
                parent=self.root, default="cancel")
            if answer is None:
                return
            if answer:
                self.save()
                return
        self.notice = "正在建立錄製暫存。"
        self._send(
            "start", base=self.output,
            recording_info={key: field.get().strip() for key, field in self.recording_info.items() if field.get().strip()},
        )

    def toggle_pause(self):
        if self.capture:
            self._send("resume" if self.capture["phase"] == "paused" else "pause")

    def stop_recording(self):
        self.notice = "正在結束錄製並寫入最後的資料。"
        self._send("stop")

    def mark_event_on_return(self, _):
        if not self.marker_return_down:
            self.marker_return_down = True
            self.mark_event()
        return "break"

    def release_marker_key(self, _):
        self.marker_return_down = False

    def mark_event(self):
        name = self.event_name.get().strip()
        if name and self.active and not self.saving and not self.closing:
            if self._send("event", event=name, note=self.event_note.get().strip()):
                self.pending_event = name
                self.notice = f"正在寫入手動標記「{name}」。"
                self.update_mark_button()

    def choose_folder(self):
        path = filedialog.askdirectory(title="選擇正式保存資料夾", initialdir=self._existing_folder(self.destination),
                                       parent=self.root, mustexist=True)
        if path:
            destination = Path(path).resolve()
            if self.replay and not destination.is_relative_to(self.output):
                self.notice = f"回放資料僅能保存於 {self.output} 內。"
                return
            self.destination = destination
            self.notice = "已設定保存位置。"

    @staticmethod
    def _existing_folder(path: Path) -> str:
        return str(next((p for p in (path, *path.parents) if p.is_dir()), path))

    def save(self):
        if not self.capture or self.active or self.saving or self.saved_path:
            return
        self._save_source(self.capture["path"])

    def _save_source(self, source: Path):
        name = simpledialog.askstring("保存錄製", f"保存到\n{self.destination}\n\n請確認 Session 資料夾名稱。",
                                      initialvalue=source.name, parent=self.root)
        if name is None:
            return
        name = name.strip()
        if not name or name in {".", ".."} or re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or name.endswith(".") \
                or PureWindowsPath(name).is_reserved():
            messagebox.showerror("資料夾名稱無效", "請輸入有效的單一 Windows 資料夾名稱。", parent=self.root)
            return
        destination = self.destination / name
        self.saving = True
        self.notice = "正在保存 Session。跨磁碟複製可能需要一些時間。"

        def publish():
            try:
                destination.parent.mkdir(parents=True, exist_ok=True)
                warning = save_recording(source, destination, staging_base=self.output)
            except Exception as exc:
                logging.exception("Could not publish recording")
                self.save_results.put((source, destination, None, str(exc)))
            else:
                self.save_results.put((source, destination, warning, ""))

        threading.Thread(target=publish, name="muse-save").start()

    def _recovery_count(self):
        folders = recording_folders(self.output)
        self.recover_button.configure(text=f"找回暫存（{len(folders)}）" if folders else "找回暫存")
        return folders

    def recover(self):
        try:
            active_path = self.capture["path"] if self.active else None
            folders = [path for path in self._recovery_count() if path != active_path]
        except OSError as exc:
            messagebox.showerror("讀取暫存失敗", str(exc), parent=self.root)
            return
        if not folders:
            messagebox.showinfo("找回暫存", "目前沒有可找回的錄製。", parent=self.root)
            return
        dialog = tk.Toplevel(self.root)
        dialog.title("找回錄製暫存")
        dialog.transient(self.root)
        dialog.grab_set()
        dialog.geometry("680x335")
        content = ttk.Frame(dialog, padding=16)
        content.pack(fill="both", expand=True)
        ttk.Label(content, text="選取一筆暫存。未完成的錄製會保留原有狀態及已寫入資料。").pack(anchor="w")
        choices = tk.Listbox(content, height=7, exportselection=False)
        choices.pack(fill="both", expand=True, pady=8)
        for folder in folders:
            try:
                meta = RawSession(folder).metadata
                status = "已結案" if meta.get("session_state") == "finalized" else "上次未正常結束"
                if meta.get("state") == "interrupted":
                    status = "錄製中斷"
                time_text = _wall_time(meta.get("recording_start_wall_clock"))
                name = (meta.get("recording_info") or {}).get("name") or folder.name
            except (OSError, ValueError, TypeError):
                status, time_text, name = "無法讀取摘要", "—", folder.name
            choices.insert("end", f"{time_text}   {status}   {name}")
        choices.selection_set(0)

        def selected():
            selection = choices.curselection()
            return folders[selection[0]] if selection else None

        def publish():
            folder = selected()
            if folder:
                dialog.destroy()
                self._save_source(folder)

        ttk.Button(content, text="保存這筆", command=publish).pack(side="left")
        ttk.Button(content, text="開啟這筆資料夾",
                   command=lambda: self._open(selected())).pack(side="left", padx=6)
        ttk.Button(content, text="關閉", command=dialog.destroy).pack(side="right")

    def _open(self, path: Path | None):
        if path is None:
            return
        try:
            os.startfile(str(path))
        except (AttributeError, OSError) as exc:
            self.notice = f"無法開啟位置。{exc}"

    def open_location(self):
        shown = self.saved_path or (self.capture["path"] if self.capture else self.last_published_path)
        shown = shown or self.destination
        self._open(Path(self._existing_folder(shown)))

    def close(self):
        if self.closing:
            return
        if self.saving:
            messagebox.showinfo("正在保存", "請等候複製或保存完成再關閉視窗。", parent=self.root)
            return
        if self.command_pending:
            messagebox.showinfo("正在處理操作", "請等候目前的操作完成再關閉。", parent=self.root)
            return
        if self.active:
            if not messagebox.askyesno("結束並保留資料", "關閉前會結束錄製，並保留暫存供下次找回。要關閉嗎？",
                                       parent=self.root, default="no"):
                return
        elif self.capture and not self.saved_path:
            answer = messagebox.askyesnocancel(
                "錄製尚未正式保存", "要先保存這筆錄製嗎？\n選「否」會關閉視窗並保留暫存。",
                parent=self.root, default="cancel")
            if answer is None:
                return
            if answer:
                self.save()
                return
        if self.worker and self.worker.thread.is_alive():
            self.closing = True
            self.notice = "正在結束錄製並釋放裝置，請稍候。"
            self._send("disconnect")
        else:
            self._destroy()

    def _destroy(self):
        self.closed = True
        if self.refresh_job is not None:
            self.root.after_cancel(self.refresh_job)
        self.root.destroy()

    @staticmethod
    def _enable(widget, enabled):
        widget.state(["!disabled" if enabled else "disabled"])

    def refresh(self):
        self.refresh_job = None
        if self.closed:
            return
        try:
            self._update()
        finally:
            if not self.closed:
                self.refresh_job = self.root.after(250, self.refresh)

    def _update(self):
        status = self.status
        if self.closing and (not self.worker or not self.worker.thread.is_alive()):
            final = status.get("capture")
            if final and final.get("error"):
                messagebox.showwarning(
                    "錄製結束時發生錯誤",
                    f"已寫入的資料仍可由「找回暫存」查看。\n{final['path']}\n\n{final['error']}",
                    parent=self.root,
                )
            self._destroy()
            return
        new_capture = status.get("capture")
        if new_capture and (not self.capture or new_capture["path"] != self.capture["path"] or not self.saved_path):
            if not self.capture or new_capture["path"] != self.capture["path"]:
                self.saved_path = None
                self.notice = "錄製已開始，資料正在寫入本機暫存。"
            self.capture = new_capture
        if self.capture and self.capture["phase"] == "finished" and self.last_summary_path != self.capture["path"]:
            self.last_summary_path = self.capture["path"]
            reason = STOP_LABELS.get(self.capture["reason"], "錄製已中斷")
            self.notice = f"{reason}。請按「保存資料」，或稍後用「找回暫存」。"
            if self.capture["error"]:
                self.notice += f" {self.capture['error']}"
            self._recovery_count()
        if self.command_pending and (status.get("last_command", 0) >= self.command_pending or status.get("done")):
            acknowledged = status.get("last_command", 0) >= self.command_pending
            self.command_pending = 0
            if self.pending_event is not None:
                name, self.pending_event = self.pending_event, None
                if acknowledged and not status.get("message"):
                    self.event_history = ([name] + [item for item in self.event_history if item != name])[:EVENT_HISTORY_LIMIT]
                    self.event_picker.configure(values=self.event_history)
                    self.event_note.set("")
                    self.notice = f"已加入手動標記「{name}」。"
            elif self.active and not status.get("message"):
                if self.capture["phase"] == "paused":
                    self.notice = "錄製已暫停。即時監看與事件標記仍可使用。"
                elif self.notice.startswith("錄製已暫停"):
                    self.notice = "錄製已繼續，已開始新的資料區段。"
        message = status.get("message")
        if message and message != self.last_worker_message:
            self.notice = message
        self.last_worker_message = message

        try:
            source, destination, warning, error = self.save_results.get_nowait()
        except queue.Empty:
            pass
        else:
            self.saving = False
            if error:
                self.notice = f"保存失敗，請嘗試其他位置。暫存仍保留。{error}"
            else:
                if self.capture and source == self.capture["path"]:
                    self.saved_path = destination
                self.last_published_path = destination
                self.notice = f"已保存至 {destination}。{warning}"
            self._recovery_count()

        connection = status.get("connection", "disconnected")
        if self.closing:
            connection = "disconnected"
        colors = {"failed": "#9b3529", "interrupted": "#9b3529", "stalled": "#805416"}
        replay_labels = {
            "disconnected": "回放待命", "connecting": "讀取回放來源…", "waiting": "等待回放資料",
            "receiving": "正在回放", "stalled": "回放暫停傳輸", "interrupted": "回放中斷", "failed": "回放失敗",
        }
        labels = replay_labels if self.replay else CONNECTION_LABELS
        self.connection_label.configure(text=labels[connection], foreground=colors.get(connection, ACCENT))
        descriptors = NO_DESCRIPTORS if status.get("done") else status.get("descriptors", NO_DESCRIPTORS)
        streams = {} if not descriptors else status.get("streams", {})
        formatted = []
        for preset, desc in sorted(descriptors.items()):
            state = {"receiving": "接收中", "stale": "暫無資料", "waiting": "等待"}[streams.get(preset, "waiting")]
            formatted.append(f"{_preset_label(desc)} {desc['sampling_rate']} Hz · {state}")
        self.stream_label.configure(text="   ｜   ".join(formatted) or "尚未連線至資料串流。")
        battery = status.get("battery") if descriptors else None
        battery_text = f"{battery:.0f}%" if battery is not None else "尚未取得"
        device_name = self.worker.name if descriptors and self.worker else self.name.get()
        device_name = "Athena Session 回放" if self.replay else device_name or "Muse S Athena"
        self.device_label.configure(text=f"{device_name}   ｜   電池 {battery_text}")
        if self.worker and not self.worker.monitor.enabled and not status.get("done"):
            if not self.logged_plot_error:
                self.notice = "即時繪圖發生錯誤。資料擷取與錄製仍可操作。"
                self.logged_plot_error = True
        if not self.logged_plot_error:
            try:
                self.waveforms.configure(descriptors)
                self.waveforms.update(self.worker.monitor if descriptors else None, streams)
            except Exception:
                logging.exception("Live display stopped")
                self.logged_plot_error = True
                self.notice = "即時繪圖發生錯誤。資料擷取與錄製仍可操作。"

        phase = self.capture["phase"] if self.capture else "idle"
        self._render_summary(phase)
        alive = self.worker is not None and not status.get("done")
        busy = bool(self.command_pending or self.closing or self.saving)
        eeg_ready = bool(alive and status.get("eeg_ready"))
        self._enable(self.connect_button, not alive and not busy)
        self._enable(self.disconnect_button, alive and not busy)
        self._enable(self.name_button, not alive and not busy)
        self._enable(self.start_button, eeg_ready and not self.active and not busy)
        self._enable(self.pause_button, not busy and (phase == "recording" or (phase == "paused" and eeg_ready)))
        self.pause_button.configure(text="繼續" if phase == "paused" else "暫停")
        self._enable(self.stop_button, self.active and not busy)
        self.update_mark_button()
        self._enable(self.save_button, phase == "finished" and not self.saved_path and not busy)
        self._enable(self.recover_button, not self.active and not busy)
        self._enable(self.folder_button, not busy)
        self._enable(self.open_button, not busy)
        self._enable(self.info_button, not self.active and not busy)
        self._enable(self.summary_button, self.capture is not None and not busy)
        shown_path = self.saved_path or (self.capture["path"] if self.active else None)
        shown_path = shown_path or (self.last_published_path if not self.capture else self.destination) or self.destination
        self.path.set(str(shown_path))
        idle_help = "按「開始回放」讀取既有資料。測試輸出會獨立保存。" if self.replay else (
            "開啟頭帶與 Windows 藍牙，關閉 Muse App，再按「連線」。")
        self.footer.configure(text=self.notice or idle_help)

    def show_summary(self):
        if self.capture:
            details = "\n".join(self._summary_lines(self.capture))
            messagebox.showinfo("錄製摘要", details, parent=self.root)

    @staticmethod
    def _summary_lines(session):
        labels = {0: "EEG", 1: "動作", 2: "光學"}
        counts = "  ".join(f"{labels.get(preset, preset)} {count:,}" for preset, count in sorted(session["counts"].items()))
        name = session.get("recording_name")
        lines = [name if len(name) <= 50 else f"{name[:49]}…"] if name and name != session["path"].name else []
        lines += [
            f"有效 {_duration(session['active'])} · 經過 {_duration(session['elapsed'])}",
            counts, f"已寫入原始訊號 {session['bytes'] / 1024**2:.1f} MiB",
        ]
        if session["phase"] == "finished":
            lines.extend([f"開始 {_wall_time(session['started'])}", f"結束 {_wall_time(session['ended'])}"])
        if session["issues"] or (session["phase"] == "finished" and session["timestamp_issues"]):
            lines.append(f"警告／中斷 {sum(session['issues'].values())} 次 · 時間戳異常 {session['timestamp_issues']:,} 筆")
        return lines

    def _render_summary(self, phase):
        if not self.capture:
            self.record_state.configure(text="待命", foreground=MUTED)
            self.metrics.configure(text="")
            return
        session = self.capture
        title = {"recording": "錄製中", "paused": "已暫停", "finished": "待保存"}[phase]
        if self.saved_path:
            title = "已保存"
        state_color = "#805416" if phase == "paused" else ACCENT
        if phase == "finished" and session["reason"] != "user_stopped":
            title += "／中斷"
            state_color = "#9b3529"
        if self.root.winfo_height() < 640 * self.root.winfo_fpixels("1i") / 96:
            title += f"  {_duration(session['active'])}"
            details = f"{sum(session['counts'].values()):,} 筆 · {session['bytes'] / 1024**2:.1f} MiB"
        else:
            details = "\n".join(self._summary_lines(session))
        self.record_state.configure(text=title, foreground=state_color)
        self.metrics.configure(text=details)


def main():
    parser = argparse.ArgumentParser(description="Muse Data Recorder")
    parser.add_argument("--replay", type=Path, metavar="SESSION", help="開發模式：回放既有 Athena Session")
    args = parser.parse_args()
    output = REPLAY_OUTPUT if args.replay is not None else DEFAULT_OUTPUT
    logging.basicConfig(level=logging.WARNING)
    root = tk.Tk()
    handle = None
    if sys.platform == "win32":
        # Prevent a second window from treating this window's active staging as recovery data.
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p)
        kernel.CreateMutexW.restype = ctypes.c_void_p
        kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
        key = hashlib.sha256(str(output.resolve()).casefold().encode("utf-8")).hexdigest()
        handle = kernel.CreateMutexW(None, 0, "Local\\MuseDataRecorder-" + key)
        if not handle or ctypes.get_last_error() == 183:
            root.withdraw()
            messagebox.showinfo("Muse Data Recorder", "無法另開視窗。請先關閉同一資料夾中的錄製工具。", parent=root)
            if handle:
                kernel.CloseHandle(handle)
            root.destroy()
            return
    try:
        if args.replay is None:
            RecorderApp(root)
        else:
            from muse_sleep.session_replay import SessionReplay

            backend = SessionReplay(args.replay.resolve())
            RecorderApp(root, output, lambda name: RecorderWorker(name, backend=backend), replay=True)
        root.mainloop()
    finally:
        if handle:
            kernel.CloseHandle(handle)


if __name__ == "__main__":
    main()
