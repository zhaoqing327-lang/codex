"""端到端接口测试：ChromaStudio 服务 + 假 ComfyUI（+ 假 VLM），需要 aiohttp。"""

from __future__ import annotations

import asyncio
import dataclasses
import io
import json
import re
import socket
import tempfile
import unittest
from pathlib import Path
from typing import Any, Callable
from unittest import mock

try:
    import aiohttp
    from aiohttp.test_utils import TestClient, TestServer
except ImportError:  # pragma: no cover - 没有 aiohttp 时跳过
    aiohttp = None  # type: ignore[assignment]

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None  # type: ignore[assignment]

from chromastudio import imaging
from chromastudio import workflow as wf
from chromastudio.config import DEFAULT_CONFIG, parse_config

if aiohttp is not None:
    from chromastudio.lifecycle import Lifecycle
    from chromastudio.server import STUDIO_KEY, create_app
    from chromastudio.studio import MAX_QUEUE, Studio
    from chromastudio.vlm import VLMError
    from tests.fake_comfyui import FakeComfyUI, comfy_scaled_size, encode_png, loaded_size

HEADERS = {"X-ChromaStudio": "1"}
REPLY = "A narrow stone alley glistening after rain, a lone figure with an oil-paper umbrella"


def tiny_png(width: int = 48, height: int = 32) -> bytes:
    return encode_png(width, height, lambda x, y: (x * 5 % 255, y * 7 % 255, 120))


def mask_png(width: int, height: int, box: tuple[int, int, int, int]) -> bytes:
    """黑底白块遮罩（与前端导出格式一致）。"""
    x0, y0, x1, y1 = box
    return encode_png(width, height,
                      lambda x, y: (255, 255, 255) if x0 <= x < x1 and y0 <= y < y1 else (0, 0, 0))


def rotated_jpeg(width: int, height: int) -> bytes:
    """存储为 width×height、EXIF 方向 6（需顺时针转 90°）的 JPEG：摆正后为 height×width。"""
    im = Image.new("RGB", (width, height), (90, 120, 160))
    exif = Image.Exif()
    exif[0x0112] = 6
    out = io.BytesIO()
    im.save(out, "JPEG", exif=exif.tobytes(), quality=90)
    return out.getvalue()


def png_dims(data: bytes) -> tuple[int, int]:
    import struct
    return struct.unpack(">II", data[16:24])


def dead_url() -> str:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{s.getsockname()[1]}"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FakeVLM:
    """模拟本地理解引擎；在假 ComfyUI 的时间线上记录启动 / 对话 / 退出，用于校验显存铁律。"""

    def __init__(self, timeline: list[tuple[str, float]], *, available: bool = True,
                 reply: str = REPLY, fail: Exception | None = None, chat_delay: float = 0.0):
        self.timeline = timeline
        self.available = available
        self.reply = reply
        self.fail = fail
        self.chat_delay = chat_delay
        self.requests: list[Any] = []
        self.running = False
        self.starts = 0
        self.stop_calls = 0

    def _mark(self, name: str) -> None:
        self.timeline.append((name, asyncio.get_running_loop().time()))

    def availability(self) -> tuple[bool, str]:
        return (True, "") if self.available else (False, "未配置 vlm.server_bin。")

    async def start(self) -> None:
        self.starts += 1
        self._mark("vlm_start")
        await asyncio.sleep(0.01)
        self.running = True
        self._mark("vlm_ready")

    async def rewrite(self, request: Any) -> str:
        assert self.running, "必须先启动理解引擎"
        self.requests.append(request)
        self._mark("vlm_chat")
        if self.chat_delay:
            await asyncio.sleep(self.chat_delay)
        if self.fail is not None:
            raise self.fail
        return self.reply

    async def stop(self) -> None:
        self.stop_calls += 1
        if self.running:
            await asyncio.sleep(0.01)  # 模拟等待进程彻底退出
            self.running = False
            self._mark("vlm_stopped")

    async def close(self) -> None:
        await self.stop()

    def kill_now(self) -> None:
        self.running = False


class StubEngine:
    def __init__(self, state: str = "starting", message: str = ""):
        self.state = state
        self.message = message
        self.on_change = None
        self.restarts = 0

    def snapshot(self) -> dict[str, Any]:
        return {"state": self.state, "message": self.message, "log_tail": "", "managed": True,
                "elapsed": 1.0, "ready_after": None, "can_restart": True}

    def start_background(self) -> None:
        pass

    async def restart(self) -> dict[str, Any]:
        self.restarts += 1
        self.state = "starting"
        return self.snapshot()

    async def stop(self) -> None:
        pass


@unittest.skipIf(aiohttp is None, "需要 aiohttp（ComfyUI 虚拟环境自带）")
class ServerTestCase(unittest.IsolatedAsyncioTestCase):
    comfy_reachable = True
    vlm_available: bool | None = None  # None：不配置 VLM（真实 VLMServer，不可用）
    engine_state: str | None = None
    lifecycle: Any = None

    def make_vlm(self) -> Any:
        if self.vlm_available is None:
            return None
        return FakeVLM(self.fake.timeline, available=self.vlm_available)

    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.fake = FakeComfyUI(step_delay=0.002)
        self.comfy_port = free_port()
        self.comfy_server = TestServer(self.fake.make_app(), port=self.comfy_port)
        if self.comfy_reachable:
            await self.comfy_server.start_server()
        comfy_url = f"http://127.0.0.1:{self.comfy_port}"
        self.config = parse_config({"comfyui_url": comfy_url}, data_dir=Path(self.tmp.name))
        self.vlm = self.make_vlm()
        self.engine = StubEngine(self.engine_state) if self.engine_state else None
        studio = Studio(self.config, vlm=self.vlm, engine=self.engine)
        self.app = create_app(self.config, studio=studio, engine=self.engine,
                              lifecycle=self.make_lifecycle())
        self.studio = self.app[STUDIO_KEY]
        self.studio.poll_interval_online = 0.2
        self.studio.poll_interval_offline = 0.1
        self.studio.offline_grace = 1.0
        self.studio.cancel_grace = 2.0
        self.studio.preview_interval = 0.0
        self.studio.vram_settle_min = 0.0
        self.studio.vram_settle_timeout = 0.3
        self.events: asyncio.Queue[tuple[str, Any] | None] = self.studio.hub.subscribe()
        self.seen: list[tuple[str, Any]] = []
        self.client = TestClient(TestServer(self.app))
        await self.client.start_server()
        if self.comfy_reachable:
            await self.wait_for(lambda: self.studio.online)

    def make_lifecycle(self) -> Any:
        return None

    async def asyncTearDown(self) -> None:
        self.fake.hold = False
        self.fake._interrupt.set()
        await self.client.close()
        await self.comfy_server.close()
        self.tmp.cleanup()

    # ---- helpers ------------------------------------------------------
    async def wait_for(self, predicate: Callable[[], bool], timeout: float = 5.0) -> None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while not predicate():
            if loop.time() > deadline:
                self.fail("等待超时")
            await asyncio.sleep(0.01)

    async def next_event(self, *names: str, timeout: float = 8.0,
                         where: Callable[[Any], bool] | None = None) -> tuple[str, Any]:
        """读取事件直到出现指定类型（且满足 where），返回 (类型, 数据)；途中的事件记录在 self.seen。"""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                self.fail(f"没有等到事件 {names}，已收到 {[e for e, _ in self.seen]}")
            try:
                item = await asyncio.wait_for(self.events.get(), remaining)
            except asyncio.TimeoutError:
                continue
            assert item is not None
            self.seen.append(item)
            if item[0] in names and (where is None or where(item[1])):
                return item

    async def task_end(self, task_id: str, timeout: float = 10.0) -> dict[str, Any]:
        for name, data in self.seen:  # 可能已在等待其他事件时收到
            if name == "task_end" and data["task_id"] == task_id:
                return data
        _, data = await self.next_event("task_end", timeout=timeout,
                                        where=lambda d: d["task_id"] == task_id)
        return data

    async def generate(self, prompt: str = "a cat", aspect: str | None = "1:1", *,
                       image: bytes | None = None, mask: bytes | None = None,
                       denoise: Any = None, style: str | None = None, count: Any = None,
                       smart: Any = None, variation_of: Any = None,
                       headers: dict[str, str] | None = HEADERS) -> tuple[int, dict[str, Any]]:
        form = aiohttp.FormData()
        form.add_field("prompt", prompt)
        for name, value in (("aspect", aspect), ("denoise", denoise), ("style", style),
                            ("count", count), ("smart", smart), ("variation_of", variation_of)):
            if value is not None:
                form.add_field(name, str(value))
        if image is not None:
            form.add_field("image", image, filename="ref.png", content_type="image/png")
        if mask is not None:
            form.add_field("mask", mask, filename="mask.png", content_type="image/png")
        resp = await self.client.post("/api/generate", data=form, headers=headers or {})
        return resp.status, await resp.json()

    async def generate_ok(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        status, body = await self.generate(*args, **kwargs)
        self.assertEqual(status, 202, body)
        return body["task"]

    def sent_graph(self, index: int = -1) -> dict[str, Any]:
        return self.fake.prompts[index]["body"]["prompt"]

    @staticmethod
    def nodes(graph: dict[str, Any], class_type: str) -> list[dict[str, Any]]:
        return [n for n in graph.values() if n["class_type"] == class_type]

    def positive_text(self, graph: dict[str, Any]) -> str:
        return graph[wf.POSITIVE]["inputs"]["text"]

    def names(self) -> list[str]:
        return [name for name, _ in self.fake.timeline]


# ============================================================================ 基础接口
class BasicApiTest(ServerTestCase):
    async def test_index_and_static(self) -> None:
        resp = await self.client.get("/")
        self.assertEqual(resp.status, 200)
        self.assertIn("ChromaStudio", await resp.text())
        self.assertEqual(resp.headers.get("Cache-Control"), "no-cache")
        for path in ("/static/app.js", "/static/painter.js", "/static/styles.css",
                     "/static/favicon.svg", "/static/icon-256.png"):
            self.assertEqual((await self.client.get(path)).status, 200, path)

    async def test_main_ui_hides_professional_parameters(self) -> None:
        """体验红线：主界面不出现节点、CFG、采样器、种子、模型文件等专业杂项。"""
        web = Path(__file__).resolve().parent.parent / "web"
        words = ("cfg", "sampler", "scheduler", "seed", "steps", "gguf", "safetensors", "unet",
                 "clip", "vae", "lora", "checkpoint", "ksampler", "comfy")
        phrases = ("采样", "种子", "节点", "模型路径", "提示词权重")
        for name in ("index.html", "app.js", "painter.js"):
            text = (web / name).read_text(encoding="utf-8").lower()
            for word in words:
                self.assertIsNone(re.search(rf"\b{word}\b", text), f"{name} 中出现了专业参数：{word}")
            for phrase in phrases:
                self.assertNotIn(phrase, text, f"{name} 中出现了专业参数：{phrase}")
        status = await (await self.client.get("/api/status")).json()
        dumped = json.dumps({k: v for k, v in status.items() if k != "comfyui_url"},
                            ensure_ascii=False).lower()
        for word in ("gguf", "safetensors", "cfg", "sampler"):
            self.assertNotIn(word, dumped)

    async def test_status(self) -> None:
        data = await (await self.client.get("/api/status")).json()
        self.assertEqual(data["app"], "ChromaStudio")
        self.assertTrue(data["online"])
        self.assertEqual(data["tasks"], [])
        self.assertEqual([a["key"] for a in data["aspects"]],
                         ["1:1", "3:4", "2:3", "9:16", "4:3", "3:2", "16:9"])
        self.assertEqual(data["default_aspect"], "1:1")
        self.assertEqual([s["key"] for s in data["styles"]], list(wf.STYLE_PRESETS))
        self.assertEqual(data["default_style"], "none")
        self.assertEqual(data["denoise"], {"min": 0.35, "max": 0.9, "default": 0.65})
        self.assertEqual(data["inpaint_denoise"], {"min": 0.5, "max": 1.0, "default": 0.9})
        self.assertEqual((data["max_count"], data["max_queue"]), (4, MAX_QUEUE))
        self.assertEqual(data["engine"]["state"], "external")
        self.assertFalse(data["vlm"]["available"])  # 测试配置未填写 VLM 路径
        self.assertTrue(data["vlm"]["reason"])

    async def test_unknown_api_returns_json_error(self) -> None:
        resp = await self.client.get("/api/nope")
        self.assertEqual(resp.status, 404)
        self.assertIn("message", (await resp.json())["error"])

    async def test_websocket_reconnects(self) -> None:
        for ws in list(self.fake.sockets.values()):
            await ws.close()
        await self.wait_for(lambda: not self.studio.online)
        await self.wait_for(lambda: self.studio.online, timeout=8)

    async def test_engine_restart_without_engine(self) -> None:
        resp = await self.client.post("/api/engine/restart", headers=HEADERS)
        self.assertEqual(resp.status, 409)
        self.assertEqual((await resp.json())["error"]["code"], "engine_unmanaged")


# ============================================================================ 文生图
class Txt2ImgFlowTest(ServerTestCase):
    async def test_generate_end_to_end(self) -> None:
        task = await self.generate_ok("a lighthouse at dusk", "2:3")
        self.assertEqual(task["mode"], "txt2img")
        self.assertEqual((task["width"], task["height"]), (832, 1216))
        self.assertEqual(task["position"], 0)
        self.assertFalse(task["rewrite"])

        _, done = await self.next_event("done")
        record = done["record"]
        self.assertEqual(done["task_id"], task["id"])
        self.assertEqual((done["index"], done["count"]), (0, 1))
        self.assertEqual(record["prompt"], "a lighthouse at dusk")
        self.assertIsNone(record["resolved_prompt"])
        self.assertEqual(record["final_prompt"], "a lighthouse at dusk")
        self.assertEqual((record["mode"], record["style"], record["aspect"]), ("txt2img", "none", "2:3"))
        self.assertFalse(record["favorite"])
        self.assertEqual(record["task_id"], task["id"])
        self.assertIsNone(record["reference_url"])
        self.assertIsNone(record["mask_url"])
        end = await self.task_end(task["id"])
        self.assertEqual((end["outcome"], end["done_count"], end["record_ids"]),
                         ("done", 1, [record["id"]]))

        # 进度单调不减，并经历“正在绘制”阶段
        percents = [d["percent"] for e, d in self.seen if e == "task"]
        self.assertEqual(percents, sorted(percents))
        self.assertIn("正在绘制", {d["stage"] for e, d in self.seen if e == "task"})
        self.assertIsNone(self.studio.current)

        # 发给 ComfyUI 的固定参数
        sent = self.fake.prompts[-1]["body"]
        self.assertEqual(sent["client_id"], self.studio.comfy.client_id)
        graph = sent["prompt"]
        latent = self.nodes(graph, "EmptySD3LatentImage")[0]["inputs"]
        self.assertEqual((latent["width"], latent["height"], latent["batch_size"]), (832, 1216, 1))
        sampler = self.nodes(graph, "KSampler")[0]["inputs"]
        self.assertEqual((sampler["steps"], sampler["cfg"], sampler["sampler_name"],
                          sampler["scheduler"], sampler["denoise"]), (28, 3.5, "euler", "beta", 1.0))
        self.assertEqual(graph[wf.NEGATIVE]["inputs"]["text"], DEFAULT_CONFIG["defaults"]["negative_prompt"])
        self.assertEqual(self.nodes(graph, "SaveImage")[0]["inputs"]["filename_prefix"], "ChromaStudio")
        self.assertEqual(self.fake.free_calls, [])  # 未启用 VLM 时不打扰 ComfyUI 的显存

        # 历史记录与图片缓存
        history = await (await self.client.get("/api/history")).json()
        self.assertEqual([r["id"] for r in history["items"]], [record["id"]])
        self.assertEqual((history["total"], history["favorites"], history["has_more"]), (1, 0, False))
        image = await self.client.get(record["image_url"])
        self.assertEqual(image.status, 200)
        self.assertTrue((await image.read()).startswith(b"\x89PNG"))
        download = await self.client.get(record["image_url"] + "?download=1")
        self.assertIn("attachment", download.headers.get("Content-Disposition", ""))
        self.assertEqual((await self.client.get(record["thumb_url"])).status, 200)
        self.assertEqual(len(list((Path(self.tmp.name) / "images").iterdir())), 1)

    async def test_style_suffix_and_json_request(self) -> None:
        resp = await self.client.post("/api/generate", headers=HEADERS,
                                      json={"prompt": "a quiet harbour", "aspect": "16:9",
                                            "style": "watercolor"})
        self.assertEqual(resp.status, 202)
        task = (await resp.json())["task"]
        self.assertEqual((task["style"], task["width"], task["height"]), ("watercolor", 1344, 768))
        _, done = await self.next_event("done")
        expected = wf.compose_prompt("a quiet harbour", "watercolor")
        self.assertEqual(done["record"]["final_prompt"], expected)
        self.assertEqual(self.positive_text(self.sent_graph()), expected)
        self.assertEqual(done["record"]["prompt"], "a quiet harbour")

    async def test_batch_is_serial_with_fresh_seeds(self) -> None:
        task = await self.generate_ok("three foxes", count=3)
        self.assertEqual(task["count"], 3)
        end = await self.task_end(task["id"])
        self.assertEqual((end["outcome"], end["done_count"]), ("done", 3))
        self.assertEqual(len(end["record_ids"]), 3)
        # 严禁并发：每张图都在上一张完成后才提交
        self.assertEqual(self.names(), ["prompt", "prompt_done"] * 3)
        seeds = {self.nodes(p["body"]["prompt"], "KSampler")[0]["inputs"]["seed"]
                 for p in self.fake.prompts}
        self.assertEqual(len(seeds), 3)
        dones = [d for e, d in self.seen if e == "done"]
        self.assertEqual([d["index"] for d in dones], [0, 1, 2])
        overall = [d["percent"] for e, d in self.seen if e == "task"]
        self.assertEqual(overall, sorted(overall))

    async def test_old_comfyui_without_custom_prompt_id(self) -> None:
        self.fake.honor_prompt_id = False
        await self.generate_ok("old server")
        await self.next_event("done")

    async def test_preview_frames_are_forwarded(self) -> None:
        self.fake.send_previews = True
        task = await self.generate_ok("preview please")
        _, preview = await self.next_event("preview")
        self.assertEqual(preview["task_id"], task["id"])
        self.assertTrue(preview["src"].startswith("data:image/png;base64,"))
        await self.next_event("done")

    async def test_delete_record(self) -> None:
        await self.generate_ok("to be deleted")
        _, done = await self.next_event("done")
        record_id = done["record"]["id"]
        await self.client.get(done["record"]["thumb_url"])
        resp = await self.client.delete(f"/api/history/{record_id}", headers=HEADERS)
        self.assertEqual(resp.status, 200)
        await self.next_event("deleted")
        self.assertEqual(list((Path(self.tmp.name) / "images").iterdir()), [])
        self.assertEqual(list((Path(self.tmp.name) / "thumbs").glob("*.webp")), [])
        again = await self.client.delete(f"/api/history/{record_id}", headers=HEADERS)
        self.assertEqual(again.status, 404)
        self.assertEqual((await again.json())["error"]["code"], "not_found")


# ============================================================================ 串行队列与停止
class QueueTest(ServerTestCase):
    async def test_tasks_queue_and_run_one_by_one(self) -> None:
        self.fake.hold = True
        first = await self.generate_ok("first")
        await self.wait_for(lambda: self.fake.running is not None)
        second = await self.generate_ok("second")
        third = await self.generate_ok("third", count=2)
        self.assertEqual((first["position"], second["position"], third["position"]), (0, 1, 2))
        status = await (await self.client.get("/api/status")).json()
        self.assertEqual([t["id"] for t in status["tasks"]], [first["id"], second["id"], third["id"]])
        self.assertEqual(len(self.fake.prompts), 1)  # 只提交了第一张
        await asyncio.sleep(0.3)
        self.assertEqual(len(self.fake.prompts), 1)

        self.fake.hold = False
        self.fake._interrupt.set()  # 释放被“卡住”的第一张（会被当作中断）
        for task in (first, second, third):
            await self.task_end(task["id"])
        prompts = [self.positive_text(p["body"]["prompt"]) for p in self.fake.prompts]
        self.assertEqual(prompts, ["first", "second", "third", "third"])
        names = self.names()
        for i in range(0, len(names) - 1, 2):
            self.assertEqual(names[i:i + 2], ["prompt", "prompt_done"])

    async def test_queue_full(self) -> None:
        self.fake.hold = True
        for i in range(MAX_QUEUE):
            await self.generate_ok(f"p{i}")
        status, body = await self.generate("one too many")
        self.assertEqual(status, 409)
        self.assertEqual(body["error"]["code"], "queue_full")

    async def test_cancel_queued_task(self) -> None:
        self.fake.hold = True
        first = await self.generate_ok("running")
        await self.wait_for(lambda: self.fake.running is not None)
        queued = await self.generate_ok("queued")
        resp = await self.client.post("/api/stop", headers=HEADERS, json={"task_id": queued["id"]})
        stopped = (await resp.json())["stopped"]
        self.assertEqual([t["id"] for t in stopped], [queued["id"]])
        end = await self.task_end(queued["id"])
        self.assertEqual(end["outcome"], "cancelled")
        self.assertEqual(self.studio.current.id, first["id"])  # 当前任务不受影响
        self.assertEqual(self.fake.interrupt_calls, [])
        self.fake.hold = False
        self.fake._interrupt.set()
        await self.task_end(first["id"])
        self.assertEqual(len(self.fake.prompts), 1)  # 被取消的任务从未提交

    async def test_stop_all(self) -> None:
        self.fake.hold = True
        first = await self.generate_ok("running")
        await self.wait_for(lambda: self.fake.running is not None)
        second = await self.generate_ok("queued 1")
        third = await self.generate_ok("queued 2")
        resp = await self.client.post("/api/stop", headers=HEADERS)
        stopped = {t["id"]: t for t in (await resp.json())["stopped"]}
        self.assertEqual(set(stopped), {first["id"], second["id"], third["id"]})
        self.assertEqual(stopped[first["id"]]["status"], "stopping")
        for task in (first, second, third):
            self.assertEqual((await self.task_end(task["id"]))["outcome"], "cancelled")
        prompt_id = self.fake.prompts[-1]["prompt_id"]
        self.assertIn({"prompt_id": prompt_id}, self.fake.interrupt_calls)
        self.assertIsNone(self.studio.current)
        self.assertEqual(self.studio.queue, [])
        again = await self.client.post("/api/stop", headers=HEADERS)
        self.assertEqual((await again.json())["stopped"], [])

    async def test_stop_batch_midway_keeps_finished_images(self) -> None:
        task = await self.generate_ok("batch", count=3)
        await self.next_event("done", where=lambda d: d["index"] == 0)
        self.fake.hold = True
        await self.wait_for(lambda: self.fake.running is not None)
        await self.client.post("/api/stop", headers=HEADERS, json={"task_id": task["id"]})
        end = await self.task_end(task["id"])
        self.assertEqual(end["outcome"], "cancelled")
        self.assertGreaterEqual(end["done_count"], 1)
        self.assertEqual(len(end["record_ids"]), end["done_count"])
        history = await (await self.client.get("/api/history")).json()
        self.assertEqual(len(history["items"]), end["done_count"])

    async def test_stop_pending_job_removes_it_from_comfy_queue(self) -> None:
        # 其他客户端占用 ComfyUI，我们的任务在 ComfyUI 队列里等待
        self.fake.hold = True
        async with aiohttp.ClientSession() as session:
            other = {"prompt": {"1": {"class_type": "KSampler", "inputs": {"seed": 1, "steps": 1}}},
                     "client_id": "someone-else"}
            async with session.post(f"http://127.0.0.1:{self.comfy_port}/prompt", json=other) as r:
                self.assertEqual(r.status, 200)
        await self.wait_for(lambda: self.fake.running is not None)
        task = await self.generate_ok("queued in comfy")
        await self.wait_for(lambda: len(self.fake.prompts) == 2)
        await self.client.post("/api/stop", headers=HEADERS)
        await self.task_end(task["id"])
        self.assertIn(self.fake.prompts[-1]["prompt_id"], self.fake.deleted)
        self.assertEqual(self.fake.interrupt_calls, [])  # 没有误停别人的任务


# ============================================================================ 改图
class Img2ImgFlowTest(ServerTestCase):
    async def test_generate_with_reference(self) -> None:
        task = await self.generate_ok("make it winter", image=tiny_png(), denoise=0.2)
        self.assertEqual(task["mode"], "img2img")
        self.assertEqual(task["denoise"], 0.35)  # 被限制在 0.35 ~ 0.90
        self.assertEqual((task["width"], task["height"]), wf.scaled_size(48, 32))

        _, done = await self.next_event("done")
        record = done["record"]
        self.assertTrue(record["has_reference"])
        self.assertEqual((record["mode"], record["denoise"]), ("img2img", 0.35))
        ref = await self.client.get(record["reference_url"])
        self.assertEqual(ref.status, 200)
        self.assertEqual(await ref.read(), tiny_png())

        self.assertEqual(len(self.fake.uploads), 1)
        uploaded = next(iter(self.fake.uploads))
        self.assertTrue(uploaded.startswith("chromastudio_ref_"))
        graph = self.sent_graph()
        self.assertEqual(self.nodes(graph, "LoadImage")[0]["inputs"]["image"], uploaded)
        scale = self.nodes(graph, "ImageScaleToTotalPixels")[0]["inputs"]
        self.assertEqual((scale["upscale_method"], scale["megapixels"], scale["resolution_steps"]),
                         ("lanczos", 1.0, 16))
        self.assertEqual(self.nodes(graph, "EmptySD3LatentImage"), [])
        self.assertEqual(self.nodes(graph, "KSampler")[0]["inputs"]["denoise"], 0.35)

    async def test_default_denoise_and_empty_prompt(self) -> None:
        task = await self.generate_ok("", image=tiny_png())
        self.assertEqual(task["denoise"], 0.65)
        await self.next_event("done")

    @unittest.skipIf(Image is None, "需要 Pillow")
    async def test_exif_rotated_reference_is_normalised(self) -> None:
        task = await self.generate_ok("rotate", image=rotated_jpeg(120, 80))
        await self.task_end(task["id"])
        uploaded = next(iter(self.fake.uploads.values()))
        self.assertTrue(uploaded.startswith(b"\x89PNG"))  # 已摆正并转存为 PNG
        self.assertEqual(png_dims(uploaded), (80, 120))
        self.assertEqual((task["width"], task["height"]), wf.scaled_size(80, 120))


# ============================================================================ 局部重绘
@unittest.skipIf(Image is None, "需要 Pillow")
class InpaintFlowTest(ServerTestCase):
    def check_chain(self, graph: dict[str, Any], denoise: float) -> None:
        mask_load = graph[wf.MASK_LOAD]
        mask_scale = graph[wf.MASK_SCALE]
        image_scale = graph[wf.SCALE]
        self.assertEqual(mask_load["class_type"], "LoadImage")
        self.assertEqual(mask_scale["class_type"], "ImageScaleToTotalPixels")
        # 遮罩与原图使用完全相同的缩放参数（只换最近邻），保证像素级对齐
        for key in ("megapixels", "resolution_steps"):
            self.assertEqual(mask_scale["inputs"][key], image_scale["inputs"][key])
        self.assertEqual(mask_scale["inputs"]["upscale_method"], "nearest-exact")
        self.assertEqual(graph[wf.MASK_CONVERT]["inputs"]["channel"], "red")
        noise = graph[wf.NOISE_MASK]
        self.assertEqual(noise["class_type"], "SetLatentNoiseMask")
        self.assertEqual(noise["inputs"]["samples"], [wf.ENCODE, 0])
        sampler = graph[wf.SAMPLER]["inputs"]
        self.assertEqual(sampler["latent_image"], [wf.NOISE_MASK, 0])
        self.assertEqual(sampler["denoise"], denoise)
        composite = graph[wf.COMPOSITE]
        self.assertEqual(composite["class_type"], "ImageCompositeMasked")
        self.assertEqual(composite["inputs"]["destination"], [wf.SCALE, 0])
        self.assertEqual(composite["inputs"]["source"], [wf.DECODE, 0])
        self.assertEqual(composite["inputs"]["mask"], [wf.MASK_CONVERT, 0])
        self.assertEqual(graph[wf.SAVE]["inputs"]["images"], [wf.COMPOSITE, 0])

    async def test_inpaint_end_to_end(self) -> None:
        ref = tiny_png(300, 200)
        task = await self.generate_ok("a full moon", image=ref, mask=mask_png(300, 200, (180, 20, 260, 90)))
        self.assertEqual((task["mode"], task["denoise"]), ("inpaint", 0.9))
        _, done = await self.next_event("done")  # 假 ComfyUI 在遮罩与原图缩放后尺寸不一致时会报错
        record = done["record"]
        self.assertEqual(record["mode"], "inpaint")
        self.assertTrue(record["mask_url"])
        mask = await self.client.get(record["mask_url"])
        self.assertEqual(mask.status, 200)
        graph = self.sent_graph()
        self.check_chain(graph, 0.9)
        uploads = self.fake.uploads
        ref_name = graph[wf.LOAD_IMAGE]["inputs"]["image"]
        mask_name = graph[wf.MASK_LOAD]["inputs"]["image"]
        self.assertTrue(mask_name.startswith("chromastudio_mask_"))
        self.assertEqual(loaded_size(uploads[mask_name]), loaded_size(uploads[ref_name]))
        with Image.open(io.BytesIO(uploads[mask_name])) as im:
            self.assertEqual(im.mode, "L")
            self.assertEqual(im.getpixel((0, 0)), 0)  # 未涂抹处严格为 0
            self.assertEqual(im.getpixel((200, 50)), 255)

    async def test_mask_of_different_size_is_aligned(self) -> None:
        task = await self.generate_ok("flower", image=tiny_png(300, 200),
                                      mask=mask_png(150, 100, (20, 10, 60, 50)))
        end = await self.task_end(task["id"])
        self.assertEqual(end["outcome"], "done", end)
        graph = self.sent_graph()
        uploads = self.fake.uploads
        mask = uploads[graph[wf.MASK_LOAD]["inputs"]["image"]]
        self.assertEqual(loaded_size(mask), (300, 200))
        self.assertEqual(comfy_scaled_size(300, 200, 1.0, 16), (task["width"], task["height"]))

    async def test_exif_rotated_reference_with_mask(self) -> None:
        ref = rotated_jpeg(160, 100)  # 摆正后 100×160
        task = await self.generate_ok("door", image=ref, mask=mask_png(100, 160, (10, 10, 50, 80)))
        end = await self.task_end(task["id"])
        self.assertEqual(end["outcome"], "done", end)
        graph = self.sent_graph()
        uploads = self.fake.uploads
        ref_up = uploads[graph[wf.LOAD_IMAGE]["inputs"]["image"]]
        mask_up = uploads[graph[wf.MASK_LOAD]["inputs"]["image"]]
        self.assertEqual(loaded_size(ref_up), (100, 160))
        self.assertEqual(loaded_size(mask_up), (100, 160))

    async def test_misaligned_mask_would_fail_in_comfyui(self) -> None:
        """自检：假 ComfyUI 确实会拒绝尺寸不一致的遮罩（保证上面的对齐测试有意义）。"""
        real_prepare = imaging.prepare_mask

        def unaligned(data: bytes, size):  # 模拟“没有对齐”：直接沿用前端遮罩的尺寸
            prepared = real_prepare(data, size)
            raw = Image.open(io.BytesIO(data))
            return dataclasses.replace(prepared, data=data, width=raw.width, height=raw.height)

        with mock.patch.object(imaging, "prepare_mask", unaligned):
            task = await self.generate_ok("x", image=tiny_png(300, 200),
                                          mask=mask_png(64, 64, (0, 0, 10, 10)))
            end = await self.task_end(task["id"])
        self.assertEqual(end["outcome"], "failed", end)
        self.assertEqual(len(self.fake.prompts), 1)  # 已提交，但执行时因尺寸不一致而失败

    async def test_denoise_range_for_inpaint(self) -> None:
        task = await self.generate_ok("x", image=tiny_png(64, 64), mask=mask_png(64, 64, (0, 0, 20, 20)),
                                      denoise=0.1)
        self.assertEqual(task["denoise"], 0.5)
        await self.task_end(task["id"])

    async def test_mask_without_image(self) -> None:
        status, body = await self.generate("x", mask=mask_png(32, 32, (0, 0, 8, 8)))
        self.assertEqual(status, 400)
        self.assertEqual(body["error"]["code"], "mask_without_image")

    async def test_empty_mask(self) -> None:
        status, body = await self.generate("x", image=tiny_png(), mask=mask_png(48, 32, (0, 0, 0, 0)))
        self.assertEqual(status, 400)
        self.assertEqual(body["error"]["code"], "bad_mask")
        self.assertIn("涂抹", body["error"]["message"])
        self.assertEqual(self.fake.uploads, {})


# ============================================================================ 本地 VLM 显存铁律
class VLMOrderingTest(ServerTestCase):
    vlm_available = True

    def assert_iron_rule(self) -> None:
        names = self.names()
        self.assertIn("free", names)
        first_prompt = names.index("prompt")
        before = names[:first_prompt]
        self.assertEqual(before, ["free", "vlm_start", "vlm_ready", "vlm_chat", "vlm_stopped"])
        self.assertFalse(self.vlm.running)

    async def test_txt2img_rewrite_order_and_reuse(self) -> None:
        task = await self.generate_ok("雨后的江南小巷", count=2, style="ink")
        self.assertTrue(task["rewrite"])
        end = await self.task_end(task["id"])
        self.assertEqual(end["outcome"], "done", end)
        self.assert_iron_rule()
        self.assertEqual(self.fake.free_calls, [{"unload_models": True, "free_memory": True}])
        # 批量只改写一次
        self.assertEqual(len(self.vlm.requests), 1)
        self.assertEqual(self.names().count("vlm_chat"), 1)
        request = self.vlm.requests[0]
        self.assertEqual((request.instruction, request.mode, request.image_jpeg), ("雨后的江南小巷", "txt2img", None))
        expected = wf.compose_prompt(REPLY, "ink")
        for p in self.fake.prompts:
            self.assertEqual(self.positive_text(p["body"]["prompt"]), expected)
        history = (await (await self.client.get("/api/history")).json())["items"]
        self.assertEqual(len(history), 2)
        for rec in history:
            self.assertEqual((rec["prompt"], rec["resolved_prompt"], rec["final_prompt"]),
                             ("雨后的江南小巷", REPLY, expected))
        stages = [d["stage"] for e, d in self.seen if e == "task"]
        for stage in (wf.STAGE_FREE_VRAM.label, wf.STAGE_VLM_START.label, wf.STAGE_VLM_THINK.label,
                      wf.STAGE_VLM_STOP.label):
            self.assertIn(stage, stages)
        percents = [d["percent"] for e, d in self.seen if e == "task"]
        self.assertEqual(percents, sorted(percents))

    async def test_reference_is_sent_as_small_jpeg(self) -> None:
        big = encode_png(2000, 1000, lambda x, y: (x % 255, y % 255, 100)) if Image is None else None
        if Image is not None:
            out = io.BytesIO()
            Image.new("RGB", (2000, 1000), (40, 90, 140)).save(out, "PNG")
            big = out.getvalue()
        task = await self.generate_ok("把天空换成晚霞", image=big)
        end = await self.task_end(task["id"])
        self.assertEqual(end["outcome"], "done", end)
        self.assert_iron_rule()
        request = self.vlm.requests[0]
        self.assertEqual(request.mode, "img2img")
        self.assertTrue(request.image_jpeg.startswith(b"\xff\xd8"))
        if Image is not None:
            with Image.open(io.BytesIO(request.image_jpeg)) as im:
                self.assertLessEqual(max(im.size), 768)
                self.assertEqual(im.size, (768, 384))

    @unittest.skipIf(Image is None, "需要 Pillow")
    async def test_inpaint_rewrite_mentions_region(self) -> None:
        task = await self.generate_ok("一轮满月", image=tiny_png(300, 200),
                                      mask=mask_png(300, 200, (200, 10, 290, 80)))
        end = await self.task_end(task["id"])
        self.assertEqual(end["outcome"], "done", end)
        self.assert_iron_rule()
        request = self.vlm.requests[0]
        self.assertEqual(request.mode, "inpaint")
        self.assertIn("upper right", request.region)

    async def test_smart_off_skips_vlm(self) -> None:
        task = await self.generate_ok("plain english prompt", smart=0)
        self.assertFalse(task["rewrite"])
        await self.task_end(task["id"])
        self.assertEqual(self.fake.free_calls, [])
        self.assertEqual(self.vlm.starts, 0)
        self.assertEqual(self.positive_text(self.sent_graph()), "plain english prompt")

    async def test_variation_reuses_rewrite_without_vlm(self) -> None:
        task = await self.generate_ok("一只橘猫", style="anime")
        await self.task_end(task["id"])
        record = (await (await self.client.get("/api/history")).json())["items"][0]
        self.vlm.requests.clear()
        self.fake.free_calls.clear()
        resp = await self.client.post("/api/generate", headers=HEADERS,
                                      json={"variation_of": record["id"], "count": 2})
        self.assertEqual(resp.status, 202)
        again = (await resp.json())["task"]
        self.assertEqual((again["variation_of"], again["style"], again["count"]), (record["id"], "anime", 2))
        self.assertFalse(again["rewrite"])
        end = await self.task_end(again["id"])
        self.assertEqual(end["done_count"], 2)
        self.assertEqual(self.vlm.requests, [])
        self.assertEqual(self.fake.free_calls, [])
        self.assertEqual(self.positive_text(self.sent_graph()), wf.compose_prompt(REPLY, "anime"))

    @unittest.skipIf(Image is None, "需要 Pillow")
    async def test_variation_of_inpaint_reuses_reference_and_mask(self) -> None:
        task = await self.generate_ok("花", image=tiny_png(120, 80), mask=mask_png(120, 80, (0, 0, 30, 30)), smart=0)
        await self.task_end(task["id"])
        record = (await (await self.client.get("/api/history")).json())["items"][0]
        again = await self.generate_ok("", aspect=None, variation_of=record["id"])
        self.assertEqual(again["mode"], "inpaint")
        await self.task_end(again["id"])
        graph = self.sent_graph()
        self.assertEqual(graph[wf.COMPOSITE]["class_type"], "ImageCompositeMasked")
        self.assertEqual(self.sent_graph(0)[wf.MASK_LOAD]["inputs"]["image"],
                         graph[wf.MASK_LOAD]["inputs"]["image"])

    async def test_variation_of_missing_record(self) -> None:
        status, body = await self.generate("", variation_of=9999)
        self.assertEqual(status, 404)
        self.assertEqual(body["error"]["code"], "not_found")

    async def test_vlm_failure_fails_task_and_releases_vram(self) -> None:
        self.vlm.fail = VLMError("理解引擎响应超时，请稍后再试。", code="vlm_timeout")
        task = await self.generate_ok("失败的改写")
        end = await self.task_end(task["id"])
        self.assertEqual(end["outcome"], "failed")
        self.assertIn("理解引擎响应超时", end["message"])
        self.assertIn("智能理解", end["message"])
        self.assertFalse(self.vlm.running)
        self.assertIn("vlm_stopped", self.names())
        self.assertEqual(self.fake.prompts, [])

    async def test_comfyui_without_free_endpoint(self) -> None:
        self.fake.support_free = False
        task = await self.generate_ok("需要腾显存")
        end = await self.task_end(task["id"])
        self.assertEqual(end["outcome"], "failed")
        self.assertIn("ComfyUI", end["message"])
        self.assertEqual(self.vlm.starts, 0)  # 显存没腾出来就绝不启动 VLM
        self.assertEqual(self.fake.prompts, [])

    async def test_stop_while_rewriting(self) -> None:
        self.vlm.chat_delay = 5.0
        task = await self.generate_ok("慢慢想")
        await self.wait_for(lambda: "vlm_chat" in self.names())
        await self.client.post("/api/stop", headers=HEADERS)
        end = await self.task_end(task["id"])
        self.assertEqual(end["outcome"], "cancelled")
        self.assertFalse(self.vlm.running)
        self.assertIn("vlm_stopped", self.names())
        self.assertEqual(self.fake.prompts, [])

    async def test_status_reports_vlm(self) -> None:
        data = await (await self.client.get("/api/status")).json()
        self.assertEqual(data["vlm"], {"available": True, "reason": "", "running": False})


class VLMUnavailableTest(ServerTestCase):
    vlm_available = False

    async def test_raw_prompt_is_used(self) -> None:
        task = await self.generate_ok("an english prompt", smart=1)
        self.assertFalse(task["rewrite"])
        await self.task_end(task["id"])
        self.assertEqual(self.fake.free_calls, [])
        self.assertEqual(self.vlm.starts, 0)


# ============================================================================ 绘画引擎热身
class EngineWarmupTest(ServerTestCase):
    comfy_reachable = False
    engine_state = "starting"

    async def test_task_waits_for_engine(self) -> None:
        status = await (await self.client.get("/api/status")).json()
        self.assertFalse(status["online"])
        self.assertEqual(status["engine"]["state"], "starting")
        task = await self.generate_ok("早早写下的想法")
        _, waiting = await self.next_event("task", where=lambda d: d["status"] == "waiting")
        self.assertEqual(waiting["stage"], wf.STAGE_WAIT_ENGINE.label)
        await asyncio.sleep(0.3)
        self.assertEqual(self.fake.prompts, [])
        await self.comfy_server.start_server()  # 引擎就绪
        self.engine.state = "ready"
        end = await self.task_end(task["id"], timeout=15)
        self.assertEqual(end["outcome"], "done", end)

    async def test_engine_failure_fails_waiting_task(self) -> None:
        task = await self.generate_ok("等不到了")
        await self.next_event("task", where=lambda d: d["status"] == "waiting")
        self.engine.state = "failed"
        self.engine.message = "ComfyUI 启动失败：缺少依赖。"
        end = await self.task_end(task["id"])
        self.assertEqual(end["outcome"], "failed")
        self.assertIn("缺少依赖", end["message"])

    async def test_restart_endpoint(self) -> None:
        resp = await self.client.post("/api/engine/restart", headers=HEADERS)
        self.assertEqual(resp.status, 200)
        self.assertEqual(self.engine.restarts, 1)


class OfflineTest(ServerTestCase):
    comfy_reachable = False

    async def test_generate_when_comfyui_is_down(self) -> None:
        status_resp = await (await self.client.get("/api/status")).json()
        self.assertFalse(status_resp["online"])
        self.assertEqual(status_resp["engine"]["state"], "unmanaged")
        status, body = await self.generate("x")
        self.assertEqual(status, 503)
        self.assertEqual(body["error"]["code"], "comfyui_offline")
        self.assertIn("ComfyUI", body["error"]["message"])
        self.assertIsNone(self.studio.current)


# ============================================================================ 启动自检
class PreflightTest(ServerTestCase):
    comfy_reachable = False

    async def start_with(self, overrides: dict[str, Any]) -> list[str]:
        self.fake.object_info_overrides.update(overrides)
        await self.comfy_server.start_server()
        await self.wait_for(lambda: self.studio.online)
        await self.wait_for(lambda: self.studio._preflight_task is not None
                            and self.studio._preflight_task.done())
        return self.studio.diagnostics

    async def test_all_good(self) -> None:
        self.assertEqual(await self.start_with({}), [])

    async def test_missing_gguf_plugin_and_old_comfyui(self) -> None:
        problems = await self.start_with({"UnetLoaderGGUF": None, "CLIPLoaderGGUF": None,
                                          "ImageCompositeMasked": None})
        text = "\n".join(problems)
        self.assertIn("ComfyUI-GGUF", text)
        self.assertIn("ImageCompositeMasked", text)
        status = await (await self.client.get("/api/status")).json()
        self.assertEqual(status["diagnostics"], problems)

    async def test_missing_model_file(self) -> None:
        problems = await self.start_with({"VAELoader": {"input": {"required": {
            "vae_name": [["other.safetensors"]]}}}})
        self.assertTrue(any("ae.safetensors" in p for p in problems), problems)

    async def test_old_image_scale_without_resolution_steps(self) -> None:
        problems = await self.start_with({"ImageScaleToTotalPixels": {"input": {"required": {
            "image": ["IMAGE"], "upscale_method": [["lanczos"]], "megapixels": ["FLOAT", {}]}}}})
        self.assertTrue(any("resolution_steps" in p for p in problems), problems)


# ============================================================================ 校验
class ValidationTest(ServerTestCase):
    async def assert_error(self, status: int, body: dict[str, Any], expected_status: int,
                           code: str) -> None:
        self.assertEqual(status, expected_status, body)
        self.assertEqual(body["error"]["code"], code)
        self.assertTrue(body["error"]["message"])

    async def test_empty_prompt(self) -> None:
        status, body = await self.generate("   ")
        await self.assert_error(status, body, 400, "empty_prompt")
        self.assertIn("描述", body["error"]["message"])
        self.assertEqual(self.fake.prompts, [])

    async def test_bad_options(self) -> None:
        for kwargs in ({"aspect": "21:9"}, {"style": "vaporwave"}, {"count": 0}, {"count": 5},
                       {"count": "abc"}):
            status, body = await self.generate("x", **kwargs)
            await self.assert_error(status, body, 400, "bad_option")
        status, body = await self.generate("x", image=tiny_png(), denoise="abc")
        await self.assert_error(status, body, 400, "bad_option")

    async def test_not_an_image(self) -> None:
        status, body = await self.generate("x", image=b"definitely not an image")
        await self.assert_error(status, body, 400, "bad_image")
        self.assertEqual(self.fake.uploads, {})

    async def test_prompt_too_long(self) -> None:
        status, body = await self.generate("x" * 5000)
        await self.assert_error(status, body, 400, "prompt_too_long")

    async def test_missing_client_header_is_rejected(self) -> None:
        status, body = await self.generate("x", headers=None)
        await self.assert_error(status, body, 403, "forbidden")
        self.assertEqual((await self.client.delete("/api/history/1")).status, 403)
        self.assertEqual((await self.client.post("/api/stop")).status, 403)
        self.assertEqual((await self.client.post("/api/history/1/favorite")).status, 403)

    async def test_foreign_host_is_rejected(self) -> None:
        resp = await self.client.get("/api/status", headers={"Host": "evil.example:7860"})
        self.assertEqual(resp.status, 403)

    async def test_file_names_are_sanitised(self) -> None:
        for path in ("/api/images/..%2Fhistory.sqlite3", "/api/images/.hidden",
                     "/api/refs/missing.png", "/api/thumbs/nope.png", "/api/masks/..%2Fx.png"):
            resp = await self.client.get(path)
            self.assertEqual(resp.status, 404, path)

    async def test_bad_history_params(self) -> None:
        self.assertEqual((await self.client.get("/api/history?limit=abc")).status, 400)
        self.assertEqual((await self.client.get("/api/history?mode=video")).status, 400)
        resp = await self.client.delete("/api/history/abc", headers=HEADERS)
        self.assertEqual(resp.status, 400)

    async def test_history_pagination(self) -> None:
        images = Path(self.tmp.name) / "images"
        for i in range(5):
            (images / f"r{i}.png").write_bytes(tiny_png())
            self.studio.store.add(prompt=f"p{i}", mode="txt2img", image_file=f"r{i}.png",
                                  aspect="1:1", width=48, height=32)
        first = await (await self.client.get("/api/history?limit=2")).json()
        self.assertEqual([r["prompt"] for r in first["items"]], ["p4", "p3"])
        self.assertTrue(first["has_more"])
        last_id = first["items"][-1]["id"]
        second = await (await self.client.get(f"/api/history?limit=10&before={last_id}")).json()
        self.assertEqual([r["prompt"] for r in second["items"]], ["p2", "p1", "p0"])
        self.assertFalse(second["has_more"])


# ============================================================================ 作品集：收藏 / 筛选 / 搜索
class AlbumTest(ServerTestCase):
    def seed(self) -> list[dict[str, Any]]:
        images = Path(self.tmp.name) / "images"
        rows = [("江南小巷", "txt2img", "A rainy alley"), ("winter cabin", "img2img", None),
                ("满月", "inpaint", "A bright full moon"), ("江南春色", "txt2img", None)]
        records = []
        for i, (prompt, mode, resolved) in enumerate(rows):
            (images / f"a{i}.png").write_bytes(tiny_png())
            records.append(self.studio.store.add(prompt=prompt, mode=mode, image_file=f"a{i}.png",
                                                 resolved_prompt=resolved, width=48, height=32))
        return records

    async def test_favorite_filters_and_search(self) -> None:
        records = self.seed()
        target = records[2]["id"]
        resp = await self.client.post(f"/api/history/{target}/favorite", headers=HEADERS,
                                      json={"favorite": True})
        self.assertEqual(resp.status, 200)
        self.assertTrue((await resp.json())["record"]["favorite"])
        _, event = await self.next_event("record")
        self.assertEqual((event["id"], event["favorite"]), (target, True))

        favs = await (await self.client.get("/api/history?favorite=1")).json()
        self.assertEqual([r["id"] for r in favs["items"]], [target])
        self.assertEqual((favs["total"], favs["favorites"]), (4, 1))

        inpaint = await (await self.client.get("/api/history?mode=inpaint")).json()
        self.assertEqual([r["prompt"] for r in inpaint["items"]], ["满月"])
        txt = await (await self.client.get("/api/history?mode=txt2img")).json()
        self.assertEqual([r["prompt"] for r in txt["items"]], ["江南春色", "江南小巷"])

        search = await (await self.client.get("/api/history?q=江南")).json()
        self.assertEqual(len(search["items"]), 2)
        by_english = await (await self.client.get("/api/history?q=moon")).json()  # 也搜英文改写
        self.assertEqual([r["prompt"] for r in by_english["items"]], ["满月"])
        wildcard = await (await self.client.get("/api/history?q=%25")).json()  # LIKE 通配符被转义
        self.assertEqual(wildcard["items"], [])

        resp = await self.client.post(f"/api/history/{target}/favorite", headers=HEADERS,
                                      json={"favorite": False})
        self.assertFalse((await resp.json())["record"]["favorite"])

    async def test_favorite_errors(self) -> None:
        records = self.seed()
        resp = await self.client.post(f"/api/history/{records[0]['id']}/favorite", headers=HEADERS,
                                      json={"favorite": "yes"})
        self.assertEqual(resp.status, 400)
        resp = await self.client.post("/api/history/9999/favorite", headers=HEADERS, json={"favorite": True})
        self.assertEqual(resp.status, 404)
        resp = await self.client.post("/api/history/abc/favorite", headers=HEADERS, json={})
        self.assertEqual(resp.status, 400)


# ============================================================================ ComfyUI 出错
class ComfyErrorTest(ServerTestCase):
    async def test_missing_model_is_explained(self) -> None:
        self.fake.fail_prompt = (400, {
            "error": {"type": "prompt_outputs_failed_validation",
                      "message": "Prompt outputs failed validation", "details": "", "extra_info": {}},
            "node_errors": {"1": {"class_type": "UnetLoaderGGUF", "errors": [{
                "type": "value_not_in_list", "message": "Value not in list",
                "details": "unet_name: 'Chroma1-HD-Q5_K_M.gguf' not in []",
                "extra_info": {"input_name": "unet_name",
                               "received_value": "Chroma1-HD-Q5_K_M.gguf"}}]}},
        })
        task = await self.generate_ok("x")
        end = await self.task_end(task["id"])
        self.assertEqual(end["outcome"], "failed")
        self.assertIn("Chroma1-HD-Q5_K_M.gguf", end["message"])
        self.assertIsNone(self.studio.current)  # 失败后可以立即重试
        self.fake.fail_prompt = None
        retry = await self.generate_ok("retry")
        self.assertEqual((await self.task_end(retry["id"]))["outcome"], "done")

    async def test_out_of_memory_during_execution(self) -> None:
        self.fake.fail_execution = {"node_type": "KSampler",
                                    "exception_type": "torch.OutOfMemoryError",
                                    "exception_message": "CUDA out of memory."}
        task = await self.generate_ok("big")
        end = await self.task_end(task["id"])
        self.assertEqual(end["outcome"], "failed")
        self.assertIn("显存不足", end["message"])
        history = await (await self.client.get("/api/history")).json()
        self.assertEqual(history["items"], [])

    async def test_job_lost_after_comfyui_restart(self) -> None:
        self.fake.hold = True
        task = await self.generate_ok("lost")
        await self.wait_for(lambda: self.fake.running is not None)
        self.fake.forget = True
        end = await self.task_end(task["id"], timeout=10)
        self.assertEqual(end["outcome"], "failed")
        self.assertIn("消失", end["message"])


# ============================================================================ 实时事件 / 生命周期
class EventStreamTest(ServerTestCase):
    def make_lifecycle(self) -> Any:
        self.lc = Lifecycle(exit_when_closed=True, idle_grace=0.4, bye_grace=0.2)
        return self.lc

    async def read_event(self, resp: Any) -> tuple[str, Any]:
        name, data = None, None
        while True:
            line = (await asyncio.wait_for(resp.content.readline(), 5)).decode().rstrip("\n")
            if line.startswith("event: "):
                name = line[7:]
            elif line.startswith("data: "):
                data = json.loads(line[6:])
            elif line == "" and name:
                return name, data

    async def test_sse_stream(self) -> None:
        resp = await self.client.get("/api/events")
        self.assertEqual(resp.headers["Content-Type"].split(";")[0], "text/event-stream")
        name, hello = await self.read_event(resp)
        self.assertEqual(name, "hello")
        self.assertTrue(hello["online"])
        self.assertEqual(hello["app"], "ChromaStudio")
        for key in ("tasks", "engine", "vlm", "diagnostics", "styles", "aspects"):
            self.assertIn(key, hello)
        self.assertEqual(self.lc.clients, 1)

        await self.generate_ok("streamed")
        names = []
        while True:
            name, data = await self.read_event(resp)
            names.append(name)
            if name == "task_end":
                break
        self.assertIn("task", names)
        self.assertIn("done", names)
        resp.close()
        await self.wait_for(lambda: self.lc.clients == 0)
        # 所有页面断开超过宽限期 → 应用退出（窗口已关闭）
        reason = await asyncio.wait_for(self.lc.wait(), 3)
        self.assertIn("关闭", reason)

    async def test_bye_beacon_without_header(self) -> None:
        resp = await self.client.post("/api/bye")  # sendBeacon 无法带自定义头
        self.assertEqual(resp.status, 200)
        self.assertFalse(self.lc.exit_event.is_set())  # 还没有页面连上过：不退出

        events = await self.client.get("/api/events")
        await self.read_event(events)
        await self.client.post("/api/bye")
        await asyncio.sleep(0.4)
        self.assertFalse(self.lc.exit_event.is_set())  # 页面仍连着（刷新场景）
        events.close()
        reason = await asyncio.wait_for(self.lc.wait(), 3)
        self.assertTrue(reason)


if __name__ == "__main__":
    unittest.main()
