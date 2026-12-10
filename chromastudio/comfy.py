"""ComfyUI HTTP / WebSocket 客户端（aiohttp）。"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from typing import Any, Awaitable, Iterable, Protocol

import aiohttp

from .errors import describe_prompt_error

log = logging.getLogger("chromastudio.comfy")


class ComfyUIError(Exception):
    """调用 ComfyUI 失败。message 为面向用户的中文说明，status 为建议返回给前端的 HTTP 状态码。"""

    def __init__(self, message: str, *, status: int = 502, code: str = "comfyui_error",
                 detail: Any = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code
        self.detail = detail


class ComfyUIUnavailable(ComfyUIError):
    def __init__(self, base_url: str, reason: str = ""):
        message = f"无法连接 ComfyUI（{base_url}）：请确认 ComfyUI 已启动。"
        super().__init__(message, status=503, code="comfyui_offline", detail=reason)


class EventHandler(Protocol):
    async def on_connected(self) -> None: ...
    async def on_disconnected(self) -> None: ...
    async def on_event(self, event_type: str, data: Any) -> None: ...
    async def on_binary(self, payload: bytes) -> None: ...


class ComfyClient:
    def __init__(self, base_url: str, *, client_id: str | None = None,
                 request_timeout: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self.client_id = client_id or uuid.uuid4().hex
        self.request_timeout = request_timeout
        self._session: aiohttp.ClientSession | None = None
        self._closed = False

    # ---- 生命周期 ---------------------------------------------------------
    async def start(self) -> None:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=None, connect=5, sock_read=None)
            )
        self._closed = False

    async def close(self) -> None:
        self._closed = True
        if self._session is not None and not self._session.closed:
            await self._session.close()

    @property
    def session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            raise RuntimeError("ComfyClient 尚未启动")
        return self._session

    @property
    def ws_url(self) -> str:
        if self.base_url.startswith("https://"):
            base = "wss://" + self.base_url[len("https://"):]
        elif self.base_url.startswith("http://"):
            base = "ws://" + self.base_url[len("http://"):]
        else:
            base = self.base_url
        return f"{base}/ws?clientId={self.client_id}"

    # ---- HTTP -------------------------------------------------------------
    async def _request(self, method: str, path: str, *, timeout: float | None = None,
                       expect: str = "json", **kwargs: Any) -> tuple[int, Any]:
        url = self.base_url + path
        client_timeout = aiohttp.ClientTimeout(total=timeout or self.request_timeout, connect=5)
        try:
            async with self.session.request(method, url, timeout=client_timeout, **kwargs) as resp:
                if expect == "bytes":
                    body: Any = await resp.read()
                else:
                    raw = await resp.text()
                    try:
                        body = json.loads(raw) if raw else None
                    except ValueError:
                        body = raw
                return resp.status, body
        except (aiohttp.ClientConnectionError, asyncio.TimeoutError, OSError) as exc:
            raise ComfyUIUnavailable(self.base_url, repr(exc)) from None

    async def system_stats(self) -> dict[str, Any]:
        status, body = await self._request("GET", "/system_stats", timeout=5)
        if status != 200:
            raise ComfyUIError(f"ComfyUI 状态接口返回 HTTP {status}", detail=body)
        return body if isinstance(body, dict) else {}

    async def is_alive(self) -> bool:
        try:
            await self.system_stats()
            return True
        except ComfyUIError:
            return False

    async def torch_vram_reserved(self) -> int | None:
        """PyTorch 当前在显卡上保留的显存（字节）；拿不到时返回 None。"""
        try:
            stats = await self.system_stats()
        except ComfyUIError:
            return None
        devices = stats.get("devices") if isinstance(stats, dict) else None
        if not isinstance(devices, list) or not devices or not isinstance(devices[0], dict):
            return None
        value = devices[0].get("torch_vram_total")
        return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) \
            else None

    async def free(self, *, unload_models: bool = True, free_memory: bool = True) -> None:
        """POST /free：卸载模型、清空缓存，把显存还给系统（本地 VLM 运行前必须调用）。"""
        payload = {"unload_models": unload_models, "free_memory": free_memory}
        status, body = await self._request("POST", "/free", json=payload, timeout=15)
        if status == 404:
            raise ComfyUIError(
                "当前 ComfyUI 版本过旧，不支持释放显存（/free），无法安全运行本地理解引擎："
                "请更新 ComfyUI，或在输入栏关闭「智能理解」后直接生成。",
                status=502, code="free_unsupported", detail=body)
        if status != 200:
            raise ComfyUIError(f"让 ComfyUI 释放显存失败（HTTP {status}）", detail=body)

    async def object_info(self, class_type: str) -> dict[str, Any] | None:
        """GET /object_info/{class}：节点不存在时返回 None。"""
        status, body = await self._request("GET", f"/object_info/{class_type}", timeout=20)
        if status != 200 or not isinstance(body, dict):
            return None
        info = body.get(class_type)
        return info if isinstance(info, dict) else None

    async def upload_image(self, data: bytes, filename: str,
                           content_type: str = "application/octet-stream") -> str:
        """POST /upload/image，返回可直接用于 LoadImage 的图片名（含子目录）。"""
        form = aiohttp.FormData()
        form.add_field("image", data, filename=filename, content_type=content_type)
        form.add_field("type", "input")
        form.add_field("overwrite", "true")
        status, body = await self._request("POST", "/upload/image", data=form, timeout=120)
        if status != 200 or not isinstance(body, dict) or not body.get("name"):
            raise ComfyUIError(f"参考图上传到 ComfyUI 失败（HTTP {status}）", detail=body)
        name = str(body["name"])
        subfolder = str(body.get("subfolder") or "").strip("/\\")
        return f"{subfolder}/{name}" if subfolder else name

    async def queue_prompt(self, graph: dict[str, Any], *, prompt_id: str | None = None,
                           extra_data: dict[str, Any] | None = None) -> str:
        payload: dict[str, Any] = {"prompt": graph, "client_id": self.client_id}
        if prompt_id:
            payload["prompt_id"] = prompt_id  # 新版 ComfyUI 支持自定义 prompt_id，旧版会忽略
        if extra_data:
            payload["extra_data"] = extra_data
        status, body = await self._request("POST", "/prompt", json=payload)
        if status == 200 and isinstance(body, dict) and body.get("prompt_id"):
            return str(body["prompt_id"])
        if status == 200:
            raise ComfyUIError("ComfyUI 未返回任务编号（prompt_id）", detail=body)
        raise ComfyUIError(describe_prompt_error(body, status), status=400 if status == 400 else 502,
                           code="prompt_rejected", detail=body)

    async def get_queue(self) -> tuple[set[str], set[str]]:
        """返回 (正在执行的 prompt_id 集合, 排队中的 prompt_id 集合)。"""
        status, body = await self._request("GET", "/queue", timeout=10)
        if status != 200 or not isinstance(body, dict):
            raise ComfyUIError(f"读取 ComfyUI 队列失败（HTTP {status}）", detail=body)

        def ids(items: Any) -> set[str]:
            result: set[str] = set()
            for item in items or []:
                if isinstance(item, (list, tuple)) and len(item) > 1:
                    result.add(str(item[1]))
            return result

        return ids(body.get("queue_running")), ids(body.get("queue_pending"))

    async def delete_queued(self, prompt_ids: Iterable[str]) -> None:
        status, body = await self._request("POST", "/queue", json={"delete": list(prompt_ids)})
        if status != 200:
            raise ComfyUIError(f"从 ComfyUI 队列移除任务失败（HTTP {status}）", detail=body)

    async def interrupt(self, prompt_id: str | None = None) -> None:
        payload = {"prompt_id": prompt_id} if prompt_id else {}
        status, body = await self._request("POST", "/interrupt", json=payload)
        if status != 200:
            raise ComfyUIError(f"停止 ComfyUI 任务失败（HTTP {status}）", detail=body)

    async def get_history(self, prompt_id: str) -> dict[str, Any] | None:
        status, body = await self._request("GET", f"/history/{prompt_id}", timeout=15)
        if status != 200:
            raise ComfyUIError(f"读取 ComfyUI 历史失败（HTTP {status}）", detail=body)
        if isinstance(body, dict):
            entry = body.get(prompt_id)
            if isinstance(entry, dict):
                return entry
        return None

    async def view(self, filename: str, subfolder: str = "", folder_type: str = "output") -> bytes:
        params = {"filename": filename, "subfolder": subfolder or "", "type": folder_type or "output"}
        status, body = await self._request("GET", "/view", params=params, timeout=120,
                                           expect="bytes")
        if status != 200 or not body:
            raise ComfyUIError(f"从 ComfyUI 获取图片失败（HTTP {status}）：{filename}")
        return body

    # ---- WebSocket ----------------------------------------------------------
    async def run_events(self, handler: EventHandler, *, retry_delay: float = 0.5,
                         max_retry_delay: float = 2.0) -> None:
        """常驻任务：连接 /ws 并把事件分发给 handler，断线后自动重连。"""
        delay = retry_delay
        while not self._closed:
            connected = False
            try:
                async with self.session.ws_connect(self.ws_url, heartbeat=20,
                                                   max_msg_size=0) as ws:
                    connected = True
                    delay = retry_delay
                    log.info("已连接 ComfyUI WebSocket：%s", self.base_url)
                    await handler.on_connected()
                    async for msg in ws:
                        if msg.type == aiohttp.WSMsgType.TEXT:
                            try:
                                message = json.loads(msg.data)
                            except ValueError:
                                continue
                            if isinstance(message, dict) and isinstance(message.get("type"), str):
                                await _safe(handler.on_event(message["type"], message.get("data")))
                        elif msg.type == aiohttp.WSMsgType.BINARY:
                            await _safe(handler.on_binary(msg.data))
                        elif msg.type in (aiohttp.WSMsgType.ERROR, aiohttp.WSMsgType.CLOSED):
                            break
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - 连接失败时安静重试
                log.debug("ComfyUI WebSocket 连接失败：%r", exc)
            finally:
                if connected:
                    log.info("ComfyUI WebSocket 已断开，稍后重连")
                    await _safe(handler.on_disconnected())
            if self._closed:
                break
            await asyncio.sleep(delay)
            delay = min(max_retry_delay, delay * 1.6)


async def _safe(awaitable: Awaitable[Any]) -> None:
    try:
        await awaitable
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001
        log.exception("处理 ComfyUI 事件时出错")
