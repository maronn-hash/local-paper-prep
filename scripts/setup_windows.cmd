@echo off
setlocal
cd /d "%~dp0.."
set "PYTHONUTF8=1"
set "PAPERPREP_CONFIG=config.yaml"
if not "%~1"=="" set "PAPERPREP_CONFIG=%~1"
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
".venv\Scripts\python.exe" -X utf8 -m paperprep.windows_setup --config "%PAPERPREP_CONFIG%"
if errorlevel 1 goto fail
echo Setup completed. Open start_windows.cmd to use the desktop GUI.
pause
exit /b 0
:fail
echo Setup did not finish. Review the message above.
pause
exit /b 1
