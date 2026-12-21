<#
.SYNOPSIS
  Logon startup wrapper for the Forge station bridge.

.DESCRIPTION
  The ForgeStationBridge scheduled task starts when the local Administrator
  logs on. That is often before the QNAP has finished starting SMB, so the
  bridge used to start without an authenticated NAS session and logged
  WinError 1326 every poll until the share was opened by hand.

  This wrapper runs before the bridge:
    1. checks that a Windows credential for the NAS host is stored,
    2. waits for the NAS SMB port to answer,
    3. establishes the SMB session with the stored credential (net use),
    4. maps X: (jobs), Y: (Forge staging) and Z: (worker credentials) for
       the interactive Administrator session,
    5. verifies the Forge inbox/outbox are readable,
    6. only then starts forge_bridge.py and waits for it.

  No password is stored in this script. The credential is the one saved in
  Windows Credential Manager for the NAS host.

  Run it by hand for a check without starting the bridge:
    powershell -ExecutionPolicy Bypass -File station\forge_nas_startup.ps1 -SkipBridge
#>
[CmdletBinding()]
param(
  [string] $BridgeRoot = '',
  [string] $Python = 'C:\Program Files\Python312\python.exe',
  [string] $NasHost = '192.168.31.15',
  [string] $StagingShare = 'forge_staging',
  [string] $JobShare = 'KGAUTOMATION',
  [string] $WorkerShare = 'container',
  [int] $WaitSeconds = 600,
  [int] $PollSeconds = 5,
  [string] $LogFile = '',
  [switch] $SkipBridge,
  [switch] $NoDriveMap
)

$ErrorActionPreference = 'Stop'

if (-not $BridgeRoot) {
  if ($PSScriptRoot) {
    $BridgeRoot = $PSScriptRoot
  } else {
    $BridgeRoot = Split-Path -Parent $MyInvocation.MyCommand.Definition
  }
}
if (-not $LogFile) {
  $LogFile = Join-Path $BridgeRoot 'forge-startup.log'
}

function Write-Log {
  param(
    [string] $Message,
    [string] $Level = 'INFO'
  )
  $line = '{0} [{1}] {2}' -f (Get-Date -Format 'yyyy-MM-ddTHH:mm:ssK'), $Level, $Message
  try {
    Add-Content -LiteralPath $LogFile -Value $line -Encoding UTF8 -ErrorAction Stop
  } catch {
    # Logging must never stop the startup path.
  }
  Write-Host $line
}

function Test-TcpPort {
  param(
    [string] $ComputerName,
    [int] $Port,
    [int] $TimeoutMs = 3000
  )
  $client = New-Object System.Net.Sockets.TcpClient
  try {
    $async = $client.BeginConnect($ComputerName, $Port, $null, $null)
    if (-not $async.AsyncWaitHandle.WaitOne($TimeoutMs, $false)) {
      return $false
    }
    $client.EndConnect($async)
    return $true
  } catch {
    return $false
  } finally {
    try { $client.Close() } catch { }
  }
}

function Invoke-Net {
  param(
    [string[]] $Arguments,
    [int] $TimeoutSeconds = 30
  )
  # System.Diagnostics.Process is used instead of Start-Process because
  # Start-Process -PassThru can leave ExitCode empty after WaitForExit(ms).
  $quoted = foreach ($arg in $Arguments) {
    if ($arg -match '\s') { '"' + ($arg -replace '"', '\"') + '"' } else { $arg }
  }
  $startInfo = New-Object System.Diagnostics.ProcessStartInfo
  $startInfo.FileName = 'net.exe'
  $startInfo.Arguments = ($quoted -join ' ')
  $startInfo.UseShellExecute = $false
  $startInfo.CreateNoWindow = $true
  $startInfo.RedirectStandardOutput = $true
  $startInfo.RedirectStandardError = $true
  $proc = New-Object System.Diagnostics.Process
  $proc.StartInfo = $startInfo
  try {
    [void] $proc.Start()
    $outTask = $proc.StandardOutput.ReadToEndAsync()
    $errTask = $proc.StandardError.ReadToEndAsync()
    if (-not $proc.WaitForExit($TimeoutSeconds * 1000)) {
      try { $proc.Kill() } catch { }
      return [pscustomobject]@{ ExitCode = -1; Output = 'net.exe timed out'; TimedOut = $true }
    }
    $proc.WaitForExit()
    $text = ''
    try { $text += $outTask.Result } catch { }
    try { $text += $errTask.Result } catch { }
    return [pscustomobject]@{
      ExitCode = $proc.ExitCode
      Output   = ([string] $text).Trim()
      TimedOut = $false
    }
  } finally {
    $proc.Dispose()
  }
}

function Test-Unc {
  param([string] $Path)
  try {
    return [bool] (Test-Path -LiteralPath $Path -ErrorAction Stop)
  } catch {
    return $false
  }
}

function Ensure-Drive {
  param(
    [string] $Letter,
    [string] $Share
  )
  $unc = "\\$NasHost\$Share"
  $current = Invoke-Net -Arguments @('use', $Letter) -TimeoutSeconds 15
  if ($current.ExitCode -eq 0 -and $current.Output -match [regex]::Escape($unc)) {
    Write-Log "drive $Letter already mapped to $unc"
    return $true
  }
  if ($current.ExitCode -eq 0) {
    Write-Log "drive $Letter is mapped to another target; remapping to $unc" 'WARN'
    $removed = Invoke-Net -Arguments @('use', $Letter, '/delete', '/y') -TimeoutSeconds 15
    if ($removed.ExitCode -ne 0) {
      Write-Log "could not remove drive $Letter (exit $($removed.ExitCode)): $($removed.Output)" 'WARN'
    }
  }
  $mapped = Invoke-Net -Arguments @('use', $Letter, $unc, '/persistent:yes') -TimeoutSeconds 30
  if ($mapped.ExitCode -eq 0 -and (Test-Unc "$unc\")) {
    Write-Log "mapped $Letter -> $unc"
    return $true
  }
  Write-Log "could not map $Letter -> $unc (exit $($mapped.ExitCode)): $($mapped.Output)" 'WARN'
  return $false
}

Write-Log "startup wrapper started (host=$NasHost, bridgeRoot=$BridgeRoot, wait=${WaitSeconds}s)"

if (-not (Test-Path -LiteralPath $BridgeRoot -PathType Container)) {
  Write-Log "bridge folder is missing: $BridgeRoot" 'ERROR'
  exit 2
}

# The credential must survive a reboot. If it is missing, fail with a clear
# message instead of letting net.exe sit on a hidden password prompt.
try {
  $storedCredentials = (& cmdkey.exe /list 2>$null | Out-String)
} catch {
  $storedCredentials = ''
}
if ($storedCredentials -notmatch [regex]::Escape($NasHost)) {
  Write-Log "no stored Windows credential for $NasHost. Open Credential Manager -> Windows Credentials and add the NAS user for $NasHost, then start the task again." 'ERROR'
  exit 3
}
Write-Log "stored Windows credential found for $NasHost"

$inbox = "\\$NasHost\$StagingShare\inbox"
$outbox = "\\$NasHost\$StagingShare\outbox"
$deadline = (Get-Date).AddSeconds($WaitSeconds)
$sessionReady = $false
$lastWaitLog = [datetime]::MinValue
$lastSessionError = ''
$credentialRejected = $false

while ((Get-Date) -lt $deadline) {
  if (-not (Test-TcpPort -ComputerName $NasHost -Port 445)) {
    if (((Get-Date) - $lastWaitLog).TotalSeconds -ge 30) {
      Write-Log "waiting for $NasHost SMB port 445 ..."
      $lastWaitLog = Get-Date
    }
    Start-Sleep -Seconds $PollSeconds
    continue
  }

  if (Test-Unc $inbox) {
    $sessionReady = $true
    Write-Log "NAS inbox is reachable"
    break
  }

  # Deviceless connection: it only opens the authenticated SMB session for
  # this logon. The X:/Y:/Z: letter mappings are restored below.
  $result = Invoke-Net -Arguments @('use', "\\$NasHost\$StagingShare") -TimeoutSeconds 30
  if ($result.ExitCode -eq 0 -and (Test-Unc $inbox)) {
    $sessionReady = $true
    Write-Log "SMB session established for $NasHost"
    break
  }

  $lastSessionError = "exit $($result.ExitCode): $($result.Output)"
  if ($result.Output -match '1326|password is incorrect|user name.*incorrect|logon failure|access is denied|System error 5\b|System error 86\b') {
    if (-not $credentialRejected) {
      Write-Log "the stored credential for $NasHost was rejected; will keep retrying until the NAS is ready: $lastSessionError" 'WARN'
    }
    $credentialRejected = $true
  } else {
    if (((Get-Date) - $lastWaitLog).TotalSeconds -ge 30) {
      Write-Log "could not establish the SMB session yet ($lastSessionError)" 'WARN'
      $lastWaitLog = Get-Date
    }
  }
  Start-Sleep -Seconds ([Math]::Max($PollSeconds, 10))
}

if (-not $sessionReady) {
  if ($credentialRejected) {
    Write-Log "the NAS was reachable but the stored credential for $NasHost was rejected for ${WaitSeconds}s ($lastSessionError). Update the credential in Credential Manager (Windows Credentials -> $NasHost) and start the task again." 'ERROR'
    exit 4
  }
  Write-Log "the Forge staging share did not become reachable within ${WaitSeconds}s ($lastSessionError); not starting the bridge" 'ERROR'
  exit 5
}

if (-not $NoDriveMap) {
  [void] (Ensure-Drive -Letter 'X:' -Share $JobShare)
  [void] (Ensure-Drive -Letter 'Y:' -Share $StagingShare)
  [void] (Ensure-Drive -Letter 'Z:' -Share $WorkerShare)
}

if (-not (Test-Unc $inbox) -or -not (Test-Unc $outbox)) {
  Write-Log "the Forge staging inbox/outbox are still not readable; not starting the bridge" 'ERROR'
  exit 6
}
Write-Log "Forge inbox and outbox verified on $NasHost"

$credentialFile = "\\$NasHost\$WorkerShare\gravure-worker\worker.env"
if (Test-Unc $credentialFile) {
  Write-Log "worker credential file is reachable"
} else {
  Write-Log "worker credential file is not reachable (ERPNext fallback may not work): $credentialFile" 'WARN'
}

if ($SkipBridge) {
  Write-Log "SkipBridge set; startup checks complete"
  exit 0
}

$bridgeScript = Join-Path $BridgeRoot 'forge_bridge.py'
if (-not (Test-Path -LiteralPath $bridgeScript -PathType Leaf)) {
  Write-Log "the bridge script is missing: $bridgeScript" 'ERROR'
  exit 7
}
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
  Write-Log "python is missing: $Python" 'ERROR'
  exit 7
}

Write-Log "starting bridge: $Python $bridgeScript"
Set-Location -LiteralPath $BridgeRoot
& $Python $bridgeScript
$code = $LASTEXITCODE
Write-Log "bridge exited with code $code" 'WARN'
exit $code
