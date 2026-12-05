@echo off
title Inside the Retina - DR Screening Web App
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (
  py python_web\server.py
) else (
  python python_web\server.py
)
pause
