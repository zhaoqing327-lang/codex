"""音频设备层：Windows WASAPI 内录（loopback）与指定设备播放。

真实后端基于 PyAudioWPatch（带 WASAPI loopback 的 PyAudio 分支）；
另有一个演示后端（DemoBackend），用于在没有声卡的环境里预览界面和自测。
"""
from __future__ import annotations

import logging
import math
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

import numpy as np

from .media import resample

log = logging.getLogger(__name__)

try:  # pragma: no cover - 只在 Windows 上可用
    import pyaudiowpatch as pyaudio  # type: ignore

    _IMPORT_ERROR: Exception | None = None
except Exception as e:  # noqa: BLE001
    pyaudio = None
    _IMPORT_ERROR = e

LOOPBACK_SUFFIX = " [Loopback]"
_PA_LOCK = threading.RLock()

ChunkCallback = Callable[[np.ndarray], None]
ProgressCallback = Callable[[float, float], None]


class AudioError(Exception):
    """可以直接展示给用户的音频错误。"""


@dataclass
class DeviceInfo:
    name: str
    index: int = -1
    rate: int = 48000
    channels: int = 2
    is_default: bool = False

    @property
    def label(self) -> str:
        """给用户看的名字（去掉 [Loopback] 后缀）。"""
        return self.name[: -len(LOOPBACK_SUFFIX)] if self.name.endswith(LOOPBACK_SUFFIX) else self.name


@dataclass
class DeviceList:
    loopbacks: list[DeviceInfo] = field(default_factory=list)
    outputs: list[DeviceInfo] = field(default_factory=list)
    inputs: list[DeviceInfo] = field(default_factory=list)
    default_output: str | None = None
    error: str | None = None


_MIX_INPUT_KEYS = ("stereo mix", "立体声混音", "混音", "what u hear", "wave out", "cable output", "voicemeeter out")


def is_mix_input_name(name: str) -> bool:
    """“立体声混音”或虚拟声卡输出这类录音设备：录到的是电脑播放的声音，可以作为内录的备选来源。"""
    low = name.lower()
    return any(k in low for k in _MIX_INPUT_KEYS)


_VIRTUAL_KEYS = ("cable input", "vb-audio", "voicemeeter", "virtual audio", "virtual cable", "虚拟")


def is_virtual_name(name: str) -> bool:
    low = name.lower()
    return any(k in low for k in _VIRTUAL_KEYS)


def _virtual_rank(name: str) -> int | None:
    """越小越优先；None 表示不是虚拟声卡。

    VB-CABLE 会同时装两个输出：普通的 “CABLE Input”（双声道，接到 CABLE Output）和
    “CABLE In 16 Ch”（16 声道，有些系统上不可用），所以要避开后者。
    在某些系统上普通那个会被显示成 “Speakers (VB-Audio Virtual Cable)”。
    """
    low = name.lower()
    multi = "16 ch" in low or "16ch" in low
    if low.startswith("cable input") and not multi:
        return 0
    if "cable input" in low and not multi:
        return 1
    if "vb-audio virtual cable" in low and not multi:
        return 2
    if is_virtual_name(name) and not multi:
        return 3
    if is_virtual_name(name):
        return 9
    return None


def pick_virtual(outputs: list[DeviceInfo]) -> DeviceInfo | None:
    """在输出设备里找虚拟声卡，优先 VB-CABLE 的 CABLE Input。"""
    ranked = [(r, i, d) for i, d in enumerate(outputs) if (r := _virtual_rank(d.name)) is not None]
    return min(ranked)[2] if ranked else None


class CaptureHandle:
    """一次进行中的内录；调用 stop() 结束。"""

    rate: int = 48000
    device_name: str = ""

    def stop(self) -> None:  # pragma: no cover - interface
        raise NotImplementedError


# =========================================================================== 真实后端
class WasapiBackend:
    name = "WASAPI"

    def __init__(self) -> None:
        if sys.platform != "win32":
            self.ok, self.error = False, "录音/发送功能只能在 Windows 上使用"
        elif pyaudio is None:
            self.ok, self.error = False, f"音频组件 PyAudioWPatch 加载失败：{_IMPORT_ERROR}"
        else:
            self.ok, self.error = True, None

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _new_pa():
        with _PA_LOCK:
            return pyaudio.PyAudio()

    @staticmethod
    def _close_pa(p) -> None:
        with _PA_LOCK:
            try:
                p.terminate()
            except Exception:
                pass

    @staticmethod
    def _wasapi_index(p) -> int:
        return int(p.get_host_api_info_by_type(pyaudio.paWASAPI)["index"])

    @staticmethod
    def _iter_devices(p):
        for i in range(p.get_device_count()):
            try:
                yield p.get_device_info_by_index(i)
            except Exception:
                continue

    # ------------------------------------------------------------------ devices
    def list_devices(self) -> DeviceList:
        if not self.ok:
            return DeviceList(error=self.error)
        p = self._new_pa()
        try:
            wasapi = p.get_host_api_info_by_type(pyaudio.paWASAPI)
            wi = int(wasapi["index"])
            default_out = None
            try:
                if int(wasapi["defaultOutputDevice"]) >= 0:
                    default_out = p.get_device_info_by_index(int(wasapi["defaultOutputDevice"]))["name"]
            except Exception:
                pass
            result = DeviceList(default_output=default_out)
            for d in self._iter_devices(p):
                if int(d.get("hostApi", -1)) != wi:
                    continue
                info = DeviceInfo(name=str(d["name"]), index=int(d["index"]), rate=int(d["defaultSampleRate"]))
                if d.get("isLoopbackDevice"):
                    info.channels = max(1, int(d["maxInputChannels"]))
                    info.is_default = bool(default_out) and info.label == default_out
                    result.loopbacks.append(info)
                elif int(d["maxOutputChannels"]) > 0:
                    info.channels = int(d["maxOutputChannels"])
                    info.is_default = info.name == default_out
                    result.outputs.append(info)
                elif int(d["maxInputChannels"]) > 0:
                    info.channels = int(d["maxInputChannels"])
                    result.inputs.append(info)
            return result
        except Exception as e:
            log.exception("list devices failed")
            return DeviceList(error=f"读取声音设备失败：{e}")
        finally:
            self._close_pa(p)

    def _find_loopback(self, p, name: str | None) -> dict:
        wi = self._wasapi_index(p)
        loops = [d for d in self._iter_devices(p) if d.get("isLoopbackDevice") and int(d.get("hostApi", -1)) == wi]
        if not loops:
            raise AudioError("没有找到可以内录的播放设备（请确认电脑有扬声器/耳机设备并已启用）")
        if name:
            for d in loops:
                if d["name"] == name:
                    return d
            for d in loops:
                if d["name"].startswith(name.replace(LOOPBACK_SUFFIX, "")):
                    return d
        try:
            return p.get_default_wasapi_loopback()
        except Exception:
            return loops[0]

    def _find_output(self, p, name: str | None, host: str) -> dict | None:
        api_type = pyaudio.paWASAPI if host == "wasapi" else pyaudio.paMME
        try:
            api = p.get_host_api_info_by_type(api_type)
        except Exception:
            return None
        idx = int(api["index"])
        if not name:
            try:
                di = int(api["defaultOutputDevice"])
                return p.get_device_info_by_index(di) if di >= 0 else None
            except Exception:
                return None
        outs = [d for d in self._iter_devices(p)
                if int(d.get("hostApi", -1)) == idx and int(d["maxOutputChannels"]) > 0 and not d.get("isLoopbackDevice")]
        for d in outs:
            if d["name"] == name:
                return d
        if host == "mme":  # MME 设备名最多 31 个字符
            for d in outs:
                n = str(d["name"])
                if len(n) >= 8 and name.startswith(n):
                    return d
        return None

    def _open_output(self, p, name: str | None):
        candidates = []
        d = self._find_output(p, name, "wasapi")
        if d is not None:
            rate, ch = int(d["defaultSampleRate"]), int(d["maxOutputChannels"])
            candidates += [(d, rate, ch), (d, rate, 2)]
        d = self._find_output(p, name, "mme")
        if d is not None:
            candidates += [(d, 48000, 2), (d, 44100, 2), (d, 44100, 1)]
        if not candidates:
            raise AudioError(f"找不到输出设备：{name or '系统默认'}（设备可能已拔出或被禁用）")
        last: Exception | None = None
        for dev, rate, ch in candidates:
            try:
                with _PA_LOCK:
                    stream = p.open(format=pyaudio.paInt16, channels=ch, rate=rate, output=True,
                                    output_device_index=int(dev["index"]), frames_per_buffer=1024)
                return stream, rate, ch
            except Exception as e:  # 换一种参数再试
                last = e
        raise AudioError(f"无法打开输出设备 {name or '系统默认'}：{last}")

    # ------------------------------------------------------------------ capture
    def _find_capture(self, p, name: str | None) -> tuple[dict, bool]:
        """返回 (设备, 是否为 loopback)。名字正好是某个录音设备（如“立体声混音”）时直接用它录。"""
        if name and not name.endswith(LOOPBACK_SUFFIX):
            wi = self._wasapi_index(p)
            for d in self._iter_devices(p):
                if (int(d.get("hostApi", -1)) == wi and not d.get("isLoopbackDevice")
                        and int(d["maxInputChannels"]) > 0 and d["name"] == name):
                    return d, False
        return self._find_loopback(p, name), True

    def start_capture(self, loopback_name: str | None, on_chunk: ChunkCallback,
                      keepalive: bool = True) -> CaptureHandle:
        """开始内录。loopback_name 为播放设备的 “xxx [Loopback]” 名称、录音设备名称，或 None（系统默认播放设备）。"""
        if not self.ok:
            raise AudioError(self.error or "音频不可用")
        p = self._new_pa()
        try:
            dev, is_loopback = self._find_capture(p, loopback_name)
            rate = int(dev["defaultSampleRate"])
            ch = max(1, int(dev["maxInputChannels"]))

            def callback(in_data, frame_count, time_info, status):
                try:
                    a = np.frombuffer(in_data, dtype="<i2")
                    if ch > 1:
                        a = a[: a.size - a.size % ch].reshape(-1, ch).mean(axis=1)
                    on_chunk((a / 32768.0).astype(np.float32))
                except Exception:
                    log.exception("capture callback")
                return (None, pyaudio.paContinue)

            with _PA_LOCK:
                stream = p.open(format=pyaudio.paInt16, channels=ch, rate=rate, input=True,
                                input_device_index=int(dev["index"]), frames_per_buffer=1024,
                                stream_callback=callback)
            ka = self._open_keepalive(p, dev) if (keepalive and is_loopback) else None
            handle = _WasapiCapture(self, p, stream, ka)
            handle.rate = rate
            handle.device_name = str(dev["name"])
            return handle
        except AudioError:
            self._close_pa(p)
            raise
        except Exception as e:
            self._close_pa(p)
            raise AudioError(f"无法开始内录：{e}") from e

    def _open_keepalive(self, p, loop_dev: dict):
        """往被内录的设备持续播放“静音”，保证没声音时内录也有连续数据。"""
        base = str(loop_dev["name"]).replace(LOOPBACK_SUFFIX, "")
        target = self._find_output(p, base, "wasapi")
        if target is None:
            return None
        ch, rate = int(target["maxOutputChannels"]), int(target["defaultSampleRate"])
        cache: dict[int, bytes] = {}

        def callback(in_data, frame_count, time_info, status):
            b = cache.get(frame_count)
            if b is None:
                b = cache[frame_count] = bytes(frame_count * ch * 2)
            return (b, pyaudio.paContinue)

        try:
            with _PA_LOCK:
                return p.open(format=pyaudio.paInt16, channels=ch, rate=rate, output=True,
                              output_device_index=int(target["index"]), frames_per_buffer=1024,
                              stream_callback=callback)
        except Exception:
            log.warning("keepalive stream failed", exc_info=True)
            return None

    # ------------------------------------------------------------------ playback
    def play(self, mono: np.ndarray, rate: int, device_name: str | None,
             stop_event: threading.Event, on_progress: ProgressCallback | None = None) -> bool:
        """阻塞播放；正常播完返回 True，被中途停止返回 False。"""
        if not self.ok:
            raise AudioError(self.error or "音频不可用")
        p = self._new_pa()
        stream = None
        try:
            stream, dev_rate, ch = self._open_output(p, device_name)
            data = resample(mono, rate, dev_rate)
            pcm = (np.clip(data, -1.0, 1.0) * 32767.0).astype("<i2")
            if ch > 1:
                pcm = np.repeat(pcm[:, None], ch, axis=1)
            total = data.size / float(dev_rate)
            block = 2048
            pos = 0
            while pos < data.size:
                if stop_event.is_set():
                    return False
                chunk = pcm[pos: pos + block]
                stream.write(chunk.tobytes())
                pos += chunk.shape[0]
                if on_progress:
                    on_progress(pos / float(dev_rate), total)
            stream.stop_stream()  # 等缓冲区里的声音播完
            return not stop_event.is_set()
        finally:
            if stream is not None:
                with _PA_LOCK:
                    try:
                        stream.close()
                    except Exception:
                        pass
            self._close_pa(p)


class _WasapiCapture(CaptureHandle):
    def __init__(self, backend: WasapiBackend, p, stream, keepalive) -> None:
        self._backend, self._p, self._stream, self._keepalive = backend, p, stream, keepalive
        self._stopped = False

    def stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        for s in (self._stream, self._keepalive):
            if s is None:
                continue
            with _PA_LOCK:
                try:
                    s.stop_stream()
                except Exception:
                    pass
                try:
                    s.close()
                except Exception:
                    pass
        self._backend._close_pa(self._p)


# =========================================================================== 演示后端
class DemoBackend:
    """没有真实声卡时使用：生成模拟的语音波形，播放只是按实时速度“走进度”。"""

    name = "演示模式"

    def __init__(self, with_cable: bool = True) -> None:
        self.ok, self.error = True, None
        self.with_cable = with_cable

    def list_devices(self) -> DeviceList:
        spk = "扬声器 (Realtek(R) Audio)"
        outs = [DeviceInfo(spk, 0, is_default=True), DeviceInfo("耳机 (WH-1000XM5 Stereo)", 1)]
        if self.with_cable:
            outs.append(DeviceInfo("CABLE Input (VB-Audio Virtual Cable)", 2))
        loops = [DeviceInfo(d.name + LOOPBACK_SUFFIX, 10 + d.index, is_default=d.is_default) for d in outs]
        return DeviceList(loopbacks=loops, outputs=outs, default_output=spk)

    def start_capture(self, loopback_name: str | None, on_chunk: ChunkCallback,
                      keepalive: bool = True) -> CaptureHandle:
        return _DemoCapture(on_chunk)

    def play(self, mono: np.ndarray, rate: int, device_name: str | None,
             stop_event: threading.Event, on_progress: ProgressCallback | None = None) -> bool:
        total = mono.size / float(rate)
        t0 = time.monotonic()
        while True:
            if stop_event.wait(0.05):
                return False
            done = min(total, time.monotonic() - t0)
            if on_progress:
                on_progress(done, total)
            if done >= total:
                return True


class _DemoCapture(CaptureHandle):
    def __init__(self, on_chunk: ChunkCallback) -> None:
        self.rate = 48000
        self.device_name = "演示设备"
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(on_chunk,), daemon=True)
        self._thread.start()

    def _run(self, on_chunk: ChunkCallback) -> None:
        rng = np.random.default_rng(7)
        block = 1024
        t = 0
        # 说话 1.2~2.6 秒，停顿 2.2 秒，循环
        pattern: list[tuple[bool, float]] = []
        for _ in range(50):
            pattern += [(True, float(rng.uniform(1.2, 2.6))), (False, 2.2)]
        seg_i, seg_left = 0, int(pattern[0][1] * self.rate)
        next_time = time.monotonic()
        while not self._stop.is_set():
            speaking = pattern[seg_i % len(pattern)][0]
            n = np.arange(t, t + block)
            if speaking:
                env = 0.25 + 0.2 * np.abs(np.sin(2 * math.pi * 3.1 * n / self.rate))
                env *= 0.6 + 0.4 * np.abs(np.sin(2 * math.pi * 0.7 * n / self.rate))
                x = (rng.standard_normal(block) * 0.35 + np.sin(2 * math.pi * 180 * n / self.rate)) * env * 0.5
            else:
                x = rng.standard_normal(block) * 0.0005
            on_chunk(x.astype(np.float32))
            t += block
            seg_left -= block
            if seg_left <= 0:
                seg_i += 1
                seg_left = int(pattern[seg_i % len(pattern)][1] * self.rate)
            next_time += block / self.rate
            delay = next_time - time.monotonic()
            if delay > 0:
                time.sleep(delay)

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=1)


def create_backend(demo: bool = False):
    return DemoBackend() if demo else WasapiBackend()
