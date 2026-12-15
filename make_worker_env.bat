@echo off
REM Double-click this to build worker\worker.env (the NAS worker's login file).
REM It checks the key against the live site before writing anything.
cd /d "%~dp0"
python scripts\make_worker_env.py
echo.
pause
