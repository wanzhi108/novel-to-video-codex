@echo off
setlocal
cd /d "%~dp0"
curl.exe --noproxy "*" --silent --fail --max-time 3 http://127.0.0.1:7867/job >NUL 2>NUL
if not errorlevel 1 (
   start "" "http://127.0.0.1:7867/"
   exit /b 0
)
set PYTHONUTF8=1
set PYTHONNOUSERSITE=1
"%LOCALAPPDATA%\Programs\Python\Python312\python.exe" -B -u studio.py --open
if errorlevel 1 pause
