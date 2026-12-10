"""ChromaStudio 桌面启动器：用 pythonw.exe 运行，全程不弹出任何命令行窗口。

双击桌面快捷方式（目标为 ComfyUI 虚拟环境的 pythonw.exe + 本文件）后：
1~2 秒内弹出 Edge 独立应用窗口 → 界面内展示绘画引擎热身状态 → 后台拉起 ComfyUI；
点击窗口右上角 × 关闭时，自动关闭 ComfyUI 与本地理解引擎，释放全部显存。

运行日志：logs/chromastudio.log；启动失败时以系统对话框提示原因。
安装桌面快捷方式：双击 install_shortcut.bat。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> int:
    try:
        from chromastudio.app import run
    except Exception as exc:  # noqa: BLE001 - 连模块都无法导入时也要给出提示
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(  # type: ignore[attr-defined]
                None, f"ChromaStudio 无法启动：{exc}", "ChromaStudio", 0x10)
        except Exception:  # noqa: BLE001
            pass
        return 1
    return run(sys.argv[1:], gui=True, entry=Path(__file__).resolve())


if __name__ == "__main__":
    sys.exit(main())
