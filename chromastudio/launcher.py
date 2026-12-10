"""启动器工具（仅依赖标准库）：探测 / 拉起 ComfyUI、等待端口就绪、以 Edge 应用窗口打开前端。"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import procutil
from .config import APP_ROOT, AppConfig

IS_WINDOWS = procutil.IS_WINDOWS
LOG_DIR = APP_ROOT / "logs"
LOOPBACK = {"127.0.0.1", "localhost", "::1"}

Say = Callable[[str], None]

# 本机探测不走系统代理（国内常见的全局代理可能拦截 127.0.0.1）
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class LaunchError(Exception):
    """无法自动拉起 ComfyUI 的原因（中文）。"""


def http_get(url: str, timeout: float = 2.0) -> tuple[int, bytes] | None:
    request = urllib.request.Request(url, headers={"User-Agent": "ChromaStudio-Launcher"})
    try:
        with _OPENER.open(request, timeout=timeout) as resp:
            return resp.status, resp.read(1024 * 64)
    except urllib.error.HTTPError as exc:
        return exc.code, b""
    except (urllib.error.URLError, OSError, ValueError):
        return None


def http_ok(url: str, timeout: float = 2.0) -> bool:
    result = http_get(url, timeout)
    return result is not None and result[0] == 200


def comfyui_alive(base_url: str, timeout: float = 2.0) -> bool:
    return http_ok(base_url.rstrip("/") + "/system_stats", timeout)


def chromastudio_running(app_url: str) -> bool:
    result = http_get(app_url.rstrip("/") + "/api/status", timeout=1.5)
    if not result or result[0] != 200:
        return False
    try:
        return json.loads(result[1].decode("utf-8")).get("app") == "ChromaStudio"
    except (ValueError, UnicodeDecodeError, AttributeError):
        return False


def wait_http_ok(url: str, timeout: float = 30.0, interval: float = 0.3) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if http_ok(url, timeout=2.0):
            return True
        time.sleep(interval)
    return False


def is_loopback(host: str) -> bool:
    return host.strip("[]").lower() in LOOPBACK or host.startswith("127.")


# ---- ComfyUI 进程 ------------------------------------------------------------------


def find_comfyui_main(comfyui_dir: str) -> Path:
    """返回包含 main.py 的目录；兼容直接填写便携版根目录（其下的 ComfyUI 子目录）。"""
    if not comfyui_dir:
        raise LaunchError("未配置 comfyui_dir。")
    root = Path(comfyui_dir)
    if not root.is_dir():
        raise LaunchError(f"comfyui_dir 目录不存在：{root}")
    for candidate in (root, root / "ComfyUI"):
        if (candidate / "main.py").is_file():
            return candidate
    raise LaunchError(f"在 comfyui_dir 中找不到 ComfyUI 的 main.py：{root}")


def resolve_comfyui_python(config: AppConfig, main_dir: Path | None = None) -> Path | None:
    """comfyui_python 优先；未配置时在 ComfyUI 目录中自动查找虚拟环境 / 便携版 Python。"""
    if config.comfyui_python:
        path = Path(config.comfyui_python)
        return path if path.is_file() else None
    if main_dir is None:
        try:
            main_dir = find_comfyui_main(config.comfyui_dir)
        except LaunchError:
            return None
    if IS_WINDOWS:
        names = [".venv/Scripts/python.exe", "venv/Scripts/python.exe",
                 "../python_embeded/python.exe", "../python_embedded/python.exe"]
    else:
        names = [".venv/bin/python", "venv/bin/python"]
    for name in names:
        candidate = (main_dir / name).resolve()
        if candidate.is_file():
            return candidate
    return None


def windowless_python(python: Path | str) -> Path:
    """python.exe → 同目录的 pythonw.exe（存在时），用于无黑框运行。"""
    path = Path(python)
    if IS_WINDOWS and path.name.lower() == "python.exe":
        candidate = path.with_name("pythonw.exe")
        if candidate.is_file():
            return candidate
    return path


def _rotate_log(path: Path, max_bytes: int = 5 * 1024 * 1024) -> None:
    try:
        if path.is_file() and path.stat().st_size > max_bytes:
            backup = path.with_suffix(path.suffix + ".1")
            if backup.exists():
                backup.unlink()
            path.rename(backup)
    except OSError:
        pass


def tail_file(path: Path, lines: int = 20) -> str:
    try:
        data = path.read_bytes()[-16384:]
    except OSError:
        return ""
    text = data.decode("utf-8", errors="replace")
    return "\n".join(text.splitlines()[-lines:])


class ComfyUIProcess:
    """由 ChromaStudio 拉起的 ComfyUI 子进程；只管理自己拉起的进程。

    Windows 下以 ``CREATE_NO_WINDOW``（自身无控制台时）+ 新进程组启动，不弹黑框；
    启动器进程已加入 KILL_ON_JOB_CLOSE 作业对象（见 :mod:`chromastudio.procutil`），
    即使启动器被强制结束，ComfyUI 也会被系统一并结束。
    """

    def __init__(self, config: AppConfig, *, log_path: Path | None = None):
        self.config = config
        self.log_path = log_path or (LOG_DIR / "comfyui.log")
        self.proc: subprocess.Popen[bytes] | None = None
        self._log_file = None
        self._job_handle = None

    @property
    def started(self) -> bool:
        return self.proc is not None

    @property
    def exit_code(self) -> int | None:
        return None if self.proc is None else self.proc.poll()

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def listen_host(self) -> str:
        host = self.config.comfyui_host
        return "127.0.0.1" if host == "localhost" else host

    def build_command(self) -> tuple[list[str], Path]:
        main_dir = find_comfyui_main(self.config.comfyui_dir)
        python = resolve_comfyui_python(self.config, main_dir)
        if python is None:
            if self.config.comfyui_python:
                raise LaunchError(f"comfyui_python 不存在：{self.config.comfyui_python}")
            raise LaunchError("未找到 ComfyUI 的 Python，请在 config.json 中设置 comfyui_python。")
        command = [
            str(python), "main.py",
            "--listen", self.listen_host(),
            "--port", str(self.config.comfyui_port),
            *self.config.comfyui_extra_args,
        ]
        return command, main_dir

    def start(self) -> list[str]:
        command, cwd = self.build_command()
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        _rotate_log(self.log_path)
        self._log_file = open(self.log_path, "ab")  # noqa: SIM115 - 生命周期跟随子进程
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        self._log_file.write(f"\n===== {stamp} ChromaStudio 启动 ComfyUI =====\n".encode("utf-8"))
        self._log_file.flush()

        env = os.environ.copy()
        env.setdefault("PYTHONIOENCODING", "utf-8")  # 日志重定向到文件时避免编码错误
        env["PYTHONUNBUFFERED"] = "1"
        try:
            self.proc = subprocess.Popen(
                command,
                cwd=str(cwd),
                stdin=subprocess.DEVNULL,
                stdout=self._log_file,
                stderr=subprocess.STDOUT,
                env=env,
                **procutil.popen_background_kwargs(),
            )
        except OSError:
            self._close_log()
            raise
        self._job_handle = procutil.attach_kill_on_close(self.proc)
        return command

    def wait_ready(self, timeout: float = 180.0,
                   on_tick: Callable[[float], None] | None = None) -> bool:
        begin = time.monotonic()
        url = self.config.comfyui_url
        while True:
            if comfyui_alive(url, timeout=2.0):
                return True
            if self.exit_code is not None:
                return False
            elapsed = time.monotonic() - begin
            if elapsed >= timeout:
                return False
            if on_tick:
                on_tick(elapsed)
            time.sleep(1.0)

    def log_tail(self, lines: int = 20) -> str:
        return tail_file(self.log_path, lines)

    def stop(self, timeout: float = 15.0) -> None:
        """先发送中断信号（Windows：Ctrl+Break）等待 ComfyUI 自行退出，超时后 terminate / kill。"""
        try:
            procutil.stop_process(self.proc, graceful=min(timeout, 8.0) if IS_WINDOWS else timeout)
        finally:
            self._close_log()

    def _close_log(self) -> None:
        if self._log_file is not None:
            try:
                self._log_file.close()
            except OSError:
                pass
            self._log_file = None


# ---- 浏览器 ---------------------------------------------------------------------------


def find_edge() -> str | None:
    if IS_WINDOWS:
        for env in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
            base = os.environ.get(env)
            if base:
                candidate = Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
                if candidate.is_file():
                    return str(candidate)
        try:
            import winreg

            key_path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe"
            for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                try:
                    with winreg.OpenKey(root, key_path) as key:
                        value = winreg.QueryValue(key, None)
                    if value and Path(value).is_file():
                        return value
                except OSError:
                    continue
        except ImportError:
            pass
    for name in ("msedge", "microsoft-edge", "microsoft-edge-stable"):
        found = shutil.which(name)
        if found:
            return found
    return None


def edge_arguments(url: str, profile_dir: Path | None = None) -> list[str]:
    """Edge 独立应用窗口参数：无地址栏；独立配置目录让窗口进程可被追踪（关闭窗口 = 退出应用）。"""
    args = [f"--app={url}"]
    if profile_dir is not None:
        args += [
            f"--user-data-dir={profile_dir}",
            "--no-first-run",
            "--no-default-browser-check",
        ]
    return args


def _spawn(command: list[str], *, detached: bool = True) -> subprocess.Popen[bytes]:
    """启动浏览器进程。Windows 下脱离启动器的作业对象，避免窗口随作业被强制结束。"""
    kwargs: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
                    "stderr": subprocess.DEVNULL, "close_fds": True}
    if IS_WINDOWS:
        flags = procutil.CREATE_NEW_PROCESS_GROUP
        if detached:
            flags |= procutil.DETACHED_PROCESS
        if procutil.self_in_job():
            try:
                return subprocess.Popen(command, creationflags=flags
                                        | procutil.CREATE_BREAKAWAY_FROM_JOB, **kwargs)
            except OSError:
                pass  # 所在作业不允许脱离：普通方式启动
        return subprocess.Popen(command, creationflags=flags, **kwargs)
    kwargs["start_new_session"] = True
    return subprocess.Popen(command, **kwargs)


@dataclass
class AppWindow:
    how: str
    process: subprocess.Popen[bytes] | None = None  # 可追踪的窗口进程（独立配置目录时）


def open_app_window(url: str, profile_dir: Path | None = None) -> AppWindow:
    """优先用 Edge 的 --app 模式打开无地址栏独立窗口。

    提供 ``profile_dir`` 时使用独立的浏览器配置目录：启动的 msedge 进程即窗口所属的浏览器主进程，
    关闭窗口后进程退出，启动器据此关闭整个应用。
    """
    if profile_dir is not None:
        Path(profile_dir).mkdir(parents=True, exist_ok=True)
    edge = find_edge()
    if edge:
        try:
            proc = _spawn([edge, *edge_arguments(url, profile_dir)])
            return AppWindow("Edge 应用窗口", proc if profile_dir is not None else None)
        except OSError:
            pass
    if IS_WINDOWS:
        try:
            _spawn(["cmd", "/c", "start", "", "msedge", *edge_arguments(url, profile_dir)])
            return AppWindow("Edge 应用窗口")
        except OSError:
            pass
    for name in ("google-chrome", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            try:
                proc = _spawn([found, *edge_arguments(url, profile_dir)])
                return AppWindow("Chromium 应用窗口", proc if profile_dir is not None else None)
            except OSError:
                continue
    webbrowser.open(url)
    return AppWindow("默认浏览器")
