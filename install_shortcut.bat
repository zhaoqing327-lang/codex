@echo off
rem ChromaStudio: create Desktop and Start Menu shortcuts (no console window at runtime).
rem The shortcut runs pythonw.exe from your ComfyUI venv with app_launcher.pyw.
rem Usage: install_shortcut.bat          create shortcuts
rem        install_shortcut.bat --remove remove shortcuts
setlocal EnableExtensions
cd /d "%~dp0"
title ChromaStudio - install shortcut

set "PY_EXE="
set "PY_ARG="

if not exist "config.json" if exist "config.example.json" copy /y "config.example.json" "config.json" >nul
if not exist "config.json" goto find_launcher
for /f "usebackq delims=" %%P in (`powershell -NoProfile -ExecutionPolicy Bypass -Command "try { $c = Get-Content -Raw -Encoding UTF8 -LiteralPath 'config.json' | ConvertFrom-Json; if ($c.comfyui_python -and (Test-Path -LiteralPath $c.comfyui_python -PathType Leaf)) { (Resolve-Path -LiteralPath $c.comfyui_python).Path } } catch { }" 2^>nul`) do set "PY_EXE=%%P"
if defined PY_EXE goto run

:find_launcher
where py >nul 2>nul
if errorlevel 1 goto find_python
py -3 -c "import sys" >nul 2>nul
if errorlevel 1 goto find_python
set "PY_EXE=py"
set "PY_ARG=-3"
goto run

:find_python
python -c "import sys" >nul 2>nul
if errorlevel 1 goto no_python
set "PY_EXE=python"
goto run

:no_python
echo.
echo [ChromaStudio] Python was not found.
echo   Edit config.json and set "comfyui_python" to your ComfyUI python.exe, for example:
echo   "comfyui_python": "C:/AI/ComfyUI/.venv/Scripts/python.exe"
echo.
pause
exit /b 1

:run
"%PY_EXE%" %PY_ARG% -m chromastudio.shortcut %*
set "RC=%ERRORLEVEL%"
echo.
pause
endlocal & exit /b %RC%
