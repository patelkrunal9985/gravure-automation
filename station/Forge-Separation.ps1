<#
.SYNOPSIS
  Forge Separation station entry point. Called by the "Run Script" task after
  the PitStop separation task in the FORGE Separation workflow.

.DESCRIPTION
  Automation Engine hands a PowerShell script the input files as one
  colon-joined positional argument, the workflow output folder as the second,
  and any ticket script parameters after that. This script does not rely on
  ticket parameters: everything it needs is in forge-station.json next to
  this file, and everything about the individual job is in the job spec and
  source inventory the bridge wrote next to the locally staged PDF.

  The PitStop separation action list has already transformed the staged PDF
  in place. For every staged file this script:

    1. reads <pass id>.job.json next to the staged file,
    2. runs forge_separation_check.py to verify the transformed PDF against
       <pass id>.source.json, the job spec and profiles.json,
    3. moves the verified output into the Forge outbox as
       <pass id>__<name><suffix>.pdf, never overwriting a file with
       different content,
    4. copies the validation report into the outbox as
       <pass id>.report.json,
    5. writes <pass id>.done when every output is in place, or
       <pass id>.error with the reason when anything went wrong.

  Exit code: 0 = ok, 1 = warning, 2 = error.

  Nothing outside the Forge local staging folders and the temporary work
  folder is ever written. The source artwork is never touched.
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

# Automation Engine copies the script into a temporary folder before it runs
# it, so the configuration next to the script is not always there. The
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

# Automation Engine passes a colon joined list. Split only where a new path
# starts so a drive letter colon survives.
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
      # fall through to the copy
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
$SeparationChecker = [string] (Get-Value $config 'separation_checker' 'C:\Esko\bg_data_custom_v010\dat\Gravure\Forge\forge_separation_check.py')
$SeparationSplitter = [string] (Get-Value $config 'separation_splitter' 'C:\Esko\bg_data_custom_v010\dat\Gravure\Forge\forge_separation_split.py')
if (-not $SeparationSplitter) { $SeparationSplitter = 'C:\Esko\bg_data_custom_v010\dat\Gravure\Forge\forge_separation_split.py' }
$SeparationSuffix = [string] (Get-Value $config 'separation_suffix' '_separation')
if (-not $SeparationSuffix) { $SeparationSuffix = '_separation' }

Write-ForgeLog 'run-start' ([ordered]@{
  action        = 'separation'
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
  Write-ForgeLog 'run-error' ([ordered]@{ action = 'separation'; reason = 'no input files were handed over by Gravure Automation' })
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
    $sourceName = ''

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
      if (-not $actionCode) {
        # The spec is the normal source of the action code. If it is missing
        # the inbox folder still says which action the pass was staged for;
        # this script only files the separation action.
        $folderCode = Split-Path -Leaf $inFolder
        if ($folderCode -eq 'separation') { $actionCode = $folderCode }
      }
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
    if ($actionCode -ne 'separation') {
      throw "this station script only finalizes the 'separation' action, not '$actionCode'"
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
    $specPass = [string] (Get-Value $jobSpec 'pass_id' '')
    if ($specPass -and $specPass -ne $passId) {
      throw "the job spec belongs to pass '$specPass', not '$passId'"
    }
    $suffix = [string] (Get-Value $jobSpec 'output_suffix' '')
    if ($suffix -ne $SeparationSuffix) {
      throw "the job spec output suffix is '$suffix', expected '$SeparationSuffix'"
    }

    $sourceExt = [System.IO.Path]::GetExtension($inputPath).ToLowerInvariant()
    if ($sourceExt -ne '.pdf') {
      throw "the separation station only processes PDF files, not '$sourceExt'"
    }

    $inventoryPath = Join-Path $inFolder "$passId.source.json"
    if (-not (Test-Path -LiteralPath $inventoryPath -PathType Leaf)) {
      throw "the source inventory is missing next to the staged file: $inventoryPath"
    }
    if (-not (Test-Path -LiteralPath $SeparationChecker -PathType Leaf)) {
      throw "the separation checker is missing: $SeparationChecker"
    }
    if (-not (Test-Path -LiteralPath $SeparationSplitter -PathType Leaf)) {
      throw "the separation splitter is missing: $SeparationSplitter"
    }
    if (-not (Test-Path -LiteralPath $ProfilesPath -PathType Leaf)) {
      throw "the profiles file is missing: $ProfilesPath"
    }

    if (-not (Test-Path -LiteralPath $outDir)) {
      New-Item -ItemType Directory -Path $outDir -Force | Out-Null
    }

    # The validation report and its stderr are tiny; the PDF itself stays in
    # the inbox until it has been verified and is then moved to the outbox.
    $workDir = Join-Path $env:TEMP "forge-$passId-separation"
    if (Test-Path -LiteralPath $workDir) { Remove-Item -LiteralPath $workDir -Recurse -Force }
    New-Item -ItemType Directory -Path $workDir -Force | Out-Null

    $stem = [System.IO.Path]::GetFileNameWithoutExtension($sourceName)
    $outputName = "$passId" + '__' + "$stem$suffix.pdf"
    $outboxTarget = Join-Path $outDir $outputName
    $reportPath = Join-Path $workDir "$passId.report.json"
    $splitOutputPath = Join-Path $workDir $outputName
    $splitReportPath = Join-Path $workDir "$passId.split-report.json"

    # The PitStop transform must have changed the staged file before we split
    # it. Compare the staged input SHA-256 against the source SHA-256 recorded
    # in the job spec / source inventory.
    $sourceSha = [string] (Get-Value $jobSpec 'source_sha256' '')
    if (-not $sourceSha -and (Test-Path -LiteralPath $inventoryPath -PathType Leaf)) {
      $inventory = Get-Content -LiteralPath $inventoryPath -Raw | ConvertFrom-Json
      $sourceSha = [string] (Get-Value $inventory 'source_sha256' '')
    }
    if ($sourceSha) {
      $inputHash = Get-FileHash -LiteralPath $inputPath -Algorithm SHA256 | Select-Object -ExpandProperty Hash
      if ($inputHash -eq $sourceSha) {
        throw "the separated output is identical to the source; the separation transform did not change the file"
      }
    }

    # Split the single-page PitStop composite into one page per Sales Order
    # colour row (page 1 = full-colour composite unchanged).
    $splitterArgs = @(
      $SeparationSplitter,
      '--input', $inputPath,
      '--output', $splitOutputPath,
      '--job-spec', $specPath,
      '--profiles', $ProfilesPath,
      '--report', $splitReportPath,
      '--pass-id', $passId,
      '--output-name', $outputName
    )
    Write-ForgeLog 'separation-split-start' ([ordered]@{ pass_id = $passId; args = $splitterArgs })

    $splitErrPath = Join-Path $workDir 'separation-split.err'
    $splitOut = & $PythonExe @splitterArgs 2> $splitErrPath | Out-String
    $splitExit = $LASTEXITCODE
    $splitErr = ''
    if (Test-Path -LiteralPath $splitErrPath) {
      $splitErr = (Get-Content -LiteralPath $splitErrPath -Raw)
    }
    Write-ForgeLog 'separation-split-end' ([ordered]@{
      pass_id = $passId
      exit_code = $splitExit
      output = $splitOut
      stderr = $splitErr
    })

    if ($splitExit -ne 0) {
      throw "separation split failed: $splitOut $splitErr"
    }
    if (-not (Test-Path -LiteralPath $splitOutputPath -PathType Leaf)) {
      throw "separation split wrote no output: $splitOutputPath"
    }

    # Validate the multi-page split output against the inventory, spec and
    # profiles (page count/order, ink isolation, matching boxes, /ForgePlate).
    $checkerArgs = @(
      $SeparationChecker,
      'check',
      '--input', $splitOutputPath,
      '--inventory', $inventoryPath,
      '--job-spec', $specPath,
      '--profiles', $ProfilesPath,
      '--report', $reportPath,
      '--pass-id', $passId,
      '--output-name', $outputName
    )
    Write-ForgeLog 'separation-check-start' ([ordered]@{ pass_id = $passId; args = $checkerArgs })

    # stderr goes to a file: a native command writing to stderr must not turn
    # into a terminating error just because the task runs with Stop.
    $stderrPath = Join-Path $workDir 'separation-check.err'
    $checkOut = & $PythonExe @checkerArgs 2> $stderrPath | Out-String
    $checkExit = $LASTEXITCODE
    $checkErr = ''
    if (Test-Path -LiteralPath $stderrPath) {
      $checkErr = (Get-Content -LiteralPath $stderrPath -Raw)
    }
    Write-ForgeLog 'separation-check-end' ([ordered]@{
      pass_id = $passId
      exit_code = $checkExit
      output = $checkOut
      stderr = $checkErr
    })

    if ($checkExit -ne 0 -and $checkExit -ne 1) {
      throw "separation validation failed: $checkOut $checkErr"
    }
    if (-not (Test-Path -LiteralPath $reportPath -PathType Leaf)) {
      throw "separation validation wrote no report: $reportPath"
    }
    $report = Get-Content -LiteralPath $reportPath -Raw | ConvertFrom-Json
    if (-not [bool] (Get-Value $report 'ok' $false)) {
      $details = @(Get-Value $report 'errors' @()) -join ' | '
      if (-not $details) { $details = $checkOut }
      throw "separation validation failed: $details"
    }

    # Hand the verified multi-page separation output to the outbox. This moves
    # the staged copy on the single-disk layout, so a big artwork never needs a
    # second copy of its bytes.
    $splitSize = (Get-Item -LiteralPath $splitOutputPath).Length
    $sourceRoot = [System.IO.Path]::GetPathRoot($splitOutputPath)
    $targetRoot = [System.IO.Path]::GetPathRoot($outboxTarget)
    if (-not ($sourceRoot -and $targetRoot -and
              $sourceRoot.Equals($targetRoot, [System.StringComparison]::OrdinalIgnoreCase))) {
      $freeBytes = Get-FreeBytes $outboxTarget
      $neededBytes = [int64] ($splitSize * 1.1) + 50MB
      if ($freeBytes -ge 0 -and $freeBytes -lt $neededBytes) {
        throw ("the outbox disk has only {0:N0} MB free but the output needs about {1:N0} MB" -f `
          ($freeBytes / 1MB), ($neededBytes / 1MB))
      }
    }

    $copyState = Move-OrLink-Verified $splitOutputPath $outboxTarget
    Write-ForgeLog 'outbox-written' ([ordered]@{ pass_id = $passId; file = $outputName; state = $copyState; action = 'separation' })

    # Make the result visible in the workflow's temporary output folder.
    if ($aeOutputFolder -and (Test-Path -LiteralPath $aeOutputFolder -PathType Container)) {
      try {
        Link-OrCopy-Verified $outboxTarget (Join-Path $aeOutputFolder $outputName) | Out-Null
      } catch {
        Write-ForgeLog 'output-copy-failed' ([ordered]@{ pass_id = $passId; reason = $_.Exception.Message })
      }
    }

    # The validation report travels with the result.
    Copy-Verified $reportPath (Join-Path $outDir "$passId.report.json") | Out-Null

    $warnings = @(Get-Value $report 'warnings' @())
    if ($warnings.Count -gt 0 -and $exitCode -eq 0) { $exitCode = 1 }

    $doneMarker = Join-Path $outDir "$passId.done"
    Write-TextFileAtomic $doneMarker (($warnings -join ' | '))
    Write-ForgeLog 'pass-done' ([ordered]@{
      pass_id = $passId
      action = 'separation'
      output = $outputName
      warnings = $warnings
    })

    $results += [ordered]@{ pass_id = $passId; output = $outputName; warnings = $warnings }
  }
  catch {
    $message = $_.Exception.Message
    Write-ForgeLog 'pass-failed' ([ordered]@{ pass_id = $passId; action = 'separation'; input = $inputPath; reason = $message })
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

  # Only the tiny report/stderr work folder belongs to this pass; clean it.
  if ($workDir -and (Test-Path -LiteralPath $workDir)) {
    try {
      Remove-Item -LiteralPath $workDir -Recurse -Force -ErrorAction SilentlyContinue
    } catch {
      Write-ForgeLog 'work-cleanup-failed' ([ordered]@{ pass_id = $passId; reason = $_.Exception.Message })
    }
  }
}

Write-ForgeLog 'run-end' ([ordered]@{ action = 'separation'; exit_code = $exitCode; results = $results })
if ($exitCode -eq 2) { exit 2 }
if ($exitCode -eq 1) { exit 1 }
exit 0
