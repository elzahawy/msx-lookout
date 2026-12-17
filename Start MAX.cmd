@echo off
rem Starts MAX on this PC and opens MSX Lookout with the MAX tab.
title MAX - close this window to stop
cd /d "%~dp0services\analytics"
if not exist ".venv\Scripts\python.exe" (
  echo MAX is not set up yet. See services\analytics\README.md
  pause
  exit /b 1
)
curl -s -o nul http://127.0.0.1:8100/api/v1/health
if not errorlevel 1 (
  start "" http://127.0.0.1:8100/
  exit /b 0
)
start "" /min cmd /c "curl -s -o nul --retry 30 --retry-delay 1 --retry-connrefused http://127.0.0.1:8100/api/v1/health & start http://127.0.0.1:8100/"
".venv\Scripts\python.exe" -m uvicorn max_analytics.main:create_default_app --factory --host 127.0.0.1 --port 8100
pause
