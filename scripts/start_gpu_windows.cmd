@echo off
setlocal
cd /d "%~dp0.."
set "PYTHONUTF8=1"
set "PAPERPREP_CONFIG=config.yaml"
if not "%~1"=="" set "PAPERPREP_CONFIG=%~1"
if not exist ".venv\Scripts\python.exe" (
  echo Run scripts\setup_windows.cmd first, then try this GPU launcher.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -X utf8 -m paperprep.recovery --gpu --config "%PAPERPREP_CONFIG%"
if errorlevel 1 (
  echo GPU launch did not finish. Keep this message and check the Ollama server log.
  pause
  exit /b 1
)
echo GPU placement confirmed. The desktop GUI uses the lightweight GPU config.
pause
exit /b 0
