"""「录制导出」页面。"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from pathlib import Path
from tkinter import filedialog
from typing import TYPE_CHECKING

import customtkinter as ctk

from .. import media, winutil
from ..audio import is_mix_input_name
from ..recorder import RecordOptions, RecordSession
from .theme import C, MONO_FONT
from .widgets import (Card, LevelMeter, PageHeader, ghost_button, label, option_menu, primary_button,
                      scroll_frame, secondary_button, segmented)

if TYPE_CHECKING:
    from .app_window import VoiceBridgeApp

log = logging.getLogger(__name__)

MODE_LABELS = {"auto": "自动分段", "manual": "手动录制"}
MODE_KEYS = {v: k for k, v in MODE_LABELS.items()}
FORMAT_LABELS = ["MP3", "WAV", "M4A"]
DEFAULT_SOURCE = "跟随系统默认播放设备"
MAX_ROWS = 150


class FileRow(ctk.CTkFrame):
    def __init__(self, master, page: "RecordPage", path: Path, duration: float | None = None):
        super().__init__(master, fg_color="transparent", corner_radius=10, height=52)
        self.page, self.path, self.duration = page, path, duration
        self.grid_columnconfigure(1, weight=1)
        dot = ctk.CTkLabel(self, text="", width=34, height=34, corner_radius=9, fg_color=C.accent_soft,
                           image=page.app.icon("mic", "accent", 16))
        dot.grid(row=0, column=0, rowspan=2, padx=(10, 12), pady=8)
        self.name = label(self, path.name, 13, C.text)
        self.name.grid(row=0, column=1, sticky="sw", pady=(8, 0))
        self.meta = label(self, "", 11, C.text3)
        self.meta.grid(row=1, column=1, sticky="nw", pady=(0, 8))
        box = ctk.CTkFrame(self, fg_color="transparent")
        box.grid(row=0, column=2, rowspan=2, padx=(6, 8))
        self.play_btn = ghost_button(box, "试听", self.preview, icon_name="play")
        self.play_btn.pack(side="left", padx=2)
        ghost_button(box, "发送", self.send, icon_name="send").pack(side="left", padx=2)
        ghost_button(box, "位置", lambda: page.app.safe(winutil.reveal_file, self.path), icon_name="folder").pack(side="left", padx=2)
        self.del_btn = ghost_button(box, "删除", self.delete, icon_name="trash")
        self.del_btn.pack(side="left", padx=2)
        self._confirm_after = None
        for w in (self, self.name, self.meta, dot):
            w.bind("<Enter>", lambda e: self.configure(fg_color=C.card_hi))
            w.bind("<Leave>", lambda e: self.configure(fg_color="transparent"))
            w.bind("<Double-Button-1>", lambda e: self.preview())
        self.refresh_meta()

    def refresh_meta(self) -> None:
        try:
            st = self.path.stat()
            when = datetime.fromtimestamp(st.st_mtime).strftime("%m-%d %H:%M")
            size = media.fmt_size(st.st_size)
        except OSError:
            when, size = "", ""
        dur = media.fmt_time(self.duration) if self.duration is not None else "…"
        self.meta.configure(text=f"{dur}   ·   {size}   ·   {when}")

    def set_playing(self, playing: bool) -> None:
        self.play_btn.configure(text="停止" if playing else "试听",
                                image=self.page.app.icon("stop" if playing else "play", "muted", 14))

    def preview(self) -> None:
        self.page.app.preview_file(self.path)

    def send(self) -> None:
        self.page.app.send_files([self.path])

    def delete(self) -> None:
        if self._confirm_after is None:
            self.del_btn.configure(text="确认删除", text_color=C.danger)
            self._confirm_after = self.after(3000, self._reset_delete)
            return
        self.after_cancel(self._confirm_after)
        self._confirm_after = None
        self.page.app.stop_preview_if(str(self.path))
        try:
            winutil.move_to_trash(self.path)
        except Exception as e:
            self.page.app.toast(f"删除失败：{e}", "error")
            self._reset_delete()
            return
        self.page.remove_row(self)
        self.page.app.toast("已移到回收站", "info")

    def _reset_delete(self) -> None:
        self._confirm_after = None
        self.del_btn.configure(text="删除", text_color=C.text2)


class RecordPage(ctk.CTkFrame):
    def __init__(self, master, app: "VoiceBridgeApp"):
        super().__init__(master, fg_color="transparent")
        self.app = app
        s = app.settings
        self.session: RecordSession | None = None
        self.started_at = 0.0
        self.saving = False
        self.rows: dict[str, FileRow] = {}
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        PageHeader(self, "录制导出",
                   "在微信里播放语音（比如收藏里的语音），声桥会把电脑正在播放的声音原样录下来，自动保存成音频文件。"
                   ).grid(row=0, column=0, sticky="ew")

        # ------------------------------------------------------------ 控制卡片
        card = Card(self)
        card.grid(row=1, column=0, sticky="ew", pady=(18, 14))
        card.grid_columnconfigure(1, weight=1)

        self.rec_btn = primary_button(card, "开始录制", self.toggle, icon_name="record", width=150, height=46)
        self.rec_btn.grid(row=0, column=0, padx=(20, 18), pady=(20, 12), sticky="w")

        info = ctk.CTkFrame(card, fg_color="transparent")
        info.grid(row=0, column=1, sticky="w", pady=(18, 10))
        self.timer = label(info, "00:00.0", 26, C.text, family=MONO_FONT)
        self.timer.pack(anchor="w")
        self.state = label(info, "", 12, C.text3)
        self.state.pack(anchor="w")

        opts = ctk.CTkFrame(card, fg_color="transparent")
        opts.grid(row=0, column=2, sticky="e", padx=20, pady=(18, 10))
        label(opts, "方式", 12, C.text3).grid(row=0, column=0, sticky="w", padx=(0, 10), pady=3)
        self.mode_seg = segmented(opts, list(MODE_LABELS.values()), self._on_mode, width=176)
        self.mode_seg.set(MODE_LABELS.get(s["record_mode"], "自动分段"))
        self.mode_seg.grid(row=0, column=1, sticky="e", pady=3)
        label(opts, "格式", 12, C.text3).grid(row=1, column=0, sticky="w", padx=(0, 10), pady=3)
        self.fmt_seg = segmented(opts, FORMAT_LABELS, self._on_format, width=176)
        self.fmt_seg.set(str(s["record_format"]).upper() if str(s["record_format"]).upper() in FORMAT_LABELS else "MP3")
        self.fmt_seg.grid(row=1, column=1, sticky="e", pady=3)

        self.meter = LevelMeter(card, height=60)
        self.meter.grid(row=1, column=0, columnspan=3, sticky="ew", padx=20)

        bottom = ctk.CTkFrame(card, fg_color="transparent")
        bottom.grid(row=2, column=0, columnspan=3, sticky="ew", padx=20, pady=(10, 16))
        bottom.grid_columnconfigure(3, weight=1)
        label(bottom, "录音来源", 12, C.text3).grid(row=0, column=0, padx=(0, 10))
        self.source_menu = option_menu(bottom, [DEFAULT_SOURCE], self._on_source, width=300)
        self.source_menu.grid(row=0, column=1)
        ghost_button(bottom, "", app.refresh_devices, icon_name="refresh", width=30).grid(row=0, column=2, padx=4)
        self.hint = label(bottom, "", 11, C.text3, anchor="e")
        self.hint.grid(row=0, column=3, sticky="e")

        # ------------------------------------------------------------ 文件列表
        files = Card(self)
        files.grid(row=2, column=0, sticky="nsew")
        files.grid_columnconfigure(0, weight=1)
        files.grid_rowconfigure(1, weight=1)
        head = ctk.CTkFrame(files, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=20, pady=(16, 6))
        head.grid_columnconfigure(1, weight=1)
        label(head, "已保存的语音", 15, C.text, "bold").grid(row=0, column=0, sticky="w")
        self.count = label(head, "", 12, C.text3)
        self.count.grid(row=0, column=1, sticky="w", padx=10)
        self.dir_label = label(head, "", 11, C.text3, anchor="e")
        self.dir_label.grid(row=0, column=2, sticky="e", padx=(0, 8))
        ghost_button(head, "更改位置", self.choose_dir).grid(row=0, column=3)
        secondary_button(head, "打开文件夹", self.open_dir, icon_name="folder").grid(row=0, column=4, padx=(6, 0))

        self.list = scroll_frame(files)
        self.list.grid(row=1, column=0, sticky="nsew", padx=(8, 4), pady=(0, 10))
        self.list.grid_columnconfigure(0, weight=1)
        self.empty = label(self.list, "还没有录音。点「开始录制」，然后在微信里播放语音就可以了。", 13, C.text3,
                           anchor="center")

        self._update_hint()
        self._update_state_idle()
        self.reload_files()
        self._tick()

    # ------------------------------------------------------------------ 设置项
    def _on_mode(self, value: str) -> None:
        if self.session is not None:
            self.mode_seg.set(MODE_LABELS.get(self.app.settings["record_mode"], "自动分段"))
            self.app.toast("录制中不能切换方式，先停止录制", "warn")
            return
        self.app.settings.set("record_mode", MODE_KEYS.get(value, "auto"))
        self.app.settings_changed()
        self._update_hint()

    def _on_format(self, value: str) -> None:
        self.app.settings.set("record_format", value.lower())
        self.app.settings_changed()

    def _on_source(self, value: str) -> None:
        name = "" if value == DEFAULT_SOURCE else self._source_map.get(value, "")
        self.app.settings.set("loopback_device", name)
        self.app.settings_changed()

    def _update_hint(self) -> None:
        if self.app.settings["record_mode"] == "auto":
            sec = self.app.settings["silence_sec"]
            self.hint.configure(text=f"每条语音之间停顿 {sec:g} 秒以上，会自动存成单独的文件")
        else:
            self.hint.configure(text="从开始到停止录成一个文件")
        self.meter.threshold_db = float(self.app.settings["silence_db"])

    _source_map: dict[str, str] = {}

    def set_devices(self, devices) -> None:
        labels = [DEFAULT_SOURCE]
        self._source_map = {}
        for d in devices.loopbacks:
            text = d.label + ("（默认）" if d.is_default else "")
            labels.append(text)
            self._source_map[text] = d.name
        for d in devices.inputs:  # “立体声混音”等录音设备，作为内录的备选
            if is_mix_input_name(d.name):
                text = f"{d.name}（录音设备）"
                labels.append(text)
                self._source_map[text] = d.name
        self.source_menu.configure(values=labels)
        current = self.app.settings["loopback_device"]
        chosen = DEFAULT_SOURCE
        for text, name in self._source_map.items():
            if name == current:
                chosen = text
        self.source_menu.set(chosen)

    # ------------------------------------------------------------------ 录制
    def toggle(self) -> None:
        if self.saving:
            return
        if self.session is None:
            self.start()
        else:
            self.stop()

    def start(self) -> None:
        app = self.app
        if not app.backend.ok:
            app.toast(app.backend.error or "音频不可用", "error")
            return
        if app.is_sending():
            app.toast("正在灌入发送，先等它结束再录制吧", "warn")
            return
        s = app.settings
        out_dir = s.output_dir
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            app.toast(f"无法创建保存目录：{e}", "error")
            return
        opts = RecordOptions(
            mode=s["record_mode"], fmt=s["record_format"], out_dir=out_dir,
            loopback=s["loopback_device"] or None, threshold_db=float(s["silence_db"]),
            silence_sec=float(s["silence_sec"]), min_voice_sec=float(s["min_voice_sec"]),
            normalize=bool(s["normalize"]), trim_manual=bool(s["trim_manual"]))
        session = RecordSession(app.backend, opts, app.emit)
        try:
            session.start()
        except Exception as e:
            log.exception("start recording")
            app.toast(str(e), "error")
            return
        self.session = session
        self.started_at = time.monotonic()
        self.meter.live = True
        self.meter.clear()
        self.rec_btn.configure(text="停止录制", fg_color=C.danger, hover_color=C.danger_hover,
                               image=app.icon("stop", "white", 18))
        self.source_menu.configure(state="disabled")
        self._set_state("listening", 0)
        app.set_busy("record", True)
        if s["record_mode"] == "auto":
            app.toast("开始监听：现在去微信里逐条播放语音吧", "info")
        else:
            app.toast("开始录制：播放完后回来点「停止录制」", "info")

    def stop(self) -> None:
        if self.session is None:
            return
        self.saving = True
        self.rec_btn.configure(text="正在保存…", state="disabled")
        self.session.stop()

    # ------------------------------------------------------------------ 事件
    def on_level(self, db: float, hot: bool) -> None:
        if self.session is not None:
            self.meter.push(db, hot)

    def on_state(self, state: str, saved: int) -> None:
        if self.session is not None and not self.saving:
            self._set_state(state, saved)

    def _set_state(self, state: str, saved: int) -> None:
        manual = self.app.settings["record_mode"] == "manual"
        if manual:
            text = "正在录制… 播放完后点「停止录制」"
        elif state == "recording":
            text = f"正在录第 {saved + 1} 条…"
        else:
            text = f"正在监听，等待声音…   已保存 {saved} 条" if saved else "正在监听，等待声音…（在微信里播放语音）"
        self.state.configure(text=text, text_color=C.accent if state == "recording" else C.text2)

    def on_saved(self, path: Path, seconds: float, note: str | None) -> None:
        self.add_row(path, seconds, top=True)
        if note:
            self.app.toast(note, "warn")
        else:
            self.app.toast(f"已保存：{path.name}（{media.fmt_time(seconds)}）", "ok")

    def on_error(self, message: str) -> None:
        self.app.toast(message, "error")

    def on_stopped(self, saved: int) -> None:
        self.session = None
        self.saving = False
        self.meter.live = False
        self.meter.clear()
        self.rec_btn.configure(text="开始录制", state="normal", fg_color=C.accent, hover_color=C.accent_hover,
                               image=self.app.icon("record", "white", 18))
        self.source_menu.configure(state="normal")
        self.app.set_busy("record", False)
        self._update_state_idle(saved)

    def _update_state_idle(self, saved: int | None = None) -> None:
        hk = self.app.settings["hotkey_record"]
        hk_text = f" · 快捷键 {hk}" if hk and hk != "关闭" else ""
        if saved:
            text = f"本次共保存 {saved} 条{hk_text}"
        else:
            text = f"准备就绪{hk_text}"
        self.state.configure(text=text, text_color=C.text3)
        self.timer.configure(text="00:00.0")

    def _tick(self) -> None:
        if self.session is not None and not self.saving:
            self.timer.configure(text=media.fmt_time(time.monotonic() - self.started_at, tenths=True))
        self.meter.tick()
        self.after(60, self._tick)

    # ------------------------------------------------------------------ 文件列表
    def reload_files(self) -> None:
        for row in self.rows.values():
            row.destroy()
        self.rows.clear()
        folder = self.app.settings.output_dir
        self.dir_label.configure(text=self._short(folder))
        files: list[Path] = []
        try:
            if folder.is_dir():
                files = [p for p in folder.iterdir()
                         if p.is_file() and media.is_audio_file(p) and not p.name.startswith(".")]
        except OSError:
            pass
        files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        for p in files[:MAX_ROWS]:
            self.rows[str(p)] = FileRow(self.list, self, p, None)
        self._regrid()
        self._refresh_count()
        pending = [r.path for r in self.rows.values() if r.duration is None]
        if pending:
            threading.Thread(target=self._probe, args=(pending,), daemon=True).start()

    def _probe(self, paths: list[Path]) -> None:
        for p in paths:
            self.app.emit(("file_duration", p, media.probe_duration(p)))

    def on_duration(self, path: Path, seconds: float | None) -> None:
        row = self.rows.get(str(path))
        if row is not None:
            row.duration = seconds
            row.refresh_meta()

    def add_row(self, path: Path, duration: float | None, top: bool) -> None:
        key = str(path)
        if key in self.rows:
            self.rows[key].duration = duration
            self.rows[key].refresh_meta()
            return
        row = FileRow(self.list, self, path, duration)
        self.rows[key] = row
        self._regrid(new_top=row if top else None)
        self._refresh_count()

    def _regrid(self, new_top: FileRow | None = None) -> None:
        rows = list(self.rows.values())
        if new_top is not None:
            rows.remove(new_top)
            rows.insert(0, new_top)
            self.rows = {str(r.path): r for r in rows}
        for i, r in enumerate(rows):
            r.grid(row=i, column=0, sticky="ew", pady=1)
        while len(self.rows) > MAX_ROWS:
            k = next(reversed(self.rows))
            self.rows.pop(k).destroy()

    def remove_row(self, row: FileRow) -> None:
        self.rows.pop(str(row.path), None)
        row.destroy()
        self._regrid()
        self._refresh_count()

    def _refresh_count(self) -> None:
        n = len(self.rows)
        self.count.configure(text=f"{n} 个文件" if n else "")
        if n:
            self.empty.grid_forget()
        else:
            self.empty.grid(row=0, column=0, sticky="ew", pady=40)

    def set_playing(self, path_key: str | None) -> None:
        for key, row in self.rows.items():
            row.set_playing(key == path_key)

    @staticmethod
    def _short(folder: Path, limit: int = 46) -> str:
        text = str(folder)
        return text if len(text) <= limit else "…" + text[-(limit - 1):]

    def choose_dir(self) -> None:
        if self.session is not None:
            self.app.toast("录制中不能更改保存位置", "warn")
            return
        d = filedialog.askdirectory(initialdir=str(self.app.settings.output_dir), title="选择录音保存位置")
        if d:
            self.app.settings.set("output_dir", str(Path(d)))
            self.app.settings_changed()
            self.reload_files()

    def open_dir(self) -> None:
        folder = self.app.settings.output_dir
        try:
            folder.mkdir(parents=True, exist_ok=True)
            winutil.open_path(folder)
        except Exception as e:
            self.app.toast(f"打不开文件夹：{e}", "error")
