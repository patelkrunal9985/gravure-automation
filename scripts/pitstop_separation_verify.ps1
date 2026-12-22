#requires -Version 5.1
<#
.SYNOPSIS
  Forge + PitStop separation verification workflow for gravure jobs.

  Opens a PDF in Adobe Acrobat (via COM) to confirm it is a valid, openable
  file, then analyses all separations / DeviceN colour spaces with pypdf and
  compares them against the job-spec expected ink list. Produces a text +
  JSON verification report.

  PitStop Pro 26.11 is installed as an Acrobat plugin. This script does NOT
  require a PitStop COM licence - it drives Acrobat COM only (proven working)
  and uses pypdf for the colour-space analysis. PitStop action lists (.eal)
  are run from the GUI: Acrobat > Plugins > PitStop Pro > Action Lists.
  See PITSTOP_GUI_RUNBOOK.md for the screenshot-verified step-by-step.

  IMPORTANT: Only "Check ..." action lists are read-only preflights. Action
  lists named Ensure/Convert/Remap/Make/Generate/Rasterize/Set/Combine edit
  the document. Never run those on the live Forge output.

.DESCRIPTION
  This is the post-Forge separation check for the Ohio GT Vision 3
  rotoengraving workflow (120 µm stylus). It verifies the single-page
  all-separations output preserves the original DeviceN/Separation colour
  spaces, carries no /ForgePlate, and matches the expected 8 separations.

  Expected separations (from station/profiles.json ink_map):
    BLACK, P ORANGE 021, SP GREEN, P 265, CYAN, MAGENTA, YELLOW, WHITE

  Non-printing inks (never offered/matched): Kre*, Dimensions and text.

.PARAMETER InputPdf
  Path to the PDF to verify (Forge output or artist reference).

.PARAMETER ReportPath
  Path to write the verification report (default: Forge reports folder
  C:\Esko\bg_data_custom_v010\dat\Gravure\Forge\reports\<name>.separation-report.json
  when present, otherwise %TEMP%\gravure-verify. Never defaults to the live
  NAS output folder).

.PARAMETER ExpectedInks
  Comma-separated list of expected separation ink names. Default is the
  FROOTOLA CHOCO GOAL 8-ink set.

.PARAMETER NoAcrobat
  Skip the Acrobat COM open/close validation (pypdf analysis only).

.PARAMETER ApplyPitStop
  If set, prints the read-only PitStop GUI checks to run in Acrobat after
  this verification (plus the verified 2026-12-23 results). Does not apply
  them automatically - PitStop has no scriptable COM interface on this machine.

.NOTES
  Requires: Adobe Acrobat Pro (AcroExch COM), Python 3 with pypdf.
  Run: powershell -ExecutionPolicy Bypass -File scripts\pitstop_separation_verify.ps1 -InputPdf <pdf>
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string] $InputPdf,

    [string] $ReportPath,

    [string] $ExpectedInks = 'BLACK,P ORANGE 021,SP GREEN,P 265,CYAN,MAGENTA,YELLOW,WHITE',

    [switch] $NoAcrobat,

    [switch] $ApplyPitStop
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

# ---------------------------------------------------------------------------
# Helper: normalise ink names for comparison.
#
# Matching rules (from station/profiles.json ink_map documentation):
#   - case, space and punctuation insensitive
#   - leading 'P', 'PANTONE' ignored
#   - trailing 'C'/'U' ignored
#   - leading zeros ignored
#
# Examples:
#   'P 265'          -> '265'
#   'PANTONE 265 C'  -> '265'
#   'P ORANGE 021'   -> 'ORANGE021'
#   'PANTONE Orange 021 C' -> 'ORANGE021'
# ---------------------------------------------------------------------------
function Normalize-InkName {
    param([string] $Name)

    $n = $Name.ToUpperInvariant()
    # Remove all non-alphanumeric characters
    $n = $n -replace '[^A-Za-z0-9]', ''
    # Strip leading 'PANTONE' or leading 'P'
    $n = $n -replace '^PANTONE', ''
    $n = $n -replace '^P', ''
    # Strip trailing 'C' or 'U'
    $n = $n -replace '[CU]$', ''
    # Strip leading zeros
    $n = $n -replace '^0+', ''
    return $n
}

# ---------------------------------------------------------------------------
# Helper: run Python pypdf separation analysis
# ---------------------------------------------------------------------------
function Invoke-PypdfAnalysis {
    param([string] $PdfPath, [string[]] $ExpectedNorm)

    $pyCode = @"
import json, re, sys
from pathlib import Path

sys.path.insert(0, r"C:\gravure-automation\scripts")
from pypdf import PdfReader
from pypdf.generic import DictionaryObject, ArrayObject

pdf_path = sys.argv[1]
pdf = Path(pdf_path)
raw = pdf.read_bytes()
text = raw.decode("utf-8", "replace")

reader = PdfReader(str(pdf))
pages = len(reader.pages)

separations = {}
deviceNs = {}
color_spaces = []

def norm(name):
    return "".join(ch for ch in str(name).upper() if ch.isalnum())

def scan_dict(obj, path="root", depth=0, max_depth=10):
    if depth > max_depth:
        return
    if not isinstance(obj, DictionaryObject):
        return
    try:
        items = list(obj.items())
    except Exception:
        return
    for key, value in items:
        try:
            k = str(key)
        except Exception:
            continue
        # Check dictionary-based color space (/S key)
        if isinstance(value, DictionaryObject):
            try:
                s = value.get("/S")
                if s is not None:
                    s_str = str(s)
                    sep_name = value.get("/SeparationName")
                    cs_type = value.get("/ColorSpaceType")
                    entry = {
                        "path": f"{path}/{k}",
                        "S": s_str,
                        "ColorSpaceType": str(cs_type) if cs_type else "",
                        "SeparationName": str(sep_name) if sep_name else "",
                    }
                    if s_str == "/DeviceN":
                        names = value.get("/Names")
                        if names is not None:
                            try:
                                nobj = names.get_object() if hasattr(names, "get_object") else names
                                if isinstance(nobj, ArrayObject):
                                    entry["DeviceN_names"] = [str(n) for n in nobj]
                            except Exception:
                                pass
                    color_spaces.append(entry)
                    if s_str == "/Separation" and sep_name:
                        separations[str(sep_name)] = entry
                    if s_str == "/DeviceN":
                        base = k if k.startswith("/") else f"/{k}"
                        deviceNs[base] = entry.get("DeviceN_names", [])
            except Exception:
                pass

        # Check array-based color space: ['/Separation', '/Name', ...] or ['/DeviceN', names, ...]
        try:
            resolved = value.get_object() if hasattr(value, "get_object") else value
        except Exception:
            continue

        if isinstance(resolved, ArrayObject) and len(resolved) >= 2:
            try:
                first = resolved[0]
                if hasattr(first, "get_object"):
                    first = first.get_object()
                first_str = str(first)
            except Exception:
                first_str = ""
            if first_str in ("/Separation", "/DeviceN"):
                entry = {
                    "path": f"{path}/{k}",
                    "S": first_str,
                    "ColorSpaceType": "",
                    "SeparationName": "",
                }
                if first_str == "/Separation" and len(resolved) >= 2:
                    try:
                        sep_name = str(resolved[1])
                        entry["SeparationName"] = sep_name
                        separations[sep_name] = entry
                    except Exception:
                        pass
                if first_str == "/DeviceN" and len(resolved) >= 4:
                    try:
                        # ['/DeviceN', names_array, '/DeviceCMYK', tint_transform, {Colorants: {...}}]
                        names = resolved[1]
                        if hasattr(names, "get_object"):
                            names = names.get_object()
                        if isinstance(names, ArrayObject):
                            dn_names = [str(n) for n in names]
                            entry["DeviceN_names"] = dn_names
                            deviceNs[k] = dn_names
                    except Exception:
                        pass
                color_spaces.append(entry)

        # Recurse into resolved value
        if isinstance(resolved, DictionaryObject):
            scan_dict(resolved, f"{path}/{k}", depth + 1, max_depth)
        elif isinstance(resolved, ArrayObject):
            for i, item in enumerate(resolved):
                if hasattr(item, "get_object"):
                    try:
                        item = item.get_object()
                    except Exception:
                        pass
                if isinstance(item, DictionaryObject):
                    scan_dict(item, f"{path}/{k}[{i}]", depth + 1, max_depth)

try:
    root = reader.trailer["/Root"]
    if hasattr(root, "get_object"):
        root = root.get_object()
    scan_dict(root, "Root")
except Exception as e:
    pass

for pno, page in enumerate(reader.pages, 1):
    try:
        pg = page.get_object() if hasattr(page, "get_object") else page
        scan_dict(pg, f"Page{pno}")
    except Exception:
        pass

# XMP dates
xmp_dates = {}
for tag in ("xmp:CreateDate", "xmp:ModifyDate", "xmp:MetadataDate"):
    mm = re.search(tag + r"[^>]*>([^<]*)</", text)
    if mm:
        xmp_dates[tag] = mm.group(1)

# Root /Metadata XMP (the Forge prepress stamp)
root_xmp_dates = {}
try:
    root0 = reader.trailer["/Root"]
    if hasattr(root0, "get_object"):
        root0 = root0.get_object()
    meta = root0.get("/Metadata")
    if meta is not None:
        mobj = meta.get_object() if hasattr(meta, "get_object") else meta
        mdata = mobj.get_data().decode("utf-8", "replace") if hasattr(mobj, "get_data") else ""
        for tag in ("xmp:CreateDate", "xmp:ModifyDate", "xmp:MetadataDate"):
            mm = re.search(tag + r"[^>]*>([^<]*)</", mdata)
            if mm:
                root_xmp_dates[tag] = mm.group(1)
except Exception:
    pass

# /ForgePlate check
forgeplate = raw.count(b"/ForgePlate")

result = {
    "pages": pages,
    "separations": {k: v for k, v in separations.items()},
    "deviceN": deviceNs,
    "color_space_count": len(color_spaces),
    "forgeplate_count": forgeplate,
    "xmp_dates": xmp_dates,
    "root_xmp_dates": root_xmp_dates,
    "raw_size": len(raw),
}
print(json.dumps(result, ensure_ascii=True))
"@

    $pyTmp = Join-Path $env:TEMP "pitstop_pypdf_$([guid]::NewGuid().ToString('N')).py"
    Set-Content -LiteralPath $pyTmp -Value $pyCode -Encoding UTF8
    try {
        $py = & 'C:\Program Files\Python312\python.exe' $pyTmp $PdfPath 2>&1
        $exit = $LASTEXITCODE
        if ($exit -ne 0) {
            Write-Warning "pypdf analysis failed (exit $exit):"
            $py | Write-Warning
            return $null
        }
        $result = $py | ConvertFrom-Json
        return $result
    } finally {
        Remove-Item -LiteralPath $pyTmp -Force -ErrorAction SilentlyContinue
    }
}

# ---------------------------------------------------------------------------
# Helper: Acrobat COM validation
# ---------------------------------------------------------------------------
function Invoke-AcrobatValidate {
    param([string] $PdfPath)

    $acro = $null
    $pdDoc = $null

    try {
        $acro = New-Object -ComObject AcroExch.App -ErrorAction Stop
    } catch {
        # Return a PSCustomObject (not hashtable) so StrictMode property access works
        return [PSCustomObject]@{
            opened = $false
            error  = "Acrobat COM not available: $($_.Exception.Message)"
            pages  = $null
        }
    }

    try {
        $pdDoc = New-Object -ComObject AcroExch.PDDoc -ErrorAction Stop
        try {
            $opened = $pdDoc.Open($PdfPath)
            if ($opened) {
                $pages = $null
                try { $pages = $pdDoc.GetNumPages() } catch {}
                return [PSCustomObject]@{
                    opened = $true
                    error  = $null
                    pages  = $pages
                }
            } else {
                return [PSCustomObject]@{
                    opened = $false
                    error  = "Acrobat could not open the file"
                    pages  = $null
                }
            }
        } finally {
            if ($pdDoc) {
                try { $pdDoc.Close() } catch {}
                [System.Runtime.Interopservices.Marshal]::ReleaseComObject($pdDoc) | Out-Null
            }
        }
    } catch {
        return [PSCustomObject]@{
            opened = $false
            error  = $_.Exception.Message
            pages  = $null
        }
    } finally {
        if ($acro) {
            try { $acro.Exit() } catch {}
            [System.Runtime.Interopservices.Marshal]::ReleaseComObject($acro) | Out-Null
        }
    }
}

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
Write-Host "================================================" -ForegroundColor Cyan
Write-Host "  Forge + PitStop Separation Verification" -ForegroundColor Cyan
Write-Host "  Ohio GT Vision 3 · 120 µm stylus · Single page" -ForegroundColor Cyan
Write-Host "================================================" -ForegroundColor Cyan
Write-Host ""

$inputPath = (Resolve-Path -LiteralPath $InputPdf -ErrorAction Stop).Path
if (-not (Test-Path -LiteralPath $inputPath -PathType Leaf)) {
    Write-Error "Input PDF not found: $inputPath"
}

$expectedList = @($ExpectedInks -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ })
$expectedNorm = @($expectedList | ForEach-Object { Normalize-InkName $_ })

Write-Host "Input PDF : $inputPath"
Write-Host "Size      : $([math]::Round(((Get-Item $inputPath).Length / 1MB), 2)) MB"
Write-Host "Expected inks ($($expectedList.Count)): $($expectedList -join ', ')"
Write-Host ""

# --- 1. Acrobat COM validation -------------------------------------------
$acroResult = [PSCustomObject]@{ opened = $false; pages = $null; error = $null }
if (-not $NoAcrobat) {
    Write-Host "[1/3] Opening PDF in Adobe Acrobat (COM validation)..." -ForegroundColor Yellow
    $acroResult = Invoke-AcrobatValidate -PdfPath $inputPath | Select-Object -First 1
    if ($acroResult -and $acroResult.PSObject.Properties.Name -contains 'opened') {
        if ($acroResult.opened) {
            Write-Host "  Opened: YES  Pages: $($acroResult.pages)" -ForegroundColor Green
        } else {
            Write-Host "  Opened: NO  Error: $($acroResult.error)" -ForegroundColor Red
        }
    } else {
        Write-Host "  Opened: NO  Error: unexpected result from Acrobat validation" -ForegroundColor Red
        $acroResult = [PSCustomObject]@{ opened = $false; pages = $null; error = "unexpected result" }
    }
} else {
    Write-Host "[1/3] Skipping Acrobat COM validation (-NoAcrobat)" -ForegroundColor Gray
}

# --- 2. pypdf separation analysis ----------------------------------------
Write-Host "[2/3] Analysing colour spaces with pypdf..." -ForegroundColor Yellow
$analysis = Invoke-PypdfAnalysis -PdfPath $inputPath -ExpectedNorm $expectedNorm
if ($null -eq $analysis) {
    Write-Error "pypdf analysis failed - cannot continue."
}

$foundSeparations = @()
if ($analysis.separations -is [system.management.automation.pscustomobject] -or $analysis.separations -is [System.Collections.IDictionary]) {
    $foundSeparations = @($analysis.separations.PSObject.Properties | ForEach-Object { $_.Name })
}

$foundDeviceN = @()
if ($analysis.deviceN -is [system.management.automation.pscustomobject] -or $analysis.deviceN -is [System.Collections.IDictionary]) {
    foreach ($dn in $analysis.deviceN.PSObject.Properties) {
        $foundDeviceN += $dn.Value
    }
}
$allFoundNorm = @($foundSeparations + $foundDeviceN | ForEach-Object { Normalize-InkName $_ } | Select-Object -Unique)

Write-Host "  Pages: $($analysis.pages)"
Write-Host "  Separation inks found: $($foundSeparations.Count) -> $($foundSeparations -join ', ')"
Write-Host "  DeviceN groups found:  $(@($analysis.deviceN.PSObject.Properties).Count)"
if ($foundDeviceN.Count) {
    Write-Host "  DeviceN inks: $($foundDeviceN -join ', ')"
}
Write-Host "  /ForgePlate occurrences: $($analysis.forgeplate_count)"
Write-Host "  Colour-space objects:  $($analysis.color_space_count)"

# --- 3. Compare against expected -----------------------------------------
Write-Host "[3/3] Comparing against expected ink map..." -ForegroundColor Yellow

$missing = @()
$matched = @()
foreach ($exp in $expectedList) {
    $n = Normalize-InkName $exp
    if ($allFoundNorm -contains $n) {
        $matched += $exp
    } else {
        $missing += $exp
    }
}

Write-Host ""
Write-Host "=== EXPECTED vs FOUND ===" -ForegroundColor Cyan
foreach ($exp in $expectedList) {
    $n = Normalize-InkName $exp
    if ($allFoundNorm -contains $n) {
        Write-Host "  OK   : $exp" -ForegroundColor Green
    } else {
        Write-Host "  MISS : $exp" -ForegroundColor Red
    }
}
Write-Host ""

# Non-printing ink check (should be present if they were in source)
$nonPrinting = @('Kre', 'Dimensions and text')
Write-Host "=== NON-PRINTING INKS (should be preserved if in source) ===" -ForegroundColor Cyan
foreach ($np in $nonPrinting) {
    $present = ($foundSeparations + $foundDeviceN | Where-Object { $_ -like "*$np*" })
    if ($present.Count) {
        Write-Host "  PRESENT: $($present -join ', ')" -ForegroundColor Green
    } else {
        Write-Host "  NOT FOUND: $np" -ForegroundColor Gray
    }
}
Write-Host ""

# ForgePlate check
if ($analysis.forgeplate_count -eq 0) {
    Write-Host "PASS: No /ForgePlate in output" -ForegroundColor Green
} else {
    Write-Host "FAIL: /ForgePlate found ($($analysis.forgeplate_count) occurrences)" -ForegroundColor Red
}

# XMP date check (root /Metadata = Forge stamp; raw first hit may be embedded source XMP)
$rootXmpModify = $null
if ($analysis.root_xmp_dates -and ($analysis.root_xmp_dates.PSObject.Properties.Name -contains 'xmp:ModifyDate')) {
    $rootXmpModify = $analysis.root_xmp_dates.'xmp:ModifyDate'
}
if ($rootXmpModify) {
    Write-Host "XMP ModifyDate (root /Metadata, Forge stamp): $rootXmpModify"
}
if ($analysis.xmp_dates.PSObject.Properties.Name -contains 'xmp:ModifyDate') {
    Write-Host "XMP ModifyDate (first embedded packet): $($analysis.xmp_dates.'xmp:ModifyDate')"
}

# --- Overall result ------------------------------------------------------
$allOk = $true
if (-not $acroResult.opened -and -not $NoAcrobat) { $allOk = $false }
if ($missing.Count -gt 0) { $allOk = $false }
if ($analysis.forgeplate_count -gt 0) { $allOk = $false }

Write-Host ""
if ($allOk) {
    Write-Host "================================================" -ForegroundColor Green
    Write-Host "  VERIFICATION PASSED" -ForegroundColor Green
    Write-Host "================================================" -ForegroundColor Green
} else {
    Write-Host "================================================" -ForegroundColor Red
    Write-Host "  VERIFICATION FAILED" -ForegroundColor Red
    Write-Host "================================================" -ForegroundColor Red
}

# --- Write report ---------------------------------------------------------
$report = @{
    input_pdf     = $inputPath
    input_size    = (Get-Item $inputPath).Length
    analysed_on   = (Get-Date).ToString("yyyy-MM-ddTHH:mm:sszzz")
    acrobat       = $acroResult
    pypdf         = $analysis
    expected_inks = $expectedList
    matched_inks  = $matched
    missing_inks  = $missing
    forgeplate    = $analysis.forgeplate_count
    passed        = $allOk
    non_printing_found = @($foundSeparations + $foundDeviceN | Where-Object { $_ -like "*Kre*" -or $_ -like "*Dimensions*" })
}

if (-not $ReportPath) {
    $base = [System.IO.Path]::GetFileNameWithoutExtension($inputPath)
    $forgeReports = 'C:\Esko\bg_data_custom_v010\dat\Gravure\Forge\reports'
    if (Test-Path -LiteralPath $forgeReports -PathType Container) {
        $dir = $forgeReports
    } else {
        $dir = Join-Path $env:TEMP 'gravure-verify'
    }
    if (-not (Test-Path -LiteralPath $dir -PathType Container)) {
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
    }
    $ReportPath = Join-Path $dir "$base.separation-report.json"
}
$reportDir = Split-Path -Parent $ReportPath
if ($reportDir -and -not (Test-Path -LiteralPath $reportDir -PathType Container)) {
    New-Item -ItemType Directory -Path $reportDir -Force | Out-Null
}
$reportJson = $report | ConvertTo-Json -Depth 5
Set-Content -LiteralPath $ReportPath -Value $reportJson -Encoding UTF8
Write-Host ""
Write-Host "JSON report written: $ReportPath"

# Text summary
$txtPath = [System.IO.Path]::ChangeExtension($ReportPath, '.txt')
$lines = @()
$lines += "Forge + PitStop Separation Verification Report"
$lines += "================================================"
$lines += "Input PDF : $inputPath"
$lines += "Analysed  : $($report.analysed_on)"
$lines += "Passed    : $allOk"
$lines += ""
$lines += "Acrobat COM validation:"
$lines += "  Opened : $($acroResult.opened)"
$lines += "  Pages  : $($acroResult.pages)"
$lines += "  Error  : $($acroResult.error)"
$lines += ""
$lines += "Expected inks ($($expectedList.Count)):"
foreach ($exp in $expectedList) {
    $status = if ($matched -contains $exp) { "OK" } else { "MISSING" }
    $lines += "  $status : $exp"
}
$lines += ""
$lines += "Missing inks: $($missing -join ', ')"
$lines += "ForgePlate occurrences: $($analysis.forgeplate_count)"
if ($rootXmpModify) { $lines += "XMP ModifyDate (root /Metadata, Forge stamp): $rootXmpModify" }
$lines += "Non-printing inks found: $($report.non_printing_found -join ', ')"
$lines += ""
$lines += "PitStop GUI checks (read-only 'Check ...' lists only; see PITSTOP_GUI_RUNBOOK.md):"
$lines += "  Prepress > Check Ink Coverage (305%)"
$lines += "  Color    > Check for Rich Black (K 85%, TAC 280%)"
$lines += "  Pantone  > Check PANTONE Spot Colors against PANTONE+ Solid Coated v3 (CMYK)"
$lines += "  Prepress > Check for Complex Pages (over 5,000 Nodes)"
$lines += "  Bleed    > Check for 3mm Page Bleed - 75% Sensitivity"
$lines += "  Fonts    > Check for Live Type (Text Maybe Outlined)"
$lines += "NEVER run Ensure/Convert/Remap/Make/Generate/Rasterize/Set/Combine action lists on the live output - they edit the document."
Set-Content -LiteralPath $txtPath -Value ($lines -join "`r`n") -Encoding UTF8
Write-Host "Text report written: $txtPath"

# --- PitStop action list guidance ----------------------------------------
if ($ApplyPitStop) {
    Write-Host ""
    Write-Host "=== PITSTOP GUI CHECKS (manual, read-only) ===" -ForegroundColor Yellow
    Write-Host "PitStop Pro 26.11 has no scriptable COM on this machine. Run these"
    Write-Host "read-only 'Check ...' action lists in the GUI:"
    Write-Host "  Acrobat > Plugins > PitStop Pro > Action Lists; set 'Show results' = Always,"
    Write-Host "  search the list name, select it, click Run."
    Write-Host ""
    Write-Host "  1. Prepress > Check Ink Coverage (305%)"
    Write-Host "  2. Color    > Check for Rich Black (K 85%, TAC 280%)"
    Write-Host "  3. Pantone  > Check PANTONE Spot Colors against PANTONE+ Solid Coated v3 (CMYK)"
    Write-Host "  4. Prepress > Check for Complex Pages (over 5,000 Nodes)"
    Write-Host "  5. Bleed    > Check for 3mm Page Bleed - 75% Sensitivity"
    Write-Host "  6. Fonts    > Check for Live Type (Text Maybe Outlined)"
    Write-Host ""
    Write-Host "NEVER run Ensure/Convert/Remap/Make/Generate/Rasterize/Set/Combine" -ForegroundColor Red
    Write-Host "action lists on the live output: they edit the document. If the" -ForegroundColor Red
    Write-Host "'PieceInfo from TransferFunctions' dialog appears, click Cancel." -ForegroundColor Red
    Write-Host ""
    Write-Host "Verified PitStop 26.11 results on FP-2026-0003039 (2026-12-23):" -ForegroundColor Green
    Write-Host "  Ink Coverage (305%)   : no errors or warnings"
    Write-Host "  Rich Black            : no errors or warnings"
    Write-Host "  PANTONE Coated v3 CMYK: 4 warnings (alternate values differ from library - same class on artist reference)"
    Write-Host "  Complex Pages         : 1 warning (page has >= 5000 nodes - expected for full imposition)"
    Write-Host "  3mm Page Bleed        : 1 warning (not enough bleed; reference also errors 'Bleed box is not defined')"
    Write-Host "  Live Type             : 1 warning (no live type found - text is outlined)"
    Write-Host ""
    Write-Host "Step-by-step with screenshots: PITSTOP_GUI_RUNBOOK.md"
    Write-Host "Action-list location:"
    Write-Host "  C:\Program Files\Adobe\Acrobat DC\Acrobat\plug_ins\Enfocus\PitStop Pro Resources\Action Lists\"
}

exit 0
