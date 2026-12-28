<#
.SYNOPSIS
  Installs the Forge station files on the Automation Engine box.

.DESCRIPTION
  Copies the station toolkit into the places Automation Engine expects:

    Forge-Process.ps1 + forge-station.json -> <AE data>\Scripts\PowerShell\
    Forge-Prepress.py + profiles.json      -> <custom data>\dat\Gravure\
    pitstop_gui_check.ps1                  -> repository station root (run
                                             locally by forge_bridge.py)

  The existing profiles.json is backed up before it is replaced, because the
  older Assemble-ArtworkPdf.ps1 script reads the same file.

  Separation now runs as a local action through pitstop_gui_check.ps1
  (PitStop Pro 26.11 "Separate Channels - Preserve Spots" via the Acrobat
  GUI). The old Forge-Separation.ps1 / forge_separation_split.py / AE
  PITSTOPTASK path is retired and is no longer installed.

  Run it from the repository:  powershell -ExecutionPolicy Bypass -File station\install_forge_station.ps1
#>
[CmdletBinding()]
param(
  [string] $SourceRoot = '',
  [string] $AeData = 'C:\Esko\bg_data_fastserver_v100',
  [string] $CustomData = 'C:\Esko\bg_data_custom_v010'
)

$ErrorActionPreference = 'Stop'

if (-not $SourceRoot) {
  $SourceRoot = $PSScriptRoot
}
if (-not $SourceRoot) {
  $SourceRoot = Split-Path -Parent $MyInvocation.MyCommand.Definition
}
if (-not (Test-Path -LiteralPath $SourceRoot -PathType Container)) {
  throw "source folder is missing: $SourceRoot"
}

$scriptDir = Join-Path $AeData 'Scripts\PowerShell'
$gravureDir = Join-Path $CustomData 'dat\Gravure'

foreach ($dir in @($scriptDir, $gravureDir)) {
  if (-not (Test-Path -LiteralPath $dir)) {
    throw "target folder is missing: $dir"
  }
}

function Install-File([string] $From, [string] $To) {
  if (-not (Test-Path -LiteralPath $From -PathType Leaf)) {
    throw "source file is missing: $From"
  }
  if (Test-Path -LiteralPath $To -PathType Leaf) {
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    Copy-Item -LiteralPath $To -Destination "$To.$stamp.bak" -Force
  }
  Copy-Item -LiteralPath $From -Destination $To -Force
  Write-Host "installed $To"
}

Install-File (Join-Path $SourceRoot 'Forge-Process.ps1')    (Join-Path $scriptDir 'Forge-Process.ps1')
Install-File (Join-Path $SourceRoot 'forge-station.json')   (Join-Path $scriptDir 'forge-station.json')
Install-File (Join-Path $SourceRoot 'Forge-Prepress.py')    (Join-Path $gravureDir 'Forge-Prepress.py')
Install-File (Join-Path $SourceRoot 'profiles.json')        (Join-Path $gravureDir 'profiles.json')

# The local separation runner drives PitStop Pro 26.11 through the Acrobat GUI.
# It is run by forge_bridge.py as Administrator in the interactive session and
# lives in the repository station root; forge-bridge.json references it there.

# The bridge runs as Administrator and is the only part that touches the NAS.
$bridgeDir = Join-Path $gravureDir 'Forge'
if (-not (Test-Path -LiteralPath $bridgeDir)) {
  New-Item -ItemType Directory -Path $bridgeDir -Force | Out-Null
  Write-Host "created $bridgeDir"
}
foreach ($sub in @('inbox', 'outbox', 'jobs', 'launcher')) {
  $path = Join-Path $bridgeDir $sub
  if (-not (Test-Path -LiteralPath $path)) {
    New-Item -ItemType Directory -Path $path -Force | Out-Null
  }
}

Install-File (Join-Path $SourceRoot 'forge_bridge.py')       (Join-Path $bridgeDir 'forge_bridge.py')
Install-File (Join-Path $SourceRoot 'forge_erp.py')          (Join-Path $bridgeDir 'forge_erp.py')
Install-File (Join-Path $SourceRoot 'forge_separation_check.py') (Join-Path $bridgeDir 'forge_separation_check.py')
Install-File (Join-Path $SourceRoot 'forge-bridge.json')     (Join-Path $bridgeDir 'forge-bridge.json')
# Logon wrapper started by the ForgeStationBridge task: waits for the NAS,
# authenticates with the stored Windows credential, maps X:/Y:/Z: and only
# then starts the bridge.
Install-File (Join-Path $SourceRoot 'forge_nas_startup.ps1') (Join-Path $bridgeDir 'forge_nas_startup.ps1')

# The job spec builder is shared with the Forge worker, so both sides always
# produce the same spec.
$repoRoot = Split-Path -Parent $SourceRoot
$sharedSpec = Join-Path $repoRoot 'worker\forge_job_spec.py'
if (Test-Path -LiteralPath $sharedSpec -PathType Leaf) {
  Install-File $sharedSpec (Join-Path $bridgeDir 'forge_job_spec.py')
}else {
  Write-Warning "the shared job spec builder is missing: $sharedSpec"
}

# The launcher is Java: it is compiled with the compiler that ships with the
# engine (there is no JDK on this box) and put into the launcher folder of the
# bridge.
$launcherSource = Join-Path $repoRoot 'ae\ForgeWorkflowLauncher.java'
$engineClasses = 'C:\Esko\bg_prog_fastservercltnt_v222\classes'
$ecj = Join-Path $engineClasses 'ecj\ecj.jar'
$java = 'C:\Esko\bg_prog_fastserver_v222\jre_x64\bin\java.exe'
$launcherOut = Join-Path $bridgeDir 'launcher'
if ((Test-Path -LiteralPath $launcherSource -PathType Leaf) -and
    (Test-Path -LiteralPath $ecj -PathType Leaf) -and
    (Test-Path -LiteralPath $java -PathType Leaf)) {
  & $java -jar $ecj -1.8 -cp "$engineClasses\bgclient.jar;$engineClasses\bgtypes.jar" `
    -d $launcherOut $launcherSource
  if ($LASTEXITCODE -eq 0) {
    Write-Host "compiled the workflow launcher into $launcherOut"
  } else {
    Write-Warning 'the workflow launcher could not be compiled'
  }
} else {
  Write-Warning "the workflow launcher was not compiled (missing source or compiler)"
}

$logDir = Join-Path $gravureDir 'log'
if (-not (Test-Path -LiteralPath $logDir)) {
  New-Item -ItemType Directory -Path $logDir -Force | Out-Null
  Write-Host "created $logDir"
}

Write-Host ''
Write-Host 'Forge station files installed. Check forge-station.json before the first run.'
