"""创建 / 删除桌面与开始菜单快捷方式（Windows，仅标准库）。

    python -m chromastudio.shortcut            创建（install_shortcut.bat 调用它）
    python -m chromastudio.shortcut --remove   删除
    python -m chromastudio.shortcut --print    只打印将要执行的 PowerShell 脚本

快捷方式目标为 ComfyUI 虚拟环境中的 ``pythonw.exe``（无控制台），参数为 ``app_launcher.pyw``，
图标为 ``assets/chromastudio.ico``。PowerShell 脚本以 ``-EncodedCommand``（UTF-16LE）传递，
路径中含中文也不会乱码。
"""

from __future__ import annotations

import argparse
import base64
import subprocess
import sys
from pathlib import Path

from . import APP_NAME, procutil
from .config import APP_ROOT, ConfigError, load_config

SHORTCUT_NAME = f"{APP_NAME}.lnk"
ICON_PATH = APP_ROOT / "assets" / "chromastudio.ico"
LAUNCHER = APP_ROOT / "app_launcher.pyw"


def _ps_quote(value: str | Path) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def resolve_target(config_path: str | None = None) -> Path:
    """快捷方式要运行的解释器：优先 config.json 的 comfyui_python 对应的 pythonw.exe。"""
    from .launcher import resolve_comfyui_python, windowless_python

    python: Path | None = None
    try:
        config = load_config(config_path)
        python = resolve_comfyui_python(config)
    except ConfigError:
        python = None
    if python is None:
        python = Path(sys.executable)
    return windowless_python(python)


def build_script(target: Path, *, remove: bool = False) -> str:
    lines = [
        "$ErrorActionPreference = 'Stop'",
        "$dirs = @([Environment]::GetFolderPath('Desktop'), "
        "[Environment]::GetFolderPath('Programs'))",
        f"$name = {_ps_quote(SHORTCUT_NAME)}",
    ]
    if remove:
        lines += [
            "foreach ($dir in $dirs) {",
            "  $path = Join-Path $dir $name",
            "  if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path -Force; "
            "Write-Output ('removed: ' + $path) }",
            "}",
        ]
        return "\r\n".join(lines) + "\r\n"
    lines += [
        "$shell = New-Object -ComObject WScript.Shell",
        "foreach ($dir in $dirs) {",
        "  if (-not (Test-Path -LiteralPath $dir)) { continue }",
        "  $path = Join-Path $dir $name",
        "  $lnk = $shell.CreateShortcut($path)",
        f"  $lnk.TargetPath = {_ps_quote(target)}",
        f"  $lnk.Arguments = {_ps_quote(chr(34) + str(LAUNCHER) + chr(34))}",
        f"  $lnk.WorkingDirectory = {_ps_quote(APP_ROOT)}",
        f"  $lnk.IconLocation = {_ps_quote(str(ICON_PATH) + ',0')}",
        f"  $lnk.Description = {_ps_quote(APP_NAME + ' - local AI image studio')}",
        "  $lnk.WindowStyle = 1",
        "  $lnk.Save()",
        "  Write-Output ('created: ' + $path)",
        "}",
    ]
    return "\r\n".join(lines) + "\r\n"


def encode_script(script: str) -> str:
    return base64.b64encode(script.encode("utf-16-le")).decode("ascii")


def run(remove: bool = False, *, config_path: str | None = None, dry_run: bool = False) -> int:
    target = resolve_target(config_path)
    script = build_script(target, remove=remove)
    if dry_run:
        print(script)
        return 0
    if not procutil.IS_WINDOWS:
        print("[ChromaStudio] 快捷方式仅支持 Windows。")
        return 1
    if not remove and not target.is_file():
        print(f"[ChromaStudio] 找不到 Python：{target}\n  请在 config.json 中设置 comfyui_python。")
        return 1
    if not remove and not target.name.lower().startswith("pythonw"):
        print(f"[ChromaStudio] 提示：未找到 pythonw.exe，快捷方式将使用 {target}（可能出现命令行窗口）。")
    result = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
         "-EncodedCommand", encode_script(script)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    output = (result.stdout or "").strip()
    if result.returncode != 0:
        print("[ChromaStudio] 创建快捷方式失败：" + (result.stderr or output).strip())
        return result.returncode or 1
    for line in output.splitlines():
        print("[ChromaStudio] " + line.replace("created: ", "已创建：").replace("removed: ", "已删除："))
    if not remove:
        print(f"[ChromaStudio] 目标：{target} \"{LAUNCHER}\"")
        print("[ChromaStudio] 以后双击桌面上的 ChromaStudio 图标即可启动（不会出现命令行窗口）。")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="创建 ChromaStudio 桌面 / 开始菜单快捷方式")
    parser.add_argument("--remove", action="store_true", help="删除快捷方式")
    parser.add_argument("--print", dest="dry_run", action="store_true", help="只打印脚本")
    parser.add_argument("--config", help="配置文件路径（默认 ./config.json）")
    args = parser.parse_args(argv)
    return run(args.remove, config_path=args.config, dry_run=args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
