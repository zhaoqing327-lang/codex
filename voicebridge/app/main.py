"""程序入口。

    python VoiceBridge.pyw            正常启动
    python VoiceBridge.pyw --demo     演示模式（不需要声卡，用于预览界面）
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
from logging.handlers import RotatingFileHandler

from . import APP_TITLE, APP_USER_MODEL_ID, VERSION, data_dir


def _fix_std_streams() -> None:
    # pythonw / 打包后的窗口程序没有控制台，sys.stdout 为 None，有些库往里写会报错
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))


def _setup_logging() -> None:
    handler = RotatingFileHandler(data_dir() / "voicebridge.log", maxBytes=512 * 1024, backupCount=1,
                                  encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    logging.getLogger("PIL").setLevel(logging.WARNING)


def main(argv: list[str] | None = None) -> int:
    _fix_std_streams()
    parser = argparse.ArgumentParser(prog="VoiceBridge")
    parser.add_argument("--demo", action="store_true", help="演示模式：不使用真实声卡")
    parser.add_argument("--selftest-ui", metavar="OUT_DIR", help="自动打开界面、截图并退出（测试用）")
    args = parser.parse_args(argv)

    _setup_logging()
    log = logging.getLogger("voicebridge")
    log.info("start v%s python %s", VERSION, sys.version.split()[0])

    from . import winutil

    if args.selftest_ui:
        from .selftest import run_ui_selftest

        return run_ui_selftest(args.selftest_ui, demo=args.demo)

    instance = winutil.SingleInstance("Local\\VoiceBridge.SingleInstance")
    if instance.already_running:
        if not winutil.focus_window(APP_TITLE):
            import tkinter.messagebox as mb

            mb.showinfo(APP_TITLE, "声桥已经在运行了，请在任务栏里找到它。")
        return 0
    winutil.set_app_user_model_id(APP_USER_MODEL_ID)

    import customtkinter as ctk

    from .audio import create_backend
    from .ui.app_window import VoiceBridgeApp

    ctk.set_appearance_mode("dark")
    app = VoiceBridgeApp(create_backend(demo=args.demo))
    app.mainloop()
    log.info("exit")
    return 0
