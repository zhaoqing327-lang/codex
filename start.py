#!/usr/bin/env python3
"""ChromaStudio 启动器（控制台 / 调试模式，launch.bat 调用它；日常使用请用桌面快捷方式）。

1. 启动本地界面服务（默认 http://127.0.0.1:7860），立即用 ``msedge --app=...`` 打开无地址栏的
   独立窗口；绘画引擎热身期间界面显示纸面加载状态；
2. 若 ComfyUI（comfyui_url）未运行且配置了 comfyui_dir，在后台拉起并监控；
3. 关闭应用窗口（或按 Ctrl+C）时，依次停止生成任务、本地理解引擎与由本启动器拉起的 ComfyUI。

本文件只依赖标准库；当前 Python 缺少 aiohttp 时，会自动改用 ComfyUI 虚拟环境的 Python 运行。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main(argv: list[str] | None = None) -> int:
    from chromastudio.app import run

    return run(argv, gui=False, entry=ROOT / "start.py")


if __name__ == "__main__":
    sys.exit(main())
