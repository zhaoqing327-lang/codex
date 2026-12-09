"""在桌面创建「声桥」快捷方式（安装脚本会调用）：python -m app.shortcut"""
from __future__ import annotations

import sys

from . import APP_NAME, APP_TITLE, assets_dir, winutil


def main() -> int:
    try:
        target, args, workdir = winutil.shortcut_target()
        path = winutil.create_desktop_shortcut(APP_NAME, target, args, workdir,
                                               str(assets_dir() / "icon.ico"), APP_TITLE)
        print(f"  已创建：{path}")
        return 0
    except Exception as e:  # noqa: BLE001
        print(f"  创建快捷方式失败：{e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
