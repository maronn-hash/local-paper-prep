@echo off
setlocal
cd /d "%~dp0.."
set "PYTHONUTF8=1"
set "PAPERPREP_CONFIG=config.yaml"
if not "%~1"=="" set "PAPERPREP_CONFIG=%~1"
if not exist ".venv\Scripts\python.exe" (
  echo Run scripts\setup_windows.cmd first, then try this recovery launcher.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -X utf8 -m paperprep.recovery --config "%PAPERPREP_CONFIG%"
if errorlevel 1 (
  echo Recovery did not finish. Keep this message and check the Ollama server log.
  pause
  exit /b 1
)
echo CPU recovery check completed. The desktop GUI uses the recovery config.
pause
exit /b 0
