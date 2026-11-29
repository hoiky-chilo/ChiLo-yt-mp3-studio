@echo off
title ChiLo YT-MP3 Studio - One-Click Setup
cd /d "%~dp0"

echo ====================================================================
echo   ChiLo YT-MP3 Studio - One-Click Installer
echo ====================================================================
echo.

python --version >nul 2>nul
if not errorlevel 1 goto :PyOK
echo [1/5] Python not found. Installing Python 3.12 via Windows winget...
winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
call :RefreshPath
python --version >nul 2>nul
if errorlevel 1 goto :PyFail

:PyOK
echo [1/5] OK - Python detected.

ffmpeg -version >nul 2>nul
if not errorlevel 1 goto :FfOK
echo [2/5] FFmpeg not found. Installing FFmpeg via Windows winget...
winget install -e --id Gyan.FFmpeg --accept-package-agreements --accept-source-agreements
call :RefreshPath
ffmpeg -version >nul 2>nul
if errorlevel 1 goto :FfFail

:FfOK
echo [2/5] OK - FFmpeg detected.

where deno >nul 2>nul
if not errorlevel 1 goto :JsOK
where node >nul 2>nul
if not errorlevel 1 goto :JsOK
echo [3/5] Deno / Node.js not found. Installing Deno via Windows winget (lets yt-dlp talk to YouTube reliably)...
winget install -e --id DenoLand.Deno --accept-package-agreements --accept-source-agreements
call :RefreshPath

:JsOK
echo [3/5] OK - JavaScript runtime step done.

python -c "import aiohttp, yt_dlp, yt_dlp_ejs, PIL, numpy, scipy, onnxruntime, rapidocr, opencc" >nul 2>nul
if not errorlevel 1 goto :DepsOK
echo [4/5] Installing lightweight Python packages into local .venv (1-2 min)...
if not exist ".venv\Scripts\python.exe" python -m venv .venv
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto :DepsFail

:DepsOK
echo [4/5] OK - All Python packages ready.

echo [5/5] Creating Desktop shortcut and starting background engine...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ws = New-Object -ComObject WScript.Shell; $desk = [Environment]::GetFolderPath('Desktop'); $lnk = $ws.CreateShortcut((Join-Path $desk 'ChiLo YT-MP3 Studio.lnk')); $lnk.TargetPath = 'wscript.exe'; $lnk.Arguments = '\"' + (Join-Path $PWD 'start-hidden.vbs') + '\"'; $lnk.WorkingDirectory = $PWD.Path; $lnk.Description = 'Start ChiLo YT-MP3 Studio Background Engine'; $lnk.Save()"

wscript.exe "%~dp0start-hidden.vbs"
explorer.exe "%~dp0extension"

echo.
echo ====================================================================
echo   Setup Complete! Final One-Time Step - Load Chrome Extension:
echo --------------------------------------------------------------------
echo   1. Open Chrome and go to:  chrome://extensions
echo   2. Turn ON "Developer mode" (top-right toggle)
echo   3. Click "Load unpacked" (top-left) and select the opened "extension" folder!
echo ====================================================================
echo.
pause
exit /b 0

:PyFail
echo [!] Please install Python 3.12 from https://www.python.org/downloads/ (check Add Python to PATH) and re-run setup.bat.
pause
exit /b 1

:FfFail
echo [!] FFmpeg installed; please close this window and double-click setup.bat once more to refresh PATH.
pause
exit /b 1

:DepsFail
echo [!] Package installation failed. Please check your internet connection and re-run setup.bat.
pause
exit /b 1

:RefreshPath
for /f "tokens=2*" %%A in ('reg query "HKLM\SYSTEM\CurrentControlSet\Control\Session Manager\Environment" /v Path 2^>nul') do set "SYS_PATH=%%B"
for /f "tokens=2*" %%A in ('reg query "HKCU\Environment" /v Path 2^>nul') do set "USR_PATH=%%B"
set "PATH=%USR_PATH%;%SYS_PATH%"
for /d %%D in ("%LOCALAPPDATA%\Microsoft\WinGet\Packages\Gyan.FFmpeg*") do (
    for /d %%B in ("%%D\ffmpeg-*\bin") do set "PATH=%%B;%PATH%"
)
for /d %%D in ("%LOCALAPPDATA%\Microsoft\WinGet\Packages\DenoLand.Deno*") do set "PATH=%%D;%PATH%"
exit /b 0
