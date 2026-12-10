"""绘画引擎托管：后台拉起 ComfyUI、热身状态、启动失败 / 意外退出、一键重启、关闭。"""

from __future__ import annotations

import asyncio
import socket
import sys
import tempfile
import unittest
from pathlib import Path

from chromastudio import launcher
from chromastudio.config import parse_config
from chromastudio.engine import Engine


class StubProcess:
    """模拟 ComfyUIProcess：start() 后经过 ready_after 次存活探测才就绪。"""

    def __init__(self, *, fail_start: Exception | None = None, crash_code: int | None = None):
        self.fail_start = fail_start
        self.crash_code = crash_code
        self.started = False
        self.exit_code: int | None = None
        self.starts = 0
        self.stops = 0

    @property
    def running(self) -> bool:
        return self.started and self.exit_code is None

    def start(self) -> list[str]:
        if self.fail_start:
            raise self.fail_start
        self.started = True
        self.exit_code = None
        self.starts += 1
        if self.crash_code is not None:
            self.exit_code = self.crash_code
        return ["python", "main.py"]

    def stop(self, timeout: float = 15.0) -> None:
        self.stops += 1
        if self.started and self.exit_code is None:
            self.exit_code = 0

    def log_tail(self, lines: int = 20) -> str:
        return "CUDA out of memory"


def config(**kw):
    values = {"comfyui_dir": "C:/AI/ComfyUI", "comfyui_url": "http://127.0.0.1:8188"}
    values.update(kw)
    return parse_config(values)


class EngineTest(unittest.IsolatedAsyncioTestCase):
    def make(self, process: StubProcess | None = None, *, alive_after: int | None = 2,
             already_running: bool = False, **cfg) -> Engine:
        self.process = process or StubProcess()
        self.changes: list[str] = []
        probes = {"n": 0}

        def alive() -> bool:
            if already_running:
                return True
            if not self.process.running or alive_after is None:
                return False
            probes["n"] += 1
            return probes["n"] > alive_after

        engine = Engine(config(**cfg), process=self.process,  # type: ignore[arg-type]
                        on_change=lambda snap: self.changes.append(snap["state"]), alive=alive)
        engine.poll_interval = 0.01
        self.addAsyncCleanup(engine.stop)
        return engine

    async def settle(self, engine: Engine, *states: str, timeout: float = 3.0) -> None:
        deadline = asyncio.get_running_loop().time() + timeout
        while engine.state not in states:
            if asyncio.get_running_loop().time() > deadline:
                self.fail(f"引擎状态停留在 {engine.state}，期望 {states}")
            await asyncio.sleep(0.01)

    async def test_starts_in_background_and_becomes_ready(self) -> None:
        engine = self.make()
        self.assertEqual(engine.snapshot()["state"], "idle")
        engine.start_background()
        await self.settle(engine, "ready")
        self.assertEqual(self.changes[:2], ["starting", "ready"])
        snap = engine.snapshot()
        self.assertTrue(snap["managed"])
        self.assertTrue(snap["can_restart"])
        self.assertIsNotNone(snap["ready_after"])
        self.assertEqual(snap["log_tail"], "")
        await engine.stop()
        self.assertEqual(engine.state, "stopped")
        self.assertGreaterEqual(self.process.stops, 1)
        self.assertIsNotNone(self.process.exit_code)

    async def test_existing_comfyui_is_left_alone(self) -> None:
        engine = self.make(already_running=True)
        engine.start_background()
        await self.settle(engine, "external")
        self.assertFalse(engine.managed)
        self.assertEqual(self.process.starts, 0)
        await engine.stop()
        self.assertEqual(self.process.stops, 0)  # 不是我们启动的，不关闭
        self.assertEqual(engine.state, "external")

    async def test_unmanaged_without_dir_or_remote(self) -> None:
        engine = self.make(comfyui_dir="")
        engine.start_background()
        await self.settle(engine, "unmanaged")
        self.assertIn("comfyui_dir", engine.message)
        self.assertFalse(engine.snapshot()["can_restart"])

        remote = self.make(comfyui_url="http://192.0.2.10:8188")
        remote.start_background()
        await self.settle(remote, "unmanaged")
        self.assertIn("非本机", remote.message)

    async def test_launch_error_is_reported(self) -> None:
        engine = self.make(StubProcess(fail_start=launcher.LaunchError("找不到 main.py")))
        engine.start_background()
        await self.settle(engine, "failed")
        self.assertIn("找不到 main.py", engine.message)

    async def test_crash_during_startup_shows_log_tail(self) -> None:
        engine = self.make(StubProcess(crash_code=1))
        engine.start_background()
        await self.settle(engine, "failed")
        self.assertIn("退出码 1", engine.message)
        self.assertIn("CUDA out of memory", engine.snapshot()["log_tail"])

    async def test_startup_timeout(self) -> None:
        engine = self.make(alive_after=None)
        engine.startup_timeout = 0.1
        engine.start_background()
        await self.settle(engine, "failed")
        self.assertIn("秒内没有就绪", engine.message)

    async def test_unexpected_exit_while_ready(self) -> None:
        engine = self.make()
        engine.start_background()
        await self.settle(engine, "ready")
        self.process.exit_code = -9  # 例如显存不足被系统结束
        await self.settle(engine, "failed")
        self.assertIn("意外退出", engine.message)

    async def test_restart_after_failure(self) -> None:
        engine = self.make(StubProcess(crash_code=1))
        engine.start_background()
        await self.settle(engine, "failed")
        self.process.crash_code = None
        snap = await engine.restart()
        self.assertIn(snap["state"], ("idle", "failed", "starting", "ready"))
        await self.settle(engine, "ready")
        self.assertEqual(self.process.starts, 2)

    async def test_restart_while_ready_stops_first(self) -> None:
        engine = self.make()
        engine.start_background()
        await self.settle(engine, "ready")
        await engine.restart()
        await self.settle(engine, "ready")
        self.assertEqual(self.process.starts, 2)
        self.assertGreaterEqual(self.process.stops, 1)


class RealProcessTest(unittest.IsolatedAsyncioTestCase):
    """用真实的“假 ComfyUI”子进程走完 后台拉起 → 就绪 → 关闭（释放端口）。"""

    async def test_real_comfyui_process(self) -> None:
        from tests.test_launcher import FAKE_COMFY_MAIN

        with tempfile.TemporaryDirectory() as tmp:
            comfy = Path(tmp) / "ComfyUI"
            comfy.mkdir()
            (comfy / "main.py").write_text(FAKE_COMFY_MAIN)
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
            cfg = parse_config({"comfyui_dir": str(comfy), "comfyui_python": sys.executable,
                                "comfyui_url": f"http://127.0.0.1:{port}"})
            process = launcher.ComfyUIProcess(cfg, log_path=Path(tmp) / "comfyui.log")
            engine = Engine(cfg, process=process)
            engine.poll_interval = 0.1
            try:
                engine.start_background()
                for _ in range(300):
                    if engine.state in ("ready", "failed"):
                        break
                    await asyncio.sleep(0.05)
                self.assertEqual(engine.state, "ready", engine.message)
                self.assertTrue(launcher.comfyui_alive(cfg.comfyui_url))
            finally:
                await engine.stop()
            self.assertEqual(engine.state, "stopped")
            self.assertIsNotNone(process.exit_code)
            self.assertFalse(launcher.comfyui_alive(cfg.comfyui_url, timeout=0.5))


if __name__ == "__main__":
    unittest.main()
