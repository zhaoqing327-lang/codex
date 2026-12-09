"""录制导出：内录 → 自动分段 / 手动录制 → 保存成文件。"""
from __future__ import annotations

import collections
import logging
import queue
import threading
import time
import wave
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

import numpy as np

from . import media

log = logging.getLogger(__name__)

Emit = Callable[[tuple], None]


@dataclass
class RecordOptions:
    mode: str = "auto"            # auto / manual
    fmt: str = "mp3"
    out_dir: Path = Path(".")
    loopback: str | None = None
    threshold_db: float = -45.0
    silence_sec: float = 1.5
    min_voice_sec: float = 0.3
    normalize: bool = True
    trim_manual: bool = True
    prefix: str = "语音"


class Segmenter:
    """把连续的音频流按“有声—停顿”切成一段一段。

    * 音量高于阈值即开始一段，开头额外保留 preroll 秒，避免吞掉第一个字；
    * 安静持续 silence_sec 秒即结束这一段，结尾只保留 tail_keep 秒；
    * 有效声音总长不足 min_voice_sec 的片段（比如点击声）会被丢弃。
    """

    def __init__(self, rate: int, threshold_db: float = -45.0, silence_sec: float = 1.5,
                 min_voice_sec: float = 0.3, preroll_sec: float = 0.3, tail_keep_sec: float = 0.35,
                 max_clip_sec: float = 600.0, hysteresis_db: float = 6.0) -> None:
        self.rate = rate
        self.threshold_db = threshold_db
        self.hysteresis_db = hysteresis_db
        self.silence_len = int(silence_sec * rate)
        self.min_voice_len = int(min_voice_sec * rate)
        self.preroll_len = int(preroll_sec * rate)
        self.tail_keep_len = int(tail_keep_sec * rate)
        self.max_clip_len = int(max_clip_sec * rate)
        self.active = False
        self._pre: collections.deque[np.ndarray] = collections.deque()
        self._pre_len = 0
        self._clip: list[np.ndarray] = []
        self._clip_len = 0
        self._tail: list[np.ndarray] = []
        self._tail_len = 0
        self._voice_len = 0

    def _is_loud(self, chunk: np.ndarray) -> bool:
        thr = self.threshold_db - (self.hysteresis_db if self.active else 0.0)
        return media.db(chunk) >= thr

    def _push_pre(self, chunk: np.ndarray) -> None:
        self._pre.append(chunk)
        self._pre_len += chunk.size
        while self._pre and self._pre_len - self._pre[0].size >= self.preroll_len:
            self._pre_len -= self._pre.popleft().size

    def feed(self, chunk: np.ndarray) -> list[np.ndarray]:
        done: list[np.ndarray] = []
        if chunk.size == 0:
            return done
        loud = self._is_loud(chunk)
        if not self.active:
            if loud:
                self.active = True
                self._clip = list(self._pre) + [chunk]
                self._clip_len = self._pre_len + chunk.size
                self._pre.clear()
                self._pre_len = 0
                self._voice_len = chunk.size
            else:
                self._push_pre(chunk)
            return done

        if loud:
            if self._tail:
                self._clip.extend(self._tail)
                self._clip_len += self._tail_len
                self._tail, self._tail_len = [], 0
            self._clip.append(chunk)
            self._clip_len += chunk.size
            self._voice_len += chunk.size
        else:
            self._tail.append(chunk)
            self._tail_len += chunk.size
            if self._tail_len >= self.silence_len:
                clip = self._finish()
                if clip is not None:
                    done.append(clip)
                return done
        if self._clip_len >= self.max_clip_len:
            clip = self._finish()
            if clip is not None:
                done.append(clip)
        return done

    def _finish(self) -> np.ndarray | None:
        tail = np.concatenate(self._tail) if self._tail else np.zeros(0, np.float32)
        parts = self._clip + [tail[: self.tail_keep_len]]
        voice_len = self._voice_len
        # 结束后的静音尾巴可以作为下一段的“预录”
        self.active = False
        self._clip, self._clip_len = [], 0
        self._tail, self._tail_len = [], 0
        self._voice_len = 0
        self._pre.clear()
        self._pre_len = 0
        if tail.size:
            self._push_pre(tail[-self.preroll_len:] if self.preroll_len else tail[:0])
        if voice_len < self.min_voice_len:
            return None
        return np.concatenate(parts).astype(np.float32)

    def flush(self) -> np.ndarray | None:
        if not self.active:
            return None
        return self._finish()


class ManualTake:
    """手动录制：边录边写入临时 WAV（不占内存），结束时可裁掉首尾静音。"""

    def __init__(self, folder: Path, rate: int, threshold_db: float) -> None:
        self.rate = rate
        self.threshold_db = threshold_db
        folder.mkdir(parents=True, exist_ok=True)
        self.tmp = media.unique_path(folder, f".rec-{datetime.now():%H%M%S}.~tmp", "wav")
        self._w = wave.open(str(self.tmp), "wb")
        self._w.setnchannels(1)
        self._w.setsampwidth(2)
        self._w.setframerate(rate)
        self.length = 0
        self.first_loud: int | None = None
        self.last_loud: int | None = None
        self.peak = 0.0

    def write(self, chunk: np.ndarray) -> None:
        if media.db(chunk) >= self.threshold_db:
            if self.first_loud is None:
                self.first_loud = self.length
            self.last_loud = self.length + chunk.size
        if chunk.size:
            self.peak = max(self.peak, float(np.max(np.abs(chunk))))
        self._w.writeframes((np.clip(chunk, -1, 1) * 32767).astype("<i2").tobytes())
        self.length += chunk.size

    def close(self) -> None:
        try:
            self._w.close()
        except Exception:
            pass

    def bounds(self, trim: bool, margin_sec: float = 0.3) -> tuple[int, int]:
        if not trim or self.first_loud is None or self.last_loud is None:
            return 0, self.length
        m = int(margin_sec * self.rate)
        return max(0, self.first_loud - m), min(self.length, self.last_loud + m)


class RecordSession:
    """一次录制会话。线程安全地通过 emit() 把事件发回界面。

    事件：
      ("rec_level", db, in_clip)          实时音量
      ("rec_state", "listening"|"recording", saved_count)
      ("rec_saved", path, seconds, note)  一条录音已保存
      ("rec_error", message)
      ("rec_stopped", saved_count)
    """

    def __init__(self, backend, opts: RecordOptions, emit: Emit) -> None:
        self.backend = backend
        self.opts = opts
        self.emit = emit
        self.saved = 0
        self.rate = 48000
        self._q: queue.Queue[np.ndarray] = queue.Queue()
        self._stop = threading.Event()
        self._capture = None
        self._worker: threading.Thread | None = None
        self._saver_q: queue.Queue = queue.Queue()
        self._saver: threading.Thread | None = None
        self.device_name = ""

    # ------------------------------------------------------------------ control
    def start(self) -> None:
        self.opts.out_dir.mkdir(parents=True, exist_ok=True)
        self._capture = self.backend.start_capture(self.opts.loopback, self._q.put)
        self.rate = int(self._capture.rate)
        self.device_name = self._capture.device_name
        self._saver = threading.Thread(target=self._save_loop, name="vb-saver", daemon=True)
        self._saver.start()
        self._worker = threading.Thread(target=self._run, name="vb-recorder", daemon=True)
        self._worker.start()

    def stop(self) -> None:
        self._stop.set()
        cap, self._capture = self._capture, None
        if cap is not None:
            try:
                cap.stop()
            except Exception:
                log.exception("stop capture")

    def join(self, timeout: float = 10.0) -> None:
        if self._worker:
            self._worker.join(timeout)

    # ------------------------------------------------------------------ worker
    def _run(self) -> None:
        o = self.opts
        seg = Segmenter(self.rate, o.threshold_db, o.silence_sec, o.min_voice_sec) if o.mode == "auto" else None
        take = None
        try:
            if seg is None:
                take = ManualTake(o.out_dir, self.rate, o.threshold_db)
            last_data = time.monotonic()
            last_emit = 0.0
            peak_db = -120.0
            state = None
            while True:
                try:
                    chunk = self._q.get(timeout=0.05)
                    last_data = time.monotonic()
                except queue.Empty:
                    if self._stop.is_set():
                        break
                    gap = time.monotonic() - last_data
                    if gap < 0.3:
                        continue
                    # 设备暂时没有送来数据（系统完全静音时可能出现），用静音补齐时间轴
                    chunk = np.zeros(int(gap * self.rate), np.float32)
                    last_data = time.monotonic()
                peak_db = max(peak_db, media.db(chunk))
                if seg is not None:
                    for clip in seg.feed(chunk):
                        self._enqueue_clip(clip)
                    in_clip = seg.active
                else:
                    take.write(chunk)
                    in_clip = True
                now = time.monotonic()
                if now - last_emit >= 0.045:
                    self.emit(("rec_level", peak_db, in_clip))
                    peak_db, last_emit = -120.0, now
                new_state = "recording" if in_clip else "listening"
                if new_state != state:
                    state = new_state
                    self.emit(("rec_state", state, self.saved + self._saver_q.qsize()))
            if seg is not None:
                clip = seg.flush()
                if clip is not None:
                    self._enqueue_clip(clip)
            elif take is not None:
                take.close()
                self._saver_q.put(("take", take))
        except Exception as e:
            log.exception("record worker")
            self.emit(("rec_error", f"录音出错：{e}"))
            if take is not None:
                take.close()
                self._saver_q.put(("take", take))
        finally:
            self.stop()  # 出错退出时也要关掉声卡
            self._saver_q.put(None)
            if self._saver:
                self._saver.join(timeout=120)
            self.emit(("rec_stopped", self.saved))

    def _enqueue_clip(self, clip: np.ndarray) -> None:
        self._saver_q.put(("clip", clip))
        self.emit(("rec_state", "listening", self.saved + self._saver_q.qsize()))

    # ------------------------------------------------------------------ saving
    def _stem(self) -> str:
        return f"{self.opts.prefix}_{datetime.now():%Y%m%d_%H%M%S}"

    def _save_loop(self) -> None:
        while True:
            job = self._saver_q.get()
            if job is None:
                break
            kind, payload = job
            try:
                if kind == "clip":
                    self._save_clip(payload)
                else:
                    self._save_take(payload)
            except Exception as e:
                log.exception("save failed")
                self.emit(("rec_error", f"保存失败：{e}"))

    def _save_clip(self, clip: np.ndarray) -> None:
        if self.opts.normalize:
            clip = media.normalize_peak(clip)
        path, note = media.save_audio(clip, self.rate, self.opts.out_dir, self._stem(), self.opts.fmt)
        self.saved += 1
        self.emit(("rec_saved", path, clip.size / float(self.rate), note))

    def _save_take(self, take: ManualTake) -> None:
        """手动录制的长音频：直接从临时 WAV 流式裁剪/转码，不整段读进内存。"""
        o = self.opts
        try:
            start, end = take.bounds(o.trim_manual)
            if end - start < int(0.2 * take.rate) or take.first_loud is None:
                self.emit(("rec_error", "这次没有录到声音，未保存（请确认微信里在播放语音、电脑没有静音）"))
                return
            gain = media.normalize_gain(take.peak) if o.normalize else 1.0
            fmt = o.fmt
            note = None
            out = media.unique_path(o.out_dir, self._stem(), fmt)
            if fmt != "wav" and media.find_ffmpeg():
                try:
                    media.encode_file(take.tmp, out, fmt, start / take.rate, end / take.rate, gain)
                except Exception as e:
                    log.warning("encode take failed: %s", e)
                    out.unlink(missing_ok=True)
                    fmt, note = "wav", f"转成 {o.fmt.upper()} 失败，已保存为 WAV"
            elif fmt != "wav":
                fmt, note = "wav", "缺少 ffmpeg，已保存为 WAV"
            if fmt == "wav":
                out = media.unique_path(o.out_dir, self._stem(), "wav")
                self._copy_wav_range(take, out, start, end, gain)
            self.saved += 1
            self.emit(("rec_saved", out, (end - start) / float(take.rate), note))
        finally:
            try:
                take.tmp.unlink(missing_ok=True)
            except Exception:
                pass

    @staticmethod
    def _copy_wav_range(take: ManualTake, out: Path, start: int, end: int, gain: float) -> None:
        block = take.rate * 5
        with wave.open(str(take.tmp), "rb") as src, wave.open(str(out), "wb") as dst:
            dst.setnchannels(1)
            dst.setsampwidth(2)
            dst.setframerate(take.rate)
            src.setpos(start)
            left = end - start
            while left > 0:
                n = min(block, left)
                a = np.frombuffer(src.readframes(n), "<i2")
                if a.size == 0:
                    break
                if abs(gain - 1.0) > 1e-3:
                    a = np.clip(a.astype(np.float32) * gain, -32768, 32767).astype("<i2")
                dst.writeframes(a.tobytes())
                left -= a.size
