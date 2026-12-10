"""启动器：ComfyUI 路径解析、启动命令、端口探测与 launch.bat 格式。"""

from __future__ import annotations

import http.server
import json
import os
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
        (comfy / "main.py").write_text(
            "import argparse, http.server, json\n"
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
        url = free_url()
        config = parse_config({"comfyui_dir": str(comfy), "comfyui_python": sys.executable,
                               "comfyui_url": url})
        log_path = self.root / "logs" / "comfyui.log"
        process = launcher.ComfyUIProcess(config, log_path=log_path)
        said: list[str] = []
        self.assertTrue(launcher.ensure_comfyui(config, process, said.append, timeout=20))
        self.assertTrue(process.started)
        self.assertTrue(launcher.comfyui_alive(url))
        process.stop(timeout=10)
        self.assertIsNotNone(process.exit_code)
        self.assertFalse(launcher.comfyui_alive(url, timeout=0.5))
        self.assertIn("fake comfy starting", log_path.read_text(encoding="utf-8"))

    def test_ensure_reports_crash(self) -> None:
        comfy = self.root / "ComfyUI"
        comfy.mkdir()
        (comfy / "main.py").write_text("raise SystemExit('no gpu here')\n")
        config = parse_config({"comfyui_dir": str(comfy), "comfyui_python": sys.executable,
                               "comfyui_url": free_url()})
        process = launcher.ComfyUIProcess(config, log_path=self.root / "c.log")
        said: list[str] = []
        with mock.patch("builtins.print"):
            self.assertFalse(launcher.ensure_comfyui(config, process, said.append, timeout=20))
        self.assertTrue(any("启动失败" in s for s in said))


class EnsureComfyTest(unittest.TestCase):
    def test_already_running_is_left_alone(self) -> None:
        with LocalServer() as url:
            config = parse_config({"comfyui_url": url, "comfyui_dir": "/does/not/matter"})
            process = launcher.ComfyUIProcess(config)
            said: list[str] = []
            self.assertTrue(launcher.ensure_comfyui(config, process, said.append))
            self.assertFalse(process.started)
            self.assertIn("已在运行", said[0])

    def test_skip_without_dir(self) -> None:
        config = parse_config({"comfyui_url": free_url()})
        said: list[str] = []
        self.assertFalse(launcher.ensure_comfyui(config, launcher.ComfyUIProcess(config), said.append))
        self.assertIn("comfyui_dir", said[0])

    def test_skip_remote_host(self) -> None:
        config = parse_config({"comfyui_url": "http://192.0.2.1:8188", "comfyui_dir": "C:/x"})
        with mock.patch.object(launcher, "comfyui_alive", return_value=False):
            said: list[str] = []
            self.assertFalse(launcher.ensure_comfyui(config, launcher.ComfyUIProcess(config),
                                                     said.append))
        self.assertIn("非本机", said[0])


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
    def test_prefers_edge_app_mode(self) -> None:
        with mock.patch.object(launcher, "find_edge", return_value="/opt/edge/msedge"), \
                mock.patch.object(launcher, "_spawn_detached") as spawn:
            how = launcher.open_app_window("http://127.0.0.1:7860")
        spawn.assert_called_once_with(["/opt/edge/msedge", "--app=http://127.0.0.1:7860"])
        self.assertIn("Edge", how)

    def test_falls_back_to_default_browser(self) -> None:
        with mock.patch.object(launcher, "find_edge", return_value=None), \
                mock.patch.object(launcher, "IS_WINDOWS", False), \
                mock.patch.object(launcher.shutil, "which", return_value=None), \
                mock.patch.object(launcher.webbrowser, "open") as opened:
            how = launcher.open_app_window("http://127.0.0.1:7860")
        opened.assert_called_once_with("http://127.0.0.1:7860")
        self.assertEqual(how, "默认浏览器")


class LaunchBatTest(unittest.TestCase):
    def test_ascii_crlf(self) -> None:
        data = (ROOT / "launch.bat").read_bytes()
        data.decode("ascii")  # 必须是纯 ASCII
        self.assertNotIn(b"\n", data.replace(b"\r\n", b""), "存在非 CRLF 换行")
        text = data.decode("ascii")
        self.assertIn("start.py", text)
        self.assertIn("comfyui_python", text)
        self.assertTrue(text.lower().startswith("@echo off"))

    def test_start_py_help(self) -> None:
        import subprocess

        out = subprocess.run([sys.executable, str(ROOT / "start.py"), "--help"],
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("--no-browser", out.stdout)


if __name__ == "__main__":
    unittest.main()
