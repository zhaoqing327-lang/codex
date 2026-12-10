"""子进程工具（仅依赖标准库）：Windows 无黑框启动、作业对象兜底、优雅结束。

设计要点：

* ChromaStudio 以 ``pythonw.exe`` 运行时自身没有控制台；此时直接启动 ``python.exe`` /
  ``llama-server.exe`` 这类控制台程序会弹出黑色窗口，必须加 ``CREATE_NO_WINDOW``。
* 启动器调用 :func:`enable_kill_on_close` 把**自己**放进一个
  ``JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`` 作业对象：之后创建的所有子进程（ComfyUI、
  本地 VLM，以及它们的子进程）都会自动进入该作业，启动器无论以何种方式退出（包括被任务管理器
  强制结束），系统都会把它们一并结束，彻底释放显存。没有“先启动、后加入作业”的竞态窗口。
* 浏览器窗口（Edge）不应随作业被杀，用 ``CREATE_BREAKAWAY_FROM_JOB`` 脱离作业启动。
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from typing import Any

IS_WINDOWS = os.name == "nt"

# Windows 进程创建标志（在非 Windows 上 subprocess 模块没有这些常量）
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008
CREATE_BREAKAWAY_FROM_JOB = 0x01000000

JOB_OBJECT_LIMIT_BREAKAWAY_OK = 0x00000800
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9

_job_handle: Any = None  # 本进程所在的“随关闭而终止”作业对象
_self_in_job = False


def has_console() -> bool:
    """当前进程是否拥有可见控制台（pythonw.exe 运行时为 False）。"""
    if not IS_WINDOWS:
        return True
    try:
        import ctypes

        return bool(ctypes.windll.kernel32.GetConsoleWindow())  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        return False


def child_creationflags(*, hidden: bool | None = None) -> int:
    """后台子进程（ComfyUI / llama-server）的创建标志。

    * 始终使用新进程组，便于单独发送 Ctrl+Break；
    * 自身没有控制台（pythonw）或显式要求隐藏时，加 ``CREATE_NO_WINDOW``，避免弹出黑框。
    """
    if not IS_WINDOWS:
        return 0
    flags = CREATE_NEW_PROCESS_GROUP
    if hidden is None:
        hidden = not has_console()
    if hidden:
        flags |= CREATE_NO_WINDOW
    return flags


def popen_background_kwargs(*, hidden: bool | None = None) -> dict[str, Any]:
    """传给 ``subprocess.Popen`` 的平台相关参数（后台服务进程）。"""
    if IS_WINDOWS:
        return {"creationflags": child_creationflags(hidden=hidden)}
    return {"start_new_session": True}


# ---- 作业对象 ---------------------------------------------------------------------


def _create_kill_on_close_job(breakaway_ok: bool) -> Any:
    import ctypes
    from ctypes import wintypes

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulonglong) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class BASIC_LIMIT(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class EXTENDED_LIMIT(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", BASIC_LIMIT),
            ("IoInfo", IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.SetInformationJobObject.restype = wintypes.BOOL
    kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int,
                                                 ctypes.c_void_p, wintypes.DWORD]
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        return None
    info = EXTENDED_LIMIT()
    flags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if breakaway_ok:
        flags |= JOB_OBJECT_LIMIT_BREAKAWAY_OK
    info.BasicLimitInformation.LimitFlags = flags
    if not kernel32.SetInformationJobObject(job, _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                                            ctypes.byref(info), ctypes.sizeof(info)):
        kernel32.CloseHandle(job)
        return None
    return job


def _assign(job: Any, process_handle: Any) -> bool:
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    return bool(kernel32.AssignProcessToJobObject(job, process_handle))


def enable_kill_on_close() -> bool:
    """把当前进程放进 KILL_ON_JOB_CLOSE 作业（Windows）。之后创建的子进程自动继承。

    返回是否成功；非 Windows 返回 False（Linux / macOS 依靠进程组信号清理）。
    """
    global _job_handle, _self_in_job
    if not IS_WINDOWS:
        return False
    if _self_in_job:
        return True
    try:
        import ctypes

        job = _create_kill_on_close_job(breakaway_ok=True)
        if not job:
            return False
        current = ctypes.windll.kernel32.GetCurrentProcess()  # type: ignore[attr-defined]
        if not _assign(job, current):
            ctypes.windll.kernel32.CloseHandle(job)  # type: ignore[attr-defined]
            return False
        _job_handle = job  # 句柄由进程持有到退出：进程结束 → 句柄关闭 → 作业内进程全部结束
        _self_in_job = True
        return True
    except Exception:  # noqa: BLE001 - 兜底能力，失败不影响正常运行
        return False


def self_in_job() -> bool:
    return _self_in_job


def attach_kill_on_close(proc: subprocess.Popen[Any]) -> Any:
    """若本进程未能加入作业，则单独为子进程建一个 KILL_ON_JOB_CLOSE 作业作为兜底。"""
    if not IS_WINDOWS or _self_in_job:
        return None
    try:
        job = _create_kill_on_close_job(breakaway_ok=False)
        if job and _assign(job, int(proc._handle)):  # type: ignore[attr-defined]
            return job
    except Exception:  # noqa: BLE001
        pass
    return None


# ---- 结束进程 ---------------------------------------------------------------------


def _ctrl_break_via_attach(pid: int) -> bool:
    """自身没有控制台时：临时附加到子进程的（隐藏）控制台发送 Ctrl+Break。"""
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        kernel32.FreeConsole()
        if not kernel32.AttachConsole(pid):
            return False
        try:
            return bool(kernel32.GenerateConsoleCtrlEvent(1, pid))  # 1 = CTRL_BREAK_EVENT
        finally:
            kernel32.FreeConsole()
    except Exception:  # noqa: BLE001
        return False


def send_interrupt(proc: subprocess.Popen[Any]) -> bool:
    """向子进程所在进程组发送 Ctrl+Break（Windows）/ SIGINT（其他系统）。"""
    if proc.poll() is not None:
        return True
    try:
        if not IS_WINDOWS:
            os.killpg(proc.pid, signal.SIGINT)
            return True
        if has_console():
            proc.send_signal(signal.CTRL_BREAK_EVENT)  # type: ignore[attr-defined]
            return True
        return _ctrl_break_via_attach(proc.pid)
    except (OSError, ValueError, AttributeError):
        return False


def stop_process(proc: subprocess.Popen[Any] | None, *, graceful: float = 0.0,
                 terminate_wait: float = 5.0) -> int | None:
    """结束子进程并等待其彻底退出，返回退出码。

    ``graceful`` > 0 时先发送中断信号并等待这么多秒；随后 ``terminate``，最后 ``kill``。
    """
    if proc is None:
        return None
    if proc.poll() is not None:
        return proc.returncode
    if graceful > 0 and send_interrupt(proc):
        try:
            return proc.wait(graceful)
        except subprocess.TimeoutExpired:
            pass
    try:
        proc.terminate()
    except OSError:
        pass
    try:
        return proc.wait(terminate_wait)
    except subprocess.TimeoutExpired:
        pass
    try:
        proc.kill()
    except OSError:
        pass
    try:
        return proc.wait(terminate_wait)
    except subprocess.TimeoutExpired:
        return None


def wait_port_closed(host: str, port: int, timeout: float = 5.0) -> bool:
    """等待端口不再接受连接（进程彻底退出后监听套接字才会释放）。"""
    import socket

    deadline = time.monotonic() + timeout
    while True:
        try:
            with socket.create_connection((host, port), timeout=0.3):
                pass
        except OSError:
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.1)


def port_open(host: str, port: int, timeout: float = 0.3) -> bool:
    import socket

    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def redirect_std_streams(log_path: os.PathLike[str] | str) -> None:
    """pythonw.exe 下 sys.stdout / sys.stderr 为 None：重定向到日志文件，避免输出报错。"""
    from pathlib import Path

    path = Path(log_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if path.is_file() and path.stat().st_size > 5 * 1024 * 1024:
            backup = path.with_suffix(path.suffix + ".1")
            if backup.exists():
                backup.unlink()
            path.rename(backup)
    except OSError:
        pass
    stream = open(path, "a", encoding="utf-8", buffering=1, errors="replace")  # noqa: SIM115
    sys.stdout = stream
    sys.stderr = stream
