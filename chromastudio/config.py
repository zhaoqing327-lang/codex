"""配置加载与校验（仅依赖标准库，启动器在没有 aiohttp 时也能使用）。

查找顺序：
1. 显式传入的路径；
2. 环境变量 ``CHROMASTUDIO_CONFIG``；
3. 应用根目录下的 ``config.json``；
4. 都不存在时使用内置默认值（与 ``config.example.json`` 一致）。
"""

from __future__ import annotations

import copy
import json
import math
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit

APP_ROOT = Path(__file__).resolve().parent.parent
CONFIG_FILENAME = "config.json"
EXAMPLE_FILENAME = "config.example.json"
CONFIG_ENV = "CHROMASTUDIO_CONFIG"

DEFAULT_CONFIG: dict[str, Any] = {
    "comfyui_url": "http://127.0.0.1:8188",
    "comfyui_dir": "",
    "comfyui_python": "",
    "comfyui_extra_args": [],
    "app_host": "127.0.0.1",
    "app_port": 7860,
    "models": {
        "unet": "Chroma1-HD-Q5_K_M.gguf",
        "clip": "t5-v1_1-xxl-encoder-Q5_K_M.gguf",
        "clip_type": "chroma",
        "vae": "ae.safetensors",
    },
    "defaults": {
        "steps": 28,
        "cfg": 3.5,
        "sampler_name": "euler",
        "scheduler": "beta",
        "negative_prompt": (
            "low quality, ugly, unfinished, out of focus, deformed, disfigure, blurry, smudged, "
            "restricted palette, flat colors, bad anatomy, extra limbs, poorly drawn hands, "
            "worst quality, watermark, text"
        ),
    },
    # 本地离线多模态模型（llama.cpp llama-server），用于把中文描述 / 修图指令改写成英文画面描述。
    # 按需启动、用完即关，绝不与 ComfyUI 同时占用显存。
    "vlm": {
        "enabled": True,
        "url": "http://127.0.0.1:8189",
        "server_bin": "",
        "model": "",
        "mmproj": "",
        "gpu_layers": 99,
        "ctx_size": 4096,
        "extra_args": [],
        "startup_timeout": 180,
    },
}


class ConfigError(Exception):
    """配置文件缺失字段、类型错误或 JSON 语法错误。message 为面向用户的中文说明。"""


@dataclass(frozen=True)
class ModelConfig:
    unet: str
    clip: str
    clip_type: str
    vae: str


@dataclass(frozen=True)
class SamplerDefaults:
    steps: int
    cfg: float
    sampler_name: str
    scheduler: str
    negative_prompt: str


@dataclass(frozen=True)
class VLMConfig:
    enabled: bool
    url: str
    server_bin: str
    model: str
    mmproj: str
    gpu_layers: int
    ctx_size: int
    extra_args: tuple[str, ...] = ()
    startup_timeout: float = 180.0

    @property
    def configured(self) -> bool:
        """已启用且三个路径都已填写（文件是否存在在运行时检查，给出更具体的提示）。"""
        return bool(self.enabled and self.server_bin and self.model and self.mmproj)

    @property
    def host(self) -> str:
        return urlsplit(self.url).hostname or "127.0.0.1"

    @property
    def port(self) -> int:
        parts = urlsplit(self.url)
        if parts.port:
            return parts.port
        return 443 if parts.scheme == "https" else 80


DEFAULT_VLM = VLMConfig(enabled=False, url="http://127.0.0.1:8189", server_bin="", model="",
                        mmproj="", gpu_layers=99, ctx_size=4096)


@dataclass(frozen=True)
class AppConfig:
    comfyui_url: str
    comfyui_dir: str
    comfyui_python: str
    comfyui_extra_args: tuple[str, ...]
    app_host: str
    app_port: int
    models: ModelConfig
    defaults: SamplerDefaults
    data_dir: Path
    source: Path | None = None
    vlm: VLMConfig = DEFAULT_VLM

    @property
    def app_url(self) -> str:
        """浏览器访问地址（监听 0.0.0.0 / :: 时改用回环地址打开）。"""
        host = self.app_host
        if host in ("0.0.0.0", "", "::"):
            host = "127.0.0.1"
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        return f"http://{host}:{self.app_port}"

    @property
    def comfyui_host(self) -> str:
        return urlsplit(self.comfyui_url).hostname or "127.0.0.1"

    @property
    def comfyui_port(self) -> int:
        parts = urlsplit(self.comfyui_url)
        if parts.port:
            return parts.port
        return 443 if parts.scheme == "https" else 80


def _deep_merge(base: dict[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, Mapping) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def _expand_path(value: str) -> str:
    value = value.strip()
    if not value:
        return ""
    return os.path.expandvars(os.path.expanduser(value))


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def parse_config(
    raw: Mapping[str, Any],
    *,
    data_dir: Path | None = None,
    source: Path | None = None,
) -> AppConfig:
    """把（已与默认值合并的）字典校验并转换为 :class:`AppConfig`。"""
    if not isinstance(raw, Mapping):
        raise ConfigError("配置文件的最外层必须是一个 JSON 对象（{ ... }）。")

    merged = _deep_merge(DEFAULT_CONFIG, raw)
    errors: list[str] = []

    def text(path: str, value: Any, *, allow_empty: bool = False) -> str:
        if not isinstance(value, str):
            errors.append(f"{path} 应为字符串，当前为 {json.dumps(value, ensure_ascii=False)}")
            return ""
        if not allow_empty and not value.strip():
            errors.append(f"{path} 不能为空")
        return value.strip()

    def check_url(name: str, value: str, example: str) -> None:
        if not value:
            return
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            errors.append(f"{name} 应形如 {example}，当前为 {value!r}")
        else:
            try:
                parts.port  # noqa: B018 - 触发端口格式校验
            except ValueError:
                errors.append(f"{name} 的端口无效：{value!r}")

    def check_escapes(name: str, value: str) -> None:
        if any(ch in value for ch in "\n\r\t\b\f"):
            errors.append(
                f"{name} 中含有被 JSON 转义的字符（如 \\n、\\t）："
                '请把路径中的 \\ 写成 \\\\，或改用正斜杠，例如 "C:/AI/ComfyUI"'
            )

    def integer(path: str, value: Any, lo: int, hi: int, fallback: int) -> int:
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        if isinstance(value, str) and value.strip().isdigit():
            value = int(value.strip())
        if not isinstance(value, int) or isinstance(value, bool) or not lo <= value <= hi:
            errors.append(f"{path} 应为 {lo}~{hi} 之间的整数，当前为 {value!r}")
            return fallback
        return value

    def str_list(path: str, value: Any, example: str) -> tuple[str, ...]:
        if isinstance(value, list) and all(isinstance(x, str) for x in value):
            return tuple(value)
        errors.append(f"{path} 应为字符串数组，例如 {example}")
        return ()

    url = text("comfyui_url", merged["comfyui_url"]).rstrip("/")
    check_url("comfyui_url", url, "http://127.0.0.1:8188")

    comfyui_dir = _expand_path(text("comfyui_dir", merged["comfyui_dir"], allow_empty=True))
    comfyui_python = _expand_path(
        text("comfyui_python", merged["comfyui_python"], allow_empty=True)
    )
    for name, value in (("comfyui_dir", comfyui_dir), ("comfyui_python", comfyui_python)):
        check_escapes(name, value)

    extra_args = str_list("comfyui_extra_args", merged.get("comfyui_extra_args", []),
                          '["--lowvram"]')

    host = text("app_host", merged["app_host"])
    port = merged["app_port"]
    if isinstance(port, str) and port.strip().isdigit():
        port = int(port.strip())
    if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
        errors.append(f"app_port 应为 1~65535 之间的整数，当前为 {port!r}")
        port = 7860

    models_raw = merged.get("models")
    if not isinstance(models_raw, Mapping):
        errors.append("models 应为对象")
        models_raw = DEFAULT_CONFIG["models"]
    models = ModelConfig(
        unet=text("models.unet", models_raw.get("unet")),
        clip=text("models.clip", models_raw.get("clip")),
        clip_type=text("models.clip_type", models_raw.get("clip_type")),
        vae=text("models.vae", models_raw.get("vae")),
    )

    defaults_raw = merged.get("defaults")
    if not isinstance(defaults_raw, Mapping):
        errors.append("defaults 应为对象")
        defaults_raw = DEFAULT_CONFIG["defaults"]

    steps = defaults_raw.get("steps")
    if isinstance(steps, float) and steps.is_integer():
        steps = int(steps)
    if not isinstance(steps, int) or isinstance(steps, bool) or not 1 <= steps <= 150:
        errors.append(f"defaults.steps 应为 1~150 之间的整数，当前为 {steps!r}")
        steps = DEFAULT_CONFIG["defaults"]["steps"]

    cfg = defaults_raw.get("cfg")
    if not _is_number(cfg) or not math.isfinite(cfg) or not 0 <= cfg <= 30:
        errors.append(f"defaults.cfg 应为 0~30 之间的数字，当前为 {cfg!r}")
        cfg = DEFAULT_CONFIG["defaults"]["cfg"]

    defaults = SamplerDefaults(
        steps=steps,
        cfg=float(cfg),
        sampler_name=text("defaults.sampler_name", defaults_raw.get("sampler_name")),
        scheduler=text("defaults.scheduler", defaults_raw.get("scheduler")),
        negative_prompt=text(
            "defaults.negative_prompt", defaults_raw.get("negative_prompt"), allow_empty=True
        ),
    )

    vlm_raw = merged.get("vlm")
    if not isinstance(vlm_raw, Mapping):
        errors.append("vlm 应为对象")
        vlm_raw = DEFAULT_CONFIG["vlm"]
    enabled = vlm_raw.get("enabled", True)
    if not isinstance(enabled, bool):
        errors.append(f"vlm.enabled 应为 true 或 false，当前为 {enabled!r}")
        enabled = False
    vlm_url = text("vlm.url", vlm_raw.get("url")).rstrip("/")
    check_url("vlm.url", vlm_url, "http://127.0.0.1:8189")
    vlm_paths: dict[str, str] = {}
    for key in ("server_bin", "model", "mmproj"):
        value = _expand_path(text(f"vlm.{key}", vlm_raw.get(key, ""), allow_empty=True))
        check_escapes(f"vlm.{key}", value)
        vlm_paths[key] = value
    timeout = vlm_raw.get("startup_timeout", 180)
    if not _is_number(timeout) or not math.isfinite(timeout) or not 5 <= timeout <= 1800:
        errors.append(f"vlm.startup_timeout 应为 5~1800 之间的秒数，当前为 {timeout!r}")
        timeout = 180
    vlm = VLMConfig(
        enabled=enabled,
        url=vlm_url,
        server_bin=vlm_paths["server_bin"],
        model=vlm_paths["model"],
        mmproj=vlm_paths["mmproj"],
        gpu_layers=integer("vlm.gpu_layers", vlm_raw.get("gpu_layers", 99), 0, 999, 99),
        ctx_size=integer("vlm.ctx_size", vlm_raw.get("ctx_size", 4096), 512, 262144, 4096),
        extra_args=str_list("vlm.extra_args", vlm_raw.get("extra_args", []),
                            '["--flash-attn", "on"]'),
        startup_timeout=float(timeout),
    )

    if errors:
        where = f"（{source}）" if source else ""
        raise ConfigError("配置有误" + where + "：\n  - " + "\n  - ".join(errors))

    return AppConfig(
        comfyui_url=url,
        comfyui_dir=comfyui_dir,
        comfyui_python=comfyui_python,
        comfyui_extra_args=extra_args,
        app_host=host,
        app_port=port,
        models=models,
        defaults=defaults,
        data_dir=Path(data_dir) if data_dir else APP_ROOT / "data",
        source=source,
        vlm=vlm,
    )


def read_config_file(path: Path) -> dict[str, Any]:
    """读取 JSON 配置文件，把常见错误翻译成中文提示。"""
    try:
        text = Path(path).read_text(encoding="utf-8-sig")  # 兼容记事本保存的 BOM
    except FileNotFoundError:
        raise ConfigError(f"找不到配置文件：{path}") from None
    except UnicodeDecodeError:
        raise ConfigError(f"配置文件不是 UTF-8 编码：{path}（请用 UTF-8 重新保存）") from None
    except OSError as exc:
        raise ConfigError(f"无法读取配置文件 {path}：{exc}") from None

    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        hint = ""
        lowered = exc.msg.lower()
        if "escape" in lowered:
            hint = (
                "\n  提示：JSON 中的 Windows 路径需写成双反斜杠，"
                '例如 "D:\\\\ComfyUI"，或改用正斜杠 "D:/ComfyUI"。'
            )
        elif "trailing comma" in lowered or "property name" in lowered:
            hint = "\n  提示：JSON 不允许在最后一项后面多写逗号，也不支持注释。"
        raise ConfigError(
            f"配置文件 JSON 格式错误（第 {exc.lineno} 行，第 {exc.colno} 列）：{exc.msg}{hint}"
        ) from None

    if not isinstance(data, dict):
        raise ConfigError("配置文件的最外层必须是一个 JSON 对象（{ ... }）。")
    return data


def resolve_config_path(path: str | os.PathLike[str] | None = None) -> Path | None:
    """返回将要加载的配置文件路径；没有任何配置文件时返回 None（使用内置默认值）。"""
    if path:
        return Path(path)
    env = os.environ.get(CONFIG_ENV)
    if env:
        return Path(env)
    candidate = APP_ROOT / CONFIG_FILENAME
    return candidate if candidate.exists() else None


def load_config(
    path: str | os.PathLike[str] | None = None,
    *,
    data_dir: Path | None = None,
) -> AppConfig:
    """加载配置。显式给出的路径或环境变量指向的文件不存在时报错。"""
    source = resolve_config_path(path)
    raw: dict[str, Any] = read_config_file(source) if source else {}
    return parse_config(raw, data_dir=data_dir, source=source)
