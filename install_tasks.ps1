# Registers the Finance Hub scheduled tasks. Run it yourself, after reading it:
#   powershell -ExecutionPolicy Bypass -File .\install_tasks.ps1          (install)
#   powershell -ExecutionPolicy Bypass -File .\install_tasks.ps1 -Remove  (uninstall)
#
# All task names start with "FinanceHub-" so they can never collide with the gateway's tasks.
param([switch]$Remove)

$ErrorActionPreference = "Stop"
$names = "FinanceHub-Daily", "FinanceHub-Logon", "FinanceHub-Backup"

if ($Remove) {
    foreach ($n in $names) { Unregister-ScheduledTask -TaskName $n -Confirm:$false -ErrorAction SilentlyContinue }
    Write-Host "Removed: $($names -join ', ')"
    return
}

$here = $PSScriptRoot
# pythonw.exe is python without a console window, so nothing pops up at 07:17.
$python = (Get-Command pythonw.exe).Source

function New-HubAction($script, $scriptArgs) {
    New-ScheduledTaskAction -Execute $python -Argument "`"$here\$script`" $scriptArgs" -WorkingDirectory $here
}

# The secret is encrypted with DPAPI for THIS Windows user, so the tasks must run as you,
# only while you are logged on (SYSTEM or "run whether logged on or not" could not decrypt it).
$me = "$env:USERDOMAIN\$env:USERNAME"
$principal = New-ScheduledTaskPrincipal -UserId $me -LogonType Interactive -RunLevel Limited

# StartWhenAvailable: if the PC was off at 07:17, run as soon as it is on again.
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 10)

# An odd minute (07:17), not the top of the hour, as SimpleFIN asks.
$daily = New-ScheduledTaskTrigger -Daily -At 07:17
$logon = New-ScheduledTaskTrigger -AtLogOn -User $me
$logon.Delay = "PT2M"   # give the network two minutes to come up
$weekly = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Sunday -At 12:11

Register-ScheduledTask -TaskName "FinanceHub-Daily" -Action (New-HubAction "pull.py" "") `
    -Trigger $daily -Principal $principal -Settings $settings -Force | Out-Null
Register-ScheduledTask -TaskName "FinanceHub-Logon" -Action (New-HubAction "pull.py" "--if-stale") `
    -Trigger $logon -Principal $principal -Settings $settings -Force | Out-Null
Register-ScheduledTask -TaskName "FinanceHub-Backup" -Action (New-HubAction "backup.py" "") `
    -Trigger $weekly -Principal $principal -Settings $settings -Force | Out-Null

Get-ScheduledTask -TaskName "FinanceHub-*" | Select-Object TaskName, State | Format-Table -AutoSize
Write-Host "Done. Logs: $here\logs\pull.log"
