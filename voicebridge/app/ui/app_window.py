"""主窗口：侧边栏 + 三个页面 + 后台事件分发。"""
from __future__ import annotations

import logging
import queue
import threading
import time
import tkinter as tk
from pathlib import Path
from typing import Any, Callable

import customtkinter as ctk

from .. import APP_NAME, APP_NAME_EN, APP_TAGLINE, APP_TITLE, VERSION, assets_dir, media, winutil
from ..audio import DeviceList, pick_virtual
from ..sender import CANON_RATE, PlaybackJob, SendItem, chime
from ..settings import Settings
from . import theme
from .page_record import RecordPage
from .page_send import SendPage
from .page_settings import SettingsPage
from .theme import C, font
from .widgets import StatusDot, Toast, label

log = logging.getLogger(__name__)

NAV = [
    ("record", "录制导出", "mic"),
    ("send", "灌入发送", "send"),
    ("settings", "设置与帮助", "sliders"),
]


class NavItem(ctk.CTkButton):
    def __init__(self, master, key: str, text: str, icon_name: str, command: Callable[[str], None]):
        self.key, self.icon_name = key, icon_name
        super().__init__(master, text=f"  {text}", anchor="w", height=42, corner_radius=10,
                         fg_color="transparent", hover_color=C.nav_hover, text_color=C.text2,
                         font=font(14), image=theme.icon(icon_name, "muted", 18),
                         command=lambda: command(key))
        self.badge = None

    def set_active(self, on: bool) -> None:
        self.configure(fg_color=C.nav_active if on else "transparent",
                       text_color=C.text if on else C.text2,
                       image=theme.icon(self.icon_name, "light" if on else "muted", 18),
                       font=font(14, "bold" if on else "normal"))


class VoiceBridgeApp(ctk.CTk):
    def __init__(self, backend, settings: Settings | None = None) -> None:
        super().__init__(fg_color=C.bg)
        self.backend = backend
        self.settings = settings or Settings()
        self.devices = DeviceList()
        self.events: queue.Queue[tuple] = queue.Queue()
        self.busy: dict[str, bool] = {"record": False, "send": False}
        self.preview_key: str | None = None
        self.preview_job: PlaybackJob | None = None
        self._save_after = None
        self._last_refresh = 0.0
        self._refreshing = False
        self._closing = False
        self.callback_errors: list[str] = []

        self.title(APP_TITLE)
        self._apply_icon()
        geo = self.settings["geometry"]
        self.geometry(geo.split("+")[0] if geo else "1000x680")
        self.minsize(900, 620)
        self.report_callback_exception = self._on_tk_error

        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self._build_sidebar()
        self.content = ctk.CTkFrame(self, fg_color=C.bg, corner_radius=0)
        self.content.grid(row=0, column=1, sticky="nsew")
        self.content.grid_columnconfigure(0, weight=1)
        self.content.grid_rowconfigure(0, weight=1)

        self.pages: dict[str, ctk.CTkFrame] = {
            "record": RecordPage(self.content, self),
            "send": SendPage(self.content, self),
            "settings": SettingsPage(self.content, self),
        }
        self.record_page: RecordPage = self.pages["record"]  # type: ignore[assignment]
        self.send_page: SendPage = self.pages["send"]  # type: ignore[assignment]
        self.settings_page: SettingsPage = self.pages["settings"]  # type: ignore[assignment]
        self.current_page = ""
        self.toast_ui = Toast(self.content)

        self.hotkeys = winutil.GlobalHotkeys(lambda name: self.emit(("hotkey", name)),
                                             lambda name, spec: self.emit(("hotkey_fail", name, spec)))
        self.hotkeys.start(self._hotkey_map())
        self._setup_drop()

        self.show_page(self.settings["last_page"] if self.settings["last_page"] in self.pages else "record")
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.bind("<FocusIn>", self._on_focus)
        self.after(30, self._pump)
        self.after(50, lambda: winutil.style_titlebar(self, C.sidebar, C.text, C.sidebar))
        self.refresh_devices(silent=True)
        if not self.backend.ok:
            self.after(600, lambda: self.toast(self.backend.error or "音频不可用", "error"))

    # ------------------------------------------------------------------ 外观
    def _apply_icon(self) -> None:
        ico, png = assets_dir() / "icon.ico", assets_dir() / "icon.png"
        try:
            if winutil.IS_WIN and ico.is_file():
                self.iconbitmap(default=str(ico))
            elif png.is_file():
                self._icon_img = tk.PhotoImage(file=str(png))
                self.iconphoto(True, self._icon_img)
        except Exception:
            log.debug("set icon failed", exc_info=True)

    @staticmethod
    def icon(name: str, variant: str = "muted", size: int = 18):
        return theme.icon(name, variant, size)

    def _build_sidebar(self) -> None:
        bar = ctk.CTkFrame(self, fg_color=C.sidebar, corner_radius=0, width=232)
        bar.grid(row=0, column=0, sticky="nsew")
        bar.grid_propagate(False)
        bar.grid_columnconfigure(0, weight=1)
        bar.grid_rowconfigure(2, weight=1)

        brand = ctk.CTkFrame(bar, fg_color="transparent")
        brand.grid(row=0, column=0, sticky="ew", padx=18, pady=(22, 26))
        ctk.CTkLabel(brand, text="", image=theme.logo(38)).grid(row=0, column=0, rowspan=2, padx=(0, 12))
        label(brand, APP_NAME, 20, C.text, "bold").grid(row=0, column=1, sticky="sw")
        label(brand, f"{APP_NAME_EN} · {APP_TAGLINE}", 11, C.text3).grid(row=1, column=1, sticky="nw")

        nav = ctk.CTkFrame(bar, fg_color="transparent")
        nav.grid(row=1, column=0, sticky="ew", padx=12)
        nav.grid_columnconfigure(0, weight=1)
        self.nav: dict[str, NavItem] = {}
        for i, (key, text, ic) in enumerate(NAV):
            item = NavItem(nav, key, text, ic, self.show_page)
            item.grid(row=i, column=0, sticky="ew", pady=2)
            self.nav[key] = item

        status = ctk.CTkFrame(bar, fg_color="transparent")
        status.grid(row=3, column=0, sticky="ew", padx=20, pady=(0, 18))
        status.grid_columnconfigure(1, weight=1)
        label(status, "设备状态", 11, C.text3).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))
        self.loop_dot = StatusDot(status, C.text3, bg=C.sidebar)
        self.loop_dot.grid(row=1, column=0, padx=(0, 8))
        self.loop_text = label(status, "内录：检测中…", 11, C.text2)
        self.loop_text.grid(row=1, column=1, sticky="w")
        self.cable_dot = StatusDot(status, C.text3, bg=C.sidebar)
        self.cable_dot.grid(row=2, column=0, padx=(0, 8))
        self.cable_text = label(status, "虚拟声卡：检测中…", 11, C.text2)
        self.cable_text.grid(row=2, column=1, sticky="w", pady=(2, 0))
        label(status, f"v{VERSION}" + ("  ·  演示模式" if getattr(self.backend, "name", "") == "演示模式" else ""),
              10, C.text3).grid(row=3, column=0, columnspan=2, sticky="w", pady=(12, 0))

    def show_page(self, key: str, section: str | None = None) -> None:
        if key not in self.pages:
            return
        if self.current_page and self.current_page != key:
            self.pages[self.current_page].grid_forget()
        self.pages[key].grid(row=0, column=0, sticky="nsew", padx=32, pady=(26, 24))
        self.current_page = key
        for k, item in self.nav.items():
            item.set_active(k == key)
        if key == "settings" and section:
            self.settings_page.scroll_to(section)
        self.settings.set("last_page", key)

    # ------------------------------------------------------------------ 通用
    def emit(self, event: tuple) -> None:
        """后台线程 → 界面线程。"""
        self.events.put(event)

    def toast(self, message: str, kind: str = "info") -> None:
        self.toast_ui.show(message, kind)

    def safe(self, fn: Callable, *args: Any) -> None:
        try:
            fn(*args)
        except Exception as e:
            log.exception("action failed")
            self.toast(f"操作失败：{e}", "error")

    def settings_changed(self) -> None:
        if self._save_after:
            self.after_cancel(self._save_after)
        self._save_after = self.after(600, self._save_settings)
        self.record_page._update_hint()

    def _save_settings(self) -> None:
        self._save_after = None
        self.settings.save()

    def set_busy(self, what: str, on: bool) -> None:
        self.busy[what] = on
        dot_text = {"record": "录制中", "send": "灌入中"}
        for key, nav_key in (("record", "record"), ("send", "send")):
            base = dict((k, t) for k, t, _ in NAV)[nav_key]
            self.nav[nav_key].configure(text=f"  {base}" + (f"  ·  {dot_text[key]}" if self.busy[key] else ""))

    def is_recording(self) -> bool:
        return self.busy["record"]

    def is_sending(self) -> bool:
        return self.busy["send"]

    def _on_tk_error(self, exc, val, tb) -> None:
        log.error("Tk callback error", exc_info=(exc, val, tb))
        self.callback_errors.append(f"{exc.__name__}: {val}")
        try:
            self.toast(f"出了点问题：{val}", "error")
        except Exception:
            pass

    # ------------------------------------------------------------------ 设备
    def refresh_devices(self, silent: bool = False) -> None:
        if self._refreshing:
            return
        self._refreshing = True
        self._last_refresh = time.monotonic()

        def work() -> None:
            try:
                devices = self.backend.list_devices()
            except Exception as e:  # pragma: no cover
                devices = DeviceList(error=str(e))
            self.emit(("devices", devices, silent))

        threading.Thread(target=work, daemon=True).start()

    def _on_focus(self, event) -> None:
        if event.widget is self and not any(self.busy.values()) and time.monotonic() - self._last_refresh > 4:
            self.refresh_devices(silent=True)

    def _apply_devices(self, devices: DeviceList, silent: bool) -> None:
        self._refreshing = False
        self.devices = devices
        if devices.error:
            self.loop_dot.set(C.danger)
            self.loop_text.configure(text="内录：不可用")
            self.cable_dot.set(C.danger)
            self.cable_text.configure(text="虚拟声卡：不可用")
        else:
            default_loop = next((d for d in devices.loopbacks if d.is_default), None)
            if devices.loopbacks:
                self.loop_dot.set(C.ok)
                name = (default_loop or devices.loopbacks[0]).label
                self.loop_text.configure(text=f"内录：{self._clip_text(name, 16)}")
            else:
                self.loop_dot.set(C.warn)
                self.loop_text.configure(text="内录：没有播放设备")
            cable = pick_virtual(devices.outputs)
            self.cable_dot.set(C.ok if cable else C.warn)
            self.cable_text.configure(text="虚拟声卡：已就绪" if cable else "虚拟声卡：未安装")
        if not self.record_page.session:
            self.record_page.set_devices(devices)
        if not self.send_page.is_busy():
            self.send_page.set_devices(devices)
        if not silent:
            self.toast("设备列表已刷新", "info")

    @staticmethod
    def _clip_text(text: str, n: int) -> str:
        return text if len(text) <= n else text[: n - 1] + "…"

    # ------------------------------------------------------------------ 试听
    def preview_file(self, path: Path) -> None:
        key = str(path)
        self._start_preview(key, loader=lambda: media.decode_mono(path, CANON_RATE))

    def preview_item(self, item: SendItem) -> None:
        self._start_preview(f"item:{item.id}", pcm=item.clip())

    def _start_preview(self, key: str, pcm=None, loader=None) -> None:
        if self.preview_key == key:
            self.stop_preview_if(None)
            return
        if self.is_sending() or self.is_recording():
            self.toast("录制或灌入进行中，暂时不能试听", "warn")
            return
        self.stop_preview_if(None)
        if not self.backend.ok:
            self.toast(self.backend.error or "音频不可用", "error")
            return
        self.preview_key = key
        self.preview_job = PlaybackJob(self.backend, f"preview:{key}", self.emit, None, pcm=pcm, loader=loader).start()
        self._sync_preview_buttons()

    def stop_preview_if(self, key: str | None) -> None:
        """停止试听；key 为 None 时停止任何试听。"""
        if self.preview_job is not None and (key is None or key == self.preview_key):
            self.preview_job.stop()
            self.preview_job = None
            self.preview_key = None
            self._sync_preview_buttons()

    def _sync_preview_buttons(self) -> None:
        self.record_page.set_playing(self.preview_key)
        self.send_page.set_playing(self.preview_key)

    def play_chime(self) -> None:
        stop = threading.Event()

        def work() -> None:
            try:
                self.backend.play(chime(), CANON_RATE, None, stop, None)
            except Exception:
                log.debug("chime failed", exc_info=True)

        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------------ 跨页面动作
    def send_files(self, paths: list[Path]) -> None:
        self.send_page.add_files(paths)
        self.show_page("send")

    def create_shortcut(self) -> None:
        try:
            target, args, workdir = winutil.shortcut_target()
            ico = assets_dir() / "icon.ico"
            path = winutil.create_desktop_shortcut(APP_NAME, target, args, workdir, str(ico), APP_TITLE)
            self.toast(f"已在桌面创建快捷方式：{Path(path).name}", "ok")
        except Exception as e:
            self.toast(f"创建快捷方式失败：{e}", "error")

    # ------------------------------------------------------------------ 快捷键
    def _hotkey_map(self) -> dict[str, str]:
        return {"send": self.settings["hotkey_send"], "record": self.settings["hotkey_record"]}

    def update_hotkeys(self) -> None:
        m = self._hotkey_map()
        if m["send"] != "关闭" and m["send"] == m["record"]:
            self.toast("两个快捷键不能设成同一个键", "warn")
        self.hotkeys.update(m)
        self.send_page.update_hotkey_label()
        if not self.record_page.session:
            self.record_page._update_state_idle()
        if self.send_page.mode == "idle":
            self.send_page._idle_status()

    # ------------------------------------------------------------------ 拖放
    def _setup_drop(self) -> None:
        if not winutil.IS_WIN:
            return
        try:
            import windnd  # type: ignore

            def on_drop(files) -> None:
                paths = []
                for f in files:
                    if isinstance(f, bytes):
                        f = f.decode("mbcs", errors="replace")
                    paths.append(Path(f))
                self.emit(("drop", paths))

            windnd.hook_dropfiles(self, func=on_drop, force_unicode=True)
        except Exception:
            log.warning("drag & drop unavailable", exc_info=True)

    def _on_drop(self, paths: list[Path]) -> None:
        audio, skipped = [], 0
        for p in paths:
            if p.is_dir():
                audio += sorted(x for x in p.iterdir() if x.is_file() and media.is_audio_file(x))
            elif media.is_audio_file(p):
                audio.append(p)
            else:
                skipped += 1
        if audio:
            self.send_files(audio)
        if skipped:
            self.toast(f"有 {skipped} 个文件不是支持的音频格式，已跳过", "warn")

    # ------------------------------------------------------------------ 事件分发
    def _pump(self) -> None:
        try:
            for _ in range(200):
                try:
                    ev = self.events.get_nowait()
                except queue.Empty:
                    break
                try:
                    self._dispatch(ev)
                except Exception:
                    log.exception("dispatch %s", ev[0])
                    self.callback_errors.append(f"dispatch {ev[0]}")
        finally:
            if not self._closing:
                self.after(30, self._pump)

    def _dispatch(self, ev: tuple) -> None:
        kind = ev[0]
        rp, sp = self.record_page, self.send_page
        if kind == "rec_level":
            rp.on_level(ev[1], ev[2])
        elif kind == "rec_state":
            rp.on_state(ev[1], ev[2])
        elif kind == "rec_saved":
            rp.on_saved(ev[1], ev[2], ev[3])
        elif kind == "rec_error":
            rp.on_error(ev[1])
        elif kind == "rec_stopped":
            rp.on_stopped(ev[1])
        elif kind == "file_duration":
            rp.on_duration(ev[1], ev[2])
        elif kind == "send_loaded":
            sp.on_loaded(ev[1], ev[2], ev[3])
        elif kind in ("play_progress", "play_done", "play_error", "play_warn"):
            tag = ev[1]
            if tag.startswith("preview:"):
                self._preview_event(kind, tag[len("preview:"):], ev)
            elif kind == "play_progress":
                sp.on_progress(tag, ev[2], ev[3])
            elif kind == "play_done":
                sp.on_done(tag, ev[2])
            elif kind == "play_error":
                sp.on_error(tag, ev[2])
            else:
                self.toast(ev[2], "warn")
        elif kind == "devices":
            self._apply_devices(ev[1], ev[2])
        elif kind == "hotkey":
            self._on_hotkey(ev[1])
        elif kind == "hotkey_fail":
            self.toast(f"快捷键 {ev[2]} 被别的软件占用了，请在「设置与帮助」里换一个", "warn")
        elif kind == "drop":
            self._on_drop(ev[1])

    def _preview_event(self, kind: str, key: str, ev: tuple) -> None:
        if kind == "play_error":
            self.toast(f"试听失败：{ev[2]}", "error")
        if kind in ("play_done", "play_error") and key == self.preview_key:
            self.preview_job = None
            self.preview_key = None
            self._sync_preview_buttons()

    def _on_hotkey(self, name: str) -> None:
        if name == "send":
            self.send_page.on_send_click()
        elif name == "record":
            self.record_page.toggle()

    # ------------------------------------------------------------------ 退出
    def on_close(self) -> None:
        if self._closing:
            return
        self._closing = True
        try:
            if self.record_page.session is not None:
                session = self.record_page.session
                session.stop()
                session.join(timeout=15)  # 等正在保存的录音写完
            if self.send_page.job is not None:
                self.send_page.job.stop()
            self.stop_preview_if(None)
            self.hotkeys.stop()
            if self.state() == "normal":
                self.settings.set("geometry", self.geometry().split("+")[0])
            self.settings.save()
        except Exception:
            log.exception("close")
        self.destroy()
