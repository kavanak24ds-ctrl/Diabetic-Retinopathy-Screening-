@echo off
title Inside the Retina - Split Frontend + Backend Launcher
cd /d "%~dp0"

set "PY_BIN="
if exist "%LOCALAPPDATA%\Python\bin\python.exe" (
  set "PY_BIN=%LOCALAPPDATA%\Python\bin\python.exe"
) else (
  where py >nul 2>nul
  if %errorlevel%==0 (
    set "PY_BIN=py"
  ) else (
    set "PY_BIN=python"
  )
)

echo Starting Backend API on http://127.0.0.1:8000/ ...
start "DR-Scan Backend API (8000)" cmd /k call "%PY_BIN%" -u python_web\server.py --host 127.0.0.1 --port 8000 --api-only --no-browser

echo Starting Frontend UI on http://127.0.0.1:5173/ ...
start "DR-Scan Frontend UI (5173)" cmd /k call "%PY_BIN%" -u python_web\frontend_server.py --host 127.0.0.1 --port 5173 --api-url http://127.0.0.1:8000 --open-browser

echo.
echo Frontend Link: http://127.0.0.1:5173/
echo Backend  Link: http://127.0.0.1:8000/
pause
