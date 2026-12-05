@echo off
setlocal
cd /d "%~dp0"

set "VENV_PY=%~dp0.venv\Scripts\python.exe"

if /i "%~1"=="sync" goto :sync
if /i "%~1"=="rally-hud" goto :rally_hud
if /i "%~1"=="help" goto :help
if /i "%~1"=="-h" goto :help
if /i "%~1"=="--help" goto :help

if not exist "%VENV_PY%" (
    echo [dev] Local .venv not found in "%~dp0".
    echo [dev] Run once to set up this PC:  .\dev sync
    exit /b 1
)

"%VENV_PY%" -m sports_shorts.app.dev %*
exit /b %ERRORLEVEL%

:rally_hud
if not exist "%VENV_PY%" (
    echo [dev] Local .venv not found in "%~dp0".
    echo [dev] Run once to set up this PC:  .\dev sync
    exit /b 1
)
shift
set "HUD_ARGS="
:collect_hud_args
if "%~1"=="" goto :run_rally_hud
set "HUD_ARGS=%HUD_ARGS% %1"
shift
goto :collect_hud_args
:run_rally_hud
"%VENV_PY%" -m sports_shorts.rally_hud %HUD_ARGS%
exit /b %ERRORLEVEL%

:sync
if not exist "%VENV_PY%" (
    echo [dev] Creating Python 3.12 virtual environment (.venv)...
    py -3.12 -m venv "%~dp0.venv"
    if errorlevel 1 (
        echo [ERROR] Failed to create .venv. Make sure Python 3.12+ is installed.
        exit /b 1
    )
)
echo [dev] Installing / syncing dependencies into .venv...
"%VENV_PY%" -m pip install -e .
exit /b %ERRORLEVEL%

:help
echo AI Sports Shorts Generator - Dev Commands (Python equivalent of npm run dev)
echo.
echo   .\dev                       Launch app with auto-reload on .py/.json save
echo   .\dev run                   Launch app once in foreground (no watcher)
echo   .\dev test [args...]        Run automated test suite offscreen
echo   .\dev rally-hud [args...]   Analyze rally hits & render Hit Counter / Progress Bar
echo   .\dev sync                  Create .venv (if missing) and sync dependencies after git pull
echo.
echo Options for watch mode:
echo   .\dev --exit-on-close       Stop watcher automatically when you close the app window
exit /b 0
