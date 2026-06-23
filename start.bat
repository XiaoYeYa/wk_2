@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0"
title MathWeaver

REM MathWeaver one-click starter for Windows.
REM It uses this folder as the app root, syncs wk2-main API settings by default,
REM checks Python/dependencies, starts the server, then opens the browser.

if not defined MW_PORT set "MW_PORT=5000"
if not defined MW_SYNC_API_SETTINGS set "MW_SYNC_API_SETTINGS=1"
set "URL=http://127.0.0.1:%MW_PORT%"
set "PYTHONUTF8=1"
set "MW_VAR_DIR=%~dp0var"

if not exist "var" mkdir "var"
if /I not "%MW_SYNC_API_SETTINGS%"=="0" (
  if exist "..\wk2-main\var\settings.json" (
    copy /Y "..\wk2-main\var\settings.json" "var\settings.json" >nul
    echo [Config] Synced API settings from ..\wk2-main\var\settings.json
  )
)
if not exist "var\settings.json" if exist "var\settings.json.example" (
  copy /Y "var\settings.json.example" "var\settings.json" >nul
  echo [Config] Created var\settings.json from the example file.
)

REM 1) Locate Python. Prefer the Windows py launcher, then python.
set "PY_EXE="
set "PY_ARGS="
where py >nul 2>nul && set "PY_EXE=py"
if defined PY_EXE set "PY_ARGS=-3"
if not defined PY_EXE where python >nul 2>nul && set "PY_EXE=python"
if not defined PY_EXE (
  echo [Error] Python was not found. Install Python 3.10+ and enable "Add Python to PATH".
  echo         https://www.python.org/downloads/
  echo.
  pause
  exit /b 1
)

echo [Python] Using:
"%PY_EXE%" %PY_ARGS% --version

REM 2) If the port is already serving, open it directly.
"%PY_EXE%" %PY_ARGS% -c "import socket,sys; s=socket.socket(); s.settimeout(1); r=s.connect_ex(('127.0.0.1',%MW_PORT%)); s.close(); sys.exit(0 if r==0 else 1)" 2>nul
if not errorlevel 1 (
  echo [Info] %URL% is already running. Opening browser.
  goto openbrowser
)

REM 3) Install dependencies only when imports fail.
"%PY_EXE%" %PY_ARGS% -c "import flask, requests, docx, pdfplumber, reportlab; import pylatexenc.latex2text" 2>nul
if errorlevel 1 (
  echo [Install] Installing dependencies. The first run may take a few minutes...
  "%PY_EXE%" %PY_ARGS% -m pip install -r requirements.txt
  if errorlevel 1 (
    echo [Error] Dependency installation failed. Check the network and retry.
    echo         If permission is denied, run:
    echo         "%PY_EXE%" %PY_ARGS% -m pip install --user -r requirements.txt
    pause
    exit /b 1
  )
)

REM 4) Start the server in a separate window, wait until ready, then open the browser.
echo [Start] Starting MathWeaver. Browser will open at %URL%
if defined PY_ARGS (
  start "MathWeaver Server" %PY_EXE% %PY_ARGS% run.py
) else (
  start "MathWeaver Server" %PY_EXE% run.py
)

set /a tries=0
:waitloop
"%PY_EXE%" %PY_ARGS% -c "import socket,sys; s=socket.socket(); s.settimeout(1); r=s.connect_ex(('127.0.0.1',%MW_PORT%)); s.close(); sys.exit(0 if r==0 else 1)" 2>nul
if errorlevel 1 (
  set /a tries+=1
  if !tries! geq 40 (
    echo [Info] Server startup is slow. Opening browser anyway...
    goto openbrowser
  )
  timeout /t 1 >nul
  goto waitloop
)

:openbrowser
start "" "%URL%"
echo.
echo [Done] Browser opened. The server runs in the "MathWeaver Server" window.
echo        Close that window to stop the server. This window can be closed.
echo.
pause
endlocal
