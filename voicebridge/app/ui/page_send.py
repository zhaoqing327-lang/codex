"""「灌入发送」页面。"""
from __future__ import annotations

import logging
import threading
from pathlib import Path
from tkinter import filedialog
from typing import TYPE_CHECKING

import customtkinter as ctk

from .. import media
from ..audio import pick_virtual
from ..sender import PlaybackJob, SendItem, build_pcm, load_items
from .theme import C, MONO_FONT, font
from .widgets import (Card, PageHeader, StatusDot, ghost_button, label, option_menu, primary_button, progress_bar,
                      scroll_frame, secondary_button, segmented, slider, switch)

if TYPE_CHECKING:
    from .app_window import VoiceBridgeApp

log = logging.getLogger(__name__)

STATUS = {
    "ready": ("待发送", C.text3),
    "playing": ("正在灌入", C.accent),
    "done": ("已灌入", C.ok),
    "error": ("出错", C.danger),
}
COUNTDOWN_LABELS = ["不倒数", "1 秒", "2 秒", "3 秒"]
FILETYPES = [("音频文件", " ".join(f"*{e}" for e in sorted(media.AUDIO_EXTS))), ("所有文件", "*.*")]


class QueueRow(ctk.CTkFrame):
    def __init__(self, master, page: "SendPage", item: SendItem):
        super().__init__(master, fg_color="transparent", corner_radius=10)
        self.page, self.item = page, item
        self.selected = False
        self.grid_columnconfigure(1, weight=1)
        self.num = label(self, "", 12, C.text3, width=26, anchor="center")
        self.num.grid(row=0, column=0, rowspan=2, padx=(8, 6), pady=8)
        self.title = label(self, self._short(item.title), 13, C.text)
        self.title.grid(row=0, column=1, sticky="sw", pady=(8, 0))
        self.meta = label(self, "", 11, C.text3)
        self.meta.grid(row=1, column=1, sticky="nw", pady=(0, 8))
        box = ctk.CTkFrame(self, fg_color="transparent")
        box.grid(row=0, column=2, rowspan=2, padx=(4, 6))
        self.play_btn = ghost_button(box, "试听", self.preview, icon_name="play")
        self.play_btn.pack(side="left", padx=1)
        ghost_button(box, "移除", self.remove, icon_name="trash").pack(side="left", padx=1)
        for w in (self, self.title, self.meta, self.num):
            w.bind("<Button-1>", lambda e: page.select(self.item.id))
            w.bind("<Enter>", lambda e: self._hover(True))
            w.bind("<Leave>", lambda e: self._hover(False))
        self.refresh()

    @staticmethod
    def _short(text: str, limit: int = 22) -> str:
        return text if len(text) <= limit else text[: limit - 1] + "…"

    def _hover(self, on: bool) -> None:
        if not self.selected:
            self.configure(fg_color=C.card_hi if on else "transparent")

    def set_selected(self, on: bool) -> None:
        self.selected = on
        self.configure(fg_color=C.accent_soft if on else "transparent")

    def refresh(self, index: int | None = None) -> None:
        if index is not None:
            self.num.configure(text=str(index))
        text, color = STATUS.get(self.item.status, STATUS["ready"])
        dur = media.fmt_time(self.item.duration)
        self.meta.configure(text=f"{dur}   ·   {text}", text_color=color if self.item.status != "ready" else C.text3)

    def set_playing(self, on: bool) -> None:
        self.play_btn.configure(text="停止" if on else "试听",
                                image=self.page.app.icon("stop" if on else "play", "muted", 14))

    def preview(self) -> None:
        self.page.app.preview_item(self.item)

    def remove(self) -> None:
        self.page.remove_item(self.item.id)


class SendPage(ctk.CTkFrame):
    def __init__(self, master, app: "VoiceBridgeApp"):
        super().__init__(master, fg_color="transparent")
        self.app = app
        s = app.settings
        self.items: list[SendItem] = []
        self.rows: dict[int, QueueRow] = {}
        self.selected_id: int | None = None
        self.mode = "idle"                 # idle / countdown / playing
        self.job: PlaybackJob | None = None
        self.current: SendItem | None = None
        self._countdown_left = 0
        self._countdown_after = None
        self._loading = 0
        self._outputs: dict[str, str] = {}
        self._default_output: str | None = None

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)
        PageHeader(self, "灌入发送",
                   "把音频文件当作麦克风的声音“灌”进微信，对方收到的就是一条正常的绿色语音条。").grid(
            row=0, column=0, sticky="ew")

        # ------------------------------------------------------------ 虚拟声卡状态
        banner = Card(self)
        banner.grid(row=1, column=0, sticky="ew", pady=(18, 14))
        banner.grid_columnconfigure(1, weight=1)
        self.dot = StatusDot(banner, C.text3, size=10)
        self.dot.grid(row=0, column=0, rowspan=2, padx=(20, 12))
        self.banner_title = label(banner, "正在检测虚拟声卡…", 14, C.text, "bold")
        self.banner_title.grid(row=0, column=1, sticky="sw", pady=(14, 0))
        self.banner_desc = label(banner, "", 12, C.text3)
        self.banner_desc.grid(row=1, column=1, sticky="nw", pady=(2, 14))
        right = ctk.CTkFrame(banner, fg_color="transparent")
        right.grid(row=0, column=2, rowspan=2, padx=16)
        self.guide_btn = secondary_button(right, "查看安装教程", lambda: app.show_page("settings", "guide"))
        self._out_label = label(right, "输出到", 12, C.text3)
        self._out_label.pack(side="left", padx=(0, 8))
        self.device_menu = option_menu(right, ["（未检测到设备）"], self._on_device, width=250)
        self.device_menu.pack(side="left")
        ghost_button(right, "", app.refresh_devices, icon_name="refresh", width=30).pack(side="left", padx=(4, 0))

        # ------------------------------------------------------------ 主体
        body = ctk.CTkFrame(self, fg_color="transparent")
        body.grid(row=2, column=0, sticky="nsew")
        body.grid_columnconfigure(0, weight=1)
        body.grid_rowconfigure(0, weight=1)

        q = Card(body)
        q.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        q.grid_columnconfigure(0, weight=1)
        q.grid_rowconfigure(1, weight=1)
        head = ctk.CTkFrame(q, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=20, pady=(16, 6))
        head.grid_columnconfigure(1, weight=1)
        label(head, "待发送", 15, C.text, "bold").grid(row=0, column=0, sticky="w")
        self.count = label(head, "", 12, C.text3)
        self.count.grid(row=0, column=1, sticky="w", padx=10)
        ghost_button(head, "清空", self.clear).grid(row=0, column=2)
        secondary_button(head, "添加文件", self.add_dialog, icon_name="plus").grid(row=0, column=3, padx=(6, 0))

        self.list = scroll_frame(q)
        self.list.grid_columnconfigure(0, weight=1)
        self.drop = ctk.CTkFrame(q, fg_color=C.field, corner_radius=12, border_width=2, border_color=C.border_hi)
        self.drop.grid_columnconfigure(0, weight=1)
        self.drop.grid_rowconfigure(0, weight=1)
        self.drop.grid_rowconfigure(4, weight=1)
        ico = ctk.CTkLabel(self.drop, text="", image=app.icon("plus", "accent", 30), width=56, height=56,
                           corner_radius=28, fg_color=C.accent_soft)
        ico.grid(row=1, column=0, pady=(0, 12))
        t1 = label(self.drop, "把音频文件拖到这里，或点击选择", 14, C.text, anchor="center")
        t1.grid(row=2, column=0)
        t2 = label(self.drop, "支持 MP3、WAV、M4A、AAC、OGG、FLAC、AMR 等，可一次添加多个", 12, C.text3, anchor="center")
        t2.grid(row=3, column=0, pady=(4, 0))
        for w in (self.drop, ico, t1, t2):
            w.bind("<Button-1>", lambda e: self.add_dialog())
            w.configure(cursor="hand2")
        self.loading = label(q, "", 12, C.text3)

        # ------------------------------------------------------------ 控制面板
        ctl = Card(body, width=292)
        ctl.grid(row=0, column=1, sticky="nsew")
        ctl.grid_propagate(False)
        ctl.grid_columnconfigure(0, weight=1)
        self.send_btn = primary_button(ctl, "灌入下一条", self.on_send_click, icon_name="send", height=50)
        self.send_btn.grid(row=0, column=0, sticky="ew", padx=18, pady=(18, 6))
        self.hk_label = label(ctl, "", 11, C.text3, anchor="center")
        self.hk_label.grid(row=1, column=0, sticky="ew", padx=18)

        prog = ctk.CTkFrame(ctl, fg_color="transparent")
        prog.grid(row=2, column=0, sticky="ew", padx=18, pady=(12, 0))
        prog.grid_columnconfigure(0, weight=1)
        self.progress = progress_bar(prog)
        self.progress.grid(row=0, column=0, sticky="ew")
        self.time_label = label(prog, "0:00 / 0:00", 11, C.text3, family=MONO_FONT)
        self.time_label.grid(row=0, column=1, padx=(10, 0))

        self.status = ctk.CTkLabel(ctl, text="", font=font(12), text_color=C.text2, justify="left", anchor="w",
                                   fg_color=C.field, corner_radius=10, wraplength=230)
        self.status.grid(row=3, column=0, sticky="ew", padx=18, pady=(12, 8), ipadx=10, ipady=8)

        opts = ctk.CTkFrame(ctl, fg_color="transparent")
        opts.grid(row=4, column=0, sticky="ew", padx=18, pady=(2, 16))
        opts.grid_columnconfigure(0, weight=1)
        row1 = ctk.CTkFrame(opts, fg_color="transparent")
        row1.grid(row=0, column=0, sticky="ew")
        row1.grid_columnconfigure(0, weight=1)
        label(row1, "音量", 12, C.text2).grid(row=0, column=0, sticky="w")
        self.gain_label = label(row1, "", 12, C.text3)
        self.gain_label.grid(row=0, column=1, sticky="e")
        self.gain = slider(opts, 0.5, 2.0, 30, self._on_gain)
        self.gain.set(float(s["gain"]))
        self.gain.grid(row=1, column=0, sticky="ew", pady=(4, 10))
        label(opts, "开始前倒数", 12, C.text2).grid(row=2, column=0, sticky="w")
        self.cd_seg = segmented(opts, COUNTDOWN_LABELS, self._on_countdown)
        self.cd_seg.set(COUNTDOWN_LABELS[max(0, min(3, int(s["countdown"])))])
        self.cd_seg.grid(row=3, column=0, sticky="ew", pady=(4, 10))
        self.monitor_sw = switch(opts, "同时用扬声器播放（自己也能听到）", self._on_monitor)
        self.monitor_sw.grid(row=4, column=0, sticky="w", pady=3)
        self.split_sw = switch(opts, "超过 60 秒自动切成多段", self._on_split)
        self.split_sw.grid(row=5, column=0, sticky="w", pady=3)
        (self.monitor_sw.select if s["monitor"] else self.monitor_sw.deselect)()
        (self.split_sw.select if s["auto_split"] else self.split_sw.deselect)()
        self._on_gain(float(s["gain"]), save=False)

        self.update_hotkey_label()
        self._render_list()
        self._idle_status()

    # ------------------------------------------------------------------ 设备
    def set_devices(self, devices) -> None:
        self._default_output = devices.default_output
        self._outputs = {}
        labels = []
        for d in devices.outputs:
            text = d.name + ("（默认）" if d.is_default else "")
            self._outputs[text] = d.name
            labels.append(text)
        cable = pick_virtual(devices.outputs)
        saved = self.app.settings["send_device"]
        chosen = None
        if saved:
            chosen = next((t for t, n in self._outputs.items() if n == saved), None)
        if chosen is None and cable is not None:
            chosen = next(t for t, n in self._outputs.items() if n == cable.name)
        if not labels:
            labels = ["（未检测到设备）"]
        self.device_menu.configure(values=labels)
        self.device_menu.set(chosen or ("请选择虚拟声卡" if labels[0] != "（未检测到设备）" else labels[0]))
        self._update_banner(cable)

    def _update_banner(self, cable) -> None:
        device = self.current_device()
        if not self.app.backend.ok:
            self.dot.set(C.danger)
            self.banner_title.configure(text="音频功能不可用")
            self.banner_desc.configure(text=self.app.backend.error or "")
            self.guide_btn.pack_forget()
        elif cable is None:
            self.dot.set(C.warn)
            self.banner_title.configure(text="没有检测到虚拟声卡")
            self.banner_desc.configure(text="需要先安装免费的 VB-CABLE 虚拟声卡，装好后点右边的刷新")
            self.guide_btn.pack(side="left", padx=(0, 14), before=self._out_label)
        elif device and device == cable.name:
            self.dot.set(C.ok)
            self.banner_title.configure(text="虚拟声卡已就绪")
            self.banner_desc.configure(text="微信的麦克风请选择 “CABLE Output”")
            self.guide_btn.pack_forget()
        else:
            self.dot.set(C.warn)
            self.banner_title.configure(text="当前输出不是虚拟声卡")
            self.banner_desc.configure(text="请在右边选择 “CABLE Input”，微信才能收到声音")
            self.guide_btn.pack_forget()

    def current_device(self) -> str | None:
        return self._outputs.get(self.device_menu.get())

    def _on_device(self, value: str) -> None:
        name = self._outputs.get(value)
        if name:
            self.app.settings.set("send_device", name)
            self.app.settings_changed()
        self._update_banner(pick_virtual(self.app.devices.outputs))

    # ------------------------------------------------------------------ 选项
    def _on_gain(self, value: float, save: bool = True) -> None:
        self.gain_label.configure(text=f"{value * 100:.0f}%")
        if save:
            self.app.settings.set("gain", round(float(value), 2))
            self.app.settings_changed()

    def _on_countdown(self, value: str) -> None:
        self.app.settings.set("countdown", COUNTDOWN_LABELS.index(value))
        self.app.settings_changed()

    def _on_monitor(self) -> None:
        self.app.settings.set("monitor", bool(self.monitor_sw.get()))
        self.app.settings_changed()

    def _on_split(self) -> None:
        self.app.settings.set("auto_split", bool(self.split_sw.get()))
        self.app.settings_changed()

    def update_hotkey_label(self) -> None:
        hk = self.app.settings["hotkey_send"]
        if hk and hk != "关闭":
            self.hk_label.configure(text=f"快捷键 {hk} · 切到微信窗口里按也有效")
        else:
            self.hk_label.configure(text="全局快捷键已关闭（可在「设置与帮助」开启）")

    # ------------------------------------------------------------------ 队列
    def add_dialog(self) -> None:
        paths = filedialog.askopenfilenames(title="选择要发送的音频", filetypes=FILETYPES)
        if paths:
            self.add_files([Path(p) for p in paths])

    def add_files(self, paths: list[Path]) -> None:
        paths = [Path(p) for p in paths if Path(p).is_file()]
        if not paths:
            self.app.toast("没有可以添加的文件", "warn")
            return
        s = self.app.settings
        self._loading += len(paths)
        self._show_loading()
        args = (paths, bool(s["auto_split"]), float(s["lead_sec"]), float(s["tail_sec"]))
        threading.Thread(target=self._load_worker, args=args, daemon=True).start()

    def _load_worker(self, paths: list[Path], split: bool, lead: float, tail: float) -> None:
        for p in paths:
            try:
                items = load_items(p, split, lead, tail)
                self.app.emit(("send_loaded", p, items, None))
            except Exception as e:
                log.info("load failed: %s", e)
                self.app.emit(("send_loaded", p, [], str(e)))

    def on_loaded(self, path: Path, items: list[SendItem], error: str | None) -> None:
        self._loading = max(0, self._loading - 1)
        if error:
            self.app.toast(f"{path.name}：{error}", "error")
        elif items:
            self.items.extend(items)
            if len(items) > 1:
                self.app.toast(f"{path.name} 超过 60 秒，已自动切成 {len(items)} 段", "info")
            if self.selected_id is None or self._find(self.selected_id) is None or \
                    self._find(self.selected_id).status != "ready":
                self.selected_id = items[0].id
        self._render_list()
        self._show_loading()
        if self.mode == "idle":
            self._idle_status()

    def _show_loading(self) -> None:
        if self._loading:
            self.loading.configure(text=f"正在读取 {self._loading} 个文件…")
            self.loading.grid(row=2, column=0, sticky="w", padx=22, pady=(0, 10))
        else:
            self.loading.grid_forget()

    def _find(self, item_id: int | None) -> SendItem | None:
        return next((i for i in self.items if i.id == item_id), None)

    def _render_list(self) -> None:
        alive = {i.id for i in self.items}
        for iid in list(self.rows):
            if iid not in alive:
                self.rows.pop(iid).destroy()
        if not self.items:
            self.list.grid_forget()
            self.drop.grid(row=1, column=0, sticky="nsew", padx=20, pady=(6, 18))
        else:
            self.drop.grid_forget()
            self.list.grid(row=1, column=0, sticky="nsew", padx=(8, 4), pady=(0, 10))
        for idx, item in enumerate(self.items):
            row = self.rows.get(item.id)
            if row is None:
                row = self.rows[item.id] = QueueRow(self.list, self, item)
            row.grid(row=idx, column=0, sticky="ew", pady=1)
            row.refresh(idx + 1)
            row.set_selected(item.id == self.selected_id)
        ready = sum(1 for i in self.items if i.status == "ready")
        self.count.configure(text=f"{ready}/{len(self.items)} 待发送" if self.items else "")
        self.set_playing(self.app.preview_key)

    def select(self, item_id: int) -> None:
        if self.mode != "idle":
            return
        item = self._find(item_id)
        if item is None:
            return
        if item.status in ("done", "error"):
            item.status = "ready"  # 点选已发送的条目 = 准备重发
        self.selected_id = item_id
        self._render_list()
        self._idle_status()

    def remove_item(self, item_id: int) -> None:
        if self.current is not None and self.current.id == item_id and self.mode != "idle":
            self.app.toast("这条正在灌入，先停止再移除", "warn")
            return
        self.app.stop_preview_if(f"item:{item_id}")
        self.items = [i for i in self.items if i.id != item_id]
        if self.selected_id == item_id:
            nxt = self._next_ready()
            self.selected_id = nxt.id if nxt else None
        self._render_list()
        if self.mode == "idle":
            self._idle_status()

    def clear(self) -> None:
        if self.mode != "idle":
            self.app.toast("正在灌入，先停止再清空", "warn")
            return
        self.app.stop_preview_if(None)
        self.items.clear()
        self.selected_id = None
        self._render_list()
        self._idle_status()

    def _next_ready(self) -> SendItem | None:
        sel = self._find(self.selected_id)
        if sel is not None and sel.status == "ready":
            return sel
        return next((i for i in self.items if i.status == "ready"), None)

    def set_playing(self, key: str | None) -> None:
        for iid, row in self.rows.items():
            row.set_playing(key == f"item:{iid}")

    # ------------------------------------------------------------------ 发送
    def is_busy(self) -> bool:
        return self.mode != "idle"

    def on_send_click(self) -> None:
        if self.mode == "countdown":
            self._cancel_countdown()
            return
        if self.mode == "playing":
            if self.job:
                self.job.stop()
            return
        app = self.app
        if not app.backend.ok:
            app.toast(app.backend.error or "音频不可用", "error")
            return
        if app.is_recording():
            app.toast("正在录制，先停止录制再灌入发送", "warn")
            return
        item = self._next_ready()
        if item is None:
            app.toast("没有待发送的语音，先添加音频文件吧" if not self.items else "队列里的语音都已灌入。点选某一条可以重发", "warn")
            return
        if not self.current_device():
            app.toast("请先在上方选择输出设备（虚拟声卡 CABLE Input）", "warn")
            return
        self.current = item
        self.selected_id = item.id
        self._render_list()
        app.stop_preview_if(None)
        seconds = int(app.settings["countdown"])
        if seconds > 0:
            self.mode = "countdown"
            self._countdown_left = seconds
            self._countdown_step()
        else:
            self._start_play()

    def _countdown_step(self) -> None:
        if self._countdown_left <= 0:
            self._countdown_after = None
            self._start_play()
            return
        self.send_btn.configure(text=f"{self._countdown_left} 秒后开始（点击取消）")
        self._set_status(f"准备灌入：{self.current.title}\n请确认微信已经开始录语音。", C.accent)
        self._countdown_left -= 1
        self._countdown_after = self.after(1000, self._countdown_step)

    def _cancel_countdown(self) -> None:
        if self._countdown_after:
            self.after_cancel(self._countdown_after)
            self._countdown_after = None
        self.mode = "idle"
        self.current = None
        self._reset_button()
        self._idle_status()

    def _start_play(self) -> None:
        app, item = self.app, self.current
        if item is None:
            return
        s = app.settings
        pcm, limited = build_pcm(item.clip(), float(s["gain"]), float(s["lead_sec"]), float(s["tail_sec"]))
        device = self.current_device()
        monitor: str | bool | None = False
        if s["monitor"] and device != self._default_output:
            monitor = None  # None = 系统默认播放设备
        self.job = PlaybackJob(app.backend, f"send:{item.id}", app.emit, device, pcm=pcm, monitor_device=monitor)
        self.mode = "playing"
        item.status = "playing"
        self._render_list()
        self.progress.set(0)
        self.send_btn.configure(text="停止灌入", fg_color=C.danger, hover_color=C.danger_hover,
                                image=app.icon("stop", "white", 18))
        self._set_status(f"正在灌入：{item.title}\n播完之前不要在微信里松开/结束录音。", C.accent)
        app.set_busy("send", True)
        if limited:
            app.toast("音量偏大，已自动压低以免破音", "info")
        self.job.start()

    def on_progress(self, tag: str, done: float, total: float) -> None:
        if not tag.startswith("send:") or self.mode != "playing":
            return
        self.progress.set(min(1.0, done / total) if total else 0)
        self.time_label.configure(text=f"{media.fmt_time(done)} / {media.fmt_time(total)}")

    def on_done(self, tag: str, completed: bool) -> None:
        if not tag.startswith("send:"):
            return
        item = self.current
        self.job = None
        self.mode = "idle"
        self.current = None
        self.app.set_busy("send", False)
        self._reset_button()
        if item is not None:
            item.status = "done" if completed else "ready"
            if completed:
                nxt = self._next_ready_after(item)
                self.selected_id = nxt.id if nxt else item.id
        self._render_list()
        if completed:
            self.progress.set(1)
            if self.app.settings["chime"]:
                self.app.play_chime()
            nxt = self._next_ready()
            more = f"\n下一条：{nxt.title}" if nxt else ""
            self._set_status(f"已灌入完毕，现在去微信里点发送吧。{more}", C.ok)
        else:
            self.progress.set(0)
            self._set_status("已停止。", C.text2)

    def on_error(self, tag: str, message: str) -> None:
        if not tag.startswith("send:"):
            return
        if self.current is not None:
            self.current.status = "error"
        self.job = None
        self.mode = "idle"
        self.current = None
        self.app.set_busy("send", False)
        self._reset_button()
        self._render_list()
        self._set_status(f"灌入失败：{message}", C.danger)
        self.app.toast(f"灌入失败：{message}", "error")

    def _next_ready_after(self, item: SendItem) -> SendItem | None:
        try:
            idx = self.items.index(item)
        except ValueError:
            return self._next_ready()
        for it in self.items[idx + 1:] + self.items[:idx]:
            if it.status == "ready":
                return it
        return None

    def _reset_button(self) -> None:
        self.send_btn.configure(text="灌入下一条", fg_color=C.accent, hover_color=C.accent_hover,
                                image=self.app.icon("send", "white", 18))

    def _set_status(self, text: str, color: str = C.text2) -> None:
        self.status.configure(text=text, text_color=color)

    def _idle_status(self) -> None:
        nxt = self._next_ready()
        hk = self.app.settings["hotkey_send"]
        key = f"按 {hk}" if hk and hk != "关闭" else "点上面的按钮"
        if nxt is None:
            self._set_status("① 添加要发送的音频\n② 在微信里点麦克风开始录语音\n③ 回来点「灌入下一条」", C.text2)
        else:
            self._set_status(f"下一条：{nxt.title}（{media.fmt_time(nxt.duration)}）\n"
                             f"① 在微信里开始录语音\n② {key} 灌入\n③ 播完后在微信里发送", C.text2)
        self.progress.set(0)
        self.time_label.configure(text=f"0:00 / {media.fmt_time(nxt.duration) if nxt else '0:00'}")
