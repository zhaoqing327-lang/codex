"""音频文件的读取、保存、切分（依赖 numpy；读写 MP3/M4A 等格式依赖 ffmpeg）。"""
from __future__ import annotations

import logging
import re
import shutil
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np

from . import resource_dir

log = logging.getLogger(__name__)

AUDIO_EXTS = {
    ".mp3", ".wav", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".flac", ".wma", ".amr",
    ".mp4", ".m4v", ".mov", ".webm", ".3gp", ".caf", ".aif", ".aiff", ".mka", ".ape",
}
SAVE_FORMATS = ("mp3", "wav", "m4a")

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
_UNSET = object()
_ffmpeg_path: object = _UNSET


class MediaError(Exception):
    """可以直接展示给用户的错误。"""


# --------------------------------------------------------------------------- ffmpeg
def find_ffmpeg() -> str | None:
    global _ffmpeg_path
    if _ffmpeg_path is not _UNSET:
        return _ffmpeg_path  # type: ignore[return-value]
    found: str | None = None
    exe = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"
    for cand in (resource_dir() / "ffmpeg" / exe, resource_dir() / exe):
        if cand.is_file():
            found = str(cand)
            break
    if found is None:
        try:
            import imageio_ffmpeg  # type: ignore

            p = imageio_ffmpeg.get_ffmpeg_exe()
            if p and Path(p).is_file():
                found = p
        except Exception:
            pass
    if found is None:
        found = shutil.which("ffmpeg")
    _ffmpeg_path = found
    log.info("ffmpeg: %s", found)
    return found


def _run(args: list[str], timeout: float = 300) -> subprocess.CompletedProcess:
    return subprocess.run(
        args,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
        creationflags=_NO_WINDOW,
    )


def _err_tail(stderr: bytes) -> str:
    text = stderr.decode("utf-8", errors="replace").strip().splitlines()
    return text[-1][:160] if text else "未知错误"


# --------------------------------------------------------------------------- reading
def is_audio_file(path: Path | str) -> bool:
    return Path(path).suffix.lower() in AUDIO_EXTS


def is_silk(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            head = f.read(16)
        return b"#!SILK" in head
    except OSError:
        return False


def resample(x: np.ndarray, src: int, dst: int) -> np.ndarray:
    """线性插值重采样（用于人声足够了）。"""
    x = np.asarray(x, dtype=np.float32)
    if src == dst or x.size == 0:
        return x
    n_out = max(1, int(round(x.size * dst / src)))
    t = np.arange(n_out, dtype=np.float64) * (src / dst)
    return np.interp(t, np.arange(x.size, dtype=np.float64), x).astype(np.float32)


def read_wav_mono(path: Path, rate: int) -> np.ndarray:
    with wave.open(str(path), "rb") as w:
        nch, width, sr, n = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
        raw = w.readframes(n)
    if width == 1:
        a = (np.frombuffer(raw, np.uint8).astype(np.float32) - 128.0) / 128.0
    elif width == 2:
        a = np.frombuffer(raw, "<i2").astype(np.float32) / 32768.0
    elif width == 3:
        b = np.frombuffer(raw, np.uint8).reshape(-1, 3).astype(np.int32)
        v = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
        v = np.where(v >= 1 << 23, v - (1 << 24), v)
        a = v.astype(np.float32) / float(1 << 23)
    elif width == 4:
        a = np.frombuffer(raw, "<i4").astype(np.float32) / float(1 << 31)
    else:
        raise MediaError("不支持的 WAV 位深")
    if nch > 1:
        a = a[: a.size - a.size % nch].reshape(-1, nch).mean(axis=1)
    return resample(a, sr, rate)


def decode_mono(path: Path | str, rate: int = 48000) -> np.ndarray:
    """把任意音频文件解码为单声道 float32 采样（-1 ~ 1）。"""
    path = Path(path)
    if not path.is_file():
        raise MediaError("文件不存在或无法访问")
    if is_silk(path):
        raise MediaError("这是微信原始的 SILK 语音格式，暂时读不了。可以先在微信里播放它，用「录制导出」录成 MP3 再发送。")
    ff = find_ffmpeg()
    if ff:
        proc = _run([ff, "-nostdin", "-hide_banner", "-v", "error", "-i", str(path), "-vn",
                     "-ac", "1", "-ar", str(rate), "-f", "f32le", "-acodec", "pcm_f32le", "-"])
        if proc.returncode != 0 or not proc.stdout:
            raise MediaError(f"无法读取这个文件：{_err_tail(proc.stderr)}")
        data = np.frombuffer(proc.stdout, dtype="<f4").astype(np.float32)
        return np.nan_to_num(data, copy=False)
    if path.suffix.lower() == ".wav":
        return read_wav_mono(path, rate)
    raise MediaError("缺少 ffmpeg 组件，目前只能读取 WAV 文件。")


_DUR_RE = re.compile(rb"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")


def probe_duration(path: Path | str) -> float | None:
    """读取文件时长（秒），读不到时返回 None。"""
    path = Path(path)
    if path.suffix.lower() == ".wav":
        try:
            with wave.open(str(path), "rb") as w:
                return w.getnframes() / float(w.getframerate())
        except Exception:
            pass
    ff = find_ffmpeg()
    if not ff:
        return None
    try:
        proc = _run([ff, "-nostdin", "-hide_banner", "-i", str(path)], timeout=20)
    except Exception:
        return None
    m = _DUR_RE.search(proc.stderr)
    if not m:
        return None
    h, mnt, sec = m.groups()
    return int(h) * 3600 + int(mnt) * 60 + float(sec)


# --------------------------------------------------------------------------- writing
def write_wav(path: Path, mono: np.ndarray, rate: int) -> None:
    pcm = (np.clip(np.asarray(mono, np.float32), -1.0, 1.0) * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(rate))
        w.writeframes(pcm.tobytes())


_ENCODERS = {
    "mp3": ["-c:a", "libmp3lame", "-q:a", "2"],
    "m4a": ["-c:a", "aac", "-b:a", "160k"],
}


def encode_file(src_wav: Path, dst: Path, fmt: str, start: float | None = None, end: float | None = None,
                gain: float = 1.0) -> None:
    """用 ffmpeg 把 WAV 转为 mp3 / m4a / wav（可选只截取 start~end 秒、调整音量）。"""
    ff = find_ffmpeg()
    if not ff:
        raise MediaError("缺少 ffmpeg 组件")
    args = [ff, "-nostdin", "-hide_banner", "-v", "error", "-y", "-i", str(src_wav)]
    if start is not None:
        args += ["-ss", f"{max(0.0, start):.3f}"]
    if end is not None:
        args += ["-to", f"{end:.3f}"]
    if abs(gain - 1.0) > 1e-3:
        args += ["-af", f"volume={gain:.4f}"]
    args += _ENCODERS.get(fmt, ["-c:a", "pcm_s16le"]) + [str(dst)]
    proc = _run(args)
    if proc.returncode != 0 or not dst.is_file():
        raise MediaError(f"转码失败：{_err_tail(proc.stderr)}")


def unique_path(folder: Path, stem: str, ext: str) -> Path:
    p = folder / f"{stem}.{ext}"
    i = 2
    while p.exists():
        p = folder / f"{stem}_{i}.{ext}"
        i += 1
    return p


def save_audio(mono: np.ndarray, rate: int, folder: Path, stem: str, fmt: str) -> tuple[Path, str | None]:
    """保存单声道音频。返回 (文件路径, 提示信息)；转码失败会退回 WAV。"""
    fmt = fmt.lower()
    folder.mkdir(parents=True, exist_ok=True)
    if fmt == "wav":
        out = unique_path(folder, stem, "wav")
        write_wav(out, mono, rate)
        return out, None
    out = unique_path(folder, stem, fmt)
    tmp = folder / f".{out.stem}.~tmp.wav"
    write_wav(tmp, mono, rate)
    try:
        encode_file(tmp, out, fmt)
        tmp.unlink(missing_ok=True)
        return out, None
    except Exception as e:  # 转码失败时保留 WAV，不丢录音
        log.warning("encode failed: %s", e)
        out.unlink(missing_ok=True)
        fallback = unique_path(folder, stem, "wav")
        tmp.replace(fallback)
        return fallback, f"转成 {fmt.upper()} 失败，已保存为 WAV"


# --------------------------------------------------------------------------- processing
def db(x: np.ndarray) -> float:
    if x.size == 0:
        return -120.0
    ms = float(np.mean(np.square(x, dtype=np.float64)))
    return 10.0 * np.log10(ms + 1e-12)


def normalize_gain(peak: float, target_db: float = -1.0, max_gain_db: float = 18.0) -> float:
    if peak <= 1e-6:
        return 1.0
    return min((10 ** (target_db / 20)) / peak, 10 ** (max_gain_db / 20))


def normalize_peak(x: np.ndarray, target_db: float = -1.0, max_gain_db: float = 18.0) -> np.ndarray:
    peak = float(np.max(np.abs(x))) if x.size else 0.0
    if peak <= 1e-6:
        return x
    return (x * normalize_gain(peak, target_db, max_gain_db)).astype(np.float32)


def split_points(x: np.ndarray, rate: int, max_sec: float, search_sec: float = 12.0) -> list[tuple[int, int]]:
    """把过长的音频切成每段不超过 max_sec 秒，尽量在说话停顿处下刀。"""
    n = int(x.size)
    max_len = int(max_sec * rate)
    if max_len <= 0 or n <= max_len:
        return [(0, n)]
    frame = max(1, int(0.03 * rate))
    segs: list[tuple[int, int]] = []
    pos = 0
    while n - pos > max_len:
        lo = pos + max(frame, int(max(1.0, max_sec - search_sec) * rate))
        hi = pos + max_len
        region = x[lo:hi]
        nf = region.size // frame
        if nf >= 3:
            e = np.square(region[: nf * frame].reshape(nf, frame), dtype=np.float64).mean(axis=1)
            k = min(5, nf)
            e = np.convolve(e, np.ones(k) / k, mode="same")
            idx = nf - 1 - int(np.argmin(e[::-1]))  # 同样安静时取靠后的位置
            cut = lo + idx * frame + frame // 2
        else:
            cut = hi
        cut = min(max(cut, pos + frame), hi)
        segs.append((pos, cut))
        pos = cut
    segs.append((pos, n))
    return segs


def fmt_time(sec: float | None, tenths: bool = False) -> str:
    if sec is None:
        return "--:--"
    sec = max(0.0, float(sec))
    m, s = divmod(sec, 60)
    if tenths:
        return f"{int(m):02d}:{s:04.1f}"
    return f"{int(m)}:{int(s):02d}"


def fmt_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.0f} KB"
    return f"{n / 1024 / 1024:.1f} MB"
