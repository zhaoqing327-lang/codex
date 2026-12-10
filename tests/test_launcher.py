"""启动器：ComfyUI 路径解析、启动命令、端口探测与 launch.bat 格式。"""

from __future__ import annotations

import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from chromastudio import launcher
from chromastudio.config import parse_config

ROOT = Path(__file__).resolve().parent.parent


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/system_stats":
            body = b"{}"
        elif self.path == "/api/status":
            body = json.dumps({"app": "ChromaStudio"}).encode()
        else:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args) -> None:
        pass


class LocalServer:
    def __enter__(self) -> str:
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        return f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def __exit__(self, *exc) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def free_url() -> str:
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    return f"http://127.0.0.1:{port}"


class ComfyPathsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def make_comfy(self, base: Path) -> Path:
        base.mkdir(parents=True, exist_ok=True)
        (base / "main.py").write_text("print('fake')\n")
        return base

    def test_find_main_direct_and_portable(self) -> None:
        direct = self.make_comfy(self.root / "ComfyUI")
        self.assertEqual(launcher.find_comfyui_main(str(direct)), direct)
        portable = self.root / "portable"
        self.make_comfy(portable / "ComfyUI")
        self.assertEqual(launcher.find_comfyui_main(str(portable)), portable / "ComfyUI")

    def test_find_main_errors(self) -> None:
        with self.assertRaises(launcher.LaunchError):
            launcher.find_comfyui_main("")
        with self.assertRaises(launcher.LaunchError):
            launcher.find_comfyui_main(str(self.root / "missing"))
        (self.root / "empty").mkdir()
        with self.assertRaises(launcher.LaunchError):
            launcher.find_comfyui_main(str(self.root / "empty"))

    def test_python_explicit_and_autodetect(self) -> None:
        comfy = self.make_comfy(self.root / "ComfyUI")
        py = comfy / ".venv" / ("Scripts/python.exe" if launcher.IS_WINDOWS else "bin/python")
        py.parent.mkdir(parents=True)
        py.write_text("")
        auto = parse_config({"comfyui_dir": str(comfy)})
        self.assertEqual(launcher.resolve_comfyui_python(auto), py.resolve())
        explicit = parse_config({"comfyui_dir": str(comfy), "comfyui_python": str(py)})
        self.assertEqual(launcher.resolve_comfyui_python(explicit), py)
        missing = parse_config({"comfyui_dir": str(comfy),
                                "comfyui_python": str(self.root / "nope.exe")})
        self.assertIsNone(launcher.resolve_comfyui_python(missing))

    def test_build_command(self) -> None:
        comfy = self.make_comfy(self.root / "ComfyUI")
        config = parse_config({"comfyui_dir": str(comfy), "comfyui_python": sys.executable,
                               "comfyui_url": "http://localhost:8188",
                               "comfyui_extra_args": ["--lowvram"]})
        command, cwd = launcher.ComfyUIProcess(config).build_command()
        self.assertEqual(command, [sys.executable, "main.py", "--listen", "127.0.0.1",
                                   "--port", "8188", "--lowvram"])
        self.assertEqual(cwd, comfy)

    def test_build_command_without_python(self) -> None:
        comfy = self.make_comfy(self.root / "ComfyUI")
        config = parse_config({"comfyui_dir": str(comfy)})
        with self.assertRaises(launcher.LaunchError):
            launcher.ComfyUIProcess(config).build_command()

    def test_start_wait_and_stop_real_process(self) -> None:
        """用一个“假 ComfyUI”脚本走完整的拉起 → 就绪 → 优雅关闭流程。"""
        comfy = self.root / "ComfyUI"
        comfy.mkdir()
        (comfy / "main.py").write_text(FAKE_COMFY_MAIN)
        url = free_url()
        config = parse_config({"comfyui_dir": str(comfy), "comfyui_python": sys.executable,
                               "comfyui_url": url})
        log_path = self.root / "logs" / "comfyui.log"
        process = launcher.ComfyUIProcess(config, log_path=log_path)
        self.assertFalse(process.started)
        command = process.start()
        self.addCleanup(process.stop, 5)
        self.assertEqual(command[1:3], ["main.py", "--listen"])
        self.assertTrue(process.started)
        self.assertTrue(process.running)
        ticks: list[float] = []
        self.assertTrue(process.wait_ready(timeout=20, on_tick=ticks.append))
        self.assertTrue(launcher.comfyui_alive(url))
        process.stop(timeout=10)
        self.assertIsNotNone(process.exit_code)
        self.assertFalse(process.running)
        self.assertFalse(launcher.comfyui_alive(url, timeout=0.5))
        self.assertIn("fake comfy starting", log_path.read_text(encoding="utf-8"))
        self.assertIn("ChromaStudio 启动 ComfyUI", process.log_tail(50))

    def test_wait_ready_reports_crash(self) -> None:
        comfy = self.root / "ComfyUI"
        comfy.mkdir()
        (comfy / "main.py").write_text("import sys\nprint('no gpu here')\nsys.exit(3)\n")
        config = parse_config({"comfyui_dir": str(comfy), "comfyui_python": sys.executable,
                               "comfyui_url": free_url()})
        process = launcher.ComfyUIProcess(config, log_path=self.root / "c.log")
        process.start()
        self.addCleanup(process.stop, 5)
        self.assertFalse(process.wait_ready(timeout=20))
        self.assertEqual(process.exit_code, 3)
        self.assertIn("no gpu here", process.log_tail())

    def test_log_rotation(self) -> None:
        log = self.root / "big.log"
        log.write_bytes(b"x" * 2048)
        launcher._rotate_log(log, max_bytes=1024)
        self.assertFalse(log.exists())
        self.assertTrue((self.root / "big.log.1").exists())
        self.assertEqual(launcher.tail_file(self.root / "missing.log"), "")


FAKE_COMFY_MAIN = (
    "import argparse, http.server\n"
    "p = argparse.ArgumentParser(); p.add_argument('--listen'); p.add_argument('--port', type=int)\n"
    "a = p.parse_args()\n"
    "class H(http.server.BaseHTTPRequestHandler):\n"
    "    def do_GET(self):\n"
    "        self.send_response(200); self.end_headers(); self.wfile.write(b'{}')\n"
    "    def log_message(self, *x): pass\n"
    "print('fake comfy starting', flush=True)\n"
    "try:\n"
    "    http.server.HTTPServer((a.listen, a.port), H).serve_forever()\n"
    "except KeyboardInterrupt:\n"
    "    print('stopped', flush=True)\n"
)


class WindowlessPythonTest(unittest.TestCase):
    def test_prefers_pythonw_on_windows(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            py = Path(tmp) / "python.exe"
            py.write_text("")
            with mock.patch.object(launcher, "IS_WINDOWS", True):
                self.assertEqual(launcher.windowless_python(py), py)  # 没有 pythonw.exe 时保持原样
                (Path(tmp) / "pythonw.exe").write_text("")
                self.assertEqual(launcher.windowless_python(py), Path(tmp) / "pythonw.exe")
            with mock.patch.object(launcher, "IS_WINDOWS", False):
                self.assertEqual(launcher.windowless_python(py), py)


class HttpProbeTest(unittest.TestCase):
    def test_probes(self) -> None:
        with LocalServer() as url:
            self.assertTrue(launcher.http_ok(url + "/system_stats"))
            self.assertFalse(launcher.http_ok(url + "/missing"))
            self.assertTrue(launcher.comfyui_alive(url))
            self.assertTrue(launcher.chromastudio_running(url))
            self.assertTrue(launcher.wait_http_ok(url + "/system_stats", timeout=2))
        dead = free_url()
        self.assertFalse(launcher.http_ok(dead, timeout=0.5))
        self.assertFalse(launcher.chromastudio_running(dead))
        self.assertFalse(launcher.wait_http_ok(dead, timeout=0.6, interval=0.2))

    def test_probe_ignores_proxy_env(self) -> None:
        with LocalServer() as url, mock.patch.dict(os.environ, {
            "HTTP_PROXY": "http://192.0.2.1:9", "http_proxy": "http://192.0.2.1:9", "NO_PROXY": ""}):
            self.assertTrue(launcher.http_ok(url + "/system_stats"))

    def test_loopback(self) -> None:
        for host in ("127.0.0.1", "localhost", "::1", "[::1]", "127.0.0.2"):
            self.assertTrue(launcher.is_loopback(host), host)
        self.assertFalse(launcher.is_loopback("192.168.1.10"))


class OpenWindowTest(unittest.TestCase):
    URL = "http://127.0.0.1:7860"

    def test_edge_arguments(self) -> None:
        self.assertEqual(launcher.edge_arguments(self.URL), [f"--app={self.URL}"])
        profile = Path("data/edge_profile")
        self.assertEqual(launcher.edge_arguments(self.URL, profile), [
            f"--app={self.URL}", f"--user-data-dir={profile}",
            "--no-first-run", "--no-default-browser-check"])

    def test_prefers_edge_app_mode_with_profile(self) -> None:
        proc = mock.Mock()
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(launcher, "find_edge", return_value="/opt/edge/msedge"), \
                mock.patch.object(launcher, "_spawn", return_value=proc) as spawn:
            profile = Path(tmp) / "edge_profile"
            window = launcher.open_app_window(self.URL, profile)
            self.assertTrue(profile.is_dir())  # 独立配置目录会被创建
        spawn.assert_called_once_with(["/opt/edge/msedge", f"--app={self.URL}",
                                       f"--user-data-dir={profile}", "--no-first-run",
                                       "--no-default-browser-check"])
        self.assertIn("Edge", window.how)
        self.assertIs(window.process, proc)  # 可追踪：窗口进程退出 = 关闭应用

    def test_without_profile_process_is_not_tracked(self) -> None:
        with mock.patch.object(launcher, "find_edge", return_value="/opt/edge/msedge"), \
                mock.patch.object(launcher, "_spawn", return_value=mock.Mock()):
            self.assertIsNone(launcher.open_app_window(self.URL).process)

    def test_falls_back_to_default_browser(self) -> None:
        with mock.patch.object(launcher, "find_edge", return_value=None), \
                mock.patch.object(launcher, "IS_WINDOWS", False), \
                mock.patch.object(launcher.shutil, "which", return_value=None), \
                mock.patch.object(launcher.webbrowser, "open") as opened:
            window = launcher.open_app_window(self.URL)
        opened.assert_called_once_with(self.URL)
        self.assertEqual(window.how, "默认浏览器")
        self.assertIsNone(window.process)

    def test_spawn_real_process_detached(self) -> None:
        proc = launcher._spawn([sys.executable, "-c", "import sys; sys.exit(0)"])
        self.assertEqual(proc.wait(timeout=20), 0)


def read_bat(name: str) -> str:
    data = (ROOT / name).read_bytes()
    text = data.decode("ascii")  # 必须是纯 ASCII（cmd.exe 按系统代码页解析）
    if b"\n" in data.replace(b"\r\n", b""):
        raise AssertionError(f"{name} 存在非 CRLF 换行")
    return text


class BatchScriptTest(unittest.TestCase):
    def test_launch_bat(self) -> None:
        text = read_bat("launch.bat")
        self.assertIn("start.py", text)
        self.assertIn("comfyui_python", text)
        self.assertTrue(text.lower().startswith("@echo off"))

    def test_install_shortcut_bat(self) -> None:
        text = read_bat("install_shortcut.bat")
        self.assertTrue(text.lower().startswith("@echo off"))
        self.assertIn("chromastudio.shortcut", text)
        self.assertIn("comfyui_python", text)

    def test_gitattributes_keeps_crlf(self) -> None:
        text = (ROOT / ".gitattributes").read_text(encoding="utf-8")
        self.assertIn("*.bat -text", text)
        self.assertIn("*.ico binary", text)


class EntryPointTest(unittest.TestCase):
    def test_start_py_help(self) -> None:
        out = subprocess.run([sys.executable, str(ROOT / "start.py"), "--help"],
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        for flag in ("--no-browser", "--no-comfyui", "--keep-running", "--config"):
            self.assertIn(flag, out.stdout)

    def test_app_launcher_pyw_compiles(self) -> None:
        source = (ROOT / "app_launcher.pyw").read_text(encoding="utf-8")
        compile(source, "app_launcher.pyw", "exec")
        self.assertIn("gui=True", source)

    def test_handoff_uses_pythonw_in_desktop_mode(self) -> None:
        from chromastudio import app

        with tempfile.TemporaryDirectory() as tmp:
            py = Path(tmp) / "python.exe"
            py.write_text("")
            (Path(tmp) / "pythonw.exe").write_text("")
            entry = Path(tmp) / "app_launcher.pyw"
            with mock.patch.object(launcher, "IS_WINDOWS", True):
                gui = app.handoff_command(py, entry, ["--no-comfyui"], gui=True)
                console = app.handoff_command(py, entry, [], gui=False)
        self.assertEqual(gui, [str(Path(tmp) / "pythonw.exe"), str(entry), "--no-comfyui"])
        self.assertEqual(console, [str(py), str(entry)])

    def test_parse_args_defaults(self) -> None:
        from chromastudio import app

        args = app.parse_args([])
        self.assertFalse(args.keep_running or args.no_browser or args.no_comfyui)
        self.assertTrue(app.parse_args(["--keep-running"]).keep_running)

    def test_config_error_shows_dialog_in_desktop_mode(self) -> None:
        from chromastudio import app

        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            bad.write_text("{oops", encoding="utf-8")
            with mock.patch.object(app, "show_error_dialog") as dialog, \
                    mock.patch.object(app, "_install_exit_signals"), \
                    mock.patch.object(app.procutil, "redirect_std_streams"), \
                    mock.patch("builtins.print"):
                code = app.run(["--config", str(bad)], gui=True)
        self.assertEqual(code, 2)
        dialog.assert_called_once()
        self.assertIn("配置", dialog.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
