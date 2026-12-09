"""配色与字体：参考 Claude 深色模式的暖灰 + 陶土橙。"""
from __future__ import annotations

import sys
from functools import lru_cache
from pathlib import Path

import customtkinter as ctk

from .. import assets_dir

IS_WIN = sys.platform == "win32"


class C:
    bg = "#262624"            # 主背景
    sidebar = "#1F1E1D"       # 侧边栏
    card = "#30302E"          # 卡片
    card_hi = "#3A3936"       # 卡片内的悬停/选中
    field = "#262624"         # 输入框、下拉框
    border = "#3D3D3A"
    border_hi = "#4D4C48"
    text = "#FAF9F5"
    text2 = "#C2C0B6"
    text3 = "#8F8D86"
    accent = "#D97757"
    accent_hover = "#C6613F"
    accent_soft = "#3B2D27"
    on_accent = "#FFFFFF"
    ok = "#86B88A"
    warn = "#E3A857"
    danger = "#C4553F"
    danger_hover = "#A9483A"
    nav_hover = "#2A2927"
    nav_active = "#30302E"


if IS_WIN:
    UI_FONT = "Microsoft YaHei UI"
    MONO_FONT = "Consolas"
    SERIF_FONT = "Georgia"
else:  # 开发预览用
    UI_FONT = "WenQuanYi Zen Hei"
    MONO_FONT = "DejaVu Sans Mono"
    SERIF_FONT = "DejaVu Serif"


_fonts: dict[tuple, ctk.CTkFont] = {}


def font(size: int = 13, weight: str = "normal", family: str | None = None) -> ctk.CTkFont:
    key = (size, weight, family)
    f = _fonts.get(key)
    if f is None:
        f = _fonts[key] = ctk.CTkFont(family=family or UI_FONT, size=size, weight=weight)
    return f


@lru_cache(maxsize=None)
def icon(name: str, variant: str = "muted", size: int = 18) -> ctk.CTkImage | None:
    from PIL import Image

    path: Path = assets_dir() / "icons" / f"{name}_{variant}.png"
    if not path.is_file():
        return None
    img = Image.open(path)
    return ctk.CTkImage(light_image=img, dark_image=img, size=(size, size))


@lru_cache(maxsize=None)
def logo(size: int = 34) -> ctk.CTkImage | None:
    from PIL import Image

    path = assets_dir() / "logo.png"
    if not path.is_file():
        return None
    img = Image.open(path)
    return ctk.CTkImage(light_image=img, dark_image=img, size=(size, size))
