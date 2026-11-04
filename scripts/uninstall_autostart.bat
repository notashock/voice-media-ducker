@echo off
echo Removing Voice Media Ducker from Windows Task Scheduler...
powershell -NoProfile -ExecutionPolicy Bypass -Command "Unregister-ScheduledTask -TaskName 'VoiceMediaDucker' -Confirm:$false -ErrorAction SilentlyContinue"
echo Done. Task removed.
pause
