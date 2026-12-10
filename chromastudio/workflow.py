"""ComfyUI API Prompt JSON 拼装（仅依赖标准库）。

文生图：UnetLoaderGGUF / CLIPLoaderGGUF / VAELoader -> CLIPTextEncode(正/负)
        -> EmptySD3LatentImage -> KSampler(denoise=1.0) -> VAEDecode -> SaveImage
图生图：LoadImage -> ImageScaleToTotalPixels(lanczos, 1.0MP, 16) -> VAEEncode
        替代 EmptySD3LatentImage，KSampler.denoise 取前端滑块值。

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
    "1:1": AspectPreset("1:1", "1:1", 1024, 1024),
    "2:3": AspectPreset("2:3", "竖图 2:3", 832, 1216),
    "3:2": AspectPreset("3:2", "横图 3:2", 1216, 832),
}
DEFAULT_ASPECT = "1:1"

# ---- 「贴近原图 ↔ 自由发挥」滑块（映射到 KSampler.denoise） -------------------
DENOISE_MIN = 0.35
DENOISE_MAX = 0.90
DENOISE_DEFAULT = 0.65

# ---- 参考图缩放（保留以防 6GB 显存 OOM） -------------------------------------
SCALE_METHOD = "lanczos"
SCALE_MEGAPIXELS = 1.0
SCALE_RESOLUTION_STEPS = 16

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


def clamp_denoise(value: Any) -> float:
    """把滑块值解析并限制在 [DENOISE_MIN, DENOISE_MAX]；空值返回默认值。"""
    if value is None or (isinstance(value, str) and not value.strip()):
        return DENOISE_DEFAULT
    if isinstance(value, bool):
        raise ValueError("denoise 必须是数字")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"denoise 必须是数字：{value!r}") from None
    if not math.isfinite(number):
        raise ValueError("denoise 必须是有限数字")
    return round(min(DENOISE_MAX, max(DENOISE_MIN, number)), 3)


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
    graph[LOAD_IMAGE] = {
        "class_type": "LoadImage",
        "inputs": {"image": image_name},
    }
    graph[SCALE] = {
        "class_type": "ImageScaleToTotalPixels",
        "inputs": {
            "upscale_method": SCALE_METHOD,
            "megapixels": SCALE_MEGAPIXELS,
            "resolution_steps": SCALE_RESOLUTION_STEPS,
            "image": [LOAD_IMAGE, 0],
        },
    }
    graph[ENCODE] = {
        "class_type": "VAEEncode",
        "inputs": {"pixels": [SCALE, 0], "vae": [VAE, 0]},
    }
    graph.update(
        _sampler_and_output(
            latent=[ENCODE, 0],
            defaults=defaults,
            seed=random_seed() if seed is None else seed,
            denoise=clamp_denoise(denoise),
            filename_prefix=filename_prefix,
        )
    )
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

NODE_STAGES: dict[str, Stage] = {
    UNET: Stage("加载模型", 4, 9),
    CLIP: Stage("加载模型", 4, 9),
    VAE: Stage("加载模型", 4, 9),
    LOAD_IMAGE: Stage("处理参考图", 9, 11),
    SCALE: Stage("处理参考图", 9, 11),
    ENCODE: Stage("处理参考图", 9, 11),
    POSITIVE: Stage("理解描述", 9, 11),
    NEGATIVE: Stage("理解描述", 9, 11),
    EMPTY_LATENT: Stage("准备画布", 11, 12),
    SAMPLER: STAGE_SAMPLING,
    DECODE: Stage("生成图像", 95, 97),
    SAVE: Stage("保存中", 97, 99),
}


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
