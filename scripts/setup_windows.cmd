@echo off
setlocal
cd /d "%~dp0.."
if not exist ".venv\Scripts\python.exe" (
  python -c "import sys; assert sys.version_info >= (3, 11)" >nul 2>nul
  if not errorlevel 1 (
    python -m venv .venv
  ) else (
    py -3 -m venv .venv
  )
)
if not exist ".venv\Scripts\python.exe" goto fail
".venv\Scripts\python.exe" -c "import sys, tkinter; assert sys.version_info >= (3, 11)"
if errorlevel 1 goto fail
".venv\Scripts\python.exe" -m pip install -e ".[browser]"
if errorlevel 1 goto fail
".venv\Scripts\python.exe" -m playwright install chromium
if errorlevel 1 echo Browser installation failed. Local PDF import is still available.
where ollama >nul 2>nul
if errorlevel 1 (
  echo Install and open Ollama from https://ollama.com/download/windows
  echo Then run this setup again.
  goto fail
)
".venv\Scripts\python.exe" scripts/pull_model.py
if errorlevel 1 goto fail
".venv\Scripts\python.exe" -m paperprep doctor --config config.yaml
if errorlevel 1 goto fail
echo Setup completed. Open start_windows.cmd to use the desktop GUI.
pause
exit /b 0
:fail
echo Setup did not finish. Review the message above.
pause
exit /b 1
