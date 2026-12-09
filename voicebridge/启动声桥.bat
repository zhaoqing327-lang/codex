@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    echo   第一次使用，需要先安装依赖组件...
    call "%~dp0安装.bat"
    exit /b
)
start "" ".venv\Scripts\pythonw.exe" "%~dp0VoiceBridge.pyw"
