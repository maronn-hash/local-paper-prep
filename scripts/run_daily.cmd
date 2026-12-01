@echo off
cd /d "%~dp0.."
".venv\Scripts\python.exe" -m paperprep run --config config.yaml
exit /b %errorlevel%
