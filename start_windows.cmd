@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Run scripts\setup_windows.cmd first.
  pause
  exit /b 1
)
if exist ".venv\Scripts\pythonw.exe" (
  start "" ".venv\Scripts\pythonw.exe" -X utf8 -m paperprep gui --config "%~dp0config.yaml"
) else (
  ".venv\Scripts\python.exe" -X utf8 -m paperprep gui --config "%~dp0config.yaml"
  if errorlevel 1 pause
)
