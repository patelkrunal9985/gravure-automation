<#
.SYNOPSIS
  Installs the scheduled task that keeps the Forge station bridge running.

.DESCRIPTION
  The bridge has to run as the local Administrator account: that is the only
  identity the NAS lets into the staging share. The Automation Engine itself
  runs as BGSYSTEM and therefore works on the local roots only.

  The task therefore runs with the interactive token of the Administrator
  account. It starts when that account logs on and is restarted when it
  fails. It stops when the account logs off, which is intended: the NAS
  access needs the interactive session.

  The task starts forge_nas_startup.ps1, not Python directly. That wrapper
  waits for the NAS SMB service, establishes the SMB session with the stored
  Windows credential, maps X: (jobs), Y: (Forge staging) and Z: (worker
  credentials), verifies the Forge inbox/outbox and only then starts the
  bridge. Starting the bridge first caused WinError 1326 after every reboot.

  Run it from the repository:
    powershell -ExecutionPolicy Bypass -File station\install_forge_bridge_task.ps1
#>
[CmdletBinding()]
param(
  [string] $TaskName = 'ForgeStationBridge',
  [string] $UserId = '',
  [string] $BridgeRoot = 'C:\Esko\bg_data_custom_v010\dat\Gravure\Forge',
  [string] $Python = 'C:\Program Files\Python312\python.exe'
)

$ErrorActionPreference = 'Stop'

if (-not $UserId) {
  $UserId = "$env:COMPUTERNAME\Administrator"
}

$bridgeScript = Join-Path $BridgeRoot 'forge_bridge.py'
$startupScript = Join-Path $BridgeRoot 'forge_nas_startup.ps1'
if (-not (Test-Path -LiteralPath $bridgeScript -PathType Leaf)) {
  throw "the bridge is not installed: $bridgeScript"
}
if (-not (Test-Path -LiteralPath $startupScript -PathType Leaf)) {
  throw "the NAS startup wrapper is not installed: $startupScript (run install_forge_station.ps1 first)"
}
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
  throw "python is missing: $Python"
}

$powershell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
if (-not (Test-Path -LiteralPath $powershell -PathType Leaf)) {
  throw "Windows PowerShell is missing: $powershell"
}

$action = New-ScheduledTaskAction -Execute $powershell `
  -Argument "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$startupScript`"" `
  -WorkingDirectory $BridgeRoot
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $UserId
$principal = New-ScheduledTaskPrincipal -UserId $UserId -LogonType Interactive -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet `
  -AllowStartIfOnBatteries `
  -DontStopIfGoingOnBatteries `
  -StartWhenAvailable `
  -RestartCount 3 `
  -RestartInterval (New-TimeSpan -Minutes 1) `
  -ExecutionTimeLimit ([TimeSpan]::Zero) `
  -MultipleInstances IgnoreNew

# Stop the old task first so the new one starts cleanly under the wrapper.
Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue

Register-ScheduledTask -TaskName $TaskName `
  -Action $action `
  -Trigger $trigger `
  -Principal $principal `
  -Settings $settings `
  -Description 'Forge station bridge: wait for the NAS, authenticate, then run the NAS staging to Automation Engine bridge.' `
  -Force | Out-Null

Write-Host "installed the scheduled task '$TaskName' for $UserId"

# stop a bridge that was started by hand, so the task owns the status port
Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
  Where-Object { $_.CommandLine -and $_.CommandLine -like "*$bridgeScript*" } |
  ForEach-Object {
    Write-Host "stopping the manually started bridge (pid $($_.ProcessId))"
    Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
  }
Start-Sleep -Seconds 2

Start-ScheduledTask -TaskName $TaskName
Start-Sleep -Seconds 8

$info = Get-ScheduledTask -TaskName $TaskName
$state = Get-ScheduledTaskInfo -TaskName $TaskName
Write-Host "task state : $($info.State)"
Write-Host "last run   : $($state.LastRunTime)"
Write-Host "last result: $($state.LastTaskResult)"

try {
  $status = Invoke-RestMethod -Uri 'http://127.0.0.1:8789/status' -TimeoutSec 10
  Write-Host 'bridge http: up'
} catch {
  Write-Warning "the bridge status page does not answer: $($_.Exception.Message)"
}
