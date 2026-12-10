"""启动器工具（仅依赖标准库）：探测 / 拉起 ComfyUI、等待端口就绪、以 Edge 应用窗口打开前端。"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from typing import Callable

from .config import APP_ROOT, AppConfig

IS_WINDOWS = os.name == "nt"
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
    """由启动器拉起的 ComfyUI 子进程；只管理自己拉起的进程。"""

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
        kwargs: dict = {
            "cwd": str(cwd),
            "stdin": subprocess.DEVNULL,
            "stdout": self._log_file,
            "stderr": subprocess.STDOUT,
            "env": env,
        }
        if IS_WINDOWS:
            kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP  # 让 Ctrl+C 由启动器统一处理
        else:
            kwargs["start_new_session"] = True
        self.proc = subprocess.Popen(command, **kwargs)
        if IS_WINDOWS:
            self._job_handle = _kill_on_close_job(self.proc)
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

    def stop(self, timeout: float = 15.0) -> None:
        proc = self.proc
        try:
            if proc is None or proc.poll() is not None:
                return
            try:
                if IS_WINDOWS:
                    proc.send_signal(signal.CTRL_BREAK_EVENT)
                else:
                    os.killpg(proc.pid, signal.SIGINT)
                proc.wait(timeout)
                return
            except (subprocess.TimeoutExpired, OSError, ValueError):
                pass
            proc.terminate()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(5)
        finally:
            if self._log_file is not None:
                try:
                    self._log_file.close()
                except OSError:
                    pass
                self._log_file = None


def _kill_on_close_job(proc: subprocess.Popen[bytes]):
    """Windows：把子进程放进“随句柄关闭而终止”的作业对象，启动器被强制结束时 ComfyUI 也会退出。"""
    try:
        import ctypes
        from ctypes import wintypes

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [(name, ctypes.c_ulonglong) for name in (
                "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

        class BASIC_LIMIT(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class EXTENDED_LIMIT(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", BASIC_LIMIT),
                ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        kernel32.SetInformationJobObject.restype = wintypes.BOOL
        kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int,
                                                     ctypes.c_void_p, wintypes.DWORD]
        kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]

        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return None
        info = EXTENDED_LIMIT()
        info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
            return None
        if not kernel32.AssignProcessToJobObject(job, int(proc._handle)):  # type: ignore[attr-defined]
            return None
        return job
    except Exception:  # noqa: BLE001 - 作业对象只是兜底，失败不影响正常运行
        return None


def ensure_comfyui(config: AppConfig, process: ComfyUIProcess, say: Say,
                   timeout: float = 180.0) -> bool:
    """确保 ComfyUI 可用；必要时在后台拉起。返回 ComfyUI 当前是否就绪。"""
    url = config.comfyui_url
    if comfyui_alive(url):
        say(f"ComfyUI 已在运行：{url}")
        return True
    if not is_loopback(config.comfyui_host):
        say(f"ComfyUI（{url}）未响应；非本机地址，不自动启动。")
        return False
    if not config.comfyui_dir:
        say(f"ComfyUI（{url}）未运行，且未配置 comfyui_dir，跳过自动启动；请先手动启动 ComfyUI。")
        return False
    try:
        command = process.start()
    except LaunchError as exc:
        say(f"无法自动启动 ComfyUI：{exc}")
        return False
    except OSError as exc:
        say(f"无法自动启动 ComfyUI：{exc}")
        return False

    say("正在后台启动 ComfyUI：" + subprocess.list2cmdline(command))
    say(f"ComfyUI 日志：{process.log_path}")
    interactive = sys.stdout.isatty()

    def tick(elapsed: float) -> None:
        if interactive:
            print(f"\r[ChromaStudio] 等待 ComfyUI 就绪… {int(elapsed)}s ", end="", flush=True)

    ready = process.wait_ready(timeout, on_tick=tick)
    if interactive:
        print("\r" + " " * 48 + "\r", end="", flush=True)
    if ready:
        say("ComfyUI 已就绪。")
        return True
    code = process.exit_code
    if code is not None:
        process.stop()  # 进程已退出：仅关闭日志文件
        say(f"ComfyUI 启动失败（退出码 {code}），日志末尾：")
        print(tail_file(process.log_path), flush=True)
    else:
        say("ComfyUI 仍在启动中，先打开界面；ComfyUI 就绪后会自动连接。")
    return False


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


def _spawn_detached(command: list[str]) -> None:
    kwargs: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
                    "stderr": subprocess.DEVNULL, "close_fds": True}
    if IS_WINDOWS:
        kwargs["creationflags"] = (subprocess.DETACHED_PROCESS
                                   | subprocess.CREATE_NEW_PROCESS_GROUP)
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(command, **kwargs)


def open_app_window(url: str) -> str:
    """优先用 Edge 的 --app 模式打开无地址栏独立窗口，返回打开方式说明。"""
    edge = find_edge()
    if edge:
        try:
            _spawn_detached([edge, f"--app={url}"])
            return "Edge 应用窗口"
        except OSError:
            pass
    if IS_WINDOWS:
        try:
            _spawn_detached(["cmd", "/c", "start", "", "msedge", f"--app={url}"])
            return "Edge 应用窗口"
        except OSError:
            pass
    for name in ("google-chrome", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            try:
                _spawn_detached([found, f"--app={url}"])
                return "Chromium 应用窗口"
            except OSError:
                continue
    webbrowser.open(url)
    return "默认浏览器"


def open_when_ready(url: str, say: Say, timeout: float = 30.0) -> None:
    if not wait_http_ok(url, timeout):
        say(f"界面服务未在 {int(timeout)} 秒内就绪，请手动打开：{url}")
        return
    how = open_app_window(url)
    say(f"已用{how}打开：{url}")
    say("关闭此窗口或按 Ctrl+C 即可退出 ChromaStudio。")
