"""本地离线多模态理解引擎（llama.cpp ``llama-server``）：按需启动、改写提示词、用完即关。

显存铁律（6GB 显卡）：VLM 与 ComfyUI 绝不同时常驻显存。完整顺序由
:meth:`chromastudio.studio.Studio` 编排：

    ComfyUI POST /free（卸载模型、清空缓存）→ 拉起 llama-server（无黑框 + 作业对象兜底）
    → 等待 GET /health 返回 200 → POST /v1/chat/completions 改写
    → 立即关闭 llama-server 并等待进程彻底退出、端口释放 → 再提交 ComfyUI 生图

本模块只负责 VLM 自身：进程管理、请求拼装、输出清洗。全部本地运行，不访问任何外部网络。
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import aiohttp

from . import procutil
from .config import APP_ROOT, VLMConfig

log = logging.getLogger("chromastudio.vlm")

LOG_PATH = APP_ROOT / "logs" / "vlm.log"
MAX_PROMPT_CHARS = 1500
CHAT_TIMEOUT = 240.0


class VLMError(Exception):
    """理解引擎出错；message 为面向用户的中文说明。"""

    def __init__(self, message: str, *, code: str = "vlm_error"):
        super().__init__(message)
        self.message = message
        self.code = code


# ---- 提示词模板 ---------------------------------------------------------------------

_OUTPUT_RULES = (
    "- 40 to 120 words, one single paragraph.\n"
    "- Output ONLY the final English description. No preamble, no explanation, no reasoning, "
    "no quotation marks, no markdown, no lists, no Chinese characters."
)

SYSTEM_TXT2IMG = (
    "You are an expert prompt writer for Chroma1-HD, a text-to-image diffusion model that "
    "understands natural English descriptions.\n"
    "Rewrite the user's request (usually written in Chinese) as ONE vivid English description "
    "of the finished picture.\n"
    "Rules:\n"
    "- Be faithful: keep every subject, attribute, count, relationship and requested detail; "
    "never invent unrelated objects, people or text.\n"
    "- Use concrete visual language: subject and appearance, action, setting, composition and "
    "camera framing, lighting, color palette, mood, and the medium or art style if implied.\n"
    "- If the user names a style or medium, honour it; otherwise choose what suits the request.\n"
    + _OUTPUT_RULES
)

SYSTEM_EDIT = (
    "You are an expert prompt writer for Chroma1-HD, a diffusion model used here for "
    "image-to-image editing.\n"
    "You receive a reference image and an editing request from the user (usually in Chinese). "
    "Study the image, mentally apply the requested change, then describe the RESULTING picture "
    "in English as if it already exists.\n"
    "Rules:\n"
    "- Preserve everything the request does not change: the same subject identity, face, "
    "clothing, pose, composition, camera angle, background, lighting, colors and art style. "
    "Describe these concretely so they are kept.\n"
    "- Describe the change as part of the scene, never as an instruction. Never use editing "
    "words such as remove, delete, erase, change, replace, add, edit, turn into, make, modify.\n"
    "- If something should disappear, simply describe the scene without it.\n"
    + _OUTPUT_RULES
)

SYSTEM_DESCRIBE = (
    "You are an expert prompt writer for Chroma1-HD, a diffusion model used here to create a "
    "fresh variation of a reference image.\n"
    "Describe the image in English so that it can be recreated: subject and appearance, "
    "action, setting, composition and camera framing, lighting, color palette, mood and art "
    "style.\n"
    "Rules:\n"
    + _OUTPUT_RULES
)

INPAINT_NOTE = (
    "Only the area the user painted over will be regenerated; every other pixel stays exactly "
    "as it is. Describe the whole finished picture, giving the most detail to what now appears "
    "in the painted area so that it blends naturally with its surroundings."
)


@dataclass(frozen=True)
class RewriteRequest:
    """一次改写请求。mode：txt2img / img2img / inpaint。"""

    instruction: str
    mode: str = "txt2img"
    image_jpeg: bytes | None = None
    region: str | None = None  # 局部重绘的涂抹区域方位（英文短语）

    @property
    def has_image(self) -> bool:
        return bool(self.image_jpeg)


def build_messages(request: RewriteRequest) -> list[dict[str, Any]]:
    instruction = (request.instruction or "").strip()
    if not request.has_image:
        if not instruction:
            raise VLMError("没有需要理解的描述。", code="vlm_empty")
        return [
            {"role": "system", "content": SYSTEM_TXT2IMG},
            {"role": "user", "content": f"User request: {instruction}"},
        ]

    if request.mode == "inpaint":
        system = SYSTEM_EDIT + "\n- " + INPAINT_NOTE
        region = request.region or "part of the image"
        if instruction:
            text = (f"Editing request: {instruction}\n"
                    f"The user painted over {region}; only that area may change.")
        else:
            text = (f"The user painted over {region} without any instruction: the painted area "
                    "should be refilled so that it blends seamlessly with its surroundings. If it "
                    "covers a distracting object or person, describe the scene without it.")
    elif instruction:
        system = SYSTEM_EDIT
        text = f"Editing request: {instruction}"
    else:
        system = SYSTEM_DESCRIBE
        text = "Describe this image."

    image_url = "data:image/jpeg;base64," + base64.b64encode(request.image_jpeg or b"").decode()
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": image_url}},
            {"type": "text", "text": text},
        ]},
    ]


def build_payload(request: RewriteRequest) -> dict[str, Any]:
    return {
        "model": "local",
        "messages": build_messages(request),
        "temperature": 0.35,
        "top_p": 0.9,
        "top_k": 40,
        "repeat_penalty": 1.05,
        "max_tokens": 360,
        "stream": False,
        "chat_template_kwargs": {"enable_thinking": False},
    }


# ---- 输出清洗 -----------------------------------------------------------------------

_THINK_RE = re.compile(r"<think>.*?</think>", re.S | re.I)
_LABEL_RE = re.compile(
    r"^\s*(?:\*\*)?(?:final\s+|english\s+|image\s+|edited\s+|improved\s+|rewritten\s+)*"
    r"(?:prompt|description|caption|output|answer|result)(?:\*\*)?\s*[:：]\s*",
    re.I,
)
_PREAMBLE_RE = re.compile(r"^\s*(?:sure|okay|ok|here(?:'s| is| are))\b[^:：\n]*[:：]\s*", re.I)
_CJK_RE = re.compile(r"[　-〿㐀-䶿一-鿿＀-￯]")
_QUOTES = "\"'“”‘’「」『』`"


def clean_output(text: str) -> str:
    """把模型回复清洗成单段英文提示词；无法得到英文描述时抛出 :class:`VLMError`。"""
    raw = str(text or "")
    raw = _THINK_RE.sub(" ", raw)
    if "</think>" in raw.lower():  # 只有结束标签：丢弃之前的思考内容
        raw = raw[raw.lower().rfind("</think>") + len("</think>"):]
    raw = re.sub(r"<think>.*", " ", raw, flags=re.S | re.I)  # 未闭合的思考
    raw = re.sub(r"```[a-zA-Z]*", " ", raw).replace("```", " ")

    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    if lines and _PREAMBLE_RE.match(lines[0]) and len(lines) > 1 \
            and _PREAMBLE_RE.sub("", lines[0]).strip() == "":
        lines = lines[1:]
    text = " ".join(lines)
    for _ in range(3):
        before = text
        text = _PREAMBLE_RE.sub("", text)
        text = _LABEL_RE.sub("", text)
        text = text.strip().strip(_QUOTES).strip()
        text = re.sub(r"^[-*•#>\s]+", "", text)
        if text == before:
            break
    text = re.sub(r"\*\*|__", "", text)
    text = re.sub(r"\s+", " ", text).strip()

    if not text:
        raise VLMError("理解引擎没有给出画面描述，请换个说法再试。", code="vlm_empty")
    cjk = len(_CJK_RE.findall(text))
    if cjk > max(4, len(text) * 0.3):
        raise VLMError("理解引擎没有给出英文描述，请换个说法再试，或关闭「智能理解」。",
                       code="vlm_not_english")
    text = _CJK_RE.sub("", text)
    text = re.sub(r"\s+", " ", text).strip(" ,;")
    if len(text) > MAX_PROMPT_CHARS:
        cut = text[:MAX_PROMPT_CHARS]
        text = cut[: max(cut.rfind(". "), cut.rfind(", "), MAX_PROMPT_CHARS // 2) + 1].strip()
    return text


# ---- llama-server 进程 ----------------------------------------------------------------

StageCallback = Callable[[str], None]


class VLMServer:
    """按需拉起 / 关闭本地 ``llama-server``，只管理自己拉起的进程。"""

    def __init__(self, config: VLMConfig, *, log_path: Path | None = None):
        self.config = config
        self.log_path = log_path or LOG_PATH
        self.proc: subprocess.Popen[bytes] | None = None
        self.external = False  # 端口上已有别人启动的 llama-server（不由我们关闭）
        self._log_file = None
        self._job = None
        self._session: aiohttp.ClientSession | None = None
        self._lock = asyncio.Lock()
        self.health_interval = 0.25
        self.last_started_at: float | None = None
        self.last_stopped_at: float | None = None

    # ---- 状态 --------------------------------------------------------------
    @property
    def base_url(self) -> str:
        return self.config.url.rstrip("/")

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def availability(self) -> tuple[bool, str]:
        """(是否可用, 不可用原因)。只做配置与文件存在性检查，不启动进程。"""
        cfg = self.config
        if not cfg.enabled:
            return False, "已在 config.json 中关闭（vlm.enabled = false）。"
        missing = [name for name in ("server_bin", "model", "mmproj") if not getattr(cfg, name)]
        if missing:
            return False, "未配置 " + "、".join(f"vlm.{m}" for m in missing) + "。"
        for name in ("server_bin", "model", "mmproj"):
            path = Path(getattr(cfg, name))
            if not path.is_file():
                return False, f"找不到 vlm.{name} 指向的文件：{path}"
        return True, ""

    def build_command(self) -> list[str]:
        cfg = self.config
        return [
            cfg.server_bin,
            "-m", cfg.model,
            "--mmproj", cfg.mmproj,
            "--host", cfg.host,
            "--port", str(cfg.port),
            "-ngl", str(cfg.gpu_layers),
            "-c", str(cfg.ctx_size),
            *cfg.extra_args,
        ]

    def log_tail(self, lines: int = 12) -> str:
        try:
            data = self.log_path.read_bytes()[-8192:]
        except OSError:
            return ""
        return "\n".join(data.decode("utf-8", errors="replace").splitlines()[-lines:])

    # ---- HTTP --------------------------------------------------------------
    def _http(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            # trust_env=False：本机请求绝不走系统代理
            self._session = aiohttp.ClientSession(trust_env=False)
        return self._session

    async def _health(self) -> int | None:
        try:
            async with self._http().get(self.base_url + "/health",
                                        timeout=aiohttp.ClientTimeout(total=3, connect=1)) as r:
                await r.read()
                return r.status
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
            return None

    # ---- 启动 / 关闭 ----------------------------------------------------------
    def _spawn(self) -> None:
        command = self.build_command()
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            if self.log_path.is_file() and self.log_path.stat().st_size > 5 * 1024 * 1024:
                self.log_path.replace(self.log_path.with_suffix(".log.1"))
        except OSError:
            pass
        self._log_file = open(self.log_path, "ab")  # noqa: SIM115
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        self._log_file.write(f"\n===== {stamp} 启动理解引擎 =====\n".encode("utf-8"))
        self._log_file.write((subprocess.list2cmdline(command) + "\n").encode("utf-8"))
        self._log_file.flush()
        cwd = Path(command[0]).parent if Path(command[0]).parent.is_dir() else None
        try:
            self.proc = subprocess.Popen(
                command,
                cwd=str(cwd) if cwd else None,
                stdin=subprocess.DEVNULL,
                stdout=self._log_file,
                stderr=subprocess.STDOUT,
                **procutil.popen_background_kwargs(hidden=True),
            )
        except OSError as exc:
            self._close_log()
            raise VLMError(f"无法启动理解引擎：{exc}", code="vlm_spawn_failed") from None
        self._job = procutil.attach_kill_on_close(self.proc)

    async def start(self, *, timeout: float | None = None) -> None:
        """启动 llama-server 并等待 /health 返回 200。"""
        async with self._lock:
            if self.running:
                return
            ok, reason = self.availability()
            if not ok:
                raise VLMError("本地理解引擎不可用：" + reason, code="vlm_unavailable")
            status = await self._health()
            if status == 200:
                log.warning("端口 %s 上已有正在运行的理解引擎，直接使用（不会由 ChromaStudio 关闭）",
                            self.config.port)
                self.external = True
                return
            if status is not None or await asyncio.to_thread(
                    procutil.port_open, self.config.host, self.config.port):
                raise VLMError(f"理解引擎端口 {self.config.port} 已被其他程序占用，"
                               "请关闭占用程序或修改 config.json 中的 vlm.url。",
                               code="vlm_port_busy")
            self.external = False
            await asyncio.to_thread(self._spawn)
            self.last_started_at = time.monotonic()
            limit = timeout if timeout is not None else self.config.startup_timeout
            deadline = time.monotonic() + limit
            try:
                while True:
                    code = self.proc.poll() if self.proc else -1
                    if code is not None:
                        tail = self.log_tail(6)
                        raise VLMError(
                            f"理解引擎启动失败（退出码 {code}）。" + (f"日志末尾：{tail}" if tail else ""),
                            code="vlm_crashed")
                    if await self._health() == 200:
                        log.info("理解引擎已就绪（%.1f 秒）", time.monotonic() - self.last_started_at)
                        return
                    if time.monotonic() >= deadline:
                        raise VLMError(f"理解引擎在 {int(limit)} 秒内没有就绪，请检查 logs/vlm.log。",
                                       code="vlm_timeout")
                    await asyncio.sleep(self.health_interval)
            except BaseException:
                await self._stop_locked()
                raise

    async def stop(self) -> None:
        """关闭自己拉起的 llama-server，等待进程彻底退出、端口释放（显存随之归还）。"""
        async with self._lock:
            await self._stop_locked()

    async def _stop_locked(self) -> None:
        self.external = False
        proc = self.proc
        if proc is not None:
            await asyncio.to_thread(procutil.stop_process, proc, graceful=0.0, terminate_wait=10.0)
            await asyncio.to_thread(procutil.wait_port_closed, self.config.host,
                                    self.config.port, 5.0)
            self.proc = None
            self.last_stopped_at = time.monotonic()
            log.info("理解引擎已关闭，显存已归还")
        self._close_log()

    def kill_now(self) -> None:
        """同步强制结束（应用退出时的兜底）。"""
        if self.proc is not None and self.proc.poll() is None:
            procutil.stop_process(self.proc, graceful=0.0, terminate_wait=5.0)
        self._close_log()

    def _close_log(self) -> None:
        if self._log_file is not None:
            try:
                self._log_file.close()
            except OSError:
                pass
            self._log_file = None

    async def close(self) -> None:
        await self.stop()
        if self._session is not None and not self._session.closed:
            await self._session.close()

    # ---- 推理 ----------------------------------------------------------------
    async def chat(self, payload: dict[str, Any]) -> str:
        url = self.base_url + "/v1/chat/completions"
        try:
            async with self._http().post(
                url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                timeout=aiohttp.ClientTimeout(total=CHAT_TIMEOUT, connect=5),
            ) as resp:
                raw = await resp.text()
                status = resp.status
        except asyncio.TimeoutError:
            raise VLMError("理解引擎响应超时，请稍后再试。", code="vlm_timeout") from None
        except (aiohttp.ClientError, OSError) as exc:
            raise VLMError(f"与理解引擎的连接中断：{exc}", code="vlm_connection") from None
        try:
            body = json.loads(raw) if raw else None
        except ValueError:
            body = None
        if status != 200:
            message = ""
            if isinstance(body, dict):
                err = body.get("error")
                message = err.get("message", "") if isinstance(err, dict) else str(err or "")
            if "image" in message.lower() and ("support" in message.lower()
                                               or "mmproj" in message.lower()):
                raise VLMError("理解引擎无法读取图片：请确认 vlm.mmproj 配置正确。",
                               code="vlm_no_vision")
            raise VLMError(f"理解引擎出错（HTTP {status}）：{message or raw[:160]}",
                           code="vlm_http_error")
        try:
            content = body["choices"][0]["message"]["content"]  # type: ignore[index]
        except (KeyError, IndexError, TypeError):
            raise VLMError("理解引擎返回格式无法识别。", code="vlm_bad_response") from None
        if isinstance(content, list):  # 少数实现返回分段内容
            content = " ".join(str(part.get("text", "")) for part in content
                               if isinstance(part, dict))
        return str(content or "")

    async def rewrite(self, request: RewriteRequest) -> str:
        """调用 /v1/chat/completions，返回清洗后的英文提示词（引擎须已启动）。"""
        return clean_output(await self.chat(build_payload(request)))
