"""「设置与帮助」页面。"""
from __future__ import annotations

from typing import TYPE_CHECKING, Callable

import customtkinter as ctk

from .. import APP_NAME, APP_NAME_EN, VERSION, data_dir, winutil
from .theme import C, font
from .widgets import Card, PageHeader, label, option_menu, scroll_frame, secondary_button, slider, switch

if TYPE_CHECKING:
    from .app_window import VoiceBridgeApp

VB_CABLE_URL = "https://vb-audio.com/Cable/"

GUIDE_RECORD = (
    "1. 打开「录制导出」，方式选「自动分段」，点「开始录制」（或按 F10）。\n"
    "2. 到微信里一条条点开要保存的语音（收藏、聊天记录里的都可以）。\n"
    "3. 每条语音之间停顿一会儿，声桥会自动把它们存成单独的文件。\n"
    "4. 全部播完后点「停止录制」。录音期间其他软件不要出声，避免录进去。"
)
GUIDE_SEND_SETUP = (
    "1. 点下面的按钮打开 VB-CABLE 官网，下载 “VBCABLE_Driver_Pack” 压缩包并解压。\n"
    "2. 右键 VBCABLE_Setup_x64.exe → 以管理员身份运行 → Install Driver，装完重启电脑。\n"
    "3. 打开微信 → 设置 → 通用设置（或“音视频”），把麦克风选成 “CABLE Output”；\n"
    "    或在 Windows「声音设置」→ 输入 里把默认麦克风设为 “CABLE Output”。\n"
    "4. 回到声桥的「灌入发送」，输出设备选 “CABLE Input”，状态灯变绿就好了。"
)
GUIDE_SEND_USE = (
    "1. 把音频文件拖进「灌入发送」的队列。\n"
    "2. 在微信聊天窗口点麦克风，开始录语音。\n"
    "3. 按 F9（或点「灌入下一条」），声音会被“灌”进微信的麦克风。\n"
    "4. 播放完毕会有“叮咚”提示，这时在微信里点发送。超过 60 秒的音频会自动切段，一段一段发。"
)
GUIDE_TIPS = (
    "· 用完记得把微信 / 系统的麦克风切回你的真实麦克风，不然打语音电话时对方听不到你。\n"
    "· 想听自己发出去的效果，可以打开「同时用扬声器播放」。\n"
    "· 录出来声音太小或断断续续，可以在下面调低“声音判定阈值”，或调长“停顿多久算一条结束”。"
)


class SettingsPage(ctk.CTkFrame):
    def __init__(self, master, app: "VoiceBridgeApp"):
        super().__init__(master, fg_color="transparent")
        self.app = app
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        PageHeader(self, "设置与帮助", "快捷键、录制和发送的细节参数，以及第一次使用的安装教程。").grid(
            row=0, column=0, sticky="ew", pady=(0, 14))
        self.scroll = scroll_frame(self)
        self.scroll.grid(row=1, column=0, sticky="nsew")
        self.scroll.grid_columnconfigure(0, weight=1)
        r = 0

        # ------------------------------------------------------------ 使用教程
        self.guide_card = guide = self._card(r, "使用教程")
        r += 1
        self._section(guide, "录制导出：把微信语音存成文件", GUIDE_RECORD)
        self._section(guide, "灌入发送：第一次使用前的准备（只需一次）", GUIDE_SEND_SETUP)
        btns = ctk.CTkFrame(guide, fg_color="transparent")
        btns.pack(anchor="w", padx=20, pady=(0, 12))
        secondary_button(btns, "下载 VB-CABLE（官网）", lambda: winutil.open_url(VB_CABLE_URL)).pack(side="left")
        secondary_button(btns, "打开 Windows 声音设置",
                         lambda: app.safe(winutil.open_sound_settings)).pack(side="left", padx=8)
        secondary_button(btns, "打开录音设备面板",
                         lambda: app.safe(winutil.open_recording_devices)).pack(side="left")
        self._section(guide, "灌入发送：日常使用", GUIDE_SEND_USE)
        self._section(guide, "小提示", GUIDE_TIPS, last=True)

        # ------------------------------------------------------------ 快捷键
        hk = self._card(r, "全局快捷键", "在任何窗口（包括微信）里按都有效")
        r += 1
        self._menu_row(hk, "灌入下一条 / 停止", "hotkey_send", winutil.HOTKEY_CHOICES, self._hotkey_changed)
        self._menu_row(hk, "开始 / 停止录制", "hotkey_record", winutil.HOTKEY_CHOICES, self._hotkey_changed,
                       last=True)

        # ------------------------------------------------------------ 录制参数
        rec = self._card(r, "录制参数")
        r += 1
        self._slider_row(rec, "声音判定阈值", "silence_db", -65, -25, 40, lambda v: f"{v:.0f} dB",
                         "数值越小越灵敏；录不全就调小，误录杂音就调大")
        self._slider_row(rec, "停顿多久算一条结束", "silence_sec", 0.5, 5.0, 45, lambda v: f"{v:.1f} 秒",
                         "自动分段时使用；一条语音被切成两半就调长一点")
        self._slider_row(rec, "最短保留时长", "min_voice_sec", 0.1, 2.0, 19, lambda v: f"{v:.1f} 秒",
                         "比这更短的声音（比如提示音、点击声）不保存")
        self._switch_row(rec, "保存时自动调整音量（标准化）", "normalize")
        self._switch_row(rec, "手动录制时去掉开头和结尾的静音", "trim_manual", last=True)

        # ------------------------------------------------------------ 发送参数
        snd = self._card(r, "发送参数")
        r += 1
        self._slider_row(snd, "开头留白", "lead_sec", 0.0, 1.5, 15, lambda v: f"{v:.1f} 秒",
                         "给微信一点反应时间，避免吞掉第一个字")
        self._slider_row(snd, "结尾留白", "tail_sec", 0.0, 2.0, 20, lambda v: f"{v:.1f} 秒",
                         "播完后再多留一点空白，避免最后一个字被截断")
        self._switch_row(snd, "灌入完毕后播放“叮咚”提示音（只有你能听到）", "chime", last=True)

        # ------------------------------------------------------------ 其他
        other = self._card(r, "其他")
        r += 1
        row = ctk.CTkFrame(other, fg_color="transparent")
        row.pack(fill="x", padx=20, pady=(0, 16))
        secondary_button(row, "创建桌面快捷方式", app.create_shortcut).pack(side="left")
        secondary_button(row, "打开配置和日志文件夹",
                         lambda: app.safe(winutil.open_path, data_dir())).pack(side="left", padx=8)
        label(row, f"{APP_NAME} {APP_NAME_EN}  v{VERSION}", 12, C.text3, anchor="e").pack(side="right")

    # ------------------------------------------------------------------ 布局小工具
    def _card(self, row: int, title: str, subtitle: str = "") -> Card:
        card = Card(self.scroll)
        card.grid(row=row, column=0, sticky="ew", pady=(0, 14), padx=(0, 6))
        head = ctk.CTkFrame(card, fg_color="transparent")
        head.pack(fill="x", padx=20, pady=(16, 10))
        label(head, title, 15, C.text, "bold").pack(side="left")
        if subtitle:
            label(head, subtitle, 12, C.text3).pack(side="left", padx=12)
        return card

    def _section(self, card, title: str, body: str, last: bool = False) -> None:
        label(card, title, 13, C.accent, "bold").pack(anchor="w", padx=20, pady=(2, 4))
        ctk.CTkLabel(card, text=body, font=font(12), text_color=C.text2, justify="left", anchor="w",
                     wraplength=700).pack(anchor="w", fill="x", padx=20, pady=(0, 16 if last else 12))

    def _menu_row(self, card, title: str, key: str, values: list[str], on_change: Callable[[], None],
                  last: bool = False) -> None:
        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=20, pady=(0, 16 if last else 8))
        label(row, title, 13, C.text2).pack(side="left")

        def changed(value: str) -> None:
            self.app.settings.set(key, value)
            self.app.settings_changed()
            on_change()

        m = option_menu(row, values, changed, width=170)
        m.set(self.app.settings[key])
        m.pack(side="right")

    def _slider_row(self, card, title: str, key: str, lo: float, hi: float, steps: int,
                    fmt: Callable[[float], str], hint: str) -> None:
        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=20, pady=(0, 10))
        row.grid_columnconfigure(0, weight=1)
        label(row, title, 13, C.text2).grid(row=0, column=0, sticky="w")
        value = label(row, "", 12, C.text, anchor="e", width=70)
        value.grid(row=0, column=2, sticky="e")
        label(row, hint, 11, C.text3).grid(row=1, column=0, sticky="w")

        def changed(v: float) -> None:
            value.configure(text=fmt(v))
            self.app.settings.set(key, round(float(v), 2))
            self.app.settings_changed()

        s = slider(row, lo, hi, steps, changed, width=220)
        s.set(float(self.app.settings[key]))
        s.grid(row=0, column=1, rowspan=2, padx=12)
        value.configure(text=fmt(float(self.app.settings[key])))

    def _switch_row(self, card, title: str, key: str, last: bool = False) -> None:
        def changed() -> None:
            self.app.settings.set(key, bool(sw.get()))
            self.app.settings_changed()

        sw = switch(card, title, changed)
        (sw.select if self.app.settings[key] else sw.deselect)()
        sw.pack(anchor="w", padx=20, pady=(2, 16 if last else 6))

    def _hotkey_changed(self) -> None:
        self.app.update_hotkeys()

    def scroll_to(self, section: str) -> None:
        if section == "guide":
            try:
                self.scroll._parent_canvas.yview_moveto(0)
            except Exception:
                pass
