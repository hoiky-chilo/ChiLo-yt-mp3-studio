@echo off
title ChiLo YT-MP3 Studio Backend (:8788)
cd /d "%~dp0"

set "PY_EXE=python"
if exist ".venv\Scripts\python.exe" set "PY_EXE=.venv\Scripts\python.exe"

"%PY_EXE%" --version >nul 2>nul
if errorlevel 1 goto :NoPython

where ffmpeg >nul 2>nul
if not errorlevel 1 goto :HasFFmpeg
for /d %%D in ("%LOCALAPPDATA%\Microsoft\WinGet\Packages\Gyan.FFmpeg*") do (
    for /d %%B in ("%%D\ffmpeg-*\bin") do set "PATH=%%B;%PATH%"
)
where ffmpeg >nul 2>nul
if errorlevel 1 goto :NoFFmpeg

:HasFFmpeg
"%PY_EXE%" -c "import aiohttp, yt_dlp, yt_dlp_ejs, PIL, numpy, scipy, onnxruntime, rapidocr, opencc" >nul 2>nul
if not errorlevel 1 goto :RunServer
echo [Init] Installing required Python packages...
"%PY_EXE%" -m pip install -r requirements.txt

:RunServer
"%PY_EXE%" -X utf8 -m backend.server --host 127.0.0.1 --tailscale --port 8788 %*
if "%1"=="--help" exit /b 0
pause
exit /b 0

:NoPython
echo [Error] Python 3.10+ not found. Please double-click setup.bat first!
pause
exit /b 1

:NoFFmpeg
echo [Error] FFmpeg not found. Please double-click setup.bat first!
pause
exit /b 1
