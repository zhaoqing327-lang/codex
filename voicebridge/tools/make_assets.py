"""生成声桥的图标资源（开发用，运行一次即可，结果已放在 assets/ 里）。

用法:  python tools/make_assets.py
依赖:  Pillow
"""
from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
ICONS = ASSETS / "icons"

CLAY_TOP = (226, 134, 102)
CLAY_BOTTOM = (192, 94, 62)
CREAM = (250, 249, 245)
CHARCOAL = (38, 38, 36)


# --------------------------------------------------------------------------- app icon
def _squircle_mask(size: int, radius_ratio: float = 0.23) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    r = int(size * radius_ratio)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size - 1, size - 1), radius=r, fill=255)
    return mask


def _vertical_gradient(size: int, top, bottom) -> Image.Image:
    grad = Image.new("RGB", (1, size))
    for y in range(size):
        t = y / (size - 1)
        grad.putpixel((0, y), tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)))
    return grad.resize((size, size))


def _round_line(draw: ImageDraw.ImageDraw, p1, p2, width: int, fill) -> None:
    draw.line([p1, p2], fill=fill, width=width)
    r = width / 2
    for (x, y) in (p1, p2):
        draw.ellipse((x - r, y - r, x + r, y + r), fill=fill)


def make_app_icon(size: int = 1024) -> Image.Image:
    """橙色圆角方块 + 奶白色“桥拱”与声波：一座把声音送过去的桥。"""
    S = size
    base = _vertical_gradient(S, CLAY_TOP, CLAY_BOTTOM).convert("RGBA")
    # 轻微高光
    glow = Image.new("L", (S, S), 0)
    ImageDraw.Draw(glow).ellipse((-S * 0.25, -S * 0.65, S * 1.25, S * 0.45), fill=26)
    glow = glow.filter(ImageFilter.GaussianBlur(S * 0.06))
    white = Image.new("RGBA", (S, S), (255, 255, 255, 255))
    base = Image.composite(white, base, glow)

    art = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(art)

    deck_y = S * 0.700
    left, right = S * 0.215, S * 0.785
    # 桥拱（半椭圆环，用两个椭圆相减得到平滑边缘）
    arch_w = S * 0.062
    cx = S / 2
    rx = (right - left) / 2
    ry = S * 0.385
    ring = Image.new("L", (S, S), 0)
    rd = ImageDraw.Draw(ring)
    h = arch_w / 2
    rd.ellipse((cx - rx - h, deck_y - ry - h, cx + rx + h, deck_y + ry + h), fill=255)
    rd.ellipse((cx - rx + h, deck_y - ry + h, cx + rx - h, deck_y + ry - h), fill=0)
    rd.rectangle((0, deck_y, S, S), fill=0)
    for x in (cx - rx, cx + rx):
        rd.ellipse((x - h, deck_y - h, x + h, deck_y + h), fill=255)
    art.paste(Image.new("RGBA", (S, S), CREAM + (255,)), (0, 0), ring)

    # 声波竖条（像桥的吊索，又像音频波形）
    bar_w = int(S * 0.046)
    xs = [cx + k * S * 0.088 for k in (-2, -1, 0, 1, 2)]
    heights = [0.13, 0.215, 0.29, 0.20, 0.12]
    mid_y = deck_y - S * 0.155
    for x, h in zip(xs, heights):
        half = S * h / 2
        _round_line(d, (x, mid_y - half), (x, mid_y + half), bar_w, CREAM)

    # 桥面
    deck_w = int(S * 0.058)
    _round_line(d, (S * 0.165, deck_y + S * 0.075), (S * 0.835, deck_y + S * 0.075), deck_w, CREAM)

    out = Image.alpha_composite(base, art)
    out.putalpha(_squircle_mask(S))
    return out


# --------------------------------------------------------------------------- UI icons
GRID = 24


def _icon_canvas(scale: int):
    img = Image.new("RGBA", (GRID * scale, GRID * scale), (0, 0, 0, 0))
    return img, ImageDraw.Draw(img)


def _stroke_poly(d, pts, s, w, color, closed=False):
    P = [(x * s, y * s) for x, y in pts]
    if closed:
        P = P + [P[0]]
    d.line(P, fill=color, width=int(w * s), joint="curve")
    r = w * s / 2
    for x, y in P:
        d.ellipse((x - r, y - r, x + r, y + r), fill=color)


def _arc_pts(cx, cy, rx, ry, a0, a1, n=48):
    return [
        (cx + rx * math.cos(math.radians(a0 + (a1 - a0) * i / n)),
         cy + ry * math.sin(math.radians(a0 + (a1 - a0) * i / n)))
        for i in range(n + 1)
    ]


def draw_icon(name: str, color, out_px: int = 48) -> Image.Image:
    s = 16
    img, d = _icon_canvas(s)
    w = 2.0
    if name == "mic":
        cap = _arc_pts(12, 5, 3, 3, 180, 360) + _arc_pts(12, 12, 3, 3, 0, 180)
        _stroke_poly(d, cap, s, w, color, closed=True)
        _stroke_poly(d, [(19, 10), (19, 12)] + _arc_pts(12, 12, 7, 7, 0, 180) + [(5, 10)], s, w, color)
        _stroke_poly(d, [(12, 19), (12, 22)], s, w, color)
    elif name == "send":
        _stroke_poly(d, [(22, 2), (15, 22), (11, 13), (2, 9)], s, w, color, closed=True)
        _stroke_poly(d, [(22, 2), (11, 13)], s, w, color)
    elif name == "sliders":
        for a, b in [((21, 4), (14, 4)), ((10, 4), (3, 4)), ((21, 12), (12, 12)), ((8, 12), (3, 12)),
                     ((21, 20), (16, 20)), ((12, 20), (3, 20)), ((14, 2), (14, 6)), ((8, 10), (8, 14)),
                     ((16, 18), (16, 22))]:
            _stroke_poly(d, [a, b], s, w, color)
    elif name == "play":
        d.polygon([(7 * s, 4 * s), (20 * s, 12 * s), (7 * s, 20 * s)], fill=color)
        _stroke_poly(d, [(7, 4), (20, 12), (7, 20)], s, 2.4, color, closed=True)
    elif name == "stop":
        d.rounded_rectangle((6 * s, 6 * s, 18 * s, 18 * s), radius=2.5 * s, fill=color)
    elif name == "record":
        d.ellipse((5 * s, 5 * s, 19 * s, 19 * s), fill=color)
    elif name == "folder":
        _stroke_poly(d, [(3, 5.5), (9, 5.5), (11, 8), (21, 8), (21, 19), (3, 19)], s, w, color, closed=True)
    elif name == "plus":
        _stroke_poly(d, [(12, 5), (12, 19)], s, w, color)
        _stroke_poly(d, [(5, 12), (19, 12)], s, w, color)
    elif name == "refresh":
        _stroke_poly(d, _arc_pts(12, 12, 8, 8, -60, 250), s, w, color)
        _stroke_poly(d, [(20.5, 3.5), (16, 5.1), (19.6, 8.6)], s, w, color)
    elif name == "trash":
        _stroke_poly(d, [(3, 6), (21, 6)], s, w, color)
        _stroke_poly(d, [(5, 6), (6, 21), (18, 21), (19, 6)], s, w, color)
        _stroke_poly(d, [(9, 6), (9, 3), (15, 3), (15, 6)], s, w, color)
    elif name == "help":
        _stroke_poly(d, _arc_pts(12, 12, 10, 10, 0, 360, 72), s, w, color)
        _stroke_poly(d, _arc_pts(12, 9, 3, 3, 180, 360) + [(15, 9), (12, 12.5), (12, 14)], s, w, color)
        d.ellipse((10.8 * s, 16.4 * s, 13.2 * s, 18.8 * s), fill=color)
    else:
        raise ValueError(name)
    return img.resize((out_px, out_px), Image.LANCZOS)


ICON_NAMES = ["mic", "send", "sliders", "play", "stop", "record", "folder", "plus", "refresh", "trash", "help"]
VARIANTS = {
    "muted": (194, 192, 182, 255),   # 次要文字色
    "light": (250, 249, 245, 255),   # 主文字色
    "accent": (217, 119, 87, 255),   # 品牌橙
    "white": (255, 255, 255, 255),
}


def main() -> None:
    ICONS.mkdir(parents=True, exist_ok=True)
    big = make_app_icon(1024)
    big.resize((512, 512), Image.LANCZOS).save(ASSETS / "icon.png")
    big.resize((128, 128), Image.LANCZOS).save(ASSETS / "logo.png")
    sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
    big.resize((256, 256), Image.LANCZOS).save(ASSETS / "icon.ico", sizes=[(n, n) for n in sizes])
    for name in ICON_NAMES:
        for vname, color in VARIANTS.items():
            draw_icon(name, color).save(ICONS / f"{name}_{vname}.png")
    print("assets written to", ASSETS)


if __name__ == "__main__":
    main()
