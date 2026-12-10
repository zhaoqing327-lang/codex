"""应用生命周期：窗口关闭即退出。

两条互为兜底的信号：

1. **窗口进程**：以独立配置目录启动的 Edge 应用窗口进程退出（用户点了右上角 ×）→ 立即退出；
2. **页面连接**：所有页面的实时连接（SSE）断开超过宽限期 → 退出；页面关闭时还会发送
   ``/api/bye`` 信标缩短等待。刷新页面会在 1 秒内重连，不会误判。

退出后由启动器依次关闭：生成任务 → 本地 VLM → 由我们拉起的 ComfyUI，彻底释放显存。
"""

from __future__ import annotations

import asyncio
import logging
import subprocess
import threading
import time
from typing import Any

log = logging.getLogger("chromastudio.lifecycle")


class Lifecycle:
    def __init__(self, *, exit_when_closed: bool = False, idle_grace: float = 15.0,
                 bye_grace: float = 4.0, handoff_window: float = 4.0):
        self.exit_when_closed = exit_when_closed
        self.idle_grace = idle_grace
        self.bye_grace = bye_grace
        self.handoff_window = handoff_window  # 窗口进程在此时间内退出视为“交给已有实例”，不算关闭
        self.exit_event = asyncio.Event()
        self.reason = ""
        self.clients = 0
        self.armed = False  # 至少有一个页面连上过之后才开始按“无连接”判定
        self._timer: asyncio.Task[None] | None = None

    # ---- 退出 ---------------------------------------------------------------------
    def request_exit(self, reason: str) -> None:
        if not self.exit_event.is_set():
            self.reason = reason
            log.info("准备退出：%s", reason)
            self.exit_event.set()

    async def wait(self) -> str:
        await self.exit_event.wait()
        return self.reason

    # ---- 页面连接 -------------------------------------------------------------------
    def client_connected(self) -> None:
        self.clients += 1
        self.armed = True
        self._cancel_timer()

    def client_disconnected(self) -> None:
        self.clients = max(0, self.clients - 1)
        if self.clients == 0:
            self._schedule(self.idle_grace, "界面窗口已关闭")

    def bye(self) -> None:
        """页面 pagehide 信标：缩短等待；若随后有页面重连（刷新）则不会退出。"""
        if self.armed:
            self._schedule(self.bye_grace, "界面窗口已关闭")

    def _cancel_timer(self) -> None:
        if self._timer is not None and not self._timer.done():
            self._timer.cancel()
        self._timer = None

    def _schedule(self, delay: float, reason: str) -> None:
        if not self.exit_when_closed or not self.armed:
            return
        if self._timer is not None and not self._timer.done():
            # 已有计时：只允许缩短
            if getattr(self._timer, "_cs_deadline", 0) <= time.monotonic() + delay:
                return
            self._timer.cancel()
        self._timer = asyncio.create_task(self._expire(delay, reason))
        self._timer._cs_deadline = time.monotonic() + delay  # type: ignore[attr-defined]

    async def _expire(self, delay: float, reason: str) -> None:
        await asyncio.sleep(delay)
        if self.clients == 0:
            self.request_exit(reason)

    # ---- 窗口进程 -------------------------------------------------------------------
    def watch_process(self, proc: subprocess.Popen[Any] | None,
                      loop: asyncio.AbstractEventLoop | None = None) -> None:
        """在守护线程中等待窗口进程退出（不占用线程池，应用退出时不会被它拖住）。"""
        if proc is None or not self.exit_when_closed:
            return
        loop = loop or asyncio.get_running_loop()
        begin = time.monotonic()

        def wait() -> None:
            try:
                code = proc.wait()
            except Exception:  # noqa: BLE001
                return
            lived = time.monotonic() - begin
            try:
                loop.call_soon_threadsafe(self._on_window_exit, lived, code)
            except RuntimeError:
                pass  # 事件循环已关闭

        threading.Thread(target=wait, name="window-watch", daemon=True).start()

    def _on_window_exit(self, lived: float, code: Any) -> None:
        if lived < self.handoff_window:
            # 浏览器把窗口交给了已在运行的同配置实例：改由页面连接判定
            log.info("窗口进程很快退出（%.1fs，退出码 %s），改用页面连接判断窗口是否关闭", lived, code)
            return
        self.request_exit("应用窗口已关闭")

    async def close(self) -> None:
        self._cancel_timer()
