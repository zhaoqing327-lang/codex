@echo off
rem ChromaStudio launcher with a console window (debug / troubleshooting mode).
rem For daily use run install_shortcut.bat once and start ChromaStudio from the
rem desktop icon: it uses pythonw.exe and never shows a console window.
rem Starts ComfyUI in the background if needed, then opens the app window.
setlocal EnableExtensions
cd /d "%~dp0"
title ChromaStudio

rem ---- Pick a Python interpreter ------------------------------------------
rem   1) "comfyui_python" from config.json (the ComfyUI venv already has aiohttp)
rem   2) Python launcher: py -3
rem   3) python on PATH
set "PY_EXE="
set "PY_ARG="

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
echo   Copy config.example.json to config.json and set "comfyui_python"
echo   to your ComfyUI python.exe, for example:
echo   "comfyui_python": "C:/AI/ComfyUI/.venv/Scripts/python.exe"
echo.
pause
exit /b 1

:run
echo [ChromaStudio] Python: %PY_EXE% %PY_ARG%
"%PY_EXE%" %PY_ARG% "%~dp0start.py" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo.
  echo [ChromaStudio] Exited with code %RC%. Please check the messages above.
  pause
)
endlocal & exit /b %RC%
