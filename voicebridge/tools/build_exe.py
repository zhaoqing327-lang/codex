"""用 PyInstaller 打包成 Windows 程序（文件夹版，启动快、不易被杀毒软件误报）。

用法（在 Windows 上）:  python tools/build_exe.py
结果:                   dist/声桥/声桥.exe
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import APP_NAME, APP_TAGLINE, VERSION  # noqa: E402

VERSION_FILE = """
VSVersionInfo(
  ffi=FixedFileInfo(filevers=({v}), prodvers=({v}), mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('080404b0', [
      StringStruct('CompanyName', 'VoiceBridge'),
      StringStruct('FileDescription', '{name} · {tagline}'),
      StringStruct('FileVersion', '{ver}'),
      StringStruct('InternalName', 'VoiceBridge'),
      StringStruct('OriginalFilename', '{name}.exe'),
      StringStruct('ProductName', '{name} VoiceBridge'),
      StringStruct('ProductVersion', '{ver}')])]),
    VarFileInfo([VarStruct('Translation', [2052, 1200])])
  ]
)
"""


def main() -> int:
    import PyInstaller.__main__

    build = ROOT / "build"
    dist = ROOT / "dist"
    build.mkdir(exist_ok=True)
    nums = ", ".join((VERSION.split(".") + ["0", "0", "0"])[:4])
    vf = build / "version_info.txt"
    vf.write_text(VERSION_FILE.format(v=nums, ver=VERSION, name=APP_NAME, tagline=APP_TAGLINE), encoding="utf-8")
    sep = os.pathsep
    args = [
        str(ROOT / "VoiceBridge.pyw"),
        "--name", APP_NAME,
        "--noconfirm", "--clean", "--windowed",
        "--icon", str(ROOT / "assets" / "icon.ico"),
        "--version-file", str(vf),
        "--add-data", f"{ROOT / 'assets'}{sep}assets",
        "--collect-data", "customtkinter",
        "--collect-all", "imageio_ffmpeg",
        "--collect-binaries", "pyaudiowpatch",
        "--hidden-import", "pyaudiowpatch",
        "--hidden-import", "windnd",
        "--exclude-module", "pytest",
        "--distpath", str(dist),
        "--workpath", str(build),
        "--specpath", str(build),
    ]
    PyInstaller.__main__.run(args)
    out = dist / APP_NAME
    shutil.copy2(ROOT / "README.md", out / "使用说明.md")
    print(f"\n打包完成：{out / (APP_NAME + '.exe')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
