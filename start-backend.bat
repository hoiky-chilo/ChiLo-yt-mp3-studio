@echo off
chcp 65001 >nul
title ChiLo YT-MP3 Studio Backend (:8788)
cd /d "%~dp0"

set "PY_EXE=python"
if exist ".venv\Scripts\python.exe" set "PY_EXE=.venv\Scripts\python.exe"

"%PY_EXE%" --version >nul 2>nul
if errorlevel 1 (
    echo [Error / 錯誤] Python not found. Please run setup.bat first! / 搵唔到 Python，請先執行 setup.bat！
    pause
    exit /b 1
)

where ffmpeg >nul 2>nul
if errorlevel 1 (
    for /d %%D in ("%LOCALAPPDATA%\Microsoft\WinGet\Packages\Gyan.FFmpeg*") do (
        for /d %%B in ("%%D\ffmpeg-*\bin") do set "PATH=%%B;%PATH%"
    )
)

where ffmpeg >nul 2>nul
if errorlevel 1 (
    echo [Error / 錯誤] FFmpeg not found. Please run setup.bat first! / 搵唔到 FFmpeg，請先執行 setup.bat！
    pause
    exit /b 1
)

"%PY_EXE%" -c "import aiohttp, yt_dlp, PIL, numpy, scipy, onnxruntime, rapidocr_onnxruntime, opencc" >nul 2>nul
if errorlevel 1 (
    echo [Init / 初始化] Installing missing packages... / 正在補齊套件...
    "%PY_EXE%" -m pip install -r requirements.txt
)

REM server.py automatically shuts down any previous instance on port 8788 before binding
"%PY_EXE%" -m backend.server --host 127.0.0.1 --tailscale --port 8788
pause
