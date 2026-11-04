# PowerShell Script to register Voice Media Ducker in Windows Task Scheduler
param(
    [string]$TaskName = "VoiceMediaDucker"
)

$ErrorActionPreference = "Stop"

$ProjectRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
$PythonwExe = Join-Path $ProjectRoot ".venv\Scripts\pythonw.exe"
$MainScript = "main.py"
$Arguments = "$MainScript --run"

if (-not (Test-Path $PythonwExe)) {
    Write-Error "Could not find pythonw.exe at: $PythonwExe. Please ensure .venv is installed."
    exit 1
}

Write-Host "Configuring Windows Task Scheduler for Voice Media Ducker..." -ForegroundColor Cyan
Write-Host "Project Directory: $ProjectRoot"
Write-Host "Executable:        $PythonwExe"

# Action: Run pythonw silently in background with project directory as working directory
$Action = New-ScheduledTaskAction -Execute $PythonwExe -Argument $Arguments -WorkingDirectory $ProjectRoot

# Trigger 1: At User Logon
$TriggerLogon = New-ScheduledTaskTrigger -AtLogOn

# Settings: Never timeout, run on battery or AC, ignore new if already active
$Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Days 0) `
    -MultipleInstances IgnoreNew `
    -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 1)

# Principal: Run with current user credentials
$Principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

try {
    # Unregister old task if exists
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
} catch {}

# Register scheduled task
Register-ScheduledTask `
    -TaskName $TaskName `
    -Description "Windows Voice-Activated Media Ducking Service with Conversation Hold and Auto-Pause" `
    -Action $Action `
    -Trigger @($TriggerLogon) `
    -Settings $Settings `
    -Principal $Principal | Out-Null

Write-Host "Scheduled Task '$TaskName' registered successfully!" -ForegroundColor Green
Write-Host "The service will start silently on user logon and stay alive in background with 0% CPU standby." -ForegroundColor Green
