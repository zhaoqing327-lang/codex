"""绘画引擎（ComfyUI）托管：后台拉起、热身状态、意外退出检测与一键重启。

界面窗口在 1~2 秒内打开，ComfyUI 在后台启动；界面通过 ``engine`` 状态展示纸面加载动画、
启动失败原因与日志末尾，无需任何命令行窗口。
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Callable

from . import launcher
from .config import AppConfig

log = logging.getLogger("chromastudio.engine")

# idle：尚未开始；external：已有 ComfyUI 在运行（不归我们管理）；starting：正在启动；
# ready：由我们启动且已就绪；failed：启动失败 / 意外退出；unmanaged：未运行且无法自动启动；
# stopped：已关闭
STATES = ("idle", "external", "starting", "ready", "failed", "unmanaged", "stopped")


class Engine:
    def __init__(self, config: AppConfig, *, process: launcher.ComfyUIProcess | None = None,
                 on_change: Callable[[dict[str, Any]], None] | None = None,
                 alive: Callable[[], bool] | None = None):
        self.config = config
        self.process = process or launcher.ComfyUIProcess(config)
        self.on_change = on_change
        self._alive = alive or (lambda: launcher.comfyui_alive(config.comfyui_url, timeout=1.5))
        self.state = "idle"
        self.message = ""
        self.log_tail = ""
        self.started_at: float | None = None
        self.ready_after: float | None = None
        self.poll_interval = 1.0
        self.startup_timeout = 600.0
        self._task: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()

    # ---- 状态 -------------------------------------------------------------------
    @property
    def managed(self) -> bool:
        return self.process.started

    def snapshot(self) -> dict[str, Any]:
        elapsed = None
        if self.started_at is not None and self.state == "starting":
            elapsed = round(time.monotonic() - self.started_at, 1)
        return {
            "state": self.state,
            "message": self.message,
            "log_tail": self.log_tail if self.state == "failed" else "",
            "managed": self.managed,
            "elapsed": elapsed,
            "ready_after": self.ready_after,
            "can_restart": self.state in ("failed", "stopped", "unmanaged", "ready")
            and bool(self.config.comfyui_dir) and launcher.is_loopback(self.config.comfyui_host),
        }

    def _set(self, state: str, message: str = "", log_tail: str = "") -> None:
        changed = (state, message) != (self.state, self.message)
        self.state, self.message, self.log_tail = state, message, log_tail
        if changed:
            log.info("绘画引擎：%s %s", state, message)
            if self.on_change is not None:
                try:
                    self.on_change(self.snapshot())
                except Exception:  # noqa: BLE001
                    log.debug("引擎状态回调失败", exc_info=True)

    async def _is_alive(self) -> bool:
        return await asyncio.to_thread(self._alive)

    # ---- 启动 / 监控 ----------------------------------------------------------------
    def start_background(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._start_and_watch(), name="engine")

    async def _start_and_watch(self) -> None:
        async with self._lock:
            ok = await self._start()
        if ok and self.process.started:
            await self._watch()

    async def _start(self) -> bool:
        cfg = self.config
        if await self._is_alive():
            self._set("external", "已连接正在运行的 ComfyUI。")
            return False
        if not launcher.is_loopback(cfg.comfyui_host):
            self._set("unmanaged", f"ComfyUI（{cfg.comfyui_url}）未响应；非本机地址，无法自动启动。")
            return False
        if not cfg.comfyui_dir:
            self._set("unmanaged", "ComfyUI 未运行，且 config.json 未配置 comfyui_dir，"
                                   "请先手动启动 ComfyUI。")
            return False
        try:
            command = await asyncio.to_thread(self.process.start)
        except (launcher.LaunchError, OSError) as exc:
            self._set("failed", f"无法启动绘画引擎：{exc}")
            return False
        log.info("后台启动 ComfyUI：%s", " ".join(command))
        self.started_at = time.monotonic()
        self._set("starting", "正在唤醒绘画引擎…")
        deadline = self.started_at + self.startup_timeout
        while True:
            if await self._is_alive():
                self.ready_after = round(time.monotonic() - self.started_at, 1)
                self._set("ready", f"绘画引擎已就绪（用时 {self.ready_after:.0f} 秒）。")
                return True
            code = self.process.exit_code
            if code is not None:
                tail = await asyncio.to_thread(self.process.log_tail, 15)
                await asyncio.to_thread(self.process.stop)
                self._set("failed", f"绘画引擎启动失败（退出码 {code}）。", tail)
                return False
            if time.monotonic() >= deadline:
                self._set("failed", f"绘画引擎在 {int(self.startup_timeout)} 秒内没有就绪，"
                                    "请查看 logs/comfyui.log。",
                          await asyncio.to_thread(self.process.log_tail, 15))
                return False
            await asyncio.sleep(self.poll_interval)

    async def _watch(self) -> None:
        """监控由我们启动的 ComfyUI：意外退出时提示并允许一键重启。"""
        while self.state == "ready":
            await asyncio.sleep(max(1.0, self.poll_interval * 2))
            code = self.process.exit_code
            if code is not None and self.state == "ready":
                tail = await asyncio.to_thread(self.process.log_tail, 15)
                await asyncio.to_thread(self.process.stop)
                self._set("failed", f"绘画引擎意外退出（退出码 {code}），可能是显存或内存不足。", tail)
                return

    async def restart(self) -> dict[str, Any]:
        if self._task is not None and not self._task.done():
            if self.state == "starting":
                return self.snapshot()
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        async with self._lock:
            if self.process.running:
                self._set("starting", "正在重启绘画引擎…")
                await asyncio.to_thread(self.process.stop)
        self.start_background()
        await asyncio.sleep(0)
        return self.snapshot()

    async def stop(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        if self.process.started and self.process.exit_code is None:
            log.info("正在关闭由 ChromaStudio 启动的 ComfyUI…")
            await asyncio.to_thread(self.process.stop)
            log.info("ComfyUI 已关闭。")
        if self.state in ("starting", "ready"):
            self._set("stopped", "绘画引擎已关闭。")
