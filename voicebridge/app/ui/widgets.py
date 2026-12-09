"""通用界面组件。"""
from __future__ import annotations

import collections
import tkinter as tk
from typing import Callable

import customtkinter as ctk

from .theme import C, font, icon


def scale_of(widget) -> float:
    try:
        return float(ctk.ScalingTracker.get_widget_scaling(widget))
    except Exception:
        return 1.0


# --------------------------------------------------------------------------- 容器
class Card(ctk.CTkFrame):
    def __init__(self, master, **kw):
        kw.setdefault("fg_color", C.card)
        kw.setdefault("corner_radius", 14)
        kw.setdefault("border_width", 1)
        kw.setdefault("border_color", C.border)
        super().__init__(master, **kw)


class PageHeader(ctk.CTkFrame):
    def __init__(self, master, title: str, subtitle: str):
        super().__init__(master, fg_color="transparent")
        ctk.CTkLabel(self, text=title, font=font(22, "bold"), text_color=C.text, anchor="w").pack(anchor="w")
        self.sub = ctk.CTkLabel(self, text=subtitle, font=font(13), text_color=C.text3, anchor="w",
                                justify="left", wraplength=640)
        self.sub.pack(anchor="w", pady=(4, 0))


def label(master, text: str = "", size: int = 13, color: str = C.text, weight: str = "normal",
          family: str | None = None, **kw) -> ctk.CTkLabel:
    kw.setdefault("anchor", "w")
    return ctk.CTkLabel(master, text=text, font=font(size, weight, family), text_color=color, **kw)


# --------------------------------------------------------------------------- 按钮
def primary_button(master, text: str, command: Callable, icon_name: str | None = None, **kw) -> ctk.CTkButton:
    kw.setdefault("height", 40)
    kw.setdefault("corner_radius", 10)
    return ctk.CTkButton(master, text=text, command=command, fg_color=C.accent, hover_color=C.accent_hover,
                         text_color=C.on_accent, text_color_disabled="#F3D6CC", font=font(14, "bold"),
                         image=icon(icon_name, "white", 18) if icon_name else None, **kw)


def secondary_button(master, text: str, command: Callable, icon_name: str | None = None, **kw) -> ctk.CTkButton:
    kw.setdefault("height", 32)
    kw.setdefault("corner_radius", 8)
    return ctk.CTkButton(master, text=text, command=command, fg_color=C.card_hi, hover_color=C.border_hi,
                         text_color=C.text, font=font(12), border_width=0,
                         image=icon(icon_name, "light", 15) if icon_name else None, **kw)


def ghost_button(master, text: str, command: Callable, color: str = C.text2, icon_name: str | None = None,
                 **kw) -> ctk.CTkButton:
    kw.setdefault("height", 28)
    kw.setdefault("corner_radius", 7)
    kw.setdefault("width", 10)
    return ctk.CTkButton(master, text=text, command=command, fg_color="transparent", hover_color=C.card_hi,
                         text_color=color, font=font(12), border_width=0,
                         image=icon(icon_name, "muted", 14) if icon_name else None, **kw)


# --------------------------------------------------------------------------- 输入控件
def option_menu(master, values: list[str], command: Callable[[str], None], width: int = 220, **kw) -> ctk.CTkOptionMenu:
    return ctk.CTkOptionMenu(
        master, values=values or [""], command=command, width=width, height=32, corner_radius=8,
        fg_color=C.field, button_color=C.field, button_hover_color=C.card_hi,
        text_color=C.text, dropdown_fg_color=C.card, dropdown_hover_color=C.card_hi,
        dropdown_text_color=C.text, font=font(12), dropdown_font=font(12), dynamic_resizing=False, **kw)


def segmented(master, values: list[str], command: Callable[[str], None], **kw) -> ctk.CTkSegmentedButton:
    return ctk.CTkSegmentedButton(
        master, values=values, command=command, height=30, corner_radius=8, border_width=2,
        fg_color=C.field, selected_color=C.accent, selected_hover_color=C.accent_hover,
        unselected_color=C.field, unselected_hover_color=C.card_hi, text_color=C.text,
        font=font(12), **kw)


def slider(master, from_: float, to: float, steps: int, command: Callable[[float], None], **kw) -> ctk.CTkSlider:
    return ctk.CTkSlider(master, from_=from_, to=to, number_of_steps=steps, command=command, height=16,
                         fg_color=C.border, progress_color=C.accent, button_color=C.text,
                         button_hover_color="#FFFFFF", **kw)


def switch(master, text: str, command: Callable[[], None], **kw) -> ctk.CTkSwitch:
    return ctk.CTkSwitch(master, text=text, command=command, font=font(12), text_color=C.text2,
                         progress_color=C.accent, button_color=C.text, button_hover_color="#FFFFFF",
                         fg_color=C.border_hi, switch_width=36, switch_height=18, **kw)


def progress_bar(master, **kw) -> ctk.CTkProgressBar:
    bar = ctk.CTkProgressBar(master, height=6, corner_radius=3, fg_color=C.border, progress_color=C.accent, **kw)
    bar.set(0)
    return bar


def scroll_frame(master, **kw) -> ctk.CTkScrollableFrame:
    kw.setdefault("fg_color", "transparent")
    return ctk.CTkScrollableFrame(master, scrollbar_button_color=C.border_hi,
                                  scrollbar_button_hover_color=C.text3, corner_radius=0, **kw)


class StatusDot(tk.Canvas):
    def __init__(self, master, color: str = C.text3, size: int = 8, bg: str = C.card):
        s = scale_of(master)
        px = int(size * s)
        super().__init__(master, width=px, height=px, bg=bg, highlightthickness=0, bd=0)
        self._oval = self.create_oval(0, 0, px - 1, px - 1, fill=color, outline=color)

    def set(self, color: str) -> None:
        self.itemconfigure(self._oval, fill=color, outline=color)


# --------------------------------------------------------------------------- 音量波形
class LevelMeter(tk.Canvas):
    """滚动的实时音量条：每个竖条代表一小段时间的音量。"""

    def __init__(self, master, height: int = 56, bg: str = C.field):
        self._s = scale_of(master)
        super().__init__(master, height=int(height * self._s), bg=bg, highlightthickness=0, bd=0)
        self._levels: collections.deque[tuple[float, bool]] = collections.deque(maxlen=600)
        self.threshold_db = -45.0
        self.live = False
        self._dirty = True
        self.bind("<Configure>", lambda e: self.redraw())

    @staticmethod
    def _norm(db: float) -> float:
        return max(0.0, min(1.0, (db + 60.0) / 60.0))

    def push(self, db: float, hot: bool) -> None:
        self._levels.append((self._norm(db), hot))
        self._dirty = True

    def clear(self) -> None:
        self._levels.clear()
        self._dirty = True
        self.redraw()

    def redraw(self) -> None:
        self._dirty = False
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 10 or h < 10:
            return
        s = self._s
        bar_w = max(2, int(3 * s))
        step = bar_w + max(2, int(3 * s))
        pad = 8 * s
        mid = h / 2
        usable = mid - pad
        n = int((w - 2 * pad) // step)
        levels = list(self._levels)[-n:] if n > 0 else []
        # 阈值参考线
        t = self._norm(self.threshold_db) * usable
        if self.live:
            for y in (mid - t, mid + t):
                self.create_line(pad, y, w - pad, y, fill=C.border, dash=(2, 4))
        x0 = w - pad - len(levels) * step + step / 2
        for i in range(n - len(levels)):  # 左侧空白处画小圆点作为底纹
            x = pad + step / 2 + i * step
            self.create_line(x, mid, x + 0.01, mid, width=bar_w, capstyle=tk.ROUND, fill=C.border)
        for i, (lv, hot) in enumerate(levels):
            x = x0 + i * step
            half = max(0.01, lv * usable)
            color = C.accent if hot else (C.text3 if lv > 0.05 else C.border_hi)
            self.create_line(x, mid - half, x, mid + half + 0.01, width=bar_w, capstyle=tk.ROUND, fill=color)

    def tick(self) -> None:
        if self._dirty:
            self.redraw()


# --------------------------------------------------------------------------- 提示条
class Toast:
    """页面右上角的轻提示（那里总是纯色背景，圆角不会露底）。"""

    COLORS = {"info": C.text3, "ok": C.ok, "warn": C.warn, "error": C.danger}

    def __init__(self, root) -> None:
        self.root = root
        self.frame = ctk.CTkFrame(root, fg_color="#3A3936", corner_radius=12, border_width=1,
                                  border_color=C.border_hi, bg_color=C.bg)
        self.dot = StatusDot(self.frame, bg="#3A3936")
        self.dot.pack(side="left", padx=(14, 8), pady=12)
        self.text = ctk.CTkLabel(self.frame, text="", font=font(13), text_color=C.text, wraplength=460,
                                 justify="left")
        self.text.pack(side="left", padx=(0, 16), pady=8)
        self._after = None

    def show(self, message: str, kind: str = "info", ms: int = 2800) -> None:
        self.dot.set(self.COLORS.get(kind, C.text3))
        self.text.configure(text=message)
        self.frame.place(relx=1.0, rely=0.0, x=-30, y=20, anchor="ne")
        self.frame.lift()
        if self._after:
            self.root.after_cancel(self._after)
        self._after = self.root.after(ms if kind != "error" else max(ms, 5000), self.hide)

    def hide(self) -> None:
        self._after = None
        self.frame.place_forget()
