"""生成应用图标（需要 Pillow）：象牙纸底 + 墨色圆相笔触 + 朱砂印章。

    python tools/make_icon.py

输出：
  assets/chromastudio.ico   多尺寸 Windows 图标（16 ~ 256），供桌面快捷方式使用
  web/icon-256.png          应用窗口 / 任务栏图标（Edge 应用窗口读取页面图标）
"""

from __future__ import annotations

import math
import random
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
SIZE = 1024
PAPER = (243, 236, 223)
INK = (28, 24, 21)
VERMILION = (178, 62, 44)


def paper_tile(size: int, rng: random.Random) -> Image.Image:
    tile = Image.new("RGB", (size, size), PAPER)
    # 纸纤维：低分辨率噪点放大 + 细噪点
    coarse = Image.effect_noise((size // 8, size // 8), 22).resize((size, size), Image.BICUBIC)
    fine = Image.effect_noise((size, size), 14)
    grain = ImageChops.add(coarse, fine, scale=2.0).filter(ImageFilter.GaussianBlur(0.6))
    tint = Image.new("RGB", (size, size), (196, 178, 150))
    tile = Image.composite(tile, tint, grain.point(lambda v: 255 - max(0, (128 - v)) // 3))
    # 柔和暗角
    vignette = Image.new("L", (size, size), 0)
    draw = ImageDraw.Draw(vignette)
    for i in range(40):
        inset = int(i * size / 80)
        draw.ellipse((inset - size * 0.25, inset - size * 0.25,
                      size - inset + size * 0.25, size - inset + size * 0.25),
                     fill=int(255 * i / 40))
    vignette = vignette.filter(ImageFilter.GaussianBlur(size / 18))
    shade = Image.new("RGB", (size, size), (214, 200, 176))
    return Image.composite(tile, shade, vignette)


def enso(size: int, rng: random.Random) -> Image.Image:
    """墨色圆相：一笔画成，起笔饱满、收笔飞白。返回 L 通道（墨的浓度）。"""
    layer = Image.new("L", (size, size), 0)
    draw = ImageDraw.Draw(layer)
    cx, cy = size * 0.455, size * 0.455
    radius = size * 0.265
    width = size * 0.10
    start = math.radians(-58)
    sweep = math.radians(318)
    bristles = 26
    offsets = [(b / (bristles - 1) - 0.5) for b in range(bristles)]
    drop = [rng.random() for _ in range(bristles)]
    steps = 2600
    for i in range(steps):
        t = i / (steps - 1)
        angle = start + sweep * t
        wobble = 1 + 0.018 * math.sin(t * 9.0) + 0.01 * math.sin(t * 23.0)
        r = radius * wobble
        x, y = cx + r * math.cos(angle), cy + r * math.sin(angle)
        nx, ny = math.cos(angle), math.sin(angle)
        press = min(1.0, t * 9) * (1 - 0.78 * t ** 2.4)
        w = width * (0.35 + 0.65 * press)
        for k, off in enumerate(offsets):
            # 收笔处毛笔分叉：外侧鬃毛先断
            dry = max(0.0, (t - 0.66) / 0.34)
            if drop[k] < dry * (0.4 + 1.2 * abs(off)):
                continue
            jitter = rng.uniform(-0.012, 0.012)
            px, py = x + nx * (off + jitter) * w, y + ny * (off + jitter) * w
            dot = max(1.0, w / bristles * 2.1)
            ink = int(255 - 30 * t + rng.uniform(-14, 4))
            draw.ellipse((px - dot, py - dot, px + dot, py + dot), fill=max(0, min(255, ink)))
    # 墨色浓淡：低频噪点轻微调制
    tone = Image.effect_noise((size // 24, size // 24), 18).resize((size, size), Image.BICUBIC)
    tone = tone.filter(ImageFilter.GaussianBlur(size / 90)).point(
        lambda v: 236 + min(19, max(0, v - 118) // 2))
    return ImageChops.multiply(layer, tone).filter(ImageFilter.GaussianBlur(1.0))


def seal(size: int, rng: random.Random) -> tuple[Image.Image, tuple[int, int]]:
    """朱砂印章：略不规则的方印，内有阴刻边框与一点。"""
    s = int(size * 0.17)
    mask = Image.new("L", (s, s), 0)
    draw = ImageDraw.Draw(mask)
    draw.rounded_rectangle((0, 0, s - 1, s - 1), radius=int(s * 0.12), fill=255)
    inner = int(s * 0.16)
    line = max(2, int(s * 0.07))
    draw.rounded_rectangle((inner, inner, s - inner, s - inner), radius=int(s * 0.06),
                           outline=0, width=line)
    c = s // 2
    draw.ellipse((c - line * 1.3, c - line * 1.3, c + line * 1.3, c + line * 1.3), fill=0)
    # 印泥不匀的颗粒感
    speckle = Image.effect_noise((s, s), 60).point(lambda v: 0 if v < 40 else 255)
    mask = ImageChops.multiply(mask, speckle).filter(ImageFilter.GaussianBlur(0.8))
    return mask, (int(size * 0.705), int(size * 0.705))


def build(size: int = SIZE, seed: int = 7) -> Image.Image:
    rng = random.Random(seed)
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    radius = int(size * 0.22)
    margin = int(size * 0.04)
    shape = Image.new("L", (size, size), 0)
    ImageDraw.Draw(shape).rounded_rectangle((margin, margin, size - margin, size - margin),
                                            radius=radius, fill=255)
    # 投影
    shadow = shape.filter(ImageFilter.GaussianBlur(size * 0.02))
    canvas.paste((60, 45, 30, 90), (0, int(size * 0.012)), shadow)

    tile = paper_tile(size, rng)
    ink_layer = enso(size, rng)
    tile = Image.composite(Image.new("RGB", (size, size), INK), tile, ink_layer)
    seal_mask, (sx, sy) = seal(size, rng)
    red = Image.new("RGB", seal_mask.size, VERMILION)
    tile.paste(red, (sx, sy), seal_mask)
    canvas.paste(tile, (0, 0), shape)
    # 极细压痕边框
    ImageDraw.Draw(canvas).rounded_rectangle(
        (margin, margin, size - margin, size - margin), radius=radius,
        outline=(150, 128, 100, 150), width=max(2, size // 256))
    return canvas


def main() -> None:
    big = build()
    assets = ROOT / "assets"
    assets.mkdir(exist_ok=True)
    sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
    frames = [big.resize((n, n), Image.LANCZOS) for n in sizes]
    frames[-1].save(assets / "chromastudio.ico", format="ICO",
                    sizes=[(n, n) for n in sizes], append_images=frames[:-1])
    big.resize((256, 256), Image.LANCZOS).save(ROOT / "web" / "icon-256.png", optimize=True)
    big.resize((512, 512), Image.LANCZOS).save(assets / "chromastudio-512.png", optimize=True)
    print("icon written:", assets / "chromastudio.ico")


if __name__ == "__main__":
    main()
