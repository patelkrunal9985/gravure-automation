@echo off
::======================================================================
:: Forge + PitStop Separation Verification Runner
::======================================================================
:: Verifies a Forge single-page all-separations PDF using:
::   - Adobe Acrobat COM (validates the PDF opens cleanly)
::   - pypdf (analyses all Separation/DeviceN colour spaces)
::   - PitStop read-only "Check ..." action-list guidance (run in Acrobat GUI)
::
:: The input PDF is opened read-only for validation and is never modified.
:: Reports default to C:\Esko\...\Gravure\Forge\reports (never the NAS job folder).
::
:: Usage:
::   pitstop_run_separations.bat "C:\path\to\output.pdf"
::   pitstop_run_separations.bat "X:\...\FROOTOLA CHOCO GOAL _processed.pdf"
::
:: Optional: add --noacrobat to skip Acrobat COM (pypdf analysis only)
::           add --applypitstop to print the read-only PitStop GUI checks
::           (see PITSTOP_GUI_RUNBOOK.md; PitStop has no COM on this machine)
::======================================================================

setlocal EnableExtensions
:: Capture the script folder before any SHIFT: SHIFT rotates %0..%9, so
:: %~dp0 after SHIFT would point at the working directory instead of here.
set "SCRIPT_DIR=%~dp0"

if "%~1"=="" (
    echo Usage: %SCRIPT_DIR%%~n0 "path\to\file.pdf" [--noacrobat] [--applypitstop]
    echo.
    echo Example:
    echo   %SCRIPT_DIR%%~n0 "X:\2627\June\SHELL GRAPHICS Pvt. Ltd\FROOTOLA CHOCO GOAL\Kreativ Files\FROOTOLA CHOCO GOAL _processed.pdf"
    pause
    exit /b 1
)

set "INPUT_PDF=%~1"
set "EXTRA_ARGS="

:parse
shift
if "%1"=="" goto run
if "%1"=="--noacrobat" set EXTRA_ARGS=%EXTRA_ARGS% -NoAcrobat
if "%1"=="--applypitstop" set EXTRA_ARGS=%EXTRA_ARGS% -ApplyPitStop
goto parse

:run
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%SCRIPT_DIR%pitstop_separation_verify.ps1" -InputPdf "%INPUT_PDF%" %EXTRA_ARGS%
set "RC=%ERRORLEVEL%"

echo.
if %RC% equ 0 (
    echo Verification complete.
) else (
    echo Verification exited with code %RC%.
)
exit /b %RC%
