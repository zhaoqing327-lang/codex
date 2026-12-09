"""声桥 VoiceBridge —— 微信语音助手。

两个功能合在一个软件里：
  * 录制导出：把电脑正在播放的声音（例如微信收藏里的语音）内录成音频文件；
  * 灌入发送：把音频文件通过虚拟声卡当作麦克风输入微信，发出语音条。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "声桥"
APP_NAME_EN = "VoiceBridge"
APP_TAGLINE = "微信语音助手"
APP_TITLE = f"{APP_NAME} · {APP_TAGLINE}"
VERSION = "1.0.0"
APP_USER_MODEL_ID = "VoiceBridge.WeChatVoice.Desktop"


def resource_dir() -> Path:
    """程序自带资源（assets 等）所在目录；兼容 PyInstaller 打包后的情况。"""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parent.parent


def assets_dir() -> Path:
    return resource_dir() / "assets"


def data_dir() -> Path:
    """配置和日志存放目录：Windows 下为 %APPDATA%\\VoiceBridge。"""
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    d = base / "VoiceBridge"
    d.mkdir(parents=True, exist_ok=True)
    return d


def default_output_dir() -> Path:
    music = Path.home() / "Music"
    return (music if music.is_dir() else Path.home()) / "声桥录音"
