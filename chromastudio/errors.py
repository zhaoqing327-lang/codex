"""把 ComfyUI 的错误响应翻译成面向用户的中文提示（仅依赖标准库）。"""

from __future__ import annotations

import re
from typing import Any

# 模型输入名 -> (config.json 中的字段, ComfyUI models 子目录)
MODEL_INPUTS: dict[str, tuple[str, str]] = {
    "unet_name": ("models.unet", "models/unet（或 models/diffusion_models）"),
    "clip_name": ("models.clip", "models/clip（或 models/text_encoders）"),
    "vae_name": ("models.vae", "models/vae"),
}

GGUF_NODES = {"UnetLoaderGGUF", "CLIPLoaderGGUF"}

_OOM_PATTERNS = (
    "out of memory",
    "outofmemory",
    "allocation on device",
    "cuda error: out of memory",
    "not enough memory",
    "defaultcpuallocator",
)


def _shorten(text: str, limit: int = 240) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _missing_node_message(class_type: str) -> str:
    if class_type in GGUF_NODES:
        return (
            f"ComfyUI 中找不到节点「{class_type}」：请确认已安装 ComfyUI-GGUF 插件，"
            "并在安装后重启 ComfyUI。"
        )
    return f"ComfyUI 中找不到节点「{class_type}」：请更新 ComfyUI 或安装对应插件后重启。"


def _describe_node_error(node_error: Any) -> str | None:
    if not isinstance(node_error, dict):
        return None
    class_type = node_error.get("class_type") or "未知节点"
    for err in node_error.get("errors") or []:
        if not isinstance(err, dict):
            continue
        extra = err.get("extra_info") or {}
        input_name = extra.get("input_name") or ""
        details = str(err.get("details") or "")
        if not input_name and ":" in details:
            input_name = details.split(":", 1)[0].strip()
        received = extra.get("received_value")
        if received is None:
            match = re.search(r":\s*'([^']*)'\s+not in", details)
            if match:
                received = match.group(1)
        err_type = err.get("type") or ""

        if input_name in MODEL_INPUTS and err_type in ("value_not_in_list", ""):
            field, folder = MODEL_INPUTS[input_name]
            return (
                f"找不到模型文件「{received or '?'}」：请确认文件位于 ComfyUI 的 {folder} 目录，"
                f"并检查 config.json 中的 {field}。"
            )
        if input_name == "image" and class_type == "LoadImage":
            return "ComfyUI 无法读取上传的参考图，请换一张图片再试。"
        if input_name == "type" and class_type == "CLIPLoaderGGUF":
            return (
                f"当前 ComfyUI-GGUF 不支持文本编码器类型「{received or '?'}」："
                "请更新 ComfyUI 与 ComfyUI-GGUF，或检查 config.json 中的 models.clip_type。"
            )
        if input_name in ("sampler_name", "scheduler"):
            return (
                f"ComfyUI 不支持 {input_name}「{received or '?'}」："
                f"请检查 config.json 中的 defaults.{input_name}。"
            )
        if input_name == "resolution_steps":
            return "当前 ComfyUI 版本过旧，不支持参考图缩放参数，请更新 ComfyUI 后重试。"
        message = err.get("message") or "参数无效"
        suffix = f"：{_shorten(details)}" if details else ""
        return f"ComfyUI 节点「{class_type}」参数错误（{message}）{suffix}"
    return None


def describe_prompt_error(body: Any, status: int | None = None) -> str:
    """把 POST /prompt 的失败响应（通常为 400）翻译成中文。"""
    if not isinstance(body, dict):
        if body:
            return f"ComfyUI 拒绝了生成任务（HTTP {status}）：{_shorten(body)}"
        return f"ComfyUI 拒绝了生成任务（HTTP {status}）。"

    error = body.get("error")
    error_dict = error if isinstance(error, dict) else {}
    message = str(error_dict.get("message") or (error if isinstance(error, str) else "") or "")
    extra = error_dict.get("extra_info") or {}
    err_type = error_dict.get("type") or ""

    # 缺少节点（新版：missing_node_type；旧版：Cannot execute because node X does not exist.）
    class_type = extra.get("class_type") if isinstance(extra, dict) else None
    if err_type == "missing_node_type" and class_type:
        return _missing_node_message(class_type)
    match = re.search(r"node (\S+) does not exist", message)
    if match:
        return _missing_node_message(match.group(1).rstrip("."))
    match = re.search(r"Node '([^']+)' not found", message)
    if match:
        return _missing_node_message(match.group(1))

    node_errors = body.get("node_errors")
    if isinstance(node_errors, dict):
        for node_error in node_errors.values():
            described = _describe_node_error(node_error)
            if described:
                return described

    details = error_dict.get("details") or ""
    if message or details:
        text = message + (f"：{details}" if details else "")
        return f"ComfyUI 拒绝了生成任务：{_shorten(text)}"
    return f"ComfyUI 拒绝了生成任务（HTTP {status}）。"


def is_out_of_memory(text: str) -> bool:
    lowered = str(text).lower()
    return any(pattern in lowered for pattern in _OOM_PATTERNS)


def describe_execution_error(data: Any) -> str:
    """把 WebSocket ``execution_error`` 事件（或 history 中的同名消息）翻译成中文。"""
    if not isinstance(data, dict):
        return "生成失败：ComfyUI 执行出错。"
    exc_type = str(data.get("exception_type") or "")
    exc_message = str(data.get("exception_message") or "")
    node_type = data.get("node_type") or ""
    if is_out_of_memory(exc_type) or is_out_of_memory(exc_message):
        return (
            "显存不足：请关闭其他占用显卡的程序后重试；"
            "如使用了参考图，可换一张分辨率更低的图片。"
        )
    if "gguf" in exc_message.lower() and "unsupported" in exc_message.lower():
        return f"模型文件格式不受当前 ComfyUI-GGUF 支持：{_shorten(exc_message)}"
    where = f"（{node_type}）" if node_type else ""
    reason = _shorten(exc_message) if exc_message else (exc_type or "未知错误")
    return f"生成失败{where}：{reason}"
