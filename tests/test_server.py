"""端到端接口测试：ChromaStudio 服务 + 假 ComfyUI（需要 aiohttp）。"""

from __future__ import annotations

import asyncio
import json
import socket
import tempfile
import unittest
from pathlib import Path
from typing import Any, Callable

try:
    import aiohttp
    from aiohttp.test_utils import TestClient, TestServer
except ImportError:  # pragma: no cover - 没有 aiohttp 时跳过
    aiohttp = None  # type: ignore[assignment]

from chromastudio.config import parse_config

if aiohttp is not None:
    from chromastudio.server import STUDIO_KEY, create_app
    from tests.fake_comfyui import FakeComfyUI, encode_png

HEADERS = {"X-ChromaStudio": "1"}


def tiny_png(width: int = 48, height: int = 32) -> bytes:
    return encode_png(width, height, lambda x, y: (x * 5 % 255, y * 7 % 255, 120))


def dead_url() -> str:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{s.getsockname()[1]}"


@unittest.skipIf(aiohttp is None, "需要 aiohttp（ComfyUI 虚拟环境自带）")
class ServerTestCase(unittest.IsolatedAsyncioTestCase):
    comfy_reachable = True

    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.fake = FakeComfyUI(step_delay=0.002)
        self.comfy_server = TestServer(self.fake.make_app())
        await self.comfy_server.start_server()
        comfy_url = str(self.comfy_server.make_url("")).rstrip("/")
        if not self.comfy_reachable:
            comfy_url = dead_url()
        self.config = parse_config({"comfyui_url": comfy_url}, data_dir=Path(self.tmp.name))
        self.app = create_app(self.config)
        self.studio = self.app[STUDIO_KEY]
        self.studio.poll_interval_online = 0.2
        self.studio.poll_interval_offline = 0.1
        self.studio.offline_grace = 1.0
        self.studio.cancel_grace = 2.0
        self.studio.preview_interval = 0.0
        self.events: asyncio.Queue[tuple[str, Any] | None] = self.studio.hub.subscribe()
        self.client = TestClient(TestServer(self.app))
        await self.client.start_server()
        if self.comfy_reachable:
            await self.wait_for(lambda: self.studio.online)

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

    async def next_event(self, *names: str, timeout: float = 5.0) -> tuple[str, Any]:
        """读取事件直到出现指定类型，返回 (类型, 数据)；途中的事件记录在 self.seen。"""
        self.seen = getattr(self, "seen", [])
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                self.fail(f"没有等到事件 {names}，已收到 {[e for e, _ in self.seen]}")
            item = await asyncio.wait_for(self.events.get(), remaining)
            assert item is not None
            self.seen.append(item)
            if item[0] in names:
                return item

    async def generate(self, prompt: str = "a cat", aspect: str = "1:1", *,
                       image: bytes | None = None, denoise: Any = None,
                       headers: dict[str, str] | None = HEADERS) -> tuple[int, dict[str, Any]]:
        form = aiohttp.FormData()
        form.add_field("prompt", prompt)
        form.add_field("aspect", aspect)
        if denoise is not None:
            form.add_field("denoise", str(denoise))
        if image is not None:
            form.add_field("image", image, filename="ref.png", content_type="image/png")
        resp = await self.client.post("/api/generate", data=form, headers=headers or {})
        return resp.status, await resp.json()

    def sent_graph(self, index: int = -1) -> dict[str, Any]:
        return self.fake.prompts[index]["body"]["prompt"]

    @staticmethod
    def nodes(graph: dict[str, Any], class_type: str) -> list[dict[str, Any]]:
        return [n for n in graph.values() if n["class_type"] == class_type]


class BasicApiTest(ServerTestCase):
    async def test_index_and_static(self) -> None:
        resp = await self.client.get("/")
        self.assertEqual(resp.status, 200)
        self.assertIn("ChromaStudio", await resp.text())
        self.assertEqual(resp.headers.get("Cache-Control"), "no-cache")
        for path in ("/static/app.js", "/static/styles.css", "/static/favicon.svg"):
            self.assertEqual((await self.client.get(path)).status, 200, path)

    async def test_status(self) -> None:
        resp = await self.client.get("/api/status")
        data = await resp.json()
        self.assertEqual(data["app"], "ChromaStudio")
        self.assertTrue(data["online"])
        self.assertIsNone(data["job"])
        self.assertEqual([a["key"] for a in data["aspects"]], ["1:1", "2:3", "3:2"])
        self.assertEqual(data["denoise"], {"min": 0.35, "max": 0.9, "default": 0.65})

    async def test_unknown_api_returns_json_error(self) -> None:
        resp = await self.client.get("/api/nope")
        self.assertEqual(resp.status, 404)
        self.assertIn("message", (await resp.json())["error"])

    async def test_websocket_reconnects(self) -> None:
        for ws in list(self.fake.sockets.values()):
            await ws.close()
        await self.wait_for(lambda: not self.studio.online)
        await self.wait_for(lambda: self.studio.online, timeout=8)


class Txt2ImgFlowTest(ServerTestCase):
    async def test_generate_end_to_end(self) -> None:
        status, body = await self.generate("a lighthouse at dusk", "2:3")
        self.assertEqual(status, 202, body)
        job = body["job"]
        self.assertEqual(job["mode"], "txt2img")
        self.assertEqual((job["width"], job["height"]), (832, 1216))

        event, done = await self.next_event("done")
        record = done["record"]
        self.assertEqual(done["job_id"], job["id"])
        self.assertEqual(record["prompt"], "a lighthouse at dusk")
        self.assertEqual(record["mode"], "txt2img")
        self.assertFalse(record["has_reference"])
        self.assertEqual(record["aspect"], "2:3")
        self.assertIsNone(record["reference_url"])

        # 实时进度：百分比单调不减，且经历“正在绘制”阶段
        percents = [d["percent"] for e, d in self.seen if e == "job"]
        self.assertEqual(percents, sorted(percents))
        self.assertIn("正在绘制", {d["stage"] for e, d in self.seen if e == "job"})
        self.assertIsNone(self.studio.job)

        # 发给 ComfyUI 的 Prompt JSON
        sent = self.fake.prompts[-1]["body"]
        self.assertEqual(sent["client_id"], self.studio.comfy.client_id)
        graph = sent["prompt"]
        latent = self.nodes(graph, "EmptySD3LatentImage")[0]["inputs"]
        self.assertEqual((latent["width"], latent["height"], latent["batch_size"]), (832, 1216, 1))
        self.assertEqual(self.nodes(graph, "KSampler")[0]["inputs"]["denoise"], 1.0)
        self.assertEqual(self.nodes(graph, "SaveImage")[0]["inputs"]["filename_prefix"], "ChromaStudio")

        # 历史记录与图片缓存
        history = await (await self.client.get("/api/history")).json()
        self.assertEqual([r["id"] for r in history["items"]], [record["id"]])
        self.assertFalse(history["has_more"])
        image = await self.client.get(record["image_url"])
        self.assertEqual(image.status, 200)
        self.assertTrue((await image.read()).startswith(b"\x89PNG"))
        download = await self.client.get(record["image_url"] + "?download=1")
        self.assertIn("attachment", download.headers.get("Content-Disposition", ""))
        thumb = await self.client.get(record["thumb_url"])
        self.assertEqual(thumb.status, 200)
        cached = list((Path(self.tmp.name) / "images").iterdir())
        self.assertEqual(len(cached), 1)

    async def test_old_comfyui_without_custom_prompt_id(self) -> None:
        self.fake.honor_prompt_id = False
        status, _ = await self.generate("old server")
        self.assertEqual(status, 202)
        await self.next_event("done")

    async def test_preview_frames_are_forwarded(self) -> None:
        self.fake.send_previews = True
        await self.generate("preview please")
        _, preview = await self.next_event("preview")
        self.assertTrue(preview["src"].startswith("data:image/png;base64,"))
        await self.next_event("done")

    async def test_delete_record(self) -> None:
        await self.generate("to be deleted")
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


class Img2ImgFlowTest(ServerTestCase):
    async def test_generate_with_reference(self) -> None:
        status, body = await self.generate("make it winter", image=tiny_png(), denoise=0.2)
        self.assertEqual(status, 202, body)
        self.assertEqual(body["job"]["mode"], "img2img")
        self.assertEqual(body["job"]["denoise"], 0.35)  # 被限制在 0.35 ~ 0.90

        _, done = await self.next_event("done")
        record = done["record"]
        self.assertTrue(record["has_reference"])
        self.assertEqual(record["mode"], "img2img")
        self.assertEqual(record["denoise"], 0.35)
        self.assertIsNotNone(record["reference_url"])
        ref = await self.client.get(record["reference_url"])
        self.assertEqual(ref.status, 200)
        self.assertEqual(await ref.read(), tiny_png())

        # 先上传参考图，再用返回的 name 拼装 LoadImage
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
        status, body = await self.generate("", image=tiny_png())
        self.assertEqual(status, 202, body)
        self.assertEqual(body["job"]["denoise"], 0.65)
        await self.next_event("done")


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

    async def test_bad_aspect(self) -> None:
        status, body = await self.generate("x", aspect="16:9")
        await self.assert_error(status, body, 400, "bad_option")

    async def test_bad_denoise(self) -> None:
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
        resp = await self.client.delete("/api/history/1")
        self.assertEqual(resp.status, 403)

    async def test_foreign_host_is_rejected(self) -> None:
        resp = await self.client.get("/api/status", headers={"Host": "evil.example:7860"})
        self.assertEqual(resp.status, 403)

    async def test_file_names_are_sanitised(self) -> None:
        for path in ("/api/images/..%2Fhistory.sqlite3", "/api/images/.hidden",
                     "/api/refs/missing.png", "/api/thumbs/nope.png"):
            resp = await self.client.get(path)
            self.assertEqual(resp.status, 404, path)

    async def test_bad_history_params(self) -> None:
        resp = await self.client.get("/api/history?limit=abc")
        self.assertEqual(resp.status, 400)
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
        status, body = await self.generate("x")
        self.assertEqual(status, 400)
        self.assertEqual(body["error"]["code"], "prompt_rejected")
        self.assertIn("Chroma1-HD-Q5_K_M.gguf", body["error"]["message"])
        self.assertIsNone(self.studio.job)  # 失败后可以立即重试
        self.fake.fail_prompt = None
        status, _ = await self.generate("retry")
        self.assertEqual(status, 202)
        await self.next_event("done")

    async def test_out_of_memory_during_execution(self) -> None:
        self.fake.fail_execution = {"node_type": "KSampler",
                                    "exception_type": "torch.OutOfMemoryError",
                                    "exception_message": "CUDA out of memory."}
        status, body = await self.generate("big")
        self.assertEqual(status, 202, body)
        _, failed = await self.next_event("failed")
        self.assertEqual(failed["job_id"], body["job"]["id"])
        self.assertIn("显存不足", failed["message"])
        self.assertIsNone(self.studio.job)
        history = await (await self.client.get("/api/history")).json()
        self.assertEqual(history["items"], [])

    async def test_job_lost_after_comfyui_restart(self) -> None:
        self.fake.hold = True
        status, _ = await self.generate("lost")
        self.assertEqual(status, 202)
        await self.wait_for(lambda: self.fake.running is not None)
        self.fake.forget = True
        _, failed = await self.next_event("failed", timeout=8)
        self.assertIn("消失", failed["message"])


class StopTest(ServerTestCase):
    async def test_busy_and_stop_running_job(self) -> None:
        self.fake.hold = True
        status, body = await self.generate("long one")
        self.assertEqual(status, 202)
        job_id = body["job"]["id"]
        await self.wait_for(lambda: self.fake.running is not None)

        status, busy = await self.generate("second")
        self.assertEqual(status, 409)
        self.assertEqual(busy["error"]["code"], "busy")

        resp = await self.client.post("/api/stop", headers=HEADERS)
        self.assertEqual(resp.status, 200)
        self.assertEqual((await resp.json())["job"]["status"], "stopping")
        _, cancelled = await self.next_event("cancelled")
        self.assertEqual(cancelled["job_id"], job_id)
        prompt_id = self.fake.prompts[-1]["prompt_id"]
        self.assertIn({"prompt_id": prompt_id}, self.fake.interrupt_calls)
        self.assertIsNone(self.studio.job)

        stop_again = await self.client.post("/api/stop", headers=HEADERS)
        self.assertIsNone((await stop_again.json())["job"])

    async def test_stop_pending_job_removes_it_from_queue(self) -> None:
        # 其他客户端占用 ComfyUI，我们的任务处于排队状态
        self.fake.hold = True
        async with aiohttp.ClientSession() as session:
            other = {"prompt": {"1": {"class_type": "KSampler", "inputs": {"seed": 1, "steps": 1}}},
                     "client_id": "someone-else"}
            async with session.post(str(self.comfy_server.make_url("/prompt")), json=other) as r:
                self.assertEqual(r.status, 200)
        await self.wait_for(lambda: self.fake.running is not None)
        status, body = await self.generate("queued")
        self.assertEqual(status, 202)
        await self.client.post("/api/stop", headers=HEADERS)
        await self.next_event("cancelled")
        self.assertIn(self.fake.prompts[-1]["prompt_id"], self.fake.deleted)
        self.assertEqual(self.fake.interrupt_calls, [])  # 没有误停别人的任务


class OfflineTest(ServerTestCase):
    comfy_reachable = False

    async def test_generate_when_comfyui_is_down(self) -> None:
        status_resp = await (await self.client.get("/api/status")).json()
        self.assertFalse(status_resp["online"])
        status, body = await self.generate("x")
        self.assertEqual(status, 503)
        self.assertEqual(body["error"]["code"], "comfyui_offline")
        self.assertIn("ComfyUI", body["error"]["message"])
        self.assertIsNone(self.studio.job)


class EventStreamTest(ServerTestCase):
    async def test_sse_stream(self) -> None:
        resp = await self.client.get("/api/events")
        self.assertEqual(resp.headers["Content-Type"].split(";")[0], "text/event-stream")

        async def read_event() -> tuple[str, Any]:
            name, data = None, None
            while True:
                line = (await asyncio.wait_for(resp.content.readline(), 5)).decode().rstrip("\n")
                if line.startswith("event: "):
                    name = line[7:]
                elif line.startswith("data: "):
                    data = json.loads(line[6:])
                elif line == "" and name:
                    return name, data

        name, hello = await read_event()
        self.assertEqual(name, "hello")
        self.assertTrue(hello["online"])
        self.assertEqual(hello["app"], "ChromaStudio")

        await self.generate("streamed")
        names = []
        while True:
            name, data = await read_event()
            names.append(name)
            if name == "done":
                self.assertEqual(data["record"]["prompt"], "streamed")
                break
        self.assertIn("job", names)
        resp.close()


if __name__ == "__main__":
    unittest.main()
