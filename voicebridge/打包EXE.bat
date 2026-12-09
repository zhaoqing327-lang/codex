@echo off
setlocal
cd /d "%~dp0"
title 声桥 VoiceBridge - 打包 EXE
if not exist ".venv\Scripts\python.exe" (
    echo   请先双击运行「安装.bat」。
    pause
    exit /b 1
)
echo   正在安装打包工具 PyInstaller...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q pyinstaller -i https://pypi.tuna.tsinghua.edu.cn/simple
if errorlevel 1 ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q pyinstaller
echo   正在打包（大约 1~2 分钟）...
".venv\Scripts\python.exe" tools\build_exe.py
if errorlevel 1 (
    echo   打包失败，请把上面的报错截图发给我。
    pause
    exit /b 1
)
echo.
echo   打包完成：dist\声桥\声桥.exe  （整个“声桥”文件夹可以复制到任何地方使用）
explorer "dist\声桥"
pause
