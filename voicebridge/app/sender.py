"""灌入发送：读取音频 → （必要时切分）→ 加留白/音量 → 播放到虚拟声卡。"""
from __future__ import annotations

import itertools
import logging
import math
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

from . import media

log = logging.getLogger(__name__)

CANON_RATE = 48000
WECHAT_MAX_SEC = 60.0
Emit = Callable[[tuple], None]
_ids = itertools.count(1)


@dataclass
class SendItem:
    path: Path
    samples: np.ndarray          # 单声道 float32 @ CANON_RATE（整条文件共享同一数组）
    start: int = 0
    end: int = 0
    part: tuple[int, int] | None = None
    status: str = "ready"        # ready / playing / done / error
    id: int = 0

    def __post_init__(self) -> None:
        if not self.id:
            self.id = next(_ids)
        if not self.end:
            self.end = self.samples.size

    @property
    def title(self) -> str:
        name = self.path.stem
        return f"{name} · 第{self.part[0]}/{self.part[1]}段" if self.part else name

    @property
    def duration(self) -> float:
        return (self.end - self.start) / float(CANON_RATE)

    def clip(self) -> np.ndarray:
        return self.samples[self.start: self.end]


def load_items(path: Path, auto_split: bool, lead_sec: float, tail_sec: float) -> list[SendItem]:
    """读取一个文件，返回一个或多个待发送条目。"""
    samples = media.decode_mono(path, CANON_RATE)
    if samples.size < int(0.05 * CANON_RATE):
        raise media.MediaError("音频太短或是空的")
    max_sec = WECHAT_MAX_SEC - lead_sec - tail_sec - 1.0
    if auto_split and samples.size / CANON_RATE > max_sec:
        segs = media.split_points(samples, CANON_RATE, max_sec)
        return [SendItem(path, samples, a, b, (i + 1, len(segs))) for i, (a, b) in enumerate(segs)]
    return [SendItem(path, samples)]


def build_pcm(clip: np.ndarray, gain: float, lead_sec: float, tail_sec: float,
              rate: int = CANON_RATE) -> tuple[np.ndarray, bool]:
    """加上音量与前后留白。返回 (pcm, 是否触发了防爆音限制)。"""
    x = clip.astype(np.float32) * float(gain)
    peak = float(np.max(np.abs(x))) if x.size else 0.0
    limited = peak > 0.98
    if limited:
        x *= 0.98 / peak
    lead = np.zeros(int(max(0.0, lead_sec) * rate), np.float32)
    tail = np.zeros(int(max(0.0, tail_sec) * rate), np.float32)
    return np.concatenate([lead, x, tail]), limited


def chime(rate: int = CANON_RATE) -> np.ndarray:
    """“叮咚”提示音。"""
    parts = []
    for f, dur in ((880.0, 0.13), (1318.5, 0.22)):
        n = np.arange(int(dur * rate))
        env = np.exp(-n / (rate * dur / 3.5)) * np.minimum(1, n / (rate * 0.004))
        parts.append(0.22 * np.sin(2 * math.pi * f * n / rate) * env)
    return np.concatenate(parts).astype(np.float32)


class PlaybackJob:
    """后台播放一段 PCM。可同时在第二个设备（扬声器）上监听。

    事件：
      ("play_progress", tag, done_sec, total_sec)
      ("play_done", tag, completed: bool)
      ("play_error", tag, message)
      ("play_warn", tag, message)
    """

    def __init__(self, backend, tag: str, emit: Emit, device: str | None,
                 pcm: np.ndarray | None = None, rate: int = CANON_RATE,
                 loader: Callable[[], np.ndarray] | None = None,
                 monitor_device: str | None | bool = False) -> None:
        self.backend = backend
        self.tag = tag
        self.emit = emit
        self.device = device
        self.pcm = pcm
        self.rate = rate
        self.loader = loader
        self.monitor_device = monitor_device
        self.stop_event = threading.Event()
        self._thread = threading.Thread(target=self._run, name=f"vb-play-{tag}", daemon=True)

    def start(self) -> "PlaybackJob":
        self._thread.start()
        return self

    def stop(self) -> None:
        self.stop_event.set()

    @property
    def alive(self) -> bool:
        return self._thread.is_alive()

    def _run(self) -> None:
        try:
            pcm = self.pcm if self.pcm is not None else self.loader()  # type: ignore[misc]
            monitor = None
            if self.monitor_device is not False:
                monitor = threading.Thread(target=self._monitor, args=(pcm,), daemon=True)
                monitor.start()

            def progress(done: float, total: float) -> None:
                self.emit(("play_progress", self.tag, done, total))

            ok = self.backend.play(pcm, self.rate, self.device, self.stop_event, progress)
            if monitor is not None:
                if not ok:
                    self.stop_event.set()
                monitor.join(timeout=2)
            self.emit(("play_done", self.tag, bool(ok)))
        except Exception as e:
            log.exception("playback failed")
            self.emit(("play_error", self.tag, str(e)))

    def _monitor(self, pcm: np.ndarray) -> None:
        dev = None if self.monitor_device in (None, True) else self.monitor_device
        try:
            self.backend.play(pcm, self.rate, dev, self.stop_event, None)  # type: ignore[arg-type]
        except Exception as e:
            log.warning("monitor failed: %s", e)
            self.emit(("play_warn", self.tag, f"扬声器监听失败：{e}"))
