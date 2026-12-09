"""Windows 相关的小工具：深色标题栏、全局快捷键、单实例、快捷方式、回收站等。

在非 Windows 系统上这些函数都会安全地什么也不做，方便开发预览。
"""
from __future__ import annotations

import base64
import logging
import os
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path
from typing import Callable

log = logging.getLogger(__name__)
IS_WIN = sys.platform == "win32"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if IS_WIN else 0

if IS_WIN:  # pragma: no cover
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)

    user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
    user32.RegisterHotKey.restype = wintypes.BOOL
    user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.UnregisterHotKey.restype = wintypes.BOOL
    user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    user32.GetMessageW.restype = wintypes.BOOL
    user32.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
    user32.PeekMessageW.restype = wintypes.BOOL
    user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostThreadMessageW.restype = wintypes.BOOL
    user32.GetParent.argtypes = [wintypes.HWND]
    user32.GetParent.restype = wintypes.HWND
    user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.FindWindowW.restype = wintypes.HWND
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE


# --------------------------------------------------------------------------- 外观
def _colorref(hex_color: str) -> int:
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return (b << 16) | (g << 8) | r


def style_titlebar(window, caption: str, text: str, border: str | None = None) -> None:
    """Windows 11：深色标题栏，并把标题栏颜色设为和界面一致。"""
    if not IS_WIN:
        return
    try:
        window.update_idletasks()
        hwnd = user32.GetParent(window.winfo_id()) or window.winfo_id()
        dwm = ctypes.WinDLL("dwmapi")

        def set_attr(attr: int, value: int) -> None:
            v = ctypes.c_int(value)
            dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), ctypes.c_uint(attr), ctypes.byref(v), ctypes.sizeof(v))

        set_attr(20, 1)                    # DWMWA_USE_IMMERSIVE_DARK_MODE
        set_attr(35, _colorref(caption))   # DWMWA_CAPTION_COLOR（Win11）
        set_attr(36, _colorref(text))      # DWMWA_TEXT_COLOR
        if border:
            set_attr(34, _colorref(border))  # DWMWA_BORDER_COLOR
    except Exception:
        log.debug("style_titlebar failed", exc_info=True)


def set_app_user_model_id(app_id: str) -> None:
    """让任务栏显示本程序自己的图标，而不是 Python 的图标。"""
    if not IS_WIN:
        return
    try:
        shell32.SetCurrentProcessExplicitAppUserModelID(ctypes.c_wchar_p(app_id))
    except Exception:
        pass


# --------------------------------------------------------------------------- 单实例
class SingleInstance:
    def __init__(self, name: str) -> None:
        self.already_running = False
        self._handle = None
        if IS_WIN:
            self._handle = kernel32.CreateMutexW(None, False, name)
            self.already_running = ctypes.get_last_error() == 183  # ERROR_ALREADY_EXISTS


def focus_window(title: str) -> bool:
    if not IS_WIN:
        return False
    hwnd = user32.FindWindowW(None, title)
    if not hwnd:
        return False
    user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    user32.SetForegroundWindow(hwnd)
    return True


# --------------------------------------------------------------------------- 全局快捷键
HOTKEY_CHOICES = ["F6", "F7", "F8", "F9", "F10", "F11", "F12",
                  "Ctrl+Alt+S", "Ctrl+Alt+R", "Ctrl+Shift+F9", "关闭"]

_MODS = {"ctrl": 0x2, "control": 0x2, "alt": 0x1, "shift": 0x4, "win": 0x8}
MOD_NOREPEAT = 0x4000


def parse_hotkey(spec: str) -> tuple[int, int] | None:
    """'Ctrl+Alt+S' -> (modifiers, virtual-key)。'关闭' 或无法识别时返回 None。"""
    if not spec or spec == "关闭":
        return None
    mods, vk = 0, None
    for part in [p.strip() for p in spec.split("+") if p.strip()]:
        low = part.lower()
        if low in _MODS:
            mods |= _MODS[low]
        elif len(low) >= 2 and low[0] == "f" and low[1:].isdigit() and 1 <= int(low[1:]) <= 24:
            vk = 0x70 + int(low[1:]) - 1
        elif len(part) == 1 and part.isalnum() and part.isascii():
            vk = ord(part.upper())
        elif low == "space":
            vk = 0x20
        else:
            return None
    return (mods, vk) if vk is not None else None


class GlobalHotkeys:
    """用 RegisterHotKey 注册系统级快捷键（在微信窗口里按也有效）。

    on_hotkey(name) 会在后台线程里被调用；on_fail(name, spec) 在注册失败（被占用）时调用。
    """

    _WM_HOTKEY = 0x0312
    _WM_QUIT = 0x0012
    _WM_APP_RELOAD = 0x8000 + 1

    def __init__(self, on_hotkey: Callable[[str], None], on_fail: Callable[[str, str], None]) -> None:
        self.on_hotkey = on_hotkey
        self.on_fail = on_fail
        self._mapping: dict[str, str] = {}
        self._lock = threading.Lock()
        self._tid = 0
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self, mapping: dict[str, str]) -> None:
        with self._lock:
            self._mapping = dict(mapping)
        if not IS_WIN:
            return
        self._thread = threading.Thread(target=self._loop, name="vb-hotkeys", daemon=True)
        self._thread.start()
        self._ready.wait(2)

    def update(self, mapping: dict[str, str]) -> None:
        with self._lock:
            self._mapping = dict(mapping)
        if IS_WIN and self._tid:
            user32.PostThreadMessageW(self._tid, self._WM_APP_RELOAD, 0, 0)

    def stop(self) -> None:
        if IS_WIN and self._tid:
            user32.PostThreadMessageW(self._tid, self._WM_QUIT, 0, 0)

    def _loop(self) -> None:  # pragma: no cover - Windows only
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0x0400, 0x0400, 0)  # 建立线程消息队列
        self._tid = kernel32.GetCurrentThreadId()
        self._ready.set()
        ids: dict[int, str] = {}

        def register() -> None:
            for hid in list(ids):
                user32.UnregisterHotKey(None, hid)
            ids.clear()
            with self._lock:
                mapping = dict(self._mapping)
            for n, (name, spec) in enumerate(mapping.items(), start=1):
                parsed = parse_hotkey(spec)
                if parsed is None:
                    continue
                mods, vk = parsed
                if user32.RegisterHotKey(None, n, mods | MOD_NOREPEAT, vk):
                    ids[n] = name
                else:
                    self.on_fail(name, spec)

        register()
        while True:
            r = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if r == 0 or r == -1:
                break
            if msg.message == self._WM_HOTKEY:
                name = ids.get(int(msg.wParam))
                if name:
                    try:
                        self.on_hotkey(name)
                    except Exception:
                        log.exception("hotkey callback")
            elif msg.message == self._WM_APP_RELOAD:
                register()
        for hid in ids:
            user32.UnregisterHotKey(None, hid)


# --------------------------------------------------------------------------- 文件 / 系统
def open_path(path: Path | str) -> None:
    path = str(path)
    if IS_WIN:
        os.startfile(path)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


def reveal_file(path: Path | str) -> None:
    path = Path(path)
    if IS_WIN:
        subprocess.Popen(f'explorer /select,"{path}"')
    else:
        open_path(path.parent)


def open_url(url: str) -> None:
    webbrowser.open(url)


def open_sound_settings() -> None:
    if IS_WIN:
        os.startfile("ms-settings:sound")  # type: ignore[attr-defined]


def open_recording_devices() -> None:
    if IS_WIN:
        subprocess.Popen(["control", "mmsys.cpl,,1"], creationflags=NO_WINDOW)


def move_to_trash(path: Path | str) -> None:
    """删除文件：Windows 下放进回收站，误删还能找回来。"""
    path = Path(path)
    if not IS_WIN:
        path.unlink()
        return

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT),
            ("pFrom", wintypes.LPCWSTR), ("pTo", wintypes.LPCWSTR),
            ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
            ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR),
        ]

    op = SHFILEOPSTRUCTW()
    op.wFunc = 3                       # FO_DELETE
    op.pFrom = str(path.resolve()) + "\0"
    op.fFlags = 0x40 | 0x10 | 0x4 | 0x400  # ALLOWUNDO | NOCONFIRMATION | SILENT | NOERRORUI
    res = shell32.SHFileOperationW(ctypes.byref(op))
    if res != 0 or path.exists():
        raise OSError(f"删除失败（代码 {res}）")


def create_desktop_shortcut(name: str, target: str, arguments: str, workdir: str,
                            icon: str, description: str) -> str:
    """在桌面创建快捷方式，返回 .lnk 路径。"""
    if not IS_WIN:
        raise OSError("只能在 Windows 上创建快捷方式")
    script = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$desktop = [Environment]::GetFolderPath('Desktop')
$lnk = Join-Path $desktop ($env:VB_NAME + '.lnk')
$ws = New-Object -ComObject WScript.Shell
$s = $ws.CreateShortcut($lnk)
$s.TargetPath = $env:VB_TARGET
$s.Arguments = $env:VB_ARGS
$s.WorkingDirectory = $env:VB_WORKDIR
$s.IconLocation = $env:VB_ICON + ',0'
$s.Description = $env:VB_DESC
$s.Save()
Write-Output $lnk
"""
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    env = dict(os.environ, VB_NAME=name, VB_TARGET=target, VB_ARGS=arguments,
               VB_WORKDIR=workdir, VB_ICON=icon, VB_DESC=description)
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded],
        env=env, capture_output=True, timeout=60, creationflags=NO_WINDOW,
    )
    out = proc.stdout.decode("utf-8", errors="replace").strip()
    if proc.returncode != 0 or not out:
        err = proc.stderr.decode("utf-8", errors="replace").strip() or out
        raise OSError(err[-300:] or "PowerShell 执行失败")
    return out.splitlines()[-1]


def shortcut_target() -> tuple[str, str, str]:
    """(target, arguments, workdir)：打包版指向 exe，源码版指向 pythonw + VoiceBridge.pyw。"""
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable)
        return str(exe), "", str(exe.parent)
    root = Path(__file__).resolve().parent.parent
    py = Path(sys.executable)
    pyw = py.with_name("pythonw.exe")
    target = pyw if pyw.exists() else py
    return str(target), f'"{root / "VoiceBridge.pyw"}"', str(root)
