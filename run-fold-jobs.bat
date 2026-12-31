@echo off
cd /d "%~dp0"
echo Queueing PWS / Schaaf-Yang structure (Boltz) jobs on the local server...
.venv\Scripts\python.exe tools\pws_fold_jobs.py --queue > fold-jobs-run.txt 2>&1
type fold-jobs-run.txt
echo.
pause
