"""核心逻辑测试（不需要声卡，Linux / Windows 都能跑）：python -m pytest tests"""
from __future__ import annotations

import math
import queue
import sys
import threading
import time
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import media, winutil  # noqa: E402
from app.audio import DeviceInfo, pick_virtual  # noqa: E402
from app.recorder import RecordOptions, RecordSession, Segmenter  # noqa: E402
from app.sender import CANON_RATE, build_pcm, load_items  # noqa: E402
from app.settings import DEFAULTS, Settings  # noqa: E402

RATE = 48000


def tone(sec: float, amp: float = 0.3, rate: int = RATE) -> np.ndarray:
    n = np.arange(int(sec * rate))
    return (amp * np.sin(2 * math.pi * 300 * n / rate)).astype(np.float32)


def silence(sec: float, rate: int = RATE) -> np.ndarray:
    return np.zeros(int(sec * rate), np.float32)


def chunks(x: np.ndarray, size: int = 1024):
    for i in range(0, x.size, size):
        yield x[i: i + size]


# --------------------------------------------------------------------------- Segmenter
def test_segmenter_splits_on_pauses():
    seg = Segmenter(RATE, threshold_db=-45, silence_sec=1.0, min_voice_sec=0.3)
    signal = np.concatenate([silence(0.5), tone(1.0), silence(1.5), tone(0.8), silence(0.2)])
    clips = []
    for c in chunks(signal):
        clips += seg.feed(c)
    last = seg.flush()
    if last is not None:
        clips.append(last)
    assert len(clips) == 2
    d = [c.size / RATE for c in clips]
    assert 1.0 <= d[0] <= 1.0 + 0.3 + 0.35 + 0.05     # 声音 + 预录 + 尾巴
    assert 0.8 <= d[1] <= 0.8 + 0.3 + 0.35 + 0.05


def test_segmenter_keeps_short_pause_inside_one_clip():
    seg = Segmenter(RATE, threshold_db=-45, silence_sec=1.2)
    signal = np.concatenate([tone(0.8), silence(0.6), tone(0.8), silence(2.0)])
    clips = [c for ch in chunks(signal) for c in seg.feed(ch)]
    assert len(clips) == 1
    assert clips[0].size / RATE > 2.1


def test_segmenter_drops_clicks():
    seg = Segmenter(RATE, threshold_db=-45, silence_sec=0.5, min_voice_sec=0.3)
    signal = np.concatenate([silence(0.3), tone(0.05), silence(1.0)])
    clips = [c for ch in chunks(signal) for c in seg.feed(ch)]
    assert clips == []


# --------------------------------------------------------------------------- media
def test_split_points_respect_limit():
    x = np.concatenate([np.concatenate([tone(4.0), silence(0.5)]) for _ in range(30)])  # 135 秒
    segs = media.split_points(x, RATE, 58.0)
    assert len(segs) == 3
    assert segs[0][0] == 0 and segs[-1][1] == x.size
    for (a, b), (c, _) in zip(segs, segs[1:]):
        assert b == c
    for a, b in segs:
        assert (b - a) / RATE <= 58.0
    # 切点应落在静音处
    for _, b in segs[:-1]:
        assert abs(float(x[b])) < 1e-6


def test_resample_length():
    x = tone(1.0, rate=44100)
    y = media.resample(x, 44100, 48000)
    assert abs(y.size - 48000) <= 1


def test_wav_roundtrip(tmp_path: Path):
    x = tone(0.5)
    p = tmp_path / "a.wav"
    media.write_wav(p, x, RATE)
    y = media.read_wav_mono(p, RATE)
    assert y.size == x.size
    assert np.max(np.abs(x - y)) < 1e-3
    assert media.probe_duration(p) == pytest.approx(0.5, abs=0.01)


@pytest.mark.skipif(media.find_ffmpeg() is None, reason="no ffmpeg")
def test_mp3_save_and_decode(tmp_path: Path):
    x = np.concatenate([silence(0.2), tone(1.0), silence(0.2)])
    path, note = media.save_audio(x, RATE, tmp_path, "测试 语音", "mp3")
    assert note is None and path.suffix == ".mp3" and path.is_file()
    assert not list(tmp_path.glob("*.~tmp.wav"))
    y = media.decode_mono(path, RATE)
    assert abs(y.size / RATE - 1.4) < 0.1
    assert media.probe_duration(path) == pytest.approx(1.4, abs=0.1)


def test_silk_is_rejected(tmp_path: Path):
    p = tmp_path / "voice.amr"
    p.write_bytes(b"\x02#!SILK_V3" + b"\x00" * 100)
    with pytest.raises(media.MediaError):
        media.decode_mono(p)


def test_unique_path(tmp_path: Path):
    (tmp_path / "a.mp3").write_bytes(b"")
    assert media.unique_path(tmp_path, "a", "mp3").name == "a_2.mp3"


# --------------------------------------------------------------------------- sender
def test_build_pcm_adds_padding_and_limits():
    clip = tone(1.0, amp=0.8, rate=CANON_RATE)
    pcm, limited = build_pcm(clip, 2.0, 0.3, 0.5)
    assert limited
    assert pcm.size == int(0.3 * CANON_RATE) + clip.size + int(0.5 * CANON_RATE)
    assert np.max(np.abs(pcm)) <= 0.981
    pcm2, limited2 = build_pcm(clip * 0.5, 1.0, 0, 0)
    assert not limited2 and pcm2.size == clip.size


def test_load_items_splits_long_file(tmp_path: Path):
    x = np.concatenate([np.concatenate([tone(4.0, rate=16000), silence(0.6, rate=16000)]) for _ in range(16)])
    p = tmp_path / "long.wav"
    media.write_wav(p, x, 16000)
    items = load_items(p, True, 0.3, 0.6)
    assert len(items) == 2
    assert items[0].part == (1, 2)
    assert all(i.duration <= 58.2 for i in items)
    assert len(load_items(p, False, 0.3, 0.6)) == 1


def test_pick_virtual():
    outs = [DeviceInfo("扬声器 (Realtek(R) Audio)"), DeviceInfo("VoiceMeeter Input (VB-Audio VoiceMeeter VAIO)"),
            DeviceInfo("CABLE Input (VB-Audio Virtual Cable)")]
    assert pick_virtual(outs).name.startswith("CABLE Input")
    assert pick_virtual(outs[:2]).name.startswith("VoiceMeeter")
    assert pick_virtual(outs[:1]) is None
    # VB-CABLE 的 16 声道输出排在前面时，也要选普通的那个；有的系统里它叫 “Speakers (VB-Audio Virtual Cable)”
    ci = [DeviceInfo("CABLE In 16 Ch (VB-Audio Virtual Cable)"), DeviceInfo("Speakers (VB-Audio Virtual Cable)")]
    assert pick_virtual(ci).name.startswith("Speakers")
    assert pick_virtual(ci[:1]).name.startswith("CABLE In 16")
    user = [DeviceInfo("CABLE In 16ch (VB-Audio Virtual Cable)"), DeviceInfo("CABLE Input (VB-Audio Virtual Cable)")]
    assert pick_virtual(user).name.startswith("CABLE Input")


# --------------------------------------------------------------------------- recorder session
class FakeCapture:
    rate = RATE
    device_name = "fake"

    def __init__(self, signal: np.ndarray, on_chunk):
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, args=(signal, on_chunk), daemon=True)
        self._t.start()

    def _run(self, signal, on_chunk):
        for c in chunks(signal, 4800):
            if self._stop.is_set():
                return
            on_chunk(c)
            time.sleep(0.001)

    def stop(self):
        self._stop.set()
        self._t.join(2)


class FakeBackend:
    ok, error = True, None

    def __init__(self, signal):
        self.signal = signal

    def start_capture(self, name, on_chunk):
        return FakeCapture(self.signal, on_chunk)


def _run_session(tmp_path, signal, **kw):
    events: queue.Queue = queue.Queue()
    opts = RecordOptions(out_dir=tmp_path, fmt="wav", threshold_db=-45, silence_sec=1.0, **kw)
    s = RecordSession(FakeBackend(signal), opts, events.put)
    s.start()
    time.sleep(0.6)
    s.stop()
    s.join(10)
    out = []
    while not events.empty():
        out.append(events.get())
    return out


def test_record_session_auto(tmp_path: Path):
    signal = np.concatenate([silence(0.3), tone(1.0), silence(1.5), tone(0.6), silence(1.5)])
    events = _run_session(tmp_path, signal, mode="auto")
    saved = [e for e in events if e[0] == "rec_saved"]
    assert len(saved) == 2
    assert events[-1][0] == "rec_stopped" and events[-1][1] == 2
    assert all(Path(e[1]).is_file() for e in saved)
    assert any(e[0] == "rec_level" for e in events)


def test_record_session_manual_trims(tmp_path: Path):
    signal = np.concatenate([silence(1.0), tone(1.0), silence(1.0)])
    events = _run_session(tmp_path, signal, mode="manual", trim_manual=True)
    saved = [e for e in events if e[0] == "rec_saved"]
    assert len(saved) == 1
    assert 1.0 <= saved[0][2] <= 1.7
    assert not list(tmp_path.glob(".*tmp*"))


def test_record_session_manual_silence_not_saved(tmp_path: Path):
    events = _run_session(tmp_path, silence(2.0), mode="manual")
    assert not [e for e in events if e[0] == "rec_saved"]
    assert [e for e in events if e[0] == "rec_error"]


# --------------------------------------------------------------------------- misc
def test_parse_hotkey():
    assert winutil.parse_hotkey("F9") == (0, 0x78)
    assert winutil.parse_hotkey("Ctrl+Alt+S") == (0x3, ord("S"))
    assert winutil.parse_hotkey("Ctrl+Shift+F9") == (0x6, 0x78)
    assert winutil.parse_hotkey("关闭") is None
    assert winutil.parse_hotkey("Ctrl+") is None
    for spec in winutil.HOTKEY_CHOICES:
        assert spec == "关闭" or winutil.parse_hotkey(spec) is not None


def test_settings_roundtrip_and_validation(tmp_path: Path):
    p = tmp_path / "s.json"
    s = Settings(p)
    s.set("gain", 1.5)
    s.set("record_format", "wav")
    s.save()
    s2 = Settings(p)
    assert s2["gain"] == 1.5 and s2["record_format"] == "wav"
    p.write_text('{"gain": "loud", "monitor": 1, "countdown": 2, "unknown": 5}', encoding="utf-8")
    s3 = Settings(p)
    assert s3["gain"] == DEFAULTS["gain"]          # 类型不对 → 用默认值
    assert s3["monitor"] == DEFAULTS["monitor"]
    assert s3["countdown"] == 2
    p.write_text("not json", encoding="utf-8")
    assert Settings(p)["hotkey_send"] == "F9"
