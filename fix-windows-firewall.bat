<# :
@echo off
rem Double-click this on the Windows PC, with iDrop open, if iDrop can't see other devices or phones can't connect.
rem It lets iDrop receive connections from devices on your own private network through Windows Firewall.
set "IDROP_SELF=%~f0"
set "IDROP_PORT=%~1"
if not defined IDROP_PORT set "IDROP_PORT=8765"
net session >nul 2>&1
if errorlevel 1 (
  echo Windows will ask for permission. Click Yes.
  powershell -NoProfile -Command "Start-Process -FilePath $env:IDROP_SELF -ArgumentList $env:IDROP_PORT -Verb RunAs"
  exit /b
)
powershell -NoProfile -ExecutionPolicy Bypass -Command "Invoke-Expression (Get-Content -LiteralPath $env:IDROP_SELF -Raw)"
echo.
pause
exit /b
#>
$ErrorActionPreference = 'Stop'
try {
    # 8765 unless it was changed in Settings; then: fix-windows-firewall.bat <port>
    $port = [int]$env:IDROP_PORT
    $listener = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $listener) {
        Write-Host 'iDrop is not running (or uses another port). Open iDrop, then run this file again.' -ForegroundColor Yellow
        return
    }
    $app = (Get-Process -Id $listener.OwningProcess).Path
    Write-Host "iDrop is running from: $app"

    # Cancelling the Windows question saves "block" rules, and those win over "allow" rules
    $blocks = @(Get-NetFirewallApplicationFilter | Where-Object { $_.Program -eq $app } | Get-NetFirewallRule |
        Where-Object { $_.Action -eq 'Block' -and $_.Direction -eq 'Inbound' -and $_.Enabled -eq 'True' })
    if ($blocks.Count) { $blocks | Disable-NetFirewallRule }
    Write-Host "Block rules turned off: $($blocks.Count)"

    Get-NetFirewallRule -Name 'iDrop-TCP', 'iDrop-UDP' -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    $common = @{ Direction = 'Inbound'; Action = 'Allow'; RemoteAddress = 'LocalSubnet'; Profile = 'Private' }
    New-NetFirewallRule @common -Name 'iDrop-TCP' -DisplayName 'iDrop (files)' -Protocol TCP -LocalPort $port | Out-Null
    New-NetFirewallRule @common -Name 'iDrop-UDP' -DisplayName 'iDrop (nearby)' -Protocol UDP -LocalPort 8766 | Out-Null
    Write-Host 'iDrop is now allowed on private networks.' -ForegroundColor Green

    foreach ($net in @(Get-NetConnectionProfile | Where-Object { $_.NetworkCategory -eq 'Public' })) {
        Write-Host ''
        Write-Host "Windows treats '$($net.Name)' as a PUBLIC network, so iDrop stays blocked on it." -ForegroundColor Yellow
        if ((Read-Host 'Is this your own home network, and should it be set to Private? (y/N)') -match '^[yY]') {
            Set-NetConnectionProfile -InterfaceIndex $net.InterfaceIndex -NetworkCategory Private
            Write-Host 'Set to Private.' -ForegroundColor Green
        }
    }

    $other = @(Get-CimInstance -Namespace root/SecurityCenter2 -ClassName FirewallProduct -ErrorAction SilentlyContinue)
    foreach ($fw in $other) {
        Write-Host "Another firewall is installed: $($fw.displayName). If iDrop still can't connect, allow it there too." -ForegroundColor Yellow
    }
} catch {
    Write-Host "Something went wrong: $($_.Exception.Message)" -ForegroundColor Red
}
