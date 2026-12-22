@echo off
::======================================================================
:: Forge + PitStop Separation Verification Runner
::======================================================================
:: Verifies a Forge single-page all-separations PDF using:
::   - Adobe Acrobat COM (validates the PDF opens cleanly)
::   - pypdf (analyses all Separation/DeviceN colour spaces)
::   - PitStop action-list guidance (run manually in Acrobat/PitStop UI)
::
:: Usage:
::   pitstop_run_separations.bat "C:\path\to\output.pdf"
::   pitstop_run_separations.bat "X:\...\FROOTOLA CHOCO GOAL _processed.pdf"
::
:: Optional: add --noacrobat to skip Acrobat COM (pypdf analysis only)
::           add --applypitstop to print PitStop action-list commands
::======================================================================

setlocal EnableExtensions

if "%~1"=="" (
    echo Usage: %~dp0 %~n0 "path\to\file.pdf" [--noacrobat] [--applypitstop]
    echo.
    echo Example:
    echo   %~dp0 %~n0 "X:\2627\June\SHELL GRAPHICS Pvt. Ltd\FROOTOLA CHOCO GOAL\Kreativ Files\FROOTOLA CHOCO GOAL _processed.pdf"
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
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0pitstop_separation_verify.ps1" -InputPdf "%INPUT_PDF%" %EXTRA_ARGS%
set "RC=%ERRORLEVEL%"

echo.
if %RC% equ 0 (
    echo Verification complete.
) else (
    echo Verification exited with code %RC%.
)
exit /b %RC%
