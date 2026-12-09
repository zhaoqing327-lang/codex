"""简单的 JSON 配置存取。"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

from . import data_dir, default_output_dir

log = logging.getLogger(__name__)

DEFAULTS: dict[str, Any] = {
    # 录制导出
    "output_dir": "",            # 空 = 默认目录（音乐\声桥录音）
    "record_mode": "auto",       # auto（自动分段） / manual（手动）
    "record_format": "mp3",      # mp3 / wav / m4a
    "loopback_device": "",       # 空 = 跟随系统默认播放设备
    "silence_db": -45.0,         # 高于这个音量才算“有声音”
    "silence_sec": 1.5,          # 停顿多久算一条结束
    "min_voice_sec": 0.3,        # 有效声音短于这个长度的片段丢弃（防止误触发）
    "normalize": True,           # 保存时音量标准化
    "trim_manual": True,         # 手动录制时去掉首尾静音
    # 灌入发送
    "send_device": "",           # 空 = 自动选择虚拟声卡
    "gain": 1.0,                 # 音量倍数
    "lead_sec": 0.3,             # 开头留白
    "tail_sec": 0.6,             # 结尾留白
    "countdown": 0,              # 倒计时秒数
    "monitor": True,             # 同时在扬声器播放，方便自己听
    "auto_split": True,          # 超过 60 秒自动切分
    "chime": True,               # 灌入结束后提示音
    # 通用
    "hotkey_send": "F9",
    "hotkey_record": "F10",
    "last_page": "record",
    "geometry": "",
}


class Settings:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (data_dir() / "settings.json")
        self._data: dict[str, Any] = dict(DEFAULTS)
        self._load()

    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except Exception:  # 配置损坏时使用默认值
            log.exception("读取配置失败，使用默认配置")
            return
        if not isinstance(raw, dict):
            return
        for key, default in DEFAULTS.items():
            if key not in raw:
                continue
            value = raw[key]
            if isinstance(default, bool):
                if isinstance(value, bool):
                    self._data[key] = value
            elif isinstance(default, (int, float)):
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    self._data[key] = type(default)(value) if isinstance(default, float) else int(value)
            elif isinstance(value, type(default)):
                self._data[key] = value

    def __getitem__(self, key: str) -> Any:
        return self._data[key]

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)

    def set(self, key: str, value: Any) -> None:
        self._data[key] = value

    @property
    def output_dir(self) -> Path:
        value = self._data.get("output_dir") or ""
        return Path(value) if value else default_output_dir()

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)
        except Exception:
            log.exception("保存配置失败")
