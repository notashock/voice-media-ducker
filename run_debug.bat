@echo off
cd /d "%~dp0"
echo Starting Voice-Activated Media Ducking Service in Live Debug Visualizer Mode...
".venv\Scripts\python.exe" main.py --debug
pause
