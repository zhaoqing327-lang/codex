"""最小化的假 ComfyUI 服务器：用于离线测试，也可在没有显卡时演示界面。

    python -m tests.fake_comfyui --port 8188 --delay 0.15 --full-size

实现了 ChromaStudio 用到的接口：/system_stats、/upload/image、/prompt、/queue、
/interrupt、/history/{id}、/view 与 /ws（推送 execution_start / executing / progress /
executed / execution_success / execution_error / execution_interrupted 事件）。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import struct
import uuid
import zlib
from typing import Any

from aiohttp import web

KNOWN_NODES = {
    "UnetLoaderGGUF", "CLIPLoaderGGUF", "VAELoader", "CLIPTextEncode", "EmptySD3LatentImage",
    "KSampler", "VAEDecode", "SaveImage", "LoadImage", "ImageScaleToTotalPixels", "VAEEncode",
}


def encode_png(width: int, height: int, pixel) -> bytes:
    """用标准库编码 RGB PNG；pixel(x, y) -> (r, g, b)。"""
    rows = bytearray()
    for y in range(height):
        rows.append(0)
        for x in range(width):
            rows.extend(pixel(x, y))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(bytes(rows), 6)) + chunk(b"IEND", b""))


def png_size(data: bytes) -> tuple[int, int]:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return struct.unpack(">II", data[16:24])
    return (1024, 1024)


def render_image(width: int, height: int, seed: int) -> bytes:
    """生成一张柔和的抽象渐变图（有 Pillow 时更快更好看）。"""
    palette = [(244, 114, 182), (167, 139, 250), (96, 165, 250), (52, 211, 153), (251, 191, 36)]
    rng = seed % 9973
    blobs = []
    for i in range(4):
        color = palette[(rng + i * 2) % len(palette)]
        cx = ((rng * (i + 3) * 37) % 100) / 100
        cy = ((rng * (i + 5) * 53) % 100) / 100
        blobs.append((cx, cy, color))
    try:
        from io import BytesIO

        from PIL import Image, ImageFilter

        small_w, small_h = max(8, width // 8), max(8, height // 8)
        img = Image.new("RGB", (small_w, small_h))
        px = img.load()
        for y in range(small_h):
            for x in range(small_w):
                px[x, y] = _mix(x / small_w, y / small_h, blobs)
        img = img.resize((width, height), Image.Resampling.BICUBIC).filter(ImageFilter.GaussianBlur(2))
        buf = BytesIO()
        img.save(buf, "PNG")
        return buf.getvalue()
    except ImportError:
        return encode_png(width, height, lambda x, y: _mix(x / width, y / height, blobs))


def _mix(u: float, v: float, blobs) -> tuple[int, int, int]:
    r = g = b = 0.0
    total = 0.0
    for cx, cy, (cr, cg, cb) in blobs:
        w = math.exp(-((u - cx) ** 2 + (v - cy) ** 2) * 6) + 0.02
        r += cr * w
        g += cg * w
        b += cb * w
        total += w
    shade = 0.35 + 0.65 * (1 - v * 0.5)
    return (int(r / total * shade), int(g / total * shade), int(b / total * shade))


class FakeComfyUI:
    def __init__(self, *, step_delay: float = 0.005, image_divisor: int = 16,
                 honor_prompt_id: bool = True, send_previews: bool = False):
        self.step_delay = step_delay
        self.image_divisor = image_divisor
        self.honor_prompt_id = honor_prompt_id
        self.send_previews = send_previews
        self.prompts: list[dict[str, Any]] = []
        self.uploads: dict[str, bytes] = {}
        self.images: dict[str, bytes] = {}
        self.history: dict[str, dict[str, Any]] = {}
        self.pending: list[str] = []
        self.running: str | None = None
        self.interrupt_calls: list[Any] = []
        self.deleted: list[str] = []
        self.sockets: dict[str, web.WebSocketResponse] = {}
        self.fail_prompt: tuple[int, Any] | None = None
        self.fail_execution: dict[str, Any] | None = None
        self.hold = False  # True：采样器一直等待，直到被 /interrupt
        self.forget = False  # True：/queue 返回空队列，模拟 ComfyUI 重启后任务丢失
        self._interrupt = asyncio.Event()
        self._work: asyncio.Queue[tuple[str, dict[str, Any], str]] = asyncio.Queue()
        self._counter = 0
        self._worker: asyncio.Task[None] | None = None

    # ---- app ----------------------------------------------------------
    def make_app(self) -> web.Application:
        app = web.Application(client_max_size=64 * 1024 * 1024)
        app.router.add_get("/system_stats", self.system_stats)
        app.router.add_post("/upload/image", self.upload_image)
        app.router.add_post("/prompt", self.post_prompt)
        app.router.add_get("/queue", self.get_queue)
        app.router.add_post("/queue", self.post_queue)
        app.router.add_post("/interrupt", self.post_interrupt)
        app.router.add_get("/history/{prompt_id}", self.get_history)
        app.router.add_get("/view", self.view)
        app.router.add_get("/ws", self.ws)
        app.on_startup.append(self._start)
        app.on_shutdown.append(self._close_sockets)
        app.on_cleanup.append(self._stop)
        return app

    async def _start(self, app: web.Application) -> None:
        self._worker = asyncio.create_task(self._run_worker())

    async def _stop(self, app: web.Application) -> None:
        if self._worker:
            self._worker.cancel()
            try:
                await self._worker
            except asyncio.CancelledError:
                pass

    async def _close_sockets(self, app: web.Application) -> None:
        for ws in list(self.sockets.values()):
            await ws.close()

    # ---- handlers -----------------------------------------------------
    async def system_stats(self, request: web.Request) -> web.Response:
        return web.json_response({"system": {"comfyui_version": "fake"}, "devices": []})

    async def upload_image(self, request: web.Request) -> web.Response:
        form = await request.post()
        field = form.get("image")
        if field is None or not hasattr(field, "file"):
            return web.json_response({"error": "no image"}, status=400)
        data = field.file.read()
        name = field.filename
        self.uploads[name] = data
        return web.json_response({"name": name, "subfolder": "", "type": "input"})

    async def post_prompt(self, request: web.Request) -> web.Response:
        body = await request.json()
        if self.fail_prompt:
            status, payload = self.fail_prompt
            return web.json_response(payload, status=status)
        graph = body.get("prompt") or {}
        for node_id, node in graph.items():
            class_type = node.get("class_type")
            if class_type not in KNOWN_NODES:
                return web.json_response({
                    "error": {"type": "missing_node_type",
                              "message": f"Node '{class_type}' not found. The custom node may not be installed.",
                              "details": f"Node ID '#{node_id}'",
                              "extra_info": {"node_id": node_id, "class_type": class_type}},
                    "node_errors": {}}, status=400)
            for value in node.get("inputs", {}).values():
                if isinstance(value, list) and len(value) == 2 and str(value[0]) not in graph:
                    return web.json_response({"error": {"type": "invalid_prompt",
                                                        "message": "bad link"},
                                              "node_errors": {}}, status=400)
        prompt_id = body.get("prompt_id") if self.honor_prompt_id and body.get("prompt_id") \
            else str(uuid.uuid4())
        client_id = body.get("client_id") or ""
        self.prompts.append({"prompt_id": prompt_id, "body": body})
        self._counter += 1
        self.pending.append(prompt_id)
        await self._work.put((prompt_id, graph, client_id))
        return web.json_response({"prompt_id": prompt_id, "number": self._counter, "node_errors": {}})

    async def get_queue(self, request: web.Request) -> web.Response:
        if self.forget:
            return web.json_response({"queue_running": [], "queue_pending": []})
        running = [[0, self.running, {}, {}, []]] if self.running else []
        pending = [[i + 1, pid, {}, {}, []] for i, pid in enumerate(self.pending)]
        return web.json_response({"queue_running": running, "queue_pending": pending})

    async def post_queue(self, request: web.Request) -> web.Response:
        body = await request.json()
        for pid in body.get("delete", []):
            if pid in self.pending:
                self.pending.remove(pid)
                self.deleted.append(pid)
        return web.json_response({})

    async def post_interrupt(self, request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except ValueError:
            body = {}
        self.interrupt_calls.append(body)
        target = body.get("prompt_id") if isinstance(body, dict) else None
        if self.running and (target is None or target == self.running):
            self._interrupt.set()
        return web.json_response({})

    async def get_history(self, request: web.Request) -> web.Response:
        pid = request.match_info["prompt_id"]
        entry = self.history.get(pid)
        return web.json_response({pid: entry} if entry else {})

    async def view(self, request: web.Request) -> web.Response:
        name = request.query.get("filename", "")
        if request.query.get("type", "output") != "output" or name not in self.images:
            return web.Response(status=404)
        return web.Response(body=self.images[name], content_type="image/png")

    async def ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=30)
        await ws.prepare(request)
        client_id = request.query.get("clientId") or uuid.uuid4().hex
        self.sockets[client_id] = ws
        await ws.send_json({"type": "status", "data": {"status": {"exec_info": {"queue_remaining": 0}}, "sid": client_id}})
        try:
            async for _ in ws:
                pass
        finally:
            if self.sockets.get(client_id) is ws:
                del self.sockets[client_id]
        return ws

    # ---- execution ----------------------------------------------------
    async def _send(self, client_id: str, event_type: str, data: dict[str, Any]) -> None:
        ws = self.sockets.get(client_id)
        if ws is not None and not ws.closed:
            try:
                await ws.send_str(json.dumps({"type": event_type, "data": data}))
            except ConnectionError:
                pass

    async def _run_worker(self) -> None:
        while True:
            prompt_id, graph, client_id = await self._work.get()
            if prompt_id not in self.pending:
                continue  # 已被 /queue delete 删除
            self.pending.remove(prompt_id)
            self.running = prompt_id
            self._interrupt.clear()
            try:
                await self._execute(prompt_id, graph, client_id)
            finally:
                self.running = None

    def _output_size(self, graph: dict[str, Any]) -> tuple[int, int]:
        for node in graph.values():
            if node["class_type"] == "EmptySD3LatentImage":
                return node["inputs"]["width"], node["inputs"]["height"]
        for node in graph.values():
            if node["class_type"] == "LoadImage":
                data = self.uploads.get(node["inputs"]["image"].split("/")[-1])
                if data:
                    w, h = png_size(data)
                    scale = math.sqrt(1024 * 1024 / max(1, w * h))
                    return max(16, round(w * scale / 16) * 16), max(16, round(h * scale / 16) * 16)
        return 1024, 1024

    def _finish(self, prompt_id: str, status_str: str, messages: list[Any],
                outputs: dict[str, Any] | None = None) -> None:
        if self.forget:
            return
        self.history[prompt_id] = {
            "prompt": [0, prompt_id, {}, {}, []],
            "outputs": outputs or {},
            "status": {"status_str": status_str, "completed": status_str == "success",
                       "messages": messages},
        }

    async def _execute(self, prompt_id: str, graph: dict[str, Any], client_id: str) -> None:
        base = {"prompt_id": prompt_id}
        await self._send(client_id, "execution_start", {**base, "timestamp": 0})
        await self._send(client_id, "execution_cached", {**base, "nodes": [], "timestamp": 0})
        order = sorted(graph, key=lambda k: int(k) if k.isdigit() else 999)
        outputs: dict[str, Any] = {}
        seed = 0
        for node_id in order:
            node = graph[node_id]
            class_type = node["class_type"]
            await self._send(client_id, "executing", {**base, "node": node_id, "display_node": node_id})
            await asyncio.sleep(self.step_delay)
            if self.fail_execution and self.fail_execution.get("node_type") == class_type:
                error = {**base, "node_id": node_id, **self.fail_execution}
                await self._send(client_id, "execution_error", error)
                self._finish(prompt_id, "error", [["execution_error", error]])
                await self._send(client_id, "executing", {**base, "node": None})
                return
            if class_type == "KSampler":
                seed = int(node["inputs"]["seed"])
                steps = int(node["inputs"]["steps"])
                step = 0
                while step < steps or self.hold:
                    if self._interrupt.is_set():
                        data = {**base, "node_id": node_id, "node_type": class_type, "executed": []}
                        await self._send(client_id, "execution_interrupted", data)
                        self._finish(prompt_id, "error", [["execution_interrupted", data]])
                        await self._send(client_id, "executing", {**base, "node": None})
                        return
                    if step < steps:
                        step += 1
                        await self._send(client_id, "progress",
                                         {**base, "value": step, "max": steps, "node": node_id})
                        if self.send_previews and client_id in self.sockets:
                            preview = encode_png(8, 8, lambda x, y: (step * 9 % 255, 90, 200))
                            payload = struct.pack(">II", 1, 2) + preview
                            await self.sockets[client_id].send_bytes(payload)
                    await asyncio.sleep(self.step_delay)
            if class_type == "SaveImage":
                width, height = self._output_size(graph)
                divisor = max(1, self.image_divisor)
                filename = f"{node['inputs']['filename_prefix']}_{len(self.images) + 1:05d}_.png"
                self.images[filename] = render_image(width // divisor, height // divisor, seed)
                output = {"images": [{"filename": filename, "subfolder": "", "type": "output"}]}
                outputs[node_id] = output
                await self._send(client_id, "executed",
                                 {**base, "node": node_id, "display_node": node_id, "output": output})
        await self._send(client_id, "execution_success", {**base, "timestamp": 0})
        self._finish(prompt_id, "success", [["execution_success", base]], outputs)
        await self._send(client_id, "executing", {**base, "node": None})


def main() -> None:
    parser = argparse.ArgumentParser(description="假 ComfyUI 服务器（演示 / 测试用）")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8188)
    parser.add_argument("--delay", type=float, default=0.15, help="每一步的耗时（秒）")
    parser.add_argument("--full-size", action="store_true", help="输出与真实画幅一致的图片尺寸")
    parser.add_argument("--previews", action="store_true", help="推送实时预览帧")
    args = parser.parse_args()
    fake = FakeComfyUI(step_delay=args.delay, image_divisor=1 if args.full_size else 4,
                       send_previews=args.previews)
    web.run_app(fake.make_app(), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
