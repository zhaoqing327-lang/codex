"""ComfyUI API Prompt JSON 拼装（仅依赖标准库）。

文生图：UnetLoaderGGUF / CLIPLoaderGGUF / VAELoader -> CLIPTextEncode(正/负)
        -> EmptySD3LatentImage -> KSampler(denoise=1.0) -> VAEDecode -> SaveImage
图生图：LoadImage -> ImageScaleToTotalPixels(lanczos, 1.0MP, 16) -> VAEEncode
        替代 EmptySD3LatentImage，KSampler.denoise 取前端滑块值。
局部重绘：在图生图基础上，遮罩 PNG（与参考图同尺寸）经同参数的
        ImageScaleToTotalPixels 缩放（尺寸算法相同 → 与原图像素 100% 对齐）
        -> ImageToMask -> SetLatentNoiseMask 限定重绘区域；
        解码后用 ImageCompositeMasked 以缩放后的原图为底、仅在遮罩内贴回新像素，
        保证未涂抹区域与（缩放后的）原图逐像素一致。

节点编号使用数字字符串，与 ComfyUI 网页端导出的 API 格式保持一致。
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Any, Protocol

FILENAME_PREFIX = "ChromaStudio"

# ---- 节点编号 -------------------------------------------------------------
UNET = "1"
CLIP = "2"
VAE = "3"
POSITIVE = "4"
NEGATIVE = "5"
EMPTY_LATENT = "6"
SAMPLER = "7"
DECODE = "8"
SAVE = "9"
LOAD_IMAGE = "10"
SCALE = "11"
ENCODE = "12"
MASK_LOAD = "13"
MASK_SCALE = "14"
MASK_CONVERT = "15"
NOISE_MASK = "16"
COMPOSITE = "17"

MODES = ("txt2img", "img2img", "inpaint")

# ---- 画幅预设（仅文生图生效） ----------------------------------------------


@dataclass(frozen=True)
class AspectPreset:
    key: str
    label: str
    width: int
    height: int

    def to_dict(self) -> dict[str, Any]:
        return {"key": self.key, "label": self.label, "width": self.width, "height": self.height}


ASPECT_PRESETS: dict[str, AspectPreset] = {
    "1:1": AspectPreset("1:1", "方图 1:1", 1024, 1024),
    "3:4": AspectPreset("3:4", "竖图 3:4", 896, 1152),
    "2:3": AspectPreset("2:3", "竖图 2:3", 832, 1216),
    "9:16": AspectPreset("9:16", "竖屏 9:16", 768, 1344),
    "4:3": AspectPreset("4:3", "横图 4:3", 1152, 896),
    "3:2": AspectPreset("3:2", "横图 3:2", 1216, 832),
    "16:9": AspectPreset("16:9", "宽屏 16:9", 1344, 768),
}
DEFAULT_ASPECT = "1:1"

# ---- 风格快捷胶囊（追加到最终英文提示词末尾） -----------------------------------


@dataclass(frozen=True)
class StylePreset:
    key: str
    label: str
    suffix: str
    swatch: str  # 前端色票

    def to_dict(self) -> dict[str, Any]:
        return {"key": self.key, "label": self.label, "swatch": self.swatch}


STYLE_PRESETS: dict[str, StylePreset] = {
    "none": StylePreset("none", "自由风格", "", "#d9d1c3"),
    "photo": StylePreset(
        "photo", "写实摄影",
        "photorealistic photograph, natural lighting, true-to-life textures, fine detail, "
        "50mm lens, shallow depth of field", "#8a7a66"),
    "cinematic": StylePreset(
        "cinematic", "电影质感",
        "cinematic film still, dramatic lighting, anamorphic lens, rich color grading, "
        "atmospheric depth, film grain", "#3e4a5c"),
    "anime": StylePreset(
        "anime", "动漫插画",
        "anime illustration, clean line art, vibrant cel shading, expressive characters, "
        "detailed background", "#d97a6c"),
    "watercolor": StylePreset(
        "watercolor", "水彩",
        "watercolor painting on textured cold-press paper, soft translucent washes, "
        "delicate bleeding edges, gentle pigment granulation", "#7fa7b5"),
    "oil": StylePreset(
        "oil", "油画",
        "oil painting on canvas, visible confident brushstrokes, rich impasto texture, "
        "classical composition, warm glazes", "#a8743a"),
    "ink": StylePreset(
        "ink", "国风水墨",
        "traditional Chinese ink wash painting, expressive sumi brushwork, xuan rice paper "
        "texture, generous negative space, subtle vermilion seal accents", "#2b2723"),
    "render3d": StylePreset(
        "render3d", "3D 渲染",
        "3D render, soft global illumination, physically based materials, studio lighting, "
        "high detail, octane render", "#9c8fb0"),
    "sketch": StylePreset(
        "sketch", "铅笔素描",
        "graphite pencil sketch on off-white drawing paper, fine cross-hatching, "
        "subtle smudged shading, hand-drawn lines", "#6f6a63"),
}
DEFAULT_STYLE = "none"

# ---- 「贴近原图 ↔ 自由发挥」滑块（映射到 KSampler.denoise） -------------------
DENOISE_MIN = 0.35
DENOISE_MAX = 0.90
DENOISE_DEFAULT = 0.65

# 局部重绘：Chroma 不是专用重绘模型，用 SetLatentNoiseMask 时需要更高的重绘强度才能替换内容
INPAINT_DENOISE_MIN = 0.50
INPAINT_DENOISE_MAX = 1.00
INPAINT_DENOISE_DEFAULT = 0.90

DENOISE_RANGES: dict[str, tuple[float, float, float]] = {
    "img2img": (DENOISE_MIN, DENOISE_MAX, DENOISE_DEFAULT),
    "inpaint": (INPAINT_DENOISE_MIN, INPAINT_DENOISE_MAX, INPAINT_DENOISE_DEFAULT),
}

# ---- 参考图缩放（保留以防 6GB 显存 OOM） -------------------------------------
SCALE_METHOD = "lanczos"
SCALE_MEGAPIXELS = 1.0
SCALE_RESOLUTION_STEPS = 16
# 遮罩缩放：与原图用同一节点、同一 megapixels / resolution_steps（输出尺寸只取决于输入尺寸与
# 这两个参数，因此必然与原图对齐）；插值改用 nearest-exact，未涂抹像素（0）缩放后仍严格为 0。
MASK_SCALE_METHOD = "nearest-exact"
MASK_CHANNEL = "red"

MAX_SEED = 2**53 - 1  # 前端 JS 可无损表示的最大整数


class _Models(Protocol):
    unet: str
    clip: str
    clip_type: str
    vae: str


class _Defaults(Protocol):
    steps: int
    cfg: float
    sampler_name: str
    scheduler: str
    negative_prompt: str


def get_aspect(key: str | None) -> AspectPreset:
    preset = ASPECT_PRESETS.get((key or DEFAULT_ASPECT).strip())
    if preset is None:
        raise ValueError(f"不支持的画幅：{key!r}")
    return preset


def get_style(key: str | None) -> StylePreset:
    preset = STYLE_PRESETS.get((key or DEFAULT_STYLE).strip())
    if preset is None:
        raise ValueError(f"不支持的风格：{key!r}")
    return preset


def compose_prompt(base: str, style: str | None = None) -> str:
    """最终正向提示词 = 画面描述 + 风格后缀。"""
    base = (base or "").strip()
    suffix = get_style(style).suffix
    if not suffix:
        return base
    if not base:
        return suffix
    return base.rstrip(" ,.;，。；") + ", " + suffix


def clamp_denoise(value: Any, mode: str = "img2img") -> float:
    """把滑块值解析并限制在对应模式的范围内；空值返回默认值。"""
    lo, hi, default = DENOISE_RANGES.get(mode, DENOISE_RANGES["img2img"])
    if value is None or (isinstance(value, str) and not value.strip()):
        return default
    if isinstance(value, bool):
        raise ValueError("denoise 必须是数字")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"denoise 必须是数字：{value!r}") from None
    if not math.isfinite(number):
        raise ValueError("denoise 必须是有限数字")
    return round(min(hi, max(lo, number)), 3)


def scaled_size(width: int, height: int, *, megapixels: float = SCALE_MEGAPIXELS,
                resolution_steps: int = SCALE_RESOLUTION_STEPS) -> tuple[int, int]:
    """与 ComfyUI ``ImageScaleToTotalPixels`` 相同的输出尺寸算法（用于校验 / 预估）。"""
    if width <= 0 or height <= 0:
        raise ValueError("图片尺寸无效")
    total = megapixels * 1024 * 1024
    scale_by = math.sqrt(total / (width * height))
    steps = max(1, int(resolution_steps))
    out_w = round(width * scale_by / steps) * steps
    out_h = round(height * scale_by / steps) * steps
    return max(steps, int(out_w)), max(steps, int(out_h))


def random_seed() -> int:
    return random.SystemRandom().randint(0, MAX_SEED)


def _loaders(models: _Models) -> dict[str, Any]:
    return {
        UNET: {
            "class_type": "UnetLoaderGGUF",
            "inputs": {"unet_name": models.unet},
        },
        CLIP: {
            "class_type": "CLIPLoaderGGUF",
            "inputs": {"clip_name": models.clip, "type": models.clip_type},
        },
        VAE: {
            "class_type": "VAELoader",
            "inputs": {"vae_name": models.vae},
        },
    }


def _text_encoders(prompt: str, negative: str) -> dict[str, Any]:
    return {
        POSITIVE: {
            "class_type": "CLIPTextEncode",
            "inputs": {"text": prompt, "clip": [CLIP, 0]},
        },
        NEGATIVE: {
            "class_type": "CLIPTextEncode",
            "inputs": {"text": negative, "clip": [CLIP, 0]},
        },
    }


def _sampler_and_output(
    *,
    latent: list[Any],
    defaults: _Defaults,
    seed: int,
    denoise: float,
    filename_prefix: str,
) -> dict[str, Any]:
    return {
        SAMPLER: {
            "class_type": "KSampler",
            "inputs": {
                "seed": int(seed),
                "steps": int(defaults.steps),
                "cfg": float(defaults.cfg),
                "sampler_name": defaults.sampler_name,
                "scheduler": defaults.scheduler,
                "denoise": float(denoise),
                "model": [UNET, 0],
                "positive": [POSITIVE, 0],
                "negative": [NEGATIVE, 0],
                "latent_image": latent,
            },
        },
        DECODE: {
            "class_type": "VAEDecode",
            "inputs": {"samples": [SAMPLER, 0], "vae": [VAE, 0]},
        },
        SAVE: {
            "class_type": "SaveImage",
            "inputs": {"filename_prefix": filename_prefix, "images": [DECODE, 0]},
        },
    }


def build_txt2img(
    prompt: str,
    *,
    models: _Models,
    defaults: _Defaults,
    width: int,
    height: int,
    seed: int | None = None,
    filename_prefix: str = FILENAME_PREFIX,
) -> dict[str, Any]:
    """文生图 Prompt JSON。"""
    graph: dict[str, Any] = {}
    graph.update(_loaders(models))
    graph.update(_text_encoders(prompt, defaults.negative_prompt))
    graph[EMPTY_LATENT] = {
        "class_type": "EmptySD3LatentImage",
        "inputs": {"width": int(width), "height": int(height), "batch_size": 1},
    }
    graph.update(
        _sampler_and_output(
            latent=[EMPTY_LATENT, 0],
            defaults=defaults,
            seed=random_seed() if seed is None else seed,
            denoise=1.0,
            filename_prefix=filename_prefix,
        )
    )
    return graph


def _reference_nodes(image_name: str) -> dict[str, Any]:
    return {
        LOAD_IMAGE: {
            "class_type": "LoadImage",
            "inputs": {"image": image_name},
        },
        SCALE: {
            "class_type": "ImageScaleToTotalPixels",
            "inputs": {
                "upscale_method": SCALE_METHOD,
                "megapixels": SCALE_MEGAPIXELS,
                "resolution_steps": SCALE_RESOLUTION_STEPS,
                "image": [LOAD_IMAGE, 0],
            },
        },
        ENCODE: {
            "class_type": "VAEEncode",
            "inputs": {"pixels": [SCALE, 0], "vae": [VAE, 0]},
        },
    }


def build_img2img(
    prompt: str,
    *,
    image_name: str,
    denoise: float,
    models: _Models,
    defaults: _Defaults,
    seed: int | None = None,
    filename_prefix: str = FILENAME_PREFIX,
) -> dict[str, Any]:
    """图生图 Prompt JSON（参考图已通过 /upload/image 上传，image_name 为返回的 name）。"""
    if not image_name:
        raise ValueError("图生图需要参考图文件名")
    graph: dict[str, Any] = {}
    graph.update(_loaders(models))
    graph.update(_text_encoders(prompt, defaults.negative_prompt))
    graph.update(_reference_nodes(image_name))
    graph.update(
        _sampler_and_output(
            latent=[ENCODE, 0],
            defaults=defaults,
            seed=random_seed() if seed is None else seed,
            denoise=clamp_denoise(denoise, "img2img"),
            filename_prefix=filename_prefix,
        )
    )
    return graph


def build_inpaint(
    prompt: str,
    *,
    image_name: str,
    mask_name: str,
    denoise: float,
    models: _Models,
    defaults: _Defaults,
    seed: int | None = None,
    filename_prefix: str = FILENAME_PREFIX,
) -> dict[str, Any]:
    """局部重绘 Prompt JSON。

    ``mask_name`` 为已上传的遮罩 PNG（白 = 重绘，黑 = 保留），像素尺寸必须与参考图（按 EXIF
    方向摆正后）完全一致——由 :mod:`chromastudio.imaging` 在上传前保证。
    """
    if not image_name or not mask_name:
        raise ValueError("局部重绘需要参考图与遮罩")
    graph: dict[str, Any] = {}
    graph.update(_loaders(models))
    graph.update(_text_encoders(prompt, defaults.negative_prompt))
    graph.update(_reference_nodes(image_name))
    graph[MASK_LOAD] = {
        "class_type": "LoadImage",
        "inputs": {"image": mask_name},
    }
    graph[MASK_SCALE] = {
        "class_type": "ImageScaleToTotalPixels",
        "inputs": {
            "upscale_method": MASK_SCALE_METHOD,
            "megapixels": SCALE_MEGAPIXELS,
            "resolution_steps": SCALE_RESOLUTION_STEPS,
            "image": [MASK_LOAD, 0],
        },
    }
    graph[MASK_CONVERT] = {
        "class_type": "ImageToMask",
        "inputs": {"image": [MASK_SCALE, 0], "channel": MASK_CHANNEL},
    }
    graph[NOISE_MASK] = {
        "class_type": "SetLatentNoiseMask",
        "inputs": {"samples": [ENCODE, 0], "mask": [MASK_CONVERT, 0]},
    }
    graph.update(
        _sampler_and_output(
            latent=[NOISE_MASK, 0],
            defaults=defaults,
            seed=random_seed() if seed is None else seed,
            denoise=clamp_denoise(denoise, "inpaint"),
            filename_prefix=filename_prefix,
        )
    )
    # 以缩放后的原图为底，只在遮罩内贴回新生成的像素：未涂抹区域逐像素保持原样
    graph[COMPOSITE] = {
        "class_type": "ImageCompositeMasked",
        "inputs": {
            "destination": [SCALE, 0],
            "source": [DECODE, 0],
            "x": 0,
            "y": 0,
            "resize_source": False,
            "mask": [MASK_CONVERT, 0],
        },
    }
    graph[SAVE]["inputs"]["images"] = [COMPOSITE, 0]
    return graph


# ---- 进度阶段映射 ------------------------------------------------------------


@dataclass(frozen=True)
class Stage:
    label: str
    start: float  # 进入该阶段时的总进度（百分比）
    end: float  # 该阶段可以“爬升”到的上限


STAGE_QUEUED = Stage("排队中", 2, 3)
STAGE_PREPARING = Stage("准备中", 3, 5)
STAGE_SAMPLING = Stage("正在绘制", 12, 94)
STAGE_FINISHING = Stage("即将完成", 99, 99.5)

_LOADING = Stage("准备画具", 4, 9)
_READ_REF = Stage("读取参考图", 9, 11)
_READ_MASK = Stage("读取涂抹区域", 9, 11)
_TEXT = Stage("构思画面", 9, 11)

NODE_STAGES: dict[str, Stage] = {
    UNET: _LOADING,
    CLIP: _LOADING,
    VAE: _LOADING,
    LOAD_IMAGE: _READ_REF,
    SCALE: _READ_REF,
    ENCODE: _READ_REF,
    MASK_LOAD: _READ_MASK,
    MASK_SCALE: _READ_MASK,
    MASK_CONVERT: _READ_MASK,
    NOISE_MASK: _READ_MASK,
    POSITIVE: _TEXT,
    NEGATIVE: _TEXT,
    EMPTY_LATENT: Stage("铺开画纸", 11, 12),
    SAMPLER: STAGE_SAMPLING,
    DECODE: Stage("显影中", 95, 96),
    COMPOSITE: Stage("与原图融合", 96, 97),
    SAVE: Stage("装裱中", 97, 99),
}

# 本地 VLM 改写阶段（占任务总进度的前 REWRITE_SHARE%）
REWRITE_SHARE = 14.0
STAGE_FREE_VRAM = Stage("腾出显卡资源", 1, 3)
STAGE_VLM_START = Stage("唤醒理解引擎", 3, 8)
STAGE_VLM_THINK = Stage("理解你的描述", 8, 12)
STAGE_VLM_THINK_IMAGE = Stage("理解画面与修改要求", 8, 12)
STAGE_VLM_STOP = Stage("归还显卡资源", 12, 14)
STAGE_WAIT_ENGINE = Stage("等待绘画引擎就绪", 0.5, 1)


def stage_for_node(node_id: Any) -> Stage | None:
    return NODE_STAGES.get(str(node_id)) if node_id is not None else None


def sampling_percent(value: Any, maximum: Any) -> float:
    """KSampler 第 value/maximum 步对应的总进度。"""
    try:
        v, m = float(value), float(maximum)
    except (TypeError, ValueError):
        return STAGE_SAMPLING.start
    if m <= 0 or not math.isfinite(v) or not math.isfinite(m):
        return STAGE_SAMPLING.start
    ratio = min(1.0, max(0.0, v / m))
    return STAGE_SAMPLING.start + (STAGE_SAMPLING.end - STAGE_SAMPLING.start) * ratio


def find_output_images(outputs: Any, prefer_node: str = SAVE) -> list[dict[str, Any]]:
    """从 /history 的 outputs 中挑出 SaveImage 产出的图片列表。"""
    if not isinstance(outputs, dict):
        return []
    ordered = [prefer_node] + [k for k in outputs if k != prefer_node]
    found: list[dict[str, Any]] = []
    for node_id in ordered:
        node_out = outputs.get(node_id)
        if not isinstance(node_out, dict):
            continue
        for image in node_out.get("images") or []:
            if isinstance(image, dict) and image.get("filename"):
                if image.get("type", "output") == "output":
                    found.append(image)
        if found:
            break
    return found
