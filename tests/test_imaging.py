"""图片处理：参考图规范化、遮罩与参考图像素对齐、VLM 输入缩放、方位描述。"""

from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from chromastudio import imaging
from chromastudio.imaging import (
    ImagingError,
    describe_region,
    image_size,
    make_thumbnail,
    prepare_mask,
    prepare_reference,
    sniff_image,
    to_vlm_jpeg,
)


def encode(im: Image.Image, fmt: str = "PNG", **kw) -> bytes:
    out = io.BytesIO()
    im.save(out, fmt, **kw)
    return out.getvalue()


def rotated_jpeg(width: int = 60, height: int = 40) -> bytes:
    """存储尺寸 60×40、EXIF 方向 6（需顺时针旋转 90°）→ 摆正后为 40×60。"""
    im = Image.new("RGB", (width, height), (200, 30, 30))
    exif = Image.Exif()
    exif[0x0112] = 6
    return encode(im, "JPEG", exif=exif.tobytes())


def mask_bytes(size, box=None, *, mode="L", value=255) -> bytes:
    im = Image.new(mode, size, 0 if mode == "L" else (0, 0, 0, 0))
    if box:
        fill = value if mode == "L" else (255, 255, 255, value)
        im.paste(fill, box)
    return encode(im)


class SniffTest(unittest.TestCase):
    def test_formats(self) -> None:
        self.assertEqual(sniff_image(encode(Image.new("RGB", (4, 4)))), (".png", "image/png"))
        self.assertEqual(sniff_image(encode(Image.new("RGB", (4, 4)), "JPEG"))[0], ".jpg")
        self.assertEqual(sniff_image(encode(Image.new("RGB", (4, 4)), "WEBP"))[0], ".webp")
        self.assertEqual(sniff_image(encode(Image.new("RGB", (4, 4)), "GIF"))[0], ".gif")
        self.assertIsNone(sniff_image(b"not an image"))


class ReferenceTest(unittest.TestCase):
    def test_png_is_kept_byte_for_byte(self) -> None:
        data = encode(Image.new("RGB", (64, 48), (1, 2, 3)))
        prepared = prepare_reference(data)
        self.assertEqual(prepared.data, data)
        self.assertEqual((prepared.width, prepared.height, prepared.ext), (64, 48, ".png"))

    def test_exif_rotation_is_applied(self) -> None:
        data = rotated_jpeg()
        self.assertEqual(image_size(data), (40, 60))
        prepared = prepare_reference(data)
        self.assertEqual((prepared.width, prepared.height), (40, 60))
        self.assertEqual(prepared.ext, ".png")  # 摆正后转存，ComfyUI 与遮罩看到同一方向
        self.assertEqual(Image.open(io.BytesIO(prepared.data)).size, (40, 60))

    def test_bmp_and_animated_gif_are_converted(self) -> None:
        bmp = prepare_reference(encode(Image.new("RGB", (10, 8)), "BMP"))
        self.assertEqual((bmp.ext, bmp.width, bmp.height), (".png", 10, 8))
        frames = [Image.new("P", (12, 9), i) for i in range(3)]
        gif = io.BytesIO()
        frames[0].save(gif, "GIF", save_all=True, append_images=frames[1:])
        prepared = prepare_reference(gif.getvalue())
        self.assertEqual((prepared.ext, prepared.width, prepared.height), (".png", 12, 9))

    def test_invalid(self) -> None:
        with self.assertRaises(ImagingError):
            prepare_reference(b"hello")
        with self.assertRaises(ImagingError):
            prepare_reference(b"\x89PNG\r\n\x1a\n" + b"broken")


class MaskTest(unittest.TestCase):
    def test_same_size_mask(self) -> None:
        mask = prepare_mask(mask_bytes((100, 80), (60, 0, 100, 20)), (100, 80))
        self.assertEqual((mask.width, mask.height), (100, 80))
        self.assertFalse(mask.resized)
        self.assertEqual(mask.bbox, (60, 0, 100, 20))
        self.assertAlmostEqual(mask.coverage, 40 * 20 / (100 * 80), places=4)
        out = Image.open(io.BytesIO(mask.data))
        self.assertEqual(out.mode, "L")
        self.assertEqual(out.size, (100, 80))

    def test_resized_mask_keeps_unpainted_pixels_zero(self) -> None:
        """前端遮罩为降采样尺寸时最近邻放大：未涂抹像素严格为 0，无插值灰边。"""
        small = mask_bytes((50, 40), (25, 10, 40, 30))
        mask = prepare_mask(small, (200, 160))
        self.assertTrue(mask.resized)
        out = Image.open(io.BytesIO(mask.data))
        self.assertEqual(out.size, (200, 160))
        levels = {value for value, n in enumerate(out.histogram()) if n}
        self.assertEqual(levels, {0, 255})
        self.assertEqual(mask.bbox, (100, 40, 160, 120))
        self.assertEqual(out.getpixel((99, 60)), 0)
        self.assertEqual(out.getpixel((100, 60)), 255)

    def test_rgba_mask_uses_alpha(self) -> None:
        data = mask_bytes((30, 30), (0, 0, 15, 30), mode="RGBA", value=255)
        mask = prepare_mask(data, (30, 30))
        out = Image.open(io.BytesIO(mask.data))
        self.assertEqual(out.getpixel((5, 5)), 255)
        self.assertEqual(out.getpixel((20, 5)), 0)  # 透明处视为未涂抹

    def test_soft_edge_below_threshold_does_not_count(self) -> None:
        with self.assertRaises(ImagingError):
            prepare_mask(mask_bytes((20, 20), (0, 0, 20, 20), value=100), (20, 20))
        with self.assertRaises(ImagingError):
            prepare_mask(mask_bytes((20, 20)), (20, 20))  # 完全没涂

    def test_matches_rotated_reference(self) -> None:
        ref = prepare_reference(rotated_jpeg())
        mask = prepare_mask(mask_bytes((40, 60), (0, 0, 20, 30)), (ref.width, ref.height))
        self.assertEqual((mask.width, mask.height), (40, 60))
        self.assertFalse(mask.resized)

    def test_invalid_mask(self) -> None:
        with self.assertRaises(ImagingError):
            prepare_mask(b"nope", (10, 10))
        with self.assertRaises(ImagingError):
            prepare_mask(mask_bytes((10, 10), (0, 0, 5, 5)), (0, 10))


class VlmJpegTest(unittest.TestCase):
    def test_downscales_to_768(self) -> None:
        data, size = to_vlm_jpeg(encode(Image.new("RGB", (3000, 1500), (10, 200, 30))))
        self.assertEqual(size, (768, 384))
        self.assertTrue(data.startswith(b"\xff\xd8"))
        self.assertEqual(Image.open(io.BytesIO(data)).size, (768, 384))

    def test_small_image_is_not_upscaled(self) -> None:
        _, size = to_vlm_jpeg(encode(Image.new("RGB", (300, 200))))
        self.assertEqual(size, (300, 200))

    def test_transparency_becomes_white_and_rotation_applies(self) -> None:
        data, size = to_vlm_jpeg(encode(Image.new("RGBA", (20, 20), (0, 0, 0, 0))))
        r, g, b = Image.open(io.BytesIO(data)).convert("RGB").getpixel((10, 10))
        self.assertGreater(min(r, g, b), 240)
        _, rotated = to_vlm_jpeg(rotated_jpeg())
        self.assertEqual(rotated, (40, 60))


class RegionTest(unittest.TestCase):
    def test_positions(self) -> None:
        size = (300, 300)
        self.assertTrue(describe_region((220, 0, 300, 60), size, 0.05).startswith(
            "the upper right"))
        self.assertTrue(describe_region((0, 250, 60, 300), size, 0.02).startswith(
            "the lower left"))
        self.assertTrue(describe_region((120, 120, 180, 180), size, 0.04).startswith(
            "the center"))
        self.assertTrue(describe_region((120, 0, 180, 40), size, 0.02).startswith(
            "the upper center"))
        self.assertTrue(describe_region((0, 120, 50, 180), size, 0.02).startswith(
            "the middle left"))
        self.assertTrue(describe_region((0, 0, 300, 300), size, 0.9).startswith(
            "most of the picture"))
        self.assertIn("roughly 1%", describe_region((0, 0, 1, 1), size, 0.0001))


class ThumbnailTest(unittest.TestCase):
    def test_thumbnail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "a.png"
            Image.new("RGB", (1200, 800)).save(src)
            dst = Path(tmp) / "a.webp"
            self.assertTrue(make_thumbnail(src, dst, 480))
            with Image.open(dst) as thumb:
                self.assertEqual(thumb.size, (480, 320))
            self.assertFalse(make_thumbnail(Path(tmp) / "missing.png", Path(tmp) / "m.webp"))
            self.assertEqual([p.name for p in Path(tmp).iterdir() if p.name.startswith(".")], [])


class WithoutPillowTest(unittest.TestCase):
    def test_reference_passthrough_and_clear_errors(self) -> None:
        data = encode(Image.new("RGB", (32, 16)))
        original = imaging._pillow
        imaging._pillow = lambda: None  # type: ignore[assignment]
        try:
            self.assertFalse(imaging.pillow_available())
            prepared = prepare_reference(data)
            self.assertEqual((prepared.data, prepared.width, prepared.height), (data, 32, 16))
            self.assertEqual(image_size(data), (32, 16))
            with self.assertRaises(ImagingError) as ctx:
                prepare_mask(data, (32, 16))
            self.assertIn("Pillow", str(ctx.exception))
            with self.assertRaises(ImagingError):
                to_vlm_jpeg(data)
        finally:
            imaging._pillow = original  # type: ignore[assignment]


if __name__ == "__main__":
    unittest.main()
