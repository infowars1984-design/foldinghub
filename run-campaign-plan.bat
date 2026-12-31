@echo off
cd /d "%~dp0"
echo PWS / Schaaf-Yang campaign: PLAN ONLY (nothing is queued). Takes a few minutes.
.venv\Scripts\python.exe tools\pws_campaign.py > campaign-run.txt 2>&1
type campaign-run.txt
echo.
echo Finished. Files are in the campaign folder.
pause
