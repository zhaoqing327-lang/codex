#!/usr/bin/env python3
"""ChromaStudio 一键启动器。

1. 若 ComfyUI（comfyui_url）未运行，且配置了 comfyui_dir（及 comfyui_python），
   在后台拉起 ``main.py --listen 127.0.0.1 --port 8188`` 并等待就绪；
2. 启动本地前端服务（默认 http://127.0.0.1:7860），端口返回 200 后
   用 ``msedge --app=...`` 打开无地址栏的独立应用窗口；
3. 退出（Ctrl+C 或关闭窗口）时关闭由本启动器拉起的 ComfyUI 子进程。

本文件只依赖标准库；当前 Python 缺少 aiohttp 时，会自动改用 ComfyUI 虚拟环境的 Python 运行。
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

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

HANDOFF_ENV = "CHROMASTUDIO_HANDOFF"


def say(message: str) -> None:
    print(f"[ChromaStudio] {message}", flush=True)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="ChromaStudio 一键启动器")
    parser.add_argument("--config", help="配置文件路径（默认 ./config.json）")
    parser.add_argument("--no-browser", action="store_true", help="不自动打开应用窗口")
    parser.add_argument("--no-comfyui", action="store_true", help="不检测 / 不自动启动 ComfyUI")
    parser.add_argument("--comfyui-timeout", type=float, default=180.0,
                        help="等待 ComfyUI 就绪的最长秒数（默认 180）")
    return parser.parse_args(argv)


def ensure_config_file(explicit: str | None) -> None:
    from chromastudio.config import CONFIG_ENV

    if explicit or os.environ.get(CONFIG_ENV):
        return
    config_path = ROOT / "config.json"
    example = ROOT / "config.example.json"
    if not config_path.exists() and example.exists():
        shutil.copyfile(example, config_path)
        say("已根据 config.example.json 生成 config.json，请按需修改 ComfyUI 路径与模型文件名。")


def has_aiohttp() -> bool:
    return importlib.util.find_spec("aiohttp") is not None


def same_file(a: Path, b: str) -> bool:
    try:
        return a.resolve() == Path(b).resolve()
    except OSError:
        return False


def handoff(python: Path, argv: list[str]) -> int:
    """用 ComfyUI 的 Python（自带 aiohttp）重新运行本脚本。"""
    say(f"当前 Python 缺少 aiohttp，改用 ComfyUI 的 Python 运行：{python}")
    env = os.environ.copy()
    env[HANDOFF_ENV] = "1"
    proc = subprocess.Popen([str(python), str(ROOT / "start.py"), *argv], env=env)
    while True:
        try:
            return proc.wait()
        except KeyboardInterrupt:
            continue  # Ctrl+C 同时会发给子进程，由它负责清理后退出


def _install_exit_signals() -> None:
    """让 SIGTERM / Ctrl+Break 与 Ctrl+C 一样走正常退出流程（关闭自己拉起的 ComfyUI）。"""

    def handler(signum, frame):  # noqa: ANN001
        raise KeyboardInterrupt

    for name in ("SIGTERM", "SIGBREAK"):
        sig = getattr(signal, name, None)
        if sig is not None:
            try:
                signal.signal(sig, handler)
            except (OSError, ValueError):
                pass


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    args = parse_args(argv)
    _install_exit_signals()
    if sys.version_info < (3, 9):
        say("需要 Python 3.9 或更高版本（推荐直接使用 ComfyUI 虚拟环境中的 Python）。")
        return 1

    ensure_config_file(args.config)
    from chromastudio.config import ConfigError, load_config

    try:
        config = load_config(args.config)
    except ConfigError as exc:
        say(str(exc))
        return 2
    if config.source:
        say(f"配置文件：{config.source}")

    from chromastudio import launcher

    if not has_aiohttp():
        python = launcher.resolve_comfyui_python(config)
        if python and not os.environ.get(HANDOFF_ENV) and not same_file(python, sys.executable):
            return handoff(python, argv)
        say("缺少 aiohttp：请在 config.json 中设置 comfyui_python（ComfyUI 虚拟环境自带 aiohttp），"
            "或执行 pip install -r requirements.txt。")
        return 1

    logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(message)s", datefmt="%H:%M:%S")
    from chromastudio.server import PortInUse, serve

    if launcher.chromastudio_running(config.app_url):
        say(f"ChromaStudio 已在运行：{config.app_url}")
        if not args.no_browser:
            launcher.open_app_window(config.app_url)
        return 0

    comfy = launcher.ComfyUIProcess(config)
    exit_code = 0
    try:
        if not args.no_comfyui:
            launcher.ensure_comfyui(config, comfy, say, timeout=args.comfyui_timeout)

        def on_ready(url: str) -> None:
            launcher.open_when_ready(url, say)

        def on_ready_quiet(url: str) -> None:
            if launcher.wait_http_ok(url, 30):
                say(f"界面地址：{url}（按 Ctrl+C 退出）")

        try:
            asyncio.run(serve(config, on_ready=on_ready_quiet if args.no_browser else on_ready))
        except PortInUse as exc:
            say(f"端口 {exc.port} 已被其他程序占用：请关闭占用程序，或修改 config.json 中的 app_port。")
            exit_code = 1
    except KeyboardInterrupt:
        pass
    finally:
        if comfy.started and comfy.exit_code is None:
            say("正在关闭由 ChromaStudio 启动的 ComfyUI…")
            try:
                comfy.stop()
            except KeyboardInterrupt:  # 再次按下 Ctrl+C：直接结束
                if comfy.proc is not None:
                    comfy.proc.kill()
            say("ComfyUI 已关闭。")
    say("已退出。")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
