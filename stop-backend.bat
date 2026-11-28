@echo off
cd /d "%~dp0"
set "PY_EXE=python"
if exist ".venv\Scripts\python.exe" set "PY_EXE=.venv\Scripts\python.exe"

echo Stopping ChiLo YT-MP3 Studio Backend (Port 8788)...
"%PY_EXE%" -X utf8 -c "import sys, socket; sys.path.insert(0, '.'); from backend.server import _free_port_before_bind; _free_port_before_bind(8788); s=socket.socket(); r=s.connect_ex(('127.0.0.1', 8788)); s.close(); print('[OK] Stopped cleanly!' if r!=0 else '[WARN] Port 8788 still busy - right-click and Run as Administrator.')"
if "%1"=="--no-wait" exit /b 0
timeout /t 2 >nul
exit /b 0
