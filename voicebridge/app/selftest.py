"""自动自测（开发和 CI 用，普通用户不需要）。

    python -m app.selftest --audio OUT_DIR    真机音频链路测试（需要 Windows + VB-CABLE）
    python VoiceBridge.pyw --selftest-ui OUT_DIR [--demo]   打开界面、走一遍流程、截图
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import os
import queue
import sys
import threading
import time
import traceback
from pathlib import Path

import numpy as np

from . import media
from .sender import CANON_RATE, PlaybackJob, build_pcm, load_items

log = logging.getLogger("selftest")


def _tone_bursts(rate: int, plan: list[tuple[float, bool]]) -> np.ndarray:
    parts = []
    for sec, loud in plan:
        n = np.arange(int(sec * rate))
        if loud:
            env = 0.5 + 0.5 * np.abs(np.sin(2 * math.pi * 2.5 * n / rate))
            x = 0.35 * env * (np.sin(2 * math.pi * 220 * n / rate) + 0.5 * np.sin(2 * math.pi * 330 * n / rate))
        else:
            x = np.zeros(n.size)
        parts.append(x)
    return np.concatenate(parts).astype(np.float32)


def make_samples(folder: Path) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    short = folder / "示例语音.wav"
    media.write_wav(short, _tone_bursts(CANON_RATE, [(0.2, False), (2.6, True), (0.3, False)]), CANON_RATE)
    long = folder / "一段很长的语音.wav"
    plan = []
    for i in range(16):
        plan += [(4.2, True), (0.6, False)]
    media.write_wav(long, _tone_bursts(16000, plan), 16000)
    return [short, long]


# =========================================================================== 界面自测
def run_ui_selftest(out_dir: str, demo: bool = False) -> int:
    import customtkinter as ctk

    from .audio import create_backend
    from .settings import Settings
    from .ui.app_window import VoiceBridgeApp

    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    samples = make_samples(out / "samples")
    settings = Settings(out / "settings.json")
    settings.set("output_dir", str(out / "recordings"))
    settings.set("countdown", 0)
    settings.set("chime", False)
    ctk.set_appearance_mode("dark")
    app = VoiceBridgeApp(create_backend(demo=demo), settings)
    result: dict = {"demo": demo, "shots": [], "errors": [], "events": []}

    def shot(name: str) -> None:
        try:
            from PIL import ImageGrab

            app.update()
            x, y = app.winfo_rootx(), app.winfo_rooty()
            w, h = app.winfo_width(), app.winfo_height()
            img = ImageGrab.grab(bbox=(x, y, x + w, y + h), all_screens=sys.platform == "win32")
            path = out / f"{name}.png"
            img.save(path)
            result["shots"].append(path.name)
        except Exception as e:  # 截图失败不算界面错误
            result["events"].append(f"screenshot {name} failed: {e}")

    steps: list[tuple[float, callable]] = []

    def at(delay: float, fn) -> None:
        steps.append((delay, fn))

    at(1.5, lambda: shot("1_record"))
    if demo:
        at(0.2, app.record_page.start)
        at(7.5, lambda: shot("2_record_live"))
        at(0.2, app.record_page.stop)
        at(2.5, lambda: shot("3_record_saved"))
    at(0.2, lambda: app.show_page("send"))
    at(0.3, lambda: app.send_page.add_files(samples))
    at(3.0, lambda: shot("4_send_queue"))
    if demo:
        at(0.2, app.send_page.on_send_click)
        at(1.6, lambda: shot("5_send_playing"))
        at(3.0, lambda: shot("6_send_done"))
    at(0.2, lambda: app.show_page("settings"))
    at(1.0, lambda: shot("7_settings"))
    at(0.2, lambda: app.show_page("record"))

    def run(i: int = 0) -> None:
        if i >= len(steps):
            finish()
            return
        delay, fn = steps[i]
        try:
            fn()
        except Exception as e:
            result["errors"].append(f"step {i}: {e!r}\n{traceback.format_exc()}")
        app.after(int(steps[i + 1][0] * 1000) if i + 1 < len(steps) else 300, lambda: run(i + 1))

    def finish() -> None:
        result["errors"] += app.callback_errors
        result["queue_items"] = len(app.send_page.items)
        result["recordings"] = sorted(p.name for p in (out / "recordings").glob("*") if p.is_file()) \
            if (out / "recordings").is_dir() else []
        app.on_close()

    app.after(int(steps[0][0] * 1000), run)
    app.mainloop()
    if result["queue_items"] < 2:
        result["errors"].append(f"expected >=2 queue items, got {result['queue_items']}")
    if demo and not result["recordings"]:
        result["errors"].append("demo recording produced no files")
    (out / "ui_result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if result["errors"] else 0


# =========================================================================== 音频链路自测（Windows）
def _capture_input(device_substr: str, seconds: float, started: threading.Event) -> tuple[np.ndarray, int]:
    """直接用 PyAudioWPatch 从某个录音设备（如 CABLE Output）录音，模拟微信的麦克风。"""
    import pyaudiowpatch as pyaudio  # type: ignore

    p = pyaudio.PyAudio()
    try:
        wi = p.get_host_api_info_by_type(pyaudio.paWASAPI)["index"]
        dev = None
        for i in range(p.get_device_count()):
            d = p.get_device_info_by_index(i)
            if d["hostApi"] == wi and d["maxInputChannels"] > 0 and not d.get("isLoopbackDevice") \
                    and device_substr.lower() in d["name"].lower():
                dev = d
                break
        if dev is None:
            raise RuntimeError(f"input device '{device_substr}' not found")
        rate, ch = int(dev["defaultSampleRate"]), int(dev["maxInputChannels"])
        stream = p.open(format=pyaudio.paInt16, channels=ch, rate=rate, input=True,
                        input_device_index=dev["index"], frames_per_buffer=1024)
        started.set()
        frames = []
        for _ in range(int(seconds * rate / 1024)):
            frames.append(stream.read(1024, exception_on_overflow=False))
        stream.stop_stream()
        stream.close()
        a = np.frombuffer(b"".join(frames), "<i2").astype(np.float32) / 32768.0
        return a.reshape(-1, ch).mean(axis=1), rate
    finally:
        p.terminate()


def _raw_blocking_loopback(loop_name: str, play) -> tuple[float, str]:
    """不经过本程序封装，直接按 PyAudioWPatch 官方示例的方式阻塞读取内录，作对照。"""
    import pyaudiowpatch as pyaudio  # type: ignore

    p = pyaudio.PyAudio()
    try:
        dev = next(d for d in p.get_loopback_device_info_generator() if d["name"] == loop_name)
        ch, rate = int(dev["maxInputChannels"]), int(dev["defaultSampleRate"])
        stream = p.open(format=pyaudio.paInt16, channels=ch, rate=rate, input=True,
                        input_device_index=dev["index"], frames_per_buffer=1024)
        frames: list[bytes] = []
        stop = threading.Event()

        def reader() -> None:
            while not stop.is_set():
                frames.append(stream.read(1024, exception_on_overflow=False))

        t = threading.Thread(target=reader, daemon=True)
        t.start()
        play()
        time.sleep(0.3)
        stop.set()
        t.join(3)
        stream.stop_stream()
        stream.close()
        a = np.frombuffer(b"".join(frames), "<i2").astype(np.float32) / 32768.0
        pk = float(np.max(np.abs(a))) if a.size else 0.0
        return pk, f"frames={len(frames)} peak={pk:.4f} ch={ch} rate={rate}"
    finally:
        p.terminate()


def run_audio_selftest(out_dir: str) -> int:
    from .audio import WasapiBackend, pick_virtual
    from .recorder import RecordOptions, RecordSession

    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    report: dict = {"checks": [], "errors": []}

    def note(name: str, detail: str) -> None:
        report.setdefault("notes", []).append({"name": name, "detail": detail})
        print(f"NOTE {name} — {detail}", flush=True)

    def check(name: str, ok: bool, detail: str = "") -> None:
        report["checks"].append({"name": name, "ok": ok, "detail": detail})
        print(("PASS " if ok else "FAIL ") + name + (f" — {detail}" if detail else ""), flush=True)
        if not ok:
            report["errors"].append(name)

    backend = WasapiBackend()
    check("backend loads", backend.ok, backend.error or "")
    if not backend.ok:
        return _finish(out, report)
    devices = backend.list_devices()
    report["devices"] = {
        "outputs": [d.name for d in devices.outputs],
        "loopbacks": [d.name for d in devices.loopbacks],
        "inputs": [d.name for d in devices.inputs],
        "default_output": devices.default_output,
    }
    print(json.dumps(report["devices"], ensure_ascii=False, indent=2), flush=True)
    check("device list", devices.error is None and bool(devices.outputs), devices.error or "")
    cable = pick_virtual(devices.outputs)
    check("virtual cable detected", cable is not None, cable.name if cable else "")
    if cable is None:
        return _finish(out, report)
    loop_name = next((d.name for d in devices.loopbacks if d.label == cable.name), None)
    check("cable loopback present", loop_name is not None, loop_name or "")

    # --- 0. 直接内录诊断：播放测试音的同时内录，看能不能收到声音 ---------------------
    probe = _tone_bursts(CANON_RATE, [(0.3, False), (1.5, True), (0.3, False)])

    def diag_capture(label: str, keepalive: bool) -> float:
        got: list[np.ndarray] = []
        cap = backend.start_capture(loop_name, got.append, keepalive=keepalive)
        t0 = time.monotonic()
        backend.play(probe, CANON_RATE, cable.name, threading.Event(), None)
        time.sleep(0.3)
        cap.stop()
        elapsed = time.monotonic() - t0
        raw = np.concatenate(got) if got else np.zeros(0, np.float32)
        pk = float(np.max(np.abs(raw))) if raw.size else 0.0
        note(f"loopback[{label}]", f"chunks={len(got)} samples={raw.size} expected~{int(elapsed * cap.rate)} "
                                   f"rate={cap.rate} peak={pk:.4f} rms={media.db(raw):.1f}dB")
        if raw.size:
            media.write_wav(out / f"loopback_{label}.wav", raw, cap.rate)
        return pk

    pk_ka = diag_capture("callback+keepalive", True)
    pk_plain = diag_capture("callback", False)
    try:
        ref_peak, ref_detail = _raw_blocking_loopback(loop_name, lambda: backend.play(
            probe, CANON_RATE, cable.name, threading.Event(), None))
    except Exception as e:  # noqa: BLE001
        ref_peak, ref_detail = -1.0, f"error {e!r}"
    note("loopback[reference: PyAudioWPatch blocking example]", ref_detail)
    loop_ok = max(pk_ka, pk_plain) > 0.05
    if loop_ok:
        check("loopback hears the played signal", True, f"keepalive={pk_ka:.3f} plain={pk_plain:.3f}")
        rec_source = loop_name
    elif ref_peak <= 0.05:
        # 连参考实现也录不到声音：这台机器（CI 服务器）不支持对该设备内录，不是程序的问题。
        rec_source = next((d.name for d in devices.inputs if "cable output" in d.name.lower()), None)
        note("loopback unavailable on this machine",
             f"reference implementation is silent too; recorder tests use input device {rec_source!r}")
        check("fallback capture device present", rec_source is not None, str(rec_source))
    else:
        check("loopback hears the played signal", False,
              f"reference hears peak={ref_peak:.3f} but ours keepalive={pk_ka:.3f} plain={pk_plain:.3f}")
        rec_source = loop_name

    # --- 1. 录制导出：自动分段 -------------------------------------------------
    events: queue.Queue = queue.Queue()
    rec_dir = out / "recordings"
    opts = RecordOptions(mode="auto", fmt="mp3", out_dir=rec_dir, loopback=rec_source,
                         threshold_db=-45, silence_sec=1.2, min_voice_sec=0.3)
    session = RecordSession(backend, opts, events.put)
    session.start()
    signal = _tone_bursts(CANON_RATE, [(0.8, False), (1.0, True), (2.4, False), (0.8, True), (2.4, False)])
    stop = threading.Event()
    played = backend.play(signal, CANON_RATE, cable.name, stop, None)
    check("play test bursts to cable", played)
    time.sleep(0.5)
    session.stop()
    saved = []
    max_level = -120.0
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            ev = events.get(timeout=1)
        except queue.Empty:
            continue
        if ev[0] == "rec_level":
            max_level = max(max_level, ev[1])
        elif ev[0] == "rec_saved":
            saved.append((Path(ev[1]).name, round(ev[2], 2), ev[3]))
        elif ev[0] == "rec_error":
            report["errors"].append(ev[1])
        elif ev[0] == "rec_stopped":
            break
    report["auto_clips"] = saved
    check("auto split saved 2 clips", len(saved) == 2,
          json.dumps(saved, ensure_ascii=False) + f" max_level={max_level:.1f}dB")
    if len(saved) == 2:
        d1, d2 = saved[0][1], saved[1][1]
        check("clip durations plausible", 1.0 <= d1 <= 2.3 and 0.8 <= d2 <= 2.1, f"{d1}s, {d2}s")
        check("saved as mp3", all(n.endswith(".mp3") for n, _, _ in saved))

    # --- 2. 录制导出：手动 ------------------------------------------------------
    events = queue.Queue()
    opts2 = RecordOptions(mode="manual", fmt="wav", out_dir=rec_dir, loopback=rec_source, threshold_db=-45)
    session = RecordSession(backend, opts2, events.put)
    session.start()
    backend.play(_tone_bursts(CANON_RATE, [(0.6, False), (1.5, True), (0.6, False)]), CANON_RATE,
                 cable.name, threading.Event(), None)
    session.stop()
    manual = []
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            ev = events.get(timeout=1)
        except queue.Empty:
            continue
        if ev[0] == "rec_saved":
            manual.append((Path(ev[1]).name, round(ev[2], 2)))
        elif ev[0] == "rec_stopped":
            break
    check("manual take saved & trimmed", len(manual) == 1 and 1.4 <= manual[0][1] <= 2.4, str(manual))

    # --- 3. 灌入发送：文件 → CABLE Input → CABLE Output（微信麦克风那一端） ------------
    sample = make_samples(out / "samples")[0]
    items = load_items(sample, True, 0.3, 0.6)
    pcm, _ = build_pcm(items[0].clip(), 1.0, 0.3, 0.6)
    started = threading.Event()
    box: dict = {}

    def cap() -> None:
        try:
            box["data"] = _capture_input("CABLE Output", 5.0, started)
        except Exception as e:  # noqa: BLE001
            box["error"] = repr(e)
            started.set()

    t = threading.Thread(target=cap)
    t.start()
    started.wait(5)
    time.sleep(0.3)
    ev_q: queue.Queue = queue.Queue()
    PlaybackJob(backend, "send:1", ev_q.put, cable.name, pcm=pcm, monitor_device=None).start()
    done = None
    progress = 0
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        try:
            ev = ev_q.get(timeout=1)
        except queue.Empty:
            continue
        if ev[0] == "play_progress":
            progress += 1
        elif ev[0] in ("play_done", "play_error"):
            done = ev
            break
    t.join(10)
    check("send playback finished", done is not None and done[0] == "play_done" and done[2] is True, str(done))
    check("send progress events", progress > 5, str(progress))
    if "data" in box:
        mic, mic_rate = box["data"]
        level = media.db(mic)
        peak = float(np.max(np.abs(mic))) if mic.size else 0.0
        check("signal arrives at CABLE Output (WeChat mic side)", peak > 0.05, f"peak={peak:.3f} rms={level:.1f}dB")
        media.write_wav(out / "cable_output_capture.wav", mic, mic_rate)
    else:
        check("signal arrives at CABLE Output (WeChat mic side)", False, box.get("error", "no data"))

    # --- 4. 解码 / 切分 ---------------------------------------------------------
    long_items = load_items(make_samples(out / "samples")[1], True, 0.3, 0.6)
    check("long file auto-split", len(long_items) == 2 and all(i.duration <= 58.2 for i in long_items),
          str([round(i.duration, 1) for i in long_items]))
    return _finish(out, report)


def _finish(out: Path, report: dict) -> int:
    (out / "audio_result.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if os.environ.get("GITHUB_ACTIONS"):
        for c in report["checks"]:
            level = "notice" if c["ok"] else "error"
            msg = f"{'PASS' if c['ok'] else 'FAIL'} {c['name']} {c['detail']}".replace("\n", " ")[:900]
            print(f"::{level} title=audio selftest::{msg}", flush=True)
    print("RESULT:", "OK" if not report["errors"] else f"FAILED {report['errors']}", flush=True)
    return 1 if report["errors"] else 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--audio", metavar="OUT_DIR")
    ap.add_argument("--ui", metavar="OUT_DIR")
    ap.add_argument("--demo", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO)
    if a.audio:
        return run_audio_selftest(a.audio)
    if a.ui:
        return run_ui_selftest(a.ui, demo=a.demo)
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
