@echo off
setlocal
cd /d "%~dp0"

if exist "%~dp0.venv\Scripts\pythonw.exe" (
    start "AI Sports Shorts Generator" "%~dp0.venv\Scripts\pythonw.exe" -m sports_shorts.app.main
    exit /b 0
)

if exist "%~dp0.venv\Scripts\python.exe" (
    start "AI Sports Shorts Generator" "%~dp0.venv\Scripts\python.exe" -m sports_shorts.app.main
    exit /b 0
)

echo [ERROR] Local virtual environment (.venv) not found in "%~dp0".
echo Run setup once from PowerShell:
echo   py -3.12 -m venv .venv
echo   .\.venv\Scripts\python.exe -m pip install -e .
pause
exit /b 1
