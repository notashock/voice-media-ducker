@echo off
cd /d "%~dp0"
echo Registering Voice Media Ducker to start automatically on logon / system wake...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install_autostart.ps1"
if %errorlevel% equ 0 (
    echo.
    echo Installation complete. You can test launching it now via run_background.bat
) else (
    echo.
    echo Installation encountered an error. Please check PowerShell permissions.
)
pause
