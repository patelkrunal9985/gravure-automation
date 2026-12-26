<#
.SYNOPSIS
  Forge station entry point. Called by the Automation Engine "Run Script"
  task in the FORGE Process workflow.

.DESCRIPTION
  Automation Engine hands a PowerShell script the input files as one
  colon-joined positional argument, the AE output folder as the second, and
  any ticket script parameters after that. This script does not rely on the
  ticket parameters: everything it needs is in forge-station.json next to
  this file, and everything about the individual job is in the job spec the
  Forge worker wrote next to the staged file.

  For every staged file:

    1. read <pass id>.job.json next to the staged file,
    2. convert a CDR to PDF when a converter is configured (never guess),
    3. run Forge-Prepress.py, which scales the artwork to the repeat the
       sales order asks for and sets trim / bleed / media boxes,
    4. copy the result into the Forge outbox as <pass id>__<name><suffix>.pdf,
       never overwriting a file that has different content,
    5. write <pass id>.done when every output is in place, or
       <pass id>.error with the reason when anything went wrong.

  Exit code: 0 = ok, 1 = warning, 2 = error. The same three values are used
  by the AE Run Script task.

  Nothing outside the Forge staging folders is ever written.
#>
[CmdletBinding()]
param(
  [Parameter(Position = 0)]
  [string] $InputFiles,

  [Parameter(Position = 1)]
  [string] $OutputFolder,

  [Parameter(Position = 2)]
  [string] $Parameter1,

  [Parameter(Position = 3)]
  [string] $Parameter2,

  [Parameter(Position = 4)]
  [string] $Parameter3,

  [Parameter(Position = 5)]
  [string] $Parameter4,

  [Parameter(Position = 6)]
  [string] $Parameter5,

  [Parameter(Position = 7)]
  [string] $Parameter6,

  [Parameter(Position = 8)]
  [string] $Parameter7,

  [Parameter(Position = 9)]
  [string] $Parameter8,

  [Parameter(Position = 10)]
  [string] $Parameter9,

  [Parameter(Position = 11)]
  [string] $Parameter10,

  [Parameter(Position = 12)]
  [string] $Parameter11,

  [Parameter(Position = 13)]
  [string] $Parameter12,

  [Parameter(Position = 14)]
  [string] $Parameter13,

  [Parameter(Position = 15)]
  [string] $Parameter14,

  [Parameter(Position = 16)]
  [string] $Parameter15,

  [Parameter(Position = 17)]
  [string] $Parameter16,

  [Parameter(Position = 18)]
  [string] $Parameter17,

  [Parameter(Position = 19)]
  [string] $Parameter18,

  [Parameter(Position = 20)]
  [string] $Parameter19,

  [Parameter(ValueFromRemainingArguments = $true)]
  [string[]] $ExtraArguments
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$ScriptRoot = Split-Path -Parent $MyInvocation.MyCommand.Path

# The Automation Engine copies the script into a temporary folder before it
# runs it, so the configuration next to the script is not always there. The
# configuration is therefore looked up in a fixed order and the installed
# location is used as the fallback.
$ConfigCandidates = @()
if ($env:FORGE_STATION_CONFIG) { $ConfigCandidates += $env:FORGE_STATION_CONFIG }
$ConfigCandidates += (Join-Path $ScriptRoot 'forge-station.json')
$ConfigCandidates += 'C:\Esko\bg_data_fastserver_v100\Scripts\PowerShell\forge-station.json'
$ConfigCandidates += 'C:\Esko\bg_data_custom_v010\dat\Gravure\forge-station.json'

$ConfigPath = $null
foreach ($candidate in $ConfigCandidates) {
  if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) {
    $ConfigPath = $candidate
    break
  }
}

# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

function Get-Value($Object, [string] $Name, $Default) {
  if ($null -eq $Object) { return $Default }
  try {
    $property = $Object.PSObject.Properties[$Name]
  } catch {
    return $Default
  }
  if ($null -eq $property -or $null -eq $property.Value) { return $Default }
  return $property.Value
}

function Write-ForgeLog([string] $Event, $Data) {
  try {
    $logDir = $script:LogDir
    if (-not $logDir) { return }
    if (-not (Test-Path -LiteralPath $logDir)) {
      New-Item -ItemType Directory -Path $logDir -Force | Out-Null
    }
    $record = [ordered]@{
      timestamp = (Get-Date).ToUniversalTime().ToString('o')
      event     = $Event
      station   = $env:COMPUTERNAME
    }
    if ($Data -is [System.Collections.IDictionary]) {
      foreach ($key in $Data.Keys) { $record[$key] = $Data[$key] }
    }
    $line = ($record | ConvertTo-Json -Compress -Depth 6)
    # Append without a byte order mark: the log is JSON lines and other
    # tools have to be able to read it.
    $encoding = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::AppendAllText((Join-Path $logDir 'forge-events.jsonl'), $line + [Environment]::NewLine, $encoding)
  } catch {
    # logging must never break the run
  }
}

# The action code decides where the result and the marker go. It is taken from
# the job spec; when the spec cannot be found next to the file the inbox is
# searched for the pass, so a failure can still be reported.
function Resolve-ActionCode([string] $PassId, [string] $InFolder) {
  $specPath = Join-Path $InFolder "$PassId.job.json"
  if (Test-Path -LiteralPath $specPath -PathType Leaf) {
    try {
      $spec = Get-Content -LiteralPath $specPath -Raw | ConvertFrom-Json
      $code = [string] (Get-Value $spec 'action_code' '')
      if ($code) { return $code }
    } catch {
      # fall through to the search
    }
  }
  if (Test-Path -LiteralPath $InboxRoot -PathType Container) {
    foreach ($dir in @(Get-ChildItem -LiteralPath $InboxRoot -Directory -ErrorAction SilentlyContinue)) {
      $candidate = Join-Path $dir.FullName "$PassId.job.json"
      if (Test-Path -LiteralPath $candidate -PathType Leaf) {
        try {
          $spec = Get-Content -LiteralPath $candidate -Raw | ConvertFrom-Json
          $code = [string] (Get-Value $spec 'action_code' '')
          if ($code) { return $code }
        } catch {
          continue
        }
      }
    }
  }
  return ''
}

function Convert-AePath([string] $Path) {
  if (-not $Path) { return $null }
  $value = $Path.Trim()
  if ($value -match '^file://([^/]+)/(.*)$') {
    $hostName = $Matches[1]
    $rest = $Matches[2] -replace '/', '\'
    if ($hostName -eq '') {
      return ($rest -replace '^\\([A-Za-z]):\\', '$1:\')
    }
    return "\\$hostName\$rest"
  }
  return ($value -replace '/', '\')
}

# AE passes a colon joined list. Split only where a new path starts so a
# drive letter colon survives.
function Split-AeInputList([string] $Value) {
  if (-not $Value) { return @() }
  $parts = [regex]::Split($Value, ':(?=(?:\\\\|//|[A-Za-z]:[\\/]))') | Where-Object { $_ }
  return @($parts)
}

function Get-FileSha256([string] $Path) {
  return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

function Write-TextFileAtomic([string] $Path, [string] $Text) {
  $tmp = "$Path.tmp"
  $encoding = New-Object System.Text.UTF8Encoding($false)
  [System.IO.File]::WriteAllText($tmp, $Text, $encoding)
  Move-Item -LiteralPath $tmp -Destination $Path -Force
}

# Copies $Source to $Target. An existing target with the same content is
# accepted, a different target is never overwritten.
function Copy-Verified([string] $Source, [string] $Target) {
  if (-not (Test-Path -LiteralPath $Target -PathType Leaf)) {
    $tmp = "$Target.tmp"
    Copy-Item -LiteralPath $Source -Destination $tmp -Force
    Move-Item -LiteralPath $tmp -Destination $Target -Force
    return 'created'
  }
  $a = Get-FileSha256 $Source
  $b = Get-FileSha256 $Target
  if ($a -eq $b) { return 'identical' }
  throw "the outbox already holds a different file with the same name: $Target"
}

# Hands $Source to $Target without a second copy of the bytes when both are
# on the same disk: the file is moved, or linked when the target must stay.
# A gigabyte artwork would otherwise need three times its size on the disk.
function Move-OrLink-Verified([string] $Source, [string] $Target) {
  if (Test-Path -LiteralPath $Target -PathType Leaf) {
    $a = Get-FileSha256 $Source
    $b = Get-FileSha256 $Target
    if ($a -eq $b) { return 'identical' }
    throw "the outbox already holds a different file with the same name: $Target"
  }
  $sourceRoot = [System.IO.Path]::GetPathRoot($Source)
  $targetRoot = [System.IO.Path]::GetPathRoot($Target)
  if ($sourceRoot -and $targetRoot -and $sourceRoot.Equals($targetRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
    try {
      Move-Item -LiteralPath $Source -Destination $Target -Force
      return 'moved'
    } catch {
      # fall through to the link
    }
  }
  Copy-Verified $Source $Target | Out-Null
  return 'copied'
}

# Puts $Source at $Target without copying the bytes when both are on the
# same disk: a hard link is used, which is the same file seen under a second
# name. The source stays where it is.
function Link-OrCopy-Verified([string] $Source, [string] $Target) {
  if (Test-Path -LiteralPath $Target -PathType Leaf) {
    $a = Get-FileSha256 $Source
    $b = Get-FileSha256 $Target
    if ($a -eq $b) { return 'identical' }
    throw "the target already holds a different file with the same name: $Target"
  }
  $sourceRoot = [System.IO.Path]::GetPathRoot($Source)
  $targetRoot = [System.IO.Path]::GetPathRoot($Target)
  if ($sourceRoot -and $targetRoot -and $sourceRoot.Equals($targetRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
    try {
      New-Item -ItemType HardLink -Path $Target -Value $Source -ErrorAction Stop | Out-Null
      return 'linked'
    } catch {
      # fall through to the copy
    }
  }
  Copy-Verified $Source $Target | Out-Null
  return 'copied'
}

# Free space on the disk of a path, -1 when it cannot be read.
function Get-FreeBytes([string] $Path) {
  try {
    $root = [System.IO.Path]::GetPathRoot($Path)
    if (-not $root) { return -1 }
    $drive = New-Object System.IO.DriveInfo($root)
    return $drive.AvailableFreeSpace
  } catch {
    return -1
  }
}

# ---------------------------------------------------------------------------
# configuration
# ---------------------------------------------------------------------------

if (-not $ConfigPath) {
  Write-Error ("Forge station configuration is missing. Looked in: " + ($ConfigCandidates -join ', '))
  exit 2
}

$config = Get-Content -LiteralPath $ConfigPath -Raw | ConvertFrom-Json

$script:LogDir = [string] (Get-Value $config 'log_dir' 'C:\Esko\bg_data_custom_v010\dat\Gravure\log')

$InboxRoot = [string] (Get-Value $config 'inbox_root' '')
$OutboxRoot = [string] (Get-Value $config 'outbox_root' '')
$ProfilesPath = [string] (Get-Value $config 'profiles_path' 'C:\Esko\bg_data_custom_v010\dat\Gravure\profiles.json')
$PythonExe = [string] (Get-Value $config 'python' 'C:\Program Files\Python312\python.exe')
$PrepressScript = [string] (Get-Value $config 'prepress_script' 'C:\Esko\bg_data_custom_v010\dat\Gravure\Forge-Prepress.py')
$OutputSuffix = [string] (Get-Value $config 'output_suffix' '_processed')
if (-not $OutputSuffix) { $OutputSuffix = '_processed' }
$CdrConverter = Get-Value $config 'cdr_converter' $null

Write-ForgeLog 'run-start' ([ordered]@{
  input_files   = $InputFiles
  output_folder = $OutputFolder
  parameters    = @($Parameter1, $Parameter2, $Parameter3, $ExtraArguments | Where-Object { $_ })
})

if (-not $InboxRoot -or -not $OutboxRoot) {
  Write-Error 'Forge station configuration is missing inbox_root or outbox_root'
  exit 2
}

$inputPaths = @()
foreach ($item in (Split-AeInputList $InputFiles)) {
  $converted = Convert-AePath $item
  if ($converted) { $inputPaths += $converted }
}

if ($inputPaths.Count -eq 0) {
  Write-ForgeLog 'run-error' ([ordered]@{ reason = 'no input files were handed over by Gravure Automation' })
  Write-Error 'No input files were handed over by Gravure Automation'
  exit 2
}

$aeOutputFolder = Convert-AePath $OutputFolder

# ---------------------------------------------------------------------------
# per file work
# ---------------------------------------------------------------------------

$exitCode = 0
$results = @()

foreach ($inputPath in $inputPaths) {
  $passId = $null
  $jobSpec = $null
  $outDir = $null
  $workDir = $null

  try {
    if (-not (Test-Path -LiteralPath $inputPath -PathType Leaf)) {
      throw "the staged file is missing: $inputPath"
    }

    $leaf = Split-Path -Leaf $inputPath
    $inFolder = Split-Path -Parent $inputPath
    $hasPrefix = $false

    if ($leaf -match '^(?<pass>[A-Za-z]{2,4}-\d{4}-\d{6,})__(?<name>.+)$') {
      $passId = $Matches['pass']
      $sourceName = $Matches['name']
      $hasPrefix = $true
    }
    else {
      # Without a prefix the pass cannot be read from the name. If the folder
      # holds exactly one job spec the failure still belongs to that pass.
      $candidates = @(Get-ChildItem -LiteralPath $inFolder -Filter '*.job.json' -File -ErrorAction SilentlyContinue)
      if ($candidates.Count -eq 1) {
        $passId = ($candidates[0].BaseName -replace '\.job$', '')
      }
    }

    # The action code decides where the result and the marker go. It is found
    # first, so a failure can always be reported against the right pass.
    if ($passId) {
      $actionCode = Resolve-ActionCode $passId $inFolder
      if ($actionCode -and $actionCode -match '^[a-z0-9][a-z0-9_-]{0,40}$') {
        $outDir = Join-Path $OutboxRoot $actionCode
      }
    }

    if (-not $hasPrefix) {
      throw "the staged file name does not carry a Forge Pass id: $leaf"
    }

    if (-not $actionCode) {
      throw "the action of this pass could not be found, so its result cannot be filed"
    }
    if ($actionCode -notmatch '^[a-z0-9][a-z0-9_-]{0,40}$') {
      throw "the job spec carries an unusable action code: '$actionCode'"
    }
    $outDir = Join-Path $OutboxRoot $actionCode

    $specPath = Join-Path $inFolder "$passId.job.json"

    # safety: the staged file has to live in the configured inbox
    $expectedIn = Join-Path $InboxRoot $actionCode
    if (-not $inFolder.StartsWith($expectedIn, [System.StringComparison]::OrdinalIgnoreCase)) {
      throw "the staged file is not in the configured inbox for action '$actionCode': $inFolder"
    }

    if (-not (Test-Path -LiteralPath $specPath -PathType Leaf)) {
      throw "the job spec is missing next to the staged file: $specPath"
    }
    $jobSpec = Get-Content -LiteralPath $specPath -Raw | ConvertFrom-Json

    $specAction = [string] (Get-Value $jobSpec 'action_code' '')
    if (-not $specAction) { throw 'the job spec has no action_code' }
    if ($specAction -ne $actionCode) {
      throw "the job spec says action '$specAction' but the pass is filed under '$actionCode'"
    }

    if (-not (Test-Path -LiteralPath $outDir)) {
      New-Item -ItemType Directory -Path $outDir -Force | Out-Null
    }

    $suffix = [string] (Get-Value $jobSpec 'output_suffix' '')
    if (-not $suffix) { $suffix = $OutputSuffix }

    # work folder for this pass
    $workDir = Join-Path $env:TEMP "forge-$passId"
    if (Test-Path -LiteralPath $workDir) { Remove-Item -LiteralPath $workDir -Recurse -Force }
    New-Item -ItemType Directory -Path $workDir -Force | Out-Null

    $sourceExt = [System.IO.Path]::GetExtension($inputPath).ToLowerInvariant()
    $pdfPath = $inputPath

    if ($sourceExt -eq '.cdr') {
      $converterCommand = [string] (Get-Value $CdrConverter 'command' '')
      if (-not $converterCommand) {
        throw 'this is a CDR file and no CDR converter is configured on the station (forge-station.json / cdr_converter); export a PDF from CorelDRAW or configure the converter'
      }
      $pdfPath = Join-Path $workDir "$passId.source.pdf"
      $cmd = $converterCommand.Replace('{input}', $inputPath).Replace('{output}', $pdfPath)
      $arguments = @()
      foreach ($a in @(Get-Value $CdrConverter 'args' @())) {
        $arguments += ([string] $a).Replace('{input}', $inputPath).Replace('{output}', $pdfPath)
      }
      Write-ForgeLog 'cdr-convert' ([ordered]@{ pass_id = $passId; command = $cmd; args = $arguments })
      $process = Start-Process -FilePath $cmd -ArgumentList $arguments -NoNewWindow -Wait -PassThru `
        -RedirectStandardOutput (Join-Path $workDir 'convert.out') `
        -RedirectStandardError (Join-Path $workDir 'convert.err')
      if ($process.ExitCode -ne 0) {
        throw "the CDR converter failed with exit code $($process.ExitCode)"
      }
      if (-not (Test-Path -LiteralPath $pdfPath -PathType Leaf)) {
        throw 'the CDR converter did not produce a PDF'
      }
    }
    elseif ($sourceExt -ne '.pdf') {
      throw "the Forge station only processes PDF and CDR files, not '$sourceExt'"
    }

    # prepress
    $stem = [System.IO.Path]::GetFileNameWithoutExtension($sourceName)
    $outputName = "$passId" + '__' + "$stem$suffix.pdf"
    $stagedResult = Join-Path $workDir $outputName
    $reportPath = Join-Path $workDir "$passId.report.json"

    # A big artwork needs room for its output on the disk of the work folder.
    # A separated job writes one plate page per cylinder (one per colour row
    # of the sales order) and every plate carries a rewritten copy of the
    # content, so the output can grow to about the source size per cylinder.
    # The check keeps the station from filling up halfway through.
    $sourceSize = (Get-Item -LiteralPath $pdfPath).Length
    $freeBytes = Get-FreeBytes $workDir
    $plateCount = 1
    if ($jobSpec.PSObject.Properties['separations'] -and $jobSpec.separations) {
      $sepCount = @($jobSpec.separations).Count
      if ($sepCount -gt 1) { $plateCount = $sepCount }
    }
    $neededBytes = [int64] ($sourceSize * 1.2 * $plateCount) + 200MB
    if ($freeBytes -ge 0 -and $freeBytes -lt $neededBytes) {
      throw ("the station has only {0:N0} MB free but the artwork needs about {1:N0} MB " +
             "for {2} plate page(s); the file was not processed") -f `
             ($freeBytes / 1MB), ($neededBytes / 1MB), $plateCount
    }

    $prepressArgs = @(
      $PrepressScript,
      '--input', $pdfPath,
      '--job-spec', $specPath,
      '--output', $stagedResult,
      '--profiles', $ProfilesPath,
      '--report', $reportPath
    )
    Write-ForgeLog 'prepress-start' ([ordered]@{ pass_id = $passId; args = $prepressArgs })

    # stderr goes to a file: a native command writing to stderr must not turn
    # into a terminating error just because the task runs with Stop.
    $stderrPath = Join-Path $workDir 'prepress.err'
    $prepressOut = & $PythonExe @prepressArgs 2> $stderrPath | Out-String
    $prepressExit = $LASTEXITCODE
    $prepressErr = ''
    if (Test-Path -LiteralPath $stderrPath) {
      $prepressErr = (Get-Content -LiteralPath $stderrPath -Raw)
    }
    Write-ForgeLog 'prepress-end' ([ordered]@{
      pass_id = $passId
      exit_code = $prepressExit
      output = $prepressOut
      stderr = $prepressErr
    })

    if ($prepressExit -eq 2 -or -not (Test-Path -LiteralPath $stagedResult -PathType Leaf)) {
      throw "prepress failed: $prepressOut $prepressErr"
    }

    # hand the result to the worker
    $outboxTarget = Join-Path $outDir $outputName
    $copyState = Move-OrLink-Verified $stagedResult $outboxTarget
    Write-ForgeLog 'outbox-written' ([ordered]@{ pass_id = $passId; file = $outputName; state = $copyState })

    # and make the result visible in the Automation Engine ticket
    if ($aeOutputFolder -and (Test-Path -LiteralPath $aeOutputFolder -PathType Container)) {
      try {
        Link-OrCopy-Verified $outboxTarget (Join-Path $aeOutputFolder $outputName) | Out-Null
      } catch {
        Write-ForgeLog 'ae-output-copy-failed' ([ordered]@{ pass_id = $passId; reason = $_.Exception.Message })
      }
    }

    # the report travels with the result
    if (Test-Path -LiteralPath $reportPath -PathType Leaf) {
      Copy-Verified $reportPath (Join-Path $outDir "$passId.report.json") | Out-Null
    }

    $warnings = @()
    if (Test-Path -LiteralPath $reportPath -PathType Leaf) {
      $report = Get-Content -LiteralPath $reportPath -Raw | ConvertFrom-Json
      $warnings = @(Get-Value $report 'warnings' @())
    }

    if ($warnings.Count -gt 0 -and $exitCode -eq 0) { $exitCode = 1 }

    $doneMarker = Join-Path $outDir "$passId.done"
    Write-TextFileAtomic $doneMarker (($warnings -join ' | '))
    Write-ForgeLog 'pass-done' ([ordered]@{ pass_id = $passId; output = $outputName; warnings = $warnings })

    $results += [ordered]@{ pass_id = $passId; output = $outputName; warnings = $warnings }
  }
  catch {
    $message = $_.Exception.Message
    Write-ForgeLog 'pass-failed' ([ordered]@{ pass_id = $passId; input = $inputPath; reason = $message })
    if ($passId -and $outDir) {
      try {
        if (-not (Test-Path -LiteralPath $outDir)) {
          New-Item -ItemType Directory -Path $outDir -Force | Out-Null
        }
        Write-TextFileAtomic (Join-Path $outDir "$passId.error") $message
      } catch {
        Write-ForgeLog 'error-marker-failed' ([ordered]@{ pass_id = $passId; reason = $_.Exception.Message })
      }
    }
    $exitCode = 2
    $results += [ordered]@{ pass_id = $passId; error = $message }
  }

  # The work folder of this pass is cleaned: a half written result of a big
  # artwork must not stay on the disk.
  if ($workDir -and (Test-Path -LiteralPath $workDir)) {
    try {
      Remove-Item -LiteralPath $workDir -Recurse -Force -ErrorAction SilentlyContinue
    } catch {
      Write-ForgeLog 'work-cleanup-failed' ([ordered]@{ pass_id = $passId; reason = $_.Exception.Message })
    }
  }
}

Write-ForgeLog 'run-end' ([ordered]@{ exit_code = $exitCode; results = $results })
if ($exitCode -eq 2) { exit 2 }
if ($exitCode -eq 1) { exit 1 }
exit 0
