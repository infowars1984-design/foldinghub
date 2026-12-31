@echo off
cd /d "%~dp0"
echo PWS / Schaaf-Yang campaign: QUEUEING jobs on the local server (it must be running).
.venv\Scripts\python.exe tools\pws_campaign.py --queue > campaign-run.txt 2>&1
type campaign-run.txt
echo.
echo Finished.
pause
