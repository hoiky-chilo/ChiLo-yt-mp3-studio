@echo off
chcp 65001 >nul
title ChiLo YT-MP3 Studio — One-Click Setup / 一鍵自動安裝
cd /d "%~dp0"

echo ====================================================================
echo   🎵 ChiLo YT-MP3 Studio — One-Click Installer / 一鍵自動安裝程式
echo ====================================================================
echo.

REM 1. Check Python 3.10+
python --version >nul 2>nul
if errorlevel 1 (
    echo [1/4] Python not found. Installing Python 3.12 via Windows winget...
    echo       搵唔到 Python，正在透過 Windows 內建 winget 自動安裝 Python 3.12...
    winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
    call :RefreshPath
) else (
    echo [1/4] ✅ Python detected / 已偵測到 Python
)

python --version >nul 2>nul
if errorlevel 1 (
    echo [!] Please install Python 3.12 from https://www.python.org/downloads/ ^(check "Add Python to PATH"^) and re-run setup.bat.
    echo [!] 請前往 https://www.python.org/downloads/ 安裝 Python（勾選 Add Python to PATH），再重行 setup.bat。
    pause
    exit /b 1
)

REM 2. Check FFmpeg
ffmpeg -version >nul 2>nul
if errorlevel 1 (
    echo [2/4] FFmpeg not found. Installing FFmpeg via Windows winget...
    echo       搵唔到 FFmpeg，正在透過 winget 自動安裝音訊轉檔引擎 FFmpeg...
    winget install -e --id Gyan.FFmpeg --accept-package-agreements --accept-source-agreements
    call :RefreshPath
) else (
    echo [2/4] ✅ FFmpeg detected / 已偵測到 FFmpeg
)

ffmpeg -version >nul 2>nul
if errorlevel 1 (
    echo [!] FFmpeg was installed; if PATH has not refreshed yet, please close and re-open setup.bat once.
    echo [!] FFmpeg 剛安裝完成，如系統路徑未即時生效，請關閉此視窗再雙擊 setup.bat 一次。
    pause
    exit /b 1
)

REM 3. Install Python dependencies (reuse global if already complete, otherwise create isolated .venv)
python -c "import aiohttp, yt_dlp, PIL, numpy, scipy, onnxruntime, rapidocr_onnxruntime, opencc" >nul 2>nul
if errorlevel 1 (
    echo [3/4] Installing lightweight Python packages into local .venv ^(1-2 minutes^)...
    echo       正在建立獨立環境並安裝輕量套件（約需 1-2 分鐘，只裝一次）...
    if not exist ".venv\Scripts\python.exe" (
        python -m venv .venv
    )
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [!] Package installation failed. Please check your internet connection and re-run setup.bat.
        pause
        exit /b 1
    )
) else (
    echo [3/4] ✅ All Python packages ready / 所有 Python 套件已就緒
)

REM 4. Create Desktop Shortcut & Start Background Engine
echo [4/4] Creating Desktop shortcut and starting background engine...
echo       正在建立桌面捷徑並啟動背景引擎...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ws = New-Object -ComObject WScript.Shell; $desk = [Environment]::GetFolderPath('Desktop'); $lnk = $ws.CreateShortcut((Join-Path $desk 'ChiLo YT-MP3 Studio.lnk')); $lnk.TargetPath = 'wscript.exe'; $lnk.Arguments = '\"' + (Join-Path $PWD 'start-hidden.vbs') + '\"'; $lnk.WorkingDirectory = $PWD.Path; $lnk.Description = 'Start ChiLo YT-MP3 Studio Background Engine'; $lnk.Save()"

wscript.exe "%~dp0start-hidden.vbs"
explorer.exe "%~dp0extension"

echo.
echo ====================================================================
echo   🎉 Backend Installed ^& Started! Final Step — Load Chrome Extension:
echo   🎉 背景引擎已安裝並啟動！最後一步 — 載入 Chrome 擴充功能（只需做一次）：
echo --------------------------------------------------------------------
echo   1. Open Chrome and go to:  chrome://extensions
echo      打開 Chrome 瀏覽器，網址列輸入： chrome://extensions
echo   2. Turn ON "Developer mode" ^(top-right toggle^)
echo      開啟右上角「開發者模式 (Developer mode)」
echo   3. Click "Load unpacked" ^(top-left^) and select the opened "extension" folder!
echo      撳左上角「載入未封裝項目 (Load unpacked)」，揀選剛剛彈出嘅 extension 資料夾！
echo ====================================================================
echo.
pause
exit /b 0

:RefreshPath
for /f "tokens=2*" %%A in ('reg query "HKLM\SYSTEM\CurrentControlSet\Control\Session Manager\Environment" /v Path 2^>nul') do set "SYS_PATH=%%B"
for /f "tokens=2*" %%A in ('reg query "HKCU\Environment" /v Path 2^>nul') do set "USR_PATH=%%B"
set "PATH=%USR_PATH%;%SYS_PATH%"
for /d %%D in ("%LOCALAPPDATA%\Microsoft\WinGet\Packages\Gyan.FFmpeg*") do (
    for /d %%B in ("%%D\ffmpeg-*\bin") do set "PATH=%%B;%PATH%"
)
exit /b 0
