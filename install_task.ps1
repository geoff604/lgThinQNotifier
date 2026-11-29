# Registers a Windows Scheduled Task that starts the notifier (hidden, no console)
# every time you log on, and restarts it if it ever stops. Run in a normal PowerShell:
#   powershell -ExecutionPolicy Bypass -File .\install_task.ps1
# Remove it with:
#   Unregister-ScheduledTask -TaskName "LG ThinQ Laundry Notifier" -Confirm:$false

$TaskName = "LG ThinQ Laundry Notifier"
$Script   = Join-Path $PSScriptRoot "thinq_laundry_notifier.py"

$pythonw = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
if (-not $pythonw) {
    $py = (Get-Command python.exe -ErrorAction Stop).Source
    $pythonw = Join-Path (Split-Path $py) "pythonw.exe"
}
if (-not (Test-Path $pythonw)) { throw "pythonw.exe not found. Is Python installed and on PATH?" }

$action   = New-ScheduledTaskAction -Execute $pythonw -Argument "`"$Script`"" -WorkingDirectory $PSScriptRoot
$trigger  = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
            -StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero) `
            -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
    -Description "Emails when the LG washer finishes its cycle." -Force | Out-Null
Start-ScheduledTask -TaskName $TaskName
Write-Host "Installed and started '$TaskName'. Log: $(Join-Path $PSScriptRoot 'notifier.log')"
