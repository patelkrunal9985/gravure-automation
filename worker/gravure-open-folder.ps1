#Requires -Version 5.1
<#
  Gravure folder opener (protocol handler for gravure: links).

  Windows runs this script through
    HKCU\Software\Classes\gravure\shell\open\command
  when a gravure: link is clicked (for example from ERPNext). It turns
  gravure:2627/June/CUSTOMER/KG.../Kreativ%20Files into the matching folder
  below the configured NAS roots and opens it in Explorer.

  No administrator rights and no Python are needed. Roots come from
  %LOCALAPPDATA%\Gravure\open-folder.json (written by the installer).
  -PrintOnly prints the resolved folder instead of opening it (tests).
  -ConfigPath points to another config file.
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [string] $Uri = '',
    [string] $ConfigPath = (Join-Path $env:LOCALAPPDATA 'Gravure\open-folder.json'),
    [switch] $PrintOnly,
    [switch] $NoMessage
)

$ErrorActionPreference = 'Stop'

$configDir = Split-Path -Parent $ConfigPath
if (-not $configDir) { $configDir = '.' }
$script:LogPath = Join-Path $configDir 'open-folder.log'

function Write-Log {
    param([string] $Message)
    try {
        if (-not (Test-Path -LiteralPath $configDir)) {
            New-Item -ItemType Directory -Path $configDir -Force | Out-Null
        }
        if ((Test-Path -LiteralPath $script:LogPath) -and
            ((Get-Item -LiteralPath $script:LogPath).Length -gt 262144)) {
            Move-Item -LiteralPath $script:LogPath -Destination ($script:LogPath + '.old') -Force
        }
        $line = ('{0} {1}' -f (Get-Date).ToString('yyyy-MM-dd HH:mm:ss'), $Message)
        Add-Content -LiteralPath $script:LogPath -Value $line -Encoding UTF8
    } catch { }
}

function Show-Problem {
    param([string] $Message)
    Write-Log ('ERROR ' + $Message)
    if ($PrintOnly) {
        Write-Output ('ERROR: ' + $Message)
        return
    }
    if (-not $NoMessage) {
        try {
            Add-Type -AssemblyName System.Windows.Forms
            [void][System.Windows.Forms.MessageBox]::Show(
                $Message, 'Gravure folder opener', 'OK', 'Warning')
        } catch { }
    }
}

function Get-ConfiguredRoots {
    param([string] $Path)
    if (Test-Path -LiteralPath $Path -PathType Leaf) {
        try {
            $cfg = Get-Content -LiteralPath $Path -Raw -Encoding UTF8 | ConvertFrom-Json
            $list = @()
            if ($cfg -and $cfg.roots) {
                $list = @($cfg.roots | Where-Object { $_ -and ([string]$_).Trim() })
            }
            if ($list.Count -gt 0) { return $list }
        } catch { }
    }
    if ($env:GRAVURE_NAS_ROOTS) {
        $list = @($env:GRAVURE_NAS_ROOTS -split ';' |
                  Where-Object { $_.Trim() } | ForEach-Object { $_.Trim() })
        if ($list.Count -gt 0) { return $list }
    }
    return @('\\192.168.31.15\KGAUTOMATION', '\\KREATIV\KGAUTOMATION')
}

function Convert-GravureUriToRelative {
    param([string] $RawUri)
    if (-not $RawUri) { throw 'No gravure: address was given.' }
    $text = $RawUri.Trim()
    if ($text -notmatch '(?i)^gravure:') { throw 'That is not a gravure: address.' }
    $rest = $text -replace '(?i)^gravure:/*', ''
    if ($rest -match '[?#\x00-\x1f]') {
        throw 'The gravure: address contains unsupported characters.'
    }
    $decoded = ''
    try { $decoded = [System.Uri]::UnescapeDataString($rest) }
    catch { throw 'The gravure: address could not be decoded.' }
    if ($decoded -match '[?#\x00-\x1f]') {
        throw 'The gravure: address contains unsupported characters.'
    }
    $rel = ($decoded -replace '/', '\').Trim('\')
    $segments = @()
    if ($rel) { $segments = @($rel -split '\\') }
    $invalid = [System.IO.Path]::GetInvalidFileNameChars()
    foreach ($seg in $segments) {
        if (-not $seg -or $seg -eq '.' -or $seg -eq '..') {
            throw 'The gravure: address contains an invalid path segment.'
        }
        if ($seg -match '[:*?"<>|]') {
            throw 'The gravure: address contains an invalid character.'
        }
        if ($seg -match '[. ]$') {
            throw 'The gravure: address contains an invalid path segment.'
        }
        if ($seg -match '(?i)^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?$') {
            throw 'The gravure: address contains an invalid path segment.'
        }
        foreach ($ch in $invalid) {
            if ($ch -ne '\' -and $seg.IndexOf($ch) -ge 0) {
                throw 'The gravure: address contains an invalid character.'
            }
        }
    }
    return ($segments -join '\')
}

function Test-RootPath {
    param([string] $Path)
    if (-not $Path) { return $false }
    if ($Path -match '(^|\\)\.\.(\\|$)') { return $false }
    return ($Path -match '^(\\\\[^\\/:*?"<>|]+\\[^\\/:*?"<>|]+|[A-Za-z]:\\.+)$')
}

function Resolve-OpenTarget {
    param([string] $Relative, $Roots)
    $ancestor = $null
    $share = $null
    $segments = @()
    if ($Relative) { $segments = @($Relative -split '\\') }
    foreach ($rawRoot in @($Roots)) {
        $clean = (([string]$rawRoot).Trim() -replace '/', '\').TrimEnd('\')
        if (-not (Test-RootPath $clean)) { continue }
        $reachable = $false
        try { $reachable = Test-Path -LiteralPath $clean -PathType Container } catch { $reachable = $false }
        if (-not $reachable) { continue }
        if (-not $share) { $share = $clean }
        if (-not $Relative) { return $clean }
        $candidate = $clean + '\' + ($segments -join '\')
        if (Test-Path -LiteralPath $candidate -PathType Container) { return $candidate }
        if (-not $ancestor) {
            for ($i = $segments.Count - 1; $i -ge 1; $i--) {
                $parentRel = ($segments[0..($i - 1)] -join '\')
                $parent = $clean + '\' + $parentRel
                if (Test-Path -LiteralPath $parent -PathType Container) {
                    $ancestor = $parent
                    break
                }
            }
        }
    }
    if ($ancestor) { return $ancestor }
    return $share
}

$exitCode = 0
try {
    $relative = Convert-GravureUriToRelative $Uri
    $roots = @(Get-ConfiguredRoots $ConfigPath)
    $target = Resolve-OpenTarget $relative $roots
    if (-not $target) {
        Show-Problem ('The NAS share could not be reached. Tried: ' + ($roots -join ', '))
        exit 3
    }
    if ($PrintOnly) {
        Write-Output $target
        exit 0
    }
    Write-Log ('OK uri=' + $Uri + ' target=' + $target)
    Start-Process -FilePath (Join-Path $env:SystemRoot 'explorer.exe') -ArgumentList ('"' + $target + '"')
    exit 0
} catch {
    Show-Problem $_.Exception.Message
    exit 2
}
