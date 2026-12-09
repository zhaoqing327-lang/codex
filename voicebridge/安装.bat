@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title 声桥 VoiceBridge - 安装
echo.
echo   ===============================================
echo     声桥 VoiceBridge  ·  微信语音助手  安装程序
echo   ===============================================
echo.

set "PY="
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul
if not errorlevel 1 (
    set "PY=py -3"
    goto :havepy
)
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul
if not errorlevel 1 (
    set "PY=python"
    goto :havepy
)
goto :nopython

:havepy
echo   [1/3] 创建独立运行环境（.venv 文件夹）...
if not exist ".venv\Scripts\python.exe" (
    %PY% -m venv .venv
    if errorlevel 1 goto :fail
)

echo   [2/3] 安装依赖组件（第一次大约需要 1~3 分钟）...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -U pip -i https://pypi.tuna.tsinghua.edu.cn/simple >nul 2>nul
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
if errorlevel 1 (
    echo   清华镜像安装失败，改用官方源重试...
    ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
    if errorlevel 1 goto :fail
)

echo   [3/3] 在桌面创建「声桥」快捷方式...
".venv\Scripts\python.exe" -m app.shortcut
if errorlevel 1 echo   （没关系，以后可以在软件的「设置与帮助」里再创建）

echo.
echo   安装完成！正在启动声桥...
start "" ".venv\Scripts\pythonw.exe" "%~dp0VoiceBridge.pyw"
timeout /t 3 >nul
exit /b 0

:nopython
echo   没有找到 Python 3.9 或更高版本。
echo.
echo   请到 https://www.python.org/downloads/ 下载安装 Python，
echo   安装时记得勾选 “Add python.exe to PATH”，装好后重新双击本文件。
echo.
pause
exit /b 1

:fail
echo.
echo   安装失败了。请检查网络后重试；如果一直失败，把上面的报错截图发给我看看。
echo.
pause
exit /b 1
