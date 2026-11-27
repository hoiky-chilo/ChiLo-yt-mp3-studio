@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PY_EXE=python"
if exist ".venv\Scripts\python.exe" set "PY_EXE=.venv\Scripts\python.exe"

echo Stopping ChiLo YT-MP3 Studio Backend (Port 8788)... / 正在關閉背景引擎...
"%PY_EXE%" -c "import sys; sys.path.insert(0, '.'); from backend.server import _free_port_before_bind; _free_port_before_bind(8788); import socket; s=socket.socket(); r=s.connect_ex(('127.0.0.1', 8788)); s.close(); print('✅ Stopped cleanly! / 背景引擎已徹底關閉！' if r!=0 else '❌ Port 8788 still busy — right-click and Run as Administrator. / 請右鍵以系統管理員身分執行。')"
timeout /t 2 >nul
