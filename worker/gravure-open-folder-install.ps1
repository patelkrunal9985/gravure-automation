#Requires -Version 5.1
<#
  Gravure folder opener installer.

  Registers the gravure: protocol for the current Windows user so that the
  "Open folder" button in ERPNext opens the job folder in Explorer. No
  administrator rights and no Python are needed:

    - writes the folder opener script to %LOCALAPPDATA%\Gravure
    - writes the NAS roots to %LOCALAPPDATA%\Gravure\open-folder.json
    - registers HKCU\Software\Classes\gravure

  The .bat installer on the desktop runs this script with the folder opener
  embedded. Running this .ps1 directly from the repo needs -HandlerSource
  pointing at gravure-open-folder.ps1.

  Useful options:
    -Roots <string[]>   NAS roots to try, in order. Each may be a host
                        (192.168.31.15 -> \\192.168.31.15\KGAUTOMATION), a
                        share (\\host\share) or a local folder (tests).
                        Default: \\192.168.31.15\KGAUTOMATION, then
                        \\KREATIV\KGAUTOMATION.
    -Uninstall          remove the registration and the installed files.
    -NoPause            do not wait for Enter at the end (automation/tests).
#>
[CmdletBinding()]
param(
    [string[]] $Roots = @(),
    [string] $HandlerPath = (Join-Path $env:LOCALAPPDATA 'Gravure\gravure-open-folder.ps1'),
    [string] $ConfigPath = (Join-Path $env:LOCALAPPDATA 'Gravure\open-folder.json'),
    [string] $RegistryKey = 'HKCU:\Software\Classes\gravure',
    [string] $HandlerSource = '',
    [switch] $Uninstall,
    [switch] $NoPause
)

$ErrorActionPreference = 'Stop'

$script:HandlerBase64 = @'
__HANDLER_BASE64__
'@

function Write-Utf8File {
    param([string] $Path, [string] $Text)
    $dir = Split-Path -Parent $Path
    if ($dir -and -not (Test-Path -LiteralPath $dir -PathType Container)) {
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
    }
    $tmp = $Path + '.new-' + $PID
    [System.IO.File]::WriteAllText($tmp, $Text, (New-Object System.Text.UTF8Encoding($false)))
    if (Test-Path -LiteralPath $Path -PathType Leaf) {
        [System.IO.File]::Copy($tmp, $Path, $true)
        Remove-Item -LiteralPath $tmp -Force
    } else {
        Move-Item -LiteralPath $tmp -Destination $Path
    }
}

function ConvertTo-GravureRoot {
    param([string] $Value)
    $v = ([string]$Value).Trim()
    if (-not $v) { throw 'A NAS root cannot be empty.' }
    if ($v -match '^[A-Za-z]:[\\/]') {
        $v = ($v -replace '/', '\').TrimEnd('\')
        if ($v -notmatch '^[A-Za-z]:\\.+') { throw "Invalid local root: $Value" }
        return $v
    }
    $unc = ($v -replace '/', '\') -replace '^\\+', ''
    $parts = @($unc -split '\\' | Where-Object { $_ -ne '' })
    if ($parts.Count -lt 1 -or $parts.Count -gt 2) {
        throw "Give a NAS host (192.168.31.15) or a share (\\host\share). Got: $Value"
    }
    if ($parts[0] -match '[\\/:*?"<>|\s]') { throw "Invalid NAS host: $Value" }
    $share = 'KGAUTOMATION'
    if ($parts.Count -eq 2) {
        $share = $parts[1]
        if ($share -match '[\\/:*?"<>|]' -or $share -match '^\.+$') { throw "Invalid NAS share: $Value" }
    }
    return '\\' + $parts[0] + '\' + $share
}

$exitCode = 0
try {
    if ($RegistryKey -notmatch '^HKCU:\\Software\\(Classes\\gravure|GravureTest-[A-Za-z0-9-]+)$') {
        throw "Refusing to touch a registry key outside HKCU:\Software\Classes\gravure: $RegistryKey"
    }
    $handlerFull = [System.IO.Path]::GetFullPath($HandlerPath)
    $configFull = [System.IO.Path]::GetFullPath($ConfigPath)

    if ($Uninstall) {
        if (Test-Path -LiteralPath $RegistryKey) {
            Remove-Item -LiteralPath $RegistryKey -Recurse -Force
        }
        foreach ($file in @($handlerFull, $configFull)) {
            if (Test-Path -LiteralPath $file -PathType Leaf) { Remove-Item -LiteralPath $file -Force }
        }
        Write-Host ''
        Write-Host 'Gravure folder opener removed.' -ForegroundColor Green
        Write-Host ('  registry : ' + $RegistryKey + ' (deleted)')
        Write-Host ('  files    : ' + $handlerFull)
        Write-Host ('             ' + $configFull)
    } else {
        # 1. Folder opener script.
        $handlerText = ''
        if ($HandlerSource) {
            if (-not (Test-Path -LiteralPath $HandlerSource -PathType Leaf)) {
                throw "Folder opener script not found: $HandlerSource"
            }
            $handlerText = [System.IO.File]::ReadAllText($HandlerSource)
        } else {
            $b64 = ($script:HandlerBase64 -replace '\s+', '')
            if (-not $b64 -or $b64 -notmatch '^[A-Za-z0-9+/]+=*$') {
                throw 'This script has no embedded folder opener. Run the installer .bat (recommended) or pass -HandlerSource worker\gravure-open-folder.ps1.'
            }
            $handlerText = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String($b64))
        }
        if ($handlerText -notmatch 'Convert-GravureUriToRelative') {
            throw 'The folder opener script looks wrong (unexpected content).'
        }

        # 2. NAS roots, in order, without duplicates.
        if (-not $Roots -or $Roots.Count -eq 0) {
            $Roots = @('\\192.168.31.15\KGAUTOMATION', '\\KREATIV\KGAUTOMATION')
        }
        $cleanRoots = New-Object System.Collections.Generic.List[string]
        foreach ($r in $Roots) {
            $norm = ConvertTo-GravureRoot $r
            $dup = $false
            foreach ($seen in $cleanRoots) { if ($seen -ieq $norm) { $dup = $true } }
            if (-not $dup) { [void]$cleanRoots.Add($norm) }
        }
        if ($cleanRoots.Count -eq 0) { throw 'No NAS roots to configure.' }

        # 3. Files.
        Write-Utf8File $handlerFull $handlerText
        $json = (@{ roots = @($cleanRoots.ToArray()) } | ConvertTo-Json -Depth 3) + "`r`n"
        Write-Utf8File $configFull $json

        # 4. Registry (current user only, replaces any older gravure: handler).
        $classes = 'HKCU:\Software\Classes'
        if (-not (Test-Path -LiteralPath $classes)) { New-Item -Path $classes -Force | Out-Null }
        if (Test-Path -LiteralPath $RegistryKey) { Remove-Item -LiteralPath $RegistryKey -Recurse -Force }
        New-Item -Path $RegistryKey -Force | Out-Null
        Set-Item -LiteralPath $RegistryKey -Value 'URL:Gravure Folder Opener'
        New-ItemProperty -LiteralPath $RegistryKey -Name 'URL Protocol' -Value '' -PropertyType String -Force | Out-Null
        $iconKey = Join-Path $RegistryKey 'DefaultIcon'
        New-Item -Path $iconKey -Force | Out-Null
        Set-Item -LiteralPath $iconKey -Value (($env:SystemRoot.TrimEnd('\')) + '\System32\shell32.dll,3')
        $shellKey = Join-Path $RegistryKey 'shell'
        New-Item -Path $shellKey -Force | Out-Null
        $openKey = Join-Path $shellKey 'open'
        New-Item -Path $openKey -Force | Out-Null
        $cmdKey = Join-Path $openKey 'command'
        New-Item -Path $cmdKey -Force | Out-Null
        $psExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
        $command = '"' + $psExe + '" -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + $handlerFull + '" "%1"'
        Set-Item -LiteralPath $cmdKey -Value $command

        # 5. Read back what was written.
        $readCmd = (Get-Item -LiteralPath $cmdKey).GetValue('')
        $readProto = (Get-Item -LiteralPath $RegistryKey).GetValue('URL Protocol')
        if ($readCmd -ne $command) { throw 'The registry command did not read back as written.' }
        if ($null -eq $readProto) { throw 'The URL Protocol marker was not registered.' }
        if (-not (Test-Path -LiteralPath $handlerFull -PathType Leaf)) {
            throw 'The folder opener script was not written.'
        }

        Write-Host ''
        Write-Host 'Gravure folder opener installed.' -ForegroundColor Green
        Write-Host ''
        Write-Host ('  registered for : ' + $env:USERNAME + ' (no administrator rights needed)')
        Write-Host ('  handler script : ' + $handlerFull)
        Write-Host ('  settings file  : ' + $configFull)
        Write-Host ('  registry key   : ' + $RegistryKey)
        Write-Host '  NAS roots, in order:'
        foreach ($r in $cleanRoots) {
            $ok = $false
            try { $ok = Test-Path -LiteralPath $r -PathType Container } catch { $ok = $false }
            if ($ok) {
                Write-Host ('    reachable     : ' + $r) -ForegroundColor Green
            } else {
                Write-Host ('    not reachable : ' + $r + '  (normal when off the office network)') -ForegroundColor Yellow
            }
        }
        Write-Host ''
        Write-Host 'Next: open ERPNext, open a Gravure Job and click "Open folder".'
        Write-Host 'The browser may ask once to allow gravure links - allow it and open.'
        Write-Host 'To change the NAS host later, edit the settings file above or run this installer again.'
    }
} catch {
    $exitCode = 1
    Write-Host ''
    Write-Host ('Install failed: ' + $_.Exception.Message) -ForegroundColor Red
}

if (-not $NoPause) {
    Write-Host ''
    try { [void](Read-Host 'Press Enter to close') } catch { }
}
exit $exitCode
