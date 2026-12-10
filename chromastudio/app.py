"""应用主流程（启动器共用，导入阶段仅依赖标准库）。

* ``start.py``（控制台 / 调试模式，配合 ``launch.bat``）；
* ``app_launcher.pyw``（桌面模式：pythonw 无黑框运行，致命错误以对话框提示）。

流程：读取配置 → （缺 aiohttp 时改用 ComfyUI 的 Python 重新运行）→ 已在运行则直接打开窗口 →
加入 KILL_ON_JOB_CLOSE 作业 → 启动界面服务 → **立即**打开 Edge 独立窗口（纸面加载动画）→
后台拉起 ComfyUI → 关闭窗口时依次停止任务、本地 VLM、由我们拉起的 ComfyUI，然后退出。
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import logging
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path
from typing import Callable

from . import APP_NAME, procutil
from .config import APP_ROOT, CONFIG_ENV, ConfigError, load_config

HANDOFF_ENV = "CHROMASTUDIO_HANDOFF"
LOG_DIR = APP_ROOT / "logs"
EDGE_PROFILE_DIR = APP_ROOT / "data" / "edge_profile"


class ConsoleUI:
    gui = False

    def say(self, message: str) -> None:
        print(f"[ChromaStudio] {message}", flush=True)

    def fatal(self, message: str) -> None:
        self.say(message)


class DesktopUI(ConsoleUI):
    """桌面模式：信息写入 logs/chromastudio.log；致命错误弹出系统对话框（没有命令行窗口可看）。"""

    gui = True

    def fatal(self, message: str) -> None:
        self.say(message)
        show_error_dialog(message)


def show_error_dialog(message: str, title: str = f"{APP_NAME} 无法启动") -> None:
    if procutil.IS_WINDOWS:
        try:
            import ctypes

            text = message + f"\n\n详细日志：{LOG_DIR / 'chromastudio.log'}"
            ctypes.windll.user32.MessageBoxW(None, text, title, 0x10 | 0x40000)  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            pass


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=f"{APP_NAME} 启动器")
    parser.add_argument("--config", help="配置文件路径（默认 ./config.json）")
    parser.add_argument("--no-browser", action="store_true", help="不自动打开应用窗口")
    parser.add_argument("--no-comfyui", action="store_true", help="不检测 / 不自动启动 ComfyUI")
    parser.add_argument("--keep-running", action="store_true",
                        help="关闭应用窗口后保持后台运行（默认关闭窗口即退出）")
    return parser.parse_args(argv)


def ensure_config_file(explicit: str | None, say: Callable[[str], None]) -> None:
    if explicit or os.environ.get(CONFIG_ENV):
        return
    config_path = APP_ROOT / "config.json"
    example = APP_ROOT / "config.example.json"
    if not config_path.exists() and example.exists():
        shutil.copyfile(example, config_path)
        say("已根据 config.example.json 生成 config.json，请按需修改 ComfyUI 路径与模型文件名。")


def has_aiohttp() -> bool:
    return importlib.util.find_spec("aiohttp") is not None


def same_file(a: Path | str, b: Path | str) -> bool:
    try:
        return Path(a).resolve() == Path(b).resolve()
    except OSError:
        return False


def _install_exit_signals() -> None:
    """让 SIGTERM / Ctrl+Break 与 Ctrl+C 一样走正常退出流程（关闭自己拉起的进程）。"""

    def handler(signum, frame):  # noqa: ANN001
        raise KeyboardInterrupt

    for name in ("SIGTERM", "SIGBREAK"):
        sig = getattr(signal, name, None)
        if sig is not None:
            try:
                signal.signal(sig, handler)
            except (OSError, ValueError):
                pass


def handoff_command(python: Path, entry: Path, argv: list[str], *, gui: bool) -> list[str]:
    from .launcher import windowless_python

    interpreter = windowless_python(python) if gui else python
    return [str(interpreter), str(entry), *argv]


def run(argv: list[str] | None = None, *, gui: bool = False,
        entry: Path | None = None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    ui: ConsoleUI = DesktopUI() if gui else ConsoleUI()
    if gui or sys.stdout is None:
        procutil.redirect_std_streams(LOG_DIR / "chromastudio.log")
    args = parse_args(argv)
    _install_exit_signals()
    if sys.version_info < (3, 9):
        ui.fatal("需要 Python 3.9 或更高版本（推荐直接使用 ComfyUI 虚拟环境中的 Python）。")
        return 1

    ensure_config_file(args.config, ui.say)
    try:
        config = load_config(args.config)
    except ConfigError as exc:
        ui.fatal(str(exc))
        return 2
    if config.source:
        ui.say(f"配置文件：{config.source}")

    from . import launcher

    if not has_aiohttp():
        python = launcher.resolve_comfyui_python(config)
        if python and not os.environ.get(HANDOFF_ENV) and not same_file(python, sys.executable):
            entry = entry or (APP_ROOT / ("app_launcher.pyw" if gui else "start.py"))
            command = handoff_command(python, entry, argv, gui=gui)
            ui.say(f"当前 Python 缺少 aiohttp，改用 ComfyUI 的 Python 运行：{command[0]}")
            env = os.environ.copy()
            env[HANDOFF_ENV] = "1"
            if gui:  # 桌面模式：交给新进程后立即退出，不留任何窗口
                subprocess.Popen(command, env=env, close_fds=True, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 **procutil.popen_background_kwargs(hidden=True))
                return 0
            proc = subprocess.Popen(command, env=env)
            while True:
                try:
                    return proc.wait()
                except KeyboardInterrupt:
                    continue  # Ctrl+C 同时会发给子进程，由它负责清理后退出
        ui.fatal("缺少 aiohttp：请在 config.json 中设置 comfyui_python（ComfyUI 虚拟环境自带 aiohttp），"
                 "或执行 pip install -r requirements.txt。")
        return 1

    logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(message)s", datefmt="%H:%M:%S",
                        stream=sys.stdout)
    from .lifecycle import Lifecycle
    from .server import PortInUse, serve

    profile = EDGE_PROFILE_DIR
    if launcher.chromastudio_running(config.app_url):
        ui.say(f"ChromaStudio 已在运行：{config.app_url}")
        if not args.no_browser:
            launcher.open_app_window(config.app_url, profile)
        return 0

    if procutil.enable_kill_on_close():
        ui.say("已启用进程兜底：应用退出时 ComfyUI 与本地理解引擎会被系统一并结束。")

    exit_when_closed = not args.keep_running and not args.no_browser

    def on_ready(url: str):
        if args.no_browser:
            ui.say(f"界面地址：{url}（按 Ctrl+C 退出）")
            return None
        window = launcher.open_app_window(url, profile)
        ui.say(f"已用{window.how}打开：{url}")
        if exit_when_closed:
            ui.say("关闭应用窗口即可退出 ChromaStudio（ComfyUI 与理解引擎会一并关闭）。")
        return window

    async def main() -> str:
        lifecycle = Lifecycle(exit_when_closed=exit_when_closed)
        return await serve(config, on_ready=on_ready, manage_engine=not args.no_comfyui,
                           lifecycle=lifecycle)

    exit_code = 0
    try:
        reason = asyncio.run(main())
        ui.say(f"{reason}，正在退出…" if reason else "正在退出…")
    except KeyboardInterrupt:
        pass
    except PortInUse as exc:
        ui.fatal(f"端口 {exc.port} 已被其他程序占用：请关闭占用程序，或修改 config.json 中的 app_port。")
        exit_code = 1
    ui.say("已退出。")
    return exit_code
