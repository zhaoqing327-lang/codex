"""应用生命周期：关闭窗口即退出（窗口进程退出 / 页面连接全部断开 / bye 信标）。"""

from __future__ import annotations

import asyncio
import subprocess
import sys
import unittest

from chromastudio.lifecycle import Lifecycle


def fast(**kw) -> Lifecycle:
    params = {"exit_when_closed": True, "idle_grace": 0.3, "bye_grace": 0.1,
              "handoff_window": 0.5}
    params.update(kw)
    return Lifecycle(**params)


class ConnectionTest(unittest.IsolatedAsyncioTestCase):
    async def test_exits_after_last_client_leaves(self) -> None:
        life = fast()
        life.client_connected()
        life.client_disconnected()
        self.assertFalse(life.exit_event.is_set())
        reason = await asyncio.wait_for(life.wait(), 2)
        self.assertEqual(reason, "界面窗口已关闭")

    async def test_reload_reconnect_cancels_exit(self) -> None:
        life = fast()
        life.client_connected()
        life.client_disconnected()
        await asyncio.sleep(0.1)
        life.client_connected()  # 刷新页面：1 秒内重连
        await asyncio.sleep(0.5)
        self.assertFalse(life.exit_event.is_set())
        await life.close()

    async def test_multiple_windows(self) -> None:
        life = fast()
        life.client_connected()
        life.client_connected()
        life.client_disconnected()
        await asyncio.sleep(0.5)
        self.assertFalse(life.exit_event.is_set())  # 还有一个窗口
        life.client_disconnected()
        await asyncio.wait_for(life.wait(), 2)

    async def test_bye_shortens_wait(self) -> None:
        life = fast(idle_grace=30)
        life.client_connected()
        life.bye()
        life.client_disconnected()
        await asyncio.wait_for(life.wait(), 1)

    async def test_bye_then_reconnect_does_not_exit(self) -> None:
        life = fast()
        life.client_connected()
        life.bye()
        life.client_disconnected()
        life.client_connected()
        await asyncio.sleep(0.4)
        self.assertFalse(life.exit_event.is_set())
        await life.close()

    async def test_not_armed_before_first_page(self) -> None:
        life = fast()
        life.bye()
        life.client_disconnected()
        await asyncio.sleep(0.4)
        self.assertFalse(life.exit_event.is_set())
        self.assertEqual(life.clients, 0)

    async def test_keep_running_never_exits(self) -> None:
        life = fast(exit_when_closed=False)
        life.client_connected()
        life.client_disconnected()
        life.bye()
        await asyncio.sleep(0.4)
        self.assertFalse(life.exit_event.is_set())

    async def test_request_exit_keeps_first_reason(self) -> None:
        life = fast()
        life.request_exit("first")
        life.request_exit("second")
        self.assertEqual(await life.wait(), "first")


class WindowProcessTest(unittest.IsolatedAsyncioTestCase):
    def spawn(self, seconds: float) -> subprocess.Popen:
        proc = subprocess.Popen([sys.executable, "-c", f"import time; time.sleep({seconds})"])
        self.addCleanup(proc.wait, 10)
        return proc

    async def test_window_close_exits_immediately(self) -> None:
        life = fast(idle_grace=60, handoff_window=0.2)
        life.watch_process(self.spawn(0.6))
        reason = await asyncio.wait_for(life.wait(), 10)
        self.assertEqual(reason, "应用窗口已关闭")

    async def test_quick_exit_is_handoff_not_close(self) -> None:
        """浏览器把窗口交给已运行的实例时，启动的进程会立刻退出：不能误判为关闭。"""
        life = fast(handoff_window=5)
        life.watch_process(self.spawn(0))
        await asyncio.sleep(1.0)
        self.assertFalse(life.exit_event.is_set())

    async def test_none_or_keep_running_is_ignored(self) -> None:
        life = fast()
        life.watch_process(None)
        keep = fast(exit_when_closed=False, handoff_window=0)
        keep.watch_process(self.spawn(0))
        await asyncio.sleep(0.5)
        self.assertFalse(keep.exit_event.is_set())


if __name__ == "__main__":
    unittest.main()
