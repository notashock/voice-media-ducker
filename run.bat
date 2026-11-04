@echo off
cd /d "%~dp0"
echo Starting Voice-Activated Media Ducking Service in Background Mode...
".venv\Scripts\python.exe" main.py --run
pause
