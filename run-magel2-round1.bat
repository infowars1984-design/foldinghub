@echo off
cd /d "%~dp0"
echo Queueing MAGEL2 round 1 (20 Boltz pair predictions) on the local server...
.venv\Scripts\python.exe tools\magel2_round1.py --queue > magel2-round1-run.txt 2>&1
type magel2-round1-run.txt
echo.
pause
