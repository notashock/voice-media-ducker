@echo off
cd /d "%~dp0"
echo Launching Voice Media Ducker silently in background...
start "" ".venv\Scripts\pythonw.exe" main.py --run
echo Service is now running in the background.
echo To inspect or monitor live meters, launch run_debug.bat instead.
timeout /t 3
