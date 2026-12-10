"""桌面应用：快捷方式脚本、应用图标、Windows 无黑框进程标志与作业对象兜底。"""

from __future__ import annotations

import base64
import io
import os
import struct
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from chromastudio import procutil, shortcut

ROOT = Path(__file__).resolve().parent.parent


class ShortcutScriptTest(unittest.TestCase):
    def test_create_script(self) -> None:
        target = Path("C:/AI/ComfyUI/.venv/Scripts/pythonw.exe")
        script = shortcut.build_script(target)
        self.assertIn("WScript.Shell", script)
        self.assertIn("GetFolderPath('Desktop')", script)
        self.assertIn("GetFolderPath('Programs')", script)
        self.assertIn(f"$lnk.TargetPath = '{target}'", script)
        self.assertIn("app_launcher.pyw", script)
        self.assertIn("chromastudio.ico,0", script)
        self.assertIn("ChromaStudio.lnk", script)
        self.assertTrue(script.endswith("\r\n"))

    def test_remove_script(self) -> None:
        script = shortcut.build_script(Path("x"), remove=True)
        self.assertIn("Remove-Item", script)
        self.assertNotIn("CreateShortcut", script)

    def test_quotes_are_escaped(self) -> None:
        script = shortcut.build_script(Path("C:/O'Neil/张三/pythonw.exe"))
        self.assertIn("'C:/O''Neil/张三/pythonw.exe'", script)

    def test_encoded_command_is_utf16le(self) -> None:
        script = "Write-Output '中文路径'\r\n"
        encoded = shortcut.encode_script(script)
        self.assertEqual(base64.b64decode(encoded).decode("utf-16-le"), script)

    def test_resolve_target_prefers_pythonw(self) -> None:
        with mock.patch("chromastudio.launcher.resolve_comfyui_python",
                        return_value=Path("C:/venv/Scripts/python.exe")), \
                mock.patch("chromastudio.launcher.windowless_python",
                           side_effect=lambda p: Path(p).with_name("pythonw.exe")):
            self.assertEqual(shortcut.resolve_target(), Path("C:/venv/Scripts/pythonw.exe"))

    def test_print_mode(self) -> None:
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        out = subprocess.run([sys.executable, "-m", "chromastudio.shortcut", "--print"],
                             cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                             timeout=30, env=env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("CreateShortcut", out.stdout)

    def test_non_windows_refuses(self) -> None:
        with mock.patch.object(shortcut.procutil, "IS_WINDOWS", False), \
                mock.patch("builtins.print"):
            self.assertEqual(shortcut.run(), 1)


class IconTest(unittest.TestCase):
    def test_ico_contains_all_sizes(self) -> None:
        data = (ROOT / "assets" / "chromastudio.ico").read_bytes()
        reserved, kind, count = struct.unpack("<HHH", data[:6])
        self.assertEqual((reserved, kind), (0, 1))
        sizes = set()
        for i in range(count):
            width, height = struct.unpack("<BB", data[6 + 16 * i: 8 + 16 * i])
            sizes.add((width or 256, height or 256))
        for size in (16, 24, 32, 48, 64, 128, 256):
            self.assertIn((size, size), sizes)
        with Image.open(io.BytesIO(data)) as icon:
            self.assertEqual(icon.format, "ICO")

    def test_window_icons(self) -> None:
        with Image.open(ROOT / "web" / "icon-256.png") as png:
            self.assertEqual(png.size, (256, 256))
        svg = (ROOT / "web" / "favicon.svg").read_text(encoding="utf-8")
        self.assertIn("<svg", svg)
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn("favicon.svg", html)
        self.assertIn("icon-256.png", html)


class ProcessFlagsTest(unittest.TestCase):
    def test_windows_background_flags(self) -> None:
        with mock.patch.object(procutil, "IS_WINDOWS", True):
            hidden = procutil.child_creationflags(hidden=True)
            self.assertTrue(hidden & procutil.CREATE_NO_WINDOW)
            self.assertTrue(hidden & procutil.CREATE_NEW_PROCESS_GROUP)
            visible = procutil.child_creationflags(hidden=False)
            self.assertFalse(visible & procutil.CREATE_NO_WINDOW)
            # pythonw.exe（无控制台）运行时自动隐藏子进程窗口
            with mock.patch.object(procutil, "has_console", return_value=False):
                self.assertTrue(procutil.child_creationflags() & procutil.CREATE_NO_WINDOW)
            self.assertEqual(procutil.popen_background_kwargs(hidden=True),
                             {"creationflags": hidden})

    def test_posix_background_kwargs(self) -> None:
        with mock.patch.object(procutil, "IS_WINDOWS", False):
            self.assertEqual(procutil.child_creationflags(hidden=True), 0)
            self.assertEqual(procutil.popen_background_kwargs(), {"start_new_session": True})

    def test_flag_values(self) -> None:
        self.assertEqual(procutil.CREATE_NO_WINDOW, 0x08000000)
        self.assertEqual(procutil.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE, 0x2000)
        self.assertEqual(procutil.CREATE_BREAKAWAY_FROM_JOB, 0x01000000)

    def test_job_object(self) -> None:
        if not procutil.IS_WINDOWS:  # Linux / macOS 依靠进程组信号清理
            self.assertFalse(procutil.enable_kill_on_close())
            self.assertFalse(procutil.self_in_job())
            return
        # Windows：把测试进程放进 KILL_ON_JOB_CLOSE 作业（无副作用：测试结束时子进程本就应退出）
        joined = procutil.enable_kill_on_close()
        self.assertEqual(procutil.self_in_job(), joined)
        if joined:
            self.assertTrue(procutil.enable_kill_on_close())  # 幂等

    def test_stop_process_escalates(self) -> None:
        proc = subprocess.Popen(
            [sys.executable, "-c",
             "import signal, time\n"
             "signal.signal(signal.SIGINT, signal.SIG_IGN)\n"
             "time.sleep(60)\n"],
            **procutil.popen_background_kwargs(hidden=True))
        code = procutil.stop_process(proc, graceful=0.3, terminate_wait=5)
        self.assertIsNotNone(code)
        self.assertIsNotNone(proc.poll())
        self.assertIsNone(procutil.stop_process(None))
        self.assertEqual(procutil.stop_process(proc), proc.returncode)  # 已退出：直接返回

    def test_graceful_interrupt(self) -> None:
        proc = subprocess.Popen(
            [sys.executable, "-c",
             "import sys, time\n"
             "try:\n    time.sleep(60)\nexcept KeyboardInterrupt:\n    sys.exit(5)\n"],
            **procutil.popen_background_kwargs(hidden=True))
        import time

        time.sleep(0.5)  # 等待解释器装好 SIGINT 处理
        code = procutil.stop_process(proc, graceful=10 if not procutil.IS_WINDOWS else 3)
        if not procutil.IS_WINDOWS:
            self.assertEqual(code, 5)  # 收到中断后自行清理退出
        else:
            self.assertIsNotNone(code)


if __name__ == "__main__":
    unittest.main()
