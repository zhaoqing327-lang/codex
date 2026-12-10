"""本地理解引擎（llama-server）：命令行参数、请求拼装、输出清洗、真实进程的按需启停。"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import socket
import sys
import tempfile
import time
import unittest
from pathlib import Path

from aiohttp import web
from PIL import Image

from chromastudio import procutil
from chromastudio.config import parse_config
from chromastudio.imaging import to_vlm_jpeg
from chromastudio.vlm import (
    SYSTEM_DESCRIBE,
    SYSTEM_EDIT,
    SYSTEM_TXT2IMG,
    RewriteRequest,
    VLMError,
    VLMServer,
    build_messages,
    build_payload,
    clean_output,
)

FAKE_LLAMA = Path(__file__).resolve().parent / "fake_llama.py"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def vlm_config(tmp: Path, port: int, **overrides):
    for name in ("model.gguf", "mmproj.gguf"):
        (tmp / name).write_bytes(b"gguf")
    section = {
        "enabled": True,
        "url": f"http://127.0.0.1:{port}",
        "server_bin": sys.executable,  # 任意存在的可执行文件；实际命令由 ScriptVLM 替换
        "model": str(tmp / "model.gguf"),
        "mmproj": str(tmp / "mmproj.gguf"),
        "startup_timeout": 30,
    }
    section.update(overrides)
    return parse_config({"vlm": section}).vlm


class ScriptVLM(VLMServer):
    """用 tests/fake_llama.py 代替 llama-server.exe，其余参数原样传入。"""

    script: Path = FAKE_LLAMA
    extra: tuple[str, ...] = ()

    def build_command(self) -> list[str]:
        command = super().build_command()
        return [sys.executable, str(self.script), *command[1:], *self.extra]


def photo_bytes(size=(1600, 1000), fmt="PNG") -> bytes:
    im = Image.new("RGB", size, (90, 140, 200))
    out = io.BytesIO()
    im.save(out, fmt)
    return out.getvalue()


# ---- 纯函数 --------------------------------------------------------------------------


class CommandTest(unittest.TestCase):
    def test_build_command_matches_spec(self) -> None:
        config = parse_config({"vlm": {
            "server_bin": "Z:/ChromaStudio/vlm/bin/llama-server.exe",
            "model": "Z:/ChromaStudio/vlm/models/Huihui-Qwen3-VL-4B-Instruct-abliterated-Q5_K_M.gguf",
            "mmproj": "Z:/ChromaStudio/vlm/models/mmproj-F16.gguf"}}).vlm
        self.assertEqual(VLMServer(config).build_command(), [
            "Z:/ChromaStudio/vlm/bin/llama-server.exe",
            "-m", "Z:/ChromaStudio/vlm/models/Huihui-Qwen3-VL-4B-Instruct-abliterated-Q5_K_M.gguf",
            "--mmproj", "Z:/ChromaStudio/vlm/models/mmproj-F16.gguf",
            "--host", "127.0.0.1", "--port", "8189", "-ngl", "99", "-c", "4096",
        ])

    def test_extra_args_and_custom_values(self) -> None:
        config = parse_config({"vlm": {"server_bin": "s", "model": "m", "mmproj": "p",
                                       "url": "http://127.0.0.1:9000", "gpu_layers": 20,
                                       "ctx_size": 8192, "extra_args": ["--flash-attn", "on"]}}).vlm
        command = VLMServer(config).build_command()
        self.assertEqual(command[command.index("--port") + 1], "9000")
        self.assertEqual(command[command.index("-ngl") + 1], "20")
        self.assertEqual(command[command.index("-c") + 1], "8192")
        self.assertEqual(command[-2:], ["--flash-attn", "on"])

    def test_availability(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ok = VLMServer(vlm_config(tmp_path, 8189))
            self.assertEqual(ok.availability(), (True, ""))

            disabled = VLMServer(vlm_config(tmp_path, 8189, enabled=False))
            self.assertFalse(disabled.availability()[0])
            self.assertIn("vlm.enabled", disabled.availability()[1])

            unset = VLMServer(vlm_config(tmp_path, 8189, mmproj=""))
            self.assertIn("vlm.mmproj", unset.availability()[1])

            missing = VLMServer(vlm_config(tmp_path, 8189, model=str(tmp_path / "nope.gguf")))
            available, reason = missing.availability()
            self.assertFalse(available)
            self.assertIn("nope.gguf", reason)


class MessagesTest(unittest.TestCase):
    def test_txt2img_is_text_only(self) -> None:
        messages = build_messages(RewriteRequest("雪地里的红狐狸，黄昏"))
        self.assertEqual(messages[0], {"role": "system", "content": SYSTEM_TXT2IMG})
        self.assertEqual(messages[1]["role"], "user")
        self.assertIsInstance(messages[1]["content"], str)
        self.assertIn("雪地里的红狐狸", messages[1]["content"])
        with self.assertRaises(VLMError):
            build_messages(RewriteRequest("   "))

    def _image_part(self, messages) -> bytes:
        content = messages[1]["content"]
        self.assertIsInstance(content, list)
        image = next(p for p in content if p["type"] == "image_url")
        url = image["image_url"]["url"]
        self.assertTrue(url.startswith("data:image/jpeg;base64,"))
        return base64.b64decode(url.split(",", 1)[1])

    def test_edit_sends_base64_jpeg_and_instruction(self) -> None:
        jpeg, size = to_vlm_jpeg(photo_bytes())
        self.assertLessEqual(max(size), 768)
        messages = build_messages(RewriteRequest("把天空改成黄昏", mode="img2img", image_jpeg=jpeg))
        self.assertEqual(messages[0]["content"], SYSTEM_EDIT)
        self.assertEqual(self._image_part(messages), jpeg)
        text = next(p for p in messages[1]["content"] if p["type"] == "text")["text"]
        self.assertIn("把天空改成黄昏", text)

    def test_inpaint_mentions_region(self) -> None:
        jpeg, _ = to_vlm_jpeg(photo_bytes((400, 300)))
        messages = build_messages(RewriteRequest(
            "换成一只猫", mode="inpaint", image_jpeg=jpeg, region="the upper right of the image"))
        self.assertIn("Only the area the user painted over", messages[0]["content"])
        text = messages[1]["content"][1]["text"]
        self.assertIn("换成一只猫", text)
        self.assertIn("upper right", text)
        # 不写指令的局部重绘：自然补全被涂抹区域
        blank = build_messages(RewriteRequest("", mode="inpaint", image_jpeg=jpeg, region="x"))
        self.assertIn("blends seamlessly", blank[1]["content"][1]["text"])

    def test_image_without_instruction_describes(self) -> None:
        jpeg, _ = to_vlm_jpeg(photo_bytes((300, 300)))
        messages = build_messages(RewriteRequest("", mode="img2img", image_jpeg=jpeg))
        self.assertEqual(messages[0]["content"], SYSTEM_DESCRIBE)

    def test_payload(self) -> None:
        payload = build_payload(RewriteRequest("一只猫"))
        self.assertFalse(payload["stream"])
        self.assertEqual(payload["chat_template_kwargs"], {"enable_thinking": False})
        self.assertLessEqual(payload["temperature"], 0.5)
        json.dumps(payload, ensure_ascii=False)  # 可直接序列化

    def test_system_prompts_forbid_extras(self) -> None:
        for system in (SYSTEM_TXT2IMG, SYSTEM_EDIT, SYSTEM_DESCRIBE):
            self.assertIn("Output ONLY the final English description", system)
            self.assertIn("no quotation marks", system)
        self.assertIn("Never use editing words", SYSTEM_EDIT)


class CleanOutputTest(unittest.TestCase):
    def test_plain_text_is_kept(self) -> None:
        text = "A red fox standing in deep snow at golden hour, soft rim light."
        self.assertEqual(clean_output(text), text)

    def test_strips_thinking_labels_quotes_and_markdown(self) -> None:
        cases = {
            "<think>The user wants a fox.</think>\nA red fox in snow.": "A red fox in snow.",
            "planning...</think>A red fox in snow.": "A red fox in snow.",
            "Prompt: A red fox in snow.": "A red fox in snow.",
            "**Final Prompt:** \"A red fox in snow.\"": "A red fox in snow.",
            "Sure! Here is the description:\nA red fox in snow.": "A red fox in snow.",
            "Here's the English prompt: “A red fox in snow.”": "A red fox in snow.",
            "```\nA red fox in snow.\n```": "A red fox in snow.",
            "Description: 'A red fox\nin snow.'": "A red fox in snow.",
            "- A red fox in snow.": "A red fox in snow.",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(clean_output(raw), expected)

    def test_unclosed_think_and_stray_cjk(self) -> None:
        self.assertEqual(clean_output("A cat on a sofa.<think>hmm"), "A cat on a sofa.")
        # 少量夹杂的中文（含全角括号）直接剔除
        self.assertEqual(clean_output("A cat（猫） on a sofa."), "A cat on a sofa.")

    def test_rejects_empty_or_chinese(self) -> None:
        with self.assertRaises(VLMError) as ctx:
            clean_output("<think>only thinking</think>")
        self.assertEqual(ctx.exception.code, "vlm_empty")
        with self.assertRaises(VLMError) as ctx:
            clean_output("一只在雪地里的红色狐狸，黄昏的光线")
        self.assertEqual(ctx.exception.code, "vlm_not_english")

    def test_long_output_is_trimmed_at_sentence(self) -> None:
        text = ("A quiet harbor at dawn with fishing boats. " * 80).strip()
        cleaned = clean_output(text)
        self.assertLessEqual(len(cleaned), 1500)
        self.assertTrue(cleaned.endswith("."))


# ---- 真实进程 ------------------------------------------------------------------------


class ProcessTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)  # 最先登记 → 最后执行（先关进程与日志，再删目录）
        self.dir = Path(self.tmp.name)
        self.port = free_port()
        self.record = self.dir / "requests.jsonl"

    def server(self, *extra: str, script: Path = FAKE_LLAMA, **overrides) -> ScriptVLM:
        server = ScriptVLM(vlm_config(self.dir, self.port, **overrides),
                           log_path=self.dir / "logs" / "vlm.log")
        server.script = script
        server.extra = ("--load-delay", "0.4", "--record", str(self.record), *extra)
        server.health_interval = 0.05
        self.addAsyncCleanup(server.close)
        return server

    async def test_start_rewrite_stop_releases_port(self) -> None:
        server = self.server()
        self.assertFalse(procutil.port_open("127.0.0.1", self.port))
        await server.start()
        self.assertTrue(server.running)
        self.assertFalse(server.external)
        self.assertEqual(await server._health(), 200)  # 加载完成后才返回

        jpeg, _ = to_vlm_jpeg(photo_bytes((2000, 1200)))
        text = await server.rewrite(RewriteRequest("把天空改成黄昏", mode="img2img", image_jpeg=jpeg))
        self.assertTrue(text.startswith("A softly lit portrait"))
        self.assertNotIn("<think>", text)
        self.assertNotIn('"', text)
        txt = await server.rewrite(RewriteRequest("一只猫"))
        self.assertTrue(txt.startswith("A vivid illustrated scene"))

        proc = server.proc
        await server.stop()
        self.assertIsNone(server.proc)
        self.assertIsNotNone(proc.poll())  # 进程已彻底退出
        self.assertFalse(procutil.port_open("127.0.0.1", self.port))  # 端口已释放
        self.assertIsNotNone(server.last_stopped_at)

        lines = [json.loads(line) for line in self.record.read_text("utf-8").splitlines()]
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0]["has_image"] and lines[0]["image_mime_jpeg"])
        self.assertEqual(max(lines[0]["image_size"]), 768)
        self.assertFalse(lines[1]["has_image"])
        log_text = (self.dir / "logs" / "vlm.log").read_text("utf-8")
        self.assertIn("-ngl 99", log_text)
        self.assertIn("--mmproj", log_text)

    async def test_restart_after_stop(self) -> None:
        server = self.server()
        for _ in range(2):
            await server.start()
            self.assertTrue(server.running)
            await server.stop()
            self.assertFalse(procutil.port_open("127.0.0.1", self.port))

    async def test_crash_on_startup(self) -> None:
        script = self.dir / "crash.py"
        script.write_text("import sys\nprint('failed to load model', flush=True)\nsys.exit(7)\n")
        server = self.server(script=script)
        with self.assertRaises(VLMError) as ctx:
            await server.start()
        self.assertEqual(ctx.exception.code, "vlm_crashed")
        self.assertIn("7", ctx.exception.message)
        self.assertIn("failed to load model", ctx.exception.message)
        self.assertIsNone(server.proc)

    async def test_startup_timeout_stops_process(self) -> None:
        server = self.server()
        server.extra = ("--load-delay", "60")
        with self.assertRaises(VLMError) as ctx:
            await server.start(timeout=1.0)
        self.assertEqual(ctx.exception.code, "vlm_timeout")
        self.assertIsNone(server.proc)
        self.assertFalse(procutil.port_open("127.0.0.1", self.port))

    async def test_unavailable(self) -> None:
        server = self.server(model=str(self.dir / "missing.gguf"))
        with self.assertRaises(VLMError) as ctx:
            await server.start()
        self.assertEqual(ctx.exception.code, "vlm_unavailable")
        self.assertIsNone(server.proc)


class ExternalServerTest(unittest.IsolatedAsyncioTestCase):
    """端口上已有服务时：健康的 llama-server 直接复用（不关闭它）；其他程序占用则报错。"""

    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.port = free_port()
        self.health_status = 200
        self.chat_reply: tuple[int, dict] = (200, {"choices": [{"message": {
            "content": "<think>x</think>A lighthouse on a cliff."}}]})
        app = web.Application()

        async def health(request: web.Request) -> web.Response:
            return web.json_response({"status": "ok"}, status=self.health_status)

        async def chat(request: web.Request) -> web.Response:
            status, body = self.chat_reply
            return web.json_response(body, status=status)

        app.router.add_get("/health", health)
        app.router.add_post("/v1/chat/completions", chat)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        await web.TCPSite(self.runner, "127.0.0.1", self.port).start()

    async def asyncTearDown(self) -> None:
        await self.runner.cleanup()

    def server(self) -> VLMServer:
        server = VLMServer(vlm_config(self.dir, self.port), log_path=self.dir / "vlm.log")
        self.addAsyncCleanup(server.close)
        return server

    async def test_reuses_running_server(self) -> None:
        server = self.server()
        await server.start()
        self.assertTrue(server.external)
        self.assertIsNone(server.proc)
        self.assertEqual(await server.rewrite(RewriteRequest("灯塔")), "A lighthouse on a cliff.")
        await server.stop()
        self.assertTrue(procutil.port_open("127.0.0.1", self.port))  # 不是我们启动的，不关闭

    async def test_port_busy(self) -> None:
        self.health_status = 404
        with self.assertRaises(VLMError) as ctx:
            await self.server().start()
        self.assertEqual(ctx.exception.code, "vlm_port_busy")

    async def test_chat_errors(self) -> None:
        server = self.server()
        self.chat_reply = (500, {"error": {"message": "image input is not supported"}})
        with self.assertRaises(VLMError) as ctx:
            await server.chat({})
        self.assertEqual(ctx.exception.code, "vlm_no_vision")
        self.chat_reply = (500, {"error": {"message": "boom"}})
        with self.assertRaises(VLMError) as ctx:
            await server.chat({})
        self.assertEqual(ctx.exception.code, "vlm_http_error")
        self.chat_reply = (200, {"unexpected": True})
        with self.assertRaises(VLMError) as ctx:
            await server.chat({})
        self.assertEqual(ctx.exception.code, "vlm_bad_response")
        self.chat_reply = (200, {"choices": [{"message": {"content": [
            {"type": "text", "text": "A boat"}, {"type": "text", "text": "at sea."}]}}]})
        self.assertEqual(await server.chat({}), "A boat at sea.")

    async def test_connection_error(self) -> None:
        server = VLMServer(vlm_config(self.dir, free_port()), log_path=self.dir / "vlm.log")
        self.addAsyncCleanup(server.close)
        with self.assertRaises(VLMError) as ctx:
            await server.chat({})
        self.assertEqual(ctx.exception.code, "vlm_connection")


class KillNowTest(unittest.TestCase):
    def test_kill_now_is_synchronous(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            port = free_port()
            server = ScriptVLM(vlm_config(Path(tmp), port), log_path=Path(tmp) / "vlm.log")
            server.extra = ("--load-delay", "0")
            server._spawn()
            deadline = time.monotonic() + 15
            while not procutil.port_open("127.0.0.1", port) and time.monotonic() < deadline:
                time.sleep(0.05)
            server.kill_now()
            self.assertIsNotNone(server.proc.poll())
            self.assertTrue(procutil.wait_port_closed("127.0.0.1", port, 5))
            asyncio.run(server.close())


if __name__ == "__main__":
    unittest.main()
