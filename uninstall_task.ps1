# Stops and removes the "LG ThinQ Laundry Notifier" scheduled task created by install_task.ps1.
#   powershell -ExecutionPolicy Bypass -File .\uninstall_task.ps1
# Add -RemoveSecrets to also delete the ThinQ token and Gmail/SMTP credentials from the keyring.

param([switch]$RemoveSecrets)

$TaskName = "LG ThinQ Laundry Notifier"

$task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($task) {
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "Removed scheduled task '$TaskName'."
} else {
    Write-Host "Scheduled task '$TaskName' is not installed."
}

if ($RemoveSecrets) {
    python -c "import keyring; [print('  deleted', k) or keyring.delete_password('thinq_laundry_notifier', k) for k in ('thinq_pat', 'gmail_oauth_token', 'smtp_password') if keyring.get_password('thinq_laundry_notifier', k)]"
    Write-Host "Stored secrets removed."
}
