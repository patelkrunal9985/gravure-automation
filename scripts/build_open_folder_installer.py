"""Build worker/gravure-open-folder-installer.bat.

The .bat is self-contained: the folder opener (gravure-open-folder.ps1) is
embedded in the installer (gravure-open-folder-install.ps1), and the installer
is embedded in the .bat as base64. One double-click on any Windows PC installs
or repairs the gravure: protocol for the current user - no administrator
password, no Python, no other file to copy.

Run: python scripts/build_open_folder_installer.py
"""

from __future__ import annotations

import base64
import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HANDLER = ROOT / "worker" / "gravure-open-folder.ps1"
INSTALLER = ROOT / "worker" / "gravure-open-folder-install.ps1"
OUTPUT = ROOT / "worker" / "gravure-open-folder-installer.bat"

PLACEHOLDER = "__HANDLER_BASE64__"
BEGIN = "::#GRAVURE-INSTALLER-BEGIN"
END = "::#GRAVURE-INSTALLER-END"
CMD_LINE_LIMIT = 8191

# The PowerShell one-liner unpacks the installer from this .bat. It builds the
# marker strings from two pieces so the full markers only occur in the payload
# section, never in the unpacker command itself.
UNPACK = (
    "$ErrorActionPreference='Stop'; try { "
    "$t=[IO.File]::ReadAllText($env:GRAVURE_BAT); "
    "$b='::#GRAVURE-INSTALLER-'+'BEGIN'; $e='::#GRAVURE-INSTALLER-'+'END'; "
    "$i=$t.IndexOf($b); if($i -lt 0){throw 'payload not found'}; "
    "$p=$t.Substring($i+$b.Length); $j=$p.IndexOf($e); "
    "if($j -lt 0){throw 'payload end not found'}; "
    "$lines=@($p.Substring(0,$j) -split '\\r?\\n' | "
    "Where-Object { $_ -match '^::[A-Za-z0-9+/=]+$' } | "
    "ForEach-Object { $_.Substring(2) }); "
    "$bytes=[Convert]::FromBase64String(($lines -join '')); "
    "if($bytes.Length -lt 1000){throw 'payload is empty'}; "
    "[IO.File]::WriteAllBytes($env:GRAVURE_TMP,$bytes) "
    "} catch { Write-Host ('Installer error: ' + $_.Exception.Message); exit 9 }"
)

BAT_TEMPLATE = """@echo off
setlocal EnableExtensions
rem Gravure folder opener installer for Windows (generated file).
rem Registers the gravure: protocol for the current user - no admin rights.
rem Source: worker/gravure-open-folder.ps1 + worker/gravure-open-folder-install.ps1
rem Rebuild: python scripts/build_open_folder_installer.py
set "GRAVURE_BAT=%~f0"
set "GRAVURE_TMP=%TEMP%\\gravure-open-folder-%RANDOM%-%RANDOM%.ps1"
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "{unpack}"
if errorlevel 1 (
  echo.
  echo Could not unpack the Gravure folder opener installer.
  pause
  exit /b 1
)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%GRAVURE_TMP%" %*
set "GRAVURE_RC=%ERRORLEVEL%"
del /q "%GRAVURE_TMP%" >nul 2>&1
exit /b %GRAVURE_RC%
"""


def b64_lines(data: bytes, width: int = 76, prefix: str = "") -> str:
    text = base64.b64encode(data).decode("ascii")
    return "\n".join(prefix + text[i:i + width] for i in range(0, len(text), width))


def build() -> bytes:
    handler = HANDLER.read_text(encoding="utf-8")
    try:
        handler.encode("ascii")
    except UnicodeEncodeError as exc:
        raise SystemExit(
            "gravure-open-folder.ps1 must stay ASCII-only: Windows PowerShell 5.1 "
            f"reads BOM-less scripts as ANSI. {exc}"
        )
    if "Convert-GravureUriToRelative" not in handler or "Resolve-OpenTarget" not in handler:
        raise SystemExit("gravure-open-folder.ps1 does not look like the folder opener")

    installer = INSTALLER.read_text(encoding="utf-8").replace("\r\n", "\n")
    if installer.count(PLACEHOLDER) != 1:
        raise SystemExit(f"expected exactly one {PLACEHOLDER} in {INSTALLER.name}")
    installer = installer.replace(PLACEHOLDER, b64_lines(handler.encode("utf-8")))
    # UTF-8 BOM so Windows PowerShell 5.1 reads the extracted installer as UTF-8.
    installer_bytes = b"\xef\xbb\xbf" + installer.replace("\n", "\r\n").encode("utf-8")

    head = BAT_TEMPLATE.format(unpack=UNPACK).replace("\r\n", "\n").replace("\n", "\r\n")
    # "::" makes every payload line a batch comment if cmd ever reads it.
    payload_body = b64_lines(installer_bytes, prefix="::").replace("\n", "\r\n")
    text = head + BEGIN + "\r\n" + payload_body + "\r\n" + END + "\r\n"

    for number, line in enumerate(text.split("\r\n"), 1):
        if len(line) > CMD_LINE_LIMIT:
            raise SystemExit(f"line {number} is {len(line)} chars (limit {CMD_LINE_LIMIT})")
    if text.count(BEGIN) != 1 or text.count(END) != 1:
        raise SystemExit("payload markers must occur exactly once in the built .bat")
    if PLACEHOLDER in text:
        raise SystemExit("placeholder was not replaced")
    return text.encode("utf-8")


def main() -> int:
    data = build()
    OUTPUT.write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()[:16].upper()
    print(f"wrote {OUTPUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
