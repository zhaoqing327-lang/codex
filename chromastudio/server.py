"""ChromaStudio 本地 Web 服务（aiohttp）：托管前端静态页 + REST API + SSE 实时进度。"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from pathlib import Path
from typing import Any, Awaitable, Callable

from aiohttp import web

from . import APP_NAME, __version__
from . import workflow as wf
from .comfy import ComfyUIError
from .config import APP_ROOT, AppConfig
from .studio import Studio, StudioError

log = logging.getLogger("chromastudio.server")

WEB_DIR = APP_ROOT / "web"
MAX_UPLOAD_BYTES = 30 * 1024 * 1024
MAX_PROMPT_CHARS = 4000
THUMB_MAX_SIDE = 480
SSE_PING_SECONDS = 15
CLIENT_HEADER = "X-ChromaStudio"
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1", "[::1]"}

STUDIO_KEY = web.AppKey("studio", Studio)
CONFIG_KEY = web.AppKey("config", AppConfig)


def _dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False)


def json_response(data: Any, status: int = 200) -> web.Response:
    return web.json_response(data, status=status, dumps=_dumps)


def error_response(status: int, code: str, message: str) -> web.Response:
    return json_response({"error": {"code": code, "message": message}}, status=status)


def _safe_name(name: str) -> bool:
    if not name or len(name) > 128 or name.startswith("."):
        return False
    return all(ch.isascii() and (ch.isalnum() or ch in "._-") for ch in name)


def _host_name(host: str) -> str:
    host = host.strip().lower()
    if host.startswith("["):
        return host[: host.find("]") + 1] if "]" in host else host
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


# ---- 中间件 ---------------------------------------------------------------------

Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]


@web.middleware
async def guard_middleware(request: web.Request, handler: Handler) -> web.StreamResponse:
    config = request.app[CONFIG_KEY]
    is_api = request.path.startswith("/api/")

    # 只监听回环地址时校验 Host，防止 DNS 重绑定攻击读取本地数据
    if config.app_host in LOOPBACK_HOSTS and _host_name(request.host) not in LOOPBACK_HOSTS:
        return error_response(403, "forbidden_host", "非法访问来源。")

    # 修改类请求必须带自定义头（浏览器跨站请求无法伪造，防 CSRF）
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get(CLIENT_HEADER) != "1":
        return error_response(403, "forbidden", "非法请求来源。")

    try:
        response = await handler(request)
    except StudioError as exc:
        return error_response(exc.status, exc.code, exc.message)
    except ComfyUIError as exc:
        return error_response(exc.status, exc.code, exc.message)
    except web.HTTPException as exc:
        if is_api and exc.status >= 400:
            messages = {404: "接口不存在。", 405: "不支持的请求方法。", 413: "上传的图片太大。"}
            return error_response(exc.status, "http_error", messages.get(exc.status, exc.reason))
        raise
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001
        log.exception("处理请求出错：%s %s", request.method, request.path)
        if is_api:
            return error_response(500, "internal_error", "服务内部错误，请查看启动窗口中的日志。")
        raise

    if not response.prepared and (request.path == "/" or request.path.startswith("/static/")):
        response.headers["Cache-Control"] = "no-cache"
    return response


# ---- 页面与静态资源 ---------------------------------------------------------------


async def index(request: web.Request) -> web.StreamResponse:
    return web.FileResponse(WEB_DIR / "index.html")


# ---- API ------------------------------------------------------------------------


def _meta() -> dict[str, Any]:
    return {
        "app": APP_NAME,
        "version": __version__,
        "aspects": [preset.to_dict() for preset in wf.ASPECT_PRESETS.values()],
        "default_aspect": wf.DEFAULT_ASPECT,
        "denoise": {"min": wf.DENOISE_MIN, "max": wf.DENOISE_MAX, "default": wf.DENOISE_DEFAULT},
        "max_upload_bytes": MAX_UPLOAD_BYTES,
        "max_prompt_chars": MAX_PROMPT_CHARS,
    }


async def api_status(request: web.Request) -> web.Response:
    studio = request.app[STUDIO_KEY]
    return json_response({**_meta(), **studio.status()})


async def _sse_send(resp: web.StreamResponse, event: str, data: Any) -> None:
    payload = _dumps(data)
    await resp.write(f"event: {event}\ndata: {payload}\n\n".encode("utf-8"))


async def api_events(request: web.Request) -> web.StreamResponse:
    studio = request.app[STUDIO_KEY]
    resp = web.StreamResponse(
        headers={
            "Content-Type": "text/event-stream; charset=utf-8",
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
        }
    )
    await resp.prepare(request)
    queue = studio.hub.subscribe()
    try:
        await resp.write(b"retry: 2000\n\n")
        await _sse_send(resp, "hello", {**_meta(), **studio.status()})
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), SSE_PING_SECONDS)
            except asyncio.TimeoutError:
                await resp.write(b": ping\n\n")
                continue
            if item is None:
                break
            await _sse_send(resp, *item)
    except (ConnectionResetError, ConnectionError, RuntimeError):
        pass  # 浏览器关闭或刷新
    finally:
        studio.hub.unsubscribe(queue)
    return resp


async def _read_part(part: Any, limit: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await part.read_chunk(256 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise StudioError("参考图太大（上限 30MB），请换一张图片。", status=413,
                              code="too_large")
        chunks.append(bytes(chunk))
    return b"".join(chunks)


async def api_generate(request: web.Request) -> web.Response:
    studio = request.app[STUDIO_KEY]
    if studio.busy:
        raise StudioError("正在生成中，请等待完成或先停止当前任务。", status=409, code="busy")
    if request.content_length and request.content_length > MAX_UPLOAD_BYTES + 1024 * 1024:
        raise StudioError("参考图太大（上限 30MB），请换一张图片。", status=413, code="too_large")

    fields: dict[str, str] = {}
    image: bytes | None = None
    if request.content_type.startswith("multipart/"):
        reader = await request.multipart()
        while True:
            part = await reader.next()
            if part is None:
                break
            name = getattr(part, "name", None)
            if name == "image":
                data = await _read_part(part, MAX_UPLOAD_BYTES)
                if data:
                    image = data
            elif name in ("prompt", "aspect", "denoise"):
                raw = await _read_part(part, 64 * 1024)
                fields[name] = raw.decode("utf-8", errors="replace")
            else:
                await part.release()
    elif request.content_type == "application/x-www-form-urlencoded":
        form = await request.post()
        fields = {k: str(form[k]) for k in ("prompt", "aspect", "denoise") if k in form}
    elif request.content_type == "application/json":
        try:
            body = await request.json()
        except ValueError:
            raise StudioError("请求格式错误。", code="bad_json") from None
        if not isinstance(body, dict):
            raise StudioError("请求格式错误。", code="bad_json")
        fields = {k: str(v) for k, v in body.items() if k in ("prompt", "aspect", "denoise")}
    else:
        raise StudioError("请求格式错误。", status=415, code="bad_content_type")

    prompt = fields.get("prompt", "").strip()
    if len(prompt) > MAX_PROMPT_CHARS:
        raise StudioError(f"描述太长了（上限 {MAX_PROMPT_CHARS} 字）。", code="prompt_too_long")

    job = await studio.submit(
        prompt=prompt,
        aspect=fields.get("aspect"),
        denoise=fields.get("denoise"),
        reference=image,
    )
    return json_response({"job": job}, status=202)


async def api_stop(request: web.Request) -> web.Response:
    studio = request.app[STUDIO_KEY]
    job = await studio.cancel()
    return json_response({"job": job})


def _int_param(request: web.Request, name: str, default: int | None, lo: int, hi: int) -> int | None:
    raw = request.query.get(name)
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except ValueError:
        raise StudioError(f"参数 {name} 无效。", code="bad_param") from None
    return max(lo, min(hi, value))


async def api_history(request: web.Request) -> web.Response:
    studio = request.app[STUDIO_KEY]
    limit = _int_param(request, "limit", 50, 1, 200) or 50
    before = _int_param(request, "before", None, 0, 2**62)
    return json_response(studio.list_history(limit=limit, before_id=before))


async def api_delete(request: web.Request) -> web.Response:
    studio = request.app[STUDIO_KEY]
    try:
        record_id = int(request.match_info["record_id"])
    except ValueError:
        raise StudioError("记录编号无效。", code="bad_param") from None
    if not await studio.delete_record(record_id):
        raise StudioError("记录不存在或已被删除。", status=404, code="not_found")
    return json_response({"ok": True, "id": record_id})


def _file_or_404(directory: Path, name: str) -> Path:
    if not _safe_name(name):
        raise StudioError("文件名无效。", status=404, code="not_found")
    path = directory / name
    if not path.is_file():
        raise StudioError("文件不存在。", status=404, code="not_found")
    return path


async def api_image(request: web.Request) -> web.StreamResponse:
    studio = request.app[STUDIO_KEY]
    name = request.match_info["name"]
    path = _file_or_404(studio.images_dir, name)
    resp = web.FileResponse(path, headers={"Cache-Control": "public, max-age=31536000, immutable"})
    if request.query.get("download"):
        resp.headers["Content-Disposition"] = f'attachment; filename="ChromaStudio-{name}"'
    return resp


def make_thumbnail(src: Path, dst: Path, max_side: int = THUMB_MAX_SIDE) -> bool:
    """用 Pillow 生成 WEBP 缩略图；Pillow 不可用或失败时返回 False（前端改用原图）。"""
    try:
        from PIL import Image
    except ImportError:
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


async def api_thumb(request: web.Request) -> web.StreamResponse:
    studio = request.app[STUDIO_KEY]
    name = request.match_info["name"]
    source = _file_or_404(studio.images_dir, name)
    thumb = studio.thumbs_dir / (Path(name).stem + ".webp")
    cache = {"Cache-Control": "public, max-age=31536000, immutable"}
    if thumb.is_file() or await asyncio.to_thread(make_thumbnail, source, thumb):
        return web.FileResponse(thumb, headers=cache)
    return web.FileResponse(source, headers=cache)


async def api_reference(request: web.Request) -> web.StreamResponse:
    studio = request.app[STUDIO_KEY]
    path = _file_or_404(studio.refs_dir, request.match_info["name"])
    return web.FileResponse(path, headers={"Cache-Control": "public, max-age=31536000, immutable"})


# ---- 应用工厂 -----------------------------------------------------------------------


async def _on_startup(app: web.Application) -> None:
    await app[STUDIO_KEY].start()


async def _on_shutdown(app: web.Application) -> None:
    app[STUDIO_KEY].hub.close()  # 让 SSE 连接尽快结束


async def _on_cleanup(app: web.Application) -> None:
    await app[STUDIO_KEY].close()


def create_app(config: AppConfig, *, studio: Studio | None = None) -> web.Application:
    app = web.Application(
        middlewares=[guard_middleware],
        client_max_size=MAX_UPLOAD_BYTES + 2 * 1024 * 1024,
    )
    app[CONFIG_KEY] = config
    app[STUDIO_KEY] = studio or Studio(config)
    app.on_startup.append(_on_startup)
    app.on_shutdown.append(_on_shutdown)
    app.on_cleanup.append(_on_cleanup)

    app.router.add_get("/", index)
    app.router.add_static("/static", WEB_DIR, follow_symlinks=False)
    app.router.add_get("/api/status", api_status)
    app.router.add_get("/api/events", api_events)
    app.router.add_post("/api/generate", api_generate)
    app.router.add_post("/api/stop", api_stop)
    app.router.add_get("/api/history", api_history)
    app.router.add_delete("/api/history/{record_id}", api_delete)
    app.router.add_get("/api/images/{name}", api_image)
    app.router.add_get("/api/thumbs/{name}", api_thumb)
    app.router.add_get("/api/refs/{name}", api_reference)
    return app


class PortInUse(Exception):
    def __init__(self, host: str, port: int):
        super().__init__(f"{host}:{port}")
        self.host = host
        self.port = port


async def serve(config: AppConfig, *,
                on_ready: Callable[[str], None] | None = None) -> None:
    """启动服务并一直运行，直到被取消（Ctrl+C）。"""
    app = create_app(config)
    runner = web.AppRunner(app, access_log=None, shutdown_timeout=3)
    await runner.setup()
    site = web.TCPSite(runner, config.app_host, config.app_port)
    try:
        await site.start()
    except OSError:
        await runner.cleanup()
        raise PortInUse(config.app_host, config.app_port) from None

    url = config.app_url
    log.info("ChromaStudio 已启动：%s", url)
    loop = asyncio.get_running_loop()
    if on_ready is not None:
        loop.run_in_executor(None, on_ready, url)
    try:
        await asyncio.Event().wait()
    finally:
        await runner.cleanup()
