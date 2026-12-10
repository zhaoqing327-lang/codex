"""图片处理工具：参考图规范化、遮罩对齐、VLM 输入缩放、缩略图（Pillow + 标准库）。

Pillow 随 ComfyUI 环境自带；缺失时文生图 / 普通改图仍可工作，局部重绘与 VLM 看图会给出中文提示。
"""

from __future__ import annotations

import io
import logging
import struct
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

log = logging.getLogger("chromastudio.imaging")

VLM_MAX_SIDE = 768
VLM_JPEG_QUALITY = 88
MASK_PAINT_THRESHOLD = 128  # 灰度 ≥ 此值视为“涂抹过”（软笔刷边缘的淡灰不计入是否涂抹）
KEEP_FORMATS = {"PNG", "JPEG", "WEBP"}


class ImagingError(Exception):
    """图片无法处理；message 为面向用户的中文说明。"""


_IMAGE_SIGNATURES: tuple[tuple[bytes, str, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", ".png", "image/png"),
    (b"\xff\xd8\xff", ".jpg", "image/jpeg"),
    (b"GIF87a", ".gif", "image/gif"),
    (b"GIF89a", ".gif", "image/gif"),
    (b"BM", ".bmp", "image/bmp"),
)


def sniff_image(data: bytes) -> tuple[str, str] | None:
    """根据文件头识别图片格式，返回 (扩展名, MIME)。"""
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp", "image/webp"
    for signature, ext, mime in _IMAGE_SIGNATURES:
        if data.startswith(signature):
            return ext, mime
    return None


def png_size(data: bytes) -> tuple[int, int] | None:
    if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR":
        width, height = struct.unpack(">II", data[16:24])
        return int(width), int(height)
    return None


def _pillow() -> Any:
    try:
        from PIL import Image
    except ImportError:
        return None
    return Image


def pillow_available() -> bool:
    return _pillow() is not None


def _require_pillow(feature: str) -> Any:
    Image = _pillow()
    if Image is None:
        raise ImagingError(f"{feature}需要 Pillow：请使用 ComfyUI 的 Python 运行 ChromaStudio。")
    return Image


def _open(data: bytes) -> Any:
    Image = _require_pillow("读取图片")
    try:
        im = Image.open(io.BytesIO(data))
        im.load()
        return im
    except Exception as exc:  # noqa: BLE001
        raise ImagingError("无法读取这张图片，请换一张 PNG / JPG / WEBP 图片。") from exc


def _oriented(im: Any) -> Any:
    from PIL import ImageOps

    try:
        return ImageOps.exif_transpose(im)
    except Exception:  # noqa: BLE001 - EXIF 损坏时按原方向处理
        return im


def _orientation(im: Any) -> int:
    try:
        return int(im.getexif().get(0x0112, 1) or 1)
    except Exception:  # noqa: BLE001
        return 1


@dataclass(frozen=True)
class PreparedImage:
    data: bytes
    ext: str
    mime: str
    width: int  # 按 EXIF 方向摆正后的尺寸（与 ComfyUI LoadImage 看到的一致）
    height: int


def prepare_reference(data: bytes) -> PreparedImage:
    """规范化参考图，保证 ComfyUI ``LoadImage``、遮罩与 VLM 看到的是同一方向、同一尺寸的图。

    * PNG / JPEG / WEBP 且无旋转 EXIF、非动图：原样保留字节；
    * 其他情况（BMP、GIF、动图、带旋转 EXIF）：摆正方向、取第一帧，转存为 PNG。
    """
    sniffed = sniff_image(data)
    if not sniffed:
        raise ImagingError("不支持的参考图格式，请使用 PNG / JPG / WEBP 图片。")
    ext, mime = sniffed
    Image = _pillow()
    if Image is None:  # 没有 Pillow：只能原样上传
        size = png_size(data) or (0, 0)
        return PreparedImage(data, ext, mime, size[0], size[1])

    im = _open(data)
    animated = bool(getattr(im, "is_animated", False))
    orientation = _orientation(im)
    if im.format in KEEP_FORMATS and orientation == 1 and not animated:
        return PreparedImage(data, ext, mime, int(im.width), int(im.height))

    if animated:
        im.seek(0)
    frame = _oriented(im)
    if frame.mode not in ("RGB", "RGBA"):
        frame = frame.convert("RGBA" if "A" in frame.getbands() or frame.mode == "P" else "RGB")
    out = io.BytesIO()
    frame.save(out, "PNG", optimize=False, compress_level=6)
    return PreparedImage(out.getvalue(), ".png", "image/png", int(frame.width), int(frame.height))


@dataclass(frozen=True)
class PreparedMask:
    data: bytes  # 单通道 PNG：白 = 重绘，黑 = 保留
    width: int
    height: int
    coverage: float  # 涂抹面积占比（0~1）
    bbox: tuple[int, int, int, int]  # 涂抹区域外接框 (left, top, right, bottom)
    resized: bool  # 是否为对齐参考图而缩放过


def prepare_mask(data: bytes, size: tuple[int, int]) -> PreparedMask:
    """把前端上传的遮罩转成与参考图（摆正后）**像素尺寸完全一致**的单通道 PNG。

    前端导出为黑底白笔；带透明通道时按“白色 × 不透明度”计算。尺寸不一致时用最近邻缩放到参考图尺寸，
    保证未涂抹像素（0）仍严格为 0。
    """
    Image = _require_pillow("局部重绘")
    width, height = size
    if width <= 0 or height <= 0:
        raise ImagingError("无法读取参考图尺寸，请换一张参考图。")
    if not sniff_image(data):
        raise ImagingError("涂抹区域数据无效，请重新涂抹。")
    im = _open(data)
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        rgba = im.convert("RGBA")
        black = Image.new("RGBA", rgba.size, (0, 0, 0, 255))
        mask = Image.alpha_composite(black, rgba).convert("L")
    else:
        mask = im.convert("L")
    resized = mask.size != (width, height)
    if resized:
        mask = mask.resize((width, height), Image.Resampling.NEAREST)

    painted = mask.point(lambda v: 255 if v >= MASK_PAINT_THRESHOLD else 0)
    bbox = painted.getbbox()
    if not bbox:
        raise ImagingError("还没有涂抹需要重绘的区域：请在图上涂抹后再生成。")
    histogram = painted.histogram()
    coverage = histogram[255] / float(width * height)

    out = io.BytesIO()
    mask.save(out, "PNG", optimize=False, compress_level=6)
    return PreparedMask(out.getvalue(), width, height, round(coverage, 4),
                        tuple(int(v) for v in bbox), resized)  # type: ignore[arg-type]


def image_size(data: bytes) -> tuple[int, int] | None:
    """按 EXIF 方向摆正后的尺寸。"""
    Image = _pillow()
    if Image is None:
        return png_size(data)
    try:
        im = Image.open(io.BytesIO(data))
        w, h = im.size
        if _orientation(im) in (5, 6, 7, 8):
            w, h = h, w
        return int(w), int(h)
    except Exception:  # noqa: BLE001
        return png_size(data)


def to_vlm_jpeg(data: bytes, *, max_side: int = VLM_MAX_SIDE,
                quality: int = VLM_JPEG_QUALITY) -> tuple[bytes, tuple[int, int]]:
    """把参考图摆正、缩放到最长边 ≤ max_side，转为 JPEG（透明区域铺白）。返回 (字节, 尺寸)。"""
    Image = _require_pillow("理解参考图")
    im = _oriented(_open(data))
    if getattr(im, "is_animated", False):
        im.seek(0)
    if im.mode in ("RGBA", "LA", "P"):
        rgba = im.convert("RGBA")
        white = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        im = Image.alpha_composite(white, rgba)
    im = im.convert("RGB")
    if max(im.size) > max_side:
        im.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    im.save(out, "JPEG", quality=quality, optimize=True)
    return out.getvalue(), (int(im.width), int(im.height))


def describe_region(bbox: tuple[int, int, int, int], size: tuple[int, int],
                    coverage: float) -> str:
    """把遮罩外接框描述成英文方位短语，告诉 VLM 修改发生在哪里（不往图上画标记，避免被描述进画面）。"""
    width, height = size
    left, top, right, bottom = bbox
    cx = (left + right) / 2 / max(1, width)
    cy = (top + bottom) / 2 / max(1, height)
    horizontal = "left" if cx < 1 / 3 else ("right" if cx > 2 / 3 else "center")
    vertical = "upper" if cy < 1 / 3 else ("lower" if cy > 2 / 3 else "middle")
    if horizontal == "center" and vertical == "middle":
        where = "the center"
    elif horizontal == "center":
        where = f"the {vertical} center"
    elif vertical == "middle":
        where = f"the middle {horizontal}"
    else:
        where = f"the {vertical} {horizontal}"
    percent = max(1, round(coverage * 100))
    span_w = (right - left) / max(1, width)
    span_h = (bottom - top) / max(1, height)
    if span_w > 0.8 and span_h > 0.8:
        where = "most of the picture"
    return f"{where} of the image (roughly {percent}% of the picture area)"


def make_thumbnail(src: Path, dst: Path, max_side: int = 480) -> bool:
    """用 Pillow 生成 WEBP 缩略图；Pillow 不可用或失败时返回 False（前端改用原图）。"""
    Image = _pillow()
    if Image is None:
        return False
    tmp = dst.with_name(f".{dst.stem}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        with Image.open(src) as im:
            im.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            if im.mode not in ("RGB", "RGBA"):
                im = im.convert("RGB")
            im.save(tmp, "WEBP", quality=82, method=4)
        tmp.replace(dst)
        return True
    except Exception:  # noqa: BLE001
        log.debug("生成缩略图失败：%s", src, exc_info=True)
        try:
            tmp.unlink()
        except OSError:
            pass
        return False
