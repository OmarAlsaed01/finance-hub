# Kill switch for the Finance Hub connector. Run from an ELEVATED PowerShell:
#   .\remote-switch.ps1 off      stop + disable the finance proxy and server (finance unreachable)
#   .\remote-switch.ps1 on       re-enable and start them
#   .\remote-switch.ps1 status   show what is running
# Unlike the original gateway, this copy never stops cloudflared: the tunnel is shared with
# the MFP connector. The MFP copy's "off" does stop it, which takes Finance down too.
# From the phone, at Cloudflare: remove the shared "Only Omar" policy from the Finance Hub
# Access app to block Finance alone (setting that policy to Block locks every app that uses
# it); use the app's "Revoke existing tokens" to cut off a leaked grant.
param(
    [Parameter(Mandatory)][ValidateSet("off", "on", "status")][string]$mode,
    [string]$TaskFolder = "\FinanceHub-MCP\"
)

. "$PSScriptRoot\gateway-ports.ps1"
$tasks = "MCP Gateway Proxy", "MCP Gateway Server"

switch ($mode) {
    "off" {
        foreach ($t in $tasks) {
            Disable-ScheduledTask -TaskPath $TaskFolder -TaskName $t -ErrorAction SilentlyContinue | Out-Null
            Stop-ScheduledTask -TaskPath $TaskFolder -TaskName $t -ErrorAction SilentlyContinue
        }
        # cmd.exe exits but its child processes can linger; kill anything still on the ports.
        Get-NetTCPConnection -LocalPort $GatewayPorts -State Listen -ErrorAction SilentlyContinue |
            ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }
    }
    "on" {
        foreach ($t in $tasks) {
            Enable-ScheduledTask -TaskPath $TaskFolder -TaskName $t | Out-Null
            Start-ScheduledTask -TaskPath $TaskFolder -TaskName $t
        }
    }
}

Get-Service cloudflared -ErrorAction SilentlyContinue | Format-Table Name, Status, StartType -AutoSize
Get-ScheduledTask -TaskPath $TaskFolder -ErrorAction SilentlyContinue | Format-Table TaskName, State -AutoSize
foreach ($port in $GatewayPorts) {
    $up = [bool](Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue)
    Write-Host ("port {0}: {1}" -f $port, $(if ($up) { "listening" } else { "down" }))
}
