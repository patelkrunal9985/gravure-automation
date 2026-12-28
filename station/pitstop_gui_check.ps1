#requires -Version 5.1
<#
Read-only PitStop Pro preflight through the Action Lists GUI.
Runs only "Check ..." action lists, answers the Application PieceInfo dialog
with OK (never saves), and writes JSON and text reports with real error and
warning counts. Reports are text only and have no Enfocus logo. A report goes
next to the PDF when the PDF is local; for a NAS job folder it goes to the
Forge reports folder (or local temp).
The Action Lists panel is opened automatically when Acrobat is running (or
started by this script) and "Show results" is set to "Always" when needed.
With -SeparateChannels, the script runs PitStop's "Separate Channels - Preserve
Spots" action on a temp copy (one page per colour separation) and saves it as
<name>.separations.pdf. Non-printing colour pages (Kre*, Dimensions and text,
None, All) are removed from the saved copy. The input PDF is never saved or changed.
Use -SkipChecks with -SeparateChannels to run only the separation action.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string] $InputPdf,
    [string[]] $Checks = @(
        'Prepress|Check Ink Coverage (305%)',
        'Color|Check for Rich Black (K 85%, TAC 280%)',
        'Pantone|Check PANTONE Spot Colors against PANTONE+ Solid Coated v3 (CMYK)',
        'Prepress|Check for Complex Pages (over 5,000 Nodes)',
        'Bleed|Check for 3mm Page Bleed - 75% Sensitivity',
        'Fonts|Check for Live Type (Text Maybe Outlined)'
    ),
    [string] $ReportPath,
    [int] $TimeoutSeconds = 180,
    [int] $SeparationTimeoutSeconds = 7200,
    [switch] $KeepOpen,
    [switch] $SeparateChannels,
    [switch] $SkipChecks,
    [string] $SeparatedPdfPath,
    [string] $AcrobatPath = 'C:\Program Files\Adobe\Acrobat DC\Acrobat\Acrobat.exe',
    [string] $PythonPath = 'C:\Program Files\Python312\python.exe'
)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
Add-Type @"
using System;
using System.Text;
using System.Collections.Generic;
using System.Runtime.InteropServices;
public class ForgePitStopNative {
    public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
    public class WinInfo {
        public long Hwnd;
        public string Title;
        public string Class;
        public bool Visible;
        public bool Enabled;
    }
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int X, int Y);
    [DllImport("user32.dll")] public static extern void mouse_event(uint flags, uint dx, uint dy, uint data, UIntPtr extra);
    [DllImport("user32.dll", SetLastError = true)] public static extern IntPtr OpenInputDesktop(uint flags, bool inherit, uint access);
    [DllImport("user32.dll", SetLastError = true)] public static extern bool CloseDesktop(IntPtr handle);
    [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr hWnd, uint Msg, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowText(IntPtr hWnd, StringBuilder lpString, int nMaxCount);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetClassName(IntPtr hWnd, StringBuilder lpClassName, int nMaxCount);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool IsWindowEnabled(IntPtr hWnd);
    [DllImport("user32.dll", SetLastError = true)] public static extern IntPtr SendMessageTimeout(IntPtr hWnd, uint Msg, IntPtr wParam, IntPtr lParam, uint fuFlags, uint uTimeout, out IntPtr lpdwResult);
    public static List<WinInfo> WindowsForPid(uint target) {
        var list = new List<WinInfo>();
        EnumWindows((h, l) => {
            uint pid; GetWindowThreadProcessId(h, out pid);
            if (pid == target) {
                var t = new StringBuilder(512); GetWindowText(h, t, 512);
                var c = new StringBuilder(256); GetClassName(h, c, 256);
                list.Add(new WinInfo {
                    Hwnd = h.ToInt64(), Title = t.ToString(), Class = c.ToString(),
                    Visible = IsWindowVisible(h), Enabled = IsWindowEnabled(h)
                });
            }
            return true;
        }, IntPtr.Zero);
        return list;
    }
    public static bool IsResponsive(IntPtr hWnd, uint timeoutMs) {
        IntPtr result;
        return SendMessageTimeout(hWnd, 0, IntPtr.Zero, IntPtr.Zero, 2, timeoutMs, out result) != IntPtr.Zero;
    }
}
"@
Add-Type @"
using System;
using System.Reflection;
public class ForgePitStopJs {
    public static object Get(object target, string name) {
        return target.GetType().InvokeMember(name, BindingFlags.GetProperty, null, target, null);
    }
    public static object Call(object target, string name, params object[] args) {
        return target.GetType().InvokeMember(name, BindingFlags.InvokeMethod, null, target, args);
    }
}
"@

$AE = [System.Windows.Automation.AutomationElement]
$TS = [System.Windows.Automation.TreeScope]
$CT = [System.Windows.Automation.ControlType]
$SIP = [System.Windows.Automation.SelectionItemPattern]
$INV = [System.Windows.Automation.InvokePattern]
$VP = [System.Windows.Automation.ValuePattern]
$ForgeReports = 'C:\Esko\bg_data_custom_v010\dat\Gravure\Forge\reports'
$SeparateAction = 'Separate Channels - Preserve Spots'
$CleanSeparationPy = @'
import json, sys
from pypdf import PdfReader, PdfWriter

src, dst = sys.argv[1], sys.argv[2]
NONPRINT_KEYS = {"none", "all", "dimensionsandtext"}


def norm(value):
    return "".join(ch for ch in str(value).lower() if ch.isalnum())


def is_nonprinting(name):
    key = norm(name)
    return key == "" or key in NONPRINT_KEYS or key.startswith("kre")


def page_inks(page):
    names = []
    res = page.get("/Resources", {})
    if hasattr(res, "get_object"):
        res = res.get_object()
    xo = res.get("/XObject", {})
    if hasattr(xo, "get_object"):
        xo = xo.get_object()
    try:
        items = list(xo.items())
    except Exception:
        return names
    for _, ref in items:
        try:
            obj = ref.get_object()
        except Exception:
            continue
        if obj.get("/Subtype") != "/Image":
            continue
        cs = obj.get("/ColorSpace")
        if hasattr(cs, "get_object"):
            cs = cs.get_object()
        if not isinstance(cs, list) or not cs:
            continue
        kind = cs[0]
        if hasattr(kind, "get_object"):
            kind = kind.get_object()
        if str(kind) == "/Separation" and len(cs) >= 2:
            names.append(str(cs[1]).lstrip("/"))
        elif str(kind) == "/DeviceN" and len(cs) >= 2:
            arr = cs[1]
            if hasattr(arr, "get_object"):
                arr = arr.get_object()
            for n in arr:
                names.append(str(n).lstrip("/"))
    return names


reader = PdfReader(src)
keep = []
removed = []
for i, page in enumerate(reader.pages):
    if i == 0:
        keep.append(i)
        continue
    inks = page_inks(page)
    if inks and all(is_nonprinting(n) for n in inks):
        removed.extend(inks)
    else:
        keep.append(i)
writer = PdfWriter()
for i in keep:
    writer.add_page(reader.pages[i])
with open(dst, "wb") as handle:
    writer.write(handle)
print(json.dumps({"pages_in": len(reader.pages), "pages_out": len(keep), "removed": removed}))
'@

function Fail([string] $Message, [int] $Code) {
    [Console]::Error.WriteLine($Message)
    exit $Code
}

function To-IntPtr($Value) {
    if ($null -eq $Value) { return [IntPtr]::Zero }
    try { return [IntPtr]$Value } catch { return [IntPtr]::Zero }
}

# Accept read-only check lists only.
$plan = @()
if (-not $SkipChecks) {
    foreach ($entry in $Checks) {
        $parts = $entry -split '\|', 2
        $name = $parts[0].Trim()
        $category = ''
        if ($parts.Count -eq 2) { $category = $parts[0].Trim(); $name = $parts[1].Trim() }
        if (-not $name.StartsWith('Check ')) { Fail "Refused: '$name' is not a read-only 'Check ...' action list." 2 }
        $plan += [PSCustomObject]@{ Category = $category; Name = $name }
    }
}

function Find-All($Root, $Scope, $Cond) {
    for ($i = 0; $i -lt 3; $i++) {
        try { return @($Root.FindAll($Scope, $Cond)) } catch { Start-Sleep -Milliseconds 500 }
    }
    return @()
}

function Get-Windows($ProcessId) {
    $cond = New-Object System.Windows.Automation.AndCondition(
        (New-Object System.Windows.Automation.PropertyCondition($AE::ProcessIdProperty, $ProcessId)),
        (New-Object System.Windows.Automation.PropertyCondition($AE::ControlTypeProperty, $CT::Window)))
    Find-All $AE::RootElement $TS::Children $cond
}

function Find-Window($ProcessId, $NameLike) {
    foreach ($w in (Get-Windows $ProcessId)) {
        try { if ($w.Current.Name -like $NameLike) { return $w } } catch { }
    }
    return $null
}

function Get-Elements($Root, $Type) {
    Find-All $Root $TS::Descendants (New-Object System.Windows.Automation.PropertyCondition($AE::ControlTypeProperty, $Type))
}

function Get-NativeWindows([int] $ProcessId) {
    return @([ForgePitStopNative]::WindowsForPid([uint32]$ProcessId))
}

function Find-NativeWindow([int] $ProcessId, [string] $TitleLike) {
    foreach ($w in (Get-NativeWindows $ProcessId)) {
        if ($w.Visible -and $w.Title -like $TitleLike) { return $w }
    }
    return $null
}

function Test-WindowResponsive($Window, [uint32] $TimeoutMs = 1000) {
    try {
        $hwnd = To-IntPtr($Window.Hwnd)
        return [ForgePitStopNative]::IsResponsive($hwnd, $TimeoutMs)
    } catch { return $false }
}

function Get-Dialogs($ProcessId) {
    $out = @()
    foreach ($w in (Get-NativeWindows $ProcessId)) {
        if (-not $w.Visible -or -not $w.Enabled) { continue }
        $t = $w.Title
        if ([string]::IsNullOrWhiteSpace($t) -or $t -in @('Action Lists', 'Enfocus Navigator') -or $t -like '*Acrobat*') { continue }
        $out += $w
    }
    return $out
}

function Get-AcrobatProcess {
    $procs = @(Get-Process -Name Acrobat -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 })
    if ($procs.Count -eq 0) { return $null }
    return ($procs | Sort-Object StartTime | Select-Object -First 1)
}

function Ensure-Acrobat {
    $p = Get-AcrobatProcess
    if ($p) { return $p }
    if (-not (Test-Path -LiteralPath $AcrobatPath -PathType Leaf)) {
        Fail "Adobe Acrobat is not installed at $AcrobatPath" 3
    }
    Start-Process -FilePath $AcrobatPath | Out-Null
    $deadline = (Get-Date).AddSeconds(90)
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Milliseconds 700
        $p = Get-AcrobatProcess
        if ($p) { return $p }
    }
    Fail 'Adobe Acrobat did not start within 90 s.' 3
}

function Open-ActionListsPanel([int] $PidAcro, $AvDoc) {
    $panel = Find-Window $PidAcro 'Action Lists'
    if ($panel) { return $panel }
    $doc = $AvDoc
    if (-not $doc) {
        $app = New-Object -ComObject AcroExch.App
        $doc = $app.GetActiveDoc()
    }
    if (-not $doc) { return $null }
    $pd = $null; $jso = $null; $jsapp = $null
    try {
        $pd = $doc.GetPDDoc()
        $jso = $pd.GetJSObject()
        $jsapp = [ForgePitStopJs]::Get($jso, 'app')
        [void][ForgePitStopJs]::Call($jsapp, 'execMenuItem', 'FICL:PitStop_PitStop_MenuItem_ActionListPanel')
    } catch {
        Write-Warning "Could not open the Action Lists panel through Acrobat: $($_.Exception.Message)"
    } finally {
        foreach ($obj in @($jsapp, $jso, $pd)) {
            if ($obj) { try { [void][System.Runtime.Interopservices.Marshal]::ReleaseComObject($obj) } catch { } }
        }
    }
    $deadline = (Get-Date).AddSeconds(20)
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Milliseconds 500
        $panel = Find-Window $PidAcro 'Action Lists'
        if ($panel) { return $panel }
    }
    return $null
}

function Set-ShowResultsAlways($Panel) {
    foreach ($cb in (Get-Elements $Panel $CT::ComboBox)) {
        try {
            $v = $cb.GetCurrentPattern($VP::Pattern).Current.Value
            if ($v -notin @('Never', 'On error', 'Always')) { continue }
            if ($v -eq 'Always') { return $true }
            try { $cb.GetCurrentPattern($VP::Pattern).SetValue('Always') } catch { }
            Start-Sleep -Milliseconds 500
            try {
                $v2 = $cb.GetCurrentPattern($VP::Pattern).Current.Value
                if ($v2 -eq 'Always') { return $true }
            } catch { }
            try {
                $ec = $cb.GetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern)
                $ec.Expand()
                Start-Sleep -Milliseconds 400
                $items = $cb.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
                foreach ($it in $items) {
                    try {
                        if ($it.Current.Name -eq 'Always') {
                            $it.GetCurrentPattern($SIP::Pattern).Select()
                            break
                        }
                    } catch { }
                }
                $ec.Collapse()
            } catch { }
            Start-Sleep -Milliseconds 500
            try {
                $v3 = $cb.GetCurrentPattern($VP::Pattern).Current.Value
                if ($v3 -eq 'Always') { return $true }
            } catch { }
            return $false
        } catch { }
    }
    return $false
}

function Send-DialogKey($Hwnd, [int] $Vk) {
    $h = To-IntPtr($Hwnd)
    [void][ForgePitStopNative]::PostMessage($h, 0x0100, [IntPtr]$Vk, [IntPtr]0x001C0001)
    Start-Sleep -Milliseconds 120
    [void][ForgePitStopNative]::PostMessage($h, 0x0101, [IntPtr]$Vk, [IntPtr]0xC01C0001)
    Start-Sleep -Milliseconds 300
}

function Push-Button($Root, $Name) {
    foreach ($b in (Get-Elements $Root $CT::Button)) {
        try {
            if ($b.Current.Name -eq $Name) { $b.GetCurrentPattern($INV::Pattern).Invoke(); return $true }
        } catch { }
    }
    # Qt dialogs may not expose buttons in UIA when no desktop is active.
    try {
        $h = To-IntPtr($Root.Current.NativeWindowHandle)
        if ($Name -eq 'OK') { Send-DialogKey $h 0x0D; return $true }
        if ($Name -eq 'Cancel') { Send-DialogKey $h 0x1B; return $true }
    } catch { }
    return $false
}

function Cancel-Dialog($Dialog) {
    if (-not (Push-Button $Dialog 'Cancel')) {
        try {
            $dh = To-IntPtr($Dialog.Current.NativeWindowHandle)
            [void][ForgePitStopNative]::SetForegroundWindow($dh)
            [System.Windows.Forms.SendKeys]::SendWait('{ESC}')
        } catch { }
    }
    Start-Sleep -Milliseconds 500
}

function Send-Click($X, $Y) {
    [void][ForgePitStopNative]::SetCursorPos($X, $Y)
    Start-Sleep -Milliseconds 120
    [ForgePitStopNative]::mouse_event(0x0002, 0, 0, 0, [UIntPtr]::Zero)
    Start-Sleep -Milliseconds 80
    [ForgePitStopNative]::mouse_event(0x0004, 0, 0, 0, [UIntPtr]::Zero)
}

function Activate-Window($Hwnd) {
    $h = To-IntPtr($Hwnd)
    [void][ForgePitStopNative]::ShowWindow($h, 5)
    [void][ForgePitStopNative]::SetForegroundWindow($h)
    Start-Sleep -Milliseconds 400
}

function Test-InputDesktop {
    $h = [ForgePitStopNative]::OpenInputDesktop(0, $false, 1)
    if ($h -eq [IntPtr]::Zero) { return $false }
    [void][ForgePitStopNative]::CloseDesktop($h)
    return $true
}

function Set-PanelSearch($Panel, $Text) {
    foreach ($e in (Get-Elements $Panel $CT::Edit)) {
        try {
            if (-not $e.Current.IsEnabled) { continue }
            $e.GetCurrentPattern($VP::Pattern).SetValue($Text)
            Start-Sleep -Milliseconds 700
            return $true
        } catch { }
    }
    return $false
}

function Find-RunButton($Panel) {
    $best = $null
    $bestBottom = -1
    foreach ($b in (Get-Elements $Panel $CT::Button)) {
        try {
            $r = $b.Current.BoundingRectangle
            if ($r.IsEmpty -or $r.Width -lt 30 -or $r.Height -lt 30) { continue }
            if (($r.Y + $r.Height) -gt $bestBottom) { $bestBottom = $r.Y + $r.Height; $best = $b }
        } catch { }
    }
    return $best
}

function Test-Selection($Panel, $Name) {
    $selected = @()
    foreach ($t in (Get-Elements $Panel $CT::TreeItem)) {
        try {
            if ($t.GetCurrentPropertyValue($SIP::IsSelectedProperty) -eq $true -and $t.Current.Name) { $selected += $t.Current.Name }
        } catch { }
    }
    if ($selected.Count -ne 1 -or $selected[0] -ne $Name) { return $false }
    $runButton = Find-RunButton $Panel
    try { return ($runButton -and $runButton.Current.IsEnabled) } catch { return $false }
}

function Select-CheckRow($Panel, $Name) {
    # Qt can select the wrong row through UIA. A mouse click selects correctly
    # only when the panel is active. Try verified clicks only.
    $candidates = @()
    for ($try = 0; $try -lt 30; $try++) {
        $candidates = @(Get-Elements $Panel $CT::TreeItem | Where-Object { try { $_.Current.Name -eq $Name } catch { $false } })
        if ($candidates.Count -gt 0) { break }
        Start-Sleep -Milliseconds 250
    }
    if ($candidates.Count -eq 0) { return $false }
    if (Test-InputDesktop) {
        Activate-Window (To-IntPtr($Panel.Current.NativeWindowHandle))
        foreach ($item in $candidates) {
            try {
                $r = $item.Current.BoundingRectangle
                if ($r.IsEmpty -or $r.Width -le 0) { continue }
                for ($click = 0; $click -lt 2; $click++) {
                    Send-Click ([int]($r.X + $r.Width / 2)) ([int]($r.Y + $r.Height / 2))
                    Start-Sleep -Milliseconds 400
                    if (Test-Selection $Panel $Name) { return $true }
                    Start-Sleep -Milliseconds 650
                }
            } catch { }
        }
    }
    # Without an active desktop, or when clicks miss, Qt UIA may select a
    # different row. Try every row and accept only a verified selection.
    foreach ($item in @(Get-Elements $Panel $CT::TreeItem)) {
        try {
            $item.GetCurrentPattern($SIP::Pattern).Select()
            Start-Sleep -Milliseconds 350
            if (Test-Selection $Panel $Name) { return $true }
        } catch { }
    }
    return $false
}

function Close-Navigator($ProcessId) {
    $nav = Find-Window $ProcessId 'Enfocus Navigator'
    if ($nav) { [void](Push-Button $nav 'Close'); Start-Sleep -Milliseconds 300 }
}

function Get-IconKind($Rect) {
    # Red X = error, yellow triangle = warning.
    $w = [int]$Rect.Width; $h = [int]$Rect.Height
    if ($w -le 0 -or $h -le 0) { return 'unknown' }
    $bmp = New-Object System.Drawing.Bitmap $w, $h
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.CopyFromScreen([int]$Rect.X, [int]$Rect.Y, 0, 0, (New-Object System.Drawing.Size $w, $h))
    $g.Dispose()
    $red = 0; $yellow = 0
    for ($i = 0; $i -lt $w; $i++) {
        for ($j = 0; $j -lt $h; $j++) {
            $c = $bmp.GetPixel($i, $j)
            if ($c.R -gt 120 -and $c.G -lt 110 -and $c.B -lt 110) { $red++ }
            elseif ($c.R -gt 180 -and $c.G -gt 130 -and $c.B -lt 130) { $yellow++ }
        }
    }
    $bmp.Dispose()
    if ($red -ge 10) { return 'error' }
    if ($yellow -ge 10) { return 'warning' }
    return 'unknown'
}

function Format-Counts($Errors, $Warnings) {
    $parts = @()
    if ($Errors -gt 0) { $parts += ("{0} error{1}" -f $Errors, $(if ($Errors -eq 1) { '' } else { 's' })) }
    if ($Warnings -gt 0) { $parts += ("{0} warning{1}" -f $Warnings, $(if ($Warnings -eq 1) { '' } else { 's' })) }
    if ($parts.Count -eq 0) { return 'No errors or warnings' }
    return ($parts -join ', ')
}

function Read-NavigatorResult($Navigator) {
    $texts = @()
    foreach ($t in (Get-Elements $Navigator $CT::Text)) {
        try { if ($t.Current.Name) { $texts += $t } } catch { }
    }
    $details = @()
    foreach ($ti in (Get-Elements $Navigator $CT::TreeItem)) {
        try {
            $r = $ti.Current.BoundingRectangle
            if ($ti.Current.Name -and $r.Width -gt 100) { $details += $ti.Current.Name }
        } catch { }
    }
    if (@($texts | ForEach-Object { $_.Current.Name }) -contains 'No errors or warnings') {
        return [PSCustomObject]@{ Errors = 0; Warnings = 0; Result = 'No errors or warnings'; Details = $details }
    }
    $errors = 0; $warnings = 0
    $buttons = @(Get-Elements $Navigator $CT::Button)
    foreach ($t in $texts) {
        $nm = $t.Current.Name
        if ($nm -notmatch '^\d+$') { continue }
        $r = $t.Current.BoundingRectangle
        foreach ($b in $buttons) {
            try {
                $br = $b.Current.BoundingRectangle
                if ($br.Width -lt 10 -or $br.Width -gt 30 -or $br.Height -lt 10 -or $br.Height -gt 30) { continue }
                $gap = $br.X - ($r.X + $r.Width)
                if ([math]::Abs($br.Y - $r.Y) -gt 6 -or $gap -lt -2 -or $gap -gt 16) { continue }
                $kind = Get-IconKind $br
                if ($kind -eq 'error') { $errors += [int]$nm }
                elseif ($kind -eq 'warning') { $warnings += [int]$nm }
                break
            } catch { }
        }
    }
    return [PSCustomObject]@{ Errors = $errors; Warnings = $warnings; Result = (Format-Counts $errors $warnings); Details = $details }
}

function Test-NasJobFolder([string] $Path) {
    $full = [System.IO.Path]::GetFullPath($Path)
    if ($full.StartsWith('\\')) { return $true }
    foreach ($part in $full.Split([char[]]@('\', '/'), [System.StringSplitOptions]::RemoveEmptyEntries)) {
        if ($part -in @('Kreativ Files', 'Artpro Approved', 'Customer Files', 'JPG', 'XML')) { return $true }
    }
    try {
        $root = [System.IO.Path]::GetPathRoot($full)
        if ($root -match '^[A-Za-z]:') {
            $drive = New-Object System.IO.DriveInfo($root.Substring(0, 1))
            if ($drive.DriveType -eq [System.IO.DriveType]::Network) { return $true }
        }
    } catch { return $true }
    return $false
}

function Get-OutputDir([string] $PdfPath) {
    if (-not (Test-NasJobFolder $PdfPath)) { return (Split-Path -Parent $PdfPath) }
    if (Test-Path -LiteralPath $ForgeReports -PathType Container) { return $ForgeReports }
    $tmp = Join-Path $env:TEMP 'gravure-verify'
    if (-not (Test-Path -LiteralPath $tmp -PathType Container)) { New-Item -ItemType Directory -Path $tmp -Force | Out-Null }
    return $tmp
}

function Invoke-ActionList($Panel, $PidAcro, $Name, [int] $WaitSeconds = $TimeoutSeconds) {
    $result = @{ Status = 'GUI ERROR'; Message = ''; PieceInfoOk = $false; Navigator = $null }
    $dlgs = @(Get-Dialogs $PidAcro)
    if ($dlgs.Count -gt 0) {
        $t = $dlgs[0].Title
        Send-DialogKey (To-IntPtr($dlgs[0].Hwnd)) 0x1B
        $result.Status = 'DIALOG'; $result.Message = "Unexpected dialog '$t' before the run. Cancelled, run stopped."
        return $result
    }
    if (-not (Set-PanelSearch $Panel $Name)) { $result.Message = 'The Action Lists search box was not found.'; return $result }
    if (-not (Select-CheckRow $Panel $Name)) {
        $result.Status = 'NOT SELECTED'; $result.Message = "The row '$Name' could not be highlighted. Nothing was run."
        return $result
    }
    $runButton = Find-RunButton $Panel
    if (-not $runButton) { $result.Message = 'The Run button was not found. Nothing was run.'; return $result }

    Close-Navigator $PidAcro
    $rr = $runButton.Current.BoundingRectangle
    $runJob = $null
    $invoked = $false
    # UIA Invoke works in both an active and a disconnected session; a mouse
    # click can silently miss when the desktop is not really interactive.
    try {
        $runButton.GetCurrentPattern($INV::Pattern).Invoke()
        $invoked = $true
    } catch { }
    if (-not $invoked) {
        if (Test-InputDesktop) {
            Activate-Window (To-IntPtr($Panel.Current.NativeWindowHandle))
            Send-Click ([int]($rr.X + $rr.Width / 2)) ([int]($rr.Y + $rr.Height / 2))
        } else {
            # No active desktop: invoke the Run button through UIA in a helper job
            # so this loop can still answer dialogs.
            $runJob = Start-Job -ScriptBlock {
                param([long]$PanelHwnd, [double]$X, [double]$Y)
                Add-Type -AssemblyName UIAutomationClient
                Add-Type -AssemblyName UIAutomationTypes
                $AE = [System.Windows.Automation.AutomationElement]
                $CT = [System.Windows.Automation.ControlType]
                $panel = $AE::FromHandle([IntPtr]$PanelHwnd)
                $cond = New-Object System.Windows.Automation.PropertyCondition($AE::ControlTypeProperty, $CT::Button)
                foreach ($b in @($panel.FindAll([System.Windows.Automation.TreeScope]::Descendants, $cond))) {
                    try {
                        $r = $b.Current.BoundingRectangle
                        if ([math]::Abs($r.X - $X) -lt 2 -and [math]::Abs($r.Y - $Y) -lt 2) {
                            $b.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
                            break
                        }
                    } catch { }
                }
            } -ArgumentList ([long]$Panel.Current.NativeWindowHandle), ([double]$rr.X), ([double]$rr.Y)
        }
    }
    Start-Sleep -Milliseconds 800

    $deadline = (Get-Date).AddSeconds($WaitSeconds)
    $done = $false; $stopDialog = $null; $navigator = $null; $navWin = $null
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Milliseconds 700
        $dlgs = @(Get-Dialogs $PidAcro)
        if ($dlgs.Count -gt 0) {
            $dlg = $dlgs[0]
            $title = $dlg.Title
            if ($title -like '*PieceInfo*') {
                Send-DialogKey (To-IntPtr($dlg.Hwnd)) 0x0D
                $result.PieceInfoOk = $true
                Start-Sleep -Milliseconds 400
                continue
            }
            Send-DialogKey (To-IntPtr($dlg.Hwnd)) 0x1B
            $stopDialog = $title
            break
        }
        if (-not $navWin) { $navWin = Find-NativeWindow $PidAcro 'Enfocus Navigator' }
        if (-not $navWin) { continue }
        # Do not call UIA while Acrobat is busy: it blocks and would miss a
        # dialog that appears during the run.
        if (-not (Test-WindowResponsive $navWin 800)) { continue }
        if (-not $navigator) {
            try {
                $nh = To-IntPtr($navWin.Hwnd)
                $navigator = $AE::FromHandle($nh)
            } catch { $navigator = $null }
        }
        if (-not $navigator) { continue }
        $texts = @()
        foreach ($t in (Get-Elements $navigator $CT::Text)) {
            try { if ($t.Current.Name) { $texts += $t.Current.Name } } catch { }
        }
        if ($texts -contains "Processed with '$Name'") { $done = $true; break }
    }
    if ($runJob) { Remove-Job -Job $runJob -Force -ErrorAction SilentlyContinue }
    if ($stopDialog) {
        $result.Status = 'DIALOG'; $result.Message = "Unexpected dialog '$stopDialog'. Cancelled, run stopped."
        return $result
    }
    if (-not $done) { $result.Status = 'TIMEOUT'; $result.Message = "No result within $WaitSeconds s."; return $result }
    $result.Status = 'OK'; $result.Navigator = $navigator
    return $result
}

function Remove-NonPrintingSeparationPages($PdfPath) {
    $py = $PythonPath
    if (-not $py -or -not (Test-Path -LiteralPath $py)) { $py = 'python' }
    $id = [guid]::NewGuid().ToString('N').Substring(0, 8)
    $pyTmp = Join-Path $env:TEMP "pitstop-sep-clean-$id.py"
    $cleanTmp = Join-Path $env:TEMP "pitstop-sep-clean-$id.pdf"
    try {
        Set-Content -LiteralPath $pyTmp -Value $CleanSeparationPy -Encoding UTF8
        $out = & $py $pyTmp $PdfPath $cleanTmp 2>&1
        if ($LASTEXITCODE -ne 0) { throw "The non-printing page filter failed: $($out -join ' ')" }
        $line = @($out | ForEach-Object { "$_" } | Where-Object { $_ -match '^\s*\{' }) | Select-Object -Last 1
        if (-not $line) { throw 'The non-printing page filter gave no result.' }
        $info = $line | ConvertFrom-Json
        $removed = @($info.removed)
        if ([int]$info.pages_out -ne ([int]$info.pages_in - $removed.Count)) { throw 'The non-printing page filter result does not add up.' }
        if ($removed.Count -eq 0) {
            return [PSCustomObject]@{ path = $PdfPath; pages = [int]$info.pages_in; removed = @() }
        }
        Move-Item -LiteralPath $cleanTmp -Destination $PdfPath -Force
        return [PSCustomObject]@{ path = $PdfPath; pages = [int]$info.pages_out; removed = $removed }
    } finally {
        if (Test-Path -LiteralPath $pyTmp) { Remove-Item -LiteralPath $pyTmp -Force -ErrorAction SilentlyContinue }
        if (Test-Path -LiteralPath $cleanTmp) { Remove-Item -LiteralPath $cleanTmp -Force -ErrorAction SilentlyContinue }
    }
}

function Invoke-SeparateChannels($Panel, $PidAcro, $SourcePath, $SourceHash, $OutputPath) {
    $sep = [ordered]@{ action = $SeparateAction; output_pdf = $OutputPath; saved = $false; sha256_output = $null; removed_nonprinting = @(); result = '' }
    $workCopy = Join-Path $env:TEMP ('pitstop-sep-' + [guid]::NewGuid().ToString('N').Substring(0, 8) + '.pdf')
    $savedCopy = $null
    $sepDoc = $null
    try {
        Copy-Item -LiteralPath $SourcePath -Destination $workCopy
        $sepProbe = [System.IO.Path]::GetFileNameWithoutExtension($workCopy)
        $sepDoc = New-Object -ComObject AcroExch.AVDoc
        if (-not $sepDoc.Open($workCopy, '')) { throw 'Acrobat could not open the working copy.' }
        [void]$sepDoc.BringToFront()
        $sepWin = $null
        $deadline = (Get-Date).AddSeconds(60)
        while ((Get-Date) -lt $deadline -and -not $sepWin) {
            Start-Sleep -Milliseconds 700
            $sepWin = Find-Window $PidAcro "*$sepProbe*"
        }
        if (-not $sepWin) { throw 'Acrobat did not show the working copy within 60 s.' }
        $sh = To-IntPtr($sepWin.Current.NativeWindowHandle)
        [void][ForgePitStopNative]::SetForegroundWindow($sh)
        Start-Sleep -Milliseconds 800
        if ($sepWin.Current.Name -notlike "*$sepProbe*") { throw 'The active Acrobat window is not the working copy.' }

        $run = Invoke-ActionList $Panel $PidAcro $SeparateAction $SeparationTimeoutSeconds
        if ($run.Status -ne 'OK') { throw $run.Message }
        $pd = $sepDoc.GetPDDoc()
        $savedCopy = Join-Path $env:TEMP ('pitstop-sep-out-' + [guid]::NewGuid().ToString('N').Substring(0, 8) + '.pdf')
        $copyDoc = New-Object -ComObject AcroExch.PDDoc
        $saved = $false
        try {
            if (-not $copyDoc.Create()) { throw 'Acrobat could not create the output document.' }
            $pageCount = $pd.GetNumPages()
            if (-not $copyDoc.InsertPages(-1, $pd, 0, $pageCount, 0)) { throw 'Acrobat could not copy the separated pages.' }
            $saved = $copyDoc.Save(1, $savedCopy)
        } finally {
            try { [void]$copyDoc.Close() } catch { }
            try { [void][System.Runtime.Interopservices.Marshal]::ReleaseComObject($copyDoc) } catch { }
            try { [void][System.Runtime.Interopservices.Marshal]::ReleaseComObject($pd) } catch { }
        }
        if (-not $saved) { throw 'Acrobat could not save the separated copy.' }
        $sepDoc.Close($true) | Out-Null
        [void][System.Runtime.Interopservices.Marshal]::ReleaseComObject($sepDoc)
        $sepDoc = $null
        Start-Sleep -Milliseconds 500

        $filter = Remove-NonPrintingSeparationPages $savedCopy
        $removed = @($filter.removed)
        $keptPages = [int]$filter.pages
        $keptSeparations = $keptPages - 1
        $removedNote = ''
        if ($removed.Count -gt 0) { $removedNote = " Removed $($removed.Count) non-printing colour pages: $($removed -join ', ')." }
        $outHash = (Get-FileHash -LiteralPath $savedCopy -Algorithm SHA256).Hash
        if ($outHash -eq $SourceHash) { throw 'The separated copy did not change; the action did not run.' }
        $outDir = Split-Path -Parent $OutputPath
        if ($outDir -and -not (Test-Path -LiteralPath $outDir -PathType Container)) { New-Item -ItemType Directory -Path $outDir -Force | Out-Null }
        Move-Item -LiteralPath $savedCopy -Destination $OutputPath
        $savedCopy = $null
        $sep.saved = $true; $sep.sha256_output = $outHash; $sep.removed_nonprinting = $removed
        $sep.result = "Saved $keptPages pages (1 source page plus $keptSeparations printing separation pages).$removedNote"
        Write-Host "Separated PDF: $OutputPath"
    } catch {
        $sep.result = $_.Exception.Message
        $where = ''
        try {
            if ($_.InvocationInfo) {
                $where = " at line $($_.InvocationInfo.ScriptLineNumber): $($_.InvocationInfo.Line.Trim())"
            }
        } catch { }
        Write-Host "Separation failed: $($sep.result)$where" -ForegroundColor Red
    } finally {
        if ($sepDoc) {
            try {
                $main = Find-NativeWindow $PidAcro '*Acrobat*'
                if (-not $main -or (Test-WindowResponsive $main 1500)) {
                    $sepDoc.Close($true) | Out-Null
                }
            } catch { }
            try { [void][System.Runtime.Interopservices.Marshal]::ReleaseComObject($sepDoc) } catch { }
        }
        if ($savedCopy -and (Test-Path -LiteralPath $savedCopy)) { Remove-Item -LiteralPath $savedCopy -Force -ErrorAction SilentlyContinue }
        if (Test-Path -LiteralPath $workCopy) { Remove-Item -LiteralPath $workCopy -Force -ErrorAction SilentlyContinue }
    }
    return [PSCustomObject]$sep
}

# Start.
$inputPath = (Resolve-Path -LiteralPath $InputPdf -ErrorAction Stop).Path
$leaf = Split-Path -Leaf $inputPath
$hashBefore = (Get-FileHash -LiteralPath $inputPath -Algorithm SHA256).Hash
if ($SeparateChannels) {
    if (-not $SeparatedPdfPath) {
        $base = [System.IO.Path]::GetFileNameWithoutExtension($inputPath)
        $SeparatedPdfPath = Join-Path (Get-OutputDir $inputPath) "$base.separations.pdf"
    }
    $SeparatedPdfPath = [System.IO.Path]::GetFullPath($SeparatedPdfPath)
    if ($SeparatedPdfPath -eq $inputPath) { Fail 'The separated output path must be different from the input PDF.' 2 }
    if (Test-Path -LiteralPath $SeparatedPdfPath) { Fail "The separated output already exists: $SeparatedPdfPath. Pass -SeparatedPdfPath with a different name." 2 }
}
Write-Host "PitStop read-only preflight: $inputPath"
Write-Host "SHA-256: $hashBefore  Checks: $($plan.Count)"

# 1. Find or start Acrobat, open the Action Lists panel and set Show results.
$avDoc = $null
$probe = [System.IO.Path]::GetFileNameWithoutExtension($inputPath)
if ($probe.Length -gt 12) { $probe = $probe.Substring(0, 12) }
$acroProc = Ensure-Acrobat
$pidAcro = $acroProc.Id
$panel = Find-Window $pidAcro 'Action Lists'
if (-not $panel) {
    $mainWin = Find-Window $pidAcro "*$probe*"
    if (-not $mainWin) {
        Write-Host 'Opening the PDF in that Acrobat...'
        try {
            $avDoc = New-Object -ComObject AcroExch.AVDoc
            if (-not $avDoc.Open($inputPath, '')) { Fail "Acrobat could not open $leaf" 2 }
            [void]$avDoc.BringToFront()
        } catch { Fail "Could not open the PDF through Acrobat COM: $($_.Exception.Message)" 2 }
        $deadline = (Get-Date).AddSeconds(60)
        while ((Get-Date) -lt $deadline -and -not $mainWin) {
            Start-Sleep -Milliseconds 700
            $mainWin = Find-Window $pidAcro "*$probe*"
        }
        if (-not $mainWin) { Fail "Acrobat did not show $leaf within 60 s." 2 }
    }
    $panel = Open-ActionListsPanel $pidAcro $avDoc
}
if (-not $panel) { Fail 'The PitStop Action Lists panel could not be opened. Open it with Alt+Ctrl+A in Acrobat, then run again.' 3 }
$dialogs = @(Get-Dialogs $pidAcro)
if ($dialogs.Count -gt 0) { Fail "A dialog is already open in Acrobat: '$($dialogs[0].Current.Name)'. Close it first. Nothing was run." 3 }
if (-not (Set-ShowResultsAlways $panel)) {
    $showResults = 'unknown'
    foreach ($cb in (Get-Elements $panel $CT::ComboBox)) {
        try { $v = $cb.GetCurrentPattern($VP::Pattern).Current.Value; if ($v) { $showResults = $v; break } } catch { }
    }
    Fail "In the Action Lists panel set 'Show results' to 'Always' (now: $showResults). Nothing was run." 3
}

# 2. Open the PDF in that Acrobat when it is not already open.
$mainWin = Find-Window $pidAcro "*$probe*"
if ($mainWin) {
    Write-Host 'The PDF is already open in that Acrobat.'
} else {
    Write-Host 'Opening the PDF in that Acrobat...'
    try {
        $avDoc = New-Object -ComObject AcroExch.AVDoc
        if (-not $avDoc.Open($inputPath, '')) { Fail "Acrobat could not open $leaf" 2 }
        [void]$avDoc.BringToFront()
    } catch { Fail "Could not open the PDF through Acrobat COM: $($_.Exception.Message)" 2 }
    $deadline = (Get-Date).AddSeconds(60)
    while ((Get-Date) -lt $deadline -and -not $mainWin) {
        Start-Sleep -Milliseconds 700
        $mainWin = Find-Window $pidAcro "*$probe*"
    }
    if (-not $mainWin) { Fail "Acrobat did not show $leaf within 60 s." 2 }
}
$mh = To-IntPtr($mainWin.Current.NativeWindowHandle)
[void][ForgePitStopNative]::SetForegroundWindow($mh)
Start-Sleep -Milliseconds 800
if ($mainWin.Current.Name -notlike "*$probe*") { Fail "The active Acrobat window is '$($mainWin.Current.Name)', not $leaf. Nothing was run." 2 }

# 3. Run each check.
Write-Host 'Running the checks...'
$results = @(); $aborted = $false
foreach ($check in $plan) {
    Write-Host ("  - {0}" -f $check.Name)
    $entry = [ordered]@{
        category = $check.Category; check = $check.Name; status = 'NOT RUN'
        errors = $null; warnings = $null; result = ''
        pieceinfo_ok = $false; details = @()
    }
    $run = Invoke-ActionList $panel $pidAcro $check.Name
    $entry.pieceinfo_ok = $run.PieceInfoOk
    if ($run.Status -ne 'OK') {
        $entry.status = $run.Status; $entry.result = $run.Message
        $results += [PSCustomObject]$entry; $aborted = $true; break
    }
    $parsed = Read-NavigatorResult $run.Navigator
    $entry.status = 'OK'; $entry.errors = $parsed.Errors; $entry.warnings = $parsed.Warnings
    $entry.result = $parsed.Result; $entry.details = $parsed.Details
    $results += [PSCustomObject]$entry
}

# 4. Close the document this script opened (never save).
if ($avDoc -and -not $KeepOpen) {
    try {
        $avDoc.Close($true) | Out-Null
        [System.Runtime.Interopservices.Marshal]::ReleaseComObject($avDoc) | Out-Null
        Start-Sleep -Milliseconds 500
        Write-Host 'PDF closed without saving.'
    } catch { Write-Warning "Could not close the document: $($_.Exception.Message)" }
} elseif ($KeepOpen) {
    Write-Host 'PDF left open (-KeepOpen). It was not saved.'
} else {
    Write-Host 'PDF was already open before the run; left open. It was not saved.'
}

# 5. Optional: separate channels on a temp copy, never on the input PDF.
$separation = $null
if ($SeparateChannels -and $aborted) {
    $separation = [PSCustomObject]@{ action = $SeparateAction; output_pdf = $SeparatedPdfPath; saved = $false; sha256_output = $null; removed_nonprinting = @(); result = 'Skipped because the check run aborted.' }
} elseif ($SeparateChannels) {
    Write-Host "Separating channels on a copy: $SeparateAction"
    $separation = Invoke-SeparateChannels $panel $pidAcro $inputPath $hashBefore $SeparatedPdfPath
}

# 6. Verify the input PDF is unchanged.
Write-Host 'Checking the PDF is unchanged...'
$hashAfter = (Get-FileHash -LiteralPath $inputPath -Algorithm SHA256).Hash
$unchanged = ($hashBefore -eq $hashAfter)
if ($unchanged) { Write-Host 'OK: SHA-256 unchanged.' -ForegroundColor Green }
else { Write-Host 'FAIL: the PDF changed during the run.' -ForegroundColor Red }

$failed = @($results | Where-Object { $_.status -ne 'OK' })
$sepOk = (-not $SeparateChannels) -or ($separation -and $separation.saved)
$passed = ($failed.Count -eq 0) -and $unchanged -and (-not $aborted) -and ($results.Count -eq $plan.Count) -and $sepOk
$report = [PSCustomObject]@{
    input_pdf = $inputPath; input_size = (Get-Item $inputPath).Length
    analysed_on = (Get-Date).ToString('yyyy-MM-ddTHH:mm:sszzz'); acrobat_pid = $pidAcro
    sha256_before = $hashBefore; sha256_after = $hashAfter
    unchanged = $unchanged; checks = $results; separation = $separation; passed = $passed
}

if (-not $ReportPath) {
    $base = [System.IO.Path]::GetFileNameWithoutExtension($inputPath)
    $ReportPath = Join-Path (Get-OutputDir $inputPath) "$base.pitstop-check.json"
}
$ReportPath = [System.IO.Path]::GetFullPath($ReportPath)
$reportDir = Split-Path -Parent $ReportPath
if ($reportDir -and -not (Test-Path -LiteralPath $reportDir -PathType Container)) { New-Item -ItemType Directory -Path $reportDir -Force | Out-Null }
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($ReportPath, ($report | ConvertTo-Json -Depth 6), $utf8NoBom)

$lines = @(
    'PitStop read-only preflight report'
    '================================'
    "PDF      : $inputPath"
    "Run      : $($report.analysed_on)"
    "SHA-256  : $hashBefore"
    "Unchanged: $unchanged"
    "Passed   : $passed"
    ''
)
foreach ($r in $results) {
    $lines += ("[{0}] {1}" -f $r.status, $r.check)
    if ($r.pieceinfo_ok) { $lines += '    note: Application PieceInfo dialog answered OK (file not saved)' }
    if ($null -ne $r.errors) { $lines += "    errors: $($r.errors)  warnings: $($r.warnings)" }
    if ($r.result) { $lines += "    result: $($r.result)" }
    foreach ($d in $r.details) { $lines += "    - $d" }
}
if ($separation) {
    $lines += ''
    $lines += "Separation: $($separation.action)"
    $lines += "    output: $($separation.output_pdf)"
    $lines += "    saved: $($separation.saved)"
    if ($separation.sha256_output) { $lines += "    sha256: $($separation.sha256_output)" }
    if (@($separation.removed_nonprinting).Count -gt 0) { $lines += "    removed: $($separation.removed_nonprinting -join ', ')" }
    if ($separation.result) { $lines += "    result: $($separation.result)" }
}
$txtPath = [System.IO.Path]::ChangeExtension($ReportPath, '.txt')
[System.IO.File]::WriteAllText($txtPath, ($lines -join "`r`n"), $utf8NoBom)

Write-Host ''
Write-Host "JSON report: $ReportPath"
Write-Host "Text report: $txtPath"
Write-Host ''
if ($passed) {
    Write-Host 'ALL CHECKS CAPTURED - PDF NOT SAVED' -ForegroundColor Green
    exit 0
}
Write-Host 'PREFLIGHT INCOMPLETE - see the report' -ForegroundColor Yellow
exit 1

