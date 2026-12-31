@echo off
rem Clears the failed attempts on drug-docking jobs (from the old receptor bug) so helpers are no longer paused and the jobs run again.
rem Run on the server PC while the server is running.
cd /d "%~dp0"
for /f "usebackq tokens=1,* delims==" %%a in (".env") do set "%%a=%%b"
.venv\Scripts\python.exe unblock_docking.py > unblock-docking-result.txt 2>&1
type unblock-docking-result.txt
timeout /t 5 >nul
